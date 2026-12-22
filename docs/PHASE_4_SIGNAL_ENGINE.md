# Phase 4 — Signal Engine

## A. Executive summary

Phase 4 is implemented as a deterministic research component. It converts Phase 3 results into explainable signals using Phase 2 evidence. It does not submit orders. Synthetic verification and the existing regression suite passed. Scores are uncalibrated evidence-coverage measures.

## B. Architecture and implementation

`trading_agent.signal_engine` exposes `SignalEngine.evaluate`, `replay_signals`, typed contracts, eligibility validation, confluence evaluation and a state machine. The caller supplies the Phase 3 results and their matching Phase 2 snapshots for one UTC epoch-millisecond replay clock. A symbol must have one consistent snapshot and instrument specification per batch. No indicators or strategy conditions are recomputed.

```python
from trading_agent.signal_engine import Instrument, SignalEngine, SignalInput
from trading_agent.strategy_engine import StrategyRegistry

# ctx is the existing StrategyContext at the replay clock.
results = StrategyRegistry().evaluate(ctx).results
instrument = Instrument(ctx.symbol, tick_size=0.00001, timeframes=("15m",))
engine = SignalEngine()
batch = engine.evaluate(
    [SignalInput(r, ctx.snapshot, instrument) for r in results],
    at=ctx.at,
)
print(batch.to_json())
```

Use the actual instrument tick size and supported timeframes. Reuse the same engine across increasing replay clocks. Supply the complete set of strategy results for each clock, including current snapshots. `replay_signals` accepts increasing `(clock, inputs, events)` tuples. Separate engines represent separate replay streams.

## C. Files

Created `src/trading_agent/signal_engine/` with `__init__.py`, `models.py`, `evidence.py`, `eligibility.py`, `confluence.py`, `grouping.py`, `lifecycle.py` and `engine.py`. Created `tests/test_signal_engine.py` and this document. Modified `src/trading_agent/strategy_engine/models.py` and `core.py` to expose the setup anchor and its creation time. Sweep and premium/discount setups use their event time where available. Strategy detection rules remain unchanged.

## D. Eligibility

The validator checks the registered strategy, COMPLETE status, direction, instrument and fresh base clock, setup identity and creation time, TTL, consumption, entry, stop, structural invalidation, target provenance, confirmed conditions, evidence reference consistency and availability, and price direction and minimum reward/risk. The first target defines reward/risk. An optional verified open-session observation can be required. Missing or stale evidence does not become positive evidence. All failures are reported in `batch.decisions`; scoring cannot override them. NO_SETUP results without an identity produce a decision without a fabricated signal.

## E. Confluence and scoring

Default category weights are higher timeframe 20, structure 20, liquidity 15, entry zone 15, regime 10, independent strategy agreement 10 and session 10. Each category is credited at most once, except higher-timeframe credit is divided across configured higher timeframes and capped at its weight. A supporting category contributes 100 × weight / total weight. Missing evidence contributes zero. Each distinct conflicting root subtracts the configured penalty (default 10); the final score is clipped to 0–100. Evidence records contain source ID, type, timeframe, direction, availability, relation, root and contribution. Completeness is the fraction of enabled categories credited. Neutral observations contribute zero.

Lineage follows Phase 2 origin links. Missing or cyclic ancestry cannot earn credit. Conflicting roots take precedence over supporting aliases. The latest base structure and fresh higher-timeframe regime can contradict a setup. Directional regime or structure conflicts hold the signal for review even if its numeric score is high. Session evidence is supplied by the caller and is only valid during its declared interval.

`SignalConfig` accepts weights, thresholds, minimum RR, TTL, overlap/conflict windows, price tolerances, higher timeframes, context age, session requirement, tie breakers and version. `SignalEngine(config, overrides={(symbol, timeframe): config})` supports per-instrument/timeframe policies. The output records a version and configuration fingerprint. Default thresholds are 80 high, 60 standard and 40 low. Below low or with unresolved direction conflict the classification is WATCH. Mandatory failures are rejected or retained as developing WATCH where appropriate. Scores are not probabilities and have not been statistically calibrated.

## F. Agreement, grouping and conflicts

Grouping requires the same symbol, direction, timeframe, configuration and tick size, close entry/stop geometry, compatible creation times, identical trigger and invalidation text, and shared structural lineage. Matching prices alone are related observations. Shared roots alone do not earn agreement. Distinct substantive roots from different strategies with shared structural context can earn one agreement contribution. Every original result remains in `source_results`. Group IDs are stable within a stream. Opposing eligible opportunities within the conflict window are held at WATCH, and previously live signals are cancelled when the conflict is discovered. No highest-score direction is selected automatically.

## G. Lifecycle

