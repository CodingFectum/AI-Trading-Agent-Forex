import numpy as np
import pandas as pd
import pytest
from trading_agent.research import bos_preset as bos
from trading_agent.research.datasets import prepare_dataset
from trading_agent.risk_execution import ExecutionConfig


def candles(n=2880, seed=19, price=1.1):
    rng=np.random.default_rng(seed)
    close=price+np.cumsum(rng.normal(0,.00012,n))
    op=np.r_[price,close[:-1]]
    return pd.DataFrame(dict(open=op,high=np.maximum(op,close)+.00004,
        low=np.minimum(op,close)-.00004,close=close,volume=np.ones(n)),
        index=pd.date_range("2026-01-05",periods=n,freq="min",tz="UTC"))


def test_setups_are_prefix_invariant():
    frame=candles(60*24*12)
    full=bos.setups(frame)
    cutoff=int(frame.index[60*24*9].timestamp()*1000)
    prefix=bos.setups(frame.loc[frame.index < pd.Timestamp(cutoff,unit="ms",tz="UTC")])
    assert prefix
    assert prefix == {t:e for t,e in full.items() if t<=cutoff}
    assert all(e["h4_close"]<=e["setup_at"]<t for t,e in prefix.items())


def test_slippage_ticks_scale_with_instrument():
    ex=ExecutionConfig(slippage_ticks=2)
    assert ex.for_tick(.00001)==pytest.approx(.00002)
    assert ex.for_tick(.001)==pytest.approx(.002)
    with pytest.raises(ValueError): ExecutionConfig(slippage_ticks=-1)


def test_preset_uses_portfolio_risk_and_records(monkeypatch):
    frame=candles()
    _,body=prepare_dataset({"EURUSD":frame,"GBPUSD":frame},{"source":"synthetic test","price_basis":"bid"})
    start=int(frame.index[0].timestamp()*1000)
    end=start+len(frame)*60000
    def fake_setups(f):
        at=start+60*60000
        return {at:{"direction":1,"stop":float(f.close.iloc[59])-.001,
                    "reference":float(f.close.iloc[59]),"setup_at":at-300000,
                    "h4_close":at-14400000,"level":float(f.close.iloc[59])}}
    monkeypatch.setattr(bos,"setups",fake_setups)
    specs={}
    for s in ("EURUSD","GBPUSD"):
        specs[s]=dict(symbol=s,base=s[:3],quote=s[3:],contract_size=100000,
            min_volume=.01,max_volume=100,volume_step=.01,tick_size=.00001,pip_size=.0001,
            leverage=100,spread=.00003,commission_per_lot=3.5,account_currency="USD",
            verified=True,source="synthetic",session_calendar="ALWAYS_OPEN")
    spec=dict(symbols=list(specs),instruments=specs,calendars={},warmup_days=90)
    result=bos.run_period(body,spec,{"execution":{"slippage_ticks":2},"risk":{}},(start,end))
    events=result["simulation"]["events"]
    assert any(e["kind"].startswith("RISK_") for e in events)
    assert result["simulation"]["reconciled"]
    assert len(result["simulation"]["orders"])==2
    assert result["equity"]


def test_fixed_preset_full_research_job(tmp_path):
    from trading_agent.research import ResearchStore, execute
    frame=candles(60*24*4)
    store=ResearchStore(tmp_path/"research.sqlite")
    dataset=store.register({"EURUSD":frame},{"source":"synthetic","price_basis":"bid"})
    start=int(frame.index[0].timestamp()*1000)
    day=86_400_000
    spec=dict(name="fixed preset",dataset_id=dataset,symbols=["EURUSD"],timeframes=["15m"],
        instruments={"EURUSD":dict(symbol="EURUSD",base="EUR",quote="USD",contract_size=100000,
            min_volume=.01,max_volume=100,volume_step=.01,tick_size=.00001,pip_size=.0001,
            leverage=100,spread=.00003,commission_per_lot=3.5,account_currency="USD",
            verified=True,source="synthetic",session_calendar="ALWAYS_OPEN",
            long_swap_per_lot=0,short_swap_per_lot=0)},
        calendars={},candidates=[dict(id="bos",preset=bos.PRESET,
            strategies={"market_structure_breakout":{}},execution={"slippage":0,"slippage_ticks":2})],
        windows=[dict(train=[start,start+day],validation=[start+day,start+2*day],
                      test=[start+2*day,start+4*day])],cost_multipliers=[1,2])
    report=execute(store,spec)
    assert report["windows"][0]["selected"]=="bos"
    assert report["windows"][0]["result"]["simulation"]["reconciled"]
    assert set(report["windows"][0]["cost_stress"])=={"1","2"}
