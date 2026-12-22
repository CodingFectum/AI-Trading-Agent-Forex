"""UTC candle storage for historical and synchronized market data."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pandas as pd

COLUMNS = ["open", "high", "low", "close", "volume"]


def timeframe_ms(timeframe: str) -> int:
    match = re.fullmatch(r"([1-9][0-9]*)([mhdw])", timeframe)
    if not match:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    return int(match[1]) * {"m": 60000, "h": 3600000, "d": 86400000, "w": 604800000}[match[2]]


def _bound_ms(value):
    stamp = pd.Timestamp(value)
    stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    return stamp.value // 1_000_000


def to_ms(value):
    """Convert a datetime-like value to UTC milliseconds (naive values are UTC)."""
    if isinstance(value, (int, float)):
        return int(value)
    return int(_bound_ms(value))


class CandleStore:
    def __init__(self, path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute("""CREATE TABLE IF NOT EXISTS candles (
            exchange TEXT NOT NULL, symbol TEXT NOT NULL, timeframe TEXT NOT NULL,
            ts INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
            low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL,
            PRIMARY KEY(exchange,symbol,timeframe,ts))""")
        self.db.commit()

    def save(self, exchange, symbol, timeframe, frame):
        timeframe_ms(timeframe)
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.tz is None:
            raise ValueError("Candle index must be timezone-aware")
        rows = ((exchange, symbol, timeframe, int(t.value // 1_000_000),
                 *(float(row[c]) for c in COLUMNS))
                for t, row in frame.iterrows())
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO candles VALUES (?,?,?,?,?,?,?,?,?)", rows)
        return len(frame)

    def upsert(self, exchange, symbol, timeframe, rows):
        """Accept the legacy OHLCV row format [timestamp_ms, open, high, low, close, volume]."""
        timeframe_ms(timeframe)
        rows = list(rows)
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO candles VALUES (?,?,?,?,?,?,?,?,?)",
                ((exchange, symbol, timeframe, int(r[0]), *map(float, r[1:6])) for r in rows))
        return len(rows)

    def load(self, exchange, symbol, timeframe, start=None, end=None):
        query = "SELECT ts,open,high,low,close,volume FROM candles WHERE exchange=? AND symbol=? AND timeframe=?"
        args = [exchange, symbol, timeframe]
        if start is not None:
            query += " AND ts>=?"
            args.append(to_ms(start))
        if end is not None:
            query += " AND ts<?"
            args.append(to_ms(end))
        frame = pd.read_sql_query(query + " ORDER BY ts", self.db, params=args)
        frame.index = pd.to_datetime(frame.pop("ts"), unit="ms", utc=True)
        frame.index.name = "timestamp"
        return frame[COLUMNS].astype(float)

    def last_ts(self, exchange, symbol, timeframe):
        return self.db.execute("SELECT MAX(ts) FROM candles WHERE exchange=? AND symbol=? AND timeframe=?",
                               (exchange, symbol, timeframe)).fetchone()[0]

    def close(self):
        self.db.close()
