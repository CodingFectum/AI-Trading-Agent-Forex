"""Bounded historical queries and causal snapshots. No broker connection."""
from contextlib import contextmanager
from dataclasses import asdict
from functools import lru_cache
import json
import os
from pathlib import Path
import sqlite3
import time

import pandas as pd
from trading_agent.replay.data import COLUMNS, aggregate
from trading_agent.intelligence import MarketIntelligence
from trading_agent.strategy_engine import StrategyContext, StrategyRegistry
from trading_agent.signal_engine import SignalEngine, SignalInput, Instrument
from trading_agent.signal_engine.models import json_safe

TF = {"1m":60000,"5m":300000,"15m":900000,"1h":3600000,"4h":14400000,"1d":86400000}


@contextmanager
def readonly(path):
    p=Path(path).resolve()
    if not p.is_file(): raise FileNotFoundError("Database not found")
    db=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True,timeout=5)
    db.row_factory=sqlite3.Row
    try: yield db
    finally: db.close()


def replay_path(): return os.getenv("REPLAY_DB","data/replay.sqlite")
def research_path(): return os.getenv("RESEARCH_DB","data/research.sqlite")


def catalog():
    with readonly(replay_path()) as db:
        rows=db.execute("SELECT symbol,MIN(ts) AS start,MAX(ts)+60000 AS end,COUNT(*) AS candles FROM replay_candles GROUP BY symbol ORDER BY symbol")
        return [dict(r) for r in rows]


def read_minutes(symbol, start, end):
    with readonly(replay_path()) as db:
        rows=db.execute("""SELECT ts,open,high,low,close,volume FROM replay_candles
            WHERE symbol=? AND ts>=? AND ts<? ORDER BY ts""",(symbol,int(start),int(end))).fetchall()
    frame=pd.DataFrame([tuple(r) for r in rows],columns=["ts",*COLUMNS])
    frame.index=pd.to_datetime(frame.pop("ts"),unit="ms",utc=True)
    return frame


