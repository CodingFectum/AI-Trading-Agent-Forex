# Phase 6 — Research engine

## Architecture assessment and implementation plan

Phase 1 supplies UTC M1 validation, aggregation and historical import in replay/data.py and broker calendars in data/sessions.py. Phase 2's MarketIntelligence produces causal evidence and regime revisions. Phase 3's StrategyRegistry evaluates seven independent strategies. Phase 4's SignalEngine validates and ranks evidence. Phase 5's ResearchPipeline, SignalAdapter, Simulator and Portfolio connect those components to simulated execution and a reconciled ledger. The bridge rebuilds prefixes at each decision and can be expensive. The legacy replay dashboard runs its own rules/Ollama path and does not expose this pipeline. Existing backtest metrics and replay persistence remain available separately.

Plan

1. Register validated, fingerprinted M1 datasets with provenance and explicit gaps.
2. Persist immutable experiment definitions and results, with chronological partitions and isolated tuning inputs.
3. Run the Phase 5 bridge with explicit instrument, calendar, risk and cost assumptions.
4. Compute causal trade and equity analytics, walk-forward results and reproducible robustness diagnostics.
5. Expose background research jobs through the existing FastAPI application, with cancellation and reports.
6. Test causal boundaries, accounting, repeatability and API behavior; document assumptions and outstanding limitations.

Phase 6 is research only. No live orders, automatic strategy promotion or dashboard changes are planned.

## Implementation and workflow

The `trading_agent.research` package adds content-addressed datasets, immutable experiment definitions and completed results, causal walk-forward orchestration, descriptive analytics, statistical diagnostics, reports and background jobs. The existing replay API mounts the research router. The legacy replay UI is unchanged.

1. Import M1 candles using the existing replay importer. Register a snapshot of the replay database with source and price-basis provenance.
2. Supply verified instrument specifications, actual broker calendars, explicit spread, commission, swap and slippage assumptions, candidate configurations and UTC windows.
3. Create an experiment. Its configuration and source/environment fingerprints are fixed at creation.
4. Run it. The runner passes closed M1 prefixes through the Phase 5 ResearchPipeline, which invokes Phase 2 intelligence, Phase 3 strategies and Phase 4 signal eligibility. Phase 5 performs risk checks, fills and accounting.
5. Review validation selection, all OOS windows, costs, rejected signals/orders, trade and ledger traces, sensitivity and uncertainty. Export JSON or Markdown.

### Dataset versioning

The dataset ID hashes canonical UTC M1 OHLCV rows, provenance and quality metadata. Timezone-aware indexes are normalized to UTC. Naive timestamps, duplicates, invalid OHLCV and unsorted rows are rejected. Gaps are counted and never filled. Gap counts include possible scheduled closures. Overlapping conflicting registered prices are rejected unless a separate version is explicitly allowed.

Only bid M1 datasets can be simulated. M5, M15, H1 and H4 are derived from complete M1 bins using the configured session calendar. Missing bins are discarded by the existing aggregators. Source, spread/ask availability, tick volume and cost limitations should be recorded in provenance. Spread and costs in this simulator are explicit assumptions rather than reconstructed historical quotes.

### Separation and walk-forward

Windows are half-open UTC millisecond intervals. Training precedes validation, which precedes testing. Embargo gaps may be specified when generating windows with `walk_forward`. Test windows cannot overlap one another or any validation window. All protected test rows are removed from every tuning view, including warm-up. Each runner receives only rows before its period end. Expanding training windows can therefore contain gaps where protected tests were removed. Missing minutes are not invented.

Each candidate is evaluated on training and validation. With multiple candidates, selection uses validation closed net P&L, a minimum trade count and a stable ID tie-break. A single fixed candidate needs no selection. No test metrics enter selection. Optional comparisons evaluate predeclared candidates on OOS windows after selection. Reusing those results to design another experiment compromises independence.

Warm-up uses at most the configured number of preceding calendar days, without opening positions before the evaluation period. Each period starts with a fresh account. Open positions at the end are marked, not force-closed. Short warm-ups can leave features unavailable. The aggregate closed-trade curve combines independent windows and is labeled accordingly.

### Analytics and uncertainty

Per-window metrics use sampled marked equity and closed trade net P&L. Group and cross-window curves use cumulative closed P&L and are not a continuous portfolio. Strategy groups may contain grouped strategy IDs to avoid double-counting. Trade return on initial equity is distinct from R, which uses initial trade risk. Profit factor is undefined when there are no losses.

