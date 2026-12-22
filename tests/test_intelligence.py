import unittest
import json
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from dataclasses import asdict
from types import SimpleNamespace

import pandas as pd

from trading_agent.intelligence import IntelligenceConfig, MarketIntelligence
from trading_agent.intelligence.model import EvidenceBook
from trading_agent.intelligence.structure import Structure
from trading_agent.intelligence.liquidity import Liquidity, PeriodRanges
from trading_agent.intelligence.zones import Zones, DealingRange
from trading_agent.intelligence.regime import Regimes


def ms(t):
    return int(pd.Timestamp(t).value // 1_000_000)


def candles(values, start="2026-01-05 00:00Z"):
    values = list(map(float, values))
    idx = pd.date_range(start, periods=len(values), freq="min")
    return pd.DataFrame(dict(open=[v + (.2 if i % 2 else -.2) for i,v in enumerate(values)],
        high=[v+.5 for v in values], low=[v-.5 for v in values], close=values, volume=1.), index=idx)


def mirror(f):
    g = f.copy()
    g["open"], g["close"] = 200-f.open, 200-f.close
    g["high"], g["low"] = 200-f.low, 200-f.high
    return g


def config():
    return IntelligenceConfig(internal_left=1, internal_right=1, external_left=2,
        external_right=2, displacement_atr=.5, equal_tolerance=.01)


def end(f):
    return int(f.index[-1].value//1_000_000)+60_000


def fixture():
    return candles([100,101,104,102,101,103,106,104,102,100,98,100,102,104,108,
        105,102,99,95,98,101,105,110,107,104,101,96,100,105,112,108,103,98,94,
        100,106,114,108,102,96,90,96,104,112,120,110,100,90,85,95,105,115])


class StructureTests(unittest.TestCase):
    def test_confirmation_and_no_gap_pivots(self):
        f = candles([100, 102, 105, 102, 100, 99])
        e = MarketIntelligence(config())
        before = e.analyze("T", "1m", f, as_of=ms(f.index[3]))
        after = e.analyze("T", "1m", f, as_of=ms(f.index[5]))
        self.assertFalse(any(x["type"] == "swing_high" and x["metadata"]["level"] == "external"
                             for x in before["features"]))
        swings = [x for x in after["features"] if x["type"] == "swing_high"
                  and x["metadata"]["level"] == "external"]
        self.assertEqual(len(swings), 1)
        self.assertEqual(swings[0]["timestamp"], ms(f.index[5]))
        gap = f.drop(f.index[3])
        result = e.analyze("T", "1m", gap, as_of=end(f))
        self.assertFalse(any(x["type"] == "swing_high" and x["metadata"]["level"] == "external"
                             for x in result["features"]))

    def test_structure_breaks_and_displacement_both_directions(self):
        for f in (fixture(), mirror(fixture())):
            book = EvidenceBook("T", "1m")
            st = Structure(book, config())
            for i in range(len(f)):
                st.step(f, i, ms(f.index[i])+60_000, 1., [False]*len(f))
            events = book.select("bos", "choch", "mss")
            self.assertTrue(events)
            self.assertEqual({x.direction for x in events}, {"bullish", "bearish"})
            self.assertTrue(any(x.type == "choch" for x in events))
            # Force a displacement threshold above all bodies to isolate CHoCH.
            self.assertTrue(all(x.metadata["broken_swing"] in book.features for x in events))
            self.assertTrue(all(x.metadata["level"] in ("internal", "external") for x in events))
            self.assertTrue(all(x.metadata["break_price"] for x in events))

    def test_mss_requires_directional_displacement(self):
        for bearish in (False, True):
            book = EvidenceBook("T", "1m")
            st = Structure(book, config())
            side, direction = ("low", "bearish") if bearish else ("high", "bullish")
            f = candles([100,100])
            price = 99 if bearish else 101
            swing = book.add("swing_"+side, direction, 1, price, price, "fixture", "close",
                side, side=side, confirmed_index=0)
            st.pending["internal"].append(swing)
            st.trend["internal"] = "bullish" if bearish else "bearish"
            f.loc[f.index[1], ["open","high","low","close"]] = (
                [100,100.2,97.5,98] if bearish else [100,102.5,99.8,102])
            _, breaks = st.step(f, 1, 120000, 1., [False,False])
            self.assertEqual(breaks[0].type, "mss")
            self.assertEqual(breaks[0].direction, direction)
            self.assertEqual(book.features[swing.id].lifecycle, "broken")

    def test_classification_metadata_and_prefix_invariance(self):
        f = fixture()
        e = MarketIntelligence(config())
        full = e.analyze("T", "1m", f, as_of=end(f), include_history=True)
        self.assertTrue({"hh", "hl", "ll", "bos", "choch"} <= {x["type"] for x in full["features"]})
        for n in (5, 15, 28, 40):
            cutoff = ms(f.index[n])
            a = e.analyze("T", "1m", f, as_of=cutoff, include_history=True)
            b = e.analyze("T", "1m", f.iloc[:n], as_of=cutoff, include_history=True)
            self.assertEqual(a, b)
            self.assertEqual(a["history"], [x for x in full["history"] if x["updated_at"] <= cutoff])
        for x in full["history"]:
            self.assertTrue(all(x[k] for k in ("id","type","direction","timeframe","method",
                                               "confirmation","lifecycle","invalidation")))
            self.assertLessEqual(x["lower"], x["upper"])
            self.assertLessEqual(x["timestamp"], x["updated_at"])


class LiquidityTests(unittest.TestCase):
    def test_previous_day_expires_when_next_day_is_incomplete(self):
        book = EvidenceBook("T", "1m")
        liq = Liquidity(book, config())
        row = SimpleNamespace(high=101., low=99.)
        day = pd.date_range("2026-01-05", periods=1440, freq="min", tz="UTC")
        for t in day:
            liq.period_levels(ms(t), ms(t)+60000, row)
        previous = book.select("previous_day_high")[0]
        liq.period_levels(ms("2026-01-07 00:00Z"), ms("2026-01-07 00:01Z"), row)
        self.assertEqual(book.features[previous.id].lifecycle, "expired")

    def test_overnight_session_uses_trading_day_rollover(self):
        cal = dict(name="overnight", timezone="UTC", rollover="22:00",
                   weekly={"mon": [["23:00", "01:00"]]})
        ranges = PeriodRanges({"overnight": cal})
        f = candles(list(range(100, 220)), "2026-01-05 23:00Z")
        out = []
        for t, row in f.iterrows():
            out += ranges.step(ms(t), ms(t)+60000, row)
        high = [x for x in out if x[0] == "session_overnight_high"]
        self.assertEqual(len(high), 1)
        self.assertEqual(high[0][2], 219.5)

    def test_complete_week_and_missing_week(self):
        week = pd.date_range("2026-01-05", periods=10080, freq="min", tz="UTC")
        row = SimpleNamespace(high=101., low=99.)
        for missing in (False, True):
            ranges, out = PeriodRanges({}), []
            for i, t in enumerate(week):
                if missing and i == 500:
                    continue
                out += ranges.step(ms(t), ms(t)+60000, row)
            self.assertEqual(any(x[0] == "previous_week_high" for x in out), not missing)

    def test_equal_levels_touch_sweep_rejection_and_failure(self):
        for direction in ("bullish", "bearish"):
            book = EvidenceBook("T", "1m")
            liq = Liquidity(book, config())
            side = "high" if direction == "bullish" else "low"
            for i in range(2):
                swing = book.add("swing_"+side, direction, i+1, 100, 100, "fixture", "close",
                    i, side=side, level="internal")
                liq.step(SimpleNamespace(high=99,low=101,close=100), i+1, i, [swing])
            equal = book.select("equal_highs", "equal_lows")[0]
            def row(high, low, close):
                if direction == "bearish":
                    return SimpleNamespace(high=200-low, low=200-high, close=200-close)
                return SimpleNamespace(high=high,low=low,close=close)
            liq.step(row(100,98,99), 3, 2, [])
            self.assertEqual(book.features[equal.id].lifecycle, "touched")
            liq.step(row(102,98,99), 4, 3, [])
            self.assertEqual(book.features[equal.id].lifecycle, "swept")
            liq.step(row(99,96,97), 5, 4, [])
            self.assertEqual(book.features[equal.id].lifecycle, "rejected")

    def test_sweep_can_fail_without_rejection(self):
        book = EvidenceBook("T", "1m")
        liq = Liquidity(book, config())
        f = liq.level("buy_side_liquidity","bullish",100,1,("x",))
        liq.step(SimpleNamespace(high=102,low=98,close=99),2,1,[])
        liq.step(SimpleNamespace(high=103,low=99,close=101),3,2,[])
        self.assertEqual(book.features[f.id].lifecycle, "invalidated")

    def test_complete_day_week_and_named_session(self):
        cal = dict(name="short", timezone="UTC", weekly={"mon":[["00:00","00:02"]]})
        ranges = PeriodRanges({"short":cal})
        f = candles([100,101,102], "2026-01-05 00:00Z")
        out = []
        for t, r in f.iterrows():
            out += ranges.step(ms(t), ms(t)+60000, r)
        self.assertTrue(any(x[0] == "session_short_high" for x in out))
        # A missing minute makes the session range unusable.
        ranges = PeriodRanges({"short":cal})
        self.assertFalse(ranges.step(ms(f.index[1]), ms(f.index[1])+60000, f.iloc[1]))
        day = pd.date_range("2026-01-05", periods=1440, freq="min", tz="UTC")
        ranges = PeriodRanges({})
        out = []
        r = SimpleNamespace(high=101.,low=99.)
        for t in day:
            out += ranges.step(ms(t), ms(t)+60000, r)
        self.assertTrue(any(x[0] == "previous_day_high" and x[2] == 101 for x in out))
        self.assertFalse(any(x[0] == "previous_week_high" for x in out))


class ZoneTests(unittest.TestCase):
    def test_confirmed_pivot_supply_and_demand_invalidation(self):
        for bearish in (False, True):
            f = candles([100, 102, 105, 102, 100, 99, 98])
            if bearish:
                f = mirror(f)
            book = EvidenceBook("T", "1m")
            structure = Structure(book, config())
            zones = Zones(book, config())
            for i in range(5):
                swings, breaks = structure.step(f, i, ms(f.index[i])+60000, 1., [False]*len(f))
                zones.step(f, i, ms(f.index[i])+60000, swings, breaks)
            zone = book.select("demand" if bearish else "supply")[0]
            self.assertIn(zone.origin, book.features)
            # Close beyond the distal wick edge invalidates the confirmed zone.
            edge = zone.lower-1 if bearish else zone.upper+1
            f.loc[f.index[5], ["open","high","low","close"]] = [edge,edge+.5,edge-.5,edge]
            zones.step(f, 5, ms(f.index[5])+60000, [], [])
            self.assertEqual(book.features[zone.id].lifecycle, "invalidated")

    def test_fvg_partial_full_inversion_both_directions(self):
        f = candles([100,103,106,104,102,99])
        for data, direction in ((f,"bullish"), (mirror(f),"bearish")):
            book = EvidenceBook("T","1m")
            zones = Zones(book, config())
            # First three candles form a gap; later candles fill and close through it.
            for i in range(len(data)):
                zones.step(data,i,ms(data.index[i])+60000,[],[])
            gaps = [x for x in book.select("fvg") if x.direction == direction]
            self.assertTrue(gaps)
            self.assertEqual(gaps[0].lifecycle, "invalidated")
            revisions = [x for x in book.history if x.id == gaps[0].id]
            self.assertTrue(any(x.metadata["mitigation"] == "partial" for x in revisions))
            self.assertTrue(any(x.origin == gaps[0].id for x in book.select("inverse_fvg")))

    def test_full_mitigation_is_distinct_from_invalidation(self):
        f = candles([100,103,106,104,101,99])
        for data, direction in ((f, "bullish"), (mirror(f), "bearish")):
            book = EvidenceBook("T", "1m")
            zones = Zones(book, config())
            for i in range(5):
                zones.step(data, i, ms(data.index[i])+60000, [], [])
            gap = next(x for x in book.select("fvg") if x.direction == direction)
            self.assertEqual(gap.metadata["mitigation"], "full")
            self.assertEqual(gap.lifecycle, "mitigated")
            zones.step(data, 5, ms(data.index[5])+60000, [], [])
            self.assertEqual(book.features[gap.id].lifecycle, "invalidated")

    def test_order_blocks_breakers_and_mitigation(self):
        for bearish in (False, True):
            f = candles([100,101,103,102,104,100,97])
            if bearish:
                f = mirror(f)
            direction = "bearish" if bearish else "bullish"
            book = EvidenceBook("T","1m")
            pivot = book.add("swing_high", direction, ms(f.index[0])+60000, 100,100,
                "fixture","close","pivot",pivot_time=ms(f.index[0]))
            event = book.add("bos", direction, ms(f.index[3])+60000, 100,100,
                "fixture","history","break",broken_swing=pivot.id)
            # Set an opposite candle, followed by a retest and a close through its far edge.
            f.iloc[2, f.columns.get_loc("open")] = 104 if not bearish else 96
            f.iloc[2, f.columns.get_loc("high")] = 105 if not bearish else 97
            f.iloc[2, f.columns.get_loc("low")] = 102 if not bearish else 95
            zones = Zones(book, config())
            zones.step(f,3,ms(f.index[3])+60000,[],[event],False)
            ob = book.select("order_block")[0]
            self.assertEqual(ob.direction, direction)
            lo, hi = ob.lower, ob.upper
            f.iloc[4, f.columns.get_indexer(["open","high","low","close"])] = (
                [lo-1,hi,lo-2,lo-1] if bearish else [hi+1,hi+2,lo,hi+1])
            # Bearish retest must close below the lower boundary.
            if bearish:
                f.iloc[4, f.columns.get_indexer(["open","high","low","close"])] = [lo-1,hi,lo-2,lo-1]
            zones.step(f,4,ms(f.index[4])+60000,[],[],False)
            self.assertTrue(book.select("mitigation_block"))
            f.iloc[5, f.columns.get_indexer(["open","high","low","close"])] = (
                [hi+1,hi+2,lo,hi+1] if bearish else [lo-1,hi,lo-2,lo-1])
            zones.step(f,5,ms(f.index[5])+60000,[],[],False)
            self.assertEqual(book.features[ob.id].lifecycle, "invalidated")
            self.assertTrue(any(x.origin == ob.id for x in book.select("breaker_block")))

    def test_premium_discount_and_range_replacement(self):
        book = EvidenceBook("T","1m")
        high = book.add("swing_high","bearish",1,110,110,"fixture","close","h")
        low = book.add("swing_low","bullish",1,90,90,"fixture","close","l")
        d = DealingRange(book)
        for at, price, expected in ((2,105,"premium"),(3,95,"discount"),(4,100,"equilibrium")):
            d.step(high,low,price,at)
            self.assertEqual(book.select("premium_discount")[0].metadata["position"], expected)
        h2 = book.add("swing_high","bearish",5,120,120,"fixture","close","h2")
        d.step(h2,low,105,6)
        self.assertEqual(book.features[book.select("premium_discount")[0].id].lifecycle, "invalidated")


class RegimeAndSyncTests(unittest.TestCase):
    def test_reject_early_higher_close_and_outside_broker_session(self):
        f = candles([100], "2026-01-04 12:00Z")
        start = ms(f.index[0])
        f["close_ms"] = start + 60_000
        with self.assertRaises(ValueError):
            MarketIntelligence().analyze("T", "1h", f, as_of=start+120_000)
        f = f.drop(columns="close_ms")
        calendar = dict(name="weekday", timezone="UTC", weekly={"mon": [["09:00","17:00"]]})
        with self.assertRaises(ValueError):
            MarketIntelligence(calendar=calendar).analyze("T", "1m", f, as_of=start+60_000)

    def test_calendar_daily_validation_across_dst(self):
        from trading_agent.data.sessions import SessionCalendar
        from trading_agent.replay.sessions import aggregate_session
        from trading_agent.intelligence.engine import validate_calendar_bars
        cal = SessionCalendar(name="NY", timezone="America/New_York",
                              weekly={d: [["00:00","24:00"]] for d in ("sat","sun","mon")})
        for day, hours in (("2026-03-08",23), ("2026-11-01",25)):
            a, b = cal.trading_day(pd.Timestamp(day).date())
            self.assertEqual((b-a)//3_600_000, hours)
            idx = pd.date_range(pd.Timestamp(a,unit="ms",tz="UTC"), periods=hours*60, freq="min")
            f = pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=1.),index=idx)
            daily = aggregate_session(f,"1d",cal)
            self.assertEqual(len(daily), 1)
            validate_calendar_bars(daily, "1d", cal)
            invalid = daily.copy()
            invalid["close_ms"] -= 60_000
            with self.assertRaises(ValueError):
                validate_calendar_bars(invalid,"1d",cal)

    def test_volatility_expansion_and_contraction(self):
        f = candles([100+i*.1 for i in range(80)] +
                    [108+(i%2)*12 for i in range(35)] +
                    [108+(i%2)*.01 for i in range(100)])
        s = MarketIntelligence(config()).analyze("T", "1m", f, as_of=end(f))
        regimes = {x["metadata"]["regime"] for x in s["features"]
                   if x["type"] == "volatility_regime"}
        self.assertTrue({"high_volatility", "low_volatility", "normal"} <= regimes)

    def test_unobserved_invalid_prices_do_not_affect_snapshot(self):
        f = fixture()
        cutoff = ms(f.index[20]) + 30_000
        bad = f.copy()
        bad.loc[bad.index[20]:, "high"] = float("nan")
        e = MarketIntelligence(config())
        self.assertEqual(e.analyze("T", "1m", f, as_of=cutoff),
                         e.analyze("T", "1m", bad, as_of=cutoff))
        bad.loc[bad.index[19], "high"] = float("nan")
        with self.assertRaises(ValueError):
            e.analyze("T", "1m", bad, as_of=cutoff)

    def test_snapshot_cli_from_existing_database(self):
        from trading_agent.replay.data import import_frame
        from trading_agent.intelligence.__main__ import main
        f = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            db = str(Path(tmp) / "replay.sqlite")
            import_frame(db, "T", f)
            stream = StringIO()
            with redirect_stdout(stream):
                main(["--db", db, "--symbol", "T", "--as-of",
                      pd.Timestamp(end(f), unit="ms", tz="UTC").isoformat()])
            result = json.loads(stream.getvalue())
            self.assertEqual(result["symbol"], "T")
            self.assertEqual(result["timeframes"]["1m"]["last_close"], end(f))

    def test_regime_transitions_and_neutral(self):
        for sign in (1,-1):
            values = [100+sign*i*.5 for i in range(100)] + [100+sign*49.5]*50
            f = candles(values)
            e = MarketIntelligence(config())
            s = e.analyze("T","1m",f,as_of=end(f))
            regimes = [x for x in s["features"] if x["type"] == "market_regime"]
            self.assertTrue(any(x["metadata"]["regime"] == "strong_"+("bullish" if sign == 1 else "bearish")+"_trend"
                                for x in regimes))
            self.assertTrue(any(x["direction"] == "neutral" for x in regimes))
        f = candles([100+(i%2)*2 for i in range(100)])
        s = MarketIntelligence(config()).analyze("T","1m",f,as_of=end(f))
        self.assertTrue(any(x["metadata"].get("regime") == "ranging" for x in s["features"]))

    def test_higher_timeframes_never_use_unclosed_bars(self):
        frames = {}
        for tf, minutes in (("1m",1),("5m",5),("15m",15),("1h",60),("4h",240),("1d",1440)):
            f = candles([100+i*.3 for i in range(60)])
            f.index = pd.date_range("2025-01-01", periods=60, freq=f"{minutes}min", tz="UTC")
            frames[tf] = f
        cutoff = ms("2025-02-15 12:00Z")
        engine = MarketIntelligence(config())
        a = engine.snapshot("T", frames, as_of=cutoff, include_history=True)
        altered = {}
        for tf, f in frames.items():
            g = f.copy()
            future = g.index >= pd.Timestamp(cutoff, unit="ms", tz="UTC")
            g.loc[future, ["open","high","low","close"]] *= 2
            altered[tf] = g
        self.assertEqual(a, engine.snapshot("T", altered, as_of=cutoff, include_history=True))
        for context in a["timeframes"].values():
            self.assertTrue(context["last_close"] is None or context["last_close"] <= cutoff)

    def test_multi_timeframe_closed_only(self):
        f = fixture()
        e = MarketIntelligence(config())
        cutoff = ms(f.index[37])+30_000
        a = e.from_m1("T",f,as_of=cutoff,include_history=True)
        b = e.from_m1("T",f.iloc[:37],as_of=cutoff,include_history=True)
        self.assertEqual(a,b)
        self.assertEqual(set(a["timeframes"]), {"1m","5m","15m","1h","4h","1d"})
        for tf, data in a["timeframes"].items():
            for feature in data["history"]:
                self.assertEqual(feature["timeframe"], tf)
                self.assertLessEqual(feature["updated_at"], cutoff)
            if data["last_close"]:
                self.assertLessEqual(data["last_close"], cutoff)


if __name__ == "__main__":
    unittest.main()
