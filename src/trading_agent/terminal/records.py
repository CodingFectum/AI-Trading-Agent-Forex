"""Read-only projections of persisted Phase 6 observations and Phase 5 records."""
import json

from .service import readonly, research_path


def window_result(ident, window):
    with readonly(research_path()) as db:
        row=db.execute("SELECT status,report FROM research_experiments WHERE id=?",(ident,)).fetchone()
    if row is None: raise KeyError(ident)
    if row["status"]!="COMPLETED" or not row["report"]:
        raise ValueError("Completed experiment required")
    windows=json.loads(row["report"]).get("windows",[])
    if not 0<=window<len(windows): raise ValueError("Invalid window")
    return windows[window].get("result") or {}


def observations(ident, window=0, strategy="", state="", start=0, end=0, offset=0, limit=100):
    result=window_result(ident,window)
    if end and end<start: raise ValueError("End precedes start")
    rows=[]
    setups={}
    for d in result.get("diagnostics",[]):
        at=d["time"]
        if at<start or (end and at>end): continue
        for decision in d.get("decisions",[]):
            sid=decision.get("setup_id")
            if sid and (not strategy or decision.get("strategy_id")==strategy):
                entry=setups.setdefault(sid,{"setup_id":sid,"strategy_id":decision.get("strategy_id"),
                    "first_observed":at,"last_observed":at,"observations":0})
                entry["last_observed"]=at
                entry["observations"]+=1
        for signal in d.get("signals",[]):
            if strategy and strategy not in signal.get("originating_strategy_ids",[]): continue
            if state and signal.get("status")!=state: continue
            rows.append({"time":at,**signal})
    rows.sort(key=lambda x:(x["time"],x.get("signal_id","")),reverse=True)
    return {"signals":rows[offset:offset+limit],"signal_count":len(rows),
            "setups":sorted(setups.values(),key=lambda x:x["last_observed"],reverse=True)[:500],
            "setup_count":len(setups),"setup_basis":"Distinct setup IDs in recorded eligibility decisions",
            "offset":offset}


def trace(ident, window, kind, record_id):
    if kind not in ("setup","signal","order","trade") or not record_id:
        raise ValueError("Valid record kind and ID required")
    result=window_result(ident,window)
    sim=result.get("simulation") or {}
    diagnostics=result.get("diagnostics") or []
    signals=[{"time":d["time"],**s} for d in diagnostics for s in d.get("signals",[])]
    decisions=[{"time":d["time"],**s} for d in diagnostics for s in d.get("decisions",[])]
    orders=sim.get("orders") or []
    trades=sim.get("trades") or []
    events=sim.get("events") or []
    ledger=sim.get("ledger") or []
    ids={k:set() for k in ("setup","signal","order","trade")}
    ids[kind].add(record_id)
    # Follow only explicit identifiers on persisted records.
    def add(k,v):
        if v: ids[k].add(v)
    def links(record, mapping):
        for key,typ in mapping:
            value=record.get(key)
            for v in value if isinstance(value,(list,tuple)) else [value]:
                add(typ,v)
    while True:
        size=sum(map(len,ids.values()))
        for s in signals:
            if s.get("signal_id") in ids["signal"] or ids["setup"].intersection(s.get("source_setup_ids",[])):
                links(s,[("signal_id","signal"),("source_setup_ids","setup")])
        for o in orders:
            p=o.get("proposal") or {}
            if o.get("id") in ids["order"] or p.get("signal_id") in ids["signal"] or ids["setup"].intersection(p.get("source_setup_ids",[])):
                add("order",o.get("id"))
                links(p,[("signal_id","signal"),("source_setup_ids","setup")])
        for t in trades:
            if t.get("trade_id") in ids["trade"] or t.get("order_id") in ids["order"] or t.get("signal_id") in ids["signal"]:
                links(t,[("trade_id","trade"),("order_id","order"),("signal_id","signal")])
        if sum(map(len,ids.values()))==size: break
    matched_signals=[s for s in signals if s.get("signal_id") in ids["signal"]]
    matched_orders=[o for o in orders if o.get("id") in ids["order"]]
    matched_trades=[t for t in trades if t.get("trade_id") in ids["trade"]]
    matched_decisions=[d for d in decisions if d.get("setup_id") in ids["setup"]]
    matched_events=[e for e in events if any(e.get(k+"_id") in ids[k] for k in ("signal","order","trade"))]
    matched_ledger=[e for e in ledger if any(e.get(k+"_id") in ids[k] for k in ("signal","order","trade"))]
    missing=[]
    for name,records in (("strategy setup details",[]),("signal observations",matched_signals),
                         ("order",matched_orders),("trade",matched_trades),("accounting entries",matched_ledger)):
        if not records: missing.append(name)
    if not any(e.get("kind") in ("FILL","PARTIAL_FILL") for e in matched_events): missing.append("fill")
    if not any(e.get("kind","").startswith(("RISK_","FILL_RISK_")) for e in matched_events): missing.append("risk decision")
    return {"mode":"SIMULATION","experiment_id":ident,"window":window,"ids":{k:sorted(v) for k,v in ids.items()},
            "signals":matched_signals[-100:],"decisions":matched_decisions[-100:],"orders":matched_orders,
            "trades":matched_trades,"events":matched_events[-500:],"ledger":matched_ledger[-500:],
            "missing":missing,"note":"Full strategy setup records and signal transitions are not persisted in this report."}


