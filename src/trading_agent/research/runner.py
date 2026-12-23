"""Execute research through the existing Phase 2–5 bridge and simulator."""
from dataclasses import asdict, replace
import math
import pandas as pd
import numpy as np

from trading_agent.intelligence import MarketIntelligence
from trading_agent.strategy_engine import StrategyRegistry
from trading_agent.signal_engine import SignalEngine, SignalConfig
from trading_agent.risk_execution import (InstrumentSpec, RiskConfig, ExecutionConfig, ExitPolicy,
                                           Simulator, ResearchPipeline, replay)
from .analytics import metrics, group_metrics, monte_carlo
from .datasets import restore_frames

TF_MS = {"1m":60000,"5m":300000,"15m":900000,"1h":3600000,"4h":14400000}


class RecordingIntelligence(MarketIntelligence):
    def __init__(self):
        super().__init__()
        self.regimes = {}

    def snapshot(self, symbol, frames, *, as_of, include_history=False):
        snap = super().snapshot(symbol, frames, as_of=as_of, include_history=include_history)
        for tf, ctx in snap["timeframes"].items():
            f = next((x for x in reversed(ctx["features"]) if x["type"]=="market_regime"
                      and x["lifecycle"]=="active"), None)
            if f:
                self.regimes[symbol,tf,as_of] = (f["metadata"].get("regime","unknown"),
                                               f["metadata"].get("volatility","unknown"))
        return snap


def validate_candidate(c):
    if not c.get("strategies"): raise ValueError("Select explicit strategies")
    if c.get("preset") not in (None,"bos_h4_m15_m5_v1"): raise ValueError("Unknown research preset")
    StrategyRegistry(c["strategies"])
    SignalConfig.from_mapping(c.get("signal", {}))
    RiskConfig(**c.get("risk", {}))
    if "slippage" not in c.get("execution", {}):
        raise ValueError("Explicit execution.slippage required, including when zero")
    ExecutionConfig(**c["execution"])
    ExitPolicy(**c.get("exits", {}))


