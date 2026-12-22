"""Signal contracts. Scores describe evidence coverage, never win probability."""
from dataclasses import dataclass, field, asdict
from enum import Enum
import json
import math

from trading_agent.strategy_engine.models import Direction, PriceZone, Target, StrategyResult, stable_id


class State(str, Enum):
    DETECTED = "DETECTED"
    WATCH = "WATCH"
    QUALIFIED = "QUALIFIED"
    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class Priority(str, Enum):
    HIGH_PRIORITY = "HIGH_PRIORITY"
    STANDARD = "STANDARD"
    LOW_PRIORITY = "LOW_PRIORITY"
    WATCH = "WATCH"
    REJECTED = "REJECTED"


CATEGORIES = ("higher_timeframe", "structure", "liquidity", "entry_zone",
              "regime", "strategy_agreement", "session")
DEFAULT_WEIGHTS = tuple(zip(CATEGORIES, (20., 20., 15., 15., 10., 10., 10.)))
SUPPORTED_TF = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")


def json_safe(value):
    """Represent malformed non-finite source numbers as null in reports."""
    if isinstance(value, float) and not math.isfinite(value): return None
    if isinstance(value, dict): return {k:json_safe(v) for k,v in value.items()}
    if isinstance(value, (tuple,list)): return [json_safe(v) for v in value]
    return value


@dataclass(frozen=True)
class SignalConfig:
    weights: tuple = DEFAULT_WEIGHTS
    min_rr: float = 1.5
    high_threshold: float = 80
    standard_threshold: float = 60
    low_threshold: float = 40
    conflict_penalty: float = 10
    ttl_bars: int = 20
    overlap_bars: int = 5
    conflict_bars: int = 5
    zone_tolerance_ticks: float = 2
    entry_tolerance_ticks: float = 5
    stop_tolerance_ticks: float = 2
    context_max_age_bars: int = 4
    require_open_session: bool = False
    higher_timeframes: tuple[str, ...] = ("1h", "4h", "1d")
    tie_breakers: tuple[str, ...] = ("score", "priority", "completeness", "recency", "signal_id")
    version: str = "1"

    def __post_init__(self):
        weights = dict(self.weights)
        if len(weights) != len(self.weights) or set(weights) != set(CATEGORIES):
            raise ValueError("Weights must specify every category exactly once")
        if any(not math.isfinite(v) or v < 0 for v in weights.values()) or sum(weights.values()) <= 0:
            raise ValueError("Weights must be finite, nonnegative and have positive total")
        object.__setattr__(self, "weights", tuple((k, float(weights[k])) for k in CATEGORIES))
        object.__setattr__(self, "higher_timeframes", tuple(self.higher_timeframes))
        object.__setattr__(self, "tie_breakers", tuple(self.tie_breakers))
        if any(type(n) is not int or n < 1 for n in
               (self.ttl_bars,self.overlap_bars,self.conflict_bars,self.context_max_age_bars)):
            raise ValueError("Windows must be positive integers")
        if type(self.require_open_session) is not bool:
            raise ValueError("Session requirement must be boolean")
        nums = (self.min_rr,self.conflict_penalty,self.zone_tolerance_ticks,
                self.entry_tolerance_ticks,self.stop_tolerance_ticks)
        if any(not math.isfinite(x) or x < 0 for x in nums):
            raise ValueError("Invalid signal thresholds")
        if not 0 <= self.low_threshold <= self.standard_threshold <= self.high_threshold <= 100:
            raise ValueError("Invalid priority thresholds")
        if len(set(self.higher_timeframes)) != len(self.higher_timeframes) or any(t not in SUPPORTED_TF for t in self.higher_timeframes):
            raise ValueError("Invalid higher timeframes")
        if (len(set(self.tie_breakers)) != len(self.tie_breakers) or not self.tie_breakers or
            set(self.tie_breakers) - {"score","priority","completeness","recency","signal_id"}):
            raise ValueError("Invalid ranking tie breakers")
        if not isinstance(self.version,str) or not self.version:
            raise ValueError("Configuration version required")

    @property
    def fingerprint(self):
        return self.version + ":" + stable_id(asdict(self))

    @classmethod
    def from_mapping(cls, values):
        values = dict(values)
        if isinstance(values.get("weights"), dict):
            values["weights"] = tuple(values["weights"].items())
        return cls(**values)