def exposure_summary(sim):
    """Descriptive entry-price exposure in native units, never a risk decision."""
    from collections import defaultdict
    orders={o["id"]:o for o in sim.get("orders",[]) if o.get("id")}
    specs=sim.get("specifications") or {}
    instruments=defaultdict(lambda:{"buy_lots":0.,"sell_lots":0.,"initial_risk":0.})
    currencies=defaultdict(lambda:{"long_units":0.,"short_units":0.})
    unknown=0
    for trade in sim.get("trades",[]):
        volume=trade.get("open_volume",0)
        if not volume or volume<=0: continue
        order=orders.get(trade.get("order_id"),{})
        side=(order.get("proposal") or {}).get("side")
        symbol=trade.get("symbol")
        if not symbol or side not in ("BUY","SELL"):
            unknown+=1
            continue
        item=instruments[symbol]
        item["buy_lots" if side=="BUY" else "sell_lots"]+=volume
        item["initial_risk"]+=trade.get("initial_risk") or 0
        spec=specs.get(symbol) or {}
        price=trade.get("entry")
        contract=spec.get("contract_size")
        if not (spec.get("base") and spec.get("quote") and contract and price):
            unknown+=1
            continue
        units=volume*contract
        legs=((spec["base"],units),(spec["quote"],-units*price))
        for currency,amount in legs:
            amount*=1 if side=="BUY" else -1
            currencies[currency]["long_units" if amount>0 else "short_units"]+=abs(amount)
    groups=(sim.get("risk") or {}).get("correlation_groups") or []
    correlated=[{"group":name,"members":{s:dict(instruments[s]) for s in symbols if s in instruments}}
                for name,symbols in groups]
    account=sim.get("account") or {}
    limits=sim.get("risk") or {}
    count=sum(t.get("open_volume",0)>0 for t in sim.get("trades",[]))
    utilization={}
    if limits.get("max_positions"):
        utilization["position_count_fraction"]=count/limits["max_positions"]
    if limits.get("max_drawdown") and account.get("drawdown") is not None:
        utilization["current_drawdown_limit_fraction"]=account["drawdown"]/limits["max_drawdown"]
    return {"basis":"End-of-window open volume at recorded entry prices; currency legs in native units, no account conversion.",
            "instruments":dict(instruments),"currencies":dict(currencies),"correlation_groups":correlated,
            "unclassified_positions_or_legs":unknown,"open_position_count":count,"utilization":utilization}


def portfolio(ident,window=0):
    result=window_result(ident,window)
    sim=result.get("simulation") or {}
    return {"mode":"END_OF_WINDOW_SIMULATION","account":sim.get("account"),"limits":sim.get("risk"),
        "specifications":sim.get("specifications"),"clock":sim.get("clock"),
        "open_trades":[t for t in sim.get("trades",[]) if t.get("open_volume",0)>0],
        "pending_orders":[{**o,"remaining_volume":max(0.,o.get("volume",0)-o.get("filled_volume",0))}
            for o in sim.get("orders",[]) if o.get("state") in ("PENDING","PARTIALLY_FILLED")],
        "risk_events":[e for e in sim.get("events",[]) if e.get("kind","").startswith(
            ("RISK_","FILL_RISK_","SIZING","KILL_SWITCH"))][-200:],
        "mean_gross_exposure":(result.get("metrics") or {}).get("mean_gross_exposure"),
        "mean_used_margin":(result.get("metrics") or {}).get("mean_used_margin"),
        "exposure":exposure_summary(sim),
        "unavailable":["Account-currency marked exposure and full risk-limit utilization",
                       "Historical exposure and limit utilization series"]}


def quality(symbol,start,end,ident=None):
    from .service import read_minutes
    from trading_agent.replay.data import audit_frame
    from trading_agent.replay.sessions import audit_session, calendar_from_config
    if end<=start or end-start>129600*60000:
        raise ValueError("Select a range of at most 90 days")
    frame=read_minutes(symbol,start,end)
    if frame.empty: return {"rows":0,"calendar":None,"note":"No candles in selected range"}
    report=audit_frame(frame)
    report["calendar"]=None
    if ident:
        with readonly(research_path()) as db:
            row=db.execute("SELECT spec FROM research_experiments WHERE id=?",(ident,)).fetchone()
        if row is None: raise KeyError(ident)
        spec=json.loads(row["spec"])
        instrument=spec.get("instruments",{}).get(symbol,{})
        name=instrument.get("session_calendar")
        if name and name!="ALWAYS_OPEN" and name in spec.get("calendars",{}):
            cal=calendar_from_config(spec["calendars"][name])
            report["calendar"]=audit_session(frame,cal)
            report["calendar_source"]="Experiment configuration; broker verification is the caller's responsibility"
        report["instrument_specification"]=instrument or None
    report["freshness_note"]="Latest observed M1 is not a live quote; gaps include closures unless a calendar is applied."
    return report
