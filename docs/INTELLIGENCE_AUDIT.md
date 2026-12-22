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
| Indicators | EMA, SMA, RSI, MACD, ATR, Bollinger and Donchian functions | No validated swings, BOS/CHoCH/MSS, liquidity sweeps, zones, VWAP or volume profile. Tick volume is not exchange volume. |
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
unverified. No Phase 2 features were implemented.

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

## Prioritized delivery plan

| Phase | Deliverable | Measurable acceptance |
| --- | --- | --- |
| 1. Foundation | Session calendars and data provenance after the fixes above | DST and session-boundary fixtures match expected bars; no prefix changes when future data is appended; Windows Ollama timeout and recovery verified. |
| 2. Market intelligence | Confirmed pivots, internal/external structure, BOS/CHoCH/MSS, sweeps, zones, FVG, regime and evidence objects | Pivot confirmation occurs only after right-side bars close; each feature has timestamp, bounds, method and lifecycle; synthetic fixtures cover detection and invalidation. Define session/VWAP inputs explicitly. |
| 3. Strategies | Seven independent modules behind a shared setup interface | Each emits WATCH, incomplete or complete setups with explicit invalidation and structural targets. Positive and negative fixtures for both directions; missing structural target rejects entry. |
| 4. Signals | State machine, mandatory gates and configurable scoring | State transitions and expiration tested; high score never bypasses mandatory checks; missing evidence earns no points. Scores are not probabilities. |
| 5. Risk and execution | Structural sizing, exposure/drawdown limits, costs and order lifecycle | Instrument-specific tick/contract and FX conversion tests; conservative intrabar fills, partials and trailing tests; identical execution assumptions for all strategies. |
| 6. Research and AI | Independent comparison, time splits, walk-forward, sensitivity and optional AI ranking | Frozen development/validation/OOS splits; identical data and costs for AI on/off; no AI override of eligibility or risk; report sample sizes and OOS metrics. |
| 7. Dashboard | Chart overlays, signal center, comparison and replay controls | UI displays evidence and lifecycle, supports timestamp navigation and deterministic backward replay; speed changes leave results unchanged. |

Implement phases in order. Record parameter versions, data fingerprints and
execution assumptions with every comparison. Promote a strategy only after
out-of-sample evaluation and sufficient observations across regimes.
