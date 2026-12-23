"""Chronological experiment orchestration. Selection receives validation results only."""
from dataclasses import asdict
from copy import deepcopy
import math
import numpy as np
import pandas as pd

from trading_agent.risk_execution import InstrumentSpec
from .datasets import fingerprint
from .runner import TF_MS, validate_candidate, run_period
from .splits import Window, walk_forward


def software_version():
    import hashlib, pathlib, platform, importlib.metadata
    root = pathlib.Path(__file__).resolve().parents[1]
    h = hashlib.sha256()
    for p in sorted(root.rglob("*.py")):
        h.update(p.relative_to(root).as_posix().encode()+b"\0"+p.read_bytes()+b"\0")
    return {"source_sha256":h.hexdigest(),"python":platform.python_version(),
            "numpy":np.__version__,"pandas":pd.__version__,"research_schema":1}


def validate_spec(spec, body):
    if body["provenance"]["price_basis"] != "bid": raise ValueError("Bid-price dataset required")
    symbols, tfs = spec["symbols"],spec["timeframes"]
    if not symbols or len(set(symbols)) != len(symbols) or set(symbols)-set(body["rows"]):
        raise ValueError("Select unique available symbols")
    if not tfs or len(set(tfs)) != len(tfs) or set(tfs)-set(TF_MS):
        raise ValueError("Invalid timeframes")
    if set(symbols)-set(spec["instruments"]): raise ValueError("Missing instrument specifications")
    for s in symbols:
        raw=spec["instruments"][s]
        if not {"long_swap_per_lot","short_swap_per_lot"} <= set(raw):
            raise ValueError("Explicit long and short swap assumptions required")
        instrument = InstrumentSpec(**raw)
        if instrument.symbol != s or not instrument.verified: raise ValueError("Verified matching specifications required")
        if instrument.session_calendar != "ALWAYS_OPEN" and instrument.session_calendar not in spec.get("calendars",{}):
            raise ValueError("Explicit broker calendar or ALWAYS_OPEN required")
    candidates = spec["candidates"]
    if not candidates or len({c["id"] for c in candidates}) != len(candidates):
        raise ValueError("Unique candidate IDs required")
    for c in candidates:
        validate_candidate(c)
        if set(c.get("timeframes",tfs))-set(tfs) or not c.get("timeframes",tfs):
            raise ValueError("Candidate timeframes must be a subset of the experiment")
    accounts={(c.get("risk",{}).get("account_currency","USD"),
               c.get("risk",{}).get("starting_balance",10000.)) for c in candidates}
    if len(accounts)!=1: raise ValueError("Candidates must use the same account currency and starting balance")
    if type(spec.get("warmup_days",90)) is not int or spec.get("warmup_days",90)<0:
        raise ValueError("Invalid warm-up days")
    windows = [Window(tuple(w["train"]),tuple(w["validation"]),tuple(w["test"])) for w in spec["windows"]]
    if not windows: raise ValueError("At least one window required")
    if any(a.test[1] > b.test[0] for a,b in zip(windows,windows[1:])):
        raise ValueError("Out-of-sample windows must be ordered and disjoint")
    for w in windows:
        if any(w.validation[0] < v.test[1] and v.test[0] < w.validation[1] for v in windows):
            raise ValueError("Validation may not overlap any protected test window")
        for s in symbols:
            q=body["quality"][s]
            if w.train[0] < q["start"] or w.test[1] > q["end_exclusive"]:
                raise ValueError(f"Window outside {s} coverage")
    if type(spec.get("seed",42)) is not int or spec.get("seed",42)<0: raise ValueError("Invalid seed")
    if spec.get("min_validation_trades",10)<1 or spec.get("min_qualification_trades",30)<1:
        raise ValueError("Invalid minimum sample")
    rules=spec.get("qualification_rules",{})
    if set(rules)-{"min_trades","max_drawdown","min_windows","min_positive_window_fraction","min_regime_trades"}:
        raise ValueError("Unknown qualification rule")
    if any(rules.get(k,1)<1 for k in ("min_trades","min_windows","min_regime_trades")):
        raise ValueError("Invalid qualification sample threshold")
    if not 0 < rules.get("max_drawdown",.15) <= 1 or not 0 < rules.get("min_positive_window_fraction",.6) <= 1:
        raise ValueError("Invalid qualification threshold")
    if any(not math.isfinite(x) or x<1 for x in spec.get("cost_multipliers",[])):
        raise ValueError("Cost multipliers must be at least one")
    return windows


