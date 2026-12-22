"""Import headerless YYYYMMDD HHMMSS;O;H;L;C;V files for offline backtests."""
import argparse
import math
from pathlib import Path

import pandas as pd

from trading_agent.data.store import CandleStore, COLUMNS, timeframe_ms


def read_candles(path, timezone, duplicates="error"):
    raw = pd.read_csv(path, sep=";", header=None, dtype=str, encoding="utf-8-sig")
    if raw.shape[1] != 6:
        raise ValueError(f"Expected 6 semicolon-separated columns, got {raw.shape[1]}")
    times = pd.to_datetime(raw.iloc[:, 0], format="%Y%m%d %H%M%S", errors="raise")
    index = pd.DatetimeIndex(times).tz_localize(timezone, ambiguous="raise", nonexistent="raise").tz_convert("UTC")
    if (index.second != 0).any() or (index.microsecond != 0).any():
        raise ValueError("M1 timestamps must be minute-aligned")
    frame = raw.iloc[:, 1:].apply(pd.to_numeric, errors="raise")
    frame.columns = COLUMNS
    frame.index = index
    frame.index.name = "timestamp"
    if not all(math.isfinite(float(v)) for v in frame.to_numpy().ravel()):
        raise ValueError("Non-finite price or volume")
    bad = ((frame.high < frame[["open", "close", "low"]].max(axis=1)) |
           (frame.low > frame[["open", "close", "high"]].min(axis=1)) |
           (frame[["open", "high", "low", "close"]].min(axis=1) <= 0) | (frame.volume < 0))
    if bad.any():
        raise ValueError(f"{int(bad.sum())} invalid OHLCV rows")
    duplicate_count = int(frame.index.duplicated().sum())
    reversed_count = int((frame.index.to_series().diff() < pd.Timedelta(0)).sum())
    if duplicate_count and duplicates == "error":
        raise ValueError(f"{duplicate_count} duplicate timestamps; choose --duplicates first or last after reviewing them")
    frame = frame[~frame.index.duplicated(keep=duplicates if duplicates != "error" else "first")].sort_index()
    gaps = int((frame.index.to_series().diff() > pd.Timedelta(minutes=1)).sum())
    return frame, {"duplicates_removed": duplicate_count, "backward_steps": reversed_count, "gap_intervals": gaps}


def aggregate(frame, timeframe):
    minutes, remainder = divmod(timeframe_ms(timeframe), 60000)
    if remainder or minutes < 1:
        raise ValueError("Timeframe must be a whole number of minutes")
    if minutes == 1:
        return frame
    # UTC epoch-aligned bars. Count unique minute rows to exclude incomplete bins.
    rule = f"{minutes}min"
    resampler = frame.resample(rule, origin="epoch", label="left", closed="left")
    result = resampler.agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    counts = resampler["close"].count()
    return result.loc[counts == minutes].dropna()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("csv")
    p.add_argument("--timezone", required=True, help="Source timezone, e.g. UTC; verify with data provider")
    p.add_argument("--duplicates", choices=["error", "first", "last"], default="error")
    p.add_argument("--symbol", default="EURUSD")
    p.add_argument("--db", default="data/market-csv.sqlite")
    p.add_argument("--timeframes", nargs="+", default=["1m"])
    args = p.parse_args()
    frame, report = read_candles(args.csv, args.timezone, args.duplicates)
    if frame.empty:
        raise ValueError("No candles")
    frames = {tf: aggregate(frame, tf) for tf in dict.fromkeys(["1m", *args.timeframes])}
    print(report)
    print(f"UTC range: {frame.index[0]} to {frame.index[-1]}")
    if Path(args.db).exists():
        raise FileExistsError(f"Database already exists: {args.db}. Choose a new --db path.")
    store = CandleStore(args.db)
    try:
        for tf, bars in frames.items():
            store.save("csv", args.symbol, tf, bars)
            print(f"{tf}: {len(bars)} complete candles")
    finally:
        store.close()


if __name__ == "__main__":
    main()
