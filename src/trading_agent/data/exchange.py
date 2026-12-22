"""Market-data adapters. Connections are created only when requested."""
from .store import timeframe_ms
from .sync import sync_candles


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


from .yahoo import YahooExchange


def fetch_ohlcv(exchange, symbol, timeframe, since=None, limit=1000, now_ms=None):
    """Fetch completed candles only, using the shared timeframe convention."""
    import time
    now = int(time.time()*1000) if now_ms is None else int(now_ms)
    rows = exchange.fetch_ohlcv(symbol, timeframe, since=since, limit=limit)
    return [r for r in rows if int(r[0])+timeframe_ms(timeframe) <= now]
