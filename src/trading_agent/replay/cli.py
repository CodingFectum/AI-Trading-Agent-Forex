import argparse
import json
import os

from .data import audit_frame, import_frame, load_frame, read_csv


def main():
    parser = argparse.ArgumentParser(description="Historical replay tools")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="Import a headerless M1 CSV")
    imp.add_argument("csv")
    imp.add_argument("--symbol", required=True)
    imp.add_argument("--timezone", required=True, help="Source timezone, e.g. UTC")
    imp.add_argument("--duplicates", choices=["error", "first", "last"], default="error")
    imp.add_argument("--overlap", choices=["error", "first", "last"], default="error",
                     help="Policy for conflicting candles already in the database")
    imp.add_argument("--db", default=os.getenv("REPLAY_DB", "data/replay.sqlite"))
    audit = sub.add_parser("audit", help="Report stored M1 integrity and complete UTC bars")
    audit.add_argument("--symbol", required=True)
    audit.add_argument("--db", default=os.getenv("REPLAY_DB", "data/replay.sqlite"))
    serve = sub.add_parser("serve", help="Start the local replay API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "import":
        frame, report = read_csv(args.csv, args.timezone, args.duplicates)
        report["storage"] = import_frame(args.db, args.symbol, frame, args.overlap)
        print(json.dumps(report))
    elif args.command == "audit":
        print(json.dumps(audit_frame(load_frame(args.db, args.symbol.upper())), indent=2))
    else:
        import uvicorn
        uvicorn.run("trading_agent.replay.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
