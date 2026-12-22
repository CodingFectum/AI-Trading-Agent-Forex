# Phase 5 — Risk management and simulated execution

## A. Executive summary

The new `trading_agent.risk_execution` package provides a deterministic, simulation-only risk and execution path. It accepts Phase 4 qualified signals, sizes against explicit specifications, reserves portfolio capacity and simulates M1 bid candles. No live broker client or order submission is used. The legacy replay engine remains unchanged.

## B. Architecture

| Component | Responsibility |
| --- | --- |
| `specs.py` | Instrument specifications, timestamped FX conversion, price and volume rounding |
| `models.py` | Typed proposals, policies, orders, trades and risk decisions |
| `risk.py` | Central risk checks, sizing and sequential capacity allocation |
| `accounting.py` | Account-currency ledger, marks, margin, loss limits and trade transitions |
| `simulator.py` | M1 execution, orders, exits, financing and stop management |
| `bridge.py` | Phase 1 frame validation, Phase 2–4 pipeline and signal adapter |

The research pipeline calls existing intelligence, strategy and signal components. It receives only closed M1 prefixes. It can be replaced with another provider returning a Phase 4 batch at the same clock. The adapter converts QUALIFIED, ACTIVE or TRIGGERED signals into one next-open market intent per signal ID. A Phase 3 invalidation reported through Phase 4 queues a structural exit at the next observed open.

## C. Files

Created `src/trading_agent/risk_execution/{__init__,specs,models,risk,accounting,simulator,bridge}.py`, `tests/test_risk_execution.py` and this document. Existing strategy, signal, replay, risk and broker modules remain unchanged.

## D. Instrument specifications

`InstrumentSpec` requires symbol, base, quote, contract size, volume minimum/maximum/step, tick and pip sizes, leverage, spread, account currency, commission, specification source and verification flag. Optional quote tick value must match contract size × tick size. Optional long/short swap is in account currency per lot per UTC rollover. Commission is account currency per lot per side.

The risk manager rejects unverified or mismatched specifications, missing conversion rates and unaligned order/stop/target prices. A named broker calendar is required for execution. Supply the existing broker calendar format through `Simulator(calendars={name: config})`. `ALWAYS_OPEN` is an explicit synthetic or continuous-market assumption. A missing calendar blocks trading. Verify actual contract details and schedules with the broker before using historical simulations. Setting `verified=True` records the caller's assertion.

## E. Sizing and currency conversion

For one lot, loss is the absolute entry-to-adverse-stop-fill distance × contract size, converted to account currency, plus entry and exit commission. Stop slippage and adverse tick rounding are included. Budget is the smaller of equity × risk fraction and maximum monetary risk. Volume is floored to the volume step, capped by maximum volume and portfolio limits. If minimum volume cannot fit, the trade is rejected. A fill is rechecked at its actual simulated price and cannot exceed the reserved volume.

FX rates use only quotes available at or before the event time, with a configurable maximum age. Direct, inverse and deterministic cross paths are supported. Bid/ask sides distinguish proceeds from liabilities. When the account is the instrument's base currency, quote P&L is converted using the execution price. Other conversions use the available FX quote graph. Missing or stale rates block sizing.

Worked sizing example using a synthetic EURUSD contract of 100,000 units, USD account, 0.01 lot step, entry 1.1003, stop 1.0990, slippage 0.0001 and commission $3.50 per lot per side. The adverse stop fill is 1.0989. Loss per lot is 0.0014 × 100,000 + $7 = $147. On $10,000 equity with a 1% test budget, floor(100 / 147, 0.01) = 0.68 lots, risking $99.96 before other portfolio caps. Test values are illustrative.

## F. Portfolio controls

Risk checks cover per-trade fraction and cash cap, open and pending stop risk, position count, gross notional, instrument, currency, direction and configured correlation-group exposure, margin, daily/weekly equity loss, drawdown and consecutive losses. All limits are configurable in `RiskConfig`. Defaults start at 10,000 account units, 0.25% risk and 1× gross exposure for development.

Proposals are processed in stable signal-ID order with immediate reservations. Pending and open positions consume capacity. At fill, the reservation is excluded and risk is recalculated before opening. Exposure is gross and does not credit hedges. Currency exposure counts each leg; directional exposure groups BUY and SELL notionals. Static correlation groups conservatively sum gross notional and do not estimate changing correlations.

Daily and weekly limits use UTC period baselines and latch until the next period. Drawdown and consecutive-loss blocks latch for the simulator's lifetime. The kill switch blocks new orders and cancels pending ones. Existing positions retain their protective exits. A fresh simulator is needed to clear latched limits.

## G. Orders and execution

Order states cover created, pending, partial fill, filled, cancelled, rejected and expired. Trade transitions cover creation, risk approval, pending, open, partial close and terminal outcomes. Duplicate signal submissions are rejected. A partial fill cap uses immediate-or-cancel behavior and releases the remainder.

Bars are UTC M1 **bid** OHLC. Ask is bid plus the configured fixed spread. Market orders execute at the next observed open with adverse slippage and tick rounding. Stop orders gap to the opening executable quote or fill at the trigger plus slippage when touched intrabar. Limit orders conservatively fill at their limit when executable. An intrabar stop-limit activation cannot fill until a later bar. Expiry and session checks apply before fills. A gap that breaks price geometry or risk limits rejects or reduces the order.

