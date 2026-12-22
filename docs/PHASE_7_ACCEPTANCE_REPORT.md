# Phase 7 acceptance report

## Decision

**PARTIAL.** The historical terminal, API adapters and production build are implemented. Full interactive verification and several requested views remain outstanding. Phase 7 is not signed off.

## Implemented

- Route-based responsive terminal, shared components, dark/light preferences, status and evidence inspectors.
- Historical candle pagination, zoom, timeframe selection, cutoff navigation, loaded-page playback, backend EMA and evidence overlays.
- Point-in-time Phase 2 and Phase 3 evaluation, optional Phase 4 evaluation with an explicit tick size, and evidence detail inspection.
- Completed Phase 6 simulation views, linked trade detail, accounting, configured risk controls, event pagination and historical chart markers.
- Experiment creation through existing validated APIs, job start/cancel with confirmation, comparison warnings, and local AI annotation request.
- Equity, balance, drawdown, periodic return and trade distribution views based on stored results.
- Persisted job status WebSocket with reconnect and REST fallback. Legacy replay remains available.
- Read-only database checks and optional Ollama availability probe.

## Verification evidence

- `PYTHONPATH=src python -m pytest -q` ran the complete final suite. Result 282 passed, 50 subtests passed, one pytest deprecation warning.
- `PYTHONPATH=src python -m pytest -q tests/test_terminal.py` ran after the final changes. Result 7 passed, one pytest deprecation warning. Tests cover read-only access, pagination, causal snapshots, signal output, comparison, job WebSocket status, marker cutoff and analytics.
- `npm --prefix replay-ui test` passed 3 server-rendered frontend tests covering chart rendering, status, tables, errors and navigation.
- `npm --prefix replay-ui run build` passed TypeScript and Vite production build.
- Browser smoke attempted with Playwright. **BLOCKED** because `/usr/bin/chromium` points to a missing Chromium executable. No interactive, console or responsive browser verification is claimed.
- No real MT5, Ollama inference or broker connection was tested for this phase. Tests use isolated synthetic historical data and stored test records.

## Acceptance checklist

| Requirement | Status | Evidence or gap |
| --- | --- | --- |
| Major dashboard sections | PARTIAL | Routes exist, but overview, health and risk views lack some requested details. |
| Historical market chart | PARTIAL | Backend candles and overlays tested through API and SSR, interactive chart unverified. |
| Phase 2 evidence | PARTIAL | Causal snapshot tested, overlay rendering and individual interactions need browser testing. |
| Phase 3 strategies | PARTIAL | Registry outputs shown, historical setup counts and full filters remain. |
| Phase 4 signals | PARTIAL | Point-in-time output shown, persisted lifecycle and session evidence are unavailable here. |
| Phase 5 risk and execution | PARTIAL | Completed simulation records shown, current exposure utilization and full lifecycle navigation remain. |
| Phase 6 research | PARTIAL | Validated creation and report views exist, richer analytics and job workflow require end-to-end verification. |
| Comparison compatibility | PASS | Different assumptions identified in API tests. |
| Replay causality | PARTIAL | API cutoff and markers tested, interactive playback and browser timing remain unverified. |
| AI evidence and isolation | PARTIAL | Existing annotation route reused, actual Ollama interaction not tested. |
| API and WebSocket | PARTIAL | REST and initial WebSocket snapshot tested, reconnect and fallback not browser tested. |
| Production build | PASS | TypeScript and Vite build passed. |
| Regression tests | PASS | Full Python suite and frontend rendering tests passed as described. |
| Browser and responsive verification | BLOCKED | Chromium binary unavailable in this environment. |
| Documentation | PASS | Architecture and this report describe the implementation and gaps. |

## Remaining work

1. Run the browser smoke test on a host with Chromium, then verify console errors, keyboard navigation, responsive layout, chart interactions and WebSocket disconnect/reconnect behavior.
2. Complete overview performance and subsystem freshness summaries, detailed multi-timeframe evidence summaries, strategy status/date filters and persisted setup lifecycle inspection.
3. Add authoritative session-aware historical evaluation and verified instrument metadata. Current UTC aggregation is explicit and cannot substitute for a broker calendar.
4. Expand portfolio exposure and utilization history, signal-to-risk-to-fill navigation and event coverage. Current account view is an end-of-window simulation.
5. Expand research comparison and robustness visualizations, including regime/correlation views and sample uncertainty, and verify experiment creation and cancellation end to end.
6. Add automated interactive frontend tests, lint configuration, larger-data performance profiling and caching or virtualization where measurements justify them.

## Manual browser verification

Install Playwright and Chromium in a test environment, build the frontend, then run from the repository root

```powershell
.\.venv312\Scripts\python.exe -m pip install playwright
.\.venv312\Scripts\python.exe -m playwright install chromium
.\.venv312\Scripts\python.exe tests\browser\terminal_smoke.py
```

The script starts a temporary local server with synthetic fixtures. It does not modify the user's data. For manual checks against local data, start the server on port 8001 and open `http://127.0.0.1:8001/terminal/overview`. Inspect the browser console and try a completed research report, historical cutoff, chart overlays and the mobile sidebar.

## Recommendation

Do not declare Phase 7 complete until the remaining acceptance items are verified. The local terminal can be used for historical inspection with the limitations above. No live trading is enabled.
