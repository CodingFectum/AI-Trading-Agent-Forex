"""Adapters for Phase 1 M1 data and Phase 2–4 research contracts."""
from itertools import groupby
import heapq
import pandas as pd
from trading_agent.signal_engine import SignalEngine, SignalInput, Instrument, State
from trading_agent.strategy_engine import Direction, StrategyContext, StrategyRegistry
from trading_agent.intelligence import MarketIntelligence, TIMEFRAMES
from trading_agent.replay.data import validate_frame, aggregate
from trading_agent.replay.sessions import aggregate_session
from trading_agent.data.sessions import calendar_from_config
from .models import Bar, Proposal, Side, ExitPolicy
from .specs import round_price


class SignalAdapter:
    """A qualified signal becomes one simulated next-open market intent."""
    def __init__(self, specs, exits=None):
        self.specs = specs
        self.exits = exits or ExitPolicy()
        if not isinstance(self.exits,(ExitPolicy,dict)) or (isinstance(self.exits,dict) and
                any(not isinstance(v,ExitPolicy) for v in self.exits.values())):
            raise ValueError("Expected an exit policy or strategy-to-policy mapping")
        self.errors = []

    def exit_policy(self, signal):
        if isinstance(self.exits,ExitPolicy): return self.exits
        policies = [self.exits[k] for k in sorted(signal.originating_strategy_ids) if k in self.exits]
        if policies and any(p != policies[0] for p in policies):
            raise ValueError("Grouped strategies have conflicting exit policies")
        return policies[0] if policies else ExitPolicy()

    def proposals(self, batch, at):
        if batch.timestamp != at: raise ValueError("Signal batch must match replay clock")
        out = []
        for s in sorted(batch.signals,key=lambda s:(s.rank is None,s.rank or 0,s.signal_id)):
            if s.status not in (State.QUALIFIED,State.ACTIVE,State.TRIGGERED): continue
            if s.direction not in (Direction.BULLISH,Direction.BEARISH): continue
            if s.expires_at is not None and at >= s.expires_at: continue
            spec = self.specs.get(s.symbol)
            if spec is None: continue
            buy = s.direction == Direction.BULLISH
            stop = round_price(s.stop_loss,spec.tick_size,not buy)
            targets = tuple(round_price(t.price,spec.tick_size,not buy) for t in s.target_zones)
            try:
                targets = tuple(dict.fromkeys(targets))
                out.append(Proposal(s.signal_id,s.symbol,Side.BUY if buy else Side.SELL,
                    s.preferred_entry,stop,targets,expires_at=s.expires_at,exits=self.exit_policy(s),
                    strategy_id=",".join(s.originating_strategy_ids),source_setup_ids=s.source_setup_ids))
            except (TypeError, ValueError) as exc:
                self.errors.append((at,s.signal_id,str(exc)))
        return out

    def apply_invalidations(self, batch, simulator, at):
        if batch.timestamp != at: raise ValueError("Signal batch must match replay clock")
        invalid = {s.signal_id for s in batch.signals if s.status == State.INVALIDATED}
        invalid_setups = {d.setup_id for d in batch.decisions
                          if d.setup_id and "SETUP_INVALIDATED" in d.eligibility.reasons}
        for t in sorted(simulator.portfolio.trades.values(),key=lambda t:t.id):
            if t.open_volume and (t.proposal.signal_id in invalid or
                                  invalid_setups.intersection(t.proposal.source_setup_ids)):
                simulator.request_exit(t.id,"STRUCTURAL_INVALIDATION")


