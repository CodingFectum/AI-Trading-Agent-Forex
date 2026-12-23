"""Sequential risk checks and reservations, in account currency."""
from .models import RiskDecision, Sizing, Verdict
from .specs import floor_volume, round_price
from .models import OrderType


class RiskManager:
    def __init__(self, portfolio, session_open):
        self.p = portfolio
        self.session_open = session_open

    def loss_per_lot(self, proposal, entry, at):
        p,s = proposal,self.p.specs[proposal.symbol]
        stop_fill = round_price(p.stop-p.side.sign*self.p.execution.for_tick(s.tick_size),s.tick_size,p.side.sign < 0)
        if stop_fill <= 0 or p.side.sign*(entry-stop_fill) <= 0:
            raise ValueError("INVALID_STOP")
        return abs(self.p.quote_money(p.symbol,-abs(entry-stop_fill)*s.contract_size,at,stop_fill))+2*s.commission_per_lot

    def evaluate(self, proposal, at, *, entry=None, exclude_order=None, volume_cap=None):
        p,c = self.p,self.p.config
        def deny(reason, blocked=False):
            return RiskDecision(Verdict.BLOCKED if blocked else Verdict.REJECTED,(reason,))
        if p.kill_switch: return deny("KILL_SWITCH",True)
        spec = p.specs.get(proposal.symbol)
        if not spec: return deny("MISSING_SPEC")
        if not spec.verified or spec.account_currency != c.account_currency:
            return deny("UNVERIFIED_OR_INCONSISTENT_SPEC")
        if not self.session_open(proposal.symbol,at): return deny("SESSION_CLOSED_OR_UNCONFIGURED",True)
        prices = [proposal.stop,*proposal.targets]
        if proposal.order_type != OrderType.MARKET: prices.append(proposal.entry)
        if proposal.order_type == OrderType.STOP_LIMIT: prices.append(proposal.limit_price)
        if any(abs(round_price(x,spec.tick_size,False)-x) > spec.tick_size*1e-7 for x in prices):
            return deny("PRICE_NOT_TICK_ALIGNED")
        relevant = {proposal.symbol} | {t.proposal.symbol for t in p.trades.values() if t.open_volume}
        if any(s not in p.marks or not 0 <= at-p.marks[s][0] <= p.fx.max_age_ms for s in relevant):
            return deny("MISSING_OR_STALE_MARK")
        try:
            eq = p.balance+p.unrealized(at)
            if eq <= 0: return deny("NONPOSITIVE_EQUITY",True)
            blocked = p.check_limits(eq,at)
            if blocked: return deny(blocked,True)
            positions = [(t.proposal,t.open_volume,t.entry,t.stop,True) for t in p.trades.values() if t.open_volume > 0]
            pending = [(q,v,e,q.stop,False) for oid,(q,v,e) in p.reservations.items() if oid != exclude_order]
            if len(positions)+len(pending) >= c.max_positions: return deny("POSITION_LIMIT")
            entry = proposal.entry if entry is None else entry
            if proposal.side.sign*(entry-proposal.stop) <= 0 or any(
                    proposal.side.sign*(t-entry) <= 0 for t in proposal.targets):
                return deny("PRICE_GEOMETRY")
            if proposal.side.sign*(entry-proposal.side.sign*spec.spread-proposal.stop) <= 0:
                return deny("STOP_INSIDE_SPREAD")
            loss = self.loss_per_lot(proposal,entry,at)
            budget = min(eq*c.risk_fraction,c.max_trade_risk)
            raw = min(spec.max_volume,budget/loss,volume_cap if volume_cap is not None else spec.max_volume)
            upper = floor_volume(raw,spec.volume_step)
            if upper < spec.min_volume: return deny("MIN_VOLUME_EXCEEDS_RISK")
            def measures(items):
                risk = gross = margin = 0.
                by_symbol,by_currency,by_group,by_side = {},{},{},{}
                for q,v,e,stop,opened in items:
                    s = p.specs[q.symbol]
                    mark = p.exit_quote(q.symbol,q.side) if opened else e
                    # Remaining risk is measured from current equity for open positions.
                    stop_fill = round_price(stop-q.side.sign*p.execution.for_tick(s.tick_size),s.tick_size,q.side.sign < 0)
                    loss_quote = max(0.,q.side.sign*(mark-stop_fill))*s.contract_size*v
                    risk += abs(p.quote_money(q.symbol,-loss_quote,at,stop_fill))+v*s.commission_per_lot*(1 if opened else 2)
                    n = p.notional(q.symbol,mark,v,at)
                    gross += n
                    margin += n/s.leverage
                    by_symbol[q.symbol] = by_symbol.get(q.symbol,0)+n
                    for currency in (s.base,s.quote):
                        by_currency[currency] = by_currency.get(currency,0)+n
                    by_side[q.side] = by_side.get(q.side,0)+n
                    for group,symbols in c.correlation_groups:
                        if q.symbol in symbols: by_group[group] = by_group.get(group,0)+n
                return risk,gross,margin,by_symbol,by_currency,by_group,by_side
            def fits(v):
                risk,gross,margin,sy,cu,gr,di = measures(positions+pending+[
                    (proposal,v,entry,proposal.stop,False)])
                limits = ((risk,eq*c.max_portfolio_risk,"PORTFOLIO_RISK"),
                          (gross,eq*c.max_exposure,"TOTAL_EXPOSURE"),
                          (margin,eq,"MARGIN"),
                          (max(sy.values(),default=0),eq*c.max_instrument_exposure,"INSTRUMENT_EXPOSURE"),
                          (max(cu.values(),default=0),eq*c.max_currency_exposure,"CURRENCY_EXPOSURE"),
                          (max(gr.values(),default=0),eq*c.max_correlated_exposure,"CORRELATED_EXPOSURE"),
                          (max(di.values(),default=0),eq*c.max_directional_exposure,"DIRECTIONAL_EXPOSURE"))
                return next((name for value,limit,name in limits if value > limit+1e-9),None)
            # Binary search integer volume steps, never round upward.
            step = spec.volume_step
            lo,hi = 0,round(upper/step)
            while lo < hi:
                mid = (lo+hi+1)//2
                if fits(mid*step): hi = mid-1
                else: lo = mid
            volume = floor_volume(round(lo*step,12),step)
            if volume < spec.min_volume: return deny(fits(spec.min_volume) or "MIN_VOLUME_EXCEEDS_RISK")
            if volume*loss > budget+1e-8: return deny("RISK_BUDGET")
            limited = volume < upper or raw < budget/loss-1e-10
            sizing = Sizing(volume,volume*loss,budget,loss,
                f"{volume:g} lots × {loss:.8g} account currency/loss per lot; budget {budget:.8g}; rounded down")
            return RiskDecision(Verdict.REDUCED_SIZE if limited else Verdict.ACCEPTED,
                                ("PORTFOLIO_OR_VOLUME_CAP",) if limited else ("RISK_APPROVED",),sizing)
        except ValueError as exc:
            return deny(str(exc))
