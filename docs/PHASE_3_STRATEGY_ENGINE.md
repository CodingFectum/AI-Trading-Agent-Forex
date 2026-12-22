# Phase 3 — Independent Strategy Engine

## Architecture

`trading_agent.strategy_engine` consumes Phase 2 evidence and the last closed
base candle. Each strategy is independently callable through
`evaluate(context, config)`. The registry dispatches enabled strategies in
stable order and returns errors alongside successful results. It never ranks
signals or places orders. Existing replay, risk and execution paths remain
unchanged.

```python
from trading_agent.intelligence import MarketIntelligence
from trading_agent.strategy_engine import StrategyContext, StrategyRegistry

# frames maps timeframe strings to UTC OHLCV DataFrames.
# clock is the existing replay clock in UTC epoch milliseconds.
context = StrategyContext.from_frames("EURUSD", "15m", clock, frames,
                                      MarketIntelligence())
result = StrategyRegistry({
    "fvg_retracement": {"enabled": False},
    "market_structure_breakout": {"structure_level": "external"},
}).evaluate(context)
for setup in result.results:
    print(setup.to_json())
```

Use `replay_snapshots(symbol, timeframe, frames, clocks, intelligence, registry)`
to evaluate strictly increasing replay clocks. Existing replay engine
`Engine.bars[symbol]` provides timeframe frames. Supply recorded or observed
replay close clocks. The adapter does not run the trading simulator or submit
orders. `StrategyContext.from_snapshot` also accepts a Phase 2 snapshot
computed for exactly the evaluation clock and matching base candles. Pass
instrument/session metadata through the context when available. The caller
must ensure externally supplied candles and evidence share the same source.

`SetupTimeline.record(symbol, timeframe, clock, registry_result)` optionally
records status transitions for selected setup IDs across replay clocks.
Superseded selections are recorded as expired with an explanatory reason.
Registry errors leave the previous observation intact. This in-memory log
does not affect strategy qualification.

## Rules

The following are mirrored for bullish and bearish setups. All price
confirmations use closed candles. The latest relevant event is selected
deterministically, with external structure preferred for equal timestamps.

| Strategy ID | Mandatory evidence and confirmation |
| --- | --- |
| `liquidity_sweep_reversal` | A recently swept opposite-side level, its confirmed rejection, directional BOS/CHoCH/MSS after rejection, then a valid directional zone created at or after that event and a confirmed retest. A wick alone cannot complete a setup. |
| `market_structure_breakout` | Confirmed BOS, CHoCH or MSS referencing the broken swing. Optional displacement requirement uses Phase 2's displacement flag. By default a later candle must retest the broken level and close beyond it with a directional body. With retest disabled the break close is the trigger. An opposing active confirmed swing supplies invalidation. |
| `fvg_retracement` | Active directional FVG or inverse FVG, a recent touch and directional close away from its proximal edge. Fully mitigated, expired and invalidated zones are excluded. |
| `order_block_breaker_retest` | Active order block, breaker or mitigation block with a traceable originating structure event, recent touch and directional close away from the zone. |
| `premium_discount_reversal` | Price inside the active dealing range's discount half for a bullish setup or premium half for bearish. A CHoCH/MSS or rejected sweep must occur during that location state, followed by a directional candle. Location alone is insufficient. |
| `trend_pullback_continuation` | Directional trend regime, latest confirmed structure a matching BOS, matching valid zone created at or after the BOS, then a directional retest. Ranging is rejected by default. If explicitly allowed, the latest BOS supplies direction in a ranging regime. |
| `multi_timeframe_confluence` | Fresh agreeing higher-timeframe regimes, matching intermediate structure and matching base structure with a recent directional close beyond the broken level. Missing, neutral or conflicting context cannot complete a setup. |

For zone retests, a Phase 2 touch must be recent. The confirming candle must
intersect the zone or cross the proximal edge with its close since the
previous contiguous candle. A touch alone is insufficient. The strategy uses
the Phase 2 lifecycle, including first-touch time and invalidation.

## Configuration

Configure each stable ID independently using `StrategyConfig` or a mapping.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `enabled` | true | Include in registry dispatch |
| `lookback_bars` | 20 | Maximum age of recent evidence in timeframe-duration units |
| `confirmation_bars` | 3 | Maximum age of zone touch or base confirmation |
| `max_targets` | 2 | Maximum opposing liquidity objectives |
| `structure_level` | any | `any`, `internal`, or `external` |
| `require_displacement` | true | Require Phase 2 displacement on breakout |
| `require_retest` | true | Require breakout retest |
| `allow_ranging` | false | Permit explicitly configured ranging exception for trend pullbacks |
| `higher_timeframes` | 4h, 1d | Required higher contexts |
| `intermediate_timeframe` | 1h | Required intermediate structure |
| `max_context_age_bars` | 4 | Maximum age of required higher/intermediate closed data |
| `conflict_policy` | WATCH | WATCH, INCOMPLETE or NO_SETUP |
| `version` | 1 | User version plus deterministic configuration fingerprint in output |

Time windows use elapsed UTC time, so weekends can expire setups. Higher
contexts must be above the intermediate timeframe, which must be above the
base timeframe. A different configuration may be supplied for each strategy.
Breakout and multi-timeframe confirmations require continuous base closes
since the break. A close back through the broken level invalidates that
setup even if price subsequently recovers.

## Result and prices

