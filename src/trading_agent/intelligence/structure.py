"""Causal pivots and close-confirmed structure breaks."""
import math


class Structure:
    def __init__(self, book, config):
        self.book, self.c = book, config
        self.swings = {"internal": [], "external": []}
        self.trend = {"internal": "neutral", "external": "neutral"}
        self.broken = set()
        self.pending = {"internal": [], "external": []}
        self.last = {"internal": {}, "external": {}}

    def step(self, bars, i, at, atr, gaps):
        """Return newly confirmed swings and breaks. bars contains only observed rows."""
        row = bars.iloc[i]
        new, breaks = [], []
        for level in ("internal", "external"):
            for side, direction in (("high", "bullish"), ("low", "bearish")):
                candidates = [s for s in self.pending[level]
                              if s.metadata["side"] == side and s.id not in self.broken]
                for swing in candidates:
                    if i-swing.metadata["confirmed_index"] > self.c.zone_max_age:
                        self.book.revise(swing.id, at, lifecycle="expired")
                        self.broken.add(swing.id)
                        continue
                    price = swing.upper
                    crossed = row.close > price if side == "high" else row.close < price
                    if not crossed:
                        continue
                    prior = self.trend[level]
                    reversal = prior != "neutral" and prior != direction
                    displacement = math.isfinite(atr) and atr > 0 and (row.close-row.open)*(1 if direction == "bullish" else -1) >= self.c.displacement_atr*atr
                    kind = "mss" if reversal and displacement else "choch" if reversal else "bos"
                    event = self.book.add(kind, direction, at, price, price,
                        "close beyond confirmed swing; MSS requires ATR displacement",
                        "historical event remains recorded", level, swing.id, int(at),
                        origin=swing.id, level=level, broken_swing=swing.id, break_price=float(row.close),
                        classification="reversal" if reversal else "continuation" if prior != "neutral" else "initial",
                        displacement=bool(displacement))
                    self.broken.add(swing.id)
                    self.book.revise(swing.id, at, lifecycle="broken", broken_by=event.id)
                    self.trend[level] = direction
                    breaks.append(event)
            self.pending[level] = [s for s in self.pending[level] if s.id not in self.broken]
            left, right = getattr(self.c, level+"_left"), getattr(self.c, level+"_right")
            p = i-right
            if p < left or any(gaps[p-left+1:i+1]):
                continue
            pivot = bars.iloc[p]
            window = bars.iloc[p-left:i+1]
            for side in ("high", "low"):
                price = float(pivot[side])
                others = window[side].drop(window.index[left])
                valid = price > others.max() if side == "high" else price < others.min()
                if not valid:
                    continue
                prev = self.last[level].get(side)
                classification = ("HH" if price > prev.upper else "LH" if price < prev.upper else "equal") if prev and side == "high" else (
                    ("HL" if price > prev.upper else "LL" if price < prev.upper else "equal") if prev else "initial")
                prominence = price-float(others.max()) if side == "high" else float(others.min())-price
                strength = prominence/atr if math.isfinite(atr) and atr > 0 else None
                origin_time = int(bars.index[p].value//1_000_000)
                swing = self.book.add("swing_"+side, "bearish" if side == "high" else "bullish",
                    at, price, price, "strict symmetric/asymmetric confirmed pivot",
                    "close beyond pivot price", level, side, origin_time,
                    level=level, side=side, pivot_time=origin_time, classification=classification,
                    strength_atr=strength, left=left, right=right, confirmed_index=i)
                self.swings[level].append(swing)
                self.pending[level].append(swing)
                self.last[level][side] = swing
                if classification in ("HH", "HL", "LH", "LL"):
                    self.book.add(classification.lower(), "bullish" if classification in ("HH", "HL") else "bearish",
                        at, price, price, "comparison with previous confirmed same-side pivot",
                        "historical classification remains recorded", swing.id, origin=swing.id, level=level)
                new.append(swing)
        return new, breaks