def aligned_correlation(curves):
    """Daily portfolio return correlation, using only common observed days."""
    series={}
    for key, points in sorted(curves.items()):
        if not points: continue
        s=pd.Series([v for _,v in points],index=pd.to_datetime([t for t,_ in points],unit="ms",utc=True))
        series[key]=s.groupby(s.index.normalize()).last().pct_change().dropna()
    if len(series)<2: return {"available":False,"reason":"At least two return series required"}
    joined=pd.DataFrame(series).dropna()
    if len(joined)<20 or (joined.std()==0).any():
        return {"available":False,"reason":"At least 20 common nonconstant daily returns required"}
    return {"available":True,"observations":len(joined),
            "correlation":joined.corr().to_dict(),"basis":"common observed UTC daily equity returns"}


def evidence_overlap(comparisons):
    """Count shared Phase 4 evidence roots between frozen candidate portfolios."""
    result={}
    for window,candidates in comparisons.items():
        roots={}
        for ident,r in candidates.items():
            roots[ident]=set()
            for d in r.get("diagnostics",[]):
                for signal in d["signals"]:
                    for e in signal.get("score_breakdown",[]):
                        root=e.get("root_id")
                        if root: roots[ident].add(root)
        ids=sorted(roots)
        result[window]=[{"candidates":[a,b],"shared_roots":len(roots[a]&roots[b]),
                        "union_roots":len(roots[a]|roots[b])}
                       for i,a in enumerate(ids) for b in ids[i+1:]]
    return result


def qualify(m, windows, *, rules=None, stress=None, candidate_count=1, groups=None):
    """Conservative research labels; ROBUST requires independent review outside this engine."""
    rules=rules or {}
    minimum=rules.get("min_trades",30)
    if m["trades"]<minimum: return "INSUFFICIENT_DATA"
    if m["closed_net_pnl"]<=0: return "UNDERPERFORMING"
    if m["max_drawdown"]>rules.get("max_drawdown",.15): return "UNSTABLE"
    if len(windows)<rules.get("min_windows",3): return "RESEARCH_ONLY"
    positive=sum(w["closed_net_pnl"]>0 for w in windows)/len(windows)
    if positive<rules.get("min_positive_window_fraction",.6): return "UNSTABLE"
    ci=m.get("bootstrap") or {}
    enough_regimes=sum(v["trades"]>=rules.get("min_regime_trades",5)
                       for v in (groups or {}).get("regime",{}).values())>=2
    stressed=bool(stress) and all(v["closed_net_pnl"]>0 for v in stress)
    if (ci.get("available") and ci["expectancy_95pct"][0]>0 and stressed and
            candidate_count>=2 and enough_regimes):
        return "PROMISING"
    return "RESEARCH_ONLY"


