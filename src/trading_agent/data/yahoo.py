"""Lazy Yahoo Finance adapter with UTC trading-date daily candles."""
import time
import pandas as pd
from .store import timeframe_ms


class YahooExchange:
    def __init__(self, yfinance=None):
        self._yf = yfinance
        self._quotes = {}

    @property
    def yf(self):
        if self._yf is None:
            import yfinance
            self._yf = yfinance
        return self._yf

    def parse_timeframe(self, timeframe):
        return timeframe_ms(timeframe) // 1000

    def fetch_ohlcv(self, symbol, timeframe="1d", since=None, limit=1000):
        if timeframe not in ("1d", "1h", "30m", "15m", "5m", "1m"):
            raise ValueError("Unsupported Yahoo interval")
        start = pd.to_datetime(since, unit="ms", utc=True).date().isoformat() if since is not None else None
        data = self.yf.Ticker(symbol).history(start=start, interval=timeframe, auto_adjust=True)
        rows = []
        for stamp, row in data.iterrows():
            if timeframe == "1d":
                stamp = pd.Timestamp(stamp.date(), tz="UTC")
            elif stamp.tzinfo is None:
                stamp = stamp.tz_localize("UTC")
            ts = int(stamp.value // 1_000_000)
            if since is None or ts >= since:
                rows.append([ts, *(float(row[k]) for k in ("Open","High","Low","Close","Volume"))])
        return rows[:limit]

    def _quote(self, symbol):
        now = time.monotonic()
        if symbol not in self._quotes or now - self._quotes[symbol][0] > 15:
            ticker = self.yf.Ticker(symbol)
            data = ticker.history(period="1d", interval="1m")
            last = float(data.Close.iloc[-1]) if not data.empty else float(ticker.fast_info["last_price"])
            opened = False
            if not data.empty:
                stamp = pd.Timestamp(data.index[-1])
                if stamp.tzinfo is None: stamp = stamp.tz_localize("UTC")
                opened = 0 <= (pd.Timestamp.now(tz="UTC")-stamp).total_seconds() <= 600
            self._quotes[symbol] = now, last, opened
        return self._quotes[symbol][1:]

    def fetch_ticker(self, symbol):
        return {"last": self._quote(symbol)[0]}

    def is_market_open(self, symbol):
        return self._quote(symbol)[1]

    def currency(self, symbol):
        return self.yf.Ticker(symbol).fast_info["currency"]
