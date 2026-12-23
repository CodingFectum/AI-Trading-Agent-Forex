"""Export read-only MT5 symbol specifications for the local research form."""
import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("symbols", nargs="+", help="Exact MT5 FX symbols")
    parser.add_argument("--output", default="broker-profile.json")
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        parser.error("Output already exists; choose a different --output path")
    import MetaTrader5 as mt5
    if not mt5.initialize():
        raise SystemExit(f"MT5 initialization failed: {mt5.last_error()}")
    try:
        account = mt5.account_info()
        if account is None:
            raise SystemExit("MT5 account information unavailable")
        if account.currency != "USD":
            raise SystemExit("The simple research form currently requires a USD account profile")
        instruments, observed = {}, {}
        for symbol in args.symbols:
            if len(symbol) != 6 or not symbol.isalpha() or symbol != symbol.upper():
                raise SystemExit(f"Simple Research requires six-letter FX symbols: {symbol}")
            if not mt5.symbol_select(symbol, True):
                raise SystemExit(f"Cannot select {symbol}: {mt5.last_error()}")
            s = mt5.symbol_info(symbol)
            if s is None or s.currency_base != symbol[:3] or s.currency_profit != symbol[3:]:
                raise SystemExit(f"Missing or incompatible FX specification: {symbol}")
            instruments[symbol] = {
                "tick_size": s.trade_tick_size, "contract_size": s.trade_contract_size,
                "min_volume": s.volume_min, "max_volume": s.volume_max, "volume_step": s.volume_step,
                "leverage": account.leverage, "spread": s.spread * s.point,
                "commission_per_lot": None, "long_swap_per_lot": None, "short_swap_per_lot": None,
            }
            observed[symbol] = {"tick_value": s.trade_tick_value, "spread_points": s.spread,
                "point": s.point, "swap_mode": s.swap_mode, "swap_long": s.swap_long,
                "swap_short": s.swap_short}
        profile = {"instruments": instruments,
                   "session": {"timezone": "", "open": "", "close": "", "closed_dates": ""},
                   "mt5_observed": {"server": account.server, "currency": account.currency,
                                    "symbols": observed}}
        with output.open("x", encoding="utf-8") as f:
            json.dump(profile, f, indent=2)
            f.write("\n")
        print(f"Saved {output}. Complete commission, swap costs and session fields before use.")
    finally:
        mt5.shutdown()


if __name__ == "__main__":
    main()
