import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from trading_agent.data import CandleStore, sync_candles
from trading_agent.data.mt5 import MT5Exchange, MT5Terminal, hours_to_weekend_close


class Feed:
    def fetch_ohlcv(self, symbol, timeframe, since, limit):
        rows = [[i * 60000, 1, 2, 1, 2, 0] for i in range(4)]
        return [r for r in rows if r[0] >= since][:limit]


class FakeMT5:
    TIMEFRAME_M1 = 1
    TIMEFRAME_H1 = 2
    SYMBOL_TRADE_MODE_FULL = 4

    def initialize(self, *args, **kwargs):
        return True

    def symbol_info(self, symbol):
        return SimpleNamespace(visible=True, trade_mode=4)

    def symbol_info_tick(self, symbol):
        return SimpleNamespace(bid=1.1, ask=1.2, time=180)

    def copy_rates_range(self, symbol, timeframe, start, end):
        return np.array([(60, 1., 2., 1., 2., 7)],
                        dtype=[("time", "i8"), ("open", "f8"), ("high", "f8"),
                               ("low", "f8"), ("close", "f8"), ("tick_volume", "i8")])


class DataTests(unittest.TestCase):
    def test_sync_closed_only_and_idempotent(self):
        store = CandleStore(":memory:")
        try:
            self.assertEqual(sync_candles(store, "test", "EURUSD", "1m", "1970-01-01", Feed(), now_ms=150000), 2)
            self.assertEqual(sync_candles(store, "test", "EURUSD", "1m", "1970-01-01", Feed(), now_ms=150000), 0)
            self.assertEqual(store.last_ts("test", "EURUSD", "1m"), 60000)
        finally:
            store.close()

    def test_mt5_adapter_with_mock(self):
        terminal = MT5Terminal(FakeMT5(), clock=lambda: 180)
        exchange = MT5Exchange(terminal)
        self.assertEqual(exchange.fetch_ohlcv("EURUSD", "1m", since=0)[0], [60000, 1., 2., 1., 2., 7.])
        self.assertTrue(exchange.is_market_open("EURUSD"))

    def test_weekend_cutoff(self):
        saturday = datetime(2026, 9, 26, 12, tzinfo=timezone.utc).timestamp()
        self.assertEqual(hours_to_weekend_close(saturday), 0)


class DemoGuardTests(unittest.TestCase):
    def test_live_account_is_rejected(self):
        from trading_agent.broker.mt5_broker import MT5Broker
        from trading_agent.config import MT5Config
        from trading_agent.data.mt5 import MT5Error

        class LiveAPI:
            ACCOUNT_TRADE_MODE_DEMO = 0

        terminal = SimpleNamespace(
            api=LiveAPI(),
            account=lambda: SimpleNamespace(trade_mode=2, login=123, server="test"),
        )
        with self.assertRaises(MT5Error):
            MT5Broker(MT5Config(), terminal=terminal)


if __name__ == "__main__":
    unittest.main()
