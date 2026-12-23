"""Causal M1 bid-bar execution. Orders are simulated locally, never sent to a broker."""
from dataclasses import asdict
import json
import math
from trading_agent.strategy_engine.models import stable_id
from .specs import FXRates, floor_volume, round_price
from .models import (Side, OrderType, OrderState, TradeState, Verdict, Order, Trade,
                     RiskConfig, ExecutionConfig, Bar)
from .accounting import Portfolio
from .risk import RiskManager

MINUTE = 60_000
DAY = 86_400_000


class Simulator:
    def __init__(self, specs, risk=None, execution=None, fx=None, calendars=None):
        self.config = risk or RiskConfig()
        self.execution = execution or ExecutionConfig()
        self.specs = dict(specs)
        if any(k != v.symbol for k,v in self.specs.items()):
            raise ValueError("Instrument keys must match symbols")
        self.fx = fx or FXRates()
        from trading_agent.data.sessions import calendar_from_config
        self.calendars = {k: calendar_from_config(v) if isinstance(v,dict) else v
                          for k,v in (calendars or {}).items()}
        self.portfolio = Portfolio(self.config,self.specs,self.fx,self.execution)
        self.risk = RiskManager(self.portfolio,self.session_open)
        self.orders = {}
        self.signal_orders = {}
        self.clock = None
        self.last_bar_time = None
        self.close_requests = {}

    def session_open(self, symbol, at):
        name = self.specs[symbol].session_calendar
        if name == "ALWAYS_OPEN": return True  # Explicit synthetic/continuous-session assumption.
        if name is None: return False
        if name not in self.calendars: return False
        return bool(self.calendars[name].windows(at,at+MINUTE))

    def set_kill_switch(self, enabled):
        if type(enabled) is not bool or self.clock is None: raise ValueError("Clock and boolean required")
        self.portfolio.kill_switch = enabled
        self.portfolio.event(self.clock,"KILL_SWITCH",enabled=enabled)
        if enabled:
            for order in sorted(self.orders.values(),key=lambda o:o.id):
                if order.state == OrderState.PENDING: self.cancel(order.id,"KILL_SWITCH")

    def export_report(self):
        if self.clock is None: raise ValueError("No replay data")
        report = dict(clock=self.clock,risk=asdict(self.config),execution=asdict(self.execution),
            specifications={k:asdict(v) for k,v in sorted(self.specs.items())},
            orders=[asdict(o) for o in sorted(self.orders.values(),key=lambda o:o.id)],
            trades=self.portfolio.trade_report(self.clock),
            ledger=[asdict(x) for x in self.portfolio.ledger],
            events=[asdict(x) for x in self.portfolio.events],
            account=self.portfolio.snapshot(self.clock),reconciled=self.portfolio.reconcile())
        return json.dumps(report,sort_keys=True,allow_nan=False)

    def submit_many(self, proposals):
        if self.clock is None: raise ValueError("Observe a market bar before submitting")
        proposals = sorted(proposals,key=lambda p:(p.signal_id,p.symbol,p.order_type.value))
        results = []
        for p in proposals:
            if p.signal_id in self.signal_orders:
                self.portfolio.event(self.clock,"DUPLICATE_SUBMISSION",p)
                results.append((self.signal_orders[p.signal_id],None))
                continue
            oid = stable_id("order",p.signal_id,p.order_type.value)
            self.signal_orders[p.signal_id] = oid
            o = Order(oid,p,0.,self.clock)
            self.orders[oid] = o
            self.portfolio.event(self.clock,"ORDER_CREATED",p,oid)
            self.portfolio.transition(self.clock,p,oid,TradeState.CREATED,"PROPOSAL")
            spec = self.specs.get(p.symbol)
            if spec is None or p.symbol not in self.portfolio.marks:
                from .models import RiskDecision
                decision = RiskDecision(Verdict.REJECTED,("MISSING_SPEC_OR_QUOTE",))
            elif not self.session_open(p.symbol,self.clock):
                from .models import RiskDecision
                decision = RiskDecision(Verdict.BLOCKED,("SESSION_CLOSED_OR_UNCONFIGURED",))
            elif p.expires_at is not None and p.expires_at <= self.clock:
                from .models import RiskDecision
                decision = RiskDecision(Verdict.REJECTED,("ORDER_EXPIRED",))
            else:
                # Pending prices are explicit. Market sizing includes the current spread and slippage.
                entry = p.limit_price if p.order_type == OrderType.STOP_LIMIT else p.entry
                if p.order_type == OrderType.MARKET:
                    bid = self.portfolio.marks[p.symbol][1]
                    entry = self.entry_quote(p.symbol,p.side,bid)
                elif p.order_type == OrderType.STOP:
                    entry = round_price(p.entry+p.side.sign*self.execution.for_tick(spec.tick_size),spec.tick_size,p.side == Side.BUY)
                decision = self.risk.evaluate(p,self.clock,entry=entry)
            self.portfolio.event(self.clock,"RISK_"+decision.verdict.value,p,oid,
                                 reasons=decision.reasons)
            if decision.sizing is None:
                o.state,o.reason = OrderState.REJECTED,",".join(decision.reasons)
                self.portfolio.transition(self.clock,p,oid,TradeState.REJECTED,o.reason)
                self.portfolio.event(self.clock,"ORDER_REJECTED",p,oid,reason=o.reason)
            else:
                self.portfolio.transition(self.clock,p,oid,TradeState.RISK_APPROVED,"RISK_CHECK")
                o.volume = decision.sizing.volume
                o.state = OrderState.PENDING
                self.portfolio.transition(self.clock,p,oid,TradeState.ORDER_PENDING,"RESERVED")
                self.portfolio.reservations[oid] = (p,o.volume,entry)
                self.portfolio.event(self.clock,"SIZING",p,oid,volume=o.volume,
                                     risk=decision.sizing.risk,budget=decision.sizing.budget)
                self.portfolio.event(self.clock,"RESERVATION",p,oid,volume=o.volume)
            results.append((oid,decision))
        return results

    def cancel(self, oid, reason="MANUAL_CANCEL"):
        o = self.orders[oid]
        if o.state != OrderState.PENDING: raise ValueError("Only pending orders can be cancelled")
        o.state,o.reason = OrderState.CANCELLED,reason
        self.portfolio.reservations.pop(oid,None)
        self.portfolio.transition(self.clock,o.proposal,oid,TradeState.CANCELLED,reason)
        self.portfolio.event(self.clock,"ORDER_CANCELLED",o.proposal,oid,reason=reason)

    def request_exit(self, trade_id, reason="MANUAL"):
        if self.clock is None or not reason or trade_id not in self.portfolio.trades:
            raise ValueError("Invalid exit request")
        if self.portfolio.trades[trade_id].open_volume <= 0: raise ValueError("Trade is closed")
        self.close_requests.setdefault(trade_id,(self.clock,reason))

    def move_stop(self, trade_id, stop, reason="STOP_UPDATE"):
        if not math.isfinite(stop) or stop <= 0 or not reason: raise ValueError("Invalid stop update")
        t = self.portfolio.trades[trade_id]
        if t.open_volume <= 0: raise ValueError("Trade is closed")
        spec = self.specs[t.proposal.symbol]
        stop = round_price(stop,spec.tick_size,t.proposal.side == Side.SELL)
        mark = self.portfolio.exit_quote(t.proposal.symbol,t.proposal.side)
        sign = t.proposal.side.sign
        if stop <= 0 or sign*(stop-t.stop) < 0 or sign*(mark-stop) <= 0:
            raise ValueError("Stop must tighten and remain behind the executable quote")
        if stop == t.stop: return
        old,t.stop = t.stop,stop
        self.portfolio.event(self.clock,"STOP_MOVED",t.proposal,t.order_id,t.id,old=old,stop=stop,reason=reason)

    def entry_quote(self, symbol, side, bid):
        s = self.specs[symbol]
        price = bid+(s.spread if side == Side.BUY else 0)+side.sign*self.execution.for_tick(s.tick_size)
        return round_price(price,s.tick_size,side == Side.BUY)

    def exit_price(self, t, bid):
        p,s = t.proposal,self.specs[t.proposal.symbol]
        quote = bid+(s.spread if p.side == Side.SELL else 0)
        return round_price(quote-p.side.sign*self.execution.for_tick(s.tick_size),s.tick_size,p.side == Side.SELL)

    def close_volume(self, t, volume, price, at, reason):
        if volume <= 0 or volume > t.open_volume+1e-9: raise ValueError("Invalid close volume")
        p,s = t.proposal,self.specs[t.proposal.symbol]
        gross = self.portfolio.pnl(t,price,volume,at)
        fee = volume*s.commission_per_lot
        t.realized += gross
        t.fees += fee
        t.closed_volume += volume
        t.open_volume = max(0.,round(t.open_volume-volume,12))
        self.portfolio.transact(at,"REALIZED",gross,t,reason)
        self.portfolio.transact(at,"COMMISSION",-fee,t,reason)
        t.exit_reasons.append(reason)
        t.state = TradeState.CLOSED if t.open_volume < s.volume_step/2 else TradeState.PARTIALLY_CLOSED
        self.portfolio.transition(at,p,t.order_id,t.state,reason)
        self.portfolio.event(at,"EXIT" if t.state == TradeState.CLOSED else "PARTIAL_EXIT",
                             p,t.order_id,t.id,volume=volume,price=price,reason=reason)
        if t.state == TradeState.CLOSED:
            t.open_volume,t.closed_at = 0.,at
            net = t.realized-t.fees+t.swap
            self.portfolio.consecutive_losses = self.portfolio.consecutive_losses+1 if net < 0 else 0

    def fill(self, o, price, at, *, intrabar=False):
        p,s = o.proposal,self.specs[o.proposal.symbol]
        self.portfolio.event(at,"ORDER_ACTIVATED",p,o.id,price=price)
        cap = o.volume
        if self.execution.max_fill_volume is not None:
            cap = min(cap,self.execution.max_fill_volume)
        cap = floor_volume(cap,s.volume_step)
        if not intrabar and p.side.sign*(self.portfolio.exit_quote(p.symbol,p.side)-p.stop) <= 0:
            from .models import RiskDecision
            decision = RiskDecision(Verdict.REJECTED,("STOP_ALREADY_CROSSED",))
        else:
            decision = self.risk.evaluate(p,at,entry=price,exclude_order=o.id,volume_cap=cap)
        self.portfolio.event(at,"FILL_RISK_"+decision.verdict.value,p,o.id,reasons=decision.reasons)
        self.portfolio.reservations.pop(o.id,None)
        if decision.sizing is None:
            o.state,o.reason = OrderState.REJECTED,",".join(decision.reasons)
            self.portfolio.transition(at,p,o.id,TradeState.REJECTED,o.reason)
            self.portfolio.event(at,"ORDER_REJECTED",p,o.id,reason=o.reason)
            return None
        volume = decision.sizing.volume
        o.filled_volume,o.average_fill,o.filled_at = volume,price,at
        o.state = OrderState.FILLED if volume >= o.volume-1e-10 else OrderState.PARTIALLY_FILLED
        tid = stable_id("trade",o.id)
        t = Trade(tid,o.id,p,price,volume,volume,decision.sizing.risk,p.stop,at,at//DAY)
        self.portfolio.trades[tid] = t
        self.portfolio.transition(at,p,o.id,TradeState.OPEN,"FILL")
        fee = volume*s.commission_per_lot
        t.fees += fee
        self.portfolio.transact(at,"COMMISSION",-fee,t,"ENTRY")
        self.portfolio.event(at,"FILL" if o.state == OrderState.FILLED else "PARTIAL_FILL",
                             p,o.id,tid,volume=volume,price=price)
        if o.state == OrderState.PARTIALLY_FILLED:
            # IOC model. Unfilled quantity is cancelled immediately, releasing its reservation.
            o.state,o.reason = OrderState.CANCELLED,"IOC_REMAINDER"
            self.portfolio.event(at,"ORDER_CANCELLED",p,o.id,tid,reason=o.reason)
        return t

    def pending_price(self, o, bar, intrabar):
        p,s = o.proposal,self.specs[o.proposal.symbol]
        buy = p.side == Side.BUY
        spread = s.spread if buy else 0
        op,hi,lo = bar.open+spread,bar.high+spread,bar.low+spread
        if p.order_type == OrderType.MARKET:
            return None if intrabar else self.entry_quote(p.symbol,p.side,bar.open)
        if p.order_type in (OrderType.STOP,OrderType.STOP_LIMIT) and not o.stop_activated:
            hit = (hi >= p.entry if buy else lo <= p.entry) if intrabar else (op >= p.entry if buy else op <= p.entry)
            if not hit: return None
            if p.order_type == OrderType.STOP_LIMIT:
                o.stop_activated = True
                self.portfolio.event(self.clock if not intrabar else bar.time+MINUTE,
                                     "ORDER_ACTIVATED",p,o.id)
                # The path after an intrabar stop activation is unknown.
                if intrabar: return None
            else:
                base = p.entry if intrabar else op
                price = base+p.side.sign*self.execution.for_tick(s.tick_size)
                return round_price(price,s.tick_size,buy)
        if p.order_type in (OrderType.LIMIT,OrderType.STOP_LIMIT):
            limit = p.limit_price if p.order_type == OrderType.STOP_LIMIT else p.entry
            hit = (lo <= limit if buy else hi >= limit) if intrabar else (op <= limit if buy else op >= limit)
            if hit:
                # Conservative limit fill at the limit, never beyond it.
                return round_price(limit,s.tick_size,not buy)
        return None

    def check_range(self, t, bar, at, allow_targets):
        if t.open_volume <= 0: return
        p,s = t.proposal,self.specs[t.proposal.symbol]
        buy = p.side == Side.BUY
        spread = 0 if buy else s.spread
        lo,hi = bar.low+spread,bar.high+spread
        stop_hit = lo <= t.stop if buy else hi >= t.stop
        target_hit = t.next_target < len(p.targets) and (hi >= p.targets[t.next_target] if buy else lo <= p.targets[t.next_target])
        if stop_hit:
            if target_hit: self.portfolio.event(at,"INTRABAR_AMBIGUITY",p,t.order_id,t.id,policy="stop_first")
            price = round_price(t.stop-p.side.sign*self.execution.for_tick(s.tick_size),s.tick_size,not buy)
            self.close_volume(t,t.open_volume,price,at,"STOP")
            return
        if not allow_targets: return
        while t.open_volume > 0 and t.next_target < len(p.targets):
            target = p.targets[t.next_target]
            if not (hi >= target if buy else lo <= target): break
            n = t.next_target
            t.next_target += 1
            if n == len(p.targets)-1 or n >= len(p.exits.fractions):
                volume = t.open_volume
            else:
                volume = floor_volume(round(t.initial_volume*p.exits.fractions[n],12),s.volume_step)
                if volume < s.min_volume or t.open_volume-volume < s.min_volume-1e-10:
                    volume = t.open_volume if n == len(p.targets)-1 else 0.
            if volume > 0:
                price = round_price(target,s.tick_size,not buy)
                self.close_volume(t,volume,price,at,"TARGET_"+str(n+1))
            if n == 0 and p.exits.break_even_after_first and t.open_volume > 0:
                # Applied after the bar, since intrabar order is unknown.
                pass

    def step(self, bars):
        bars = sorted(tuple(bars),key=lambda b:b.symbol)
        if not bars or any(not isinstance(b,Bar) for b in bars): raise ValueError("M1 bars required")
        at = bars[0].time
        if any(b.time != at or b.symbol not in self.specs for b in bars) or len({b.symbol for b in bars}) != len(bars):
            raise ValueError("Bars must share a clock and have unique configured symbols")
        if any(not self.session_open(b.symbol,at) for b in bars):
            raise ValueError("Bar outside configured or available broker session")
        if self.last_bar_time is not None and at <= self.last_bar_time:
            raise ValueError("Bar clock must advance")
        self.clock = at
        self.portfolio.clock(at)
        def mark_all(values, stamp):
            for b,value in values:
                s = self.specs[b.symbol]
                self.portfolio.mark(b.symbol,value,stamp)
                if s.verified:
                    self.fx.update(s.base,s.quote,value,stamp,value+s.spread)
        mark_all(((b,b.open) for b in bars),at)
        self.portfolio.mark_equity(at)
        # Financing is charged once for each elapsed UTC rollover.
        if self.last_bar_time is not None:
            for t in self.portfolio.trades.values():
                days = at//DAY-t.last_swap_day
                if t.open_volume and days > 0:
                    s = self.specs[t.proposal.symbol]
                    swap = days*t.open_volume*(s.long_swap_per_lot if t.proposal.side == Side.BUY else s.short_swap_per_lot)
                    t.swap += swap
                    t.last_swap_day = at//DAY
                    self.portfolio.transact(at,"SWAP",swap,t,"UTC_ROLLOVER")
                    self.portfolio.event(at,"SWAP",t.proposal,t.order_id,t.id,amount=swap)
        by_symbol = {b.symbol:b for b in bars}
        # Existing positions encounter opening gaps and queued exits before new orders.
        for t in sorted(self.portfolio.trades.values(),key=lambda t:t.id):
            p = t.proposal
            if not t.open_volume or p.symbol not in by_symbol: continue
            b = by_symbol[p.symbol]
            quote = b.open+(self.specs[p.symbol].spread if p.side == Side.SELL else 0)
            stop_hit = p.side.sign*(quote-t.stop) <= 0
            target_hit = p.side.sign*(quote-p.targets[t.next_target]) >= 0
            timed = p.exits.max_hold_ms is not None and at-t.opened_at >= p.exits.max_hold_ms
            request = self.close_requests.get(t.id)
            if stop_hit or timed or request:
                reason = "STOP_GAP" if stop_hit else "TIME" if timed else request[1]
                self.close_volume(t,t.open_volume,self.exit_price(t,b.open),at,reason)
            elif target_hit:
                self.target_at_open(t,quote,at)
        opened_intrabar = set()
        for o in sorted(self.orders.values(),key=lambda o:o.id):
            if o.state != OrderState.PENDING: continue
            p = o.proposal
            if p.expires_at is not None and at >= p.expires_at:
                o.state,o.reason = OrderState.EXPIRED,"TIME_WINDOW"
                self.portfolio.reservations.pop(o.id,None)
                self.portfolio.transition(at,p,o.id,TradeState.CANCELLED,"TIME_WINDOW")
                self.portfolio.event(at,"ORDER_EXPIRED",p,o.id)
                continue
            if p.symbol not in by_symbol or not self.session_open(p.symbol,at): continue
            price = self.pending_price(o,by_symbol[p.symbol],False)
            if price is not None: self.fill(o,price,at)
        # Intrabar order activation is only known at the close of this M1 bar.
        close_at = at+MINUTE
        self.clock = close_at
        for o in sorted(self.orders.values(),key=lambda o:o.id):
            if o.state != OrderState.PENDING or o.proposal.symbol not in by_symbol or not self.session_open(o.proposal.symbol,at): continue
            if o.proposal.expires_at is not None and close_at >= o.proposal.expires_at:
                continue
            price = self.pending_price(o,by_symbol[o.proposal.symbol],True)
            if price is not None:
                t = self.fill(o,price,close_at,intrabar=True)
                if t: opened_intrabar.add(t.id)
        for t in sorted(self.portfolio.trades.values(),key=lambda t:t.id):
            if not t.open_volume or t.proposal.symbol not in by_symbol: continue
            self.check_range(t,by_symbol[t.proposal.symbol],close_at,t.id not in opened_intrabar)
        mark_all(((b,b.close) for b in bars),close_at)
        # Close-derived stop updates become effective only on the next observed bar.
        for t in sorted(self.portfolio.trades.values(),key=lambda t:t.id):
            p = t.proposal
            if not t.open_volume or p.symbol not in by_symbol: continue
            s = self.specs[p.symbol]
            candidates = []
            if p.exits.break_even_after_first and t.next_target > 0:
                candidates.append(t.entry)
            if p.exits.trailing_distance is not None:
                quote = self.portfolio.exit_quote(p.symbol,p.side)
                candidates.append(quote-p.side.sign*p.exits.trailing_distance)
            for stop in candidates:
                mark = self.portfolio.exit_quote(p.symbol,p.side)
                if p.side.sign*(stop-t.stop) > 0 and p.side.sign*(mark-stop) > 0:
                    self.move_stop(t.id,stop,"EXIT_POLICY")
        eq = self.portfolio.mark_equity(close_at)
        self.portfolio.event(close_at,"EQUITY",equity=eq,balance=self.portfolio.balance,
            drawdown=(self.portfolio.peak-eq)/self.portfolio.peak,margin=self.portfolio.margin(close_at))
        self.last_bar_time = at
        return self.portfolio.snapshot(close_at)

    def target_at_open(self, t, quote, at):
        p,s = t.proposal,self.specs[t.proposal.symbol]
        while t.open_volume and t.next_target < len(p.targets) and p.side.sign*(quote-p.targets[t.next_target]) >= 0:
            n = t.next_target
            t.next_target += 1
            volume = t.open_volume if n == len(p.targets)-1 or n >= len(p.exits.fractions) else floor_volume(
                round(t.initial_volume*p.exits.fractions[n],12),s.volume_step)
            if volume < s.min_volume or t.open_volume-volume < s.min_volume-1e-10:
                volume = t.open_volume if n == len(p.targets)-1 else 0.
            if volume:
                price = round_price(p.targets[n],s.tick_size,p.side == Side.SELL)
                self.close_volume(t,volume,price,at,"TARGET_"+str(n+1))
