import copy
import json
import unittest
from dataclasses import asdict, replace

from trading_agent.strategy_engine import Direction, Status, StrategyConfig
from trading_agent.strategy_engine.models import EvidenceReference, stable_id
from trading_agent.strategy_engine.strategies import STRATEGIES
from trading_agent.signal_engine import (
    SignalEngine, SignalConfig, SignalInput, Instrument, SessionEvidence, State,
    Priority, LifecycleEvent, EligibilityValidator, StateMachine, replay_signals,
)
from trading_agent.signal_engine.evidence import EvidenceIndex
from trading_agent.signal_engine.confluence import ConfluenceEvaluator
from trading_agent.signal_engine.models import CATEGORIES
from test_strategy_engine import fixture, AT, BAR
from trading_agent.strategy_engine import StrategyContext


def make(bear=False, symbol="T", at=AT):
    bars, snap = fixture(bear, zone_type="fvg")
    ctx = StrategyContext.from_snapshot("T","15m",AT,bars,snap)
    r = STRATEGIES[2]().evaluate(ctx,StrategyConfig())
    ids = {f["id"]:stable_id(symbol,f["id"]) for fr in snap["timeframes"].values() for f in fr["features"]}
    def remap(obj):
        if isinstance(obj,str): return ids.get(obj,obj)
        if isinstance(obj,dict): return {k:remap(v) for k,v in obj.items()}
        if isinstance(obj,list): return [remap(v) for v in obj]
        return obj
    snap = remap(snap)
    snap["symbol"], snap["as_of"] = symbol,at
    for fr in snap["timeframes"].values():
        fr["symbol"],fr["as_of"],fr["last_close"] = symbol,at,at
    r = replace(r,symbol=symbol,evaluation_timestamp=at,setup_id=stable_id(symbol,r.setup_id),
                setup_anchor_id=ids[r.setup_anchor_id],
                evidence_ids=tuple(ids[i] for i in r.evidence_ids),
                evidence_refs=tuple(replace(x,id=ids[x.id]) for x in r.evidence_refs),
                target_zones=tuple(replace(t,evidence_id=ids[t.evidence_id]) for t in r.target_zones))
    return SignalInput(r,snap,Instrument(symbol,.01,("15m",)))


def loose(**kwargs):
    return SignalConfig(low_threshold=0,standard_threshold=50,high_threshold=80,**kwargs)


def corrupt(result, **fields):
    # Simulate a malformed external producer bypassing the Phase 3 constructor.
    r = copy.copy(result)
    for k,v in fields.items(): object.__setattr__(r,k,v)
    return r


def feature(item, kind):
    return next(f for f in item.snapshot["timeframes"]["15m"]["features"] if f["type"] == kind)


def update_ref(r, f):
    return replace(r,evidence_refs=tuple(replace(x,revision_at=f["updated_at"],lifecycle=f["lifecycle"])
                                         if x.id == f["id"] else x for x in r.evidence_refs))


def add_feature(item, kind, direction, key, *, origin=None, lifecycle="active", metadata=None):
    f = dict(id=stable_id(item.strategy.symbol,kind,key),type=kind,direction=direction,timeframe="15m",
             timestamp=AT-2*BAR,updated_at=AT-2*BAR,lower=99.5,upper=99.9,method="fixture",
             confirmation="confirmed",lifecycle=lifecycle,invalidation="fixture",origin=origin,
             metadata=metadata or {})
    item.snapshot["timeframes"]["15m"]["features"].append(f)
    return f


def with_ref(r, f):
    ref = EvidenceReference(f["id"],f["timeframe"],f["type"],f["timestamp"],f["updated_at"],f["lifecycle"])
    return replace(r,evidence_ids=(*r.evidence_ids,f["id"]),evidence_refs=(*r.evidence_refs,ref))


