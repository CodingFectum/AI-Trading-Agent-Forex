from ..core import Strategy, latest

from .common import direction, active_zone


class FVGRetracement(Strategy):
    id, name = "fvg_retracement", "FVG Retracement"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        candidates = self.find(ctx, cfg, ("fvg","inverse_fvg"))
        zone = latest(candidates)
        if not zone: return self.result(ctx, cfg)
        if not active_zone(zone):
            return self.terminal(ctx, cfg, [zone], "FVG fully mitigated, invalidated or expired")
        side = direction(zone)
        return self.zone_result(ctx, cfg, zone, side, [], ["Valid " + zone["type"]],
            [], "Directional close following a return to the active imbalance zone")
