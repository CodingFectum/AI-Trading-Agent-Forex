"""Immutable, serializable evidence revisions. Times are UTC epoch milliseconds."""
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import math


def feature_id(symbol, timeframe, kind, *parts):
    raw = json.dumps([symbol, timeframe, kind, *parts], separators=(",", ":"), sort_keys=True)
    return sha256(raw.encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Evidence:
    id: str
    type: str
    direction: str
    timeframe: str
    timestamp: int
    updated_at: int
    lower: float
    upper: float
    method: str
    confirmation: str
    lifecycle: str
    invalidation: str
    origin: str | None = None
    metadata: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.direction not in ("bullish", "bearish", "neutral"):
            raise ValueError("Invalid direction")
        if not all(math.isfinite(x) for x in (self.lower, self.upper)) or self.lower > self.upper:
            raise ValueError("Invalid price bounds")
        if self.updated_at < self.timestamp or not self.method or not self.invalidation:
            raise ValueError("Incomplete evidence metadata")


class EvidenceBook:
    """Keep the latest revision and an append-only causal revision history."""
    def __init__(self, symbol, timeframe):
        self.symbol, self.timeframe = symbol, timeframe
        self.features = {}
        self.history = []

    def add(self, kind, direction, at, lower, upper, method, invalidation, *key,
            origin=None, confirmation="confirmed", lifecycle="active", **metadata):
        ident = feature_id(self.symbol, self.timeframe, kind, *key)
        if ident in self.features:
            return self.features[ident]
        item = Evidence(ident, kind, direction, self.timeframe, int(at), int(at),
                        float(lower), float(upper), method, confirmation, lifecycle,
                        invalidation, origin, metadata)
        self.features[ident] = item
        self.history.append(item)
        return item

    def revise(self, ident, at, *, lifecycle=None, confirmation=None, **metadata):
        old = self.features[ident]
        if at < old.updated_at:
            raise ValueError("Evidence revisions must be chronological")
        item = replace(old, updated_at=int(at), lifecycle=lifecycle or old.lifecycle,
                       confirmation=confirmation or old.confirmation,
                       metadata={**old.metadata, **metadata})
        if item != old:
            self.features[ident] = item
            self.history.append(item)
        return item

    def select(self, *types):
        return [f for f in self.features.values() if f.type in types]
