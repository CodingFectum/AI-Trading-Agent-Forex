# Phase 6 acceptance report

## Status

**PARTIAL.** The research engine is implemented and exercised on synthetic data. A real broker-specific historical experiment, long-run performance, independent statistical calibration and local Ollama annotation have not been verified in this environment. No live trading or Phase 7 UI was added.

## Implemented

- `src/trading_agent/research/datasets.py` and `store.py` provide UTC normalization, validation, overlap checks, fingerprints, SQLite persistence and immutable completed results.
- `splits.py` and `experiments.py` provide chronological windows, protected tuning views, candidate selection, comparisons and qualification.
- `runner.py` connects the existing Phase 2–5 bridge with explicit cost and instrument assumptions.
- `analytics.py` provides equity/trade metrics, block bootstrap, Monte Carlo, approximate multiple-test adjustment and sample warnings.
- `jobs.py`, `api.py`, `reports.py` and `cli.py` provide background jobs, REST operations, JSON/Markdown reports and optional constrained annotations.
- `src/trading_agent/replay/api.py` mounts the new routes. `tests/test_research.py` and `examples/phase6.eurusd.template.json` provide verification and an illustrative configuration.

## Automated verification

Run `python -m pytest -q` from the repository root. Final observed results are recorded below.

## Integration and leakage evidence

Synthetic tests exercise actual Phase 2–5 computation, multiple symbols/timeframes, future-prefix invariance, and a validated Phase 4 signal through actual Phase 5 risk, fill, exit and accounting. Other tests exercise isolated selection, protected test rows, immutable persistence, background API completion and report retrieval. AI tests use a stub to verify reference validation and separation from immutable results.

## Statistical limitations and outstanding work

- No genuine historical dataset or broker contract/calendar verification was available for an end-to-end research run.
- Real local Ollama inference and Windows execution remain unverified for this phase.
- Bootstrap and FDR diagnostics require adequate samples and assumptions. Their calibration has not been independently validated. DSR and PBO remain unimplemented.
- There is no automatic ROBUST classification. Review out-of-sample independence, stress coverage and repeated research before making a qualification decision.
- Execution uses the Phase 5 fixed-spread model. Long-run runtime and memory use need benchmarking on a year of real M1 data.
- Background jobs are single-process and restart as failed after interruption. No resumable distributed scheduler is provided.
- Full trade-level slippage attribution for non-market orders and tick-level execution fidelity remain unverified.

## Acceptance checklist

| Requirement | Status | Evidence or limitation |
| --- | --- | --- |
| Reproducible experiments | PASS | Fingerprints, seeded tests and repeatable synthetic runs |
| Phase 1–5 pipeline | PASS | Actual bridge integration plus simulated fill/ledger test |
| Chronological separation | PASS | Protected tuning rows and overlap rejection |
| Future-data leakage | PASS | Prefix and existing intelligence regression tests |
| Walk-forward | PASS | Rolling/expanding and embargo tests |
| OOS metrics | PASS | Known-value synthetic metric tests |
| Statistical uncertainty | PARTIAL | Block bootstrap implemented, calibration remains unverified |
| Strategy/regime comparison | PARTIAL | Frozen candidate reports and group metrics, real-data validation pending |
| Sensitivity and costs | PARTIAL | Candidate variations and cost multipliers tested synthetically |
| Monte Carlo | PASS | Seeded block-resampling tests and documented assumptions |
| Multiple testing | PARTIAL | Approximate block tests and BY adjustment, DSR/PBO absent |
| AI isolation | PARTIAL | Structured annotation tests, real Ollama unavailable |
| Traceable reports | PASS | Persistent report, ledger, events and API tests |
| Regression suite | PASS | See actual output below |

## Recommendation

Do not start Phase 7 or authorize live trading from this report. First verify broker assumptions and run an independent historical study, inspect runtime and missing-data behavior, and validate statistical assumptions on sufficient observations.

- Full suite on Linux: 275 passed, 50 subtests passed, 0 failed, 1 pytest deprecation warning (35.45 s).
- Targeted Phase 6 suite: 20 passed, 0 failed.
