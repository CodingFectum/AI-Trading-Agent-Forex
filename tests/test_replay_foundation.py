import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

from trading_agent.replay.data import aggregate, audit_frame, import_frame, load_frame, validate_frame
from trading_agent.replay.ollama import OllamaFailure, OllamaStructuredClient
from trading_agent.agent.margin import MarginDecision


def frame(n=120):
    idx = pd.date_range("2026-01-05", periods=n, freq="min", tz="UTC")
    return pd.DataFrame(dict(open=1.1, high=1.2, low=1.0, close=1.1, volume=0.), index=idx)


def verdict():
    return dict(analysis=dict(market_state="Range", expected_direction="Unclear",
        setup_conditions="Wait", entry_trigger="Not triggered", invalidation="No setup"),
        reasoning="No setup", action="hold", confidence=0.7, stop_atr_multiple=2, take_profit_r=2)


class DataIntegrityTests(unittest.TestCase):
    def test_reject_bad_index_and_values(self):
        f = frame()
        for bad in (f.tz_localize(None), f.iloc[::-1], pd.concat([f, f.iloc[-1:]])):
            with self.assertRaises(ValueError):
                validate_frame(bad)
        bad = f.copy()
        bad.iloc[0, 1] = 0
        with self.assertRaises(ValueError):
            aggregate(bad, "15m")

    def test_overlap_is_atomic_and_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            db = Path(d)/"test.sqlite"
            f = frame()
            self.assertEqual(import_frame(db, "EURUSD", f)["inserted"], len(f))
            self.assertEqual(import_frame(db, "EURUSD", f)["identical"], len(f))
            changed = f.copy()
            changed.iloc[0, changed.columns.get_loc("close")] = 1.15
            with self.assertRaisesRegex(ValueError, "conflicting"):
                import_frame(db, "EURUSD", changed)
            self.assertEqual(load_frame(db, "EURUSD").close.iloc[0], 1.1)
            self.assertEqual(import_frame(db, "EURUSD", changed, "last")["overwritten"], 1)
            self.assertEqual(load_frame(db, "EURUSD").close.iloc[0], 1.15)

    def test_gap_report_and_complete_bins(self):
        f = frame().drop(frame().index[7])
        report = audit_frame(f)
        self.assertEqual(report["missing_minutes"], 1)
        self.assertEqual(report["complete_bars"]["15m"], 7)
        self.assertEqual(report["complete_bars"]["1h"], 1)

    def test_prefix_aggregation_never_exposes_partial_bars(self):
        f = frame(3000)
        for tf in ("5m", "15m", "30m", "1h", "4h", "1d"):
            prefix = f.iloc[:1703]
            result = aggregate(prefix, tf)
            full = aggregate(f, tf).loc[result.index]
            pd.testing.assert_frame_equal(result, full)


class OllamaTransportTests(unittest.TestCase):
    def test_validates_and_logs_structured_response(self):
        import json
        events = []
        response = dict(message=dict(content=json.dumps(verdict())), prompt_eval_count=40, eval_count=20)
        client = OllamaStructuredClient("qwen3:4b", emit=lambda k,v: events.append((k,v)))
        client.with_structured_output(MarginDecision)
        with patch("trading_agent.replay.ollama.post_chat", return_value=response) as post:
            result = client.invoke([("system", "test"), ("human", "snapshot")])
        self.assertEqual(result.action, "hold")
        self.assertFalse(post.call_args.args[1]["think"])
        self.assertEqual([e[1]["status"] for e in events], ["requesting", "validated"])

    def test_timeout_retries_then_fails(self):
        client = OllamaStructuredClient("test", retries=1)
        client.with_structured_output(MarginDecision)
        with patch("trading_agent.replay.ollama.post_chat", side_effect=TimeoutError) as post, \
             patch("trading_agent.replay.ollama.time.sleep"):
            with self.assertRaises(OllamaFailure):
                client.invoke([("human", "snapshot")])
        self.assertEqual(post.call_count, 2)

    def test_replay_integration_and_fallback(self):
        import json
        from trading_agent.replay.engine import Engine, HistoricalLLM, Settings
        f = frame(930)
        events = []
        client = HistoricalLLM("15m", retries=0, emit=lambda k,v: events.append((k,v)))
        response = dict(message=dict(content=json.dumps(verdict())))
        with patch("trading_agent.replay.ollama.post_chat", return_value=response):
            decisions = []
            list(Engine(Settings(["EURUSD"], timeframe="15m", mode="llm"), {"EURUSD": f},
                        decider=client, emit=lambda k,v: decisions.append((k,v))).run())
        self.assertTrue(any(v["status"] == "validated" for k,v in events))
        self.assertTrue(any(v.get("analysis") for k,v in decisions if k == "decision"))
        with patch("trading_agent.replay.ollama.post_chat", side_effect=TimeoutError):
            decisions = []
            list(Engine(Settings(["EURUSD"], timeframe="15m", mode="llm"), {"EURUSD": f},
                        decider=client, emit=lambda k,v: decisions.append((k,v))).run())
        self.assertTrue(any("deterministic fallback" in v["reason"] for k,v in decisions if k == "decision"))

    def test_malformed_response_and_cancel(self):
        client = OllamaStructuredClient("test", retries=0)
        client.with_structured_output(MarginDecision)
        response = {"message": {"content": "not JSON"}}
        with patch("trading_agent.replay.ollama.post_chat", return_value=response):
            with self.assertRaises(OllamaFailure):
                client.invoke([("human", "snapshot")])
        client.cancelled = lambda: True
        with patch("trading_agent.replay.ollama.post_chat") as post:
            with self.assertRaises(OllamaFailure):
                client.invoke([("human", "snapshot")])
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
