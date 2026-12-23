# Simple Research

Open **Research Lab** in the local terminal. The full experiment editor remains available under **Advanced Research**.

## Reuse a local broker profile

From the project root on Windows with MT5 open on the intended account:

~~~powershell
.\.venv312\Scripts\python.exe scripts/export_broker_profile.py EURUSD GBPUSD USDJPY
~~~

The exporter reads MT5 specifications and a current spread snapshot. It sends no orders.
Open `broker-profile.json` and complete the commission and swap assumptions and the shared
session schedule. Commission is USD per lot per side. Swaps are signed USD per lot per UTC
rollover in this simulator. MT5 raw swap values can use different units; check `swap_mode`
and broker terms before converting. Raw observations are under `mt5_observed`.
Check the broker's historical session schedule, holidays, variable spreads and costs.
Use Advanced Research for differing schedules or session overrides.

Add this line to the project root `.env` and restart the server.

~~~dotenv
BROKER_PROFILE_PATH=broker-profile.json
~~~

The Research Lab loads the profile automatically. Review and confirm the assumptions
before each run. The profile is local and ignored by Git. Never put passwords or tokens
in it. To create a profile manually, copy `examples/broker-profile.example.json`.
The exporter currently supports six-letter FX symbols and USD accounts.

1. Import M1 bid candles using the existing replay importer. Register a dataset containing all desired pairs in the Market data section. The selected dates must lie inside the common coverage.
2. Select pairs and dates. A year of common history is recommended; shorter exploratory runs are clearly flagged.
3. Enter verified broker contract, volume, spread, commission and swap specifications for every pair. The simple form uses one shared weekday schedule, timezone and holiday list. Use Advanced Research for more complex schedules. The form accepts six-letter FX symbols and USD account currency.
4. Run the historical simulation. The fixed preset uses H4 structure direction, M15 displacement breaks and an M5 close beyond the setup extreme within three bars. The structural stop is the M15 extreme plus 0.1 ATR. The target is 3R from the observable confirmation quote. Orders fill at a subsequent observed M1 open through the existing risk and simulation engine. Gaps and risk rejection can change realized results.
5. Inspect portfolio and pair results, trade details, and the earlier training/validation periods. The main result uses the last 20% of the selected range. Each split starts with fresh capital. The preset has no optimization step. Cost stress reruns at 2× spread, commission and slippage.

## Definitions and limits

- UTC-aligned H4/M15/M5 bars require every M1 minute. Session-aligned bars are not used by this preset. Missing bins are discarded. Pivot confirmation requires two bars on either side. H4 context expires after eight hours.
- A structure break is a close crossing the most recently confirmed pivot. M15 displacement requires a directional candle body of at least 0.5 times the 14-bar simple mean of true range. The M5 confirmation closes beyond the M15 setup high or low.
- Slippage is two ticks per side by default. Targets are based on the confirmation quote, so actual fill R can differ. The simulator uses fixed spread and commission, stop-first intrabar ambiguity, UTC daily swap accounting and portfolio risk limits. Historical variable spreads and triple swap schedules are not reconstructed.
- Positions are requested closed at 20:45 UTC or near the end of the evaluation window. A missing next quote can leave a position open; inspect the simulation account and ledger. Results are historical estimates. No broker orders are sent.
- The preset is an independently specified research rule, not a reproduction of the earlier exploratory script's exact fills. An independently held-out dataset and longer multi-pair tests remain necessary. Large runs may take time.
