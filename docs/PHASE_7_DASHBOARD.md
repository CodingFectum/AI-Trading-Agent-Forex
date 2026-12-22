# Phase 7 — Trading Intelligence Dashboard

## Scope

The terminal is a local historical research interface. It has no live order placement or live broker portfolio. Legacy replay remains at `/replay`. Bind the unauthenticated local server to 127.0.0.1.

The `trading_agent.terminal` adapters read Phase 1–6 outputs. Existing research endpoints handle validated experiment creation, start, cancellation and optional local AI annotation. The browser makes no trading or risk decisions.

## Market and evidence

Market Explorer supports M1, M5, M15, H1, H4 and D1, instrument selection, UTC cutoff, earlier candles, zoom and loaded-page playback. Each candle includes its actual close time. Broker daily bars can span 23 or 25 hours across daylight-saving transitions.

Strict UTC aggregation is the default. Select an experiment as the calendar source to use its explicitly verified instrument and configured broker calendar. A configuration assertion does not independently verify a broker schedule. Missing scheduled minutes are never filled. The quality panel audits observed data and reports scheduled gaps when a calendar is supplied. An always-open instrument has no separate broker calendar audit.

Evidence evaluation uses the existing intelligence and strategy engines. Optional signal evaluation requires an explicitly supplied verified tick size. The chart groups structure, liquidity, FVG, zones and regime evidence and supports filtering and inspection. It suppresses evidence whose confirmation or latest revision is later than the displayed cutoff. Results are capped at the latest 500 features per timeframe, so an older feature may be absent. A snapshot is not a historical sequence of all revisions. Change the cutoff and reevaluate to inspect an earlier state.

## Records and risk

Strategy Monitor and Signal Center distinguish point-in-time evaluation from recorded simulation observations. Completed reports support strategy, signal-state and date filters. Setup counts refer to distinct IDs in recorded eligibility decisions, not all historical setups. The signal-state filter applies to signal observations. Full Phase 3 setup transitions and Phase 4 transition histories are not persisted in these reports.

Trace navigation follows explicit setup, signal, order and trade identifiers. The event sequence shows recorded risk, fill and accounting events when present. Missing links are displayed. The report may lack full setup details or a fill for a rejected signal.

Portfolio views describe the end of the selected simulation window. They show open positions, pending remaining volume, initial monetary risk, entry-basis instrument and native-currency legs, configured correlation group membership and available position-count and drawdown limit utilization. Currency legs are not converted into account currency. These descriptive values are not the simulator's marked risk decisions. Missing mark prices, historical utilization and full risk-limit exposure series cannot be reconstructed from the stored report.

## Research

Research Lab creates immutable experiment specifications using the existing validator. Split windows, dataset, instruments, candidates, calendars and costs are explicit. The full JSON editor remains available. Comparison highlights different assumptions. The research views distinguish training and validation selection from out-of-sample evaluation. Regime groups, candidate sensitivity, cost stress, Monte Carlo percentile ranges, correlation and uncertainty are shown when stored. Insufficient data is reported. Test results are not fed to candidate selection.

Job status uses a WebSocket with connection-local sequence tracking, reconnect and REST fallback. It is not a live market feed. Large reports are stored as JSON and can require substantial memory to read.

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

Open [the terminal](http://127.0.0.1:8001/terminal/overview). Populate the local databases using the existing replay import and research registration commands.

## Verification and performance

See `docs/PHASE_7_ACCEPTANCE_REPORT.md` for actual results and remaining gaps. The browser smoke test uses isolated synthetic fixtures and temporary databases.

The snapshot cache is process-local, holds at most four entries, deduplicates concurrent requests and keys on the database and WAL file metadata, cutoff, lookback, tick size and calendar. It is not a replacement for data versioning. Long first evaluations can be slow. Profile without touching local data using

```powershell
.\.venv312\Scripts\python.exe scripts\profile_terminal.py --minutes 10080
```
