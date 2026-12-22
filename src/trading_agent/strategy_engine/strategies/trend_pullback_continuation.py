from ..core import Strategy, latest, matches, OPPOSITE
from ..models import Direction, Status
from .common import ZONE_STATES, BREAKS, ZONES, direction


class TrendPullbackContinuation(Strategy):
    id, name = "trend_pullback_continuation", "Trend Pullback Continuation"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        regime = latest([f for f in ctx.features() if matches(f, ("market_regime",), states=("active",))])
        event = latest(self.find(ctx, cfg, BREAKS))
        ranged = bool(regime and regime["metadata"].get("regime") == "ranging" and cfg.allow_ranging)
        if not regime or (not ranged and (regime["direction"] not in OPPOSITE or
                                         "trend" not in regime["metadata"].get("regime",""))):
            return self.result(ctx, cfg, refs=[regime], explanation="No established directional trend")
        side = direction(event) if ranged and event else direction(regime)
        regime_condition = "Configured ranging exception" if ranged else "Directional regime"
        if not event or event["type"] != "bos" or event["direction"] != side:
            return self.result(ctx, cfg, Status.WATCH, Direction(side.upper()), [regime],
                [regime_condition], ["Confirmed continuation BOS"], anchor=regime["id"])
        zone = latest([f for f in self.find(ctx, cfg, ZONES, side, ZONE_STATES)
                       if f["timestamp"] >= event["timestamp"]])
        if not zone:
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(side.upper()), [regime,event],
                [regime_condition,"Continuation structure"], ["Valid pullback area"], anchor=event["id"])
        return self.zone_result(ctx, cfg, zone, side, [regime,event],
            [regime_condition,"Continuation BOS","Valid pullback area"], [],
            "Trend continuation requires a directional close after a pullback to a valid zone")