Daily Sharpe and Sortino use observed UTC daily equity returns, 252-day annualization and at least 20 observed days. Calmar uses elapsed calendar time and maximum drawdown. These estimates can be unreliable with irregular observations or autocorrelation. Undefined metrics are null. Drawdown duration, exposure and costs are sampled from simulation data.

Moving-block bootstrap resamples ordered closed-trade cash P&L with a fixed seed. It reports percentile intervals for mean and win rate and simulated equity/drawdown quantiles when at least ten trades and two blocks are available. The default block is five trades. These estimates assume approximately stationary local dependence and do not rerun sizing or fills. They do not predict real-world probabilities.

The centered block-bootstrap mean test requires at least 20 trades and four blocks. Benjamini–Yekutieli adjustment is provided for valid p-values across the declared candidate family. Bootstrap p-values are approximate and may be poorly calibrated for nonstationary or dependent trades. The adjustment cannot account for unrecorded experiments. Deflated Sharpe and probability of backtest overfitting are not implemented because a defensible trial-return matrix and selection protocol are not yet provided.

### Robustness and qualification

Provide multiple fixed candidates to test strategy, signal, risk, exit and timeframe variations. Validation results show sensitivity. Enable `compare_candidates` for frozen OOS comparisons, daily aligned return correlations and shared evidence-root counts. Correlation requires 20 common, nonconstant daily returns. Cost multipliers scale spread, commission and slippage for the selected configuration; swaps remain fixed. Zero slippage stays zero under multiplication. Use explicit nonzero assumptions where justified.

Qualification is research-only. Thresholds in `qualification_rules` control minimum trades, drawdown, window consistency and regime sample sizes. A small sample is INSUFFICIENT_DATA. PROMISING additionally requires positive bootstrap evidence, positive stressed results, multiple candidates and regime coverage. ROBUST and REJECTED require independent review and are never assigned automatically. A promising label is not evidence of a proven trading edge or permission to trade live.

### AI

The optional annotation endpoint calls local Ollama only after completion. It accepts constrained observation categories with whitelisted metric references and stores notes separately. It cannot modify experiment results or access the optimization workflow. An unavailable model leaves deterministic results intact. Suggestions require a new independently validated experiment. The annotation feature does not generate unrestricted strategy recommendations.

### API

All routes are under `/api/research`.

| Method | Path | Purpose |
| --- | --- | --- |
| POST / GET | `/datasets` | Snapshot replay candles / list versions |
| POST / GET | `/experiments` | Create / list experiments |
| GET | `/experiments/{id}` | Definition and result |
| POST | `/experiments/{id}/start` | Start background work |
| POST | `/experiments/{id}/cancel` | Request cancellation |
| GET | `/experiments/{id}/status` | Progress and failure reason |
| GET | `/experiments/{id}/results/{section}` | performance, walk-forward, robustness, groups or report |
| GET | `/experiments/{id}/report.md` | Human-readable report |
| GET | `/compare?ids=id1,id2` | Compare completed experiments |
| POST | `/experiments/{id}/annotations` | Optional local AI note |

Jobs use a single background worker and cooperative cancellation between observed minutes. Run one API process per research database. Interrupted jobs are marked FAILED on startup and must be recreated. This is a local research API without authentication. Do not expose it publicly.

### Local usage

Register only after confirming the source price basis:

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.research.cli register --symbols EURUSD --source "HistData" --price-basis bid
```

Copy `examples/phase6.eurusd.template.json` to a new file. Replace the dataset ID, dates, calendar, instrument specifications, costs and provenance. The template deliberately sets `verified` to false. Set it to true only after checking the actual broker specifications. The example values are illustrative.

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.research.cli run my-experiment.json
.\.venv312\Scripts\python.exe -m trading_agent.research.cli list
.\.venv312\Scripts\python.exe -m trading_agent.research.cli report EXPERIMENT_ID --format json --output report.json
```

Use `walk_forward(start, end, train_ms, validation_ms, test_ms, embargo_ms=..., expanding=...)` to generate windows in Python. Durations are calendar milliseconds. Windows advance by validation plus test plus embargo intervals to keep validation disjoint from protected tests.

### Limitations

Full-prefix intelligence reconstruction is expensive on long M1 histories. No distributed queue, crash-resume checkpoint, broker quote reconstruction, automatic holiday verification or authenticated multi-user isolation is provided. Reports can be large. Cost stress is deterministic fixed-cost scaling and does not model order-book depth. Candidate comparison and qualification require independent review. No real historical edge or live broker fidelity has been established.
