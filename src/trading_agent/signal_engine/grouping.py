"""Conservative grouping using geometry, trigger semantics and shared lineage."""
from dataclasses import dataclass
from trading_agent.strategy_engine.models import stable_id
from .models import Overlap


@dataclass(frozen=True)
class Signature:
    setup_id: str
    strategy_id: str
    symbol: str
    timeframe: str
    direction: str
    created_at: int
    zone: tuple[float,float]
    entry: float
    stop: float
    trigger: str
    invalidation: str
    roots: frozenset
    context_roots: frozenset
    anchor_root: str | None
    tick: float
    config_version: str


def signature(item, idx, config):
    r = item.strategy
    substantive = {"bos","choch","mss","fvg","inverse_fvg","order_block","breaker_block",
                   "mitigation_block","supply","demand","premium_discount"}
    roots = {idx.root(i) for i in r.evidence_ids if idx.features[i]["type"] in substantive or
             idx.features[i]["lifecycle"] == "rejected"}
    roots.discard(None)
    context = {idx.root(i) for i in r.evidence_ids if idx.features[i]["type"] in ("bos","choch","mss")}
    context.discard(None)
    return Signature(r.setup_id,r.strategy_id,r.symbol,r.timeframe,r.direction.value,r.setup_created_at,
        (r.entry_zone.lower,r.entry_zone.upper),r.preferred_entry,r.stop_loss,r.entry_trigger,
        r.invalidation_condition,frozenset(roots),frozenset(context),idx.root(r.setup_anchor_id),
        item.instrument.tick_size,config.fingerprint)


def compare(a, b, cfg, duration):
    if a.symbol != b.symbol:
        return None
    if a.direction != b.direction:
        if abs(a.created_at-b.created_at) <= cfg.conflict_bars*duration:
            return Overlap(a.setup_id,b.setup_id,"CONFLICTING","Opposing directions on the same instrument")
        return None
    if a.timeframe != b.timeframe or a.config_version != b.config_version or a.tick != b.tick:
        return None
    gap = max(0.,a.zone[0]-b.zone[1],b.zone[0]-a.zone[1])
    geometry = (gap <= cfg.zone_tolerance_ticks*a.tick and
                abs(a.entry-b.entry) <= cfg.entry_tolerance_ticks*a.tick and
                abs(a.stop-b.stop) <= cfg.stop_tolerance_ticks*a.tick and
                abs(a.created_at-b.created_at) <= cfg.overlap_bars*duration)
    shared = a.roots & b.roots
    if not shared or not (a.context_roots & b.context_roots or a.anchor_root == b.anchor_root):
        if geometry:
            return Overlap(a.setup_id,b.setup_id,"RELATED","Similar prices without shared structural lineage")
        return None
    same_conditions = a.trigger == b.trigger and a.invalidation == b.invalidation
    if not geometry or not same_conditions:
        return Overlap(a.setup_id,b.setup_id,"RELATED","Shared evidence with distinct entry or invalidation conditions")
    independent = (a.strategy_id != b.strategy_id and bool(a.roots-b.roots) and bool(b.roots-a.roots)
                   and bool(a.context_roots & b.context_roots))
    kind = "INDEPENDENT_CONFIRMATION" if independent else "DUPLICATE"
    return Overlap(a.setup_id,b.setup_id,kind,"Matching geometry, trigger, invalidation and shared structural lineage")


class OpportunityGroups:
    """Stable group IDs. New members must match every existing member."""
    def __init__(self):
        self.members = {}
        self.by_setup = {}

    def assign(self, sig, cfg, duration):
        if sig.setup_id in self.by_setup:
            return self.by_setup[sig.setup_id]
        for gid, members in sorted(self.members.items()):
            relations = [compare(sig,m,cfg,duration) for m in members.values()]
            if all(r and r.kind in ("DUPLICATE","INDEPENDENT_CONFIRMATION") for r in relations):
                members[sig.setup_id] = sig
                self.by_setup[sig.setup_id] = gid
                return gid
        gid = stable_id("signal_group",sig.symbol,sig.timeframe,sig.direction,sig.setup_id)
        self.members[gid] = {sig.setup_id:sig}
        self.by_setup[sig.setup_id] = gid
        return gid
