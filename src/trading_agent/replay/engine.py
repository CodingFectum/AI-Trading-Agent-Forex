"""Deterministic minute-clock simulation with a shared USD portfolio."""
from __future__ import annotations

from dataclasses import dataclass, field
import heapq
import math

import pandas as pd

from trading_agent.config import RiskConfig
from trading_agent.journal import Position
from trading_agent.risk import RiskManager
from .data import aggregate, closed_at, TIMEFRAMES
from .sessions import aggregate_session, calendar_from_config, close_times, scheduled_minutes

MINUTE = 60_000
DURATION = {t: int(t[:-1]) * {"m": 1, "h": 60, "d": 1440}[t[-1]] * MINUTE for t in TIMEFRAMES}


@dataclass(frozen=True)
class Instrument:
    contract: float
    quote: str
    spread: float
    step: float = 0.01
    minimum: float = 0.01
    maximum: float = 100.0


# Illustrative defaults. Adjust to the broker's contract specifications before comparing results.
INSTRUMENTS = {
    "XAUUSD": Instrument(100, "USD", 0.20),
    "EURUSD": Instrument(100000, "USD", 0.00012),
    "GBPUSD": Instrument(100000, "USD", 0.00018),
    "AUDUSD": Instrument(100000, "USD", 0.00015),
    "USDJPY": Instrument(100000, "JPY", 0.015),
}


@dataclass
class Holding:
    symbol: str
    side: str
    lots: float
    entry: float
    time: int
    stop: float
    target: float
    entry_fee: float


@dataclass
class Settings:
    symbols: list[str]
    timeframe: str = "15m"
    mode: str = "rules"
    cash: float = 10000
    leverage: float = 100
    risk: float = 0.005
    max_positions: int = 3
    daily_loss: float = 0.02
    max_exposure: float = 2.0
    commission_per_lot: float = 0
    slippage: float = 0
    warmup: int = 60
    instruments: dict = field(default_factory=lambda: INSTRUMENTS.copy())
    sessions: dict = field(default_factory=dict)


class Rules:
    """Trend pullback baseline using only the supplied closed bars."""
    def decide(self, symbol, df, position):
        from trading_agent.trader import Decision
        if len(df) < 55:
            return Decision("hold", "Insufficient history")
        close = df.close
        fast = close.ewm(span=20, adjust=False).mean()
        slow = close.ewm(span=50, adjust=False).mean()
        prev = close.shift()
        tr = pd.concat([df.high-df.low, (df.high-prev).abs(), (df.low-prev).abs()], axis=1).max(axis=1)
        atr = float(tr.rolling(14).mean().iloc[-1])
        up = fast.iloc[-1] > slow.iloc[-1] and close.iloc[-2] <= fast.iloc[-2] and close.iloc[-1] > fast.iloc[-1]
        down = fast.iloc[-1] < slow.iloc[-1] and close.iloc[-2] >= fast.iloc[-2] and close.iloc[-1] < fast.iloc[-1]
        if position:
            reverse = (position.side == "long" and fast.iloc[-1] < slow.iloc[-1]) or (position.side == "short" and fast.iloc[-1] > slow.iloc[-1])
            return Decision("close" if reverse else "hold", "Trend reversed" if reverse else "Maintain position")
        if (up or down) and math.isfinite(atr) and atr > 0:
            return Decision("long" if up else "short", "EMA20 pullback in EMA50 trend", 1.5*atr, 3*atr)
        return Decision("hold", "No pullback setup")