class EligibilityTests(unittest.TestCase):
    def test_both_directions_and_gates(self):
        validator = EligibilityValidator()
        for bear in (False,True):
            item = make(bear)
            gate,_ = validator.validate(item,AT,loose())
            self.assertTrue(gate.passed,gate)
            cases = [
                ({"preferred_entry":None,"entry_zone":None},"MISSING_ENTRY"),
                ({"stop_loss":None},"MISSING_STOP_LOSS"),
                ({"target_zones":()},"MISSING_TARGET"),
                ({"expected_risk_reward":.1},"INVALID_RISK_REWARD"),
                ({"invalidation_condition":None},"MISSING_STRUCTURAL_INVALIDATION"),
                ({"status":Status.EXPIRED},"SETUP_EXPIRED"),
                ({"status":Status.INVALIDATED},"SETUP_INVALIDATED"),
            ]
            for fields,reason in cases:
                bad = replace(item,strategy=corrupt(item.strategy,**fields))
                gate,_ = validator.validate(bad,AT,loose())
                self.assertIn(reason,gate.reasons)
                self.assertFalse(gate.passed)
            gate,_ = validator.validate(item,AT,loose(),{item.strategy.setup_id})
            self.assertIn("ENTRY_ALREADY_CONSUMED",gate.reasons)

    def test_future_unconfirmed_missing_and_expired(self):
        item = make()
        f = feature(item,"fvg")
        f["confirmation"] = "unconfirmed"
        gate,_ = EligibilityValidator().validate(item,AT,loose())
        self.assertIn("UNCONFIRMED_EVIDENCE",gate.reasons)
        f["confirmation"] = "confirmed"
        f["updated_at"] = AT+1
        gate,_ = EligibilityValidator().validate(item,AT,loose())
        self.assertIn("FUTURE_DATA_REFERENCE",gate.reasons)
        f["updated_at"] = AT
        f["lifecycle"] = "invalidated"
        item = replace(item,strategy=update_ref(item.strategy,f))
        gate,_ = EligibilityValidator().validate(item,AT,loose())
        self.assertIn("SETUP_INVALIDATED",gate.reasons)
        item = make()
        gate,_ = EligibilityValidator().validate(item,AT,loose(ttl_bars=1))
        self.assertIn("SETUP_EXPIRED",gate.reasons)
        item.snapshot["timeframes"]["15m"]["features"] = []
        gate,_ = EligibilityValidator().validate(item,AT,loose())
        self.assertIn("MISSING_EVIDENCE",gate.reasons)

    def test_invalid_instrument_and_future_session(self):
        item = make()
        bad = replace(item,instrument=Instrument("OTHER",.01,("15m",)),
                      session=SessionEvidence("s","T","15m",AT+1,AT+BAR,"London",True))
        gate,_ = EligibilityValidator().validate(bad,AT,loose())
        self.assertIn("INVALID_INSTRUMENT_TIMEFRAME",gate.reasons)
        self.assertIn("FUTURE_DATA_REFERENCE",gate.reasons)

    def test_mandatory_gate_overrides_score(self):
        item = make()
        bad = replace(item,strategy=corrupt(item.strategy,stop_loss=None))
        batch = SignalEngine(loose()).evaluate([bad],at=AT)
        self.assertEqual(batch.signals[0].status,State.REJECTED)
        self.assertIsNone(batch.signals[0].rank)
        self.assertIn("MISSING_STOP_LOSS",batch.decisions[0].eligibility.reasons)

    def test_nonfinite_risk_is_rejected_and_serializable(self):
        item = make()
        item = replace(item,strategy=corrupt(item.strategy,expected_risk_reward=float("nan")))
        batch = SignalEngine(loose()).evaluate([item],at=AT)
        self.assertIn("INVALID_RISK_REWARD",batch.decisions[0].eligibility.reasons)
        self.assertEqual(batch.signals[0].status,State.REJECTED)
        self.assertIsNone(json.loads(batch.to_json())["source_results"][0]["expected_risk_reward"])


