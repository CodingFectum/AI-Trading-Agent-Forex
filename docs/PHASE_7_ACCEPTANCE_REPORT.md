# Phase 7 final remediation and acceptance

## Decision

**PARTIAL.** The dashboard and automated browser smoke test work in the tested Linux environment. Several mandatory historical reporting requirements remain limited by Phase 1–6 persisted data. Phase 7 is not signed off.

## Prioritized remediation completed

1. Ran a real Chromium browser against the built application. Expanded smoke coverage and corrected requests for markers from unfinished experiments.
2. Added D1 chart support with actual UTC close timestamps, broker-calendar selection, evidence filtering, lifecycle display and linked chart markers.
3. Added recorded observation filters and identifier-based trace navigation with event reasons and explicit missing links.
4. Added end-of-window exposure summaries, risk decisions and available limit utilization. Added research breakdowns and percentile and correlation displays.
5. Added quality auditing and bounded snapshot caching after profiling. Ran regression, build and browser checks.

## Acceptance checklist

| Requirement | Status | Evidence or limitation |
| --- | --- | --- |
| Browser installation and smoke | PASS | Real Chromium 152.0.7977.0 via a temporary npm-provided binary. Playwright's standard Chromium download returned HTTP 403. |
| Chart, instrument, timeframe, cutoff and replay controls | PASS | Chromium smoke exercises instrument and timeframe selection, cutoff, chart candle inspection, overlay toggles, earlier page and playback. |
| Responsive layout and keyboard | PARTIAL | Smoke checks desktop, tablet, mobile navigation and keyboard focus. Full accessibility and visual review remain unverified. |
| Console, WebSocket reconnect and REST fallback | PASS | Browser smoke checks console errors and interrupts the first job socket, observes REST and reconnect. Node tests also cover duplicate messages. |
| Structure, liquidity, zones and regime overlays | PARTIAL | Backend evidence drives grouped SVG overlays and inspector. Browser verifies rendering and toggles, but each feature subtype and lifecycle has not been independently verified in-browser. |
| Historical evidence causality | PASS | Backend cutoff tests and frontend rendering tests exclude future and later-revised features. Earlier revisions are not reconstructed from a later snapshot. |
| Strategy and signal inspection | PARTIAL | Filters and counts use recorded eligibility and signal observations. Full setup and signal transition histories are not persisted. |
| End-to-end traceability | PARTIAL | Identifier-linked decisions, signals, orders, fills, trades and ledger entries are shown where recorded. Missing relationships are explicit. |
| Portfolio and risk | PARTIAL | End-of-window positions, pending volume, entry-basis instrument and currency legs, group membership and limited utilization are shown. Marked account-currency exposure, full correlated utilization and historical exposure series are unavailable. |
| Research analytics | PARTIAL | Stored regime, selection, stress, Monte Carlo quantiles, uncertainty and correlation are displayed when available. Quantiles are not full simulation draws. Real broker research has not been verified here. |
| Data quality and metadata | PARTIAL | Observed and calendar-based gaps, caller-provided specifications and D1 DST close are tested. Broker tick value, currency conversion and holiday accuracy require external verification. |
| Experiment creation and cancellation | PASS | Browser creates and cancels an isolated validated experiment. |
| Legacy compatibility and regression | PASS | Full Python regression and legacy route smoke passed. |
| Production build and type checking | PASS | TypeScript build and Vite production build passed. |
| Performance | PARTIAL | Synthetic 7-day profiling and bounded cache implemented. Year-long real data and concurrent load remain unverified. |
| Real broker and Ollama integration | BLOCKED | No Windows MT5 session or verified broker account available. No real Ollama inference was performed in this phase. |

## Automated verification

All test data was isolated and synthetic. No broker orders were sent.

- `PYTHONPATH=src python -m pytest -q` — 287 passed, 50 subtests passed, 0 failed, 1 pytest deprecation warning (35.26 s).
- `PYTHONPATH=src python -m pytest -q tests/test_terminal.py` — 12 passed, 1 pytest deprecation warning.
- `npm --prefix replay-ui test` — 5 passed, 0 failed.
- `npm --prefix replay-ui run build` — passed, `tsc -b && vite build`, 36 modules transformed.
- `PYTHONPATH=src PLAYWRIGHT_CHROMIUM_EXECUTABLE=/tmp/chromium python tests/browser/terminal_smoke.py` — passed. Chromium 152.0.7977.0, Linux, Playwright 1.62.0. Tests include chart controls, record navigation, create/cancel, forced disconnect and reconnect, fallback, responsive navigation and console checks.

## Manual verification

No separate manual visual review or real broker verification was performed. To run the automated browser smoke on Windows after building the frontend

```powershell
.\.venv312\Scripts\python.exe -m pip install playwright
.\.venv312\Scripts\python.exe -m playwright install chromium
.\.venv312\Scripts\python.exe tests\browser\terminal_smoke.py
```

For a separately installed Chromium, set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to its executable path. For manual review, start the local server, open the terminal, select a completed experiment, inspect each overlay and trace, and use browser developer tools to check console and network behavior at desktop, tablet and mobile sizes.

## Changed files

- `src/trading_agent/terminal/api.py`, `service.py`, `records.py`, `cache.py` — read-only adapters, calendar handling, linked records, exposure summaries and snapshot cache.
- `replay-ui/src/Terminal.tsx`, `components.tsx`, `types.ts`, `client.ts`, `records-ui.tsx`, `job-stream.ts` — chart, records, reporting and connection handling.
- `replay-ui/tests/terminal.test.mjs`, `tests/test_terminal.py`, `tests/browser/terminal_smoke.py` — automated checks.
- `scripts/profile_terminal.py` — isolated synthetic profiling.
- `docs/PHASE_7_DASHBOARD.md`, `docs/PHASE_7_ACCEPTANCE_REPORT.md` — usage and acceptance evidence.

## Performance evidence

`PYTHONPATH=src python scripts/profile_terminal.py --minutes 10080` on Linux, using 10,080 synthetic M1 candles, produced

```text
M15 candles: 0.050s
Cold snapshot: 89.563s
Cached snapshot: 0.000s
```

The cached result rounded below 0.001 seconds. This is one local run, not a throughput benchmark. The initial multi-timeframe evaluation is still slow. The cache covers identical requests and invalidates on database or WAL metadata changes. No virtualization was added.

## Remaining work

- Verify each individual evidence subtype and lifecycle interactively with suitable fixtures and broker data.
- Persist full setup and signal transitions and point-in-time portfolio exposure and risk-limit records before claiming complete historical traceability or utilization. This requires a separately scoped change to upstream persistence.
- Verify instrument specifications, tick value, account currency conversion and broker holiday schedules against the actual broker.
- Validate research presentation with real populated reports, and profile a year of data and concurrent requests.
- Complete accessibility and manual visual review. Verify actual local AI integration if required for sign-off.

## Recommendation

Keep Phase 7 PARTIAL until the missing mandatory records and verification are addressed. The terminal is suitable for local historical inspection within the stated limits. It does not enable live execution.
