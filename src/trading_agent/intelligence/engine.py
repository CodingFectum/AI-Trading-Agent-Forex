"""Closed-candle market intelligence. No order, risk or strategy dependencies."""
from dataclasses import asdict

import pandas as pd

from trading_agent.replay.data import validate_frame
from trading_agent.replay.sessions import aggregate_session, calendar_from_config, close_times
from trading_agent.replay.data import aggregate

from .config import IntelligenceConfig
from .model import EvidenceBook
from .structure import Structure
from .liquidity import Liquidity
from .zones import Zones, DealingRange
from .regime import Regimes, regime_inputs

TIMEFRAMES = ("1m", "5m", "15m", "1h", "4h", "1d")


def closed_frame(bars, timeframe, as_of):
    """Accept UTC candle opens and an explicit observation time in epoch ms."""
    if timeframe not in ("1m", "5m", "15m", "30m", "1h", "4h", "1d"):
        raise ValueError("Unsupported timeframe")
    if bars.empty:
        return bars.copy()
    if not isinstance(bars.index, pd.DatetimeIndex) or str(bars.index.tz) != "UTC":
        raise ValueError("Candle timestamps must be UTC")
    if bars.index.has_duplicates or not bars.index.is_monotonic_increasing:
        raise ValueError("Candle timestamps must be unique and chronological")
    candidates = bars.loc[bars.index.as_unit("ms").asi8 < int(as_of)]
    if candidates.empty:
        return candidates.copy()
    ends = close_times(candidates, timeframe)
    starts = candidates.index.as_unit("ms").asi8
    if (ends <= starts).any() or (ends[1:] <= ends[:-1]).any() or (ends[:-1] > starts[1:]).any():
        raise ValueError("Candle close times must be ordered and non-overlapping")
    closed = candidates.loc[ends <= int(as_of)].copy()
    if not closed.empty:
        validate_frame(closed)
    return closed


class MarketIntelligence:
    def __init__(self, config=None, *, calendar=None, sessions=None):
        self.config = config or IntelligenceConfig()
        self.calendar, self.sessions = calendar, sessions or {}

    def analyze(self, symbol, timeframe, bars, *, as_of, include_history=False):
        bars = closed_frame(bars, timeframe, as_of)
        book = EvidenceBook(symbol, timeframe)
        if bars.empty:
            return dict(symbol=symbol, timeframe=timeframe, as_of=int(as_of),
                        last_close=None, features=[], **({"history": []} if include_history else {}))
        structure = Structure(book, self.config)
        liquidity = Liquidity(book, self.config, self.sessions, self.calendar)
        zones, dealing, regimes = Zones(book, self.config), DealingRange(book), Regimes(book, self.config)
        fast, slow, atr = regime_inputs(bars, self.config.regime_window)
        ends = close_times(bars, timeframe)
        starts = bars.index.as_unit("ms").asi8
        gaps = [False] + [int(starts[i]) != int(ends[i-1]) for i in range(1, len(bars))]
        for i in range(len(bars)):
            at = int(ends[i])
            row = bars.iloc[i]
            # A pivot window spanning a missing bar is not confirmed.
            swings, breaks = structure.step(bars, i, at, float(atr.iloc[i]), gaps)
            liquidity.step(row, at, i, swings)
            liquidity.period_levels(int(starts[i]), at, row)
            zones.step(bars, i, at, swings, breaks, contiguous=i >= 2 and not any(gaps[i-1:i+1]))
            dealing.step(structure.last["external"].get("high"),
                         structure.last["external"].get("low"), float(row.close), at)
            regimes.step(bars, i, at, fast, slow, atr)
        result = dict(symbol=symbol, timeframe=timeframe, as_of=int(as_of), last_close=int(ends[-1]),
                      features=[asdict(f) for f in book.features.values()])
        if include_history:
            result["history"] = [asdict(f) for f in book.history]
        return result

    def snapshot(self, symbol, frames, *, as_of, include_history=False):
        """Synchronize independently supplied closed bars to a single UTC clock."""
        contexts = {tf: self.analyze(symbol, tf, frames[tf], as_of=as_of, include_history=include_history)
                    for tf in TIMEFRAMES if tf in frames}
        if set(frames) - set(TIMEFRAMES):
            raise ValueError("Unsupported intelligence timeframe")
        directions = {}
        for tf, context in contexts.items():
            regime = next((f for f in reversed(context["features"])
                           if f["type"] == "market_regime" and f["lifecycle"] == "active"), None)
            directions[tf] = regime["direction"] if regime else "neutral"
        nonneutral = set(directions.values()) - {"neutral"}
        alignment = ("conflicting" if len(nonneutral) > 1 else
                     "neutral" if not directions or "neutral" in directions.values() else
                     next(iter(nonneutral), "neutral"))
        return dict(symbol=symbol, as_of=int(as_of), alignment=alignment,
                    directions=directions, timeframes=contexts)

    def from_m1(self, symbol, m1, *, as_of, include_history=False):
        """Build complete UTC or broker-session bars using the existing aggregator."""
        source = closed_frame(m1, "1m", as_of)
        if source.empty:
            return self.snapshot(symbol, {tf: source for tf in TIMEFRAMES}, as_of=as_of,
                                 include_history=include_history)
        cal = calendar_from_config(self.calendar) if self.calendar else None
        frames = {tf: aggregate_session(source, tf, cal) if cal else aggregate(source, tf)
                  for tf in TIMEFRAMES}
        return self.snapshot(symbol, frames, as_of=as_of, include_history=include_history)
