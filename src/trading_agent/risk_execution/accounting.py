"""Account-currency ledger and marked portfolio. No broker connections."""
from dataclasses import dataclass
from .models import TradeState

TRADE_TRANSITIONS = {
    TradeState.CREATED: {TradeState.RISK_APPROVED, TradeState.REJECTED},
    TradeState.RISK_APPROVED: {TradeState.ORDER_PENDING},
    TradeState.ORDER_PENDING: {TradeState.OPEN, TradeState.CANCELLED, TradeState.REJECTED},
    TradeState.OPEN: {TradeState.PARTIALLY_CLOSED, TradeState.CLOSED},
    TradeState.PARTIALLY_CLOSED: {TradeState.PARTIALLY_CLOSED, TradeState.CLOSED},
}


@dataclass(frozen=True)
class LedgerEntry:
    timestamp: int
    kind: str
    amount: float
    balance: float
    signal_id: str = ""
    order_id: str = ""
    trade_id: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Event:
    timestamp: int
    kind: str
    signal_id: str = ""
    order_id: str = ""
    trade_id: str = ""
    details: tuple = ()


class Portfolio:
    def __init__(self, config, specs, fx, execution):
        self.config,self.specs,self.fx,self.execution = config,specs,fx,execution
        self.balance = self.peak = config.starting_balance
        self.max_drawdown = 0.
        self.trades = {}
        self.trade_states = {}
        self.reservations = {}  # order id -> (proposal, volume, risk entry price)
        self.marks = {}  # symbol -> (time, bid)
        self.ledger = []
        self.events = []
        self.day = self.week = None
        self.day_equity = self.week_equity = self.balance
        self.consecutive_losses = 0
        self.kill_switch = config.kill_switch
        self.limit_blocks = set()
        self.last_equity = self.balance
        self.last_margin = 0.

    def event(self, at, kind, proposal=None, order_id="", trade_id="", signal_id="", **details):
        self.events.append(Event(at,kind,proposal.signal_id if proposal else signal_id,order_id,trade_id,
                                 tuple(sorted(details.items()))))

    def transact(self, at, kind, amount, trade, reason=""):
        self.balance += amount
        self.ledger.append(LedgerEntry(at,kind,amount,self.balance,trade.proposal.signal_id,
                                       trade.order_id,trade.id,reason))
        self.event(at,kind,trade.proposal,trade.order_id,trade.id,amount=amount,balance=self.balance,reason=reason)

    def transition(self, at, proposal, order_id, state, reason):
        from trading_agent.strategy_engine.models import stable_id
        tid = stable_id("trade",order_id)
        old = self.trade_states.get(tid)
        if (old is None and state != TradeState.CREATED) or (old is not None and
                state not in TRADE_TRANSITIONS.get(old,set())):
            raise ValueError(f"Invalid trade transition {old} -> {state}")
        self.trade_states[tid] = state
        self.event(at,"TRADE_TRANSITION",proposal,order_id,tid,
                   previous=old.value if old else "",current=state.value,reason=reason)

    def quote_money(self, symbol, amount, at, price=None):
        spec = self.specs[symbol]
        if price is not None and spec.base == self.config.account_currency:
            return amount/price
        return self.fx.convert(amount,self.specs[symbol].quote,self.config.account_currency,at)

    def mark(self, symbol, bid, at):
        old = self.marks.get(symbol)
        if old and at < old[0]: raise ValueError("Mark clock moved backwards")
        self.marks[symbol] = (at,bid)

    def exit_quote(self, symbol, side):
        if symbol not in self.marks: raise ValueError("Missing market mark: "+symbol)
        bid = self.marks[symbol][1]
        return bid if side.sign == 1 else bid+self.specs[symbol].spread

    def pnl(self, trade, price, volume, at):
        p = trade.proposal
        return self.quote_money(p.symbol,(price-trade.entry)*p.side.sign*volume*self.specs[p.symbol].contract_size,at,price)

    def unrealized(self, at):
        return sum(self.pnl(t,self.exit_quote(t.proposal.symbol,t.proposal.side),t.open_volume,at)
                   for t in self.trades.values() if t.open_volume > 0)

    def notional(self, symbol, price, volume, at):
        spec = self.specs[symbol]
        return abs(self.quote_money(symbol,-price*spec.contract_size*volume,at,price))

    def margin(self, at):
        return sum(self.notional(t.proposal.symbol,self.exit_quote(t.proposal.symbol,t.proposal.side),
                                 t.open_volume,at)/self.specs[t.proposal.symbol].leverage
                   for t in self.trades.values() if t.open_volume > 0)

    def clock(self, at):
        # Baselines use the last marked equity before the new UTC period.
        day,week = at//86400000, (at//86400000+3)//7
        if day != self.day:
            self.day,self.day_equity = day,self.last_equity
            self.limit_blocks.discard("DAILY_LOSS_LIMIT")
        if week != self.week:
            self.week,self.week_equity = week,self.last_equity
            self.limit_blocks.discard("WEEKLY_LOSS_LIMIT")

    def check_limits(self, equity, at):
        c = self.config
        checks = (("DRAWDOWN_LIMIT",(self.peak-equity)/self.peak >= c.max_drawdown),
                  ("DAILY_LOSS_LIMIT",(self.day_equity-equity)/max(self.day_equity,1e-12) >= c.max_daily_loss),
                  ("WEEKLY_LOSS_LIMIT",(self.week_equity-equity)/max(self.week_equity,1e-12) >= c.max_weekly_loss),
                  ("CONSECUTIVE_LOSS_LIMIT",self.consecutive_losses >= c.max_consecutive_losses))
        for reason,hit in checks:
            if hit and reason not in self.limit_blocks:
                self.limit_blocks.add(reason)
                self.event(at,"RISK_LIMIT_ACTIVATED",reason=reason)
        return next((name for name,_ in checks if name in self.limit_blocks),None)

    def mark_equity(self, at):
        equity = self.balance+self.unrealized(at)
        self.peak = max(self.peak,equity)
        dd = (self.peak-equity)/self.peak if self.peak else 0.
        self.max_drawdown = max(self.max_drawdown,dd)
        self.last_equity = equity
        margin = self.margin(at)
        if abs(margin-self.last_margin) > 1e-8:
            self.event(at,"MARGIN_CHANGED",previous=self.last_margin,used_margin=margin)
            self.last_margin = margin
        self.check_limits(equity,at)
        return equity

    def snapshot(self, at):
        u = self.unrealized(at)
        eq = self.balance+u
        margin = self.margin(at)
        fees = -sum(x.amount for x in self.ledger if x.kind == "COMMISSION")
        swap = sum(x.amount for x in self.ledger if x.kind == "SWAP")
        realized = sum(x.amount for x in self.ledger if x.kind == "REALIZED")
        return dict(starting_balance=self.config.starting_balance,balance=self.balance,equity=eq,
                    unrealized=u,realized=realized,commission=fees,swap=swap,
                    net_pnl=eq-self.config.starting_balance,used_margin=margin,free_margin=eq-margin,
                    peak_equity=self.peak,drawdown=(self.peak-eq)/self.peak,
                    max_drawdown=self.max_drawdown)

    def reconcile(self):
        balance = self.config.starting_balance
        for x in self.ledger:
            balance += x.amount
            if abs(balance-x.balance) > 1e-7: return False
        return abs(balance-self.balance) < 1e-7

    def trade_report(self, at):
        rows = []
        for t in sorted(self.trades.values(),key=lambda t:t.id):
            unrealized = (self.pnl(t,self.exit_quote(t.proposal.symbol,t.proposal.side),t.open_volume,at)
                          if t.open_volume else 0.)
            net = t.realized+unrealized-t.fees+t.swap
            rows.append(dict(trade_id=t.id,order_id=t.order_id,signal_id=t.proposal.signal_id,
                symbol=t.proposal.symbol,state=t.state.value,entry=t.entry,stop=t.stop,
                initial_risk=t.initial_risk,open_volume=t.open_volume,closed_volume=t.closed_volume,
                realized=t.realized,unrealized=unrealized,commission=t.fees,swap=t.swap,net=net,
                r_multiple=net/t.initial_risk if t.initial_risk else None,
                duration_ms=(t.closed_at if t.closed_at is not None else at)-t.opened_at,
                exit_reasons=tuple(t.exit_reasons)))
        return rows
