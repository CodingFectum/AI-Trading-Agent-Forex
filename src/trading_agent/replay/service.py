"""Background replay jobs and durable event journals."""
from __future__ import annotations

from dataclasses import asdict
import json
import os
import threading
import time
import uuid

from .data import connect, load_frame
from .engine import Engine, Settings, HistoricalLLM

DB = os.getenv("REPLAY_DB", "data/replay.sqlite")


def encode(value):
    return json.dumps(value, allow_nan=False, separators=(",", ":"))


class Job:
    def __init__(self, run_id, settings, start, end, speed, model, db=DB, ai_timeout=30, ai_retries=1):
        self.id, self.settings, self.start, self.end = run_id, settings, start, end
        self.speed, self.model, self.db = speed, model, db
        self.ai_timeout, self.ai_retries = ai_timeout, ai_retries
        self.ai_status = None
        self.condition = threading.Condition()
        self.status = "loading"
        self.paused = False
        self.steps = 0
        self.stopping = False
        self.snapshot = {}
        self.error = None
        self.events = []
        self.seq = 0
        self.thread = threading.Thread(target=self.run, daemon=True)

    def emit(self, kind, payload):
        self.seq += 1
        self.events.append((self.id, self.seq, kind, encode(payload)))
        if kind == "ai":
            with self.condition:
                self.ai_status = {k:v for k,v in payload.items() if k != "raw_response"}
        if len(self.events) >= 500 or kind == "ai":
            self.flush()

    def flush(self):
        if not self.events:
            return
        with connect(self.db) as db:
            db.executemany("INSERT INTO replay_events VALUES (?,?,?,?)", self.events)
        self.events.clear()

    def save_status(self):
        with connect(self.db) as db:
            db.execute("UPDATE replay_runs SET status=?,summary=? WHERE id=?",
                       (self.status, encode(self.snapshot), self.id))

    def run(self):
        try:
            frames = {s: load_frame(self.db, s, end=self.end) for s in self.settings.symbols}
            if any(f.empty for f in frames.values()):
                raise ValueError("A selected symbol has no candles before the end date")
            decider = None
            if self.settings.mode != "rules":
                from trading_agent.config import LLMConfig
                decider = HistoricalLLM(self.settings.timeframe, LLMConfig(
                    provider="ollama", model=self.model, structured_output="json_schema",
                    options={"temperature": 0}), timeout=self.ai_timeout, retries=self.ai_retries,
                    emit=self.emit, cancelled=lambda: self.stopping)
            engine = Engine(self.settings, frames, self.start, self.end, decider, self.emit)
            with self.condition:
                self.status = "paused" if self.paused else "running"
            last_ui = time.monotonic()
            iterator = iter(engine.run())
            while True:
                with self.condition:
                    while self.paused and not self.steps and not self.stopping:
                        self.status = "paused"
                        self.condition.wait()
                    if self.stopping:
                        break
                    stepping = self.paused and self.steps > 0
                    if stepping:
                        self.steps -= 1
                    self.status = "paused" if self.paused else "running"
                    speed = self.speed
                    if speed and not stepping:
                        # One observed M1 candle per tick. Controls interrupt the wait.
                        deadline = time.monotonic() + 1/speed
                        while not self.stopping and not self.paused and self.speed == speed:
                            remaining = deadline-time.monotonic()
                            if remaining <= 0:
                                break
                            self.condition.wait(remaining)
                        if self.stopping or self.paused or self.speed != speed:
                            continue
                try:
                    next(iterator)
                except StopIteration:
                    break
                now = time.monotonic()
                if stepping or now-last_ui >= 0.25:
                    snap = engine.snapshot()
                    with self.condition:
                        self.snapshot = snap
                    self.flush()
                    last_ui = now
            with self.condition:
                self.snapshot = engine.snapshot()
                self.status = "stopped" if self.stopping else "completed"
            self.flush()
            self.save_status()
        except Exception as exc:
            with self.condition:
                self.error = f"{type(exc).__name__}: {exc}"
                self.status = "failed"
                self.snapshot = {**self.snapshot, "error": self.error}
            try:
                self.flush()
                self.save_status()
            except Exception:
                pass

    def control(self, action, speed=None):
        with self.condition:
            if self.status in ("completed", "failed", "stopped"):
                raise ValueError("Run has finished")
            if action == "pause":
                self.paused = True
            elif action == "resume":
                self.paused = False
                self.steps = 0
            elif action == "step":
                self.paused = True
                self.steps += 1
            elif action == "stop":
                self.stopping = True
            elif action == "speed":
                if speed not in (0, 1, 10, 100, 1000):
                    raise ValueError("Invalid speed")
                self.speed = speed
            else:
                raise ValueError("Invalid action")
            self.condition.notify_all()
        return self.view()

    def view(self):
        with self.condition:
            return dict(id=self.id, status=self.status, speed=self.speed, error=self.error,
                        config=asdict(self.settings), start=self.start, end=self.end,
                        snapshot=self.snapshot, ai_status=self.ai_status)


class Manager:
    def __init__(self, db=DB):
        self.db, self.jobs = db, {}
        self.lock = threading.Lock()
        with connect(db) as conn:
            conn.execute("UPDATE replay_runs SET status='interrupted' WHERE status IN ('loading','running','paused')")

    def start(self, settings, start, end, speed=0, model="qwen3:4b", ai_timeout=30, ai_retries=1):
        run_id = uuid.uuid4().hex
        job = Job(run_id, settings, start, end, speed, model, self.db, ai_timeout, ai_retries)
        with connect(self.db) as db:
            db.execute("INSERT INTO replay_runs(id,config,status) VALUES (?,?,?)",
                       (run_id, encode(dict(settings=asdict(settings), start=start, end=end, model=model,
                                   ai_timeout=ai_timeout, ai_retries=ai_retries)), "loading"))
        with self.lock:
            self.jobs[run_id] = job
        job.thread.start()
        return job.view()

    def get(self, run_id):
        with self.lock:
            job = self.jobs.get(run_id)
        if job:
            return job.view()
        with connect(self.db) as db:
            row = db.execute("SELECT config,status,summary FROM replay_runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError(run_id)
        return dict(id=run_id, config=json.loads(row[0]), status=row[1],
                    snapshot=json.loads(row[2]) if row[2] else {})

    def control(self, run_id, action, speed=None):
        with self.lock:
            job = self.jobs.get(run_id)
        if not job:
            raise KeyError(run_id)
        return job.control(action, speed)

    def events_page(self, run_id, kind, after=0, limit=500):
        self.get(run_id)
        with connect(self.db) as db:
            rows = db.execute("SELECT seq,payload FROM replay_events WHERE run_id=? AND kind=? AND seq>? ORDER BY seq LIMIT ?",
                              (run_id, kind, after, limit)).fetchall()
        return [dict(seq=seq, **json.loads(payload)) for seq,payload in rows]

    def list(self):
        with connect(self.db) as db:
            rows = db.execute("SELECT id,status FROM replay_runs ORDER BY rowid DESC LIMIT 50").fetchall()
        return [dict(id=i,status=s) for i,s in rows]
