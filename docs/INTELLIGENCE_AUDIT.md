# Trading Intelligence Platform: audit and phased plan

## Scope

Reviewed the application source, configuration, replay UI and tests on
`experiment/replay-strategy`, against the existing replay branch. Vendored
environments, local databases and broker terminals were outside the audit.
The legacy demo and research paths remain available.

## Current state

| Area | Existing | Gaps and risks |
| --- | --- | --- |
| Data | M1 CSV import, UTC normalization, SQLite, OHLC checks, complete UTC aggregation, MT5 and exchange adapters | Source timezones must be supplied. Gaps include normal closures. Strict full-minute UTC bins can omit daily and intraday bars around broker breaks. No exchange session calendar or cross-feed provenance. |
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

## Phase 1 changes in this branch

- Validate M1 timestamps, UTC, OHLCV, ordering and uniqueness before storage and aggregation.
- Make database overlap handling atomic. Identical imports are idempotent.
  Conflicting stored candles require an explicit policy.
- Add a CLI data audit with UTC range, gap counts and complete bar counts.
- Bound replay Ollama requests with configurable timeout and retries, validate
  structured responses, disable thinking for replay requests, and record
  response and error events. On failure, use the existing deterministic
  baseline; no eligible baseline entry means HOLD. A four-bar simulated-clock
  cooldown limits repeated failed requests. Hybrid rejects an AI entry
  in the opposite direction to the baseline.
- Surface Ollama status and timeout settings in the replay UI. Raw validated
  responses are available locally through the `ai` event endpoint.
- Add tests for prefix-invariant aggregation, invalid data, overlap safety,
  timeouts, malformed responses and replay fallback.

Acceptance checks pass in the Python test suite. Remaining Phase 1 gates include
broker session calendars, a real Ollama/MT5 smoke test on Windows and frontend
build verification. The timeout is a socket timeout; a running request is not
instantaneously cancelled. Do not use legacy AI-every-candle mode as a
structurally validated strategy.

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
