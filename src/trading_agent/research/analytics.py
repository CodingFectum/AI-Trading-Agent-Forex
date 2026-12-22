"""Descriptive portfolio metrics and explicitly seeded block-resampling diagnostics."""
import math
import numpy as np
import pandas as pd


def ratio(a, b):
    return float(a/b) if b and math.isfinite(b) else None


def drawdown(equity):
    a = np.asarray(equity, dtype=float)
    if not len(a): return np.array([], dtype=float)
    peak = np.maximum.accumulate(a)
    return np.divide(peak-a, peak, out=np.zeros_like(a), where=peak > 0)


def block_samples(values, iterations, block, seed):
    a = np.asarray(values, dtype=float)
    if not len(a) or not 1 <= block <= len(a) or iterations < 1:
        raise ValueError("Invalid block bootstrap settings")
    rng = np.random.default_rng(seed)
    n = len(a)
    for _ in range(iterations):
        starts = rng.integers(0, n-block+1, size=math.ceil(n/block))
        yield np.concatenate([a[i:i+block] for i in starts])[:n]


def bootstrap_trades(pnl, iterations=500, block=5, seed=42):
    a = np.asarray(pnl, dtype=float)
    if len(a) < max(10, block*2):
        return {"available": False, "reason": "Insufficient trades for chosen block length"}
    means, wins = [], []
    for sample in block_samples(a, iterations, block, seed):
        means.append(float(sample.mean()))
        wins.append(float((sample > 0).mean()))
    interval = lambda x: [float(v) for v in np.quantile(x, [.025,.975])]
    return {"available": True, "method": "moving block bootstrap of ordered closed-trade net P&L",
            "block_trades": block, "iterations": iterations, "seed": seed,
            "expectancy_95pct": interval(means), "win_rate_95pct": interval(wins),
            "limitation": "Assumes local stationarity; blocks only partially capture dependence."}


def monte_carlo(pnl, initial, iterations=500, block=5, seed=42, threshold=.1):
    a = np.asarray(pnl, dtype=float)
    if len(a) < max(10, block*2):
        return {"available": False, "reason": "Insufficient trades"}
    dds, ends = [], []
    for sample in block_samples(a, iterations, block, seed):
        curve = np.r_[initial, initial+np.cumsum(sample)]
        dds.append(float(drawdown(curve).max()))
        ends.append(float(curve[-1]/initial-1))
    return {"available": True, "method": "moving block bootstrap of fixed cash P&L",
            "seed": seed, "iterations": iterations, "block_trades": block,
            "return_quantiles": list(map(float,np.quantile(ends,[.025,.5,.975]))),
            "drawdown_quantiles": list(map(float,np.quantile(dds,[.025,.5,.975]))),
            "drawdown_threshold": threshold, "fraction_exceeding": float(np.mean(np.array(dds)>=threshold)),
            "limitation": "Conditional resampling of observed trades; no new regimes, sizing or execution paths."}


