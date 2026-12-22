"""UTC minute data and replay persistence."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]
TIMEFRAMES = ("1m", "5m", "15m", "30m", "1h", "4h", "1d")


@contextmanager
def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS replay_candles (
      symbol TEXT NOT NULL, ts INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
      low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL, PRIMARY KEY(symbol,ts));
    CREATE TABLE IF NOT EXISTS replay_runs (
      id TEXT PRIMARY KEY, config TEXT NOT NULL, status TEXT NOT NULL, summary TEXT);
    CREATE TABLE IF NOT EXISTS replay_events (
      run_id TEXT NOT NULL, seq INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
      PRIMARY KEY(run_id,seq));
    CREATE INDEX IF NOT EXISTS replay_events_kind ON replay_events(run_id,kind,seq);
    """)
    try:
        with db:
            yield db
    finally:
        db.close()


def read_csv(path, timezone, duplicates="error"):
    """Dukascopy-style YYYYMMDD HHMMSS;open;high;low;close;volume."""
    raw = pd.read_csv(path, sep=";", header=None, dtype=str, encoding="utf-8-sig")
    if raw.shape[1] != 6:
        raise ValueError("Expected six semicolon-separated columns")
    idx = pd.DatetimeIndex(pd.to_datetime(raw.iloc[:, 0], format="%Y%m%d %H%M%S"))
    idx = idx.tz_localize(timezone, ambiguous="raise", nonexistent="raise").tz_convert("UTC")
    if (idx != idx.floor("min")).any():
        raise ValueError("M1 timestamps must be minute aligned")
    frame = raw.iloc[:, 1:].apply(pd.to_numeric, errors="raise")
    frame.columns = COLUMNS
    frame.index = idx
    if frame.empty or not np.isfinite(frame.to_numpy()).all():
        raise ValueError("Empty data or non-finite values")
    bad = ((frame.high < frame[["open", "close", "low"]].max(axis=1)) |
           (frame.low > frame[["open", "close", "high"]].min(axis=1)) |
           (frame[["open", "high", "low", "close"]].min(axis=1) <= 0) | (frame.volume < 0))
    if bad.any():
        raise ValueError(f"{int(bad.sum())} invalid OHLCV rows")
    count = int(idx.duplicated().sum())
    if count and duplicates == "error":
        raise ValueError(f"{count} duplicate timestamps")
    if duplicates not in ("error", "first", "last"):
        raise ValueError("Invalid duplicate policy")
    frame = frame[~idx.duplicated(keep="first" if duplicates == "error" else duplicates)].sort_index()
    return frame, {"rows": len(frame), "duplicates": count,
                   "gaps": int((frame.index.to_series().diff() > pd.Timedelta(minutes=1)).sum())}


def import_frame(path, symbol, frame):
    # Explicit upsert supports importing multiple monthly files for the same symbol.
    symbol = symbol.upper().strip()
    if not symbol or not symbol.replace(".", "").replace("_", "").isalnum():
        raise ValueError("Invalid symbol")
    rows = ((symbol, int(t.value // 1_000_000), *map(float, row))
            for t, row in zip(frame.index, frame[COLUMNS].itertuples(index=False, name=None)))
    with connect(path) as db:
        db.executemany("INSERT OR REPLACE INTO replay_candles VALUES (?,?,?,?,?,?,?)", rows)


def datasets(path):
    with connect(path) as db:
        rows = db.execute("SELECT symbol,MIN(ts),MAX(ts),COUNT(*) FROM replay_candles GROUP BY symbol ORDER BY symbol").fetchall()
    return [dict(symbol=s, start=a, end=b, candles=n) for s, a, b, n in rows]


def load_frame(path, symbol, start=None, end=None):
    query = "SELECT ts,open,high,low,close,volume FROM replay_candles WHERE symbol=?"
    args = [symbol]
    if start is not None:
        query += " AND ts>=?"
        args.append(start)
    if end is not None:
        query += " AND ts<?"
        args.append(end)
    with connect(path) as db:
        rows = db.execute(query + " ORDER BY ts", args).fetchall()
    frame = pd.DataFrame(rows, columns=["ts", *COLUMNS])
    frame.index = pd.to_datetime(frame.pop("ts"), unit="ms", utc=True)
    return frame


def aggregate(frame, timeframe):
    if timeframe not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    if timeframe == "1m":
        return frame.copy()
    minutes = int(timeframe[:-1]) * {"m": 1, "h": 60, "d": 1440}[timeframe[-1]]
    r = frame.resample(f"{minutes}min", origin="epoch", closed="left", label="left")
    bars = r.agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
    # Unique, minute-aligned input ensures a full bin when the count matches.
    return bars.loc[r["close"].count() == minutes].dropna()


def closed_at(bars, timeframe, clock_ms, limit=6000):
    minutes = int(timeframe[:-1]) * {"m": 1, "h": 60, "d": 1440}[timeframe[-1]]
    cutoff = pd.Timestamp(clock_ms - minutes * 60000, unit="ms", tz="UTC")
    end = bars.index.searchsorted(cutoff, side="right")
    return bars.iloc[max(0, end-limit):end]
