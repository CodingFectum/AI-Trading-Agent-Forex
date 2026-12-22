# Trading Intelligence Platform: audit and phased plan

## Scope

Reviewed the application source, configuration, replay UI and tests on
`experiment/replay-strategy`, against the existing replay branch. Vendored
environments, local databases and broker terminals were outside the audit.
The legacy demo and research paths remain available.

## Current state

| Area | Existing | Gaps and risks |
| --- | --- | --- |
| Data | M1 CSV import, UTC normalization, SQLite, OHLC checks, complete UTC aggregation, MT5 and exchange adapters | Source timezones must be supplied. Gaps include normal closures. Strict full-minute UTC bins can omit daily and intraday bars around broker breaks. Optional broker calendars are now supported. CSV import provenance is recorded for new imports; older data may lack source metadata. |
| Replay | Shared minute clock, next-minute fills, gap expiry, stops and targets, multi-symbol portfolio, persisted events | Intraminute paths are unknown. Spread and contract defaults are estimates. No partial exits, trailing stops, swaps, limit orders or backward stepping. |
| Indicators | EMA, SMA, RSI, MACD, ATR, Bollinger and Donchian functions | Phase 2 adds verified synthetic structure, liquidity, zones and regimes. VWAP and volume profile remain unimplemented. Tick volume is not exchange volume. |
| Strategies | Legacy EMA crossover, Donchian and RSI baselines; replay EMA pullback gate | Baselines are long-only in the legacy backtester. The replay gate is a simple crossover and does not satisfy the new structural setup requirements. The seven requested independent strategies are not implemented. |
| Risk | Position sizing, spread checks, position limits and daily loss checks | No structural setup validation, drawdown kill switch, per-instrument risk budget or portfolio-level correlated risk. Broker contract specifications need verification. |
| AI | Structured decisions and five-part explanations, optional hybrid replay | Legacy AI-every-candle mode can propose an entry without a structural setup. No out-of-sample AI comparison or reproducible model/version cache. Local inference can block until timeout. |
| Analytics | Equity, trade journal, basic return, drawdown, win rate and profit factor | No comparable strategy cohorts, regime/session breakdowns, walk-forward validation or robustness report. |
| Interface | React replay dashboard and REST/WebSocket API; existing desktop/demo tools | No structural overlays, strategy monitor, signal lifecycle or comparison dashboard. |

The current system is research software. Its results do not establish an edge.
The legacy EMA and AI paths are retained for compatibility and should not be
reported as the new validated strategy engine.

## Phase 1 verification

**Status: partially complete.** Automated Linux verification passed. Windows
Ollama/MT5 integration and the actual broker's session schedule remain
unverified. The Phase 1 sign-off remains open. Phase 2 implementation and verification are recorded below.

### Implemented and verified

- M1 timestamps must be UTC, minute-aligned, unique and chronological.
  OHLCV is checked. Identical overlaps are idempotent; conflicts fail atomically
  unless an explicit policy is selected. New CLI imports record the source
  filename, SHA-256, timezone, overlap policy and result in SQLite.
- Strict UTC aggregation remains available. Optional per-symbol broker
  calendars support local weekly sessions, overnight windows, holidays,
  overrides and DST-aware trading-day rollovers. Missing scheduled minutes
  invalidate bars. See [Broker session calendars](BROKER_SESSIONS.md).
- Replay decisions use closed bars. Tests cover prefix invariance, shared
  portfolio timing, missing-minute expiry and deterministic rule runs.
- Replay Ollama requests have configurable socket timeouts and retries.
  Invalid JSON, invalid schemas and unsafe numeric values are rejected.
  Errors and timeouts are logged. The deterministic baseline is used on
  failure, with HOLD when no baseline entry is eligible. Hybrid rejects
  opposing directions. Cooldown and recovery are tested on simulated time.
- The dashboard exposes timeout/retry settings and recent AI events.
  The production TypeScript/Vite build and API/static asset checks passed.

### Verification evidence

Environment was Linux x86-64, Python 3.12.16, Node 24.24.0, npm 11.21.3.

```text
PYTHONPATH=src python -m unittest discover -s tests -q
Ran 44 tests in 6.539s
OK
```

44 passed, 0 failed, 0 skipped. Includes actual loopback HTTP timeout,
malformed/unsafe response and recovery tests against a fixture server,
ASGI API tests, replay at two speeds, mocked MT5 adapter tests and broker
calendar fixtures for both DST transitions, breaks and holidays. The test
client emitted a Starlette/httpx deprecation warning.

