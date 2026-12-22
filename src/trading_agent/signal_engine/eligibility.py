"""Mandatory gates run before scoring or classification."""
import math

from trading_agent.strategy_engine.models import Direction, Status
from trading_agent.strategy_engine.core import MS
from trading_agent.strategy_engine.strategies import STRATEGIES
from .models import Eligibility
from .evidence import EvidenceIndex


def positive(value):
    return isinstance(value, (int,float)) and not isinstance(value,bool) and math.isfinite(value) and value > 0


class EligibilityValidator:
    def validate(self, item, at, config, consumed=()):
        r, instrument = item.strategy, item.instrument
        idx = EvidenceIndex(item.snapshot, r.symbol, at)
        reasons = list(idx.errors)
        if r.strategy_id not in {s.id for s in STRATEGIES}: reasons.append("UNKNOWN_STRATEGY")
        developing = r.status in (Status.WATCH, Status.INCOMPLETE)
        if r.evaluation_timestamp != at:
            reasons.append("FUTURE_DATA_REFERENCE" if r.evaluation_timestamp > at else "STALE_STRATEGY_RESULT")
        if r.status == Status.EXPIRED: reasons.append("SETUP_EXPIRED")
        elif r.status == Status.INVALIDATED: reasons.append("SETUP_INVALIDATED")
        elif r.status != Status.COMPLETE: reasons.append("SETUP_NOT_COMPLETE")
        if r.direction not in (Direction.BULLISH, Direction.BEARISH): reasons.append("MISSING_DIRECTION")
        if (instrument.symbol != r.symbol or r.timeframe not in instrument.timeframes or
            r.timeframe not in MS or idx.frames.get(r.timeframe) != at):
            reasons.append("INVALID_INSTRUMENT_TIMEFRAME")
        if not r.setup_id or not r.setup_anchor_id or r.setup_created_at is None:
            reasons.append("MISSING_SETUP_IDENTITY")
        expires = None
        if r.setup_created_at is not None and r.timeframe in MS:
            if r.setup_created_at > at: reasons.append("FUTURE_DATA_REFERENCE")
            expires = r.setup_created_at + config.ttl_bars * MS[r.timeframe]
            if at >= expires: reasons.append("SETUP_EXPIRED")
        if r.setup_id in consumed: reasons.append("ENTRY_ALREADY_CONSUMED")
        if not r.entry_zone or not r.entry_trigger or not positive(r.preferred_entry):
            reasons.append("MISSING_ENTRY")
        elif (not positive(r.entry_zone.lower) or not positive(r.entry_zone.upper)
              or r.entry_zone.lower > r.entry_zone.upper):
            reasons.append("INVALID_ENTRY_ZONE")
        if not positive(r.stop_loss): reasons.append("MISSING_STOP_LOSS")
        if not r.invalidation_condition: reasons.append("MISSING_STRUCTURAL_INVALIDATION")
        if not r.target_zones: reasons.append("MISSING_TARGET")
        if not r.conditions_met or r.conditions_missing: reasons.append("MISSING_CONFIRMED_CONDITIONS")
        if not r.evidence_ids or not r.evidence_refs: reasons.append("MISSING_EVIDENCE")
        if r.setup_anchor_id and r.setup_anchor_id not in r.evidence_ids: reasons.append("MISSING_EVIDENCE")
        anchor = idx.features.get(r.setup_anchor_id)
        if anchor:
            expected = (anchor["metadata"].get("swept_at") if r.strategy_id == "liquidity_sweep_reversal" else
                        anchor["metadata"].get("position_since") if r.strategy_id == "premium_discount_reversal"
                        else anchor["timestamp"])
            if expected != r.setup_created_at: reasons.append("SETUP_IDENTITY_MISMATCH")
        if item.session and (item.session.available_at > at or item.session.until <= item.session.available_at):
            reasons.append("FUTURE_DATA_REFERENCE" if item.session.available_at > at else "INVALID_SESSION_CONTEXT")
        session_valid = bool(item.session and item.session.confirmed and item.session.symbol == r.symbol
                             and item.session.timeframe == r.timeframe and item.session.available_at <= at < item.session.until)
        if item.session and (item.session.symbol != r.symbol or item.session.timeframe != r.timeframe):
            reasons.append("INVALID_SESSION_CONTEXT")
        if config.require_open_session and not (session_valid and item.session.is_open):
            reasons.append("SESSION_NOT_OPEN_OR_UNVERIFIED")
        for ref in r.evidence_refs:
            f = idx.features.get(ref.id)
            if not f:
                reasons.append("MISSING_EVIDENCE")
                continue
            if ref.available_at > at or ref.revision_at > at:
                reasons.append("FUTURE_DATA_REFERENCE")
            if (ref.timeframe != f["timeframe"] or ref.feature_type != f["type"] or
                ref.available_at != f["timestamp"] or ref.revision_at != f["updated_at"] or
                ref.lifecycle != f["lifecycle"]):
                reasons.append("EVIDENCE_REFERENCE_MISMATCH")
            if f["confirmation"] != "confirmed": reasons.append("UNCONFIRMED_EVIDENCE")
            if ref.id == r.setup_anchor_id and f["lifecycle"] in ("invalidated","expired","superseded"):
                reasons.append("SETUP_INVALIDATED" if f["lifecycle"] != "expired" else "SETUP_EXPIRED")
            if idx.root(ref.id) is None: reasons.append("MISSING_EVIDENCE_ANCESTOR")
        sign = 1 if r.direction == Direction.BULLISH else -1
        if positive(r.preferred_entry) and positive(r.stop_loss) and r.target_zones:
            risk = sign*(r.preferred_entry-r.stop_loss)
            if risk <= 0 or any(not positive(t.price) or sign*(t.price-r.preferred_entry) <= 0 for t in r.target_zones):
                reasons.append("INVALID_RISK_REWARD")
            else:
                rr = (sign*(r.target_zones[0].price-r.preferred_entry))/risk
                if (not positive(r.expected_risk_reward) or not math.isclose(rr,r.expected_risk_reward,rel_tol=1e-8)
                    or rr < config.min_rr):
                    reasons.append("INVALID_RISK_REWARD")
        for target in r.target_zones:
            f = idx.features.get(target.evidence_id)
            allowed = ({"buy_side_liquidity","equal_highs","previous_day_high","previous_week_high"}
                       if r.direction == Direction.BULLISH else
                       {"sell_side_liquidity","equal_lows","previous_day_low","previous_week_low"})
            session_level = bool(f and f["type"].startswith("session_") and
                                 f["type"].endswith("_high" if r.direction == Direction.BULLISH else "_low"))
            if (not f or target.evidence_id not in r.evidence_ids or f["timeframe"] != target.timeframe or
                f["type"] != target.source_type or target.price not in (f["lower"], f["upper"]) or
                (f["type"] not in allowed and not session_level) or
                f["lifecycle"] not in ("active","touched") or f["confirmation"] != "confirmed"):
                reasons.append("INVALID_TARGET_EVIDENCE")
        reasons = tuple(dict.fromkeys(reasons))
        soft = {"SETUP_NOT_COMPLETE","MISSING_ENTRY","MISSING_STOP_LOSS","MISSING_STRUCTURAL_INVALIDATION",
                "MISSING_TARGET","MISSING_CONFIRMED_CONDITIONS","MISSING_SETUP_IDENTITY","MISSING_EVIDENCE"}
        return Eligibility(not reasons, developing and all(x in soft for x in reasons), reasons, expires), idx
