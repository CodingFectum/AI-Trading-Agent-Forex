"""Immutable inputs and observable simulation records. Times are UTC milliseconds."""
from dataclasses import dataclass, field
from enum import Enum
import math


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self): return 1 if self == Side.BUY else -1


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_LIMIT = "STOP_LIMIT"


class OrderState(str, Enum):
    CREATED = "CREATED"
    PENDING = "PENDING"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


class TradeState(str, Enum):
    CREATED = "CREATED"
    RISK_APPROVED = "RISK_APPROVED"
    ORDER_PENDING = "ORDER_PENDING"
    OPEN = "OPEN"
    PARTIALLY_CLOSED = "PARTIALLY_CLOSED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class Verdict(str, Enum):
    ACCEPTED = "ACCEPTED"
    REDUCED_SIZE = "REDUCED_SIZE"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class RiskConfig:
    account_currency: str = "USD"
    starting_balance: float = 10000.
    risk_fraction: float = .0025
    max_trade_risk: float = 100.
    max_portfolio_risk: float = .02
    max_positions: int = 3
    max_exposure: float = 1.  # gross notional / equity
    max_instrument_exposure: float = 1.
    max_currency_exposure: float = 1.
    max_directional_exposure: float = 1.
    max_correlated_exposure: float = 1.
    max_daily_loss: float = .02
    max_weekly_loss: float = .05
    max_drawdown: float = .10
    max_consecutive_losses: int = 5
    kill_switch: bool = False
    correlation_groups: tuple = ()  # tuple of (group name, tuple of symbols)

    def __post_init__(self):
        if not self.account_currency or not math.isfinite(self.starting_balance) or self.starting_balance <= 0:
            raise ValueError("Invalid account")
        if any(not math.isfinite(x) or not 0 < x <= 1 for x in
               (self.risk_fraction,self.max_portfolio_risk,self.max_daily_loss,
                self.max_weekly_loss,self.max_drawdown)):
            raise ValueError("Risk fractions must be in (0, 1]")
        if any(not math.isfinite(x) or x <= 0 for x in
               (self.max_trade_risk,self.max_exposure,self.max_instrument_exposure,
                self.max_currency_exposure,self.max_directional_exposure,self.max_correlated_exposure)):
            raise ValueError("Invalid risk limit")
        if type(self.max_positions) is not int or self.max_positions < 1 or type(self.max_consecutive_losses) is not int or self.max_consecutive_losses < 1:
            raise ValueError("Invalid count limit")
        if type(self.kill_switch) is not bool or len({g for g,_ in self.correlation_groups}) != len(self.correlation_groups):
            raise ValueError("Invalid risk configuration")
        if any(not name or not symbols or len(set(symbols)) != len(symbols)
               for name,symbols in self.correlation_groups):
            raise ValueError("Invalid correlation group")


@dataclass(frozen=True)
class ExecutionConfig:
    slippage: float = 0.  # adverse price units on market/stop fills
    max_fill_volume: float | None = None  # per order per bar, IOC remainder
    ambiguity: str = "stop_first"
    slippage_ticks: float = 0.  # additional per-instrument tick units

    def __post_init__(self):
        if any(not math.isfinite(x) or x < 0 for x in (self.slippage, self.slippage_ticks)) or self.ambiguity != "stop_first":
            raise ValueError("Only conservative stop-first execution is supported")
        if self.max_fill_volume is not None and (not math.isfinite(self.max_fill_volume) or self.max_fill_volume <= 0):
            raise ValueError("Invalid fill cap")


    def for_tick(self, tick_size):
        return self.slippage + self.slippage_ticks * tick_size


@dataclass(frozen=True)
class ExitPolicy:
    fractions: tuple[float, ...] = ()  # fractions of initial volume; remainder at final target
    break_even_after_first: bool = False
    trailing_distance: float | None = None  # close-based, effective next bar
    max_hold_ms: int | None = None

    def __post_init__(self):
        if any(not math.isfinite(x) or x <= 0 for x in self.fractions) or sum(self.fractions) > 1+1e-12:
            raise ValueError("Invalid exit fractions")
        if self.trailing_distance is not None and (not math.isfinite(self.trailing_distance) or self.trailing_distance <= 0):
            raise ValueError("Invalid trailing distance")
        if self.max_hold_ms is not None and self.max_hold_ms <= 0: raise ValueError("Invalid holding window")


@dataclass(frozen=True)
class Proposal:
    signal_id: str
    symbol: str
    side: Side
    entry: float
    stop: float
    targets: tuple[float, ...]
    order_type: OrderType = OrderType.MARKET
    limit_price: float | None = None
    expires_at: int | None = None
    exits: ExitPolicy = field(default_factory=ExitPolicy)
    strategy_id: str = ""
    source_setup_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.signal_id or not self.symbol or not isinstance(self.side,Side) or not isinstance(self.order_type,OrderType):
            raise ValueError("Invalid proposal identity")
        if any(not math.isfinite(x) or x <= 0 for x in (self.entry,self.stop,*self.targets)) or not self.targets:
            raise ValueError("Positive entry, stop and targets required")
        if self.side.sign*(self.entry-self.stop) <= 0 or any(self.side.sign*(x-self.entry) <= 0 for x in self.targets):
            raise ValueError("Inconsistent trade prices")
        if any(self.side.sign*(b-a) <= 0 for a,b in zip(self.targets,self.targets[1:])):
            raise ValueError("Targets must be ordered away from entry")
        if self.order_type == OrderType.STOP_LIMIT and (self.limit_price is None or not math.isfinite(self.limit_price)
                or self.limit_price <= 0 or self.side.sign*(self.limit_price-self.entry) > 0):
            raise ValueError("Stop-limit requires a valid limit price")
        if len(self.exits.fractions) > len(self.targets): raise ValueError("Too many exit fractions")


@dataclass(frozen=True)
class Sizing:
    volume: float
    risk: float
    budget: float
    loss_per_lot: float
    explanation: str


@dataclass(frozen=True)
class RiskDecision:
    verdict: Verdict
    reasons: tuple[str, ...]
    sizing: Sizing | None = None


@dataclass
class Order:
    id: str
    proposal: Proposal
    volume: float
    created_at: int
    state: OrderState = OrderState.CREATED
    filled_volume: float = 0.
    average_fill: float | None = None
    filled_at: int | None = None
    reason: str = ""
    stop_activated: bool = False


@dataclass
class Trade:
    id: str
    order_id: str
    proposal: Proposal
    entry: float
    initial_volume: float
    open_volume: float
    initial_risk: float
    stop: float
    opened_at: int
    last_swap_day: int = 0
    state: TradeState = TradeState.OPEN
    closed_volume: float = 0.
    realized: float = 0.
    fees: float = 0.
    swap: float = 0.
    next_target: int = 0
    closed_at: int | None = None
    exit_reasons: list = field(default_factory=list)


@dataclass(frozen=True)
class Bar:
    symbol: str
    time: int  # M1 open UTC ms; OHLC bid
    open: float
    high: float
    low: float
    close: float

    def __post_init__(self):
        if type(self.time) is not int or self.time % 60000 or not self.symbol:
            raise ValueError("M1-aligned UTC timestamp required")
        if any(not math.isfinite(x) or x <= 0 for x in (self.open,self.high,self.low,self.close)) or not (
                self.low <= min(self.open,self.close) <= max(self.open,self.close) <= self.high):
            raise ValueError("Invalid bid OHLC")
