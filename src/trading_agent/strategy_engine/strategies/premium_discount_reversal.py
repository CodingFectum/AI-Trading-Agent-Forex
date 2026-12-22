from ..core import Strategy, latest, matches
from ..models import Direction, Status, PriceZone
from .common import BREAKS


class PremiumDiscountReversal(Strategy):
    id, name = "premium_discount_reversal", "Premium / Discount Reversal"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        ranges = [f for f in ctx.features() if matches(f, ("premium_discount",), states=("active",))
                  and f["updated_at"] == ctx.at]
        rng = latest(ranges)
        if not rng: return self.result(ctx, cfg, missing=("Active dealing range",))
        pos = rng["metadata"].get("position")
        side = "bullish" if pos == "discount" else "bearish" if pos == "premium" else None
        if not side or rng["metadata"].get("outside"):
            return self.result(ctx, cfg, Status.WATCH, refs=[rng], missing=("In-range premium or discount",),
                               anchor=rng["id"])
        since = rng["metadata"].get("position_since")
        events = [f for f in self.find(ctx, cfg, ("choch","mss"), side)
                  if isinstance(since, int) and f["timestamp"] >= since]
        events += [f for f in ctx.features() if f["lifecycle"] == "rejected"
                   and f["direction"] == ("bearish" if side == "bullish" else "bullish")
                   and f["type"] in ("buy_side_liquidity","sell_side_liquidity","equal_highs","equal_lows")
                   and isinstance(since, int) and f["metadata"].get("rejected_at", -1) >= since
                   and self.recent(f, ctx, cfg, "rejected_at")]
        event = latest(events)
        last_break = latest(self.find(ctx, cfg, BREAKS))
        if event and last_break and last_break["direction"] != side and (
            last_break["timestamp"] > event["metadata"].get("rejected_at", event["timestamp"])):
            event = None
        if not event:
            return self.result(ctx, cfg, Status.WATCH, Direction(side.upper()), [rng],
                ["Price in " + pos], ["Structural or rejected liquidity confirmation"], anchor=rng["id"])
        # Use the observed half of the existing range, with the distal range edge as invalidation.
        mid = rng["metadata"]["midpoint"]
        z = PriceZone(rng["lower"], mid) if side == "bullish" else PriceZone(mid, rng["upper"])
        stop = rng["lower"] if side == "bullish" else rng["upper"]
        c = ctx.candle
        confirmed = (c.close > c.open if side == "bullish" else c.close < c.open)
        return self.construct(ctx, cfg, side, rng["id"], [rng,event], ["Range location","Reversal evidence"],
            [], z, stop, "Close outside the dealing range invalidates the reversal", confirmed,
            "Range location supported by directional structure or a rejected sweep")
