"""Lazy MetaTrader 5 terminal adapter. Trading stays in the demo-only broker."""
from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .store import timeframe_ms


class MT5Error(RuntimeError):
    pass


def new_york_close_offset(timestamp):
    """UTC offset of a synthetic New-York-close server clock (UTC+2/+3)."""
    ny = datetime.fromtimestamp(timestamp, ZoneInfo("America/New_York"))
    return 7 * 3600 + int(ny.utcoffset().total_seconds())


def hours_to_weekend_close(timestamp):
    """Conservative UTC cutoff; actual broker sessions can differ."""
    now = datetime.fromtimestamp(timestamp, timezone.utc)
    if now.weekday() == 5 or (now.weekday() == 6 and now.hour < 23):
        return 0.0
    friday = (now + timedelta(days=(4 - now.weekday()) % 7)).replace(hour=20, minute=0, second=0, microsecond=0)
    return max(0.0, (friday - now).total_seconds() / 3600)


class MT5Terminal:
    def __init__(self, api=None, clock=time.time, *, mt5=None, env=None):
        if api is not None and mt5 is not None:
            raise ValueError("Specify only one MT5 API")
        self._api = api if api is not None else mt5
        self._env = os.environ if env is None else env
        self._clock = clock
        self._connected = False
        self._lock = threading.RLock()

    @property
    def api(self):
        if self._api is None:
            try:
                import MetaTrader5
            except ImportError as exc:
                raise MT5Error("Install the mt5 extra on Windows: pip install -e .[mt5]") from exc
            self._api = MetaTrader5
        return self._api

    def connect(self):
        with self._lock:
            if self._connected:
                return
            api = self.api
            path = self._env.get("MT5_TERMINAL_PATH")
            kwargs = {}
            login = self._env.get("MT5_LOGIN")
            if login:
                try:
                    kwargs["login"] = int(login)
                except ValueError as exc:
                    raise MT5Error("MT5_LOGIN must be an integer") from exc
                for key in ("password", "server"):
                    value = self._env.get("MT5_" + key.upper())
                    if value:
                        kwargs[key] = value
            ok = api.initialize(path, **kwargs) if path else api.initialize(**kwargs)
            if not ok:
                raise MT5Error(f"MT5 initialize failed: {api.last_error()}")
            self._connected = True

    def call(self, method, *args, **kwargs):
        with self._lock:
            self.connect()
            result = getattr(self.api, method)(*args, **kwargs)
            if result is None:
                raise MT5Error(f"MT5 {method} failed: {self.api.last_error()}")
            return result

    def account(self):
        return self.call("account_info")

    def symbol(self, symbol):
        try:
            info = self.call("symbol_info", symbol)
        except MT5Error as exc:
            raise MT5Error(f"Unknown symbol {symbol}; check its broker name in Market Watch") from exc
        if not info.visible:
            if not self.call("symbol_select", symbol, True):
                raise MT5Error(f"Could not select {symbol} in Market Watch")
            info = self.call("symbol_info", symbol)
        return info

    def tick(self, symbol):
        self.symbol(symbol)
        tick = self.call("symbol_info_tick", symbol)
        if tick.bid <= 0 or tick.ask <= 0:
            raise MT5Error(f"No valid bid/ask for {symbol}")
        return tick

    def utc_offset(self):
        # MT5's documented API uses UTC. Override only for a verified nonstandard feed.
        try:
            hours = float(self._env.get("MT5_SERVER_UTC_OFFSET_HOURS", "0"))
            if not -14 <= hours <= 14:
                raise ValueError
            return int(hours * 3600)
        except ValueError as exc:
            raise MT5Error("Invalid MT5_SERVER_UTC_OFFSET_HOURS") from exc

    def to_utc_ms(self, timestamp_seconds):
        return int((timestamp_seconds - self.utc_offset()) * 1000)

    def measured_utc_offset(self, symbols):
        for symbol in symbols:
            try:
                tick = self.tick(symbol)
                delta = float(tick.time) - self._clock()
                offset = round(delta / 3600) * 3600
                # Stale quotes cannot reliably establish a clock offset.
                if abs(offset) <= 14 * 3600 and -120 <= delta - offset <= 10:
                    return offset
            except MT5Error:
                continue
        return None


_shared = MT5Terminal()


def shared_terminal():
    return _shared


class MT5Exchange:
    def __init__(self, terminal=None, clock=None):
        self.terminal = terminal or shared_terminal()
        self._clock = clock or self.terminal._clock

    def parse_timeframe(self, timeframe):
        return timeframe_ms(timeframe) // 1000

    def fetch_ohlcv(self, symbol, timeframe="1m", since=None, limit=1000):
        self.terminal.symbol(symbol)
        api = self.terminal.api
        count, unit = int(timeframe[:-1]), timeframe[-1]
        key = "TIMEFRAME_" + unit.upper() + str(count)
        if not hasattr(api, key):
            raise ValueError(f"MT5 timeframe not supported: {timeframe}")
        if limit < 1:
            raise ValueError("limit must be positive")
        offset = self.terminal.utc_offset()
        now = self._clock()
        step = self.parse_timeframe(timeframe)
        start = since / 1000 if since is not None else now - (limit * step * 3 + 604800)
        end = min(now, start + limit * step * 3 + 604800)
        if start > end:
            return []
        rates = self.terminal.call("copy_rates_range", symbol, getattr(api, key),
                                   datetime.fromtimestamp(start + offset, timezone.utc),
                                   datetime.fromtimestamp(end + offset, timezone.utc))
        return [[self.terminal.to_utc_ms(r["time"]), float(r["open"]), float(r["high"]),
                 float(r["low"]), float(r["close"]), float(r["tick_volume"])]
                for r in rates[:limit]]

    def fetch_ticker(self, symbol):
        tick = self.terminal.tick(symbol)
        return {"bid": float(tick.bid), "ask": float(tick.ask), "last": (tick.bid + tick.ask) / 2}

    def is_market_open(self, symbol):
        try:
            info = self.terminal.symbol(symbol)
            if info.trade_mode != self.terminal.api.SYMBOL_TRADE_MODE_FULL:
                return False
            tick = self.terminal.tick(symbol)
            age = self._clock() - self.terminal.to_utc_ms(tick.time) / 1000
            return -10 <= age <= 180
        except MT5Error:
            return False
