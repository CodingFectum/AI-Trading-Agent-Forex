# Market intelligence

The engine produces deterministic research evidence from closed OHLCV candles.
It does not place orders, select trades, or change risk rules. Its public
entry point is `trading_agent.intelligence.MarketIntelligence`.

## Using the engine

```python
from trading_agent.intelligence import IntelligenceConfig, MarketIntelligence

engine = MarketIntelligence(IntelligenceConfig(equal_tolerance=0.00005))
# m1 is a UTC DatetimeIndex DataFrame with open/high/low/close/volume.
# as_of is an explicit UTC epoch millisecond observation time.
snapshot = engine.from_m1("EURUSD", m1, as_of=as_of, include_history=True)
# Or supply independently collected frames, keyed by 1m/5m/15m/1h/4h/1d.
snapshot = engine.snapshot("EURUSD", frames, as_of=as_of)
```

To inspect existing replay data from the project root:

```powershell
.\.venv312\Scripts\python.exe -m trading_agent.intelligence --symbol EURUSD --as-of "2026-11-20T12:00:00Z" --db data/replay.sqlite > snapshot.json
```

Use `--history` for revisions, `--calendars examples/broker-sessions.example.json`
for an instrument calendar (replace the illustrative schedule with the
broker's verified schedule), and `--sessions sessions.json` for named session
calendars. The latter is a mapping of names to calendar definitions. The Python
constructor accepts a single instrument calendar and a named sessions mapping.
Without a calendar, aggregation uses strict UTC bins. See
[broker sessions](BROKER_SESSIONS.md) for calendar fields and DST rules.

## Time and evidence

All evidence times are UTC epoch milliseconds. Candle indexes are opening times;
availability is the close time, or the supplied `close_ms` for session bars.
Only candles closed by `as_of` participate. Missing minutes are never filled.
The existing aggregators discard incomplete bins. Broker daily bars use local
rollover and scheduled minutes, including DST changes. Intraday bins cannot
straddle a closure. Pivot windows and three-candle gaps cannot span missing
intervals or scheduled breaks. This conservative rule also excludes patterns
straddling weekends. Independently supplied higher-timeframe bars must have
trustworthy close times and complete source data.

Each feature has a stable ID, type, direction, timeframe, creation timestamp,
latest revision time, lower/upper prices, method, confirmation, lifecycle,
invalidation condition, optional origin ID and metadata. IDs derive from the
symbol, timeframe and event identity. `features` contains latest revisions,
including historical and inactive features. `history` records revisions in
observation order. Consumers must inspect lifecycle and `updated_at` before
using a feature. A historical snapshot must be recomputed at its cutoff; do
not read the latest revision back into an earlier decision.

## Definitions

These are explicit algorithmic conventions. They do not establish predictive
value or a universal interpretation of discretionary terminology.

### Swings and structure

For pivot index p, a high must exceed every other high in the configured
left/right window; a low must be below every other low. Ties do not qualify.
The pivot is confirmed only at the close of p + right. Internal defaults to
2 left/2 right and external to 5/5. Strength is the distance to the nearest
competing extreme divided by ATR14 at confirmation, or null during warmup.
A same-side comparison with the previous confirmed pivot gives HH/LH or HL/LL;
equal values are marked equal. Swings become broken on a close beyond their
price or expire after the configured maximum age for pending swings.

A close above a confirmed high or below a confirmed low breaks that swing once.
Internal and external trends are tracked separately. The initial break and
same-direction breaks are BOS. A break against the previous break direction is
CHoCH. If that reversal candle also has directional body size at least
`displacement_atr × ATR14`, it is MSS instead. These events reference the broken
swing, break close, level and classification. A wick alone is insufficient.
An initial BOS is labeled initial, since there is no established direction.

### Liquidity

Confirmed swing highs/lows define buy-/sell-side levels. Two successive
same-side swings at the same structure level within the absolute
`equal_tolerance` define equal highs/lows at their mean. A level is touched
when the extreme reaches it, swept when the extreme crosses but the close
does not close beyond, and broken when the close crosses without a sweep.
A sweep is rejected only if a later close passes the sweep candle's opposite
extreme within `sweep_rejection_bars`. A close beyond the level invalidates
the sweep, and lack of confirmation expires it. Rejection is evidence of a
local response, not a guaranteed reversal.

Previous day/week ranges use UTC calendar days and Monday-based weeks.
Named session ranges use the configured calendar's trading-day rollover and
scheduled intervals. A range is emitted only after all expected minutes are
observed, allowing scheduled closures when a calendar is supplied. Without
a calendar all minutes are expected, so incomplete weekend weeks do not
produce a weekly range. Levels are superseded by the next complete range. UTC day/week levels expire
when their following calendar period ends. Named session levels remain until
the next complete named session.

### Zones

A bullish FVG at candle i requires low[i] > high[i−2]; its bounds are those
two prices. A bearish FVG requires high[i] < low[i−2]. The three bars must
be contiguous. A close beyond the distal edge invalidates the FVG and creates
an opposite inverse FVG with the same bounds. An order block is the last
opposite-body candle after the broken pivot and within the configured lookback
before a structure break. Its full high/low range forms the zone. A distal
close invalidates it and creates an opposite breaker. The first retest of an
order block that closes away from the proximal edge creates a mitigation
block. These are deterministic proxies for discretionary concepts.

Supply/demand are confirmed high/low pivot wick ranges between the body edge
and extreme. All zones begin fresh. An intersecting candle gives partial
mitigation; reaching the distal boundary gives full mitigation. A close
strictly beyond the distal boundary invalidates the zone, even if fully
mitigated earlier. A gap across a zone does not imply traded prices inside it.
Zones expire after `zone_max_age` bars. Inverse and breaker zones follow the
same lifecycle. The latest external high/low pair defines a dealing range.
Its midpoint is (high + low)/2. Above/below/equal is premium/discount/equilibrium.
The range is replaced when either pivot changes.

### Regimes and synchronization

EMA20 and EMA50 and ATR14 reuse the platform indicators. Over the trailing
`regime_window` closes, efficiency is absolute net close movement divided by
the sum of absolute close changes. Efficiency at or below 0.2 is ranging.
With EMA alignment and net movement agreeing, efficiency of at least 0.6
is strong, and at least 0.3 is weak. Other cases are choppy/uncertain and
neutral. Warmup is neutral. Indicators carry across observed gaps without filling them. Volatility is a separate classification using
ATR14 divided by the median of the prior trailing ATR14 values. Ratios
at least 1.5 are high and at most 0.67 are low. This allows a trend and
high volatility to coexist. Multi-timeframe alignment is conflicting when
both bullish and bearish directions occur, neutral when any supplied context
is neutral, and directional only when all supplied contexts agree.

## Verification and limitations

Run `PYTHONPATH=src python -m unittest discover -s tests -q` from the root
(on PowerShell set `$env:PYTHONPATH="src"` first). Synthetic tests exercise
both directions, confirmation delays, gaps, lifecycle transitions, complete
periods, overnight sessions, regime transitions and prefix invariance.
Existing session tests cover DST and broker breaks.

The implementation is a batch research engine. It retains feature history
and has not been benchmarked for long tick histories or live incremental
operation. No broker-specific schedule is inferred. Session and structure
definitions are configurable conventions; real market performance and
Windows MT5/Ollama integration are outside this verification.
