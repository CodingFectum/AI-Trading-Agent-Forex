"""Causal regime labels using the existing EMA and ATR indicators."""
import math
from trading_agent import indicators as ind


def regime_inputs(bars, window):
    return (ind.ema(bars.close, 20), ind.ema(bars.close, 50),
            ind.atr(bars, 14))


class Regimes:
    def __init__(self, book, config):
        self.book, self.c = book, config
        self.current = None
        self.vol_current = None

    def step(self, bars, i, at, fast, slow, atr):
        w = self.c.regime_window
        a, f, s = float(atr.iloc[i]), float(fast.iloc[i]), float(slow.iloc[i])
        label, volatility, direction = "choppy_uncertain", "unknown", "neutral"
        efficiency = None
        if i >= w and all(math.isfinite(x) for x in (a, f, s)) and a > 0:
            close = bars.close.iloc[i-w:i+1]
            path = float(close.diff().abs().sum())
            efficiency = abs(float(close.iloc[-1]-close.iloc[0])) / path if path else 0.0
            historical = atr.iloc[max(0, i-w):i].dropna()
            baseline = float(historical.median()) if len(historical) else 0
            ratio = a/baseline if baseline > 0 else None
            volatility = "high_volatility" if ratio is not None and ratio >= 1.5 else (
                "low_volatility" if ratio is not None and ratio <= .67 else "normal")
            direction = "bullish" if f > s else "bearish" if f < s else "neutral"
            net = float(close.iloc[-1]-close.iloc[0])
            if (direction == "bullish" and net <= 0) or (direction == "bearish" and net >= 0):
                direction = "neutral"
            if efficiency <= .2:
                label, direction = "ranging", "neutral"
            elif direction != "neutral" and efficiency >= .6:
                label = "strong_"+direction+"_trend"
            elif direction != "neutral" and efficiency >= .3:
                label = "weak_"+direction+"_trend"
            else:
                direction = "neutral"
        if not self.vol_current or self.vol_current[0] != volatility:
            if self.vol_current:
                self.book.revise(self.vol_current[1], at, lifecycle="superseded")
            price = float(bars.close.iloc[i])
            v = self.book.add("volatility_regime", "neutral", at, price, price,
                "ATR14 divided by prior trailing median ATR14",
                "volatility classification changes", at, volatility,
                regime=volatility)
            self.vol_current = volatility, v.id
        key = (label, volatility, direction)
        if self.current and self.current[0] == key:
            return
        if self.current:
            self.book.revise(self.current[1], at, lifecycle="superseded")
        price = float(bars.close.iloc[i])
        ftr = self.book.add("market_regime", direction, at, price, price,
            "EMA20/50 alignment, path efficiency and ATR relative to trailing median",
            "classification changes on a later closed candle", at, *key,
            regime=label, volatility=volatility, efficiency=efficiency)
        self.current = key, ftr.id
