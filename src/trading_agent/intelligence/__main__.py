"""Inspect a causal intelligence snapshot from the existing replay database."""
import argparse
import json
import os
from pathlib import Path

import pandas as pd

from trading_agent.replay.data import load_frame
from . import MarketIntelligence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.getenv("REPLAY_DB", "data/replay.sqlite"))
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--as-of", required=True, help="ISO 8601 timestamp with timezone")
    parser.add_argument("--calendars", help="JSON mapping symbol to broker calendar")
    parser.add_argument("--sessions", help="JSON mapping session name to calendar")
    parser.add_argument("--history", action="store_true", help="Include evidence revisions")
    args = parser.parse_args(argv)
    stamp = pd.Timestamp(args.as_of)
    if stamp.tzinfo is None:
        parser.error("--as-of must include a timezone")
    if not Path(args.db).is_file():
        parser.error("Replay database does not exist")
    symbol = args.symbol.strip().upper()
    at = int(stamp.value // 1_000_000)
    calendars = json.loads(Path(args.calendars).read_text(encoding="utf-8")) if args.calendars else {}
    sessions = json.loads(Path(args.sessions).read_text(encoding="utf-8")) if args.sessions else {}
    if args.calendars and symbol not in calendars:
        parser.error("No broker calendar for selected symbol")
    bars = load_frame(args.db, symbol, end=at)
    if bars.empty:
        parser.error("No stored candles before cutoff for symbol")
    engine = MarketIntelligence(calendar=calendars.get(symbol), sessions=sessions)
    print(json.dumps(engine.from_m1(symbol, bars, as_of=at, include_history=args.history),
                     allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
