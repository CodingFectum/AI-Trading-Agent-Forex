"""Liquidity levels and causal sweep/rejection lifecycle."""
from datetime import datetime, timedelta, timezone

from trading_agent.data.sessions import SessionCalendar


class Liquidity:
    def __init__(self, book, config, sessions=None, calendar=None):
        self.book, self.c = book, config
        self.active, self.last_swing = {}, {}
        self.ranges = PeriodRanges(sessions or {}, calendar)
        self.index = 0
        self.period_refs = {}

    def level(self, kind, direction, price, at, key, origin=None, **meta):
        f = self.book.add(kind, direction, at, price, price,
            "observed confirmed level", "close beyond level; sweep expires without rejection",
            *key, origin=origin, **meta)
        self.active[f.id] = dict(feature=f, state="active", born=self.index)
        return f

    def step(self, row, at, index, swings):
        self.index = index
        for ident, state in list(self.active.items()):
            f, status = state["feature"], state["state"]
            if not state.get("period") and index-state["born"] > self.c.zone_max_age:
                self.book.revise(ident, at, lifecycle="expired")
                del self.active[ident]
                continue
            price, buy = f.upper, f.direction == "bullish"
            extreme = float(row.high if buy else row.low)
            beyond = row.close > price if buy else row.close < price
            crossed = extreme > price if buy else extreme < price
            touched = extreme >= price if buy else extreme <= price
            if status == "swept":
                if beyond:
                    self.book.revise(ident, at, lifecycle="invalidated")
                    del self.active[ident]
                elif index-state["index"] > self.c.sweep_rejection_bars:
                    self.book.revise(ident, at, lifecycle="expired")
                    del self.active[ident]
                elif (row.close < state["opposite"] if buy else row.close > state["opposite"]):
                    self.book.revise(ident, at, lifecycle="rejected", rejection_price=float(row.close),
                                     rejected_at=at)
                    del self.active[ident]
            elif beyond:
                self.book.revise(ident, at, lifecycle="broken")
                del self.active[ident]
            elif crossed:
                self.book.revise(ident, at, lifecycle="swept", sweep_price=extreme, swept_at=at)
                state.update(state="swept", index=index, opposite=float(row.low if buy else row.high))
            elif touched and status != "touched":
                self.book.revise(ident, at, lifecycle="touched")
                state["state"] = "touched"
        for swing in swings:
            level, side = swing.metadata["level"], swing.metadata["side"]
            direction = "bullish" if side == "high" else "bearish"
            self.level("buy_side_liquidity" if side == "high" else "sell_side_liquidity",
                       direction, swing.upper, at, (swing.id,), swing.id, level=level)
            key = (level, side)
            prev = self.last_swing.get(key)
            if prev and abs(prev.upper-swing.upper) <= self.c.equal_tolerance:
                self.level("equal_highs" if side == "high" else "equal_lows", direction,
                           (prev.upper+swing.upper)/2, at, (prev.id, swing.id),
                           swing.id, members=[prev.id, swing.id])
            self.last_swing[key] = swing

    def period_levels(self, stamp, close, row):
        for kind, (ident, expires) in list(self.period_refs.items()):
            if expires is not None and stamp >= expires:
                self.book.revise(ident, close, lifecycle="expired")
                self.active.pop(ident, None)
                del self.period_refs[kind]
        for kind, direction, price, at, key in self.ranges.step(stamp, close, row):
            previous = self.period_refs.get(kind)
            if previous:
                ident, _ = previous
                old = self.book.features[ident]
                self.book.revise(ident, at, lifecycle="superseded", previous_state=old.lifecycle)
                self.active.pop(ident, None)
            item = self.level(kind, direction, price, at, key, period_start=key[1])
            self.active[item.id]["period"] = True
            duration = (86_400_000 if kind.startswith("previous_day_") else
                        604_800_000 if kind.startswith("previous_week_") else None)
            self.period_refs[kind] = item.id, key[1] + 2*duration if duration else None


class PeriodRanges:
    """Completed UTC day/week and local session-date ranges."""
    def __init__(self, sessions, calendar=None):
        self.calendars = {name: spec if isinstance(spec, SessionCalendar) else SessionCalendar(**spec)
                          for name, spec in sessions.items()}
        self.market = calendar if isinstance(calendar, SessionCalendar) or calendar is None else SessionCalendar(**calendar)
        self.pending = {}

    def _periods(self, stamp):
        dt = datetime.fromtimestamp(stamp/1000, timezone.utc)
        day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        week = day-timedelta(days=day.weekday())
        yield "previous_day", int(day.timestamp()*1000), int((day+timedelta(days=1)).timestamp()*1000), self.market
        yield "previous_week", int(week.timestamp()*1000), int((week+timedelta(days=7)).timestamp()*1000), self.market
        for name, cal in self.calendars.items():
            local = datetime.fromtimestamp(stamp/1000, cal.zone)
            label = local.date()
            if stamp < cal.boundary(label, cal.roll):
                label -= timedelta(days=1)
            a, b = cal.trading_day(label)
            windows = cal.windows(a, b)
            if windows:
                yield "session_"+name, windows[0][0], windows[-1][1], cal

    @staticmethod
    def _gap(calendar, a, b):
        if b <= a:
            return b < a
        return bool(calendar.windows(a, b)) if calendar else True

    def step(self, stamp, close, row):
        output = []
        for key, state in list(self.pending.items()):
            if state["end"] <= stamp:
                if state["valid"] and not self._gap(state["calendar"], state["next"], state["end"]):
                    kind, start = key
                    for side, direction in (("high", "bullish"), ("low", "bearish")):
                        output.append((kind+"_"+side, direction, state[side], close, (kind, start, side)))
                del self.pending[key]
        for kind, start, end, cal in self._periods(stamp):
            if close > end or (cal and not cal.is_open(stamp)):
                continue
            key = kind, start
            state = self.pending.setdefault(key, dict(high=float(row.high), low=float(row.low),
                next=start, valid=True, end=end, calendar=cal))
            state["valid"] &= not self._gap(cal, state["next"], stamp)
            state["high"] = max(state["high"], float(row.high))
            state["low"] = min(state["low"], float(row.low))
            state["next"] = close
            if close == end:
                if state["valid"]:
                    for side, direction in (("high", "bullish"), ("low", "bearish")):
                        output.append((kind+"_"+side, direction, state[side], close, (kind, start, side)))
                del self.pending[key]
        return output