@dataclass(frozen=True)
class Instrument:
    symbol: str
    tick_size: float
    timeframes: tuple[str, ...]

    def __post_init__(self):
        if not self.symbol or not math.isfinite(self.tick_size) or self.tick_size <= 0:
            raise ValueError("Valid symbol and tick size required")
        if not self.timeframes or any(t not in SUPPORTED_TF for t in self.timeframes):
            raise ValueError("Valid instrument timeframes required")


@dataclass(frozen=True)
class SessionEvidence:
    """Caller-supplied verified session observation, valid on [available_at, until)."""
    id: str
    symbol: str
    timeframe: str
    available_at: int
    until: int
    name: str
    is_open: bool
    confirmed: bool = True

    def __post_init__(self):
        if not self.id or not self.symbol or not self.name or self.timeframe not in SUPPORTED_TF or self.until <= self.available_at:
            raise ValueError("Invalid session evidence")


@dataclass(frozen=True)
class SignalInput:
    strategy: StrategyResult
    snapshot: dict
    instrument: Instrument
    session: SessionEvidence | None = None


@dataclass(frozen=True)
class EvidenceAssessment:
    evidence_id: str
    evidence_type: str
    timeframe: str
    direction: str
    confirmation: str
    available_at: int
    relation: str
    category: str
    contribution: float = 0
    root_id: str | None = None
    reason: str = ""
    related_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Eligibility:
    passed: bool
    developing: bool
    reasons: tuple[str, ...]
    expires_at: int | None


@dataclass(frozen=True)
class Score:
    value: float
    evidence: tuple[EvidenceAssessment, ...]
    completeness: float
    conflicts: tuple[str, ...]


@dataclass(frozen=True)
class Signal:
    signal_id: str
    signal_group_id: str
    symbol: str
    direction: Direction
    timeframe: str
    originating_strategy_ids: tuple[str, ...]
    source_setup_ids: tuple[str, ...]
    status: State
    classification: Priority
    quality_score: float
    score_breakdown: tuple[EvidenceAssessment, ...]
    evidence_completeness: float
    supporting_evidence_ids: tuple[str, ...]
    conflicting_evidence_ids: tuple[str, ...]
    entry_zone: PriceZone | None
    preferred_entry: float | None
    stop_loss: float | None
    target_zones: tuple[Target, ...]
    structural_invalidation: str | None
    estimated_risk_reward: float | None
    detected_at: int
    qualified_at: int | None
    activated_at: int | None
    triggered_at: int | None
    expires_at: int | None
    rejection_reasons: tuple[str, ...]
    invalidation_reasons: tuple[str, ...]
    configuration_version: str
    explanation: str
    rank: int | None = None

    def to_json(self):
        return json.dumps(json_safe(asdict(self)), sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class Transition:
    event_id: str
    signal_id: str
    previous: State | None
    current: State
    timestamp: int
    condition: str
    evidence_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class LifecycleEvent:
    setup_id: str
    timestamp: int
    kind: str
    evidence_ids: tuple[str, ...]
    reason: str
    price: float | None = None

    def __post_init__(self):
        if self.kind not in ("ACTIVATE","TRIGGER","INVALIDATE","CANCEL") or not self.reason:
            raise ValueError("Invalid lifecycle event")
        if self.price is not None and not math.isfinite(self.price):
            raise ValueError("Lifecycle event price must be finite")


@dataclass(frozen=True)
class Overlap:
    left_setup_id: str
    right_setup_id: str
    kind: str
    reason: str


@dataclass(frozen=True)
class SignalBatch:
    timestamp: int
    signals: tuple[Signal, ...]
    transitions: tuple[Transition, ...]
    overlaps: tuple[Overlap, ...]
    event_errors: tuple[str, ...]
    decisions: tuple = ()
    source_results: tuple = ()

    def to_json(self):
        return json.dumps(json_safe(asdict(self)), sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class EligibilityDecision:
    strategy_id: str
    setup_id: str | None
    symbol: str
    eligibility: Eligibility

