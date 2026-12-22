"""Immutable strategy contracts. All times are UTC epoch milliseconds."""
from dataclasses import dataclass, field, asdict
from enum import Enum
from hashlib import sha256
import json
import math


class Direction(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class Status(str, Enum):
    NO_SETUP = "NO_SETUP"
    WATCH = "WATCH"
    INCOMPLETE = "INCOMPLETE"
    COMPLETE = "COMPLETE"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


def stable_id(*values):
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class PriceZone:
    lower: float
    upper: float

    def __post_init__(self):
        if not all(math.isfinite(x) and x > 0 for x in (self.lower, self.upper)) or self.lower > self.upper:
            raise ValueError("Invalid price zone")


@dataclass(frozen=True)
class Target:
    price: float
    evidence_id: str
    timeframe: str
    source_type: str

    def __post_init__(self):
        if not math.isfinite(self.price) or self.price <= 0 or not self.evidence_id or not self.timeframe:
            raise ValueError("Invalid structural target")


@dataclass(frozen=True)
class EvidenceReference:
    id: str
    timeframe: str
    feature_type: str
    available_at: int
    revision_at: int
    lifecycle: str


@dataclass(frozen=True)
class StrategyResult:
    strategy_id: str
    strategy_name: str
    symbol: str
    timeframe: str
    evaluation_timestamp: int
    direction: Direction
    status: Status
    setup_id: str | None
    evidence_ids: tuple[str, ...]
    conditions_met: tuple[str, ...]
    conditions_missing: tuple[str, ...]
    entry_zone: PriceZone | None
    preferred_entry: float | None
    stop_loss: float | None
    target_zones: tuple[Target, ...]
    invalidation_condition: str | None
    expected_risk_reward: float | None
    explanation: str
    configuration_version: str
    entry_trigger: str | None = None
    evidence_refs: tuple[EvidenceReference, ...] = ()
    setup_anchor_id: str | None = None
    setup_created_at: int | None = None

    def __post_init__(self):
        if self.evidence_ids != tuple(r.id for r in self.evidence_refs):
            raise ValueError("Evidence references must match evidence IDs")
        if self.status == Status.COMPLETE:
            if (self.direction == Direction.NEUTRAL or not self.setup_id or not self.evidence_ids
                or self.conditions_missing or not self.conditions_met or not self.entry_zone
                or self.preferred_entry is None or self.stop_loss is None or not self.target_zones
                or not self.invalidation_condition or not self.entry_trigger or self.expected_risk_reward is None):
                raise ValueError("Incomplete COMPLETE result")
            entry, stop = self.preferred_entry, self.stop_loss
            sign = 1 if self.direction == Direction.BULLISH else -1
            if (not all(math.isfinite(x) and x > 0 for x in (entry, stop, self.expected_risk_reward))
                or sign*(entry-stop) <= 0 or any(sign*(t.price-entry) <= 0 for t in self.target_zones)
                or any(t.evidence_id not in self.evidence_ids for t in self.target_zones)):
                raise ValueError("Invalid structural prices or target evidence")

    def to_dict(self):
        return asdict(self)

    def to_json(self):
        return json.dumps(self.to_dict(), sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class StrategyConfig:
    enabled: bool = True
    lookback_bars: int = 20
    confirmation_bars: int = 3
    max_targets: int = 2
    max_context_age_bars: int = 4
    require_displacement: bool = True
    require_retest: bool = True
    allow_ranging: bool = False
    structure_level: str = "any"
    higher_timeframes: tuple[str, ...] = ("4h", "1d")
    intermediate_timeframe: str = "1h"
    conflict_policy: str = "WATCH"
    version: str = "1"

    def __post_init__(self):
        if isinstance(self.higher_timeframes, list):
            object.__setattr__(self, "higher_timeframes", tuple(self.higher_timeframes))
        for n in (self.lookback_bars, self.confirmation_bars, self.max_targets, self.max_context_age_bars):
            if type(n) is not int or n < 1:
                raise ValueError("Window and target counts must be positive integers")
        for x in (self.enabled, self.require_displacement, self.require_retest, self.allow_ranging):
            if type(x) is not bool:
                raise ValueError("Strategy flags must be booleans")
        if self.conflict_policy not in ("WATCH", "INCOMPLETE", "NO_SETUP"):
            raise ValueError("Invalid conflict policy")
        if self.structure_level not in ("any", "internal", "external"):
            raise ValueError("Invalid structure level")
        if not isinstance(self.version, str) or not self.version or not isinstance(self.higher_timeframes, tuple):
            raise ValueError("Version must be a string and higher_timeframes a tuple")
        if not self.higher_timeframes or len(set(self.higher_timeframes)) != len(self.higher_timeframes):
            raise ValueError("Version and distinct higher timeframes required")
        if any(t not in ("1m","5m","15m","1h","4h","1d") for t in (*self.higher_timeframes,self.intermediate_timeframe)):
            raise ValueError("Unsupported context timeframe")

    @property
    def fingerprint(self):
        return self.version + ":" + stable_id(asdict(self))


@dataclass(frozen=True)
class ExecutionError:
    strategy_id: str
    error_type: str
    message: str


@dataclass(frozen=True)
class RegistryResult:
    results: tuple[StrategyResult, ...]
    errors: tuple[ExecutionError, ...]
