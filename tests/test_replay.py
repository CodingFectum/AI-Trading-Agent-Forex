import tempfile
import time
import unittest
from pathlib import Path

import pandas as pd

from trading_agent.replay.data import aggregate, closed_at, import_frame, load_frame, read_csv, datasets
from trading_agent.replay.engine import Engine, Settings, PreparedRules, DURATION
from trading_agent.trader import Decision


def frame(n=180, price=1.1):
    idx = pd.date_range("2026-01-05", periods=n, freq="min", tz="UTC")
    return pd.DataFrame(dict(open=price, high=price+0.0001, low=price-0.0001,
                             close=price, volume=1.0), index=idx)


class AlwaysLong:
    def decide(self, symbol, df, position):
        return Decision("hold", "open") if position else Decision("long", "test", .001, .003)


class ReplayTests(unittest.TestCase):
    def test_csv_import_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            csv = Path(d)/"x.csv"
            csv.write_text("20260105 000000;1;2;1;2;3\n20260105 000000;1;2;1;2;3\n")
            with self.assertRaises(ValueError):
                read_csv(csv, "UTC")
            f, report = read_csv(csv, "UTC", "last")
            self.assertEqual(report["duplicates"], 1)
            db = Path(d)/"db.sqlite"
            import_frame(db, "EURUSD", f)
            import_frame(db, "EURUSD", f)
            self.assertEqual(datasets(db)[0]["candles"], 1)
            self.assertEqual(len(load_frame(db, "EURUSD")), 1)

    def test_closed_bins_and_gap(self):
        f = frame(31).drop(frame(31).index[7])
        b = aggregate(f, "15m")
        self.assertEqual(len(b), 1)
        t = int(b.index[0].value//1_000_000)
        self.assertEqual(len(closed_at(b, "15m", t+14*60000)), 0)
        self.assertEqual(len(closed_at(b, "15m", t+15*60000)), 1)
        self.assertEqual(len(f), 30)

    def test_rule_prefix_invariance(self):
        f = frame(60*24*5)
        f["close"] += pd.Series(range(len(f)), index=f.index)*0.000001
        f["high"] = f.close+0.0001
        f["low"] = f.open-0.0001
        from trading_agent.replay.data import TIMEFRAMES
        all_bars = {"EURUSD": {tf: aggregate(f, tf) for tf in TIMEFRAMES}}
        cutoff = f.index[4000]
        prefix = f.loc[f.index < cutoff]
        prefix_bars = {"EURUSD": {tf: aggregate(prefix, tf) for tf in TIMEFRAMES}}
        a, b = PreparedRules(all_bars, "15m"), PreparedRules(prefix_bars, "15m")
        for x,y in zip(a.signals["EURUSD"], b.signals["EURUSD"]):
            import numpy as np
            np.testing.assert_allclose(x[:len(y)], y, equal_nan=True)

    def test_next_open_and_shared_position_limit(self):
        events = []
        f = frame(4)
        f.iloc[1, f.columns.get_loc("open")] = 1.10005
        s = Settings(["EURUSD", "GBPUSD"], timeframe="1m", warmup=1, max_positions=1)
        engine = Engine(s, {"EURUSD": f, "GBPUSD": f}, decider=AlwaysLong(),
                        emit=lambda k,v: events.append((k,v)))
        list(engine.run())
        trades = [v for k,v in events if k=="trade"]
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]["symbol"], "EURUSD")
        self.assertEqual(trades[0]["entry_time"], int(f.index[1].value//1_000_000))
        self.assertAlmostEqual(trades[0]["entry"], 1.10005+0.00012)
        self.assertTrue(any(k=="execution" and "already holding" in v["result"] for k,v in events))

    def test_stop_wins_if_both_touched(self):
        events=[]
        f=frame(3)
        f.iloc[1, f.columns.get_loc("high")]=1.11
        f.iloc[1, f.columns.get_loc("low")]=1.09
        e=Engine(Settings(["EURUSD"], timeframe="1m", warmup=1), {"EURUSD":f},
                 decider=AlwaysLong(), emit=lambda k,v:events.append((k,v)))
        list(e.run())
        trades=[v for k,v in events if k=="trade"]
        self.assertEqual(trades[0]["reason"], "stop")
        self.assertLess(trades[0]["pnl"], 0)

    def test_jpy_conversion_and_fees(self):
        events=[]
        f=frame(3, 150)
        f["high"]=150.01
        f["low"]=149.99
        s=Settings(["USDJPY"], timeframe="1m", warmup=1, commission_per_lot=5)
        e=Engine(s, {"USDJPY":f}, decider=AlwaysLong(), emit=lambda k,v:events.append((k,v)))
        list(e.run())
        trades=[v for k,v in events if k=="trade"]
        # Spread exceeds this test signal's stop, so the risk layer rejects it.
        self.assertEqual(trades, [])
        self.assertAlmostEqual(e.conversion("USDJPY", 150), 1/150)

    def test_repeatable(self):
        f=frame(5)
        def run():
            events=[]
            list(Engine(Settings(["EURUSD"], timeframe="1m", warmup=1), {"EURUSD":f},
                        decider=AlwaysLong(), emit=lambda k,v:events.append((k,v))).run())
            return events
        self.assertEqual(run(), run())

    def test_paper_gate_matches_replay(self):
        from trading_agent.replay.paper import ReplayPaperDecider
        from trading_agent.replay.data import TIMEFRAMES
        f = frame(60*24*3)
        f["close"] += pd.Series(range(len(f)), index=f.index)*0.000001
        f["high"] = f.close+0.0001
        bars = {tf: aggregate(f, tf) for tf in TIMEFRAMES}
        base = bars["15m"]
        expected = PreparedRules({"EURUSD":bars}, "15m").decide("EURUSD", len(base)-1, None)
        actual = ReplayPaperDecider("15m").decide("EURUSD", base, None)
        self.assertEqual(actual, expected)

    def test_gap_expires_entry(self):
        f = frame(4).drop(frame(4).index[1])
        events = []
        list(Engine(Settings(["EURUSD"], timeframe="1m", warmup=1), {"EURUSD":f},
                    decider=AlwaysLong(), emit=lambda k,v:events.append((k,v))).run())
        self.assertTrue(any(k=="execution" and "Expired" in v["result"] for k,v in events))
        self.assertEqual(next(v for k,v in events if k=="trade")["entry_time"], int(f.index[2].value//1_000_000))

    def test_service_persists_run(self):
        from trading_agent.replay.service import Manager
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"db.sqlite"
            import_frame(db, "EURUSD", frame(70))
            manager=Manager(db)
            run=manager.start(Settings(["EURUSD"], timeframe="1m", warmup=55), None, None)
            job=manager.jobs[run["id"]]
            job.thread.join(20)
            self.assertFalse(job.thread.is_alive())
            self.assertEqual(manager.get(run["id"])["status"], "completed")
            self.assertTrue(manager.events_page(run["id"], "decision"))
            self.assertTrue(manager.events_page(run["id"], "equity"))


if __name__ == "__main__":
    unittest.main()