```text
cd replay-ui
npm run build
> tsc -b && vite build
vite v6.4.6 building for production...
✓ 28 modules transformed.
dist/index.html                   0.36 kB
dist/assets/index-DJYVmwlo.css    2.40 kB
dist/assets/index-BtA0H-cA.js     237.61 kB
✓ built in 2.73s
```

Build exit 0. A separate ASGI check returned HTTP 200 for the production
HTML, JavaScript, datasets and runs endpoints. An attempted interactive
browser smoke test was blocked because the Chromium executable was absent.
The browser UI was not visually verified.

### Blocked and remaining

A read-only real-service smoke check was attempted on Linux with
`qwen3:4b`, timeout 1 second and zero retries. Ollama was not installed
(`FileNotFoundError`) and its endpoint returned `URLError`; the smoke
command exited 1. MT5 was BLOCKED because Windows is required. Fixture
HTTP tests are not a real Ollama test.

Run the following on the Windows machine with Ollama running and MT5
connected to a demo account. The command never submits orders.

```powershell
ollama --version
ollama list
.\.venv312\Scripts\python.exe -m pip install -e ".[mt5,replay,dev]"
.\.venv312\Scripts\python.exe -m trading_agent.replay.smoke --model qwen3:4b --timeout 30 --retries 1 --mt5 --symbol EURUSD
.\.venv312\Scripts\trader.exe --config config.gold.toml mt5 check
```

Record the JSON output, Windows version, broker symbol and model. Use the
broker's exact symbol and verified session schedule. Confirm a real
successful response after a timeout or unavailable endpoint, and inspect
AI events. The socket timeout is not an absolute wall-clock deadline,
and cancellation cannot interrupt an in-flight request immediately.

Validate actual broker session/holiday schedules and MT5 timestamp semantics,
especially any nonstandard fixed-offset override across DST. The legacy
fixed-offset override cannot represent historical DST changes. Verify the
dashboard interactively on the target machine. No schedule is inferred
automatically and unconfigured symbols retain strict UTC aggregation and the
legacy approximate weekend cutoff.

### Acceptance checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| M1 validation and UTC normalization | PASS | Data integrity and CSV tests |
| OHLCV validation, duplicates and overlaps | PASS | Atomic import and conflict tests |
| CSV source provenance | PASS | Repeated import and SHA-256 fixture |
| Complete and prefix-invariant aggregation | PASS | UTC and session fixtures |
| Broker sessions, boundaries and DST | PASS | Synthetic NY/Tokyo, break, closure and DST fixtures |
| Actual broker schedule and MT5 timestamps | BLOCKED | Broker terminal and verified schedule required |
| Replay determinism and speed independence | PASS | Replay and ASGI integration tests |
| Ollama timeout, retry and response validation | PASS | Mock and loopback HTTP tests |
| Failure fallback, HOLD and hybrid direction gate | PASS | Replay and hybrid tests |
| Real Ollama recovery on Windows | BLOCKED | Windows/Ollama unavailable |
| MT5 Windows demo smoke | BLOCKED | Windows/MT5 unavailable |
| Frontend production build and API compatibility | PASS | TypeScript/Vite and ASGI checks |
| Interactive frontend smoke | BLOCKED | Chromium executable unavailable |

## Final verification round

**Decision: PARTIAL. Phase 1 cannot be signed off.** The following checks
were performed in the Linux execution environment. No orders were submitted.

### Actual service checks

- The configured default model is `qwen3:4b`. No `ollama` executable or
  running Ollama process was found. Requests to
  `http://127.0.0.1:11434/api/version` and `/api/tags` returned connection
  refused. Model availability, successful inference, real model timeout,
  recovery to successful inference and real structured output remain BLOCKED.
- `python -m trading_agent.replay.smoke --model qwen3:4b --timeout 3 --retries 0 --mt5`
  exited 1. Ollama reported `FileNotFoundError` and `URLError`. MT5 reported
  BLOCKED because Windows is required. The MetaTrader5 Python package and
  Windows terminal were unavailable.
- A separate replay used 960 synthetic M1 candles and the real, unavailable
  Ollama endpoint. The completed run persisted 13 AI events including
  requesting, URLError and cooldown. Its 10 decisions were HOLD with
  deterministic fallback and zero trades. This verifies the unavailable
  endpoint path and persisted error events. Successful model responses and
  persisted validated responses remain unverified with a real model.
- No demo account, broker symbol, historical MT5 candles, timestamp semantics,
  session schedule or holiday schedule could be verified on this host.

### Automated and frontend checks

- `PYTHONPATH=src python -m unittest discover -s tests -q` ran 44 tests,
  all passed, zero skipped. Fixture-based tests cover timeout, recovery,
  validation and session DST behavior. They do not establish real integration.
