"""Deterministic batch signal evaluation and replay-clock lifecycle management."""
from dataclasses import asdict, replace
import math

from trading_agent.strategy_engine.core import MS
from trading_agent.strategy_engine.models import Direction, Status, stable_id, StrategyResult
from .models import (SignalConfig, SignalInput, Signal, SignalBatch, State, Priority,
                     EligibilityDecision, Eligibility, LifecycleEvent)
from .eligibility import EligibilityValidator
from .confluence import ConfluenceEvaluator
from .grouping import OpportunityGroups, signature, compare
from .lifecycle import StateMachine, TERMINAL


def input_key(item):
    r = item.strategy
    return (r.symbol, r.timeframe, r.setup_id or "", r.strategy_id)


def digest_value(value):
    if isinstance(value,float) and not math.isfinite(value):
        return {"__nonfinite__":str(value)}
    if isinstance(value,dict): return {k:digest_value(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)): return [digest_value(v) for v in value]
    return value


class SignalEngine:
    """One monotonic replay stream. No wall clock or execution side effects."""
    def __init__(self, config=None, overrides=None):
        self.config = config or SignalConfig()
        if not isinstance(self.config, SignalConfig):
            raise TypeError("Expected SignalConfig")
        self.overrides = {}
        for key, value in (overrides or {}).items():
            if not isinstance(key, tuple) or len(key) != 2 or key[1] not in MS:
                raise ValueError("Override keys must be (symbol, timeframe)")
            self.overrides[key] = SignalConfig.from_mapping(value) if isinstance(value, dict) else value
            if not isinstance(self.overrides[key], SignalConfig):
                raise TypeError("Invalid signal configuration")
        self.validator, self.confluence, self.machine = EligibilityValidator(), ConfluenceEvaluator(), StateMachine()
        self.groups = OpportunityGroups()
        self.records = {}
        self.consumed = set()
        self.last_at = None
        self.last_digest = None
        self.last_batch = None
        self.event_ids = set()
        self.transition_ids = set()

    def policy(self, r):
        return self.overrides.get((r.symbol,r.timeframe), self.config)

    @staticmethod
    def priority(score, cfg, conflict):
        if conflict or score.value < cfg.low_threshold:
            return Priority.WATCH
        if score.value >= cfg.high_threshold: return Priority.HIGH_PRIORITY
        if score.value >= cfg.standard_threshold: return Priority.STANDARD
        return Priority.LOW_PRIORITY

    @staticmethod
    def invalidation_confirmed(event, item, idx):
        r = item.strategy
        refs = set(event.evidence_ids)
        if idx.errors or not refs or any(i not in idx.features or idx.features[i]["confirmation"] != "confirmed" for i in refs):
            return False
        anchor = idx.features.get(r.setup_anchor_id)
        if anchor and anchor["lifecycle"] == "invalidated":
            return anchor["id"] in refs
        stop = r.stop_loss
        if event.price is None or not math.isfinite(event.price) or stop is None:
            return False
        crossed = event.price <= stop if r.direction == Direction.BULLISH else event.price >= stop
        opposite = "bearish" if r.direction == Direction.BULLISH else "bullish"
        return crossed and any(idx.features[i]["timestamp"] == event.timestamp and
            idx.features[i]["type"] in ("bos","choch","mss") and idx.features[i]["direction"] == opposite and
            idx.features[i]["metadata"].get("break_price") == event.price for i in refs)

    def evaluate(self, inputs, *, at, events=(), consumed_setup_ids=()):
        if type(at) is not int or at < 0:
            raise ValueError("Replay timestamp must be UTC epoch milliseconds")
        inputs, events = tuple(inputs), tuple(events)
        if any(not isinstance(i, SignalInput) or not isinstance(i.strategy, StrategyResult) for i in inputs):
            raise TypeError("Expected SignalInput with a StrategyResult")
        # Identical duplicate deliveries are harmless; conflicting copies are rejected.
        unique = {}
        for item in inputs:
            key = input_key(item)
            if key in unique and unique[key] != item:
                raise ValueError("Conflicting copies of a strategy setup")
            unique[key] = item
        inputs = tuple(unique[k] for k in sorted(unique))
        events = tuple(sorted(set(events), key=lambda e: (e.timestamp,
            {"INVALIDATE":0,"CANCEL":1,"ACTIVATE":2,"TRIGGER":3}[e.kind],e.setup_id,e.reason,e.evidence_ids,
            -1 if e.price is None else e.price)))
        consumed_setup_ids = tuple(sorted(set(consumed_setup_ids)))
        digest = stable_id("batch",digest_value([asdict(i) for i in inputs]),
                           [asdict(e) for e in events],consumed_setup_ids)
        if self.last_at is not None:
            if at < self.last_at: raise ValueError("Replay clock cannot move backwards")
            if at == self.last_at:
                if digest == self.last_digest: return self.last_batch
                raise ValueError("A replay timestamp must be evaluated as one complete batch")
        snapshots, setup_keys, instruments = {}, {}, {}
        for item in inputs:
            r = item.strategy
            if r.symbol in snapshots and snapshots[r.symbol] != item.snapshot:
                raise ValueError("Inconsistent Phase 2 snapshots for the same symbol and clock")
            snapshots[r.symbol] = item.snapshot
            if r.symbol in instruments and instruments[r.symbol] != item.instrument:
                raise ValueError("Inconsistent instrument specifications for the same symbol")
            instruments[r.symbol] = item.instrument
            if r.setup_id:
                identity = (r.symbol,r.timeframe,r.strategy_id)
                if r.setup_id in setup_keys and setup_keys[r.setup_id] != identity:
                    raise ValueError("Setup ID reused across different strategies or instruments")
                setup_keys[r.setup_id] = identity
        prepared = []
        for item in inputs:
            r, cfg = item.strategy, self.policy(item.strategy)
            eligibility, idx = self.validator.validate(item,at,cfg,self.consumed | set(consumed_setup_ids))
            prepared.append([item,cfg,eligibility,idx,None])
        self.consumed.update(consumed_setup_ids)
        transitions, errors, decisions, overlaps, output_ids = [], [], [], [], set()

        def emit(t):
            if t.event_id not in self.transition_ids:
                self.transition_ids.add(t.event_id)
                transitions.append(t)

        def move(gid, state, condition, refs=(), reason=""):
            signal = self.records[gid]
            signal, event = self.machine.transition(signal,state,at,condition,refs,reason)
            self.records[gid] = signal
            emit(event)
            output_ids.add(gid)
            if state == State.TRIGGERED: self.consumed.update(signal.source_setup_ids)

        # Expiry applies even when a strategy was not evaluated in this batch.
        for gid, signal in sorted(self.records.items()):
            if signal.status not in TERMINAL and signal.expires_at is not None and at >= signal.expires_at:
                move(gid,State.EXPIRED,"TIME_WINDOW_EXPIRED",reason="Setup lifetime elapsed")
            elif signal.status not in TERMINAL and set(signal.source_setup_ids) & self.consumed:
                self.records[gid] = replace(signal,rejection_reasons=("ENTRY_ALREADY_CONSUMED",),
                                            explanation="Entry was already consumed")
                move(gid,State.CANCELLED,"ENTRY_ALREADY_CONSUMED",reason="Entry was already consumed")

        valid = [p for p in prepared if p[2].passed]
        signatures = {}
        for item,cfg,elig,idx,_ in sorted(valid,key=lambda p: input_key(p[0])):
            sig = signature(item,idx,cfg)
            signatures[sig.setup_id] = sig
        sigs = sorted(signatures.values(),key=lambda s:s.setup_id)
        for n,a in enumerate(sigs):
            for b in sigs[n+1:]:
                rel = compare(a,b,self.policy(next(p[0].strategy for p in valid if p[0].strategy.setup_id == a.setup_id)),
                              max(MS[a.timeframe],MS[b.timeframe]))
                if rel: overlaps.append(rel)

        groups = {}
        for p in prepared:
            item,cfg,elig,idx,_ = p
            r = item.strategy
            if elig.passed:
                gid = self.groups.assign(signatures[r.setup_id],cfg,MS[r.timeframe])
                prior = self.records.get(gid)
                if prior and prior.status == State.TRIGGERED:
                    elig = Eligibility(False,False,("ENTRY_ALREADY_CONSUMED",),elig.expires_at)
                elif prior and prior.status in TERMINAL:
                    elig = Eligibility(False,False,("SETUP_TERMINAL",),elig.expires_at)
                p[2] = elig
            else:
                if not r.setup_id:
                    p[4] = None
                    decisions.append(EligibilityDecision(r.strategy_id,r.setup_id,r.symbol,elig))
                    continue
                gid = self.groups.by_setup.get(r.setup_id) or stable_id(
                    "signal_group",r.symbol,r.timeframe,r.direction.value,r.setup_id or ("none:"+r.strategy_id))
            p[4] = gid
            groups.setdefault(gid,[]).append(p)
            decisions.append(EligibilityDecision(r.strategy_id,r.setup_id,r.symbol,elig))

        # Opposing eligible groups and still-live signals block both directions.
        conflicts = set()
        live = [(gid, next(iter(members.values()))) for gid,members in self.groups.members.items()
                if gid in self.records and self.records[gid].status in (State.QUALIFIED,State.ACTIVE)]
        live += [(p[4],signatures[p[0].strategy.setup_id]) for p in prepared if p[2].passed]
        for n,(ga,a) in enumerate(live):
            for gb,b in live[n+1:]:
                if ga == gb or a.symbol != b.symbol or a.direction == b.direction: continue
                cfg = self.policy(next((p[0].strategy for p in prepared if p[4] == ga),
                                       next((p[0].strategy for p in prepared if p[4] == gb),None))) if (
                    any(p[4] in (ga,gb) for p in prepared)) else self.config
                if abs(a.created_at-b.created_at) <= cfg.conflict_bars*max(MS[a.timeframe],MS[b.timeframe]):
                    conflicts.update((ga,gb))
                    overlaps.append(compare(a,b,cfg,max(MS[a.timeframe],MS[b.timeframe])))
        overlaps = tuple(sorted({(o.left_setup_id,o.right_setup_id,o.kind,o.reason):o for o in overlaps if o}.values(),
                                key=lambda o:(o.left_setup_id,o.right_setup_id,o.kind)))

        handled_events = set()
        for gid in sorted(groups):
            members = groups[gid]
            members.sort(key=lambda p:(not p[2].passed, p[0].strategy.setup_created_at
                                       if p[0].strategy.setup_created_at is not None else at,
                                       input_key(p[0])))
            item,cfg,elig,idx,_ = members[0]
            r = item.strategy
            old = self.records.get(gid)
            if old and old.status in TERMINAL:
                output_ids.add(gid)
                continue
            if elig.passed:
                good = [p for p in members if p[2].passed]
                agreement = set()
                for a in good:
                    for b in good:
                        sa,sb = signatures[a[0].strategy.setup_id],signatures[b[0].strategy.setup_id]
                        rel = compare(sa,sb,cfg,MS[r.timeframe])
                        if rel and rel.kind == "INDEPENDENT_CONFIRMATION":
                            agreement.update(sa.roots ^ sb.roots)
                score = self.confluence.evaluate(item,idx,at,cfg,agreement or None,
                                                  [p[0] for p in good[1:]])
                context_conflict = any(e.relation == "conflict" and e.category in
                    ("higher_timeframe","structure","regime") for e in score.evidence)
                blocked = gid in conflicts or context_conflict
                priority = self.priority(score,cfg,blocked)
                reasons = ("CONFLICTING_DIRECTION",) if blocked else (
                    ("INSUFFICIENT_CONFLUENCE",) if priority == Priority.WATCH else ())
                desired = State.WATCH if priority == Priority.WATCH else State.QUALIFIED
                explanation = ("Unresolved directional conflict" if blocked else
                               "Insufficient evidence coverage" if desired == State.WATCH else
                               "Mandatory eligibility passed; evidence coverage classified")
            else:
                from .models import Score
                score = Score(0.,(),0.,())
                reasons = elig.reasons
                priority = Priority.WATCH if elig.developing else Priority.REJECTED
                desired = (State.INVALIDATED if "SETUP_INVALIDATED" in reasons else
                           State.EXPIRED if "SETUP_EXPIRED" in reasons else
                           State.WATCH if elig.developing else State.REJECTED)
                explanation = ", ".join(reasons) or "Not eligible"
            # A shared opportunity cannot remain qualified through another
            # member's confirmed structural invalidation.
            invalid_members = [p for p in members if "SETUP_INVALIDATED" in p[2].reasons]
            if invalid_members:
                desired, priority = State.INVALIDATED, Priority.REJECTED
                reasons = ("SETUP_INVALIDATED",)
                explanation = "A member of this opportunity was structurally invalidated"
            invalidations = [e for e in events if e.kind == "INVALIDATE" and e.timestamp == at and
                             any(p[0].strategy.setup_id == e.setup_id and
                                 self.invalidation_confirmed(e,p[0],p[3]) for p in members)]
            if invalidations:
                e = invalidations[0]
                desired, priority = State.INVALIDATED, Priority.REJECTED
                reasons, explanation = (e.reason,), e.reason
                handled_events.add(e)
                self.event_ids.add(stable_id("observation",asdict(e)))
            setup_ids = tuple(sorted({p[0].strategy.setup_id for p in members if p[0].strategy.setup_id}
                                      | (set(old.source_setup_ids) if old else set())))
            strategy_ids = tuple(sorted({p[0].strategy.strategy_id for p in members}
                                         | (set(old.originating_strategy_ids) if old else set())))
            supporting = tuple(sorted({e.evidence_id for e in score.evidence if e.relation == "support"}))
            signal = Signal(stable_id("signal",gid),gid,r.symbol,r.direction,r.timeframe,strategy_ids,setup_ids,
                old.status if old else State.DETECTED,priority,score.value,score.evidence,score.completeness,
                supporting,score.conflicts,r.entry_zone,r.preferred_entry,r.stop_loss,r.target_zones,
                r.invalidation_condition,r.expected_risk_reward,old.detected_at if old else at,
                old.qualified_at if old else None,old.activated_at if old else None,old.triggered_at if old else None,
                elig.expires_at,tuple(reasons),tuple(reasons) if desired == State.INVALIDATED else (),
                cfg.fingerprint,explanation)
            if old:
                signal = replace(signal,expires_at=min(x for x in (old.expires_at,signal.expires_at) if x is not None)
                                 if old.expires_at is not None or signal.expires_at is not None else None)
            self.records[gid] = signal
            output_ids.add(gid)
            if not old: emit(self.machine.detected(signal,at))
            if signal.status == desired or signal.status in (State.QUALIFIED,State.ACTIVE) and desired == State.QUALIFIED:
                continue
            if signal.status in (State.QUALIFIED,State.ACTIVE):
                desired = (State.INVALIDATED if desired == State.INVALIDATED else State.EXPIRED
                           if desired == State.EXPIRED else State.CANCELLED)
            move(gid,desired,"ELIGIBILITY_AND_CLASSIFICATION",supporting,explanation)

        # Existing live signals are cancelled when a newly observed opposing setup conflicts.
        for gid in sorted(conflicts):
            if gid in self.records and self.records[gid].status in (State.QUALIFIED,State.ACTIVE):
                signal = self.records[gid]
                self.records[gid] = replace(signal,rejection_reasons=("CONFLICTING_DIRECTION",),
                                            explanation="Unresolved directional conflict")
                move(gid,State.CANCELLED,"CONFLICTING_DIRECTION",reason="Opposing eligible signal")

        by_setup = {p[0].strategy.setup_id:p for p in prepared if p[0].strategy.setup_id}
        for event in events:
            if event in handled_events:
                continue
            eid = stable_id("observation",asdict(event))
            if eid in self.event_ids:
                errors.append("DUPLICATE_EVENT:"+eid)
                continue
            self.event_ids.add(eid)
            p = by_setup.get(event.setup_id)
            gid = self.groups.by_setup.get(event.setup_id)
            if event.timestamp != at or not p or not gid or gid not in self.records:
                errors.append("INVALID_EVENT_CONTEXT:"+event.setup_id); continue
            item,_,elig,idx,_ = p
            signal = self.records[gid]
            refs = set(event.evidence_ids)
            if idx.errors or not refs or any(i not in idx.features or idx.features[i]["confirmation"] != "confirmed" for i in refs):
                errors.append("INVALID_EVENT_EVIDENCE:"+event.setup_id); continue
            if event.kind in ("ACTIVATE","TRIGGER") and (not elig.passed or gid in conflicts or
                    not refs <= set(item.strategy.evidence_ids) or item.strategy.setup_anchor_id not in refs):
                errors.append("EVENT_NOT_ELIGIBLE:"+event.setup_id); continue
            if event.kind == "TRIGGER" and (event.price is None or not math.isfinite(event.price) or
                abs(event.price-item.strategy.preferred_entry) > item.instrument.tick_size*1e-6):
                errors.append("INVALID_TRIGGER_PRICE:"+event.setup_id); continue
            if event.kind == "INVALIDATE":
                if not self.invalidation_confirmed(event,item,idx):
                    errors.append("INVALIDATION_NOT_CONFIRMED:"+event.setup_id); continue
            new = {"ACTIVATE":State.ACTIVE,"TRIGGER":State.TRIGGERED,
                   "INVALIDATE":State.INVALIDATED,"CANCEL":State.CANCELLED}[event.kind]
            try:
                move(gid,new,event.kind,refs,event.reason)
                if new == State.INVALIDATED:
                    self.records[gid] = replace(self.records[gid],invalidation_reasons=(event.reason,),
                                                explanation=event.reason)
                elif new == State.CANCELLED:
                    self.records[gid] = replace(self.records[gid],rejection_reasons=(event.reason,),
                                                explanation=event.reason)
            except ValueError as exc:
                errors.append("INVALID_TRANSITION:"+str(exc))

        signals = [self.records[gid] for gid in sorted(output_ids)]
        priority_order = {Priority.HIGH_PRIORITY:3,Priority.STANDARD:2,Priority.LOW_PRIORITY:1,
                          Priority.WATCH:0,Priority.REJECTED:0}
        def rank_key(s):
            values = {"score":-s.quality_score,"priority":-priority_order[s.classification],
                      "completeness":-s.evidence_completeness,"recency":-s.detected_at,"signal_id":s.signal_id}
            return tuple(values[k] for k in cfg_for_rank.tie_breakers) + (s.signal_id,)
        # The default ranking policy orders the whole batch; per-instrument overrides
        # affect qualification and scores, while tie-break order is batch-wide.
        cfg_for_rank = self.config
        ranked = sorted((s for s in signals if s.status in (State.QUALIFIED,State.ACTIVE)),key=rank_key)
        ranks = {s.signal_id:i+1 for i,s in enumerate(ranked)}
        signals = tuple(replace(s,rank=ranks.get(s.signal_id)) for s in signals)
        batch = SignalBatch(at,signals,tuple(transitions),overlaps,tuple(errors),tuple(decisions),
                            tuple(i.strategy for i in inputs))
        self.last_at,self.last_digest,self.last_batch = at,digest,batch
        return batch