class ScoringTests(unittest.TestCase):
    def test_weights_deduplicate_lineage_and_explain(self):
        item = make()
        bos = feature(item,"bos")
        item = replace(item,strategy=with_ref(item.strategy,bos))
        # The zone originates from this BOS, so it cannot independently add points.
        weights = {k:0 for k in CATEGORIES}
        weights.update(structure=40,entry_zone=30,regime=30)
        cfg = loose(weights=tuple(weights.items()))
        idx = EvidenceIndex(item.snapshot,"T",AT)
        score = ConfluenceEvaluator().evaluate(item,idx,AT,cfg)
        self.assertEqual(score.value,70)
        self.assertTrue(any(e.reason.startswith("Duplicate") for e in score.evidence))
        self.assertAlmostEqual(sum(e.contribution for e in score.evidence),70)

    def test_missing_and_conflicting_context(self):
        item = make()
        for tf in ("4h","1d"):
            item.snapshot["timeframes"][tf]["features"][0]["direction"] = "bearish"
        cfg = loose()
        idx = EvidenceIndex(item.snapshot,"T",AT)
        score = ConfluenceEvaluator().evaluate(item,idx,AT,cfg)
        self.assertTrue(score.conflicts)
        self.assertTrue(any(e.contribution < 0 for e in score.evidence))
        batch = SignalEngine(cfg).evaluate([item],at=AT)
        self.assertEqual(batch.signals[0].status,State.WATCH)
        self.assertIn("CONFLICTING_DIRECTION",batch.signals[0].rejection_reasons)
        empty = make()
        empty.snapshot["timeframes"] = {"15m":empty.snapshot["timeframes"]["15m"]}
        a = ConfluenceEvaluator().evaluate(empty,EvidenceIndex(empty.snapshot,"T",AT),AT,cfg)
        b = ConfluenceEvaluator().evaluate(make(),EvidenceIndex(make().snapshot,"T",AT),AT,cfg)
        self.assertLess(a.value,b.value)

    def test_session_and_weight_normalization(self):
        item = make()
        item = replace(item,session=SessionEvidence("session-id","T","15m",AT-BAR,AT+BAR,"London",True))
        weights = tuple((k, 1 if k == "session" else 0) for k in CATEGORIES)
        score = ConfluenceEvaluator().evaluate(item,EvidenceIndex(item.snapshot,"T",AT),AT,loose(weights=weights))
        self.assertEqual(score.value,100)
        self.assertEqual(score.completeness,1)
        self.assertEqual(next(e for e in score.evidence if e.evidence_id == "session-id").contribution,100)
        with self.assertRaises(ValueError): SignalConfig(weights=tuple((k,0) for k in CATEGORIES))


