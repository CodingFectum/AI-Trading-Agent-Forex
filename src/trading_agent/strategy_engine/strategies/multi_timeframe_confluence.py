from ..core import Strategy, latest, matches, OPPOSITE, MS
from ..models import Direction, Status, PriceZone
from .common import BREAKS, structural_stop


class MultiTimeframeConfluence(Strategy):
    id, name = "multi_timeframe_confluence", "Multi-Timeframe Confluence"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        if any(MS[t] <= MS[ctx.timeframe] for t in (*cfg.higher_timeframes,cfg.intermediate_timeframe)) or (
            any(MS[t] <= MS[cfg.intermediate_timeframe] for t in cfg.higher_timeframes)):
            raise ValueError("Context timeframes must be above intermediate and base")
        regimes = [latest([f for f in ctx.features(tf) if matches(f, ("market_regime",), states=("active",))])
                   for tf in cfg.higher_timeframes]
        for tf in (*cfg.higher_timeframes, cfg.intermediate_timeframe):
            end = ctx.snapshot["timeframes"].get(tf, {}).get("last_close")
            if end is None or ctx.at-end > cfg.max_context_age_bars*MS[tf]:
                return self.result(ctx, cfg, Status.WATCH, missing=("Fresh " + tf + " context",),
                                   explanation="Required context is missing or stale")
        if any(not f or f["direction"] not in OPPOSITE for f in regimes):
            return self.result(ctx, cfg, Status.WATCH, refs=regimes, missing=("Directional higher-timeframe context",),
                               explanation="Higher-timeframe context is missing or neutral")
        sides = {f["direction"] for f in regimes}
        if len(sides) != 1:
            return self.result(ctx, cfg, Status(cfg.conflict_policy), refs=regimes,
                missing=("Aligned higher-timeframe context",), explanation="Higher timeframes conflict")
        side = sides.pop()
        intermediate = latest([f for f in ctx.features(cfg.intermediate_timeframe) if matches(f, BREAKS)
                               and (cfg.structure_level == "any" or f["metadata"].get("level") == cfg.structure_level)
                               and 0 <= ctx.at-f["timestamp"] <= cfg.lookback_bars*MS[cfg.intermediate_timeframe]])
        base = latest(self.find(ctx, cfg, BREAKS))
        if intermediate and intermediate["direction"] != side or base and base["direction"] != side:
            return self.result(ctx, cfg, Status(cfg.conflict_policy), refs=[*regimes,intermediate,base],
                missing=("Aligned structural context",), explanation="Structure conflicts with higher context")
        if not intermediate or not base:
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()), [*regimes,intermediate,base],
                ["Higher-timeframe alignment"], ["Intermediate structure" if not intermediate else "Base entry structure"],
                anchor=next((f["id"] for f in (base,intermediate,*regimes) if f), None))
        swing = next((f for f in ctx.features() if f["id"] == base["metadata"].get("broken_swing")), None)
        stop = structural_stop(ctx, base, side)
        if not swing:
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()), [*regimes,intermediate,base],
                missing=("Broken swing reference",), anchor=base["id"])
        level = swing["upper"]
        c = ctx.candle
        if not ctx.covers_since(base["timestamp"]):
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()), [*regimes,intermediate,base,swing],
                missing=("Continuous closes since base break",), anchor=base["id"])
        if ctx.crossed_after(base["timestamp"], level, side):
            return self.result(ctx, cfg, Status.INVALIDATED, Direction(side.upper()), [*regimes,intermediate,base,swing],
                missing=("Intact base structural level",), anchor=base["id"])
        confirmed = 0 <= ctx.at-base["timestamp"] < cfg.confirmation_bars*MS[ctx.timeframe] and (
            c.close > level and c.close > c.open if side == "bullish" else c.close < level and c.close < c.open)
        return self.construct(ctx, cfg, side, base["id"], [*regimes,intermediate,base,swing,stop],
            ["Higher-timeframe alignment","Intermediate structure","Base structure"], [],
            PriceZone(level,level), (stop["lower"] if side == "bullish" else stop["upper"]) if stop else None,
            "Close beyond the opposing confirmed swing invalidates the setup", confirmed,
            "Aligned higher regimes, intermediate structure and closed base confirmation")