class PreparedRules:
    """Causal vectorized signals, indexed by closed-bar position."""
    def __init__(self, bars, timeframe):
        self.signals = {}
        duration = DURATION[timeframe]
        higher_tf = next((t for t in ("1h", "4h", "1d") if DURATION[t] > duration), None)
        for symbol, frames in bars.items():
            f = frames[timeframe]
            c = f.close
            fast, slow = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
            prev = c.shift()
            atr = pd.concat([f.high-f.low, (f.high-prev).abs(), (f.low-prev).abs()], axis=1).max(axis=1).rolling(14).mean()
            up, down = (fast > slow), (fast < slow)
            long = up & (c.shift() <= fast.shift()) & (c > fast)
            short = down & (c.shift() >= fast.shift()) & (c < fast)
            if higher_tf:
                h = frames[higher_tf]
                hc = h.close
                hf, hs = hc.ewm(span=20, adjust=False).mean(), hc.ewm(span=50, adjust=False).mean()
                # Match each base close to the last fully closed higher bar.
                import numpy as np
                closes = close_times(h, higher_tf)
                indexes = np.searchsorted(closes, close_times(f, timeframe), side="right") - 1
                valid = indexes >= 19
                hu = pd.Series(False, index=f.index)
                hd = pd.Series(False, index=f.index)
                if len(h):
                    hu.iloc[valid] = (hf > hs).to_numpy()[indexes[valid]]
                    hd.iloc[valid] = (hf < hs).to_numpy()[indexes[valid]]
                long &= hu
                short &= hd
            self.signals[symbol] = (long.to_numpy(), short.to_numpy(), up.to_numpy(),
                                    down.to_numpy(), atr.to_numpy())

    def decide(self, symbol, index, position):
        from trading_agent.trader import Decision
        long, short, up, down, atr = self.signals[symbol]
        if position:
            reverse = (position.side == "long" and down[index]) or (position.side == "short" and up[index])
            return Decision("close" if reverse else "hold", "Trend reversed" if reverse else "Maintain position")
        if (long[index] or short[index]) and math.isfinite(atr[index]) and atr[index] > 0:
            return Decision("long" if long[index] else "short", "EMA20 pullback with higher-timeframe trend",
                            1.5*float(atr[index]), 3*float(atr[index]))
        return Decision("hold", "No confirmed pullback setup")


