from ..core import Strategy, latest
from ..models import Direction, Status, PriceZone
from .common import ZONE_STATES, BREAKS, ZONES


class LiquiditySweepReversal(Strategy):
    id, name = "liquidity_sweep_reversal", "Liquidity Sweep Reversal"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        kinds = ("buy_side_liquidity","sell_side_liquidity","equal_highs","equal_lows",
                 "previous_day_high","previous_day_low","previous_week_high","previous_week_low")
        levels = [f for f in ctx.features() if f["confirmation"] == "confirmed"
                  and (f["type"] in kinds or f["type"].startswith("session_"))]
        swept = [f for f in levels if self.recent(f, ctx, cfg, "swept_at")
                 and f["lifecycle"] in ("swept","rejected")]
        level = max(swept, key=lambda f: (f["metadata"]["swept_at"], f["id"]), default=None)
        if not level:
            return self.terminal(ctx, cfg, [f for f in levels if f["lifecycle"] in ("invalidated","expired")],
                                 "No confirmed liquidity sweep")
        side = "bullish" if level["direction"] == "bearish" else "bearish"
        rejected = level["lifecycle"] == "rejected"
        met = ["Liquidity swept"] + (["Sweep rejected"] if rejected else [])
        missing = [] if rejected else ["Confirmed sweep rejection"]
        after = level["metadata"].get("rejected_at", level["metadata"]["swept_at"])
        event = latest([f for f in self.find(ctx, cfg, BREAKS) if f["timestamp"] >= after])
        if event and event["direction"] != side:
            event = None
        if event: met.append("Directional structure confirmed")
        else: missing.append("Directional structural confirmation after sweep")
        zone = latest([f for f in self.find(ctx, cfg, ZONES, side, ZONE_STATES)
                       if event and f["timestamp"] >= event["timestamp"]])
        if not zone:
            missing.append("Valid entry zone after structure confirmation")
            return self.result(ctx, cfg, Status.INCOMPLETE if rejected else Status.WATCH,
                Direction(side.upper()), [level, event], met, missing, explanation="Sweep requires rejection, structure and an entry area",
                anchor=level["id"])
        z = PriceZone(zone["lower"], zone["upper"])
        extreme = level["metadata"]["sweep_price"]
        stop = min(z.lower, extreme) if side == "bullish" else max(z.upper, extreme)
        return self.construct(ctx, cfg, side, level["id"], [level,event,zone], met, missing, z, stop,
            "Close beyond the sweep extreme or distal zone edge invalidates the reversal",
            rejected and bool(event) and self.zone_confirmation(ctx, cfg, zone, side),
            "Rejected liquidity sweep followed by structure and zone retest")
