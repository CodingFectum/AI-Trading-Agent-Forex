"""Content-addressed UTC M1 research datasets. No gap filling."""
import hashlib
import json
import math

import pandas as pd

from trading_agent.replay.data import COLUMNS, validate_frame, audit_frame


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def prepare_dataset(frames, provenance):
    if not frames or not isinstance(provenance, dict) or not provenance.get("source"):
        raise ValueError("Frames and source provenance are required")
    if provenance.get("price_basis") not in ("bid", "ask", "mid", "unknown"):
        raise ValueError("Declare price_basis as bid, ask, mid or unknown")
    rows, quality = {}, {}
    for symbol, frame in sorted(frames.items()):
        if not symbol or not isinstance(symbol, str):
            raise ValueError("Invalid symbol")
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
            raise ValueError("Timezone-aware timestamps required")
        frame = frame.copy()
        frame.index = frame.index.tz_convert("UTC")
        validate_frame(frame)
        stamps = frame.index.as_unit("ms").asi8
        values = frame[COLUMNS].to_numpy(dtype=float)
        rows[symbol] = [[int(t), *map(float, v)] for t, v in zip(stamps, values)]
        quality[symbol] = {
            "rows": len(frame), "start": int(stamps[0]), "end_exclusive": int(stamps[-1])+60000,
            "gap_count": int((frame.index.to_series().diff() > pd.Timedelta(minutes=1)).sum()),
            "missing_minutes": int(((frame.index.to_series().diff().dropna()/pd.Timedelta(minutes=1))-1).sum()),
            "gaps_may_include_scheduled_closures": True,
        }
    body = {"schema": 1, "timeframe": "1m", "provenance": provenance, "quality": quality, "rows": rows}
    return fingerprint(body), body


def restore_frames(body):
    frames = {}
    for symbol, rows in body["rows"].items():
        df = pd.DataFrame(rows, columns=["ts", *COLUMNS])
        df.index = pd.to_datetime(df.pop("ts"), unit="ms", utc=True)
        df.index.name = None
        frames[symbol] = df[COLUMNS].astype(float)
        validate_frame(frames[symbol])
    return frames


def validate_overlap(left, right):
    """Compare overlapping versions explicitly; never merge conflicting prices."""
    conflicts = {}
    for s in sorted(set(left) & set(right)):
        a, b = left[s], right[s]
        common = a.index.intersection(b.index)
        if len(common):
            different = (a.loc[common, COLUMNS].to_numpy() != b.loc[common, COLUMNS].to_numpy()).any(axis=1)
            if different.any():
                conflicts[s] = int(different.sum())
    return conflicts
