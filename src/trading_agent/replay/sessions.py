"""Session-aware replay aggregation. Broker calendars are shared with MT5."""
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from trading_agent.data.sessions import SessionCalendar, calendar_from_config, MINUTE

DURATIONS = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "4h": 240, "1d": 1440}

def close_times(bars, timeframe):
    """UTC epoch milliseconds at which each bar becomes available."""
    if "close_ms" in bars:
        return bars["close_ms"].to_numpy(dtype="int64")
    return bars.index.as_unit("ms").asi8 + DURATIONS[timeframe]*MINUTE


def scheduled_minutes(frame, calendar):
    """Return observed M1 rows inside the configured schedule, without filling gaps."""
    from .data import validate_frame
    validate_frame(frame)
    ts = frame.index.as_unit("ms").asi8
    windows = calendar.windows(int(ts[0]), int(ts[-1])+MINUTE)
    if not windows:
        return frame.iloc[:0].copy()
    starts, ends = np.array(windows, dtype="int64").T
    pos = np.searchsorted(starts, ts, side="right")-1
    return frame.loc[(pos >= 0) & (ts < ends[np.maximum(pos, 0)])].copy()


def audit_session(frame, calendar):
    from .data import validate_frame
    validate_frame(frame)
    ts = frame.index.as_unit("ms").asi8
    windows = calendar.windows(int(ts[0]), int(ts[-1])+MINUTE)
    expected = sum((b-a)//MINUTE for a,b in windows)
    observed = len(scheduled_minutes(frame, calendar))
    return dict(calendar=calendar.name, timezone=calendar.timezone,
                expected_minutes=expected, observed_scheduled_minutes=observed,
                missing_scheduled_minutes=expected-observed, outside_session_rows=len(frame)-observed,
                complete_bars={tf:len(aggregate_session(frame, tf, calendar)) for tf in DURATIONS})


def aggregate_session(frame, timeframe, calendar):
    """Build only complete scheduled bars. Intraday bins are UTC aligned and
    cannot straddle a closure. Daily bars use the local rollover and include
    only scheduled minutes, with a variable UTC duration across DST.
    """
    from .data import validate_frame, aggregate
    validate_frame(frame)
    if timeframe not in DURATIONS:
        raise ValueError("Unsupported timeframe")
    start = int(frame.index[0].value//1_000_000)
    end = int(frame.index[-1].value//1_000_000) + MINUTE
    # Expand to full local trading days so partial dataset edges cannot look complete.
    first = datetime.fromtimestamp(start/1000, calendar.zone).date()-timedelta(days=2)
    last = datetime.fromtimestamp(end/1000, calendar.zone).date()+timedelta(days=1)
    windows = calendar.windows(calendar.boundary(first,0), calendar.boundary(last,1440))
    starts = np.array([a for a,b in windows], dtype="int64")
    ends = np.array([b for a,b in windows], dtype="int64")
    cols = ["open","high","low","close","volume"]
    if timeframe != "1d":
        bars = aggregate(frame, timeframe)
        ts = bars.index.as_unit("ms").asi8
        close = ts + DURATIONS[timeframe]*MINUTE
        if len(starts):
            pos = np.searchsorted(starts, ts, side="right")-1
            valid = (pos >= 0) & (close <= ends[np.maximum(pos,0)])
        else:
            valid = np.zeros(len(ts), dtype=bool)
        bars = bars.loc[valid].copy()
        bars["close_ms"] = close[valid]
        return bars
    rows, stamps = [], []
    ts = frame.index.as_unit("ms").asi8
    day = first
    while day < last:
        a,b = calendar.trading_day(day)
        if a < end and b > start:
            intervals = [(max(a,x),min(b,y)) for x,y in windows if x < b and y > a]
            expected = sum((y-x)//MINUTE for x,y in intervals)
            chunks = [frame.iloc[np.searchsorted(ts,x):np.searchsorted(ts,y)] for x,y in intervals]
            if expected and sum(map(len,chunks)) == expected:
                joined = pd.concat(chunks)
                stamps.append(pd.Timestamp(a, unit="ms", tz="UTC"))
                rows.append([joined.open.iloc[0], joined.high.max(), joined.low.min(),
                             joined.close.iloc[-1], joined.volume.sum(), b])
        day += timedelta(days=1)
    return pd.DataFrame(rows, index=pd.DatetimeIndex(stamps, tz="UTC"), columns=[*cols,"close_ms"])