- `cd replay-ui && npm run build` exited 0, with TypeScript and Vite
  production output. A production application server started on
  `127.0.0.1:18765` with an isolated synthetic replay database.
- The browser could not reach that local address (`ERR_CONNECTION_REFUSED`).
  The browser policy then blocked access to the failed page. No interactive
  controls, console output or visual replay behavior were verified in that
  browser. The local Chromium wrapper also lacked its executable. Interactive
  verification remains BLOCKED.

### Final acceptance checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| Data validation, import and provenance | PASS | 44-test regression suite |
| UTC aggregation, prefix invariance and session DST fixtures | PASS | Automated fixtures |
| Replay determinism and timing independence | PASS | Replay and API tests |
| Ollama timeout, retries, validation and fallback logic | PASS | Automated fixture tests |
| Unavailable Ollama and persisted error/cooldown events | PASS | Actual refused endpoint, SQLite replay |
| Real model availability, inference, timeout and recovery | BLOCKED | Ollama unavailable |
| Real validated AI events | BLOCKED | No successful real inference |
| MT5 Python demo connection and EURUSD symbol | BLOCKED | Windows and terminal unavailable |
| MT5 history and timestamp semantics | BLOCKED | No broker connection |
| Actual broker sessions and holidays | BLOCKED | Broker schedule and terminal needed |
| Production frontend build | PASS | TypeScript/Vite exit 0 |
| Interactive UI, console and replay controls | BLOCKED | Browser could not reach local server |

### Windows verification procedure

Run from the repository root with the intended demo terminal open. These
commands do not submit orders. Use the broker's exact symbol if it has a suffix.

```powershell
ollama --version
ollama list
.\.venv312\Scripts\python.exe -m pip install -e ".[mt5,replay,dev]"
.\.venv312\Scripts\python.exe -m trading_agent.replay.smoke --model qwen3:4b --timeout 30 --retries 1 --mt5 --symbol EURUSD
```

For a real failure followed by recovery, run the smoke test with an unused
local port, then repeat against the actual server. The first command is
expected to fail. A very short timeout can exercise the real timeout path,
but only an observed timeout event establishes that it happened.

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.replay.smoke --model qwen3:4b --url http://127.0.0.1:1 --timeout 1 --retries 0
.\.venv312\Scripts\python.exe -m trading_agent.replay.smoke --model qwen3:4b --timeout 0.001 --retries 0
.\.venv312\Scripts\python.exe -m trading_agent.replay.smoke --model qwen3:4b --timeout 30 --retries 1
```

Record the version, model, timeout events and subsequent `validated` event.
For persisted events, run a short replay in **Ollama every candle** mode,
then inspect the latest run. Confirm `validated` and any error events.

```powershell
$id = (Invoke-RestMethod http://127.0.0.1:8001/api/runs)[0].id
Invoke-RestMethod "http://127.0.0.1:8001/api/runs/$id/events?kind=ai&limit=500" | ConvertTo-Json -Depth 8
```

For read-only MT5 symbol discovery and candle timestamps, run the following
in PowerShell. It refuses non-demo accounts. Compare the returned UTC times
with an independent UTC clock and broker documentation while the market is
open. A stale tick cannot establish a clock offset.

```powershell
@'
import MetaTrader5 as mt5
from datetime import datetime, timezone
if not mt5.initialize():
    raise SystemExit(f"Initialize failed: {mt5.last_error()}")
try:
    account = mt5.account_info()
    if account is None or account.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
        raise SystemExit("A connected demo account is required")
    print("Terminal version:", mt5.version())
    print("EURUSD candidates:", [s.name for s in (mt5.symbols_get(group="*EURUSD*") or [])])
    symbol = "EURUSD"  # replace with the broker's exact name
    rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M1, 1, 5)
    if rates is None or len(rates) == 0:
        raise SystemExit(f"No historical candles: {mt5.last_error()}")
    print("UTC now:", datetime.now(timezone.utc))
    for r in rates:
        print(datetime.fromtimestamp(int(r["time"]), timezone.utc), float(r["close"]))
finally:
    mt5.shutdown()
