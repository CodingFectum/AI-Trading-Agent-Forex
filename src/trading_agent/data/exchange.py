"""Market-data adapters. Connections are created only when requested."""
from .store import timeframe_ms


def is_continuous(exchange_id):
    return exchange_id not in ("mt5", "yahoo", "csv")


def market_label(exchange_id):
    return {"mt5": "MetaTrader 5", "yahoo": "Yahoo Finance", "csv": "CSV"}.get(exchange_id, exchange_id)


def make_exchange(exchange_id):
    if exchange_id == "mt5":
        from .mt5 import MT5Exchange
        return MT5Exchange()
    if exchange_id == "yahoo":
        return YahooExchange()
    if exchange_id == "csv":
        raise RuntimeError("CSV is offline. Use backtest with imported candles.")
    import ccxt
    if exchange_id not in ccxt.exchanges:
        raise ValueError(f"Unknown exchange: {exchange_id}")
    return getattr(ccxt, exchange_id)({"enableRateLimit": True})


class YahooExchange:
    def parse_timeframe(self, timeframe):
        return timeframe_ms(timeframe) // 1000

    def fetch_ohlcv(self, symbol, timeframe="1d", since=None, limit=1000):
        import yfinance as yf
        import pandas as pd
        if timeframe not in ("1d", "1h", "30m", "15m", "5m", "1m"):
            raise ValueError("Unsupported Yahoo interval")
        start = pd.to_datetime(since, unit="ms", utc=True) if since is not None else None
        data = yf.Ticker(symbol).history(start=start, interval=timeframe, auto_adjust=True)
        if data.empty:
            return []
        return [[int(t.timestamp() * 1000), float(r.Open), float(r.High), float(r.Low),
                 float(r.Close), float(r.Volume)] for t, r in data.head(limit).iterrows()]

    def fetch_ticker(self, symbol):
        import yfinance as yf
        return {"last": float(yf.Ticker(symbol).fast_info["last_price"])}

    def currency(self, symbol):
        import yfinance as yf
        return yf.Ticker(symbol).fast_info["currency"]

    def is_market_open(self, symbol):
        # Yahoo daily data does not provide authoritative session status.
        return False
