import argparse
import json
import os

from .data import import_frame, read_csv


def main():
    parser = argparse.ArgumentParser(description="Historical replay tools")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="Import a headerless M1 CSV")
    imp.add_argument("csv")
    imp.add_argument("--symbol", required=True)
    imp.add_argument("--timezone", required=True, help="Source timezone, e.g. UTC")
    imp.add_argument("--duplicates", choices=["error", "first", "last"], default="error")
    imp.add_argument("--db", default=os.getenv("REPLAY_DB", "data/replay.sqlite"))
    serve = sub.add_parser("serve", help="Start the local replay API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "import":
        frame, report = read_csv(args.csv, args.timezone, args.duplicates)
        import_frame(args.db, args.symbol, frame)
        print(json.dumps(report))
    else:
        import uvicorn
        uvicorn.run("trading_agent.replay.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
