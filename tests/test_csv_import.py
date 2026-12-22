import importlib.util
import tempfile
import unittest
from pathlib import Path

import pandas as pd
from trading_agent.data.store import CandleStore

spec = importlib.util.spec_from_file_location("csv_import", Path(__file__).resolve().parents[1] / "import_forex_csv.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class ImportTests(unittest.TestCase):
    def test_duplicates_and_store(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "sample.csv"
            path.write_text("20260901 000100;1;2;1;2;0\n20260901 000000;1;2;1;1;0\n20260901 000100;1;3;1;2;0\n")
            with self.assertRaises(ValueError):
                module.read_candles(path, "UTC")
            frame, report = module.read_candles(path, "UTC", "last")
            self.assertEqual(report["duplicates_removed"], 1)
            self.assertEqual(frame.iloc[-1].high, 3)
            store = CandleStore(Path(temp) / "test.sqlite")
            try:
                store.save("csv", "EURUSD", "1m", frame)
                pd.testing.assert_frame_equal(store.load("csv", "EURUSD", "1m"), frame.astype(float), check_freq=False)
            finally:
                store.close()

    def test_incomplete_bins_excluded(self):
        index = pd.date_range("2026-09-01", periods=9, freq="min", tz="UTC")
        frame = pd.DataFrame({"open": 1., "high": 2., "low": 1., "close": 2., "volume": 1.}, index=index)
        result = module.aggregate(frame, "5m")
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0].volume, 5)


if __name__ == "__main__":
    unittest.main()
