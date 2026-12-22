"""SQLite persistence for immutable datasets, experiment definitions and results."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
import uuid
from pathlib import Path

from .datasets import canonical, fingerprint, prepare_dataset, restore_frames, validate_overlap


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class ResearchStore:
    def __init__(self, path):
        self.path = str(path)
        if self.path == ":memory:":
            raise ValueError("Research jobs require a persistent SQLite path")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS research_datasets (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS research_experiments (
                id TEXT PRIMARY KEY, created TEXT NOT NULL, spec TEXT NOT NULL,
                status TEXT NOT NULL, started TEXT, completed TEXT, progress REAL NOT NULL DEFAULT 0,
                error TEXT, report TEXT, cancel INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS research_notes (
                id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL, created TEXT NOT NULL,
                kind TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS immutable_dataset_update BEFORE UPDATE ON research_datasets
                BEGIN SELECT RAISE(ABORT, 'immutable dataset'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_dataset_delete BEFORE DELETE ON research_datasets
                BEGIN SELECT RAISE(ABORT, 'immutable dataset'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_experiment_spec BEFORE UPDATE OF spec,id,created ON research_experiments
                BEGIN SELECT RAISE(ABORT, 'immutable experiment definition'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_finished_experiment BEFORE UPDATE ON research_experiments
                WHEN OLD.status IN ('COMPLETED','FAILED','CANCELLED')
                BEGIN SELECT RAISE(ABORT, 'immutable finished experiment'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_experiment_delete BEFORE DELETE ON research_experiments
                BEGIN SELECT RAISE(ABORT, 'immutable experiment'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_notes_update BEFORE UPDATE ON research_notes
                BEGIN SELECT RAISE(ABORT, 'immutable note'); END;
            CREATE TRIGGER IF NOT EXISTS immutable_notes_delete BEFORE DELETE ON research_notes
                BEGIN SELECT RAISE(ABORT, 'immutable note'); END;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            with db:
                yield db
        finally:
            db.close()

    def register(self, frames, provenance, *, allow_conflicting_version=False):
        ident, body = prepare_dataset(frames, provenance)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM research_datasets WHERE id=?", (ident,)).fetchone():
                return ident
            for row in db.execute("SELECT body FROM research_datasets"):
                other = restore_frames(json.loads(row["body"]))
                conflicts = validate_overlap(frames, other)
                if conflicts and not allow_conflicting_version:
                    raise ValueError(f"Conflicting registered candles: {conflicts}; explicitly create a separate version")
            db.execute("INSERT INTO research_datasets VALUES (?,?,?)", (ident, utc_now(), canonical(body)))
        return ident

    def dataset(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT body FROM research_datasets WHERE id=?", (ident,)).fetchone()
        if not row: raise KeyError(ident)
        body = json.loads(row["body"])
        if fingerprint(body) != ident: raise ValueError("Dataset fingerprint mismatch")
        return body

    def list_datasets(self):
        with self.connect() as db:
            return [{"id": r["id"], "created": r["created"], "quality": json.loads(r["body"])["quality"],
                     "provenance": json.loads(r["body"])["provenance"]}
                    for r in db.execute("SELECT * FROM research_datasets ORDER BY created,id")]

    def create(self, spec):
        self.dataset(spec["dataset_id"])
        ident = uuid.uuid4().hex
        with self.connect() as db:
            db.execute("INSERT INTO research_experiments(id,created,spec,status) VALUES (?,?,?,'CREATED')",
                       (ident, utc_now(), canonical(spec)))
        return ident

    def get(self, ident):
        with self.connect() as db:
            row = db.execute("SELECT * FROM research_experiments WHERE id=?", (ident,)).fetchone()
        if not row: raise KeyError(ident)
        obj = dict(row)
        for key in ("spec", "report"):
            obj[key] = json.loads(obj[key]) if obj[key] else None
        return obj

    def list(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT id,created,status,started,completed,progress,error FROM research_experiments ORDER BY created DESC,id")]

    def transition(self, ident, old, new, *, report=None, error=None):
        allowed = {"CREATED": {"VALIDATING","CANCELLED"}, "VALIDATING": {"RUNNING","FAILED","CANCELLED"},
                   "RUNNING": {"COMPLETED","FAILED","CANCELLED"}}
        if new not in allowed.get(old, set()): raise ValueError("Invalid transition")
        now = utc_now()
        with self.connect() as db:
            cur = db.execute("""UPDATE research_experiments SET status=?, started=COALESCE(started,?),
                completed=?, report=?, error=?, progress=? WHERE id=? AND status=?""",
                (new, now, now if new in ("COMPLETED","FAILED","CANCELLED") else None,
                 canonical(report) if report is not None else None, error,
                 1. if new == "COMPLETED" else 0., ident, old))
            return cur.rowcount == 1

    def progress(self, ident, value):
        with self.connect() as db:
            db.execute("UPDATE research_experiments SET progress=? WHERE id=? AND status='RUNNING'",
                       (min(.99, max(0., value)), ident))

    def cancel(self, ident):
        with self.connect() as db:
            db.execute("UPDATE research_experiments SET cancel=1 WHERE id=? AND status IN ('VALIDATING','RUNNING')", (ident,))
        self.transition(ident, "CREATED", "CANCELLED")

    def note(self, ident, kind, body):
        self.get(ident)
        with self.connect() as db:
            db.execute("INSERT INTO research_notes VALUES (?,?,?,?,?)",
                       (uuid.uuid4().hex, ident, utc_now(), kind, canonical(body)))