class ResearchPipeline:
    """Reuse Phase 2–4 on closed M1 prefixes. Batch analysis favors correctness over speed."""
    def __init__(self, specs, timeframe="15m", *, intelligence=None, registry=None, signal_engine=None,
                 calendars=None):
        if timeframe not in TIMEFRAMES: raise ValueError("Unsupported intelligence timeframe")
        self.specs,self.timeframe = specs,timeframe
        self.intelligence = intelligence or MarketIntelligence()
        self.registry = registry or StrategyRegistry()
        self.signals = signal_engine or SignalEngine()
        self.calendars = calendars or {}
        self.strategy_errors = []

    def __call__(self, at, closed):
        inputs = []
        for symbol in sorted(closed):
            source = closed[symbol]
            if not source.empty:
                source = source.loc[source.index < pd.Timestamp(at,unit="ms",tz="UTC")]
                if not source.empty: validate_frame(source)
            if source.empty: continue
            spec = self.specs[symbol]
            name = spec.session_calendar
            cal = self.calendars.get(name) if name and name != "ALWAYS_OPEN" else None
            if not name or name != "ALWAYS_OPEN" and cal is None: raise ValueError("Missing broker calendar")
            if isinstance(cal,dict): cal = calendar_from_config(cal)
            frames = {tf: (aggregate_session(source,tf,cal) if cal else aggregate(source,tf))
                      for tf in TIMEFRAMES}
            base = frames[self.timeframe]
            if base.empty: continue
            from trading_agent.replay.sessions import close_times
            if int(close_times(base,self.timeframe)[-1]) != at: continue
            intelligence = (MarketIntelligence(self.intelligence.config,calendar=cal,
                                               sessions=self.intelligence.sessions) if cal else self.intelligence)
            snapshot = intelligence.snapshot(symbol,frames,as_of=at)
            ctx = StrategyContext.from_snapshot(symbol,self.timeframe,at,base,snapshot)
            results = self.registry.evaluate(ctx)
            self.strategy_errors.extend((at,symbol,e) for e in results.errors)
            instrument = Instrument(symbol,spec.tick_size,(self.timeframe,))
            inputs.extend(SignalInput(r,snapshot,instrument) for r in results.results)
        return self.signals.evaluate(inputs,at=at)


def replay(frames, simulator, pipeline, *, decision_interval_ms=900_000, exits=None):
    """Yield per-minute snapshots. Frames are Phase 1 validated UTC bid M1 frames.

    Only closed prefixes reach the pipeline. Missing minutes are never synthesized.
    The interval controls evaluation cadence, independent of playback speed.
    """
    if decision_interval_ms < 60_000 or decision_interval_ms % 60_000:
        raise ValueError("Decision interval must be a whole number of minutes")
    streams = []
    for symbol,frame in sorted(frames.items()):
        if symbol not in simulator.specs: raise ValueError("Unknown instrument")
        validate_frame(frame)
        def stream(s=symbol,f=frame):
            for stamp,row in zip(f.index,f[["open","high","low","close"]].itertuples(index=False,name=None)):
                yield Bar(s,int(stamp.value//1_000_000),*map(float,row))
        streams.append(stream())
    adapter = SignalAdapter(simulator.specs,exits)
    ends = {}
    for ts,group in groupby(heapq.merge(*streams,key=lambda b:(b.time,b.symbol)),key=lambda b:b.time):
        bars = list(group)
        snapshot = simulator.step(bars)
        at = ts+60_000
        for b in bars: ends[b.symbol] = at
        if at % decision_interval_ms == 0:
            # Slicing by observed close prevents later rows reaching any detector.
            prefixes = {s:frames[s].iloc[:int(frames[s].index.searchsorted(
                pd.Timestamp(at,unit="ms",tz="UTC"),side="left"))].copy()
                for s in sorted(ends)}
            batch = pipeline(at,prefixes)
            adapter.apply_invalidations(batch,simulator,at)
            before = len(adapter.errors)
            simulator.submit_many(adapter.proposals(batch,at))
            for _,sid,reason in adapter.errors[before:]:
                simulator.portfolio.event(at,"SIGNAL_ADAPTER_REJECTED",signal_id=sid,reason=reason)
        yield at,snapshot