def candles(symbol, tf, as_of, limit, before=None, calendar=None):
    step=TF[tf]
    end=min(as_of,before) if before is not None else as_of
    # Bounded fetch with room for weekend gaps; pagination can continue further back.
    start=max(0,end-step*limit*4-7*86400000)
    raw=read_minutes(symbol,start,end)
    if raw.empty: return {"candles":[],"next_before":None}
    if calendar:
        from trading_agent.replay.sessions import aggregate_session, calendar_from_config, close_times
        bars=aggregate_session(raw,tf,calendar_from_config(calendar))
        bars=bars[close_times(bars,tf)<=end].copy()
    else:
        bars=aggregate(raw,tf)
        bars=bars[(bars.index.as_unit("ms").asi8+step)<=end].copy()
    from trading_agent.indicators import ema
    for period in (20,50): bars[f"ema{period}"]=ema(bars.close,period)
    bars=bars.tail(limit)
    from trading_agent.replay.sessions import close_times
    ends=close_times(bars,tf)
    items=[{"time":int(t.value//1000000),"close_time":int(ends[i]),**{k:float(row[k]) for k in COLUMNS},
            **{k:float(row[k]) if pd.notna(row[k]) else None for k in ("ema20","ema50")}}
           for i,(t,row) in enumerate(bars.iterrows())]
    return {"candles":items,"next_before":items[0]["time"] if items else None}


def snapshot(symbol, tf, as_of, lookback, tick_size=None, calendar=None):
    start=max(0,as_of-lookback*60000)
    raw=read_minutes(symbol,start,as_of)
    if raw.empty: raise ValueError("No candles available before this timestamp")
    if calendar:
        from trading_agent.replay.sessions import aggregate_session, calendar_from_config
        cal=calendar_from_config(calendar)
        frames={k:aggregate_session(raw,k,cal) for k in TF}
    else:
        frames={k:aggregate(raw,k) for k in TF}
    snap=MarketIntelligence(calendar=calendar).snapshot(symbol,frames,as_of=as_of)
    base=frames[tf]
    registry=StrategyRegistry()
    results=[]
    signals=None
    errors=[]
    if not base.empty:
        ctx=StrategyContext.from_snapshot(symbol,tf,as_of,base,snap)
        batch=registry.evaluate(ctx)
        results=[asdict(r) for r in batch.results]
        errors=[asdict(e) for e in batch.errors]
        if tick_size is not None:
            signal=SignalEngine().evaluate([SignalInput(r,snap,Instrument(symbol,tick_size,(tf,)))
                                          for r in batch.results],at=as_of)
            signals=json.loads(signal.to_json())
    frames_out={}
    for k,v in snap["timeframes"].items():
        # Keep recent evidence and active levels, with an explicit truncation indicator.
        fs=sorted(v["features"],key=lambda f:(f["timestamp"],f["id"]),reverse=True)
        frames_out[k]={**v,"features":fs[:500],"total_features":len(fs)}
    return json_safe({"symbol":symbol,"timeframe":tf,"as_of":as_of,"source":"historical replay database",
        "lookback_minutes":lookback,"alignment":snap["alignment"],"directions":snap["directions"],
        "timeframes":frames_out,"strategies":results,"strategy_errors":errors,"signals":signals,
        "strategy_catalog":[{"id":k,"enabled":v.enabled} for k,v in registry.configurations.items()],
        "signal_mode":"point-in-time evaluation; no persisted lifecycle" if tick_size else "tick size required"})


def research_list():
    with readonly(research_path()) as db:
        rows=db.execute("SELECT id,created,status,progress,error,spec FROM research_experiments ORDER BY created DESC LIMIT 200")
        return [{"id":r["id"],"created":r["created"],"status":r["status"],"progress":r["progress"],
                 "error":r["error"],"name":json.loads(r["spec"]).get("name",""),
                 "dataset_id":json.loads(r["spec"]).get("dataset_id"),
                 "preset":next((c.get("preset") for c in json.loads(r["spec"]).get("candidates",[]) if c.get("preset")),None)} for r in rows]


def experiment_view(ident, window=0, offset=0):
    with readonly(research_path()) as db:
        row=db.execute("SELECT id,spec,status,progress,error,report FROM research_experiments WHERE id=?",(ident,)).fetchone()
    if row is None: raise KeyError(ident)
    spec=json.loads(row["spec"])
    report=json.loads(row["report"]) if row["report"] else None
    out={"id":ident,"status":row["status"],"progress":row["progress"],"error":row["error"],"spec":spec}
    if not report: return {**out,"report":None}
    windows=report.get("windows",[])
    if not 0<=window<max(1,len(windows)): raise ValueError("Invalid window")
    w=windows[window] if windows else {}
    r=w.get("result") or {}
    equity=r.get("equity",[])
    stride=max(1,(len(equity)+999)//1000)
    sampled=equity[::stride]
    if equity and sampled[-1]!=equity[-1]: sampled.append(equity[-1])
    sim=r.get("simulation") or {}
    diagnostics=r.get("diagnostics",[])
    # Bound browser payloads. Full records remain available in the immutable JSON report.
    timeline=[]
    for d in diagnostics:
        for s in d.get("signals",[]):
            timeline.append({"time":d["time"],"kind":"SIGNAL_"+s["status"],"symbol":s["symbol"],
                "signal_id":s["signal_id"],"strategy_ids":s["originating_strategy_ids"],"detail":s})
    for e in sim.get("events",[]):
        timeline.append({"time":e["timestamp"],"kind":e["kind"],"signal_id":e["signal_id"],
                         "order_id":e["order_id"],"trade_id":e["trade_id"],"detail":e})
    timeline.sort(key=lambda e:e["time"])
    return {**out,"report":{"aggregate":report.get("aggregate"),"qualification":report.get("qualification"),
        "dataset_id":report.get("dataset_id"),"groups":report.get("groups"),
        "comparison_summary":report.get("comparison_summary"),"return_correlations":report.get("return_correlations"),
        "robustness":report.get("robustness"),"multiple_testing":report.get("multiple_testing"),
        "statistical_tests":report.get("statistical_tests"),"shared_evidence":report.get("shared_evidence"),
        "limitations":report.get("limitations"),"selection":[{"window":s["window"],"selected":s["selected"],
            "evaluations":[{k:e[k] for k in ("id","train","validation")} for e in s["evaluations"]]}
            for s in report.get("selection",[])],
        "windows":[{"window":x["window"],"selected":x["selected"],
                    "metrics":(x.get("result") or {}).get("metrics"),"cost_stress":x.get("cost_stress",{})}
                   for x in windows],
        "selected_window":{"window":w.get("window"),"metrics":r.get("metrics"),"equity":sampled,
          "trades":r.get("trades",[])[:200],"trade_count":len(r.get("trades",[])),
          "analytics":visual_analytics(r,sim),
          "orders":sim.get("orders",[])[:200],"account":sim.get("account"),
          "risk":sim.get("risk"),"execution":sim.get("execution"),"reconciled":sim.get("reconciled"),
          "timeline":list(reversed(timeline))[offset:offset+100],"timeline_count":len(timeline),"timeline_offset":offset,
          "signal_diagnostics":diagnostics[-100:]}}}


def compare_experiments(ids):
    if not 2 <= len(ids) <= 5 or len(set(ids)) != len(ids):
        raise ValueError("Select two to five distinct experiments")
    reports=[]
    specs=[]
    for ident in ids:
        view=experiment_view(ident)
        if view["status"] != "COMPLETED" or not view["report"]:
            raise ValueError("Only completed experiments can be compared")
        spec=view["spec"]
        specs.append(spec)
        report=view["report"]
        reports.append({"id":ident,"name":spec.get("name"),"dataset_id":spec.get("dataset_id"),
                        "aggregate":report["aggregate"],"qualification":report["qualification"],
                        "windows":report["windows"],"spec":spec})
    keys=("dataset_id","symbols","timeframes","instruments","calendars","windows","candidates",
          "qualification_rules","cost_multipliers","warmup_days")
    return {"reports":reports,"differences":[k for k in keys if any(s.get(k)!=specs[0].get(k) for s in specs[1:])]}


def experiment_status(ident):
    with readonly(research_path()) as db:
        row=db.execute("SELECT id,status,progress,error,started,completed FROM research_experiments WHERE id=?",
                       (ident,)).fetchone()
    if row is None: raise KeyError(ident)
    return dict(row)


def report_markers(ident, window, symbol, start, end):
    """Only observations at or before the selected historical cutoff are returned."""
    if start >= end: raise ValueError("Invalid marker interval")
    with readonly(research_path()) as db:
        row=db.execute("SELECT status,report FROM research_experiments WHERE id=?",(ident,)).fetchone()
    if row is None: raise KeyError(ident)
    if row["status"] != "COMPLETED" or not row["report"]:
        raise ValueError("Completed report required")
    windows=json.loads(row["report"]).get("windows",[])
    if not 0<=window<len(windows): raise ValueError("Invalid window")
    result=windows[window].get("result") or {}
    markers=[]
    for t in result.get("trades",[]):
        if t.get("symbol") != symbol: continue
        for kind,stamp,price in (("Simulated entry",t.get("opened_at"),t.get("entry")),
                                 ("Simulated exit",t.get("closed_at"),None)):
            if stamp is not None and start<=stamp<=end:
                markers.append({"kind":kind,"time":stamp,"price":price,"id":t["trade_id"]})
    for d in result.get("diagnostics",[]):
        for signal in d.get("signals",[]):
            if signal.get("symbol")==symbol and start<=d["time"]<=end:
                markers.append({"kind":"Signal observation","time":d["time"],
                                "price":signal.get("preferred_entry"),"id":signal["signal_id"],
                                "status":signal.get("status")})
    markers.sort(key=lambda m:(m["time"],m["id"]))
    return {"markers":markers[-500:],"total":len(markers)}


def dataset_catalog():
    with readonly(research_path()) as db:
        rows=db.execute("SELECT id,created,body FROM research_datasets ORDER BY created DESC")
        result=[]
        for row in rows:
            body=json.loads(row["body"])
            result.append({"id":row["id"],"created":row["created"],"quality":body["quality"],
                           "provenance":body["provenance"]})
        return result


def strategy_catalog():
    return [{"id":k,"enabled":v.enabled} for k,v in StrategyRegistry().configurations.items()]


def trade_detail(ident, window, trade_id):
    with readonly(research_path()) as db:
        row=db.execute("SELECT status,report FROM research_experiments WHERE id=?",(ident,)).fetchone()
    if row is None: raise KeyError(ident)
    if row["status"] != "COMPLETED" or not row["report"]:
        raise ValueError("Completed report required")
    windows=json.loads(row["report"]).get("windows",[])
    if not 0<=window<len(windows): raise ValueError("Invalid window")
    result=windows[window].get("result") or {}
    sim=result.get("simulation") or {}
    trade=next((t for t in sim.get("trades",[]) if t.get("trade_id")==trade_id),None)
    if trade is None: raise KeyError(trade_id)
    sid=trade.get("signal_id")
    return {"mode":"SIMULATION","experiment_id":ident,"window":window,"trade":trade,
        "orders":[o for o in sim.get("orders",[]) if o.get("id")==trade.get("order_id")],
        "events":[e for e in sim.get("events",[]) if e.get("trade_id")==trade_id
                  or (sid and e.get("signal_id")==sid)],
        "ledger":[e for e in sim.get("ledger",[]) if e.get("trade_id")==trade_id],
        "signals":[s for d in result.get("diagnostics",[]) for s in d.get("signals",[])
                   if sid and s.get("signal_id")==sid]}


def visual_analytics(result, simulation):
    """Display-only series from the persisted Phase 6 equity, ledger and closed trades."""
    import numpy as np
    from trading_agent.research.analytics import drawdown
    equity=result.get("equity") or []
    def sample(points):
        stride=max(1,(len(points)+999)//1000)
        out=points[::stride]
        if points and out[-1]!=points[-1]: out.append(points[-1])
        return out
    dd=drawdown([v for _,v in equity])
    ledger=simulation.get("ledger") or []
    trades=result.get("trades") or []
    def histogram(key):
        values=[float(t[key]) for t in trades if isinstance(t.get(key),(int,float))
                and np.isfinite(t[key])]
        if not values: return []
        counts,edges=np.histogram(values,bins=min(15,max(1,int(len(values)**.5))))
        return [{"lower":float(edges[i]),"upper":float(edges[i+1]),"count":int(n)}
                for i,n in enumerate(counts)]
    periods={}
    if equity:
        series=pd.Series([v for _,v in equity],index=pd.to_datetime([t for t,_ in equity],unit="ms",utc=True))
        initial=(simulation.get("account") or {}).get("starting_balance")
        for label,freq in (("daily","D"),("monthly","ME")):
            grouped=series.resample(freq).last().dropna()
            returns=grouped.pct_change()
            if len(returns) and initial: returns.iloc[0]=grouped.iloc[0]/initial-1
            periods[label]=[[int(t.value//1_000_000),float(v)] for t,v in returns.dropna().items()]
    return {"drawdown":sample([[t,float(v)] for (t,_),v in zip(equity,dd)]),
            "balance":sample([[e["timestamp"],e["balance"]] for e in ledger]),
            "returns":periods,"pnl_histogram":histogram("net"),
            "r_histogram":histogram("r_multiple"),"duration_histogram":histogram("duration_ms")}


def configured_calendar(ident,symbol):
    if not ident: return None
    with readonly(research_path()) as db:
        row=db.execute("SELECT spec FROM research_experiments WHERE id=?",(ident,)).fetchone()
    if row is None: raise KeyError(ident)
    spec=json.loads(row["spec"])
    instrument=spec.get("instruments",{}).get(symbol)
    if not instrument or not instrument.get("verified"):
        raise ValueError("Experiment has no verified instrument specification for this symbol")
    name=instrument.get("session_calendar")
    if name=="ALWAYS_OPEN": return None
    if not name or name not in spec.get("calendars",{}):
        raise ValueError("Experiment calendar is missing")
    from trading_agent.replay.sessions import calendar_from_config
    calendar=spec["calendars"][name]
    calendar_from_config(calendar)
    return calendar