Existing stops crossed at the open fill at the opening executable quote with slippage. Take profits behave as limits and conservatively fill at their requested tick-aligned level even on favorable gaps. If both stop and target lie in the same M1 range, the stop wins and an ambiguity event is logged. An intrabar newly opened position may stop in that bar, but target fills wait until a later bar because the price path is unknown. No tick path or order-book liquidity is invented.

## H. Exit management

`ExitPolicy` configures target fractions of initial volume, break-even after the first target, close-based trailing distance and maximum holding time. The last target closes the remainder. Volume is floored to the lot step. Stop changes must tighten and remain behind the executable quote. Close-based modifications take effect on the next bar. The adapter accepts one exit policy or a strategy-to-policy mapping. Conflicting policies within a grouped signal reject the proposal. Manual or structural exits use `request_exit` and execute at the next observed open. No stop widening is supported.

## I. Accounting and ledger

Balance equals starting balance plus realized P&L, commissions and swap. Equity adds marked unrealized P&L. Margin is gross open notional divided by configured leverage. Free margin equals equity minus used margin. Peak equity and maximum drawdown are sampled at observed opens and closes. Swap is charged for elapsed UTC rollovers using the configured per-lot amounts.

Example from the synthetic execution fixture, with zero slippage and 0.0002 spread. A 0.78-lot EURUSD buy fills at 1.1002. Half exits at 1.1020 for $70.20 and half at 1.1040 for $148.20. Entry and exit commissions total $5.46. The final balance is $10,212.94, with $218.40 gross realized and $212.94 net. Initial stop risk was $99.06. The ledger reconciles each balance change. `trade_report` includes duration, net P&L and R-multiple.

## J. Events and determinism

Events carry replay timestamps and signal/order/trade links where applicable. They cover risk decisions, sizing, reservations, order activation, fills, transitions, stop changes, exits, fees, swap, margin changes, risk limits and the kill switch. `portfolio.ledger`, `portfolio.events`, `portfolio.snapshot(at)`, `portfolio.trade_report(at)` and `portfolio.reconcile()` expose results. `sim.export_report()` returns a deterministic JSON report with specifications, configuration, orders, trades, ledger, events and the current account.

`replay` is an iterator over observed minutes. Playback speed has no effect on execution. Only closed prefixes reach the pipeline. Missing minutes are not synthesized. The simulator leaves open positions marked at the end of input. The caller may request an exit and provide a subsequent observed bar.

Example usage with explicitly verified broker specifications

```python
from trading_agent.risk_execution import Simulator, ResearchPipeline, replay

# specs maps symbols to InstrumentSpec; frames are Phase 1 UTC M1 DataFrames.
sim = Simulator(specs, calendars=broker_calendars)
pipeline = ResearchPipeline(specs, timeframe="15m", calendars=broker_calendars)
for timestamp, snapshot in replay(frames, sim, pipeline):
    pass
assert sim.portfolio.reconcile()
trades = sim.portfolio.trade_report(timestamp)
```

## K. Test results

The Python suite and targeted risk/execution tests cover synthetic contracts, currency conversion, sizing and rounding, limits and reservations, order types and gaps, partial fills/exits, stop changes, swap, reconciliation, replay prefix behavior and a Phase 2→3→4→5 integration path. See the final verification section below for actual command results.

## L. Known limitations

No actual broker specifications, spread history, liquidity, holidays or financing rates were independently verified in this environment. Fixed spreads, constant slippage, per-lot fees, UTC swap rollover and group-based correlation are explicit approximations. Cross-currency conversion at intrabar fills uses the last available quote. There is no tick order-book model, margin liquidation simulation or forced end-of-run closure. Loss limits block new risk and cannot prevent gap losses on open positions. Stale marks block new risk; missing FX conversion can halt marking. The pipeline rebuilds intelligence from each prefix and can be slow on long histories. State and logs are in memory and must be exported by the caller for persistence. No profitability or Phase 6 validation is claimed.

## M. Acceptance checklist

| Requirement | Status | Evidence |
| --- | --- | --- |
| Specification validation and conversion | PASS | Synthetic contract, FX and rejection tests |
| Risk sizing and portfolio reservations | PASS | Budget, volume, exposure and simultaneous proposal tests |
| Loss limits and kill switch | PASS | Daily, weekly, drawdown and consecutive-loss tests |
| Orders and conservative fills | PASS | Market, limit, stop, stop-limit, gap and ambiguity tests |
| Partial exits and trailing | PASS | Exit, stop tightening and lifecycle tests |
| Accounting | PASS | Ledger, fees, swap, equity and margin tests |
| Replay determinism | PASS | Prefix, clock and iterator tests |
| Phase 4 integration | PASS | Synthetic Phase 2–5 pipeline and signal adapter tests |
| Real broker execution fidelity | BLOCKED | No verified broker tick history or specifications supplied; live orders excluded |

## N. Final recommendation

Phase 5's simulation implementation is complete for the documented model and synthetic acceptance tests. Phase 4 integration is verified on synthetic data. Phase 6 research can begin using explicit instrument and execution assumptions. Broker-specific fidelity remains unverified and should be checked before interpreting results as representative of live fills.

### Final verification

`PYTHONPATH=src python -m unittest discover -s tests -q` ran 132 tests, 132 passed, 0 failed, 0 skipped. This includes 30 Phase 5 tests. The test client emitted a Starlette/httpx deprecation warning.

`python -m compileall -q src tests` passed. `cd replay-ui && npm run build` passed TypeScript and Vite 6.4.6 with 28 modules transformed. npm warned about the inherited http-proxy configuration. No live orders were submitted.
