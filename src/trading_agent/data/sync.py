"""Incremental synchronization of completed OHLCV bars."""
import time

import numpy as np
import pandas as pd

from .store import COLUMNS, timeframe_ms


def sync_candles(store, exchange_id, symbol, timeframe, since, exchange, now_ms=None):
    step = timeframe_ms(timeframe)
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    last = store.last_ts(exchange_id, symbol, timeframe)
    refresh = exchange_id == "yahoo"
    if last is None or refresh:
        start = pd.Timestamp(since)
        start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
        cursor = int(start.value // 1_000_000)
    else:
        cursor = last + step
    added = 0
    while cursor + step <= now:
        rows = exchange.fetch_ohlcv(symbol, timeframe, since=cursor, limit=1000)
        if not rows:
            break
        frame = pd.DataFrame(rows, columns=["ts", *COLUMNS])
        frame = frame.drop_duplicates("ts").sort_values("ts")
        frame = frame[(frame.ts >= cursor) & (frame.ts + step <= now)]
        if frame.empty:
            break
        numeric = frame[COLUMNS].apply(pd.to_numeric, errors="raise")
        if not np.isfinite(numeric.to_numpy(dtype=float)).all() or (numeric.volume < 0).any() or not (numeric.high >= numeric[["open", "low", "close"]].max(axis=1)).all() or not (numeric.low <= numeric[["open", "high", "close"]].min(axis=1)).all():
            raise ValueError(f"Invalid OHLCV from {exchange_id} for {symbol}")
        numeric.index = pd.to_datetime(frame.ts.to_numpy(), unit="ms", utc=True)
        store.save(exchange_id, symbol, timeframe, numeric)
        # Adjusted stock history can change after splits or dividends.
        # Count only newly inserted candles when refreshing existing history.
        added += len(numeric) if last is None else int((frame.ts > last).sum())
        next_cursor = int(frame.ts.max()) + step
        if next_cursor <= cursor:
            raise RuntimeError("Candle feed did not advance")
        cursor = next_cursor
    return added