`StrategyResult` includes strategy ID/name, symbol, timeframe, evaluation
timestamp, direction, status, stable setup ID, evidence IDs and compact
references, conditions met/missing, entry zone, indicative preferred entry,
entry trigger, stop, target zones, invalidation condition, estimated
risk/reward, explanation and configuration version.

Status is `NO_SETUP`, `WATCH`, `INCOMPLETE`, `COMPLETE`,
`INVALIDATED` or `EXPIRED`. A complete result requires directional
confirmation, a structural entry area, a structural stop and at least one
opposing active liquidity objective. Missing values remain null or empty.
A result is an evaluation at a clock, not a persisted trade or order.

The preferred entry is the observed confirming candle close, an indicative
reference that can differ from a later executable price. The stop is the
zone's distal edge, the sweep extreme when more conservative, or the opposing
confirmed swing for a structure breakout. Targets are the nearest eligible
opposing swing/equal/day/week/session liquidity levels in the base timeframe.
The estimated ratio is distance to the first target divided by distance to
the stop. No spread, slippage, sizing or realized return is implied.

Examples

- COMPLETE requires a confirmed bullish retest, an observed close, a valid
  structural stop below it and an identified opposing level above it.
- INCOMPLETE preserves evidence when the retest exists but no opposing
  target is available.
- INVALIDATED reports a broken breakout level or invalidated zone.
  EXPIRED reports evidence that has exceeded its allowed lifetime.

## Traceability and time

`evidence_refs` points to the original Phase 2 feature ID, timeframe, type,
creation time, revision time and lifecycle. The result does not duplicate
the original feature. Retain the Phase 2 snapshot to resolve IDs and origins.
The context rejects future revisions, duplicate IDs, mismatched symbols and
inconsistent clocks. The Phase 2 adapter additionally validates fixed-duration
intraday close times and rejects independently supplied candles outside
configured broker sessions. Non-UTC daily bars require a matching calendar.
Phase 2 records sweep/rejection, zone touch and dealing-range location times
for causal strategy checks. Premium/discount reversal confirmation must occur
after the current location state began.

## Verification and limitations

Synthetic tests cover both directions for each strategy, missing evidence,
invalidated zones, missing targets, configuration, independent dispatch,
serialization, conflicting timeframes and prefix invariance. Separate tests
exercise actual Phase 2 evidence and replay clocks. The full regression suite
and frontend build are recorded in the completion report.

This is a batch research engine. Recomputing Phase 2 at each replay clock is
correctness-oriented and can be expensive for long histories. No real broker
execution, profitability, out-of-sample performance or live latency has been
verified. The local replay database contained no historical candles for this
verification. Different broker schedules and actual historical datasets still
need environment-specific validation. Phase 4 ranking, Phase 5 sizing and
execution changes, and later phases remain outside this implementation.

## Acceptance report

### Architecture and files

The seven modules in `src/trading_agent/strategy_engine/strategies/` implement
independent evaluation. Its `common.py` supplies shared evidence and stop
lookup. The package's `core.py`, `models.py`, `registry.py` and
`timeline.py` provide context validation, typed results, dispatch and optional
transition logging. `__init__.py` exposes the public interface.

Phase 2 integration changes are in
`src/trading_agent/intelligence/engine.py`,
`src/trading_agent/intelligence/liquidity.py` and
`src/trading_agent/intelligence/zones.py`. These validate candle closes and
broker sessions, and retain sweep, touch and range-location timestamps.
`tests/test_intelligence.py` covers the input checks and DST days.
`tests/test_strategy_engine.py` covers strategy contracts and integration.
This document records the rules and verification. Existing replay execution,
risk management, API and legacy strategy code are unchanged.

### Verification

The full Python suite ran with
`PYTHONPATH=src python -m unittest discover -s tests -q`.
The frontend production build ran with `cd replay-ui && npm run build`.
Python compilation also passed with `python -m compileall -q src tests`.
The full suite passed 82 tests, with 0 failures and 0 skips. The test client
emitted a Starlette/httpx deprecation warning. TypeScript and Vite built
successfully with 28 modules transformed.

| Acceptance | Status | Evidence |
| --- | --- | --- |
| Seven independent strategies | PASS | Separate modules, mirrored positive fixtures and mandatory-condition negatives |
| Configurations and registry | PASS | Enable/disable, validation, simultaneous results and isolated errors tested |
| Complete setup constraints | PASS | Missing targets, stops, confirmation and structural references prevent completion |
| Evidence traceability | PASS | Exact IDs and timeframe/revision pointers checked against Phase 2 evidence |
| Lifecycle and invalidation | PASS | Invalid zones, breakout recross, expiry and timeline transitions tested |
| No future data and determinism | PASS | Both directions and all strategies tested with appended future candles; Phase 2 prefix and replay comparisons passed |
| Existing functionality | PASS | Full Python regression and production frontend build |
| Historical and live validation | BLOCKED | No historical candles in the local replay database; broker/live checks require the user's environment |

Actual Phase 2-generated synthetic evidence was also exercised for premium /
discount, order-block retests and a configured breakout. Other positive
strategy cases use controlled Phase 2-shaped evidence. These tests establish
software behavior, and do not establish trading performance.

### Recommendation

The deterministic strategy engine is ready for Phase 4 research integration.
Preserve mandatory gates when adding signal handling. Before relying on
signals in a live environment, validate the remaining end-to-end scenarios
on historical broker data, including session coverage and actual instrument
specifications. No profitability or production-trading sign-off is implied.
