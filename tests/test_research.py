"""Phase 6 research contracts and causal integration."""
from copy import deepcopy
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from trading_agent.research import ResearchStore, prepare_dataset, Window, walk_forward
from trading_agent.research.datasets import restore_frames
from trading_agent.research.analytics import metrics, bootstrap_trades, monte_carlo, benjamini_hochberg
from trading_agent.research.experiments import execute, validate_spec, software_version, aligned_correlation
from trading_agent.research.runner import run_period
from trading_agent.research.reports import annotate


def frame(n=60):
    idx=pd.date_range("2025-01-06",periods=n,freq="min",tz="UTC")
    c=1.1+np.arange(n)*.00001
    return pd.DataFrame(dict(open=c,high=c+.0001,low=c-.0001,close=c,volume=np.ones(n)),index=idx)


def setup(tmp_path,n=60):
    store=ResearchStore(tmp_path/"research.sqlite")
    f=frame(n)
    ident=store.register({"EURUSD":f},{"source":"synthetic","price_basis":"bid"})
    start=int(f.index[0].timestamp()*1000)
    spec=dict(dataset_id=ident,symbols=["EURUSD"],timeframes=["5m"],
        instruments={"EURUSD":dict(symbol="EURUSD",base="EUR",quote="USD",contract_size=100000,
            min_volume=.01,max_volume=100,volume_step=.01,tick_size=.00001,pip_size=.0001,
            leverage=100,spread=.0001,commission_per_lot=3.5,account_currency="USD",
            verified=True,source="synthetic fixture",session_calendar="ALWAYS_OPEN",
            long_swap_per_lot=0.,short_swap_per_lot=0.)},
        calendars={},candidates=[{"id":"breakout","strategies":{"market_structure_breakout":{}},"execution":{"slippage":0.}}],
        windows=[dict(train=[start,start+600000],validation=[start+600000,start+1200000],
                      test=[start+1200000,start+1800000])],seed=42,cost_multipliers=[],
        software=software_version())
    return store,f,spec,start


def test_fingerprint_roundtrip_and_conflicts(tmp_path):
    store,f,s,_=setup(tmp_path)
    assert store.register({"EURUSD":f},{"source":"synthetic","price_basis":"bid"})==s["dataset_id"]
    pd.testing.assert_frame_equal(restore_frames(store.dataset(s["dataset_id"]))["EURUSD"],f,check_freq=False)
    changed=f.copy()
    changed.iloc[0,changed.columns.get_loc("volume")]=2
    with pytest.raises(ValueError,match="Conflicting"): store.register({"EURUSD":changed},{"source":"synthetic","price_basis":"bid"})
    assert store.register({"EURUSD":changed},{"source":"synthetic","price_basis":"bid"},allow_conflicting_version=True)!=s["dataset_id"]


def test_gaps_duplicates_and_invalid_prices(tmp_path):
    f=frame()
    _,body=prepare_dataset({"EURUSD":f.drop(f.index[5])},{"source":"test","price_basis":"bid"})
    assert body["quality"]["EURUSD"]["missing_minutes"]==1
    with pytest.raises(ValueError): prepare_dataset({"EURUSD":pd.concat([f,f])},{"source":"test","price_basis":"bid"})
    f.iloc[0,f.columns.get_loc("high")]=0
    with pytest.raises(ValueError): prepare_dataset({"EURUSD":f},{"source":"test","price_basis":"bid"})


def test_splits_and_embargo():
    w=walk_forward(0,150,30,10,10,embargo_ms=2)
    assert len(w)==5
    assert w[0]==Window((0,30),(32,42),(44,54))
    assert w[1].validation[0]>=w[0].test[1]
    assert walk_forward(0,150,30,10,10,expanding=True)[1].train==(0,50)
    with pytest.raises(ValueError): Window((0,10),(9,20),(20,30))


def test_metrics_known_values_and_uncertainty():
    trades=[dict(net=x,r_multiple=x/10,duration_ms=100) for x in (10,-5,20,-10)]
    m=metrics(trades,[(1,1010),(2,1005),(3,1025),(4,1015)],1000)
    assert m["profit_factor"]==2
    assert m["expectancy"]==3.75
    assert m["max_drawdown"]==pytest.approx(10/1025)
    assert m["average_r"]==pytest.approx(.375)
    assert m["sharpe_daily_252"] is None
    assert not m["bootstrap"]["available"]