def execute(store, spec, *, cancelled=lambda:False, progress=lambda x:None, period_runner=run_period):
    body=store.dataset(spec["dataset_id"])
    windows=validate_spec(spec,body)
    candidates=sorted(spec["candidates"],key=lambda c:c["id"])
    out, selection_log, curves = [], [], {}
    comparison_results = {}
    total=max(1,len(windows)*(len(candidates)*2+1+len(spec.get("cost_multipliers",[]))))
    done=0
    def check():
        if cancelled(): raise InterruptedError("Experiment cancelled")
    def run(candidate, period, cfg=spec, data=body):
        nonlocal done
        check()
        # Supply only the causal prefix, even to a custom period runner.
        view={k:v for k,v in data.items() if k not in ("rows","quality")}
        view["rows"]={symbol:[r for r in rows if r[0]<period[1]] for symbol,rows in data["rows"].items()}
        r=period_runner(view,cfg,candidate,period,cancelled=cancelled)
        done+=1
        progress(min(.99,done/total))
        return r
    # Tuning cannot read any OOS candles, even when an expanding training window
    # spans an earlier test. Remove protected rows from the entire tuning view.
    tuning_body=deepcopy(body)
    for symbol,rows in tuning_body["rows"].items():
        tuning_body["rows"][symbol]=[r for r in rows if not any(a<=r[0]<b for a,b in (w.test for w in windows))]
    for i,w in enumerate(windows):
        evaluations=[]
        for c in candidates:
            train=run(c,w.train,data=tuning_body)
            validation=run(c,w.validation,data=tuning_body)
            evaluations.append({"id":c["id"],"train":train["metrics"],"validation":validation["metrics"],
                "train_trace":{k:train.get(k) for k in ("trades","simulation","diagnostics")},
                "validation_trace":{k:validation.get(k) for k in ("trades","simulation","diagnostics")}})
        eligible=[x for x in evaluations if x["validation"]["trades"]>=spec.get("min_validation_trades",10)]
        # A single fixed configuration needs no optimization.
        chosen=(candidates[0] if len(candidates)==1 else
                next((c for c in candidates if c["id"]==sorted(eligible,
                    key=lambda x:(-x["validation"]["closed_net_pnl"],x["id"]))[0]["id"]),None) if eligible else None)
        selection_log.append({"window":i,"criterion":"validation closed net P&L; minimum trade gate; ID tie-break",
                              "evaluations":evaluations,"selected":chosen["id"] if chosen else None})
        result=run(chosen,w.test) if chosen else None
        if spec.get("compare_candidates",False):
            # All candidates are fixed before OOS comparison. Never select using these results.
            comparison_results[str(i)]={}
            for candidate in candidates:
                r=result if chosen and candidate["id"]==chosen["id"] else run(candidate,w.test)
                comparison_results[str(i)][candidate["id"]]={"metrics":r["metrics"],"equity":r["equity"],
                    "trades":r["trades"],"groups":r.get("groups",{}),"diagnostics":r.get("diagnostics",[]),
                    "simulation":r.get("simulation")}
        if chosen is None:
            out.append({"window":w.to_dict(),"selected":None,"reason":"Insufficient validation trades"})
            continue
        stress={}
        stress_traces={}
        for mult in sorted(set(spec.get("cost_multipliers",[]))):
            stressed=deepcopy(spec)
            for instrument in stressed["instruments"].values():
                instrument["spread"]*=mult
                instrument["commission_per_lot"]*=mult
            c=deepcopy(chosen)
            c.setdefault("execution",{})["slippage"]=c.get("execution",{}).get("slippage",0)*mult
            if c["execution"].get("slippage_ticks") is not None:
                c["execution"]["slippage_ticks"]*=mult
            stressed_result=run(c,w.test,stressed)
            stress[str(mult)]=stressed_result["metrics"]
            stress_traces[str(mult)]={k:stressed_result.get(k) for k in ("trades","simulation","diagnostics")}
        out.append({"window":w.to_dict(),"selected":chosen["id"],"result":result,
                    "cost_stress":stress,"cost_stress_traces":stress_traces})
        curves[str(i)]=result["equity"]
    results=[x["result"] for x in out if "result" in x]
    trades=[t for r in results for t in r["trades"]]
    # Independent windows start with fresh capital. Aggregate trade statistics without
    # pretending their equity curves form a single continuous account.
    from .analytics import metrics, group_metrics
    initial=spec["candidates"][0].get("risk",{}).get("starting_balance",10000.)
    equity=[(i+1,initial+v) for i,v in enumerate(np.cumsum([t["net"] for t in trades]))]
    aggregate=metrics(trades,equity,initial,seed=spec.get("seed",42))
    aggregate["equity_basis"]="Synthetic closed-trade cash accumulation across independent windows"
    for k in ("sharpe_daily_252","sortino_daily_252","calmar","observed_days"):
        aggregate[k]=None
    from .analytics import block_mean_null_p, benjamini_yekutieli
    pvalues={}
    if comparison_results:
        for c in candidates:
            pnl=[t["net"] for w in comparison_results.values() for t in w[c["id"]]["trades"]]
            pvalues[c["id"]]=block_mean_null_p(pnl,seed=spec.get("seed",42))
    valid={k:v for k,v in pvalues.items() if v is not None}
    adjustment=benjamini_yekutieli(list(valid.values())) if valid else None
    correlation={i:aligned_correlation({k:v["equity"] for k,v in w.items()})
                 for i,w in comparison_results.items()}
    comparison_summary={}
    for c in candidates:
        ts=[t for w in comparison_results.values() for t in w[c["id"]]["trades"]]
        if comparison_results:
            curve=[(i+1,initial+v) for i,v in enumerate(np.cumsum([t["net"] for t in ts]))]
            comparison_summary[c["id"]]=metrics(ts,curve,initial,seed=spec.get("seed",42))
            for k in ("sharpe_daily_252","sortino_daily_252","calmar","observed_days"):
                comparison_summary[c["id"]][k]=None
    stress_metrics=[v for w in out for v in w.get("cost_stress",{}).values()]
    groups={k:group_metrics(trades,k,initial) for k in
            ("symbol","strategy","timeframe","side","regime","volatility")}
    rules=spec.get("qualification_rules",{})
    rules={"min_trades":spec.get("min_qualification_trades",30),**rules}
    return {"software":spec.get("software"),"dataset_id":spec["dataset_id"],
        "dataset_quality":body["quality"],"provenance":body["provenance"],
        "configuration_versions":{c["id"]:fingerprint(c) for c in candidates},
        "configuration_fingerprint":fingerprint(spec),"selection":selection_log,"windows":out,
        "candidate_comparisons":comparison_results,"comparison_summary":comparison_summary,
        "return_correlations":correlation,"shared_evidence":evidence_overlap(comparison_results),
        "parameter_sensitivity":selection_log,
        "robustness":{"parameter_sensitivity":selection_log,
            "cost_stress":[w.get("cost_stress",{}) for w in out],
            "monte_carlo":[w.get("result",{}).get("monte_carlo") for w in out]},
        "statistical_tests":{"one_sided_block_bootstrap_p":pvalues,"valid_test_ids":list(valid),
            "by_adjustment":adjustment,
            "limitations":"Approximate centered block bootstrap; assumes stationarity and sufficient independent blocks. "
                          "Adjustment covers only the supplied candidate family, not prior experiments."},
        "aggregate":aggregate,"groups":{k:group_metrics(trades,k,initial) for k in
                       ("symbol","strategy","timeframe","side","regime","volatility")},
        "qualification":qualify(aggregate,[r["metrics"] for r in results],rules=rules,
                                stress=stress_metrics,candidate_count=len(candidates),groups=groups),
        "qualification_rules":rules,
        "multiple_testing":{"candidate_evaluations":len(candidates)*len(windows),
            "strategy_families":len({k for c in candidates for k in c["strategies"]}),
            "prior_dataset_experiments":spec.get("research_history",{}).get("prior_experiments_on_dataset",0),
            "out_of_sample_accessed":bool(results or comparison_results),
            "warning":"Repeated experiments and correlated candidates increase false discovery risk. No automatic promotion."},
        "limitations":["Independent windows reset capital and positions.","Protected test candles are removed from all tuning views, including warm-up.",
                       "Test results must not be reused for parameter selection.","No live execution or profitability claim."]}