class HistoricalLLM:
    """Existing margin agent with historical-only context. No live news or broker calls."""
    def __init__(self, timeframe, cfg=None, *, timeout=30, retries=1, emit=None, cancelled=None):
        import os
        from trading_agent.agent.margin import MarginLLMDecider
        from trading_agent.config import LLMConfig
        from .ollama import OllamaStructuredClient
        cfg = cfg or LLMConfig(provider="ollama", model="qwen3:4b")
        self.client = OllamaStructuredClient(cfg.model, timeout=timeout, retries=retries,
            base_url=os.getenv("REPLAY_OLLAMA_URL", "http://127.0.0.1:11434"), emit=emit, cancelled=cancelled)
        self.agent = MarginLLMDecider(cfg, timeframe, model=self.client, asset_class="forex")
        self.rules = Rules()
        self.retry_after = 0
        self.cooldown_ms = 4 * DURATION[timeframe]

    def decide(self, symbol, df, position, gated=False, higher_frames=None):
        from trading_agent.trader import Decision
        if gated and position is None:
            setup = self.rules.decide(symbol, df, None)
            if setup.action == "hold":
                return setup
        # Pass only closed bars. Override the agent snapshot's higher-timeframe data
        # with complete UTC bins, excluding partial bins at the decision time.
        from .ollama import OllamaFailure
        clock = int(close_times(df, self.agent.timeframe)[-1])
        self.client.context = dict(symbol=symbol, time=clock)
        if clock < self.retry_after:
            self.client.emit("ai", dict(**self.client.context, status="cooldown", model=self.client.model))
            raise OllamaFailure("Ollama cooldown after failure")
        original = self.agent._market_snapshot
        def historical_snapshot(sym, bars, pos):
            snap, atr = original(sym, bars, pos)
            end = int(bars.index[-1].value // 1_000_000) + DURATION[self.agent.timeframe]
            base = DURATION[self.agent.timeframe]
            higher = {}
            if higher_frames is not None:
                from trading_agent.agent.snapshot import summarize_closed
                for tf, h in higher_frames.items():
                    if len(h):
                        higher[tf] = summarize_closed(h, float(bars.close.iloc[-1]))
                snap["higher_timeframes"] = higher
                return snap, atr
            for tf in ("1h", "4h", "1d"):
                if DURATION[tf] < base:
                    continue
                b = bars.resample(f"{DURATION[tf]//MINUTE}min", origin="epoch").agg(
                    {"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
                counts = bars.close.resample(f"{DURATION[tf]//MINUTE}min", origin="epoch").count()
                b = b.loc[counts == DURATION[tf]//base].dropna()
                b = b.loc[b.index + pd.Timedelta(milliseconds=DURATION[tf]) <= pd.Timestamp(end, unit="ms", tz="UTC")]
                if len(b) >= 2:
                    from trading_agent.agent.snapshot import _higher_timeframe
                    # _higher_timeframe drops its final bucket, so provide an already
                    # closed series with one duplicate sentinel at the next boundary.
                    sentinel = b.iloc[[-1]].copy()
                    sentinel.index = pd.DatetimeIndex([b.index[-1] + pd.Timedelta(milliseconds=DURATION[tf])])
                    higher[tf] = _higher_timeframe(pd.concat([b, sentinel]), f"{DURATION[tf]//MINUTE}min")
            snap["higher_timeframes"] = higher
            return snap, atr
        self.agent._market_snapshot = historical_snapshot
        try:
            return self.agent.decide(symbol, df, position)
        except OllamaFailure:
            self.retry_after = clock + self.cooldown_ms
            raise
        finally:
            self.agent._market_snapshot = original


class Engine:
    def __init__(self, settings, frames, start=None, end=None, decider=None, emit=None):
        self.s = settings
        self.calendars = {s: calendar_from_config(c) for s,c in settings.sessions.items() if s in frames}
        self.frames = {s: scheduled_minutes(f, self.calendars[s]) if s in self.calendars else f
                       for s,f in frames.items()}
        self.start, self.end = start, end
        self.bars = {s: {tf: (aggregate_session(frames[s], tf, self.calendars[s]) if s in self.calendars
                              else aggregate(f, tf)) for tf in TIMEFRAMES} for s, f in self.frames.items()}
        self.decider = decider or (Rules() if settings.mode == "rules" else HistoricalLLM(settings.timeframe))
        self.prepared = PreparedRules(self.bars, settings.timeframe) if decider is None or isinstance(decider, HistoricalLLM) else None
        self.emit = emit or (lambda kind, payload: None)
        self.risk = RiskManager(RiskConfig(risk_per_trade=settings.risk,
            max_open_positions=settings.max_positions, max_daily_loss=settings.daily_loss,
            max_total_exposure=settings.max_exposure, max_position_pct=settings.max_exposure))
        self.cash = settings.cash
        self.positions = {}
        self.pending = {}
        self.quotes = {}
        self.clock = None
        self.day = None
        self.day_equity = self.cash
        self.peak = self.cash
        self.max_drawdown = 0.0
        self.trade_count = self.wins = 0
        self.gross_profit = self.gross_loss = 0.0
        self.decision_count = 0
        self.last_snapshot = {}

    def conversion(self, symbol, price=None):
        quote = self.s.instruments[symbol].quote
        if quote == "USD":
            return 1.0
        if quote == "JPY":
            rate = price if symbol == "USDJPY" and price else self.quotes.get("USDJPY")
            if rate and rate > 0:
                return 1 / rate
        raise ValueError(f"No historical USD conversion for {quote}")

    def pnl(self, p, price):
        direction = 1 if p.side == "long" else -1
        return (price-p.entry)*direction*p.lots*self.s.instruments[p.symbol].contract*self.conversion(p.symbol, price)

    def exit_quote(self, symbol, side, bid):
        return bid if side == "long" else bid + self.s.instruments[symbol].spread

    def equity(self):
        value = self.cash
        for s, p in self.positions.items():
            bid = self.quotes.get(s, p.entry)
            value += self.pnl(p, self.exit_quote(s, p.side, bid))
        return value

    def margin(self):
        return sum(p.lots*self.s.instruments[s].contract*self.quotes.get(s,p.entry)
                   *self.conversion(s,self.quotes.get(s,p.entry))/self.s.leverage
                   for s,p in self.positions.items())

    def position_view(self, p):
        sign = 1 if p.side == "long" else -1
        return Position(p.symbol, sign*p.lots*self.s.instruments[p.symbol].contract, p.entry,
                        p.time, 0, p.stop, "replay", p.target, lots=p.lots)

    def close(self, symbol, price, reason, ts):
        p = self.positions.pop(symbol)
        fee = p.lots*self.s.commission_per_lot
        gross = self.pnl(p, price)
        net = gross - fee - p.entry_fee
        self.cash += gross-fee
        self.trade_count += 1
        self.wins += int(net > 0)
        self.gross_profit += max(net, 0)
        self.gross_loss += max(-net, 0)
        self.emit("trade", dict(symbol=symbol, side=p.side, lots=p.lots, entry=p.entry,
            exit=price, entry_time=p.time, exit_time=ts, pnl=net, reason=reason))

    def enter(self, symbol, decision, bid, ts):
        spec = self.s.instruments[symbol]
        side = decision.action
        slip = self.s.slippage
        entry = bid + spec.spread + slip if side == "long" else bid-slip
        stop_dist, target_dist = decision.stop_distance, decision.take_profit_distance
        if not stop_dist or not target_dist or stop_dist <= 0 or target_dist <= 0 or entry <= 0:
            return "Invalid stop or target"
        conv = self.conversion(symbol, entry)
        eq = self.equity()
        notional = spec.contract*entry*conv
        exposure = self.margin()*self.s.leverage
        cap = min(spec.maximum, max(0, eq*self.s.max_exposure-exposure)/notional)
        verdict = self.risk.size_margin_entry(equity=eq, free_margin=max(0, eq-self.margin()),
            open_positions=len(self.positions), stop_distance=stop_dist, spread=spec.spread,
            loss_per_lot=stop_dist*spec.contract*conv + 2*self.s.commission_per_lot,
            margin_per_lot=notional/self.s.leverage, volume_min=spec.minimum,
            volume_step=spec.step, volume_max=cap, max_lots=cap, max_margin_pct=1.0,
            max_spread_to_stop=0.15, min_stop_distance=0, day_start_equity=self.day_equity)
        if not verdict.approved:
            return verdict.reason
        lots = verdict.qty
        sign = 1 if side == "long" else -1
        fee = lots*self.s.commission_per_lot
        self.cash -= fee
        self.positions[symbol] = Holding(symbol, side, lots, entry, ts, entry-sign*stop_dist,
                                         entry+sign*target_dist, fee)
        return "Filled"

    def check_stops(self, s, row, ts):
        p = self.positions.get(s)
        if not p:
            return
        spec = self.s.instruments[s]
        o,h,l = row[:3]
        spread = spec.spread if p.side == "short" else 0
        hi,lo,op = h+spread,l+spread,o+spread
        if p.side == "long":
            stop, target = lo <= p.stop, hi >= p.target
            if stop:
                self.close(s, min(op,p.stop)-self.s.slippage, "stop", ts)
            elif target:
                self.close(s, p.target-self.s.slippage, "target", ts)
        else:
            stop, target = hi >= p.stop, lo <= p.target
            if stop:
                self.close(s, max(op,p.stop)+self.s.slippage, "stop", ts)
            elif target:
                self.close(s, p.target+self.s.slippage, "target", ts)

    def run(self):
        """Yield after each observed minute. Inputs and decisions never see future bars."""
        streams = []
        for s in sorted(self.frames):
            f = self.frames[s]
            # Keep prior history for warmup but only execute in the selected interval.
            if self.start is not None:
                f = f.loc[f.index >= pd.Timestamp(self.start, unit="ms", tz="UTC")]
            if self.end is not None:
                f = f.loc[f.index < pd.Timestamp(self.end, unit="ms", tz="UTC")]
            def rows(frame=f, symbol=s):
                for stamp, row in zip(frame.index, frame.itertuples(index=False, name=None)):
                    yield int(stamp.value//1_000_000), symbol, row
            streams.append(rows())
        # Session daily closes need not coincide with an observed M1 close.
        # Schedule decision markers on the UTC clock, including rollover across DST.
        if self.calendars:
            def markers(symbol):
                for t in close_times(self.bars[symbol][self.s.timeframe], self.s.timeframe):
                    if (self.start is None or t > self.start) and (self.end is None or t <= self.end):
                        yield (int(t)-MINUTE, "\0"+symbol, ())
            for symbol in sorted(self.bars):
                streams.append(markers(symbol))
        merged = heapq.merge(*streams)
        import itertools
        for ts, group in itertools.groupby(merged, key=lambda x: x[0]):
            items = list(group)
            due = [s[1:] for _,s,_ in items if s.startswith("\0")]
            batch = [(t,s,r) for t,s,r in items if not s.startswith("\0")]
            self.clock = ts
            day = ts // 86_400_000
            if day != self.day:
                self.day, self.day_equity = day, self.equity()
            # Only opening prices are visible when executing queued orders.
            for _, s, row in batch:
                self.quotes[s] = float(row[0])
            for _, s, row in batch:
                queued = self.pending.pop(s, None)
                if queued and queued[1] != ts:
                    self.emit("execution", dict(time=ts, symbol=s, action=queued[0].action, result="Expired after data gap"))
                    continue
                decision = queued[0] if queued else None
                if decision:
                    if decision.action == "close" and s in self.positions:
                        p = self.positions[s]
                        self.close(s, self.exit_quote(s,p.side,row[0]) + (self.s.slippage if p.side=="short" else -self.s.slippage), "signal", ts)
                    elif decision.action in ("long","short") and s not in self.positions:
                        try:
                            result = self.enter(s, decision, row[0], ts)
                        except ValueError as exc:
                            result = str(exc)
                        self.emit("execution", dict(time=ts, symbol=s, action=decision.action, result=result))
            for _, s, row in batch:
                self.check_stops(s, row, ts)
                self.quotes[s] = float(row[3])
            close_time = ts + MINUTE
            decided = False
            duration = DURATION[self.s.timeframe]
            candidates = due if self.calendars else ([s for _,s,_ in batch] if close_time % duration == 0 else [])
            if candidates:
                for s in candidates:
                    all_bars = self.bars[s][self.s.timeframe]
                    bars = closed_at(all_bars, self.s.timeframe, close_time)
                    last_close = (int(bars["close_ms"].iloc[-1]) if len(bars) and "close_ms" in bars
                                  else int(bars.index[-1].value//1_000_000) + duration if len(bars) else None)
                    if len(bars) < self.s.warmup or last_close != close_time:
                        continue
                    p = self.positions.get(s)
                    pos = self.position_view(p) if p else None
                    index = self.bars[s][self.s.timeframe].index.searchsorted(bars.index[-1])
                    if self.prepared is not None:
                        rule = self.prepared.decide(s, index, pos)
                        if isinstance(self.decider, HistoricalLLM):
                            if self.s.mode == "hybrid" and rule.action == "hold":
                                decision = rule
                            else:
                                from .ollama import OllamaFailure
                                try:
                                    higher = None
                                    if s in self.calendars:
                                        higher = {tf: closed_at(self.bars[s][tf], tf, close_time)
                                                  for tf in ("1h", "4h", "1d") if DURATION[tf] > duration}
                                    decision = self.decider.decide(s, bars, pos, higher_frames=higher)
                                    if self.s.mode == "hybrid" and decision.action in ("long", "short") and decision.action != rule.action:
                                        from trading_agent.trader import Decision
                                        decision = Decision("hold", "AI direction disagrees with the eligible setup",
                                                            analysis=decision.analysis, outlook=decision.outlook)
                                except OllamaFailure as exc:
                                    from dataclasses import replace
                                    decision = replace(rule, reason=f"{rule.reason}; {exc}; deterministic fallback")
                        else:
                            decision = rule
                    else:
                        decision = self.decider.decide(s, bars, pos)
                    self.decision_count += 1
                    self.emit("decision", dict(time=close_time, symbol=s, action=decision.action,
                                               reason=decision.reason, analysis=decision.analysis,
                                               outlook=decision.outlook))
                    if decision.action in ("long","short","close"):
                        self.pending[s] = (decision, close_time)
                    decided = True
            self.clock = close_time
            if self.positions or self.trade_count:
                self.mark_drawdown()
            if decided:
                self.record_equity()
            yield close_time
        # Close remaining positions using the last observed bid, never a future price.
        for s in sorted(list(self.positions)):
            p = self.positions[s]
            price = self.exit_quote(s,p.side,self.quotes[s]) + (self.s.slippage if p.side=="short" else -self.s.slippage)
            self.close(s, price, "end_of_replay", self.clock or 0)
        self.pending.clear()
        self.record_equity()
        if not self.decision_count:
            raise ValueError("No eligible closed candles. Check the date range, gaps, timeframe and warmup.")

    def mark_drawdown(self):
        eq = self.equity()
        self.peak = max(self.peak, eq)
        dd = (self.peak-eq)/self.peak if self.peak else 0
        self.max_drawdown = max(self.max_drawdown, dd)
        return eq, dd

    def record_equity(self):
        eq, dd = self.mark_drawdown()
        self.emit("equity", dict(time=self.clock, equity=eq, cash=self.cash, drawdown=dd))

    def snapshot(self):
        eq = self.equity()
        charts = {}
        for s in self.s.symbols:
            if self.clock is not None:
                bars = closed_at(self.bars[s][self.s.timeframe], self.s.timeframe, self.clock, 100)
                charts[s] = [dict(time=int(t.value//1_000_000), **{k:float(v) for k,v in zip(bars.columns,row)})
                             for t,row in zip(bars.index,bars.itertuples(index=False,name=None))]
        return dict(clock=self.clock, equity=eq, cash=self.cash, margin=self.margin(),
                    max_drawdown=self.max_drawdown, trades=self.trade_count, wins=self.wins,
                    return_pct=(eq/self.s.cash-1)*100,
                    win_rate=self.wins/self.trade_count if self.trade_count else None,
                    profit_factor=self.gross_profit/self.gross_loss if self.gross_loss else None,
                    decisions=self.decision_count,
                    positions=[vars(p).copy() for p in self.positions.values()], charts=charts)