def test_seeded_block_bootstrap_and_fdr():
    a=list(range(-10,11))
    assert monte_carlo(a,1000,iterations=20,seed=3)==monte_carlo(a,1000,iterations=20,seed=3)
    assert bootstrap_trades(a,iterations=20,seed=3)==bootstrap_trades(a,iterations=20,seed=3)
    assert benjamini_hochberg([.01,.04,.2])["reject"]==[True,False,False]


def test_immutable_completed_and_cancellation(tmp_path):
    store,_,spec,_=setup(tmp_path)
    ident=store.create(spec)
    assert store.transition(ident,"CREATED","VALIDATING")
    assert store.transition(ident,"VALIDATING","RUNNING")
    assert store.transition(ident,"RUNNING","COMPLETED",report={"value":1})
    assert store.get(ident)["report"]=={"value":1}
    with store.connect() as db, pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE research_experiments SET report='{}' WHERE id=?",(ident,))
    other=store.create(spec)
    store.cancel(other)
    assert store.get(other)["status"]=="CANCELLED"


def test_actual_phase_five_pipeline_repeatable_and_no_future(tmp_path):
    store,f,spec,start=setup(tmp_path)
    body=store.dataset(spec["dataset_id"])
    period=tuple(spec["windows"][0]["test"])
    a=run_period(body,spec,spec["candidates"][0],period)
    altered=f.copy()
    altered.loc[altered.index>=pd.Timestamp(period[1],unit="ms",tz="UTC"),["open","high","low","close"]]*=2
    _,future=prepare_dataset({"EURUSD":altered},{"source":"synthetic","price_basis":"bid"})
    b=run_period(future,spec,spec["candidates"][0],period)
    assert a==b
    assert a["simulation"]["reconciled"]
    assert all(t>=period[0] for t,_ in a["equity"])


def test_selection_only_sees_training_and_validation(tmp_path):
    store,_,spec,_=setup(tmp_path)
    spec["candidates"].append({"id":"other","strategies":{"fvg_retracement":{}},"execution":{"slippage":0.}})
    spec["min_validation_trades"]=1
    calls=[]
    def fake(body,s,c,period,**kwargs):
        calls.append((c["id"],tuple(period)))
        n=2 if c["id"]=="other" else 1
        m=metrics([dict(net=10,r_multiple=1,duration_ms=1)]*n,[],10000,bootstrap=False)
        return dict(metrics=m,trades=[],equity=[])
    r=execute(store,spec,period_runner=fake)
    assert r["windows"][0]["selected"]=="other"
    test=tuple(spec["windows"][0]["test"])
    assert [c for c,p in calls if p==test]==["other"]
    assert r["qualification"]=="INSUFFICIENT_DATA"


def test_invalid_specs_and_ai_protected(tmp_path):
    store,_,spec,_=setup(tmp_path)
    body=store.dataset(spec["dataset_id"])
    broken=deepcopy(spec)
    broken["windows"][0]["validation"][1]=broken["windows"][0]["test"][1]
    with pytest.raises(ValueError): validate_spec(broken,body)
    ident=store.create(spec)
    with pytest.raises(ValueError,match="completed"): annotate(store,ident,model="unused")
    assert not aligned_correlation({})["available"]


def test_api_persistence(tmp_path,monkeypatch):
    monkeypatch.setenv("RESEARCH_DB",str(tmp_path/"api.sqlite"))
    from fastapi.testclient import TestClient
    from trading_agent.research.api import resources
    from trading_agent.replay.api import app
    resources.cache_clear()
    store,_,spec,_=setup(tmp_path)
    # Register the same dataset in the API store.
    api_store,_=resources()
    api_store.register({"EURUSD":frame()},{"source":"synthetic","price_basis":"bid"})
    client=TestClient(app)
    response=client.post("/api/research/experiments",json={k:v for k,v in spec.items() if k!="software"} | {"name":"test"})
    assert response.status_code==200,response.text
    ident=response.json()["id"]
    assert client.get(f"/api/research/experiments/{ident}/status").json()["status"]=="CREATED"
    assert client.post(f"/api/research/experiments/{ident}/cancel").json()["status"]=="CANCELLED"
    assert client.get(f"/api/research/experiments/{ident}/results/report").status_code==409
    resources.cache_clear()


def test_timezone_normalization():
    f=frame()
    local=f.copy()
    local.index=local.index.tz_convert("Asia/Karachi")
    a,_=prepare_dataset({"EURUSD":f},{"source":"test","price_basis":"bid"})
    b,_=prepare_dataset({"EURUSD":local},{"source":"test","price_basis":"bid"})
    assert a==b
    local.index=local.index.tz_localize(None)
    with pytest.raises(ValueError,match="Timezone"): prepare_dataset({"EURUSD":local},{"source":"test","price_basis":"bid"})


