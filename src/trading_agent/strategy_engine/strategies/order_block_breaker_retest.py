from ..core import Strategy, latest
from ..models import Direction, Status
from .common import BREAKS, direction, active_zone


class OrderBlockBreakerRetest(Strategy):
    id, name = "order_block_breaker_retest", "Order Block / Breaker Retest"

    def evaluate(self, ctx, cfg):
        if (r := self.start(ctx, cfg)): return r
        zone = latest(self.find(ctx, cfg, ("order_block","breaker_block","mitigation_block")))
        if not zone: return self.result(ctx, cfg)
        if not active_zone(zone):
            return self.terminal(ctx, cfg, [zone], "Zone no longer eligible for retest")
        by_id = {f["id"]: f for f in ctx.features()}
        origin = by_id.get(zone.get("origin"))
        chain = []
        while origin and origin["id"] not in {f["id"] for f in chain}:
            chain.append(origin)
            if origin["type"] in BREAKS:
                break
            origin = by_id.get(origin.get("origin"))
        if not chain or chain[-1]["type"] not in BREAKS:
            return self.result(ctx, cfg, Status.INCOMPLETE, Direction(zone["direction"].upper()),
                [zone,*chain], missing=("Originating structure event",), anchor=zone["id"])
        return self.zone_result(ctx, cfg, zone, direction(zone), chain,
            ["Valid zone","Originating structure event"], [],
            "Zone retest with directional rejection and traceable structural origin")