class GroupingTests(unittest.TestCase):
    def test_duplicates_are_grouped_without_extra_credit(self):
        item = make()
        second = replace(item,strategy=replace(item.strategy,strategy_id="order_block_breaker_retest",
                                               strategy_name="Order Block",setup_id="second"))
        batch = SignalEngine(loose()).evaluate([second,item],at=AT)
        self.assertEqual(len(batch.signals),1)
        self.assertEqual(batch.overlaps[0].kind,"DUPLICATE")
        self.assertEqual(set(batch.signals[0].source_setup_ids),{item.strategy.setup_id,"second"})
        self.assertEqual(len(batch.source_results),2)
        single = SignalEngine(loose()).evaluate([item],at=AT).signals[0]
        self.assertEqual(batch.signals[0].quality_score,single.quality_score)

    def test_independent_roots_and_different_conditions(self):
        item = make()
        bos = feature(item,"bos")
        sweep = feature(item,"sell_side_liquidity")
        first = with_ref(with_ref(item.strategy,bos),sweep)
        imbalance = add_feature(item,"price_imbalance","bullish","imbalance")
        zone = add_feature(item,"fvg","bullish","other-zone",origin=imbalance["id"],lifecycle="partial")
        zone["lower"],zone["upper"] = first.entry_zone.lower,first.entry_zone.upper
        old_zone = feature(item,"fvg")
        refs = tuple(x for x in first.evidence_refs if x.id not in (old_zone["id"],sweep["id"]))
        second = replace(first,strategy_id="trend_pullback_continuation",strategy_name="Trend",
                         setup_id="second",setup_anchor_id=zone["id"],setup_created_at=zone["timestamp"],
                         evidence_ids=tuple(x.id for x in refs),evidence_refs=refs)
        second = with_ref(second,zone)
        a,b = replace(item,strategy=first),replace(item,strategy=second)
        batch = SignalEngine(loose()).evaluate([a,b],at=AT)
        self.assertEqual(len(batch.signals),1)
        self.assertEqual(batch.overlaps[0].kind,"INDEPENDENT_CONFIRMATION")
        self.assertTrue(any(e.category == "strategy_agreement" and e.contribution > 0
                            for e in batch.signals[0].score_breakdown))
        b = replace(b,strategy=replace(second,invalidation_condition="Different structural stop rule"))
        batch = SignalEngine(loose()).evaluate([a,b],at=AT)
        self.assertEqual(len(batch.signals),2)
        self.assertEqual(batch.overlaps[0].kind,"RELATED")

    def test_opposing_setups_never_resolve_by_score(self):
        bull,bear = make(),make(True)
        old_ids = {f["id"]:stable_id("bear",f["id"]) for fr in bear.snapshot["timeframes"].values()
                   for f in fr["features"]}
        def remap(value):
            if isinstance(value,str): return old_ids.get(value,value)
            if isinstance(value,dict): return {k:remap(v) for k,v in value.items()}
            if isinstance(value,list): return [remap(v) for v in value]
            return value
        bs = remap(bear.snapshot)
        br = replace(bear.strategy,setup_id="bear-setup",setup_anchor_id=old_ids[bear.strategy.setup_anchor_id],
            evidence_ids=tuple(old_ids[i] for i in bear.strategy.evidence_ids),
            evidence_refs=tuple(replace(r,id=old_ids[r.id]) for r in bear.strategy.evidence_refs),
            target_zones=tuple(replace(t,evidence_id=old_ids[t.evidence_id]) for t in bear.strategy.target_zones))
        for tf,frame in bs["timeframes"].items():
            bull.snapshot["timeframes"][tf]["features"].extend(
                f for f in frame["features"] if f["type"] != "market_regime")
        bear = replace(bear,strategy=br,snapshot=bull.snapshot)
        batch = SignalEngine(loose()).evaluate([bull,bear],at=AT)
        self.assertEqual(len(batch.signals),2)
        self.assertTrue(all(s.status == State.WATCH and s.rank is None for s in batch.signals))
        self.assertTrue(any(o.kind == "CONFLICTING" for o in batch.overlaps))