def test_tuning_view_excludes_all_test_and_future_rows(tmp_path):
    store,_,spec,start=setup(tmp_path,120)
    spec["windows"].append(dict(train=[start,start+3000000],validation=[start+3000000,start+3600000],
                                test=[start+3600000,start+4200000]))
    seen=[]
    def fake(body,cfg,candidate,period,**kw):
        stamps=[r[0] for r in body["rows"]["EURUSD"]]
        assert all(t<period[1] for t in stamps)
        if tuple(period) in [tuple(w[k]) for w in spec["windows"] for k in ("train","validation")]:
            assert not any(w["test"][0]<=t<w["test"][1] for t in stamps for w in spec["windows"])
        seen.append(tuple(period))
        return dict(metrics=metrics([],[],10000),trades=[],equity=[])
    execute(store,spec,period_runner=fake)
    assert len(seen)==6


def test_invalid_overlapping_validation_rejected(tmp_path):
    store,_,spec,start=setup(tmp_path,120)
    spec["windows"].append(dict(train=[start,start+600000],validation=[start+1200000,start+1800000],
                                test=[start+3600000,start+4200000]))
    with pytest.raises(ValueError,match="protected test"): validate_spec(spec,store.dataset(spec["dataset_id"]))


def test_background_api_completes_and_reports(tmp_path,monkeypatch):
    import time
    monkeypatch.setenv("RESEARCH_DB",str(tmp_path/"api.sqlite"))
    from fastapi.testclient import TestClient
    from trading_agent.research.api import resources
    from trading_agent.replay.api import app
    resources.cache_clear()
    _,_,spec,_=setup(tmp_path)
    store,_=resources()
    store.register({"EURUSD":frame()},{"source":"synthetic","price_basis":"bid"})
    with TestClient(app) as client:
        payload={k:v for k,v in spec.items() if k!="software"} | {"name":"integration"}
        response=client.post("/api/research/experiments",json=payload)
        assert response.status_code==200,response.text
        ident=response.json()["id"]
        assert client.post(f"/api/research/experiments/{ident}/start").status_code==200
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            status=client.get(f"/api/research/experiments/{ident}/status").json()
            if status["status"] in ("COMPLETED","FAILED","CANCELLED"): break
            time.sleep(.05)
        assert status["status"]=="COMPLETED",status
        report=client.get(f"/api/research/experiments/{ident}/results/report").json()
        assert report["qualification"]=="INSUFFICIENT_DATA"
        assert report["windows"][0]["result"]["simulation"]["reconciled"]
        assert "Research experiment" in client.get(f"/api/research/experiments/{ident}/report.md").text
        assert client.post(f"/api/research/experiments/{ident}/start").status_code==409
    resources.cache_clear()


def test_comparison_and_stress_do_not_select_on_test(tmp_path):
    store,_,spec,_=setup(tmp_path)
    spec["candidates"].append({"id":"other","strategies":{"fvg_retracement":{}},"execution":{"slippage":0.}})
    spec.update(compare_candidates=True,cost_multipliers=[1,2],min_validation_trades=1)
    test=tuple(spec["windows"][0]["test"])
    def fake(body,cfg,candidate,period,**kw):
        # A large OOS outcome must not influence the validation selection.
        pnl=1000 if tuple(period)==test and candidate["id"]=="breakout" else 5 if candidate["id"]=="other" else 1
        ts=[dict(net=pnl,r_multiple=1,duration_ms=1)]
        return dict(metrics=metrics(ts,[],10000),trades=ts,equity=[],diagnostics=[])
    report=execute(store,spec,period_runner=fake)
    assert report["windows"][0]["selected"]=="other"
    assert set(report["comparison_summary"])=={"breakout","other"}
    assert set(report["windows"][0]["cost_stress"])=={"1","2"}


