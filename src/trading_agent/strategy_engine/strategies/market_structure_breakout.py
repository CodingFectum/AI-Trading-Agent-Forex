from ..core import Strategy, latest, matches
from ..models import Direction, Status, PriceZone
from .common import BREAKS, direction, structural_stop


class MarketStructureBreakout(Strategy):
    id, name = "market_structure_breakout", "Market Structure Breakout"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        event = latest(self.find(ctx, cfg, BREAKS))
        if not event:
            old = latest([f for f in ctx.features() if matches(f, BREAKS)])
            if old:
                return self.result(ctx, cfg, Status.EXPIRED, Direction(old["direction"].upper()), [old],
                    missing=("Recent structure break",), explanation="Structure break is outside the setup window",
                    anchor=old["id"])
            return self.result(ctx, cfg)
        side = direction(event)
        swing = next((f for f in ctx.features() if f["id"] == event["metadata"].get("broken_swing")), None)
        if not swing: return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()),
            [event], missing=("Broken swing reference",), anchor=event["id"])
        met = ["Confirmed " + event["type"].upper(), event["metadata"].get("classification","structure")]
        missing = []
        if cfg.require_displacement and not event["metadata"].get("displacement"):
            missing.append("Displacement on break candle")
        price = event["metadata"]["break_price"]
        level = swing["upper"]
        c = ctx.candle
        if not ctx.covers_since(event["timestamp"]):
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()), [event,swing],
                missing=("Continuous closes since breakout",), anchor=event["id"])
        beyond = c.close > level if side == "bullish" else c.close < level
        if ctx.crossed_after(event["timestamp"], level, side):
            return self.result(ctx, cfg, Status.INVALIDATED, Direction(side.upper()), [event,swing],
                missing=("Close on breakout side of the broken level",), anchor=event["id"],
                explanation="Price closed back through the broken structural level")
        retest = c.low <= level <= c.high and beyond and (c.close > c.open if side == "bullish" else c.close < c.open)
        confirmed = (retest and ctx.at > event["timestamp"]) if cfg.require_retest else (
            ctx.at == event["timestamp"] and beyond and price == c.close)
        if confirmed: met.append("Retest confirmed" if cfg.require_retest else "Break close confirmed")
        stop = structural_stop(ctx, event, side)
        if stop: met.append("Opposing structural swing available")
        return self.construct(ctx, cfg, side, event["id"], [event,swing,stop], met, missing,
            PriceZone(level,level), (stop["lower"] if side == "bullish" else stop["upper"]) if stop else None,
            "Close beyond the opposing confirmed swing invalidates the breakout", confirmed,
            "Continuation BOS or reversal CHoCH/MSS; structural stop and opposing liquidity target")
