"""Shared validation and structural setup construction. No execution or scoring."""
from dataclasses import dataclass
from typing import Mapping

from trading_agent.intelligence.engine import closed_frame
from trading_agent.intelligence import TIMEFRAMES
from trading_agent.intelligence.model import Evidence
from trading_agent.replay.sessions import DURATIONS
from .models import Direction, Status, PriceZone, Target, EvidenceReference, StrategyResult, stable_id

MS = {tf: minutes * 60_000 for tf, minutes in DURATIONS.items()}
OPPOSITE = {"bullish": "bearish", "bearish": "bullish"}


@dataclass(frozen=True)
class Candle:
    open: float
    high: float
    low: float
    close: float
    closed_at: int
    previous_close: float | None = None


@dataclass(frozen=True)
class StrategyContext:
    symbol: str
    timeframe: str
    at: int
    candle: Candle | None
    snapshot: Mapping
    instrument: Mapping
    session: Mapping
    close_history: tuple[tuple[int, float], ...] = ()

    @classmethod
    def from_snapshot(cls, symbol, timeframe, at, bars, snapshot, *, instrument=None, session=None):
        if timeframe not in MS or snapshot.get("symbol") != symbol or snapshot.get("as_of") != at:
            raise ValueError("Snapshot must match symbol and evaluation time")
        if timeframe not in snapshot.get("timeframes", {}):
            raise ValueError("Missing base timeframe")
        seen = set()
        for tf, frame in snapshot["timeframes"].items():
            if frame.get("symbol") != symbol or frame.get("timeframe") != tf or frame.get("as_of") != at:
                raise ValueError("Inconsistent timeframe context")
            if frame.get("last_close") is not None and frame["last_close"] > at:
                raise ValueError("Future candle in snapshot")
            for f in frame.get("features", ()):
                Evidence(**f)
                if (f["id"] in seen or f["timeframe"] != tf or frame.get("last_close") is None
                    or not f["timestamp"] <= f["updated_at"] <= frame["last_close"]):
                    raise ValueError("Future or inconsistent evidence")
                seen.add(f["id"])
        closed = closed_frame(bars, timeframe, at)
        candle = None
        if len(closed):
            from trading_agent.replay.sessions import close_times
            end = int(close_times(closed, timeframe)[-1])
            if snapshot["timeframes"][timeframe]["last_close"] != end:
                raise ValueError("Market data and evidence clocks disagree")
            row = closed.iloc[-1]
            previous = None
            if len(closed) > 1 and int(close_times(closed, timeframe)[-2]) == int(closed.index[-1].value//1_000_000):
                previous = float(closed.close.iloc[-2])
            candle = Candle(float(row.open), float(row.high), float(row.low), float(row.close), end, previous)
        elif snapshot["timeframes"][timeframe].get("last_close") is not None:
            raise ValueError("Evidence exists without a closed base candle")
        history = ()
        if len(closed):
            from trading_agent.replay.sessions import close_times
            history = tuple((int(t), float(v)) for t, v in zip(close_times(closed, timeframe), closed.close))
        return cls(symbol, timeframe, int(at), candle, snapshot, instrument or {}, session or {}, history)

    @classmethod
    def from_frames(cls, symbol, timeframe, at, frames, intelligence, **kwargs):
        if timeframe not in TIMEFRAMES or timeframe not in frames:
            raise ValueError("Unsupported or missing base timeframe")
        # The legacy replay also carries 30m bars, which Phase 2 does not use.
        selected = {tf: frame for tf, frame in frames.items() if tf in TIMEFRAMES}
        snapshot = intelligence.snapshot(symbol, selected, as_of=at)
        return cls.from_snapshot(symbol, timeframe, at, frames[timeframe], snapshot, **kwargs)

    def features(self, tf=None):
        return self.snapshot["timeframes"].get(tf or self.timeframe, {}).get("features", ())

    def fresh_clock(self):
        return self.candle is not None and self.candle.closed_at == self.at

    def crossed_after(self, timestamp, level, side):
        return any(t > timestamp and (price <= level if side == "bullish" else price >= level)
                   for t, price in self.close_history)

    def covers_since(self, timestamp):
        times = [t for t, _ in self.close_history if t >= timestamp]
        if not times or times[0] != timestamp or times[-1] != self.at:
            return False
        duration = MS[self.timeframe]
        return all((23*60*60_000 <= b-a <= 25*60*60_000 if self.timeframe == "1d"
                    else b-a == duration) for a, b in zip(times, times[1:]))


def latest(features):
    return max(features, key=lambda f: (f["timestamp"], f["metadata"].get("level") == "external", f["id"]), default=None)


def matches(f, kinds, direction=None, states=None):
    return (f["type"] in kinds and f["confirmation"] == "confirmed"
            and (direction is None or f["direction"] == direction)
            and (states is None or f["lifecycle"] in states))


class Strategy:
    id = ""
    name = ""

    def evaluate(self, context, config):
        raise NotImplementedError

    def recent(self, f, ctx, cfg, field="timestamp"):
        stamp = f.get("metadata", {}).get(field) if field != "timestamp" else f["timestamp"]
        return isinstance(stamp, int) and 0 <= ctx.at-stamp <= cfg.lookback_bars*MS[ctx.timeframe]

    def find(self, ctx, cfg, kinds, direction=None, states=None, tf=None):
        return [f for f in ctx.features(tf) if matches(f, kinds, direction, states)
                and (f["type"] not in ("bos","choch","mss") or cfg.structure_level == "any"
                     or f["metadata"].get("level") == cfg.structure_level)
                and (tf is not None and tf != ctx.timeframe or self.recent(f, ctx, cfg))]

    def result(self, ctx, cfg, status=Status.NO_SETUP, direction=None, refs=(), met=(), missing=(),
               zone=None, entry=None, stop=None, targets=(), invalidation=None, explanation="", anchor=None,
               entry_trigger=None):
        direction = direction or Direction.NEUTRAL
        unique = {f["id"]: f for f in refs if f}
        ids = tuple(unique)
        pointers = tuple(EvidenceReference(f["id"], f["timeframe"], f["type"], f["timestamp"],
                                           f["updated_at"], f["lifecycle"]) for f in unique.values())
        source = unique.get(anchor)
        created = None
        if source:
            meta = source["metadata"]
            created = (meta.get("swept_at") if self.id == "liquidity_sweep_reversal" else
                       meta.get("position_since") if self.id == "premium_discount_reversal" else source["timestamp"])
        sid = stable_id(self.id, ctx.symbol, ctx.timeframe, direction.value, anchor, cfg.fingerprint) if anchor else None
        rr = None
        if entry is not None and stop is not None and targets and abs(entry-stop) > 0:
            rr = abs(targets[0].price-entry)/abs(entry-stop)
        return StrategyResult(self.id, self.name, ctx.symbol, ctx.timeframe, ctx.at, direction, status,
            sid, ids, tuple(met), tuple(missing), zone, entry, stop, tuple(targets), invalidation, rr,
            explanation or "No eligible evidence", cfg.fingerprint, entry_trigger, pointers,
            source["id"] if source else None, created)

    def start(self, ctx, cfg):
        if not ctx.fresh_clock():
            return self.result(ctx, cfg, Status.NO_SETUP, missing=("Current closed base candle",),
                               explanation="No fresh closed candle at the evaluation clock")
        return None

    def targets(self, ctx, cfg, direction, entry):
        high = direction == "bullish"
        kinds = {"buy_side_liquidity", "equal_highs", "previous_day_high", "previous_week_high"} if high else {
            "sell_side_liquidity", "equal_lows", "previous_day_low", "previous_week_low"}
        candidates = []
        for f in ctx.features():
            session_kind = f["type"].startswith("session_") and f["type"].endswith("_high" if high else "_low")
            if (f["type"] in kinds or session_kind) and f["lifecycle"] in ("active", "touched") and f["confirmation"] == "confirmed":
                price = f["upper"] if high else f["lower"]
                if (price-entry)*(1 if high else -1) > 0:
                    candidates.append((abs(price-entry), f["id"], f, price))
        result, refs, seen = [], [], set()
        for _, _, f, price in sorted(candidates):
            if price in seen:
                continue
            seen.add(price)
            result.append(Target(price, f["id"], f["timeframe"], f["type"]))
            refs.append(f)
            if len(result) == cfg.max_targets:
                break
        return tuple(result), refs

    def construct(self, ctx, cfg, direction, anchor, refs, met, missing, zone, stop, invalidation,
                  confirmed, explanation):
        """Only an observed close can be an entry; no synthetic targets or stops."""
        d = Direction(direction.upper())
        refs = list(refs)
        missing = list(missing)
        entry, targets = None, ()
        sign = 1 if direction == "bullish" else -1
        if confirmed and ctx.fresh_clock():
            entry = ctx.candle.close
        else:
            missing.append("Directional entry confirmation")
        if zone is None:
            missing.append("Structural entry zone")
        if stop is None or entry is not None and sign*(entry-stop) <= 0:
            stop = None
            missing.append("Valid structural invalidation")
        if entry is not None:
            targets, trefs = self.targets(ctx, cfg, direction, entry)
            refs.extend(trefs)
            if not targets:
                missing.append("Opposing structural liquidity target")
        else:
            missing.append("Entry price and opposing target")
        status = Status.COMPLETE if not missing else Status.INCOMPLETE if confirmed else Status.WATCH
        return self.result(ctx, cfg, status, d, refs, met, tuple(dict.fromkeys(missing)), zone, entry,
                           stop, targets, invalidation, explanation, anchor,
                           "Directional confirmation at the observed candle close; price is indicative"
                           if entry is not None else None)

    def zone_confirmation(self, ctx, cfg, f, direction):
        c = ctx.candle
        if not c:
            return False
        touch = f["metadata"].get("first_touch_at")
        recent = isinstance(touch, int) and 0 <= ctx.at-touch <= cfg.confirmation_bars*MS[ctx.timeframe]
        intersects = c.low <= f["upper"] and c.high >= f["lower"]
        away = c.close > c.open and c.close >= f["upper"] if direction == "bullish" else c.close < c.open and c.close <= f["lower"]
        crossed = c.previous_close is not None and (
            c.previous_close < f["upper"] <= c.close if direction == "bullish"
            else c.previous_close > f["lower"] >= c.close)
        return bool(recent and away and (intersects or crossed))

    def zone_result(self, ctx, cfg, zone, direction, refs, met, missing, explanation):
        z = PriceZone(zone["lower"], zone["upper"])
        stop = z.lower if direction == "bullish" else z.upper
        return self.construct(ctx, cfg, direction, zone["id"], [zone, *refs], met, missing, z, stop,
            "Close beyond the zone's distal structural boundary", self.zone_confirmation(ctx, cfg, zone, direction), explanation)

    def terminal(self, ctx, cfg, candidates, explanation):
        f = latest(candidates)
        if not f:
            return self.result(ctx, cfg, explanation=explanation)
        direction = Direction(f["direction"].upper()) if f["direction"] in OPPOSITE else Direction.NEUTRAL
        status = (Status.EXPIRED if f["lifecycle"] == "expired" or
                  ctx.at-f["updated_at"] > cfg.lookback_bars*MS[ctx.timeframe] else Status.INVALIDATED)
        return self.result(ctx, cfg, status, direction, [f], missing=("Valid active evidence",),
                           explanation=explanation, anchor=f["id"])
