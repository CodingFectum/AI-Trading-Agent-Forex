"""Fixed, causal H4 → M15 → M5 BOS research preset. No broker connection.

UTC-aligned complete bins; two-left/two-right pivots become usable only after
confirmation. A close crossing a confirmed pivot establishes H4 direction.
M15 displacement requires a directional body >= 0.5 × SMA true range(14).
Within the next three complete M5 bars, a close beyond the M15 extreme
confirms entry. The M15 extreme plus 0.1 ATR defines the stop. Targets are
3R from the observable confirmation close quote; actual next-open fills may
change realized R. Portfolio decisions and fills use the Phase 5 simulator.
"""
from bisect import bisect_right
from itertools import groupby
import heapq
import json
import numpy as np
import pandas as pd
from trading_agent.replay.data import aggregate
from trading_agent.data.sessions import calendar_from_config
from trading_agent.risk_execution import (InstrumentSpec,RiskConfig,ExecutionConfig,Simulator,
                                          Side,Proposal,Bar)
from trading_agent.risk_execution.specs import round_price
from trading_agent.strategy_engine.models import stable_id
from .datasets import restore_frames
from .analytics import metrics, group_metrics, monte_carlo

PRESET = "bos_h4_m15_m5_v1"
MINUTE = 60_000


def structure(frame, tf):
    """Return complete UTC bars and causal break directions plus displacement."""
    b = aggregate(frame,tf)
    minutes = int(tf[:-1])*{"m":1,"h":60}[tf[-1]]
    if b.empty: return b, pd.DataFrame(index=b.index,columns=["break","atr","bias"])
    b = b.asfreq(f"{minutes}min")
    h,l,c,o = b.high,b.low,b.close,b.open
    atr = pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1).rolling(14).mean()
    others_h=pd.concat([h.shift(k) for k in (0,1,3,4)],axis=1).max(axis=1)
    others_l=pd.concat([l.shift(k) for k in (0,1,3,4)],axis=1).min(axis=1)
    valid=b.close.notna() & b.close.shift(1).notna() & b.close.shift(2).notna() & b.close.shift(3).notna() & b.close.shift(4).notna()
    hi=h.shift(2).where(valid & (h.shift(2)>others_h)).ffill().shift()
    lo=l.shift(2).where(valid & (l.shift(2)<others_l)).ffill().shift()
    up=(c>hi)&(c.shift()<=hi)
    down=(c<lo)&(c.shift()>=lo)
    direction=pd.Series(np.where(up,1,np.where(down,-1,0)),index=b.index)
    bias=direction.replace(0,np.nan).ffill().fillna(0)
    displacement=((direction==1)&((c-o)>=.5*atr))|((direction==-1)&((o-c)>=.5*atr))
    f=pd.DataFrame({"break":direction,"atr":atr,"bias":bias,"displacement":displacement})
    return b.loc[b.close.notna()], f.loc[b.close.notna()]


