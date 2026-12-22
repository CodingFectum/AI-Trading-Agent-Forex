# Broker session calendars

Calendars are optional and keyed by the exact instrument symbol. Obtain the
schedule, holidays, breaks and rollover from the relevant broker. The
[example](../examples/broker-sessions.example.json) is illustrative only.
Different brokers may publish different schedules for the same instrument.

## Configuration

A calendar contains `name`, an IANA `timezone`, `weekly` intervals,
and an optional `rollover` (default `00:00`). Weekday keys are `mon` through
`sun`. Times are local `HH:MM`, with `24:00` permitted as an end.
Intervals are half-open. An end earlier than the start continues into the
following day. Equal endpoints are rejected. Omitted weekdays are closed.
`closed_dates` clips all intervals on those local dates, including overnight
sessions. `overrides` maps local ISO dates to replacement intervals starting
on that date. A closed date takes precedence over an override.

IANA rules convert boundaries to UTC for each date. Ambiguous local times
raise by default. Set `ambiguous` to `earliest` or `latest` only when
the broker specifies which occurrence to use. Nonexistent local boundaries
raise and require a date override. Install the Windows `tzdata` dependency
through the normal project installation.

For replay, upload the symbol-to-calendar JSON in the existing setup panel,
or pass it as `sessions` to `POST /api/runs`. Audit the stored data with

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli audit --symbol EURUSD --sessions examples/broker-sessions.example.json
```

For MT5 demo trading, the same calendar fields can be placed under
`[mt5.sessions.EURUSD]` in the existing TOML configuration, with weekly
intervals under `[mt5.sessions.EURUSD.weekly]`. The broker's own open
status is also required. Configured calendars govern the existing
pre-closure protections for that symbol. `mt5.extended_closure_hours`
(default 24) distinguishes an extended closure from a short daily break.
Unconfigured symbols retain the legacy approximate Friday 20:00 UTC cutoff.
No broker schedule is automatically inferred or certified.

## Bar rules

Intraday bars retain UTC epoch alignment. A bar must fit entirely inside one
continuous open interval and contain every expected M1 candle. A break,
missing minute or partial edge invalidates the bar. No prices are filled.
Daily bars use the configured local rollover and require all scheduled
minutes between successive rollovers. Their UTC close may be 23 or 25 hours
after the previous close during DST. Scheduled closures contribute no
candles or volume. A completed daily bar becomes visible only at rollover,
even when the last scheduled quote occurred earlier. A missing scheduled
minute invalidates the daily bar.

Without a calendar, the existing strict UTC aggregation remains in effect.
The calendar audit counts missing scheduled minutes only within the observed
first-to-last M1 range; it cannot establish coverage outside that range.
Rows outside the schedule are counted separately and excluded from replay.
CSV source timezone must still be supplied accurately at import.

MT5's documented API timestamps are UTC. The existing
`MT5_SERVER_UTC_OFFSET_HOURS` override remains a fixed offset for verified
nonstandard feeds. It cannot represent historical DST changes. Verify the
broker's actual timestamp semantics before using that override across a
transition. The calendar does not change raw MT5 timestamps.
