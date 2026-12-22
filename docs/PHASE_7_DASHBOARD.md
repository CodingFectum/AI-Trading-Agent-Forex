# Phase 7 — Trading Intelligence Dashboard

## Scope and architecture

The terminal is a local historical research interface. It has no broker order placement or live portfolio connection. The original replay dashboard remains available at `/replay`. The terminal starts at `/terminal/overview` and uses browser history and direct routes.

The existing Phase 2 intelligence engine, Phase 3 registry, Phase 4 signal engine, Phase 5 simulator and Phase 6 research store remain authoritative. The new `trading_agent.terminal` package adapts their outputs. It reads SQLite using read-only connections. Research creation, start, cancellation and optional annotations call the existing Phase 6 routes. No execution or risk decisions are made in the browser.

## Navigation and components

The sidebar links Overview, Market Explorer, Market Intelligence, Strategy Monitor, Signal Center, Trade & Execution, Portfolio & Risk, Research Lab, Experiment Comparison, AI Research Assistant, Event Timeline, System Health, Settings and Legacy Replay. A responsive sidebar, dark and light palettes, keyboard focus styles, status labels, tables, inspector, chart and error/empty notices share the terminal design system.

The frontend lives in `replay-ui/src`. `Terminal.tsx` owns routing and selected context. `components.tsx` contains reusable display components. `client.ts` handles cancellable REST requests and job updates. `LegacyReplay.tsx` preserves the previous replay interface.

## Historical data and evidence

The catalog and candle endpoints read stored M1 candles. The existing UTC aggregator only emits complete bins. The chart pages backwards and supports a bounded zoom selection. EMA overlays use the existing backend indicator function. Historical navigation uses UTC timestamps. Playback walks the loaded candle page and does not run the trading simulator.

An explicit evaluation requests the Phase 2 snapshot at the selected cutoff and passes it to the Phase 3 registry. Optional Phase 4 evaluation requires the user to supply a verified instrument tick size. No tick size is inferred. This is a fresh point-in-time evaluation, not a persisted signal lifecycle. Session evidence is not supplied to this adapter, so session-dependent eligibility may be unavailable.

The chart draws returned feature boundaries and lifecycles, with individual type and group filters. Evidence timestamps are confirmation timestamps. The backend limits returned evidence to the latest 500 per timeframe and supplies the full count. The selected timeframe determines the overlay set. The inspector exposes the original evidence metadata. Historical signal and trade markers are available from a selected completed experiment and are limited to the chart cutoff. Marker prices are only plotted when recorded.

The adapter currently uses UTC aggregation, without a broker calendar selector. It cannot represent broker-specific daily boundaries or verified session eligibility. Lookback duration affects warm-up and may change indicator context. A long evaluation can be expensive.

## Simulation and research

The execution, portfolio and timeline views select a completed experiment and window. They display recorded simulated data, not broker fills or live positions. Trade inspection links stored orders, signals, events and ledger entries. The portfolio view shows end-of-window accounting and configured controls. The timeline pages through recorded signal observations and execution events.

Research Lab creates immutable experiment specifications via the existing validator. Form controls cover dataset, instruments, timeframes, candidate strategies and split windows. The full JSON editor supplies instrument specifications, calendars, costs and risk settings. These assumptions must be verified by the user. Completed specifications cannot be edited. Comparison highlights differing dataset, instrument, window and configuration assumptions.

Window charts display stored equity and ledger balances. Drawdown, periodic returns and histograms are display-only summaries of recorded values, using the existing research drawdown function. Research metrics and qualification remain the stored Phase 6 results. Charts are sampled where necessary. The AI annotation action calls the existing local Ollama annotation route for completed reports and requires confirmation. It cannot change decisions or results.

## API and connections

New REST routes are under `/api/terminal`, including catalog, candles, analysis, datasets, strategies, experiments, comparison, markers, trade details, job status and health. Query parameters are bounded where applicable. Read-only database errors are reported instead of creating empty data. Existing research routes handle authorized local actions.

The job WebSocket at `/ws/terminal/jobs/{id}` sends complete persisted status snapshots with a connection-local sequence. The client ignores duplicate or older sequence numbers, reconnects with backoff, and uses REST status checks while disconnected. The legacy replay WebSocket and its existing REST polling remain available. This is not a continuous signal, portfolio or live market feed.

## Security and performance

The application is intended for a trusted local machine. Existing endpoints do not provide authentication. Bind to `127.0.0.1` and do not expose the service to the internet. No credentials are returned by the terminal adapters. Sensitive research actions require confirmation in the UI. Existing server-side research validation and immutable record protections remain in force.

Candle responses, evidence lists, timeline pages, markers and chart series are bounded. Fetches are cancelled on context changes. Reports are currently stored as JSON in SQLite, so reading a large completed report can still consume substantial server memory. There is no persistent snapshot cache or virtualized table implementation. The legacy page and analytical sections are loaded with the main bundle.

## Run locally

From the repository root in PowerShell

```powershell
Set-Location replay-ui
npm ci
npm run test
npm run build
Set-Location ..
.\.venv312\Scripts\python.exe -m trading_agent.replay.cli serve --port 8001
```

Open `http://127.0.0.1:8001/terminal/overview`. Use the existing replay import and Phase 6 registration commands to populate local databases. The terminal never supplies sample prices or orders.

## Verification

See `docs/PHASE_7_ACCEPTANCE_REPORT.md` for observed test results and outstanding work. The optional browser smoke script uses an isolated synthetic fixture and requires Playwright and Chromium.