def metrics(trades, equity, initial, *, seed=42, bootstrap=True):
    """Trades are closed trade reports; equity is chronological (UTC ms, equity) pairs."""
    pnl = np.array([float(t["net"]) for t in trades], dtype=float)
    r = [float(t["r_multiple"]) for t in trades if t.get("r_multiple") is not None]
    wins, losses = pnl[pnl>0], pnl[pnl<0]
    eq = np.array([initial]+[float(v) for _,v in equity])
    dd = drawdown(eq)
    peak_idx, longest, run, losing = 0, 0, 0, 0
    for x in pnl:
        run = run+1 if x < 0 else 0
        losing = max(losing,run)
    duration = 0
    if equity:
        times = [equity[0][0]]+[int(t) for t,_ in equity]
        for i in range(1,len(eq)):
            if eq[i] >= eq[peak_idx]:
                peak_idx = i
            else:
                duration = max(duration, times[i]-times[peak_idx])
    daily = pd.Series(dtype=float)
    if equity:
        series = pd.Series([v for _,v in equity],index=pd.to_datetime([t for t,_ in equity],unit="ms",utc=True))
        daily_eq = series.groupby(series.index.normalize()).last()
        # Include first observed day's return against initial equity.
        daily = daily_eq.pct_change()
        if len(daily): daily.iloc[0] = daily_eq.iloc[0]/initial-1
    weekly = pd.Series(dtype=float)
    if equity:
        weekly_eq = series.groupby(series.index.tz_localize(None).to_period("W-SUN")).last()
        weekly = weekly_eq.pct_change()
        if len(weekly): weekly.iloc[0] = weekly_eq.iloc[0]/initial-1
    def distribution(values):
        return list(map(float,np.quantile(values,[0,.05,.5,.95,1]))) if len(values) else None
    from collections import Counter
    exits=Counter(reason for t in trades for reason in t.get("exit_reasons",()))
    sharpe = sortino = calmar = None
    if len(daily) >= 20 and daily.notna().all() and (eq>0).all():
        sd = float(daily.std(ddof=1))
        downside = float(np.sqrt(np.mean(np.minimum(daily,0)**2)))
        sharpe = ratio(float(daily.mean())*math.sqrt(252),sd)
        sortino = ratio(float(daily.mean())*math.sqrt(252),downside)
        elapsed = (daily.index[-1]-daily.index[0]).total_seconds()/86400+1
        if dd.max() > 0:
            annual = (eq[-1]/initial)**(365.25/elapsed)-1
            calmar = ratio(float(annual),float(dd.max()))
    gross_win, gross_loss = float(wins.sum()), float(losses.sum())
    n = len(pnl)
    return {"trades": n, "net_pnl": float(eq[-1]-initial), "closed_net_pnl": float(pnl.sum()),
        "return_pct": float((eq[-1]/initial-1)*100),
        "compounded_return":float(eq[-1]/initial-1),
        "average_trade_return_on_initial_equity":float(pnl.mean()/initial) if n else None,
        "daily_return_quantiles":distribution(daily.dropna()),
        "weekly_return_quantiles":distribution(weekly.dropna()),
        "exit_reasons":dict(exits), "gross_profit": gross_win,
        "gross_loss": gross_loss, "profit_factor": ratio(gross_win,-gross_loss),
        "win_rate": float(len(wins)/n) if n else None, "loss_rate": float(len(losses)/n) if n else None,
        "break_even_rate": float(np.sum(pnl==0)/n) if n else None,
        "expectancy": float(pnl.mean()) if n else None, "average_r": float(np.mean(r)) if r else None,
        "average_winner": float(wins.mean()) if len(wins) else None,
        "average_loser": float(losses.mean()) if len(losses) else None,
        "largest_loss": float(losses.min()) if len(losses) else None,
        "max_losing_streak": losing, "max_drawdown": float(dd.max()),
        "average_drawdown": float(dd.mean()), "drawdown_duration_ms": duration,
        "recovery_factor": ratio(float(eq[-1]-initial),float(dd.max())*initial),
        "sharpe_daily_252": sharpe, "sortino_daily_252": sortino, "calmar": calmar,
        "observed_days": len(daily), "annualization": "252 observed UTC trading days; minimum 20",
        "bootstrap": bootstrap_trades(pnl, seed=seed) if bootstrap else None,
        "commission": sum(float(t.get("commission",0)) for t in trades),
        "swap": sum(float(t.get("swap",0)) for t in trades),
        "average_duration_ms": float(np.mean([t["duration_ms"] for t in trades])) if n else None}


def group_metrics(trades, key, initial, seed=42):
    groups = {}
    for t in trades:
        groups.setdefault(str(t.get(key) or "unknown"), []).append(t)
    out = {}
    for k,v in sorted(groups.items()):
        curve = [(i+1,initial+x) for i,x in enumerate(np.cumsum([t["net"] for t in v]))]
        result = metrics(v,curve,initial,seed=seed)
        # Group curves are ordered realized P&L, not a time-sampled portfolio.
        for name in ("sharpe_daily_252","sortino_daily_252","calmar"):
            result[name] = None
        result["equity_basis"] = "Cumulative closed trade P&L"
        out[k] = result
    return out


def benjamini_hochberg(pvalues, alpha=.05):
    """BH FDR under independent or positively dependent valid p-values."""
    if not 0 < alpha < 1 or any(not math.isfinite(p) or not 0 <= p <= 1 for p in pvalues):
        raise ValueError("Valid p-values and alpha required")
    n = len(pvalues)
    ordered = sorted(enumerate(pvalues), key=lambda x:x[1])
    adjusted, running = [1.]*n, 1.
    for rank in range(n,0,-1):
        i,p = ordered[rank-1]
        running = min(running,p*n/rank)
        adjusted[i] = running
    return {"adjusted_p": adjusted, "reject": [p<=alpha for p in adjusted], "alpha": alpha}


def block_mean_null_p(pnl, *, iterations=999, block=5, seed=42):
    """One-sided centered moving-block bootstrap for positive mean P&L."""
    a=np.asarray(pnl,dtype=float)
    if len(a)<max(20,block*4) or np.std(a)==0:
        return None
    observed=float(a.mean())
    null=a-observed
    count=sum(float(s.mean())>=observed for s in block_samples(null,iterations,block,seed))
    return (count+1)/(iterations+1)


def benjamini_yekutieli(pvalues, alpha=.05):
    """Conservative FDR adjustment for valid p-values under arbitrary dependence."""
    n=len(pvalues)
    factor=sum(1/i for i in range(1,n+1))
    base=benjamini_hochberg(pvalues,alpha)
    adjusted=[min(1.,p*factor) for p in base["adjusted_p"]]
    return {"adjusted_p":adjusted,"reject":[p<=alpha for p in adjusted],"alpha":alpha}