All transitions carry a signal ID, previous and new states, replay timestamp, condition, evidence IDs and reason. DETECTED can become WATCH, QUALIFIED, REJECTED, EXPIRED, INVALIDATED or CANCELLED. WATCH can qualify or terminate. QUALIFIED can become ACTIVE, EXPIRED, INVALIDATED or CANCELLED. ACTIVE can become TRIGGERED, EXPIRED, INVALIDATED or CANCELLED. Terminal states do not reopen.

Qualification requires the gates and sufficient confluence. Activation and trigger require explicit replay observations referencing the current confirmed setup anchor and an eligible result. The trigger price must match the Phase 3 observed preferred entry. Invalidation requires the invalidated anchor or a current opposing structural break at or beyond the stop. It takes precedence over activation. Expiry is creation time plus TTL in base bars. Cancellation can be explicitly requested with confirmed evidence or occur on conflict, consumed entry or loss of qualification. A trigger records a signal event and consumes the setup ID. The caller must provide the observations. No broker action occurs. Repeating an identical batch at the same clock returns the same result; a different batch at that clock or a backwards clock is rejected.

## H. Schema and ranking

`Signal` contains signal/group IDs, symbol, direction, timeframe, strategy/setup IDs, state, classification, score and breakdown, completeness, supporting/conflicting IDs, entry zone and price, stop, targets, invalidation, RR, lifecycle timestamps, reasons, configuration version, explanation and rank. `SignalBatch` includes decisions, original results, overlaps, transitions and event errors. JSON serialization is deterministic. Retain the corresponding Phase 2 snapshot to resolve evidence IDs.

Only QUALIFIED and ACTIVE signals are ranked. The default batch-wide tie order is descending score, priority, completeness and detection recency, then ascending stable signal ID. The configured tie order can be changed. Ranking does not change eligibility. Multiple symbols can rank simultaneously.

## Examples

These examples refer to synthetic fixtures in `tests/test_signal_engine.py`.

| Case | Result |
| --- | --- |
| Complete setup with 38.33 evidence points and a zero low threshold | QUALIFIED, LOW_PRIORITY, rank 1 |
| Missing stop | REJECTED with MISSING_STOP_LOSS |
| Same 38.33 points with default thresholds | WATCH with INSUFFICIENT_CONFLUENCE |
| Opposing eligible setups within the conflict window | Both WATCH with CONFLICTING_DIRECTION |
| Confirmed opposing break through the stop | INVALIDATED with the supplied structural reason |

## I. Determinism and look-ahead

Snapshots, frame closes, feature revisions and strategy evaluation clocks are checked against the replay timestamp. Feature lineage and reference metadata must match. Higher-timeframe context must be closed and sufficiently recent. The engine uses stable hashes and deterministic ordering. Tests compare repeated replay streams, input permutations and an actual synthetic Phase 2→3→4 pipeline with future candles appended versus a prefix. The caller must use the existing closed-candle Phase 2 snapshot pipeline.

## J. Test results

`PYTHONPATH=src python -m unittest discover -s tests -q` ran 102 tests, 102 passed, 0 failed, 0 skipped. The suite emitted a Starlette test-client deprecation warning. The signal suite covers both directions, mandatory failures, scoring and lineage deduplication, group agreement and conflict, lifecycle and invalidation, clock and ranking determinism, and end-to-end prefix invariance.

`cd replay-ui && npm run build` passed TypeScript and Vite production build with Vite 6.4.6. npm warned about the inherited http-proxy configuration.

## K. Known limitations

Signal state and consumed IDs live in memory. Rebuild them by replaying the same inputs and events after a restart. Grouping uses conservative geometry and exact trigger/invalidation descriptions, so semantically similar descriptions may remain separate. Lifecycle observations and verified session context are supplied by the caller. Scores, thresholds and tolerances have no performance calibration. No real-market profitability, live execution or Phase 5 allocation has been validated. There is no dashboard or API redesign in this phase.

## L. Acceptance checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| Mandatory gates and rejection reasons | PASS | Positive and negative eligibility tests |
| Confluence, configurable scoring and deduplication | PASS | Weight, lineage, missing/conflicting evidence tests |
| Grouping and visible conflicts | PASS | Duplicate, independent and opposing setup tests |
| Lifecycle and invalidation | PASS | Transition, expiry, consumption and invalidation tests |
| Standard schema and traceability | PASS | Typed output, JSON and source-result tests |
| Determinism and no future data | PASS | Prefix, replay and future-reference tests |
| Phase 3 integration | PASS | Synthetic real-engine pipeline test |
| Existing functionality | PASS | Full Python regression and frontend build |

## M. Final recommendation

Phase 4 meets its implementation and synthetic verification criteria and integrates with Phase 3 through the tested contracts. It is ready to begin Phase 5. Real-market calibration remains outstanding and belongs to later validation. No Phase 5 work was started.