def run_period(body, spec, candidate, period, *, cancelled=lambda:False):
    """Warm up from earlier observed data. Only the requested period can submit orders."""
    validate_candidate(candidate)
    if candidate.get("preset") == "bos_h4_m15_m5_v1":
        from .bos_preset import run_period as run_bos
        return run_bos(body,spec,candidate,period,cancelled=cancelled)
    if body["provenance"]["price_basis"] != "bid":
        raise ValueError("Phase 5 requires bid M1 prices; unknown, mid and ask cannot be silently converted")
    all_frames = restore_frames(body)
    symbols = spec["symbols"]
    start,end = period
    begin_stamp, end_stamp = pd.Timestamp(start,unit="ms",tz="UTC"),pd.Timestamp(end,unit="ms",tz="UTC")
    warmup_days = spec.get("warmup_days",90)
    if type(warmup_days) is not int or warmup_days < 0: raise ValueError("Invalid warm-up days")
    warmup_start = begin_stamp-pd.Timedelta(days=warmup_days)
    history = {s:all_frames[s].loc[(all_frames[s].index >= warmup_start) &
                                  (all_frames[s].index < begin_stamp)] for s in symbols}
    frames = {s:all_frames[s].loc[(all_frames[s].index >= begin_stamp) &
                                 (all_frames[s].index < end_stamp)] for s in symbols}
    if any(f.empty for f in frames.values()): raise ValueError("No observed candles in period for a selected symbol")
    specs = {s:InstrumentSpec(**spec["instruments"][s]) for s in symbols}
    if any(not x.verified for x in specs.values()): raise ValueError("Verified instrument specifications required")
    risk = RiskConfig(**candidate.get("risk", {}))
    execution = ExecutionConfig(**candidate.get("execution", {}))
    exits = ExitPolicy(**candidate.get("exits", {}))
    registry_configs = {k: {"enabled":False} for k in StrategyRegistry().strategies}
    registry_configs.update(candidate["strategies"])
    intelligence = RecordingIntelligence()
    selected_tfs=candidate.get("timeframes",spec["timeframes"])
    if not selected_tfs or set(selected_tfs)-set(spec["timeframes"]): raise ValueError("Invalid candidate timeframes")
    pipelines = {tf:ResearchPipeline(specs, tf, intelligence=intelligence,
                    registry=StrategyRegistry(registry_configs),
                    signal_engine=SignalEngine(SignalConfig.from_mapping(candidate.get("signal", {}))),
                    calendars=spec.get("calendars", {})) for tf in selected_tfs}
    sim = Simulator(specs,risk,execution,calendars=spec.get("calendars", {}))
    diagnostics, signal_regimes, signal_tf, equity = [], {}, {}, []
    exposure = []

    def pipeline(at, prefixes):
        from trading_agent.signal_engine.models import SignalBatch
        if not start <= at < end: return SignalBatch(at,(),(),(),())
        # Historical warm-up is visible to indicators, never to the execution simulator.
        causal = {s:pd.concat([history[s],f]) for s,f in prefixes.items()}
        batches = [p(at,causal) for tf,p in pipelines.items() if at % TF_MS[tf] == 0]
        combined = SignalBatch(at,tuple(s for b in batches for s in b.signals),
            tuple(t for b in batches for t in b.transitions),tuple(o for b in batches for o in b.overlaps),
            tuple(e for b in batches for e in b.event_errors),
            tuple(d for b in batches for d in b.decisions),tuple(r for b in batches for r in b.source_results))
        for s in combined.signals:
            signal_regimes.setdefault(s.signal_id,intelligence.regimes.get((s.symbol,s.timeframe,at),("unknown","unknown")))
            signal_tf.setdefault(s.signal_id,s.timeframe)
        if combined.decisions or combined.signals:
            diagnostics.append({"time":at,"decisions":[asdict(d) for d in combined.decisions],
                "signals":[asdict(s) for s in combined.signals]})
        return combined

    import json
    for at,snapshot in replay(frames,sim,pipeline,decision_interval_ms=math.gcd(*(TF_MS[t] for t in pipelines))
                              if len(pipelines)>1 else next(iter(TF_MS[t] for t in pipelines)),exits=exits):
        if cancelled(): raise InterruptedError("Experiment cancelled")
        if start <= at <= end:
            equity.append((at,snapshot["equity"]))
            gross=sum(sim.portfolio.notional(t.proposal.symbol,sim.portfolio.marks[t.proposal.symbol][1],
                       t.open_volume,sim.clock) for t in sim.portfolio.trades.values() if t.open_volume)
            exposure.append((at,float(gross),float(snapshot["used_margin"])))
    if sim.clock is None: raise ValueError("No observed bars")
    errors=[(at,symbol,asdict(error)) for p in pipelines.values() for at,symbol,error in p.strategy_errors]
    if errors:
        raise RuntimeError(f"Strategy evaluation failed: {errors[:5]}")
    report = json.loads(sim.export_report())
    trades = []
    for row in report["trades"]:
        if row["state"] != "CLOSED": continue
        t = sim.portfolio.trades[row["trade_id"]]
        regime,volatility = signal_regimes.get(t.proposal.signal_id,("unknown","unknown"))
        trades.append({**row,"strategy":t.proposal.strategy_id,"timeframe":signal_tf.get(t.proposal.signal_id,"unknown"),
            "side":t.proposal.side.value,"opened_at":t.opened_at,"closed_at":t.closed_at,
            "regime":regime,"volatility":volatility})
    trades.sort(key=lambda t:(t["closed_at"],t["trade_id"]))
    initial = risk.starting_balance
    m = metrics(trades,equity,initial,seed=spec.get("seed",42))
    from collections import Counter
    states=Counter(s["status"] for d in diagnostics for s in d["signals"])
    kinds=Counter(e["kind"] for e in report["events"])
    slippage=[]
    for t in sim.portfolio.trades.values():
        f=all_frames[t.proposal.symbol]
        stamp=pd.Timestamp(t.opened_at,unit="ms",tz="UTC")
        if stamp in f.index:
            bid=float(f.loc[stamp,"open"])
            spread=specs[t.proposal.symbol].spread
            quote=bid+spread if t.proposal.side.sign>0 else bid
            slippage.append(t.proposal.side.sign*(t.entry-quote))
    m["signals_by_state"]=dict(states)
    m["orders_rejected"]=kinds["ORDER_REJECTED"]
    m["qualified_signal_observations"]=sum(v for k,v in states.items() if str(k) in ("State.QUALIFIED","State.ACTIVE","State.TRIGGERED","QUALIFIED","ACTIVE","TRIGGERED"))
    m["mean_gross_exposure"]=float(np.mean([x[1] for x in exposure])) if exposure else None
    m["mean_used_margin"]=float(np.mean([x[2] for x in exposure])) if exposure else None
    m["entry_slippage_price_units_by_symbol_warning"]="See per-fill values; price units differ by instrument"
    return {"entry_slippage_price_units":slippage,"metrics":m,"trades":trades,"equity":equity,"diagnostics":diagnostics,
            "groups":{key:group_metrics(trades,key,initial,spec.get("seed",42))
                      for key in ("symbol","strategy","timeframe","side","regime","volatility")},
            "monte_carlo":monte_carlo([t["net"] for t in trades],initial,seed=spec.get("seed",42)),
            "simulation":report,"strategy_errors":errors,
            "open_positions_at_end":sum(t.open_volume>0 for t in sim.portfolio.trades.values())}
