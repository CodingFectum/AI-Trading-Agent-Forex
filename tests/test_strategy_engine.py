import json
import random
import unittest
from dataclasses import asdict, replace

import pandas as pd

from trading_agent.intelligence import MarketIntelligence, IntelligenceConfig
from trading_agent.intelligence.model import EvidenceBook
from trading_agent.strategy_engine import (
    Direction, Status, StrategyConfig, StrategyContext, StrategyRegistry, replay_snapshots, SetupTimeline,
)
from trading_agent.strategy_engine.models import RegistryResult
from trading_agent.strategy_engine.strategies import STRATEGIES

AT = int(pd.Timestamp("2026-01-05T12:00:00Z").value // 1_000_000)
BAR = 900_000


def fixture(bear=False, zone_type="order_block", target=True):
    """Controlled Phase 2 evidence at a closed candle, with mirrored prices."""
    side, opposite = ("bearish", "bullish") if bear else ("bullish", "bearish")
    p = lambda x: 200-x if bear else x
    book = EvidenceBook("T", "15m")
    def add(kind, direction, stamp, lo, hi, key, **meta):
        a, b = sorted((p(lo), p(hi)))
        return book.add(kind, direction, stamp, a, b, "fixture", "structural close", key, **meta)
    broken = add("swing_low" if bear else "swing_high", opposite, AT-6*BAR,
                 99.8,99.8,"broken",level="external")
    book.revise(broken.id, AT-2*BAR, lifecycle="broken")
    add("swing_high" if bear else "swing_low", side, AT-6*BAR,98,98,"stop",level="external")
    sweep = add("buy_side_liquidity" if bear else "sell_side_liquidity", opposite,
                AT-8*BAR,98.8,98.8,"sweep",swept_at=AT-5*BAR,sweep_price=p(98.5))
    book.revise(sweep.id, AT-4*BAR, lifecycle="rejected", rejected_at=AT-4*BAR)
    book.add("choch",side,AT-3*BAR,p(99.8),p(99.8),"fixture","history","choch",
             level="external",broken_swing=broken.id,break_price=p(100),displacement=True)
    event = book.add("bos",side,AT-2*BAR,p(99.8),p(99.8),"fixture","history","bos",
                     level="external",broken_swing=broken.id,break_price=p(100),displacement=True)
    zone = add(zone_type, side, AT-BAR,99.5,99.9,"zone",origin=event.id,
               first_touch_at=AT,mitigation="partial",freshness="used",invalidated=False)
    book.revise(zone.id, AT, lifecycle="partial")
    rng = add("premium_discount","neutral",AT-2*BAR,98,104,"range",
        position="premium" if bear else "discount", midpoint=p(101),outside=False,position_since=AT-4*BAR)
    book.revise(rng.id, AT)
    add("market_regime",side,AT-10*BAR,100,100,"regime",
        regime="strong_" + side + "_trend")
    if target:
        add("sell_side_liquidity" if bear else "buy_side_liquidity", side, AT-7*BAR,102,102,"target")
    # Current candle retests 99.8 and closes directionally away from the zone.
    o,h,l,c = (p(99.8), max(p(100.2),p(99.7)), min(p(100.2),p(99.7)), p(100))
    bars = pd.DataFrame({"open":[p(99.7),o],"high":[p(100.1) if not bear else p(99.6),h],
        "low":[p(99.6) if not bear else p(100.1),l],"close":[p(99.95),c],"volume":[1.,1.]},
        index=pd.to_datetime([AT-2*BAR,AT-BAR],unit="ms",utc=True))
    earlier = bars.iloc[[0]].copy()
    earlier.index = pd.to_datetime([AT-3*BAR],unit="ms",utc=True)
    earlier["close"] = p(100)
    bars = pd.concat([earlier, bars])
    frames = {"15m":dict(symbol="T",timeframe="15m",as_of=AT,last_close=AT,
                         features=[asdict(f) for f in book.features.values()])}
    for tf in ("1h","4h","1d"):
        b = EvidenceBook("T",tf)
        if tf == "1h":
            b.add("bos",side,AT-4*BAR,100,100,"fixture","history","event",level="external")
        else:
            b.add("market_regime",side,AT-4*BAR,100,100,"fixture","changes","regime",
                  regime="strong_"+side+"_trend")
        frames[tf] = dict(symbol="T",timeframe=tf,as_of=AT,last_close=AT,
                          features=[asdict(f) for f in b.features.values()])
    snapshot = dict(symbol="T",as_of=AT,timeframes=frames)
    return bars, snapshot


def context(bear=False, **kwargs):
    bars, snap = fixture(bear, **kwargs)
    return StrategyContext.from_snapshot("T","15m",AT,bars,snap)


class StrategyTests(unittest.TestCase):
    def test_each_strategy_ignores_appended_future_candles(self):
        for bear in (False, True):
            for cls in STRATEGIES:
                bars, snap = fixture(bear, zone_type="fvg" if cls.id == "fvg_retracement" else "order_block")
                future = bars.iloc[[-1]].copy()
                future.index = pd.to_datetime([AT], unit="ms", utc=True)
                future[["open","high","low","close"]] *= 2
                a = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
                b = StrategyContext.from_snapshot("T","15m",AT,pd.concat([bars,future]),snap)
                with self.subTest(strategy=cls.id, bear=bear):
                    self.assertEqual(cls().evaluate(a,StrategyConfig()), cls().evaluate(b,StrategyConfig()))

    def test_real_phase_two_evidence_produces_traceable_setups(self):
        rng, prices = random.Random(43), [100.]
        for _ in range(240):
            prices.append(prices[-1] + rng.choice([-1,1])*rng.uniform(.05,.9))
        idx = pd.date_range("2026-01-05", periods=len(prices), freq="min", tz="UTC")
        bars = pd.DataFrame(dict(open=[v-.03 for v in prices], high=[v+.06 for v in prices],
                                 low=[v-.06 for v in prices], close=prices, volume=1.), index=idx)
        mi = MarketIntelligence(IntelligenceConfig(internal_left=1, internal_right=1,
                                                   external_left=2, external_right=2))
        registry = StrategyRegistry()
        for minute, strategy in ((33,"premium_discount_reversal"),(122,"order_block_breaker_retest")):
            clock = int(idx[minute].value//1_000_000)
            ctx = StrategyContext.from_frames("T","1m",clock,{"1m":bars},mi)
            result = next(r for r in registry.evaluate(ctx).results if r.strategy_id == strategy)
            self.assertEqual(result.status, Status.COMPLETE)
            ids = {f["id"] for f in ctx.features()}
            self.assertTrue(set(result.evidence_ids) <= ids)
            prefix = StrategyContext.from_frames("T","1m",clock,{"1m":bars.iloc[:minute]},mi)
            self.assertEqual(registry.evaluate(ctx), registry.evaluate(prefix))
        clock = int(idx[88].value//1_000_000)
        ctx = StrategyContext.from_frames("T","1m",clock,{"1m":bars},mi)
        breakout = next(r for r in StrategyRegistry({
            "market_structure_breakout":{"require_displacement":False}
        }).evaluate(ctx).results if r.strategy_id == "market_structure_breakout")
        self.assertEqual(breakout.status, Status.COMPLETE)

    def test_mandatory_conditions_and_terminal_states(self):
        cases = ((0, ("choch","bos")), (1, ("swing_low",)), (2, ("fvg",)),
                 (3, ("bos",)), (4, ("choch","sell_side_liquidity")),
                 (5, ("market_regime",)), (6, ("bos","choch")))
        for i, remove in cases:
            bars, snap = fixture(zone_type="fvg" if i == 2 else "order_block")
            frame = snap["timeframes"]["15m"]
            frame["features"] = [f for f in frame["features"] if f["type"] not in remove]
            ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
            with self.subTest(strategy=STRATEGIES[i].id):
                self.assertNotEqual(STRATEGIES[i]().evaluate(ctx, StrategyConfig()).status, Status.COMPLETE)
        bars, snap = fixture()
        for f in snap["timeframes"]["15m"]["features"]:
            if f["type"] == "bos":
                f["metadata"]["displacement"] = False
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertNotEqual(STRATEGIES[1]().evaluate(ctx, StrategyConfig()).status, Status.COMPLETE)
        self.assertEqual(STRATEGIES[1]().evaluate(ctx, StrategyConfig(require_displacement=False)).status,
                         Status.COMPLETE)

    def test_all_seven_bullish_and_bearish(self):
        for bear in (False, True):
            for cls in STRATEGIES:
                with self.subTest(strategy=cls.id, bear=bear):
                    ctx = context(bear, zone_type="fvg" if cls.id == "fvg_retracement" else "order_block")
                    result = cls().evaluate(ctx, StrategyConfig())
                    self.assertEqual(result.status, Status.COMPLETE, result)
                    self.assertEqual(result.direction, Direction.BEARISH if bear else Direction.BULLISH)
                    self.assertGreater(result.expected_risk_reward, 0)
                    self.assertEqual(result, cls().evaluate(ctx, StrategyConfig()))
                    self.assertEqual(json.loads(result.to_json())["status"], "COMPLETE")
                    all_ids = {f["id"] for fr in ctx.snapshot["timeframes"].values() for f in fr["features"]}
                    self.assertTrue(set(result.evidence_ids) <= all_ids)

    def test_missing_target_never_complete(self):
        for cls in STRATEGIES:
            with self.subTest(strategy=cls.id):
                r = cls().evaluate(context(target=False, zone_type="fvg" if cls.id == "fvg_retracement" else "order_block"), StrategyConfig())
                self.assertNotEqual(r.status, Status.COMPLETE)
                self.assertIn("Opposing structural liquidity target", r.conditions_missing)
                self.assertFalse(r.target_zones)

    def test_missing_evidence_and_invalidated_zones(self):
        bars, snap = fixture()
        for frame in snap["timeframes"].values():
            frame["features"] = []
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        for cls in STRATEGIES:
            self.assertNotEqual(cls().evaluate(ctx, StrategyConfig()).status, Status.COMPLETE)
        for cls, kind in ((STRATEGIES[2],"fvg"),(STRATEGIES[3],"order_block")):
            bars, snap = fixture(zone_type=kind)
            for f in snap["timeframes"]["15m"]["features"]:
                if f["type"] == kind:
                    f["lifecycle"] = "invalidated"
                    f["metadata"]["invalidated"] = True
            ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
            self.assertEqual(cls().evaluate(ctx, StrategyConfig()).status, Status.INVALIDATED)

    def test_breakout_invalidation_and_expiration(self):
        bars, snap = fixture()
        bars.loc[bars.index[-1], ["open","high","low","close"]] = [99.6,99.7,99.,99.2]
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertEqual(STRATEGIES[1]().evaluate(ctx,StrategyConfig()).status, Status.INVALIDATED)
        bars, snap = fixture()
        bars.loc[bars.index[-2], "close"] = 99.7
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertEqual(STRATEGIES[1]().evaluate(ctx,StrategyConfig()).status, Status.INVALIDATED)
        bars, snap = fixture()
        for f in snap["timeframes"]["15m"]["features"]:
            if f["type"] in ("bos","choch"):
                f["timestamp"] -= 50*BAR
                f["updated_at"] = f["timestamp"]
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertEqual(STRATEGIES[1]().evaluate(ctx,StrategyConfig()).status, Status.EXPIRED)

    def test_breaker_and_mitigation_require_origin_and_validity(self):
        for kind in ("breaker_block","mitigation_block"):
            bars, snap = fixture(zone_type=kind)
            ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
            self.assertEqual(STRATEGIES[3]().evaluate(ctx,StrategyConfig()).status, Status.COMPLETE)
            zone = next(f for f in snap["timeframes"]["15m"]["features"] if f["type"] == kind)
            zone["origin"] = "missing"
            ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
            self.assertNotEqual(STRATEGIES[3]().evaluate(ctx,StrategyConfig()).status, Status.COMPLETE)
            zone["lifecycle"] = "invalidated"
            ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
            self.assertEqual(STRATEGIES[3]().evaluate(ctx,StrategyConfig()).status, Status.INVALIDATED)

    def test_incomplete_and_watch(self):
        bars, snap = fixture(zone_type="fvg")
        for f in snap["timeframes"]["15m"]["features"]:
            if f["type"] == "buy_side_liquidity":
                f["lifecycle"] = "broken"
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertEqual(STRATEGIES[2]().evaluate(ctx,StrategyConfig()).status, Status.INCOMPLETE)
        bars, snap = fixture()
        for f in snap["timeframes"]["15m"]["features"]:
            if f["type"] in ("bos","choch"):
                f["confirmation"] = "unconfirmed"
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertEqual(STRATEGIES[0]().evaluate(ctx,StrategyConfig()).status, Status.INCOMPLETE)

    def test_sweep_without_rejection_and_conflicting_context(self):
        bars, snap = fixture()
        for f in snap["timeframes"]["15m"]["features"]:
            if "swept_at" in f["metadata"]:
                f["lifecycle"] = "swept"
                f["metadata"].pop("rejected_at")
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        self.assertNotEqual(STRATEGIES[0]().evaluate(ctx,StrategyConfig()).status, Status.COMPLETE)
        snap["timeframes"]["4h"]["features"][0]["direction"] = "bearish"
        ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        for policy in ("WATCH","INCOMPLETE","NO_SETUP"):
            self.assertEqual(STRATEGIES[6]().evaluate(ctx,StrategyConfig(conflict_policy=policy)).status,
                             Status(policy))

    def test_future_evidence_rejected(self):
        bars, snap = fixture()
        snap["timeframes"]["15m"]["features"][0]["updated_at"] = AT+1
        with self.assertRaises(ValueError):
            StrategyContext.from_snapshot("T","15m",AT,bars,snap)
        bars, snap = fixture()
        snap["as_of"] = AT+1
        with self.assertRaises(ValueError):
            StrategyContext.from_snapshot("T","15m",AT,bars,snap)

    def test_registry_independence_and_errors(self):
        registry = StrategyRegistry({"fvg_retracement":{"enabled":False}})
        results = registry.evaluate(context())
        self.assertEqual(len(results.results), 6)
        self.assertFalse(results.errors)
        self.assertGreater(sum(r.status == Status.COMPLETE for r in results.results), 1)
        class Broken:
            def evaluate(self, ctx, cfg):
                raise RuntimeError("fixture failure")
        registry.strategies["market_structure_breakout"] = Broken()
        results = registry.evaluate(context())
        self.assertEqual(len(results.results), 5)
        self.assertEqual(results.errors[0].strategy_id, "market_structure_breakout")
        self.assertEqual(results.errors[0].error_type, "RuntimeError")

    def test_setup_timeline_tracks_transitions_without_ranking(self):
        result = STRATEGIES[2]().evaluate(context(zone_type="fvg"), StrategyConfig())
        timeline = SetupTimeline()
        watch = replace(result, status=Status.WATCH, conditions_missing=("Confirmation",))
        first = timeline.record("T","15m",AT,RegistryResult((watch,), ()))
        self.assertEqual(first[0].current, Status.WATCH)
        complete = replace(result, evaluation_timestamp=AT+BAR)
        second = timeline.record("T","15m",AT+BAR,RegistryResult((complete,), ()))
        self.assertEqual((second[0].previous,second[0].current), (Status.WATCH,Status.COMPLETE))
        absent = replace(complete, evaluation_timestamp=AT+2*BAR, setup_id=None, status=Status.NO_SETUP)
        last = timeline.record("T","15m",AT+2*BAR,RegistryResult((absent,), ()))
        self.assertEqual(last[0].current, Status.EXPIRED)
        with self.assertRaises(ValueError):
            timeline.record("T","15m",AT+2*BAR,RegistryResult((), ()))

    def test_configuration_validation(self):
        for config in ({"lookback_bars":0},{"conflict_policy":"COMPLETE"},{"enabled":1},
                       {"higher_timeframes":("bad",)}):
            with self.assertRaises((TypeError,ValueError)):
                StrategyConfig(**config)
        with self.assertRaises(ValueError):
            StrategyRegistry({"unknown":{}})
        with self.assertRaises(TypeError):
            StrategyRegistry({"fvg_retracement":{"unknown":1}})

    def test_actual_intelligence_prefix_and_replay(self):
        idx = pd.date_range("2026-01-05",periods=120,freq="min",tz="UTC")
        vals = [100 + i*.04 + (i%12 if i%24 < 12 else 24-i%24)*.25 for i in range(len(idx))]
        bars = pd.DataFrame(dict(open=vals,high=[v+.3 for v in vals],low=[v-.3 for v in vals],
                                 close=vals,volume=1.),index=idx)
        mi = MarketIntelligence(IntelligenceConfig(internal_left=1,internal_right=1,
                                                   external_left=2,external_right=2))
        clock = int(idx[90].value//1_000_000)
        registry = StrategyRegistry()
        a = StrategyContext.from_frames("T","1m",clock,{"1m":bars},mi)
        b = StrategyContext.from_frames("T","1m",clock,{"1m":bars.iloc[:90]},mi)
        self.assertEqual(registry.evaluate(a),registry.evaluate(b))
        changed = bars.copy()
        changed.iloc[90:, :4] *= 2
        c = StrategyContext.from_frames("T","1m",clock,{"1m":changed},mi)
        self.assertEqual(registry.evaluate(a),registry.evaluate(c))
        legacy = StrategyContext.from_frames("T","1m",clock,{"1m":bars,"30m":bars},mi)
        self.assertEqual(registry.evaluate(a),registry.evaluate(legacy))
        clocks = [int(idx[i].value//1_000_000) for i in (60,75)]
        self.assertEqual(list(replay_snapshots("T","1m",{"1m":bars},clocks,mi,registry)),
                         list(replay_snapshots("T","1m",{"1m":bars},clocks,mi,registry)))
        with self.assertRaises(ValueError):
            list(replay_snapshots("T","1m",{"1m":bars},clocks[::-1],mi,registry))


if __name__ == "__main__":
    unittest.main()
