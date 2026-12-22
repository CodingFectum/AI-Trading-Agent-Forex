"""Shared strategy evidence helpers."""
from ..core import latest, matches, OPPOSITE, MS

ZONE_STATES = ("fresh", "partial")
BREAKS = ("bos", "choch", "mss")
ZONES = ("fvg", "inverse_fvg", "order_block", "breaker_block", "mitigation_block", "supply", "demand")


def direction(f):
    return f["direction"] if f else None


def active_zone(f):
    return f["lifecycle"] in ZONE_STATES and not f["metadata"].get("invalidated", False)


def structural_stop(ctx, event, side):
    # Opposite confirmed swing known when the break occurred.
    kind = "swing_low" if side == "bullish" else "swing_high"
    candidates = [f for f in ctx.features() if matches(f, (kind,), states=("active",))
                  and f["metadata"].get("level") == event["metadata"].get("level")
                  and f["timestamp"] <= event["timestamp"]
                  and (f["lower"] < ctx.candle.close if side == "bullish" else f["upper"] > ctx.candle.close)]
    return latest(candidates)


