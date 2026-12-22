"""Price zones and explicit wick mitigation / close invalidation."""
class Zones:
    def __init__(self, book, config):
        self.book, self.c = book, config
        self.active = {}

    def add(self, kind, direction, at, lo, hi, origin, key, method, **metadata):
        if hi <= lo:
            return None
        f = self.book.add(kind, direction, at, lo, hi, method,
            "close beyond distal boundary or maximum age", *key, origin=origin,
            lifecycle="fresh", mitigation="none", freshness="fresh", invalidated=False, **metadata)
        self.active[f.id] = (f, self.index)
        return f

    def step(self, bars, i, at, swings, breaks, contiguous=True):
        self.index = i
        row = bars.iloc[i]
        for ident, (f, born) in list(self.active.items()):
            bull = f.direction == "bullish"
            invalid = row.close < f.lower if bull else row.close > f.upper
            if invalid or i-born > self.c.zone_max_age:
                hit = row.low <= f.upper and row.high >= f.lower
                if invalid and hit and (row.low <= f.lower if bull else row.high >= f.upper):
                    self.book.revise(ident, at, mitigation="full", freshness="used")
                self.book.revise(ident, at, lifecycle="invalidated" if invalid else "expired",
                                 invalidated=bool(invalid), ended_at=at)
                del self.active[ident]
                if invalid and f.type in ("fvg", "order_block"):
                    kind = "inverse_fvg" if f.type == "fvg" else "breaker_block"
                    self.add(kind, "bearish" if bull else "bullish", at, f.lower, f.upper,
                             f.id, (f.id,), "close through distal edge of prior zone")
                continue
            hit = row.low <= f.upper and row.high >= f.lower
            if not hit:
                continue
            full = row.low <= f.lower if bull else row.high >= f.upper
            prior = self.book.features[ident].metadata["mitigation"]
            mitigation = "full" if full or prior == "full" else "partial"
            if mitigation != prior:
                self.book.revise(ident, at, lifecycle="mitigated" if mitigation == "full" else "partial",
                                 mitigation=mitigation, freshness="used",
                                 first_touch_at=self.book.features[ident].metadata.get("first_touch_at", at),
                                 **({"full_mitigation_at": at} if mitigation == "full" else {}))
            # A retested order block that closes away from the proximal edge.
            if f.type == "order_block" and prior == "none" and (
                row.close > f.upper if bull else row.close < f.lower):
                self.add("mitigation_block", f.direction, at, f.lower, f.upper, f.id,
                         (f.id,), "first order-block retest with close away from zone")
        if i >= 2 and contiguous:
            left = bars.iloc[i-2]
            if row.low > left.high:
                event = self.book.add("price_imbalance", "bullish", at, float(left.high), float(row.low),
                    "three-candle non-overlap", "historical event remains recorded", at, "bullish")
                self.add("fvg", "bullish", at, float(left.high), float(row.low), event.id,
                         (at, "bullish"), "three-candle non-overlap")
            if row.high < left.low:
                event = self.book.add("price_imbalance", "bearish", at, float(row.high), float(left.low),
                    "three-candle non-overlap", "historical event remains recorded", at, "bearish")
                self.add("fvg", "bearish", at, float(row.high), float(left.low), event.id,
                         (at, "bearish"), "three-candle non-overlap")
        for event in breaks:
            side = event.direction
            pivot_id = event.metadata["broken_swing"]
            pivot = self.book.features[pivot_id].metadata["pivot_time"]
            # Search only previously closed candles after the broken pivot.
            for j in range(i-1, max(-1, i-self.c.ob_lookback-1), -1):
                candle = bars.iloc[j]
                stamp = int(bars.index[j].value//1_000_000)
                if stamp < pivot:
                    break
                opposite = candle.close < candle.open if side == "bullish" else candle.close > candle.open
                if opposite:
                    self.add("order_block", side, at, float(candle.low), float(candle.high),
                             event.id, (event.id,), "last opposite candle before structure break",
                             source_candle_time=stamp)
                    break
        for swing in swings:
            p = swing.metadata["pivot_time"]
            candle = bars.loc[pd_timestamp(p)]
            if swing.metadata["side"] == "high":
                lo, hi, kind, direction = max(candle.open, candle.close), candle.high, "supply", "bearish"
            else:
                lo, hi, kind, direction = candle.low, min(candle.open, candle.close), "demand", "bullish"
            self.add(kind, direction, at, float(lo), float(hi), swing.id, (swing.id,),
                     "confirmed pivot wick range")


def pd_timestamp(ms):
    import pandas as pd
    return pd.Timestamp(ms, unit="ms", tz="UTC")


class DealingRange:
    def __init__(self, book):
        self.book = book
        self.current = None
        self.position = None
        self.position_since = None

    def step(self, high, low, price, at):
        if not high or not low or high.upper <= low.lower:
            if self.current:
                self.book.revise(self.current[1], at, lifecycle="invalidated")
                self.current = None
                self.position = None
            return
        key = (high.id, low.id)
        if self.current and self.current[0] != key:
            self.book.revise(self.current[1], at, lifecycle="invalidated")
            self.current = None
            self.position = None
        if not self.current:
            f = self.book.add("premium_discount", "neutral", at, low.lower, high.upper,
                "midpoint of latest external swing pair", "external swing pair changes",
                *key, origin=high.id, high_swing=high.id, low_swing=low.id)
            self.current = key, f.id
        midpoint = (high.upper+low.lower)/2
        position = "premium" if price > midpoint else "discount" if price < midpoint else "equilibrium"
        outside = price < low.lower or price > high.upper
        state = position, outside
        if state != self.position:
            self.position, self.position_since = state, at
        self.book.revise(self.current[1], at, position=position, midpoint=midpoint,
                         outside=outside, position_since=self.position_since)
