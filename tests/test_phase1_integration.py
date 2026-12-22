"""Phase 1 integration checks using local HTTP, SQLite and the actual ASGI app."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from trading_agent.agent.margin import MarginDecision
from trading_agent.data.sessions import SessionCalendar, hours_until_extended_close
from trading_agent.replay.data import import_frame
from trading_agent.replay.engine import Engine, HistoricalLLM, Settings
from trading_agent.replay.ollama import OllamaFailure, OllamaStructuredClient
from trading_agent.replay.service import Manager
from trading_agent.trader import Decision


def frame(n=930):
    idx = pd.date_range("2026-01-05", periods=n, freq="min", tz="UTC")
    return pd.DataFrame(dict(open=1.1, high=1.2, low=1.0, close=1.1, volume=1.), index=idx)


def valid():
    return dict(analysis=dict(market_state="Range", expected_direction="Unclear",
        setup_conditions="Wait", entry_trigger="Not triggered", invalidation="No setup"),
        reasoning="No setup", action="hold", confidence=.7, stop_atr_multiple=2, take_profit_r=2)


class TransportIntegrationTests(unittest.TestCase):
    def test_real_socket_timeout_invalid_response_and_recovery(self):
        replies = ["slow", "invalid", "unsafe", "valid"]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                reply = replies.pop(0)
                if reply == "slow":
                    time.sleep(.3)
                content = valid()
                if reply == "unsafe":
                    content["confidence"] = 2
                body = json.dumps({"message": {"content": "not json" if reply == "invalid" else json.dumps(content)}}).encode()
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        events = []
        try:
            client = OllamaStructuredClient("fixture", timeout=.1, retries=0,
                base_url=f"http://127.0.0.1:{server.server_port}", emit=lambda k,v:events.append(v))
            client.with_structured_output(MarginDecision)
            for _ in range(3):
                with self.assertRaises(OllamaFailure):
                    client.invoke([("human", "test")])
            self.assertEqual(client.invoke([("human", "test")]).action, "hold")
            errors = [e for e in events if e["status"] == "error"]
            self.assertEqual([e["failure_kind"] for e in errors], ["timeout", "error", "error"])
            self.assertEqual(events[-1]["status"], "validated")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_unavailable_endpoint(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        port = server.server_port
        server.server_close()
        client = OllamaStructuredClient("fixture", timeout=.2, retries=0,
                                        base_url=f"http://127.0.0.1:{port}")
        client.with_structured_output(MarginDecision)
        with self.assertRaises(OllamaFailure):
            client.invoke([("human", "test")])

    def test_historical_cooldown_recovers_on_simulated_clock(self):
        llm = HistoricalLLM("15m", retries=0)
        bars = frame(930).resample("15min", origin="epoch").agg(
            dict(open="first", high="max", low="min", close="last", volume="sum"))
        with patch.object(llm.agent, "decide", side_effect=[
            OllamaFailure("timeout"), Decision("hold", "recovered")
        ]) as decide:
            with self.assertRaises(OllamaFailure):
                llm.decide("EURUSD", bars.iloc[:55], None)
            with self.assertRaisesRegex(OllamaFailure, "cooldown"):
                llm.decide("EURUSD", bars.iloc[:56], None)
            self.assertEqual(llm.decide("EURUSD", bars.iloc[:59], None).reason, "recovered")
            self.assertEqual(decide.call_count, 2)

    def test_hybrid_disagreement_and_hold(self):
        llm = HistoricalLLM("15m", retries=0)
        events = []
        with patch("trading_agent.replay.engine.PreparedRules.decide",
                   side_effect=[Decision("hold", "no setup"), Decision("long", "setup", .01, .02)]), \
             patch.object(llm, "decide", return_value=Decision("short", "opposite", .01, .02)) as ai:
            list(Engine(Settings(["EURUSD"], timeframe="15m", mode="hybrid", warmup=55),
                        {"EURUSD": frame(840)}, decider=llm,
                        emit=lambda k,v: events.append((k,v))).run())
        decisions = [v for k,v in events if k == "decision"]
        self.assertEqual([d["action"] for d in decisions], ["hold", "hold"])
        self.assertIn("disagrees", decisions[-1]["reason"])
        self.assertEqual(ai.call_count, 1)


class ProvenanceTests(unittest.TestCase):
    def test_csv_provenance_and_idempotent_import(self):
        import hashlib
        import subprocess
        import sys
        from trading_agent.replay.data import import_history, load_frame
        with tempfile.TemporaryDirectory() as tmp:
            csv = Path(tmp)/"sample.csv"
            db = Path(tmp)/"replay.sqlite"
            csv.write_text("20260105 090000;1.1;1.2;1.0;1.1;1\n"
                           "20260105 090100;1.1;1.2;1.0;1.1;2\n", encoding="utf-8")
            cmd = [sys.executable, "-m", "trading_agent.replay.cli", "import", str(csv),
                   "--symbol", "EURUSD", "--timezone", "Etc/GMT+5", "--db", str(db)]
            results = [json.loads(subprocess.check_output(cmd, text=True)) for _ in range(2)]
            self.assertEqual(results[0]["storage"]["inserted"], 2)
            self.assertEqual(results[1]["storage"]["identical"], 2)
            history = import_history(db, "EURUSD")
            self.assertEqual(len(history), 2)
            self.assertEqual(history[0]["source"]["sha256"], hashlib.sha256(csv.read_bytes()).hexdigest())
            self.assertEqual(history[0]["source"]["source_timezone"], "Etc/GMT+5")
            self.assertEqual(load_frame(db, "EURUSD").index[0], pd.Timestamp("2026-01-05 14:00Z"))


class CalendarProtectionTests(unittest.TestCase):
    def test_broker_close_uses_local_dst_and_ignores_short_break(self):
        spec = dict(name="fixture", timezone="America/New_York", weekly={
            "mon": [["09:00","12:00"],["13:00","17:00"]],
            "tue": [["09:00","17:00"]]})
        cal = SessionCalendar(**spec)
        now = int(pd.Timestamp("2026-03-09 15:00Z").value//1_000_000)
        self.assertTrue(cal.is_open(now))
        self.assertEqual(hours_until_extended_close("EURUSD", now, {"EURUSD":spec}), 30)
        closed = int(pd.Timestamp("2026-03-09 16:30Z").value//1_000_000)
        self.assertFalse(cal.is_open(closed))
        self.assertEqual(hours_until_extended_close("EURUSD", closed, {"EURUSD":spec}), 0)


    def test_demo_entry_respects_configured_session(self):
        from types import SimpleNamespace
        from trading_agent.margin import MarginTrader
        spec = dict(name="Tokyo fixture", timezone="Asia/Tokyo",
                    weekly={"mon":[["09:00","17:00"]]})
        trader = MarginTrader.__new__(MarginTrader)
        trader.cfg = SimpleNamespace(mt5=SimpleNamespace(
            sessions={"EURUSD": spec}, extended_closure_hours=24,
            no_entry_hours_before_weekend=2))
        trader._open_margin = lambda *args: ("opened", "fixture", True)
        def at(t):
            return int(pd.Timestamp(t).value//1_000_000)
        decision = Decision("long", "fixture")
        self.assertEqual(trader._act("EURUSD", decision, None, at("2026-01-05 00:30Z"))[0], "opened")
        self.assertEqual(trader._act("EURUSD", decision, None, at("2026-01-05 07:30Z"))[0], "hold")
        self.assertEqual(trader._act("EURUSD", decision, None, at("2026-01-05 09:00Z"))[0], "hold")


class ApiReplayIntegrationTests(unittest.TestCase):
    def test_api_runs_and_speed_independence(self):
        from fastapi.testclient import TestClient
        from trading_agent.replay import api
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp)/"test.sqlite")
            import_frame(db, "EURUSD", frame())
            manager = Manager(db)
            with patch.object(api, "DB", db), patch.object(api, "manager", manager), TestClient(api.app) as client:
                bad = client.post("/api/runs", json=dict(symbols=["EURUSD"], mode="rules",
                    sessions={"EURUSD":{"name":"bad","timezone":"Not/AZone","weekly":{}}}))
                self.assertEqual(bad.status_code, 400)
                ids = []
                for speed in (0, 1000):
                    response = client.post("/api/runs", json=dict(symbols=["EURUSD"], mode="rules",
                        timeframe="15m", warmup=55, speed=speed))
                    self.assertEqual(response.status_code, 200)
                    rid = response.json()["id"]
                    ids.append(rid)
                    deadline = time.monotonic()+30
                    while time.monotonic() < deadline:
                        view = client.get(f"/api/runs/{rid}").json()
                        if view["status"] in ("completed","failed"):
                            break
                        time.sleep(.02)
                    self.assertEqual(view["status"], "completed", view)
                    self.assertGreater(view["snapshot"]["decisions"], 0)
                for kind in ("decision", "execution", "trade", "equity"):
                    pages = [client.get(f"/api/runs/{rid}/events?kind={kind}").json() for rid in ids]
                    self.assertEqual(pages[0], pages[1], kind)
                self.assertEqual(client.get("/api/runs/missing").status_code, 404)


if __name__ == "__main__":
    unittest.main()
