import unittest
from datetime import date

import pandas as pd

from trading_agent.replay.data import closed_at
from trading_agent.replay.engine import Engine, Settings
from trading_agent.replay.sessions import SessionCalendar, aggregate_session, audit_session, close_times


def ms(value):
    return int(pd.Timestamp(value).value // 1_000_000)


def frame(start, end):
    idx = pd.date_range(start, end, freq="min", inclusive="left", tz="UTC")
    x = pd.Series(range(len(idx)), index=idx) / 100000
    return pd.DataFrame(dict(open=1+x, high=1.01+x, low=.99+x, close=1+x, volume=1.), index=idx)


def ny(weekly, **kwargs):
    return SessionCalendar(name="test NY", timezone="America/New_York", weekly=weekly, **kwargs)


class BrokerSessionTests(unittest.TestCase):
    def test_weekend_and_breaks(self):
        cal = ny({d: [["09:00","12:00"], ["13:00","17:00"]] for d in ("mon","tue","wed","thu","fri")})
        f = frame("2026-01-09 13:00", "2026-01-12 23:00")
        report = audit_session(f, cal)
        self.assertEqual(report["observed_scheduled_minutes"], 2*420)
        self.assertEqual(report["missing_scheduled_minutes"], 0)
        bars = aggregate_session(f, "4h", cal)
        # UTC 16:00-20:00 crosses the 12:00 NY break and must be omitted.
        self.assertNotIn(pd.Timestamp("2026-01-09 16:00", tz="UTC"), bars.index)
        self.assertTrue(all(bars.close_ms > bars.index.as_unit("ms").asi8))

    def test_spring_and_fall_dst_daily_closes(self):
        cal = ny({"sun": [["00:00","04:00"]]})
        for start, end, minutes in (
            ("2026-03-08 05:00", "2026-03-09 04:00", 180),
            ("2026-11-01 04:00", "2026-11-02 05:00", 300),
        ):
            f = frame(start, end)
            daily = aggregate_session(f, "1d", cal)
            self.assertEqual(len(daily), 1)
            self.assertEqual(daily.volume.iloc[0], minutes)
            self.assertEqual(int(daily.close_ms.iloc[0]), ms(end))
            self.assertEqual(len(closed_at(daily, "1d", ms(end)-1)), 0)
            self.assertEqual(len(closed_at(daily, "1d", ms(end))), 1)

    def test_ambiguous_and_nonexistent_boundaries(self):
        cal = ny({"sun": [["00:00","04:00"]]})
        with self.assertRaisesRegex(ValueError, "Nonexistent"):
            cal.boundary(date(2026,3,8), 150)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            cal.boundary(date(2026,11,1), 90)
        early = ny({}, ambiguous="earliest").boundary(date(2026,11,1), 90)
        late = ny({}, ambiguous="latest").boundary(date(2026,11,1), 90)
        self.assertEqual(late-early, 3600000)

    def test_different_broker_zones_and_holidays(self):
        weekly = {"mon": [["09:00","10:00"]]}
        a = ny(weekly)
        b = SessionCalendar("Tokyo", "Asia/Tokyo", weekly)
        start, end = ms("2026-01-05 00:00Z"), ms("2026-01-06 00:00Z")
        self.assertEqual(a.windows(start,end)[0][0], ms("2026-01-05 14:00Z"))
        self.assertEqual(b.windows(start,end)[0][0], ms("2026-01-05 00:00Z"))
        holiday = ny(weekly, closed_dates=["2026-01-05"])
        self.assertEqual(holiday.windows(start,end), [])
        special = ny(weekly, overrides={"2026-01-05":[["10:00","11:00"]]})
        self.assertEqual(special.windows(start,end)[0][0], ms("2026-01-05 15:00Z"))

    def test_missing_scheduled_minute_invalidates_bar_closed_minute_does_not(self):
        cal = ny({"mon": [["09:00","12:00"],["13:00","17:00"]]})
        f = frame("2026-01-05 05:00", "2026-01-06 05:00")
        f = f.drop(pd.Timestamp("2026-01-05 17:30", tz="UTC"))  # scheduled break
        self.assertEqual(len(aggregate_session(f,"1d",cal)), 1)
        f = f.drop(pd.Timestamp("2026-01-05 15:07", tz="UTC"))
        self.assertEqual(len(aggregate_session(f,"1d",cal)), 0)
        self.assertEqual(audit_session(f,cal)["missing_scheduled_minutes"], 1)
        bars = aggregate_session(f,"15m",cal)
        self.assertNotIn(pd.Timestamp("2026-01-05 15:00", tz="UTC"), bars.index)

    def test_daily_bar_available_after_early_close_without_extra_ticks(self):
        cal = ny({"fri": [["09:00","16:00"]]}, rollover="00:00")
        f = frame("2026-01-09 14:00", "2026-01-09 21:00")
        daily = aggregate_session(f, "1d", cal)
        self.assertEqual(len(daily), 1)
        self.assertEqual(int(daily.close_ms.iloc[0]), ms("2026-01-10 05:00Z"))
        self.assertEqual(len(closed_at(daily, "1d", ms("2026-01-10 05:00Z")-1)), 0)
        self.assertEqual(len(aggregate_session(f.iloc[:-1], "1d", cal)), 0)

    def test_overnight_closure_clips_previous_session(self):
        cal = ny({"sun": [["22:00","02:00"]]}, closed_dates=["2026-01-05"])
        windows = cal.windows(ms("2026-01-05 00:00Z"), ms("2026-01-06 00:00Z"))
        self.assertEqual(windows, [(ms("2026-01-05 03:00Z"),ms("2026-01-05 05:00Z"))])

    def test_prefix_and_replay_rollover_without_a_tick(self):
        from trading_agent.trader import Decision
        cal = ny({"sun": [["00:00","04:00"]]} )
        f = frame("2026-03-08 05:00", "2026-03-09 04:00")
        full = aggregate_session(f,"1d",cal)
        self.assertEqual(len(aggregate_session(f.drop(pd.Timestamp("2026-03-08 07:59", tz="UTC")),"1d",cal)), 0)
        self.assertEqual(int(close_times(full,"1d")[0]), ms("2026-03-09 04:00Z"))
        class Hold:
            def decide(self, symbol, bars, position):
                self.last = bars
                return Decision("hold", "test")
        decider = Hold()
        events = []
        spec = dict(name=cal.name, timezone=cal.timezone, weekly=cal.weekly)
        engine = Engine(Settings(["EURUSD"], timeframe="1d", warmup=1, sessions={"EURUSD":spec}),
                        {"EURUSD":f}, decider=decider, emit=lambda k,v:events.append((k,v)))
        list(engine.run())
        decisions = [v for k,v in events if k=="decision"]
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["time"], ms("2026-03-09 04:00Z"))


if __name__ == "__main__":
    unittest.main()