class LifecycleTests(unittest.TestCase):
    def test_qualify_activate_trigger_and_no_repeat(self):
        item = make()
        anchor = item.strategy.setup_anchor_id
        events = (LifecycleEvent(item.strategy.setup_id,AT,"ACTIVATE",(anchor,),"Activation confirmed"),
                  LifecycleEvent(item.strategy.setup_id,AT,"TRIGGER",(anchor,),"Entry close observed",
                                 item.strategy.preferred_entry))
        engine = SignalEngine(loose())
        batch = engine.evaluate([item],at=AT,events=events)
        self.assertEqual(batch.signals[0].status,State.TRIGGERED,batch.event_errors)
        self.assertEqual([t.current for t in batch.transitions],
                         [State.DETECTED,State.QUALIFIED,State.ACTIVE,State.TRIGGERED])
        self.assertEqual(batch,engine.evaluate([item,item],at=AT,events=events[::-1]))
        later = make(at=AT+BAR)
        again = engine.evaluate([later],at=AT+BAR)
        self.assertFalse(again.transitions)
        self.assertIn("ENTRY_ALREADY_CONSUMED",again.decisions[0].eligibility.reasons)
        self.assertEqual(again.signals[0].status,State.TRIGGERED)

    def test_invalid_transition_and_trigger_price(self):
        item = make()
        engine = SignalEngine(loose())
        event = LifecycleEvent(item.strategy.setup_id,AT,"TRIGGER",(item.strategy.setup_anchor_id,),"Too early",
                               item.strategy.preferred_entry)
        batch = engine.evaluate([item],at=AT,events=(event,))
        self.assertTrue(batch.event_errors[0].startswith("INVALID_TRANSITION"))
        self.assertEqual(batch.signals[0].status,State.QUALIFIED)
        later = make(at=AT+BAR)
        with self.assertRaises(ValueError):
            LifecycleEvent(later.strategy.setup_id,AT+BAR,"TRIGGER",(later.strategy.setup_anchor_id,),
                           "Bad price",float("nan"))

    def test_expiry_invalidation_and_cancel(self):
        item = make()
        engine = SignalEngine(loose(ttl_bars=3))
        first = engine.evaluate([item],at=AT)
        self.assertEqual(first.signals[0].status,State.QUALIFIED)
        expired = engine.evaluate([],at=AT+4*BAR)
        self.assertEqual(expired.signals[0].status,State.EXPIRED)
        engine = SignalEngine(loose())
        bad = replace(item,strategy=corrupt(item.strategy,status=Status.INVALIDATED))
        self.assertEqual(engine.evaluate([bad],at=AT).signals[0].status,State.INVALIDATED)
        engine = SignalEngine(loose())
        event = LifecycleEvent(item.strategy.setup_id,AT,"CANCEL",(item.strategy.setup_anchor_id,),"Manual cancellation")
        self.assertEqual(engine.evaluate([item],at=AT,events=(event,)).signals[0].status,State.CANCELLED)

    def test_state_machine_rejects_terminal_and_duplicate_transitions(self):
        signal = SignalEngine(loose()).evaluate([make()],at=AT).signals[0]
        machine = StateMachine()
        with self.assertRaises(ValueError): machine.transition(signal,State.QUALIFIED,AT,"x",(),"duplicate")
        cancelled,_ = machine.transition(signal,State.CANCELLED,AT,"x",(),"cancel")
        with self.assertRaises(ValueError): machine.transition(cancelled,State.ACTIVE,AT,"x",(),"invalid")

    def test_invalidation_precedes_activation_and_requires_evidence(self):
        engine = SignalEngine(loose())
        first = make()
        engine.evaluate([first],at=AT)
        item = make(at=AT+BAR)
        br = add_feature(item,"mss","bearish","new-break",metadata={"break_price":98.})
        br["timestamp"] = br["updated_at"] = AT+BAR
        event = LifecycleEvent(item.strategy.setup_id,AT+BAR,"INVALIDATE",(br["id"],),
                               "Structural close through stop",98.)
        activation = LifecycleEvent(item.strategy.setup_id,AT+BAR,"ACTIVATE",
                                     (item.strategy.setup_anchor_id,),"Activate")
        batch = engine.evaluate([item],at=AT+BAR,events=(activation,event))
        self.assertEqual(batch.signals[0].status,State.INVALIDATED)
        self.assertTrue(batch.signals[0].invalidation_reasons)
        self.assertTrue(batch.event_errors)
        engine = SignalEngine(loose())
        false = LifecycleEvent(first.strategy.setup_id,AT,"INVALIDATE",
                               (first.strategy.setup_anchor_id,),"Unverified price",1.)
        batch = engine.evaluate([first],at=AT,events=(false,))
        self.assertEqual(batch.signals[0].status,State.QUALIFIED)
        self.assertTrue(batch.event_errors[0].startswith("INVALIDATION_NOT_CONFIRMED"))

    def test_shared_opportunity_invalidation_is_not_hidden_by_valid_member(self):
        engine = SignalEngine(loose())
        def pair(at):
            a = make(at=at)
            b = replace(a,strategy=replace(a.strategy,strategy_id="order_block_breaker_retest",
                                           setup_id="second"))
            return a,b
        engine.evaluate(pair(AT),at=AT)
        a,b = pair(AT+BAR)
        b = replace(b,strategy=corrupt(b.strategy,status=Status.INVALIDATED))
        batch = engine.evaluate([a,b],at=AT+BAR)
        self.assertEqual(len(batch.signals),1)
        self.assertEqual(batch.signals[0].status,State.INVALIDATED)
        self.assertIsNone(batch.signals[0].rank)

    def test_session_gate_and_consumption(self):
        item = make()
        cfg = loose(require_open_session=True)
        gate,_ = EligibilityValidator().validate(item,AT,cfg)
        self.assertIn("SESSION_NOT_OPEN_OR_UNVERIFIED",gate.reasons)
        item = replace(item,session=SessionEvidence("s","T","15m",AT-BAR,AT+BAR,"London",True))
        engine = SignalEngine(cfg)
        self.assertEqual(engine.evaluate([item],at=AT).signals[0].status,State.QUALIFIED)
        batch = engine.evaluate([],at=AT+1,consumed_setup_ids=(item.strategy.setup_id,))
        self.assertEqual(batch.signals[0].status,State.CANCELLED)

    def test_replay_ranking_and_clock(self):
        a,b = make(symbol="EURUSD"),make(symbol="GBPUSD")
        batches = [(AT,[b,a],()),(AT+BAR,[make(symbol="EURUSD",at=AT+BAR)],())]
        first = list(replay_signals(batches,SignalEngine(loose())))
        second = list(replay_signals(batches,SignalEngine(loose())))
        self.assertEqual(first,second)
        self.assertEqual(len(first[0].signals),2)
        self.assertEqual(sorted(s.rank for s in first[0].signals),[1,2])
        reverse = SignalEngine(loose()).evaluate([a,b],at=AT)
        self.assertEqual(first[0],reverse)
        self.assertEqual(json.loads(reverse.to_json())["timestamp"],AT)
        engine = SignalEngine(loose())
        engine.evaluate([a],at=AT)
        with self.assertRaises(ValueError): engine.evaluate([b],at=AT)
        with self.assertRaises(ValueError): engine.evaluate([],at=AT-1)


