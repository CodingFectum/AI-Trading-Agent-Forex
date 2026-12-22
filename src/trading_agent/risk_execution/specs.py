"""Explicit simulation specifications and timestamped currency conversion."""
from dataclasses import dataclass
import math


def finite_positive(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    base: str
    quote: str
    contract_size: float
    min_volume: float
    max_volume: float
    volume_step: float
    tick_size: float
    pip_size: float
    leverage: float
    spread: float
    commission_per_lot: float  # account currency, per side
    account_currency: str
    verified: bool = False
    source: str = ""
    tick_value_quote: float | None = None
    long_swap_per_lot: float = 0.0  # account currency, per UTC rollover
    short_swap_per_lot: float = 0.0
    session_calendar: str | None = None  # reference to an existing broker calendar

    def __post_init__(self):
        if not all(isinstance(x, str) and x for x in
                   (self.symbol,self.base,self.quote,self.account_currency,self.source)):
            raise ValueError("Explicit symbol, currencies and specification source required")
        if self.base == self.quote or not all(finite_positive(x) for x in
                (self.contract_size,self.min_volume,self.max_volume,self.volume_step,
                 self.tick_size,self.pip_size,self.leverage)):
            raise ValueError("Invalid contract or volume specification")
        if self.max_volume < self.min_volume or self.volume_step > self.max_volume:
            raise ValueError("Invalid volume range")
        from decimal import Decimal
        if Decimal(str(self.min_volume)) % Decimal(str(self.volume_step)):
            raise ValueError("Minimum volume must be a multiple of volume step")
        if any(not math.isfinite(x) or x < 0 for x in (self.spread,self.commission_per_lot)):
            raise ValueError("Invalid spread or commission")
        if any(not math.isfinite(x) for x in (self.long_swap_per_lot,self.short_swap_per_lot)):
            raise ValueError("Invalid swap")
        if self.tick_value_quote is not None and not math.isclose(
                self.tick_value_quote,self.tick_size*self.contract_size,rel_tol=1e-8):
            raise ValueError("Quote tick value inconsistent with contract size")
        if type(self.verified) is not bool:
            raise ValueError("verified must be boolean")


class FXRates:
    """Rates are quote units per base unit, observable at timestamp only."""
    def __init__(self, max_age_ms=300_000):
        if max_age_ms <= 0: raise ValueError("Invalid FX maximum age")
        self.max_age_ms = max_age_ms
        self.rates = {}

    def update(self, base, quote, rate, at, ask=None):
        ask = rate if ask is None else ask
        if (not base or not quote or base == quote or not finite_positive(rate) or
                not finite_positive(ask) or ask < rate or type(at) is not int):
            raise ValueError("Invalid FX quote")
        key = (base,quote)
        if key in self.rates and at < self.rates[key][0]:
            raise ValueError("FX clock moved backwards")
        self.rates[key] = (at,float(rate),float(ask))

    def convert(self, amount, source, target, at):
        if not math.isfinite(amount): raise ValueError("Invalid currency amount")
        if source == target: return amount
        edges = {}
        liability = amount < 0
        for (a,b),(t,bid,ask) in sorted(self.rates.items()):
            if 0 <= at-t <= self.max_age_ms:
                edges.setdefault(a,{})[b] = ask if liability else bid
                edges.setdefault(b,{}).setdefault(a,1/bid if liability else 1/ask)
        queue = [(source,1.)]
        seen = {source}
        for currency,rate in queue:
            for nxt,mult in sorted(edges.get(currency,{}).items()):
                if nxt == target: return amount*rate*mult
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt,rate*mult))
        raise ValueError(f"Missing or stale FX conversion {source}/{target} at {at}")


def floor_volume(volume, step):
    from decimal import Decimal, ROUND_FLOOR
    v,s = Decimal(str(max(0.,volume))),Decimal(str(step))
    return float((v/s).to_integral_value(rounding=ROUND_FLOOR)*s)


def round_price(price, tick, upward):
    from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
    p,t = Decimal(str(price)),Decimal(str(tick))
    return float((p/t).to_integral_value(rounding=ROUND_CEILING if upward else ROUND_FLOOR)*t)
