# Multi-pair historical replay

Replay runs the agent against an accelerated M1 clock using a simulated USD account. It never submits MT5 orders. Existing demo trading remains available through `trader paper run`.

## Windows setup

From the repository root on your working branch:

```powershell
.\.venv312\Scripts\python.exe -m pip install -e ".[replay,ollama]"
cd replay-ui
npm install
cd ..
```

Node.js and npm are required for the dashboard. Ollama is optional for Rules mode. For Hybrid or Ollama mode, start Ollama and make sure `ollama list` shows the selected model.

## Import data

Use one headerless M1 CSV per symbol or month. The supported format is `YYYYMMDD HHMMSS;open;high;low;close;volume`. Timestamps must represent the candle **open**. Verify the source timezone before importing. The example below assumes UTC.

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli import "C:\data\DAT_ASCII_EURUSD_M1_202609.csv" --symbol EURUSD --timezone UTC
```

Repeat for XAUUSD, GBPUSD, USDJPY and AUDUSD, and for each month of the desired year. Imports upsert by symbol and timestamp. Duplicate timestamps within a file raise an error unless you explicitly choose `--duplicates first` or `--duplicates last`. Missing minutes are reported and never fabricated. New CLI imports record the source filename, SHA-256, timezone and import result. The audit command lists this history. Older imports may lack provenance. The September EURUSD file alone covers only September and one pair. Gold data and broker-specific symbols may need a separate source.

The default database is `data/replay.sqlite`. Set `REPLAY_DB` before importing and serving to use another path. Data and run journals stay local and are ignored by Git.

## Start the dashboard

In one PowerShell window, from the repository root

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli serve
```

In another window

```powershell
cd replay-ui
npm run dev
```

Open the local URL printed by Vite. Select the available pairs, timeframe, mode and dates. The end date in the UI is inclusive in UTC. Max speed processes available minutes as fast as possible. Pause, step one observed minute, resume or stop. Completed runs and journals remain in SQLite. A stopped run retains its last marked positions; it cannot be resumed after stopping or restarting the API.

For a single-server production build, run `npm run build` in `replay-ui`, then start the API from the repository root and open `http://127.0.0.1:8000`.

## Modes and timing

- **Rules** uses an EMA20 pullback in the EMA50 direction, confirmed by the next higher available timeframe. Stops are 1.5 ATR and targets 3 ATR.
- **Hybrid** asks the existing margin LLM only when the rule gate identifies an entry or reversal. **Ollama every candle** asks at every eligible decision candle. These modes can be considerably slower.
- M1, M5, M15, M30, H1, H4 and D1 are available. By default aggregation uses UTC boundaries and requires every constituent minute. Optional broker calendars are described in [Broker sessions](BROKER_SESSIONS.md). Session breaks can therefore remove higher-timeframe bars, particularly D1. The first 60 decision bars are warmup by default. A run with no eligible candles fails with an explanation.
- All symbols share one clock and portfolio. Decisions use only fully closed bars. Entries and signal exits fill at the next observed M1 open. Orders expire if that minute is missing. Stops and targets use M1 ranges. When both are touched in one minute, the stop is assumed first. Remaining positions close at the last observed quote at the end of a completed run.
- CSV OHLC is treated as **bid**. Ask is bid plus the configured spread. Spread, slippage, commission, leverage and contract sizes are assumptions. The API accepts instrument overrides, `commission_per_lot` per side and `slippage` in price units. Default instrument specifications are illustrative and must be checked against the broker. USDJPY P&L is converted to USD using the contemporaneous rate.
- Risk limits include per-trade risk, maximum positions, daily loss and portfolio exposure. The replay reuses the existing margin risk manager. Daily loss resets at UTC midnight. There is no historical news, financing, swap, order-book liquidity or tick-level execution simulation. LLM output can vary between runs even with temperature zero.
- Equity is sampled at decision closes and the end. Maximum drawdown is marked at observed minute closes. Intraminute equity paths are unknown.

## Use the same setup gate in MT5 demo trading

In a copy of your MT5 demo config set `[paper].decider` to `"replay_rules"` or `"replay_hybrid"`. Set `[data].symbols` or `[paper].symbols` to the broker's exact symbol names and `[paper].timeframe` to the desired timeframe. Hybrid uses the existing configured LLM and may use live news and quote context. Demo execution uses broker quotes, specifications and safeguards. The historical simulator uses its own assumed costs, so fills will differ. The existing MT5 adapter rejects real accounts.

Check the demo connection first with `trader --config config.gold.toml mt5 check`. The replay dashboard has no order-routing endpoint. Keep demo trading separate while validating results.

## API

`GET /api/datasets` lists available data and default instrument specifications. `POST /api/runs` creates a run. `GET /api/runs` lists saved runs. `GET /api/runs/{id}` returns a snapshot. `POST /api/runs/{id}/control` accepts `pause`, `resume`, `step`, `stop` or `speed` with a speed of 0, 1, 10, 100 or 1000. `GET /api/runs/{id}/events?kind=trade&after=0&limit=500` pages through trade, decision, execution, equity or ai events. `/ws/runs/{id}` streams snapshots. Bind to localhost. The API has no authentication.

## Tests

```powershell
.\.venv312\Scripts\python.exe -m pip install -e ".[dev,replay]"
.\.venv312\Scripts\python.exe -m unittest discover -s tests -v
```

## AI market analysis

New AI decisions include market state, expected direction and horizon, setup conditions,
entry trigger and invalidation. Expand **AI market analysis** in Recent decisions to
view them. The same fields are recorded in the demo decision journal when the AI is
called. Hybrid skips the AI when the rule gate returns HOLD, so those rows have no
AI analysis. Use Ollama every candle to request an assessment at every eligible
decision close. Existing replay journals are unchanged.

## Foundation data audit

From the repository root, audit an imported symbol.

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli audit --symbol EURUSD
```

Gap counts include weekends, holidays and session breaks. Complete-bar counts
use UTC-aligned bins and require every minute. To apply a broker calendar, pass `--sessions` as described in [Broker sessions](BROKER_SESSIONS.md). Conflicting database overlaps now fail by default. Review the conflict
before using `import --overlap first` or `--overlap last`. The existing
`--duplicates` option controls duplicates within the CSV.

Replay Ollama requests default to a 30-second socket timeout and one retry.
After a failure, replay skips AI calls for four decision bars on the simulated
clock and uses the deterministic baseline. Adjust the timeout and retries in
the dashboard or via `ai_timeout` and `ai_retries` in the run
API. Replay uses `REPLAY_OLLAMA_URL` if set, otherwise
`http://127.0.0.1:11434`. View local AI event logs with
`GET /api/runs/{id}/events?kind=ai`. Validated raw responses may contain market
context; keep the database private. See [the audit](INTELLIGENCE_AUDIT.md) for
limitations and the phased roadmap.