def setups(frame):
    """Map confirmation close time to a causal setup record for one symbol."""
    h4,hf=structure(frame,"4h")
    m15,f=structure(frame,"15m")
    m5=aggregate(frame,"5m")
    if h4.empty or m15.empty or m5.empty: return {}
    hclose=h4.index.as_unit("ms").asi8+14_400_000
    lstart=m5.index.as_unit("ms").asi8
    result={}
    for i in np.flatnonzero(f.displacement.to_numpy(dtype=bool)):
        stamp=int(m15.index[i].value//1_000_000)+900_000
        direction=int(f["break"].iloc[i])
        k=int(np.searchsorted(hclose,stamp,side="right"))-1
        if k<0 or stamp-int(hclose[k])>28_800_000 or int(hf.bias.iloc[k])!=direction: continue
        a=float(f.atr.iloc[i])
        if not np.isfinite(a) or a<=0: continue
        row=m15.iloc[i]
        stop=float(row.low-.1*a if direction==1 else row.high+.1*a)
        level=float(row.high if direction==1 else row.low)
        j=int(np.searchsorted(lstart,stamp))
        for z in range(j,min(j+3,len(m5))):
            if int(lstart[z])!=stamp+(z-j)*300_000: break
            bar=m5.iloc[z]
            if (direction==1 and bar.low<=stop) or (direction==-1 and bar.high>=stop): break
            if direction*(bar.close-level)>0:
                at=int(lstart[z])+300_000
                result[at]={"direction":direction,"stop":stop,"reference":float(bar.close),
                    "setup_at":stamp,"h4_close":int(hclose[k]),"level":level}
                break
    return result


class CalendarSimulator(Simulator):
    """Use the same session intervals as Simulator, precomputed for the run."""
    def __init__(self,specs,risk,execution,calendars,start,end):
        super().__init__(specs,risk,execution,calendars=calendars)
        self.intervals={}
        for symbol,s in specs.items():
            if s.session_calendar=="ALWAYS_OPEN":
                self.intervals[symbol]=None
            else:
                if s.session_calendar not in self.calendars: raise ValueError("Missing broker calendar")
                windows=self.calendars[s.session_calendar].windows(start,end+MINUTE)
                self.intervals[symbol]=([a for a,_ in windows],[b for _,b in windows])

    def session_open(self,symbol,at):
        intervals=self.intervals.get(symbol)
        if intervals is None: return self.specs[symbol].session_calendar=="ALWAYS_OPEN"
        starts,ends=intervals
        i=bisect_right(starts,at)-1
        return i>=0 and at+MINUTE<=ends[i]


def run_period(body,spec,candidate,period,*,cancelled=lambda:False):
    frames=restore_frames(body)
    symbols=sorted(spec["symbols"])
    start,end=period
    specs={s:InstrumentSpec(**spec["instruments"][s]) for s in symbols}
    risk=RiskConfig(**candidate.get("risk",{}))
    execution=ExecutionConfig(**candidate["execution"])
    sim=CalendarSimulator(specs,risk,execution,spec["calendars"],start,end)
    # Historical prefix is used only for indicators. No orders before the window.
    warm=start-int(spec.get("warmup_days",90))*86_400_000
    events={}
    for symbol in symbols:
        f=frames[symbol]
        f=f.loc[(f.index>=pd.Timestamp(warm,unit="ms",tz="UTC")) &
                (f.index<pd.Timestamp(end,unit="ms",tz="UTC"))]
        if f.empty: raise ValueError(f"No observed candles for {symbol}")
        frames[symbol]=f
        for at,event in setups(f).items():
            if start<=at<end: events.setdefault(at,[]).append((symbol,event))
    streams=[]
    def stream(symbol,frame):
        frame=frame.loc[frame.index>=pd.Timestamp(start,unit="ms",tz="UTC")]
        for stamp,row in zip(frame.index.as_unit("ms").asi8,frame[["open","high","low","close"]].itertuples(index=False,name=None)):
            yield int(stamp),symbol,row
    for s in symbols: streams.append(stream(s,frames[s]))
    equity=[]; diagnostics=[]; context={}; skipped=0
    for index,(at,group) in enumerate(groupby(heapq.merge(*streams,key=lambda x:(x[0],x[1])),key=lambda x:x[0])):
        if index % 500 == 0 and cancelled(): raise InterruptedError("Experiment cancelled")
        rows=list(group)
        active=any(t.open_volume for t in sim.portfolio.trades.values()) or bool(sim.portfolio.reservations)
        if sim.clock is not None and not active and at+MINUTE not in events: continue
        bars=[Bar(s,at,*map(float,values)) for _,s,values in rows if sim.session_open(s,at)]
        if not bars: continue
        # Request flat at the daily cutoff or the end of the evaluation window.
        if at % 86_400_000 >= (20*60+45)*MINUTE or at>=end-MINUTE:
            for t in sim.portfolio.trades.values():
                if t.open_volume: sim.request_exit(t.id,"RESEARCH_CUTOFF")
        snapshot=sim.step(bars)
        equity.append((at+MINUTE,float(snapshot["equity"])))
        proposals=[]
        for symbol,event in sorted(events.get(at+MINUTE,[]),key=lambda x:x[0]):
            if symbol not in {b.symbol for b in bars} or (at+MINUTE)%86_400_000 >= (20*60+45)*MINUTE:
                skipped+=1; continue
            s=specs[symbol]; d=event["direction"]; side=Side.BUY if d==1 else Side.SELL
            entry=sim.entry_quote(symbol,side,event["reference"])
            stop=round_price(event["stop"]+(s.spread if d==-1 else 0),s.tick_size,d==-1)
            if d*(entry-stop)<=0: skipped+=1;continue
            target=round_price(entry+d*3*abs(entry-stop),s.tick_size,d==1)
            sid=stable_id(PRESET,symbol,at+MINUTE,d)
            context[sid]={**event,"preset":PRESET}
            proposals.append(Proposal(sid,symbol,side,entry,stop,(target,),
                expires_at=at+2*MINUTE,strategy_id=PRESET,source_setup_ids=(sid,)))
        if proposals: sim.submit_many(proposals)
    if sim.clock is None:
        # No qualifying setups is a valid result when the period has data.
        raise ValueError("No executable session observations in window")
    report=json.loads(sim.export_report())
    trades=[]
    for row in report["trades"]:
        if row["state"]!="CLOSED": continue
        t=sim.portfolio.trades[row["trade_id"]]
        trades.append({**row,"strategy":PRESET,"timeframe":"15m","side":t.proposal.side.value,
                       "opened_at":t.opened_at,"closed_at":t.closed_at,"regime":"unknown",
                       "volatility":"unknown","setup_context":context.get(t.proposal.signal_id)})
    trades.sort(key=lambda t:(t["closed_at"],t["trade_id"]))
    initial=risk.starting_balance
    m=metrics(trades,equity,initial,seed=spec.get("seed",42))
    m["orders_rejected"]=sum(e["kind"]=="ORDER_REJECTED" for e in report["events"])
    m["skipped_setups"]=skipped
    return {"metrics":m,"trades":trades,"equity":equity,"diagnostics":[],
            "groups":{k:group_metrics(trades,k,initial,spec.get("seed",42)) for k in
                      ("symbol","strategy","timeframe","side","regime","volatility")},
            "monte_carlo":monte_carlo([t["net"] for t in trades],initial),
            "simulation":report,"strategy_errors":[],
            "open_positions_at_end":sum(t.open_volume>0 for t in sim.portfolio.trades.values())}