class IntegratedPipelineTests(unittest.TestCase):
    def test_real_phase_two_three_four_prefix(self):
        import random
        import pandas as pd
        from trading_agent.intelligence import MarketIntelligence, IntelligenceConfig
        from trading_agent.strategy_engine import StrategyRegistry
        rng, prices = random.Random(43), [100.]
        for _ in range(240):
            prices.append(prices[-1] + rng.choice([-1,1])*rng.uniform(.05,.9))
        idx = pd.date_range("2026-01-05", periods=len(prices), freq="min", tz="UTC")
        bars = pd.DataFrame(dict(open=[v-.03 for v in prices], high=[v+.06 for v in prices],
            low=[v-.06 for v in prices], close=prices, volume=1.), index=idx)
        mi = MarketIntelligence(IntelligenceConfig(internal_left=1, internal_right=1,
                                                   external_left=2, external_right=2))
        clock = int(idx[122].value//1_000_000)
        def inputs(frame):
            ctx = StrategyContext.from_frames("T","1m",clock,{"1m":frame},mi)
            results = StrategyRegistry().evaluate(ctx).results
            return [SignalInput(r,ctx.snapshot,Instrument("T",.01,("1m",))) for r in results]
        full, prefix = inputs(bars), inputs(bars.iloc[:122])
        self.assertEqual(full,prefix)
        a = SignalEngine(loose(min_rr=0)).evaluate(full,at=clock)
        b = SignalEngine(loose(min_rr=0)).evaluate(prefix,at=clock)
        self.assertEqual(a,b)
        decision = next(d for d in a.decisions if d.strategy_id == "order_block_breaker_retest")
        self.assertTrue(decision.eligibility.passed,decision)
        self.assertTrue(any(s.status == State.QUALIFIED for s in a.signals))

if __name__ == "__main__":
    unittest.main()