def test_annotation_cannot_modify_report(tmp_path,monkeypatch):
    from trading_agent.research import reports
    store,_,spec,_=setup(tmp_path)
    ident=store.create(spec)
    store.transition(ident,"CREATED","VALIDATING")
    store.transition(ident,"VALIDATING","RUNNING")
    original={"aggregate":{"trades":2,"max_drawdown":.1},"windows":[],"multiple_testing":{}}
    store.transition(ident,"RUNNING","COMPLETED",report=original)
    import trading_agent.replay.ollama as ollama
    monkeypatch.setattr(ollama,"post_chat",lambda *args:{"message":{"content":json.dumps({
        "observations":[{"category":"sample_size","evidence":"aggregate.trades"}]})}})
    note=reports.annotate(store,ident,model="test")
    assert note["requires_independent_validation"]
    assert store.get(ident)["report"]==original
    monkeypatch.setattr(ollama,"post_chat",lambda *args:{"message":{"content":json.dumps({
        "observations":[{"category":"sample_size","evidence":"windows"}]})}})
    with pytest.raises(ValueError,match="Unsupported"): reports.annotate(store,ident,model="test")


def test_multi_symbol_pipeline_and_multiple_timeframes(tmp_path):
    store,f,spec,start=setup(tmp_path)
    second=f.copy()
    second[["open","high","low","close"]]*=1.1
    ident=store.register({"EURUSD":f,"GBPUSD":second},{"source":"synthetic multi","price_basis":"bid"})
    spec["dataset_id"]=ident
    spec["symbols"].append("GBPUSD")
    spec["timeframes"]=["1m","5m"]
    spec["instruments"]["GBPUSD"]={**spec["instruments"]["EURUSD"],"symbol":"GBPUSD","base":"GBP"}
    body=store.dataset(ident)
    validate_spec(spec,body)
    result=run_period(body,spec,spec["candidates"][0],(start+1200000,start+1500000))
    assert result["simulation"]["reconciled"]
    assert len(result["equity"])==5


def test_daily_metrics_and_multiple_testing():
    from trading_agent.research.analytics import benjamini_yekutieli, block_mean_null_p
    day=86400000
    eq=[(i*day,1000*(1.001**i)) for i in range(1,31)]
    m=metrics([],eq,1000)
    assert m["observed_days"]==30
    assert m["sharpe_daily_252"] is not None
    assert benjamini_yekutieli([.01,.04,.2])["adjusted_p"][0]==pytest.approx(.055)
    assert block_mean_null_p([1]*10) is None
    assert block_mean_null_p(list(range(-10,11)),iterations=30)==block_mean_null_p(list(range(-10,11)),iterations=30)


def test_execution_assumptions_must_be_explicit(tmp_path):
    store,_,spec,_=setup(tmp_path)
    spec["candidates"][0].pop("execution")
    with pytest.raises(ValueError,match="slippage"): validate_spec(spec,store.dataset(spec["dataset_id"]))


def test_research_runner_records_real_signal_risk_fill_and_exit(monkeypatch):
    """Use a validated Phase 4 fixture with the real Phase 5 simulator and ledger."""
    from test_signal_engine import make, loose, AT
    from trading_agent.signal_engine import SignalEngine
    from trading_agent.signal_engine.models import SignalBatch
    import trading_agent.research.runner as runner
    batch=SignalEngine(loose()).evaluate([make(symbol="T")],at=AT)
    class FixturePipeline:
        def __init__(self,*args,**kwargs): self.strategy_errors=[]
        def __call__(self,at,frames):
            return batch if at==AT else SignalBatch(at,(),(),(),())
    monkeypatch.setattr(runner,"ResearchPipeline",FixturePipeline)
    idx=pd.to_datetime([AT-60000,AT,AT+60000,AT+120000],unit="ms",utc=True)
    f=pd.DataFrame(dict(open=[100.,100.,100.,100.],high=[100.1,100.1,102.2,100.1],
                        low=[99.9]*4,close=[100.]*4,volume=[1.]*4),index=idx)
    _,body=prepare_dataset({"T":f},{"source":"synthetic execution fixture","price_basis":"bid"})
    spec=dict(symbols=["T"],timeframes=["15m"],calendars={},
              instruments={"T":dict(symbol="T",base="T",quote="USD",contract_size=100,
                min_volume=.01,max_volume=100,volume_step=.01,tick_size=.01,pip_size=.01,
                leverage=100,spread=.01,commission_per_lot=1,account_currency="USD",
                verified=True,source="synthetic",session_calendar="ALWAYS_OPEN",
                long_swap_per_lot=0,short_swap_per_lot=0)})
    result=run_period(body,spec,{"id":"fixture","strategies":{"market_structure_breakout":{}},
                      "execution":{"slippage":.01}},(AT-60000,AT+180000))
    assert result["simulation"]["reconciled"]
    assert len(result["trades"])==1
    assert result["trades"][0]["commission"]>0
    assert result["trades"][0]["net"]>0
