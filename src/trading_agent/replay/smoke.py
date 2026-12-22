"""Read-only environment smoke check. Never places or modifies orders."""
import argparse
import json
import platform
import subprocess
import sys

from trading_agent.agent.margin import MarginDecision
from .ollama import OllamaStructuredClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--mt5", action="store_true")
    parser.add_argument("--symbol", default="EURUSD")
    args = parser.parse_args()
    if args.timeout <= 0 or not 0 <= args.retries <= 2:
        parser.error("timeout must be positive and retries must be 0–2")
    report = dict(platform=platform.platform(), python=platform.python_version(),
                  model=args.model, timeout_seconds=args.timeout, retries=args.retries)
    failed = False
    try:
        version = subprocess.run(["ollama", "--version"], capture_output=True, text=True, timeout=10)
        report["ollama_version"] = (version.stdout + version.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        report["ollama_version"] = type(exc).__name__
    events = []
    client = OllamaStructuredClient(args.model, timeout=args.timeout, retries=args.retries,
                                    base_url=args.url, emit=lambda kind, data: events.append(data))
    client.with_structured_output(MarginDecision)
    try:
        result = client.invoke([("system", "Return a valid structured response with action hold. This is a connectivity check."),
                                ("human", "No market data or trade is provided. Hold.")])
        report["ollama"] = dict(status="PASS", action=result.action, events=events)
        if result.action != "hold":
            report["ollama"]["status"] = "FAIL"
            failed = True
    except Exception as exc:
        report["ollama"] = dict(status="FAIL", error=f"{type(exc).__name__}: {exc}", events=events)
        failed = True
    if args.mt5:
        if sys.platform != "win32":
            report["mt5"] = dict(status="BLOCKED", reason="Windows required")
            failed = True
        else:
            mt5 = None
            try:
                import MetaTrader5 as mt5
                if not mt5.initialize():
                    raise RuntimeError(str(mt5.last_error()))
                terminal, account = mt5.terminal_info(), mt5.account_info()
                if not terminal or not terminal.connected or not account:
                    raise RuntimeError("Terminal or account unavailable")
                if account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
                    raise RuntimeError("A demo account is required")
                tick = mt5.symbol_info_tick(args.symbol)
                if not tick or tick.bid <= 0 or tick.ask < tick.bid:
                    raise RuntimeError("No valid symbol quote")
                report["mt5"] = dict(status="PASS", terminal_version=mt5.version(),
                                     demo=True, symbol=args.symbol, tick_time=tick.time,
                                     algo_trading_allowed=terminal.trade_allowed,
                                     account_trade_allowed=account.trade_allowed)
            except Exception as exc:
                report["mt5"] = dict(status="FAIL", error=f"{type(exc).__name__}: {exc}")
                failed = True
            finally:
                if mt5 is not None:
                    mt5.shutdown()
    print(json.dumps(report, indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
