import argparse
import hashlib
from pathlib import Path
import json
import os

from .data import audit_frame, import_frame, import_history, load_frame, read_csv


def main():
    from trading_agent.config import load_dotenv
    load_dotenv(Path(".env"))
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
    audit.add_argument("--sessions", help="JSON file mapping symbols to broker session configurations")
    audit.add_argument("--db", default=os.getenv("REPLAY_DB", "data/replay.sqlite"))
    serve = sub.add_parser("serve", help="Start the local replay API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "import":
        frame, report = read_csv(args.csv, args.timezone, args.duplicates)
        digest = hashlib.sha256()
        with open(args.csv, "rb") as source:
            for chunk in iter(lambda: source.read(1024*1024), b""):
                digest.update(chunk)
        report["storage"] = import_frame(args.db, args.symbol, frame, args.overlap,
            provenance=dict(filename=Path(args.csv).name, sha256=digest.hexdigest(),
                            source_timezone=args.timezone, duplicate_policy=args.duplicates,
                            format="semicolon-m1"))
        print(json.dumps(report))
    elif args.command == "audit":
        frame = load_frame(args.db, args.symbol.upper())
        if args.sessions:
            from .sessions import audit_session, calendar_from_config
            with open(args.sessions, encoding="utf-8") as f:
                config = json.load(f)
            report = audit_session(frame, calendar_from_config(config[args.symbol.upper()]))
        else:
            report = audit_frame(frame)
        report["import_history"] = import_history(args.db, args.symbol)
        print(json.dumps(report, indent=2))
    else:
        import uvicorn
        uvicorn.run("trading_agent.replay.api:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()