'@ | .\.venv312\Scripts\python.exe -
```

Check the symbol's session specification in MT5 and the broker's published
holiday notices. Record the timezone, breaks, rollover and holiday dates.
Compare them with the calendar configuration in [Broker sessions](BROKER_SESSIONS.md).
The Python check above cannot establish a holiday schedule by itself.

For interactive verification, build and start the application from the root.

```powershell
cd replay-ui
npm ci
npm run build
cd ..
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli serve --port 8001
```

Open `http://127.0.0.1:8001`. Select a dataset and **Ollama every candle**.
Check the timeout/retry controls, start a short replay, expand **Recent
Ollama events**, and inspect the browser console. Check pause, step, resume,
speed, chart and journal. Record console errors and results. If a check cannot
be performed, retain BLOCKED status.

### Sign-off

The automated foundation checks and production build are verified. Real
Ollama, Windows MT5, broker schedules and interactive UI checks remain blocked.
Phase 1 is not signed off. The following Phase 2 work has separate synthetic verification.

## Phase 2 — Market Intelligence audit

**Status: PASS for the deterministic research engine and synthetic acceptance
tests.** Phase 1 real-service sign-off remains open as described above. No
strategies, risk changes or execution changes were introduced.

| Acceptance | Status | Evidence |
| --- | --- | --- |
| Deterministic structure | PASS | Confirmed internal/external swings, HH/HL/LH/LL, BOS, CHoCH and displacement MSS; both directions and delayed confirmation tested |
| No future features | PASS | Prefix/history invariance, future-price mutation, cutoff and incomplete higher-timeframe tests |
| Complete feature metadata | PASS | Evidence schema, IDs, bounds, origin and revision tests |
| Zone lifecycle | PASS | FVG/inverse, order/breaker/mitigation blocks, supply/demand and dealing range; partial/full mitigation and invalidation fixtures |
| Regimes | PASS | Bullish/bearish trends, ranging, neutral transitions and volatility rules |
| Multi-timeframe synchronization | PASS | Closed-bar cutoffs across M1/M5/M15/H1/H4/D1, existing session aggregation |
| Existing functionality | PASS | Full Python suite and TypeScript/Vite production build |

### Implementation and verification

- `src/trading_agent/intelligence/` adds the evidence model, configuration,
  structure, liquidity and period/session ranges, zones, regimes, synchronization,
  public API and snapshot CLI.
- `tests/test_intelligence.py` adds synthetic positive and negative fixtures.
- `docs/MARKET_INTELLIGENCE.md` defines the mathematics, lifecycle,
  timestamps, configuration, usage and limitations.
- `docs/INTELLIGENCE_AUDIT.md` records this audit.

Linux verification ran the full suite with
`PYTHONPATH=src python -m unittest discover -s tests -q` and
`python -m compileall -q src tests`. The frontend production command was
`cd replay-ui && npm run build`, which passed TypeScript and Vite with
28 modules transformed. The full suite passed 65 tests with 0 failures and 0 skips, including 21 new
intelligence tests. The Python test client emitted a Starlette/httpx
deprecation warning.

The engine is a batch research API. No broker-specific schedule is inferred,
and no real-market predictive advantage has been established. Live incremental
performance and real Windows integrations remain unverified. Existing replay
and execution paths are unchanged.

## Prioritized delivery plan

| Phase | Deliverable | Measurable acceptance |
| --- | --- | --- |
| 1. Foundation | Session calendars and data provenance after the fixes above | DST and session-boundary fixtures match expected bars; no prefix changes when future data is appended; Windows Ollama timeout and recovery verified. |
| 2. Market intelligence | Implemented in `trading_agent.intelligence` | Synthetic verification recorded above. VWAP is outside Phase 2 scope. |
| 3. Strategies | Seven independent modules behind a shared setup interface | Each emits WATCH, incomplete or complete setups with explicit invalidation and structural targets. Positive and negative fixtures for both directions; missing structural target rejects entry. |
| 4. Signals | State machine, mandatory gates and configurable scoring | State transitions and expiration tested; high score never bypasses mandatory checks; missing evidence earns no points. Scores are not probabilities. |
| 5. Risk and execution | Structural sizing, exposure/drawdown limits, costs and order lifecycle | Instrument-specific tick/contract and FX conversion tests; conservative intrabar fills, partials and trailing tests; identical execution assumptions for all strategies. |
| 6. Research and AI | Independent comparison, time splits, walk-forward, sensitivity and optional AI ranking | Frozen development/validation/OOS splits; identical data and costs for AI on/off; no AI override of eligibility or risk; report sample sizes and OOS metrics. |
| 7. Dashboard | Chart overlays, signal center, comparison and replay controls | UI displays evidence and lifecycle, supports timestamp navigation and deterministic backward replay; speed changes leave results unchanged. |

Implement phases in order. Record parameter versions, data fingerprints and
execution assumptions with every comparison. Promote a strategy only after
out-of-sample evaluation and sufficient observations across regimes.
