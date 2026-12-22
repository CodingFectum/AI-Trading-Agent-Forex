"""Broker-specific schedules in local wall time, exposed as UTC intervals.

Intervals are [start, end), anchored to the weekday on which they start.
End <= start means the following day. A trading day starts at rollover on
its label date. Closed dates clip overnight sessions.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MINUTE = 60_000
UTC = timezone.utc


def minute_of_day(value, *, end=False):
    if value == "24:00" and end:
        return 1440
    if not isinstance(value, str) or len(value) != 5 or value[2] != ":":
        raise ValueError(f"Expected HH:MM, got {value!r}")
    try:
        hour, minute = int(value[:2]), int(value[3:])
    except ValueError as exc:
        raise ValueError(f"Invalid time {value!r}") from exc
    if not 0 <= hour < 24 or not 0 <= minute < 60:
        raise ValueError(f"Invalid time {value!r}")
    return hour*60 + minute


@dataclass
class SessionCalendar:
    name: str
    timezone: str
    weekly: dict[str, list[list[str]]]
    rollover: str = "00:00"
    closed_dates: list[str] = field(default_factory=list)
    overrides: dict[str, list[list[str]]] = field(default_factory=dict)
    ambiguous: str = "raise"

    def __post_init__(self):
        if not self.name or self.ambiguous not in ("raise", "earliest", "latest"):
            raise ValueError("A name and valid ambiguous-time policy are required")
        self.zone = ZoneInfo(self.timezone)
        self.roll = minute_of_day(self.rollover)
        self.closed = {date.fromisoformat(d) for d in self.closed_dates}
        self.special = {date.fromisoformat(d): self._intervals(v) for d,v in self.overrides.items()}
        if set(self.weekly) - set(DAYS):
            raise ValueError("Weekly keys must be mon through sun")
        self.schedule = {d: self._intervals(self.weekly.get(d, [])) for d in DAYS}

    @staticmethod
    def _intervals(items):
        out = []
        for pair in items:
            if len(pair) != 2:
                raise ValueError("Each session interval requires a start and end")
            a, b = minute_of_day(pair[0]), minute_of_day(pair[1], end=True)
            if a == b:
                raise ValueError("Equal endpoints are ambiguous; use 00:00–24:00 for a full day")
            out.append((a, b if b > a else b+1440))
        return sorted(out)

    def boundary(self, day, minute):
        naive = datetime.combine(day, time()) + timedelta(minutes=minute)
        candidates = set()
        for fold in (0, 1):
            local = naive.replace(tzinfo=self.zone, fold=fold)
            utc = local.astimezone(UTC)
            if utc.astimezone(self.zone).replace(tzinfo=None) == naive:
                candidates.add(utc)
        if not candidates:
            raise ValueError(f"Nonexistent local boundary {naive} in {self.timezone}")
        if len(candidates) > 1 and self.ambiguous == "raise":
            raise ValueError(f"Ambiguous local boundary {naive} in {self.timezone}")
        return int((max(candidates) if self.ambiguous == "latest" else min(candidates)).timestamp()*1000)

    def trading_day(self, day):
        return self.boundary(day, self.roll), self.boundary(day+timedelta(days=1), self.roll)

    def windows(self, start_ms, end_ms):
        """Open UTC intervals clipped to [start_ms, end_ms). Closed dates clip overnight windows too."""
        if end_ms <= start_ms:
            return []
        first = datetime.fromtimestamp(start_ms/1000, self.zone).date()-timedelta(days=1)
        last = datetime.fromtimestamp((end_ms-1)/1000, self.zone).date()
        raw = []
        day = first
        while day <= last:
            for a,b in self.special.get(day, self.schedule[DAYS[day.weekday()]]):
                x,y = max(start_ms, self.boundary(day,a)), min(end_ms, self.boundary(day,b))
                if x < y:
                    raw.append((x,y))
            day += timedelta(days=1)
        # Closed local dates override even sessions starting the previous day.
        for day in self.closed:
            a,b = self.boundary(day,0), self.boundary(day,1440)
            raw = [(x,y) for l,r in raw for x,y in ((l,min(r,a)),(max(l,b),r)) if x < y]
        merged = []
        for a,b in sorted(raw):
            if merged and a < merged[-1][1]:
                raise ValueError(f"Overlapping session intervals in {self.name}")
            if merged and a == merged[-1][1]:
                merged[-1] = (merged[-1][0], b)
            else:
                merged.append((a,b))
        return merged


    def seconds_until_extended_close(self, now_ms, minimum_hours=24):
        """Time to the next closure lasting at least minimum_hours.

        Return zero outside a session. Return infinity if no qualifying closure
        is found in the next ten days.
        """
        if minimum_hours <= 0:
            raise ValueError("Minimum closure duration must be positive")
        windows = self.windows(now_ms, now_ms + 11*86_400_000)
        if not windows or not (windows[0][0] <= now_ms < windows[0][1]):
            return 0.0
        for (a,b), (c,d) in zip(windows, windows[1:]):
            if c-b >= minimum_hours*3_600_000:
                return (b-now_ms)/1000
        return float("inf")

    def is_open(self, now_ms):
        return bool(self.windows(now_ms, now_ms+1))


def calendar_from_config(value):
    if isinstance(value, SessionCalendar):
        return value
    return SessionCalendar(**value)


def hours_until_extended_close(symbol, now_ms, sessions, minimum_hours=24):
    """Use the configured broker schedule; preserve the legacy cutoff if absent."""
    if symbol in sessions:
        calendar = calendar_from_config(sessions[symbol])
        return calendar.seconds_until_extended_close(now_ms, minimum_hours) / 3600
    from trading_agent.data.mt5 import hours_to_weekend_close
    return hours_to_weekend_close(now_ms / 1000)
