"""Evidence coverage with lineage deduplication. No probability estimates."""
from dataclasses import replace

from trading_agent.strategy_engine.core import MS
from trading_agent.strategy_engine.models import Direction, stable_id
from .models import CATEGORIES, EvidenceAssessment, Score

BREAKS = ("bos","choch","mss")
ZONES = ("fvg","inverse_fvg","order_block","breaker_block","mitigation_block","supply","demand")


def side_of(f):
    return {"bullish": "BULLISH", "bearish": "BEARISH"}.get(f["direction"], "NEUTRAL")


class ConfluenceEvaluator:
    def evaluate(self, item, idx, at, config, agreement=None, members=()):
        r = item.strategy
        side = r.direction.value
        raw = []
        def add(f, category, direction=None, relation=None):
            direction = direction or side_of(f)
            relation = relation or ("neutral" if direction == "NEUTRAL" else
                                    "support" if direction == side else "conflict")
            raw.append(EvidenceAssessment(f["id"],f["type"],f["timeframe"],direction,
                f["confirmation"],f["updated_at"],relation,category,root_id=idx.root(f["id"])))
        higher = [tf for tf in config.higher_timeframes if MS[tf] > MS.get(r.timeframe, 10**30)]
        for tf in higher:
            end = idx.frames.get(tf)
            if end is None or at-end > config.context_max_age_bars*MS[tf]:
                continue
            regimes = [f for f in idx.features.values() if f["timeframe"] == tf and
                       f["type"] == "market_regime" and f["lifecycle"] == "active" and f["confirmation"] == "confirmed"]
            if regimes:
                add(max(regimes,key=lambda f:(f["timestamp"],f["id"])),"higher_timeframe")
        base_regimes = [f for f in idx.features.values() if f["timeframe"] == r.timeframe and
                        f["type"] == "market_regime" and f["lifecycle"] == "active" and f["confirmation"] == "confirmed"]
        if base_regimes:
            add(max(base_regimes,key=lambda f:(f["timestamp"],f["id"])),"regime")
        ids = dict.fromkeys(i for member in (item, *members) for i in member.strategy.evidence_ids)
        referenced = [idx.features[i] for i in ids if i in idx.features]
        latest_ref_break = max((f for f in referenced if f["type"] in BREAKS),
                               key=lambda f:(f["timestamp"],f["id"]), default=None)
        for f in referenced:
            if f["confirmation"] != "confirmed":
                continue
            if f["type"] in BREAKS and f is latest_ref_break and side_of(f) == side:
                add(f,"structure")
            elif f["type"] in ZONES and f["lifecycle"] in ("fresh","partial","mitigated"):
                add(f,"entry_zone")
            elif f["type"] == "premium_discount" and f["lifecycle"] == "active":
                pos = f["metadata"].get("position")
                direction = "BULLISH" if pos == "discount" else "BEARISH" if pos == "premium" else "NEUTRAL"
                add(f,"entry_zone",direction)
            elif f["lifecycle"] == "rejected" and "swept_at" in f["metadata"]:
                direction = {"bullish":"BEARISH","bearish":"BULLISH"}.get(side_of(f).lower(),"NEUTRAL")
                add(f,"liquidity",direction)
        # Latest base structure can contradict an older strategy observation.
        breaks = [f for f in idx.features.values() if f["timeframe"] == r.timeframe and
                  f["type"] in BREAKS and f["confirmation"] == "confirmed"]
        if breaks:
            f = max(breaks,key=lambda f:(f["timestamp"],f["metadata"].get("level")=="external",f["id"]))
            if side_of(f) != side:
                add(f,"structure")
        if item.session and item.session.confirmed and (
            item.session.symbol == r.symbol and item.session.timeframe == r.timeframe and
            item.session.available_at <= at < item.session.until):
            s = item.session
            raw.append(EvidenceAssessment(s.id,"session_context",s.timeframe,"NEUTRAL","confirmed",
                s.available_at,"support" if s.is_open else "conflict","session",root_id=s.id,reason=s.name))
        if agreement:
            ident = stable_id("independent_agreement", sorted(agreement))
            raw.append(EvidenceAssessment(ident,"strategy_agreement",r.timeframe,side,"confirmed",
                at,"support","strategy_agreement",root_id=ident,reason="Distinct strategy evidence roots",
                related_ids=tuple(sorted(agreement))))
        # Conflicts take precedence over support from the same underlying root.
        raw = list({(e.evidence_id,e.category,e.relation):e for e in raw}.values())
        raw.sort(key=lambda e:(CATEGORIES.index(e.category),e.evidence_id,e.relation))
        conflict_roots = {e.root_id or e.evidence_id for e in raw if e.relation == "conflict"}
        weights = dict(config.weights)
        total = sum(weights.values())
        used, credited, penalized, result, higher_seen = set(), set(), set(), [], set()
        for e in raw:
            root = e.root_id or e.evidence_id
            contribution, reason = 0., e.reason
            if e.relation == "conflict":
                if root not in penalized:
                    contribution = -config.conflict_penalty
                    penalized.add(root)
                else: reason = "Duplicate conflicting lineage"
            elif e.relation == "support":
                if weights[e.category] == 0:
                    reason = "Category disabled"
                elif root in used or root in conflict_roots or e.root_id is None:
                    reason = "Duplicate, conflicting or unresolved lineage"
                elif e.category == "higher_timeframe" and e.timeframe not in higher_seen and higher:
                    contribution = 100*weights[e.category]/total/len(higher)
                    used.add(root)
                    higher_seen.add(e.timeframe)
                    credited.add(e.category)
                    reason = reason or "Unique higher-timeframe support"
                elif e.category in credited:
                    reason = "Category already credited"
                else:
                    contribution = 100*weights[e.category]/total
                    used.add(root)
                    credited.add(e.category)
                    reason = reason or "Unique supporting evidence"
            result.append(replace(e,contribution=contribution,reason=reason))
        score = max(0.,min(100.,sum(e.contribution for e in result)))
        enabled = {k for k,v in weights.items() if v > 0}
        completeness = len(credited & enabled)/len(enabled)
        return Score(round(score,8),tuple(result),round(completeness,8),
                     tuple(sorted({e.evidence_id for e in result if e.relation == "conflict"})))
