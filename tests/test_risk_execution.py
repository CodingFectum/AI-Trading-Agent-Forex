import unittest
from dataclasses import replace
from trading_agent.risk_execution import *
from trading_agent.risk_execution.specs import floor_volume, round_price

M = 60000
D = 86400000


def spec(symbol="EURUSD", base="EUR", quote="USD", **kw):
    values = dict(symbol=symbol,base=base,quote=quote,contract_size=100000,
                  min_volume=.01,max_volume=100,volume_step=.01,tick_size=.0001,
                  pip_size=.0001,leverage=100,spread=.0002,commission_per_lot=3.5,
                  account_currency="USD",verified=True,source="synthetic fixture",session_calendar="ALWAYS_OPEN")
    values.update(kw)
    return InstrumentSpec(**values)


def config(**kw):
    values = dict(risk_fraction=.01,max_trade_risk=1000,max_portfolio_risk=.1,
                  max_exposure=100,max_instrument_exposure=100,max_currency_exposure=100,
                  max_directional_exposure=100,max_correlated_exposure=100)
    values.update(kw)
    return RiskConfig(**values)


def bar(t, o=1.1, h=None, l=None, c=None, s="EURUSD"):
    return Bar(s,t,o,h if h is not None else o+.0001,
               l if l is not None else o-.0001,c if c is not None else o)


def proposal(id="a", **kw):
    values = dict(signal_id=id,symbol="EURUSD",side=Side.BUY,entry=1.1,stop=1.099,
                  targets=(1.102,))
    values.update(kw)
    return Proposal(**values)


def sim(**kw):
    return Simulator({"EURUSD":spec()},risk=config(),**kw)


class SpecsAndSizing(unittest.TestCase):
    def test_specs_and_rounding(self):
        for changes in (dict(contract_size=0),dict(min_volume=.015),dict(tick_value_quote=99),
                        dict(source=""),dict(spread=-1)):
            with self.subTest(changes=changes),self.assertRaises(ValueError): spec(**changes)
        self.assertEqual(floor_volume(.129,.01),.12)
        self.assertEqual(round_price(1.10004,.0001,False),1.1)
        self.assertEqual(spec(tick_value_quote=10).tick_value_quote,10)

    def test_size_costs_and_budget(self):
        s = sim(execution=ExecutionConfig(slippage=.0001))
        s.step([bar(0)])
        d = s.risk.evaluate(proposal(),M,entry=1.1003)
        self.assertIsNotNone(d.sizing,d)
        self.assertAlmostEqual(d.sizing.loss_per_lot,147)
        self.assertLessEqual(d.sizing.risk,d.sizing.budget)
        self.assertAlmostEqual(d.sizing.volume,.68)
        self.assertIn("rounded down",d.sizing.explanation)

    def test_minimum_and_maximum(self):
        s = Simulator({"EURUSD":spec(min_volume=1,volume_step=1)},risk=config(risk_fraction=.0001))
        s.step([bar(0)])
        self.assertEqual(s.risk.evaluate(proposal(),M).verdict,Verdict.REJECTED)
        s = Simulator({"EURUSD":spec(max_volume=.02)},risk=config())
        s.step([bar(0)])
        self.assertEqual(s.risk.evaluate(proposal(),M).sizing.volume,.02)

    def test_unverified_and_missing_conversion(self):
        s = Simulator({"EURUSD":spec(verified=False)},risk=config())
        s.step([bar(0)])
        self.assertIn("UNVERIFIED",s.risk.evaluate(proposal(),M).reasons[0])
        j = spec("EURJPY","EUR","JPY",tick_size=.01,pip_size=.01,spread=.02)
        s = Simulator({"EURJPY":j},risk=config())
        s.step([bar(0,160,h=160.02,l=159.99,s="EURJPY")])
        p = proposal(symbol="EURJPY",entry=160,stop=159.9,targets=(160.2,))
        self.assertIn("Missing or stale FX",s.risk.evaluate(p,M).reasons[0])
        s.fx.update("USD","JPY",150,M)
        self.assertIsNotNone(s.risk.evaluate(p,M).sizing)
        self.assertAlmostEqual(s.risk.loss_per_lot(p,160,M),10000/150+7)

    def test_account_base_conversion_and_stale_rates(self):
        j = spec("USDJPY","USD","JPY",tick_size=.01,pip_size=.01,spread=.02)
        s = Simulator({"USDJPY":j},risk=config())
        s.step([bar(0,150,h=150.02,l=149.99,s="USDJPY")])
        p = proposal(symbol="USDJPY",entry=150,stop=149.9,targets=(150.2,))
        self.assertAlmostEqual(s.risk.loss_per_lot(p,150,M),10000/149.9+7)
        fx = FXRates(max_age_ms=M)
        fx.update("EUR","GBP",.8,0)
        fx.update("GBP","USD",1.25,0)
        self.assertEqual(fx.convert(100,"EUR","USD",M),100)
        with self.assertRaises(ValueError): fx.convert(1,"EUR","USD",M+1)
        with self.assertRaises(ValueError): fx.convert(1,"EUR","USD",-1)

    def test_fx_bid_ask_liabilities(self):
        fx = FXRates()
        fx.update("EUR","USD",1.1,0,ask=1.2)
        self.assertAlmostEqual(fx.convert(10,"EUR","USD",0),11)
        self.assertAlmostEqual(fx.convert(-10,"EUR","USD",0),-12)
        self.assertAlmostEqual(fx.convert(12,"USD","EUR",0),10)
        self.assertAlmostEqual(fx.convert(-11,"USD","EUR",0),-10)

    def test_price_alignment_and_geometry(self):
        s = sim(); s.step([bar(0)])
        p = proposal(stop=1.09903)
        self.assertEqual(s.risk.evaluate(p,M).reasons,("PRICE_NOT_TICK_ALIGNED",))
        self.assertEqual(s.risk.evaluate(proposal(),M,entry=1.103).reasons,("PRICE_GEOMETRY",))
        self.assertEqual(s.risk.evaluate(proposal(entry=1.1003,stop=1.1001),M,entry=1.1002).reasons,
                         ("STOP_INSIDE_SPREAD",))


class PortfolioRisk(unittest.TestCase):
    def test_reservations_and_duplicate(self):
        s = Simulator({"EURUSD":spec()},risk=config(max_portfolio_risk=.012))
        s.step([bar(0)])
        result = s.submit_many([proposal("b"),proposal("a"),proposal("a")])
        self.assertEqual(len(s.portfolio.reservations),2)
        decisions = [d for _,d in result if d]
        self.assertEqual(decisions[0].verdict,Verdict.ACCEPTED)
        self.assertEqual(decisions[1].verdict,Verdict.REDUCED_SIZE)
        self.assertTrue(any(e.kind == "DUPLICATE_SUBMISSION" for e in s.portfolio.events))
        self.assertLessEqual(sum(d.sizing.risk for d in decisions),120+1e-8)
        s.step([bar(M)])
        self.assertFalse(s.portfolio.reservations)
        self.assertTrue(s.portfolio.reconcile())

    def test_position_exposure_and_groups(self):
        a,b = spec(),spec("GBPUSD","GBP","USD")
        c = config(max_positions=1)
        s = Simulator({a.symbol:a,b.symbol:b},risk=c)
        s.step([bar(0),bar(0,s="GBPUSD")])
        results = s.submit_many([proposal("a"),proposal("b",symbol="GBPUSD")])
        self.assertEqual(results[1][1].reasons,("POSITION_LIMIT",))
        c = config(max_currency_exposure=.1,max_correlated_exposure=.1,
                   correlation_groups=(("usd",("EURUSD","GBPUSD")),))
        s = Simulator({a.symbol:a,b.symbol:b},risk=c)
        s.step([bar(0),bar(0,s="GBPUSD")])
        results = s.submit_many([proposal("a"),proposal("b",symbol="GBPUSD")])
        self.assertIsNone(results[1][1].sizing)
        self.assertIn(results[1][1].reasons[0],("CURRENCY_EXPOSURE","CORRELATED_EXPOSURE"))

    def test_loss_limits_and_kill_switch(self):
        for key,reason in (("day_equity","DAILY_LOSS_LIMIT"),("week_equity","WEEKLY_LOSS_LIMIT"),
                           ("peak","DRAWDOWN_LIMIT")):
            s = Simulator({"EURUSD":spec()},risk=config(max_daily_loss=.01,max_weekly_loss=.01,max_drawdown=.01))
            s.step([bar(0)])
            setattr(s.portfolio,key,10200)
            d = s.risk.evaluate(proposal(),M)
            self.assertIn(reason,d.reasons)
            self.assertEqual(d.verdict,Verdict.BLOCKED)
            self.assertTrue(any(e.kind == "RISK_LIMIT_ACTIVATED" for e in s.portfolio.events))
        s = sim(); s.step([bar(0)])
        s.portfolio.consecutive_losses = 5
        self.assertEqual(s.risk.evaluate(proposal(),M).reasons,("CONSECUTIVE_LOSS_LIMIT",))
        s = sim(); s.step([bar(0)]); s.submit_many([proposal()])
        s.set_kill_switch(True)
        self.assertFalse(s.portfolio.reservations)
        self.assertEqual(s.risk.evaluate(proposal("b"),M).reasons,("KILL_SWITCH",))

    def test_period_reset_and_drawdown_latch(self):
        s = sim(); s.step([bar(0)])
        s.portfolio.limit_blocks.update(("DAILY_LOSS_LIMIT","WEEKLY_LOSS_LIMIT","DRAWDOWN_LIMIT"))
        s.portfolio.clock(8*D)
        self.assertEqual(s.portfolio.limit_blocks,{"DRAWDOWN_LIMIT"})

    def test_session_calendar_required(self):
        s = Simulator({"EURUSD":spec(session_calendar="missing")},risk=config())
        with self.assertRaises(ValueError): s.step([bar(0)])

    def test_broker_session_closure(self):
        import pandas as pd
        calendar = dict(name="test",timezone="UTC",weekly={"mon":[["09:00","10:00"]]},
                        closed_dates=["2026-01-12"])
        s = Simulator({"EURUSD":spec(session_calendar="broker")},risk=config(),calendars={"broker":calendar})
        def stamp(value): return int(pd.Timestamp(value,tz="UTC").value//1_000_000)
        s.step([bar(stamp("2026-01-05 09:00"))])
        self.assertTrue(s.risk.evaluate(proposal(),stamp("2026-01-05 09:01")).sizing)
        with self.assertRaises(ValueError): s.step([bar(stamp("2026-01-12 09:00"))])
        self.assertEqual(s.risk.evaluate(proposal(),stamp("2026-01-05 10:00")).reasons,
                         ("SESSION_CLOSED_OR_UNCONFIGURED",))


class ExecutionAndAccounting(unittest.TestCase):
    def test_market_next_open_gap_and_recheck(self):
        s = sim(execution=ExecutionConfig(slippage=.0001))
        s.step([bar(0)])
        oid,d = s.submit_many([proposal()])[0]
        self.assertIsNotNone(d.sizing)
        s.step([bar(M,1.1005,h=1.1006,l=1.1004,c=1.1005)])
        order = s.orders[oid]
        self.assertEqual(order.state,OrderState.CANCELLED)
        self.assertEqual(order.reason,"IOC_REMAINDER")
        self.assertAlmostEqual(order.average_fill,1.1008)
        self.assertTrue(s.portfolio.reconcile())
        s = sim(); s.step([bar(0)])
        oid,_ = s.submit_many([proposal()])[0]
        s.step([bar(M,1.103)])
        self.assertEqual(s.orders[oid].state,OrderState.REJECTED)
        self.assertFalse(s.portfolio.trades)

    def test_limit_stop_and_stop_limit(self):
        cases = [(OrderType.LIMIT,1.0995,None,bar(M,1.1,h=1.1002,l=1.0992,c=1.1)),
                 (OrderType.STOP,1.101,None,bar(M,1.1,h=1.1012,l=1.0999,c=1.1)),
                 (OrderType.STOP_LIMIT,1.101,1.1005,bar(M,1.1,h=1.1012,l=1.0999,c=1.1))]
        for kind,entry,limit,b in cases:
            with self.subTest(kind=kind):
                s = sim(); s.step([bar(0)])
                p = proposal(order_type=kind,entry=entry,limit_price=limit,stop=1.098,targets=(1.104,))
                oid,_ = s.submit_many([p])[0]; s.step([b])
                if kind == OrderType.STOP_LIMIT:
                    self.assertEqual(s.orders[oid].state,OrderState.PENDING)
                    s.step([bar(2*M,1.1002)])
                self.assertEqual(s.orders[oid].state,OrderState.FILLED)

    def test_stop_first_and_gap(self):
        s = sim(); s.step([bar(0)])
        oid,_ = s.submit_many([proposal()])[0]
        s.step([bar(M,1.1,h=1.1025,l=1.0985,c=1.1)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.exit_reasons,["STOP"])
        self.assertTrue(any(e.kind == "INTRABAR_AMBIGUITY" for e in s.portfolio.events))
        s = sim(execution=ExecutionConfig(slippage=.0001)); s.step([bar(0)])
        s.submit_many([proposal()]); s.step([bar(M,1.1)])
        s.step([bar(2*M,1.098,h=1.0981,l=1.0979,c=1.098)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.exit_reasons,["STOP_GAP"])
        realized = next(x.amount for x in s.portfolio.ledger if x.kind == "REALIZED")
        self.assertAlmostEqual(realized,(1.0979-t.entry)*100000*t.initial_volume)

    def test_partial_fill_and_expiration(self):
        s = sim(execution=ExecutionConfig(max_fill_volume=.02)); s.step([bar(0)])
        oid,_ = s.submit_many([proposal()])[0]; s.step([bar(M)])
        self.assertEqual(s.orders[oid].state,OrderState.CANCELLED)
        self.assertEqual(s.orders[oid].filled_volume,.02)
        self.assertTrue(any(e.kind == "PARTIAL_FILL" for e in s.portfolio.events))
        s = sim(); s.step([bar(0)])
        oid,_ = s.submit_many([proposal(order_type=OrderType.LIMIT,entry=1.09,stop=1.08,
                                            targets=(1.1,),expires_at=2*M)])[0]
        s.step([bar(M)]); s.step([bar(2*M)])
        self.assertEqual(s.orders[oid].state,OrderState.EXPIRED)

    def test_partial_targets_trailing_and_ledger(self):
        s = sim(); s.step([bar(0)])
        p = proposal(targets=(1.102,1.104),exits=ExitPolicy((.5,),True,.001))
        s.submit_many([p]); s.step([bar(M,1.1,h=1.1021,l=1.1,c=1.102)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.state,TradeState.PARTIALLY_CLOSED)
        self.assertGreaterEqual(t.stop,t.entry)
        self.assertTrue(any(e.kind == "STOP_MOVED" for e in s.portfolio.events))
        s.step([bar(2*M,1.104,h=1.1042,l=1.1039,c=1.104)])
        self.assertEqual(t.state,TradeState.CLOSED)
        snap = s.portfolio.snapshot(3*M)
        self.assertAlmostEqual(snap["balance"],10000+snap["realized"]-snap["commission"]+snap["swap"])
        self.assertAlmostEqual(snap["equity"],snap["balance"])
        self.assertTrue(s.portfolio.reconcile())
        self.assertAlmostEqual(s.portfolio.trade_report(3*M)[0]["net"],snap["net_pnl"])
        import json
        report = json.loads(s.export_report())
        self.assertTrue(report["reconciled"])
        self.assertEqual(len(report["trades"]),1)
        self.assertAlmostEqual(report["account"]["balance"],10212.94)

    def test_unrealized_margin_swap_and_manual_exit(self):
        s = Simulator({"EURUSD":spec(long_swap_per_lot=-2)},risk=config())
        s.step([bar(D-M)]); s.submit_many([proposal()])
        snap = s.step([bar(D,1.1005,h=1.1006,l=1.1004,c=1.1005)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertGreater(snap["used_margin"],0)
        self.assertLess(snap["unrealized"],0)
        s.request_exit(t.id,"STRUCTURAL_INVALIDATION")
        snap = s.step([bar(2*D,1.1005)])
        self.assertEqual(t.state,TradeState.CLOSED)
        self.assertLess(t.swap,0)
        self.assertIn("STRUCTURAL_INVALIDATION",t.exit_reasons)
        self.assertTrue(s.portfolio.reconcile())
        self.assertAlmostEqual(snap["equity"],snap["balance"])

    def test_stop_cannot_widen_and_clock_validation(self):
        s = sim(); s.step([bar(0)]); s.submit_many([proposal()]); s.step([bar(M)])
        t = next(iter(s.portfolio.trades.values()))
        with self.assertRaises(ValueError): s.move_stop(t.id,1.098)
        with self.assertRaises(ValueError): s.step([bar(M)])
        with self.assertRaises(ValueError): s.step([bar(2*M),bar(2*M)])
        with self.assertRaises(ValueError): Bar("EURUSD",0,1,0.5,1,1)

    def test_sell_spread_and_target(self):
        s = sim(); s.step([bar(0)])
        p = proposal(side=Side.SELL,stop=1.102,targets=(1.098,))
        s.submit_many([p]); s.step([bar(M,1.1,h=1.1001,l=1.0977,c=1.098)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.exit_reasons,["TARGET_1"])
        self.assertTrue(s.portfolio.reconcile())

    def test_deterministic_prefix_and_speed(self):
        def run(extra=False):
            s = sim()
            s.step([bar(0)]); s.submit_many([proposal()])
            s.step([bar(M)]); s.step([bar(2*M,1.101,h=1.1012,l=1.1008,c=1.101)])
            prefix = (list(s.portfolio.events),list(s.portfolio.ledger),s.portfolio.snapshot(3*M))
            if extra: s.step([bar(3*M,1.103)])
            return prefix
        self.assertEqual(run(),run(True))
        self.assertEqual(run(),run())


class IntegrationTests(unittest.TestCase):
    def test_account_currency_and_conversion(self):
        eur = spec(account_currency="EUR")
        s = Simulator({"EURUSD":eur},risk=config(account_currency="EUR"))
        s.step([bar(0)])
        d = s.risk.evaluate(proposal(),M,entry=1.1)
        self.assertIsNotNone(d.sizing)
        self.assertAlmostEqual(d.sizing.loss_per_lot,100/1.099+7)
        self.assertLessEqual(d.sizing.risk,d.sizing.budget)
        self.assertTrue(s.portfolio.reconcile())

    def test_time_exit_and_stop_limit_gap(self):
        s = sim(); s.step([bar(0)])
        s.submit_many([proposal(exits=ExitPolicy(max_hold_ms=M))])
        s.step([bar(M)])
        s.step([bar(2*M)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.exit_reasons,["TIME"])
        self.assertEqual(s.portfolio.trade_states[t.id],TradeState.CLOSED)
        self.assertTrue(s.portfolio.reconcile())

    def test_instrument_exposure_reduces_and_fill_rechecks(self):
        s = Simulator({"EURUSD":spec()},risk=config(max_instrument_exposure=.25))
        s.step([bar(0)])
        _,d = s.submit_many([proposal()])[0]
        self.assertEqual(d.verdict,Verdict.REDUCED_SIZE)
        self.assertLessEqual(d.sizing.volume*100000*1.1002,2500)
        s.set_kill_switch(True)
        self.assertFalse(s.portfolio.reservations)
        self.assertFalse(s.portfolio.trades)

    def test_pipeline_uses_actual_phase_two_and_three(self):
        import pandas as pd, random
        from trading_agent.signal_engine import SignalEngine, SignalConfig
        rng, prices = random.Random(43),[100.]
        for _ in range(125):
            prices.append(prices[-1]+rng.choice([-1,1])*rng.uniform(.05,.9))
        idx = pd.date_range("2026-01-05",periods=len(prices),freq="min",tz="UTC")
        frame = pd.DataFrame(dict(open=[v-.03 for v in prices],high=[v+.06 for v in prices],
            low=[v-.06 for v in prices],close=prices,volume=1.),index=idx)
        spec_t = spec("T","T","USD",contract_size=100,tick_size=.01,pip_size=.01,spread=.01)
        from trading_agent.intelligence import IntelligenceConfig, MarketIntelligence
        mi = MarketIntelligence(IntelligenceConfig(internal_left=1,internal_right=1,
                                                   external_left=2,external_right=2))
        def pipeline():
            return ResearchPipeline({"T":spec_t},"1m",intelligence=mi,
                signal_engine=SignalEngine(SignalConfig(min_rr=0,low_threshold=0,
                                          standard_threshold=50,high_threshold=80)))
        at = int(idx[122].value//1_000_000)
        full = pipeline()(at,{"T":frame.iloc[:122]})
        prefix = pipeline()(at,{"T":frame.copy()})
        self.assertEqual(full,prefix)
        self.assertEqual(len(full.source_results),7)
        self.assertFalse(pipeline().strategy_errors)
        self.assertTrue(all(r.evaluation_timestamp == at for r in full.source_results))
        adapter = SignalAdapter({"T":spec_t})
        proposals = adapter.proposals(full,at)
        self.assertEqual(len(proposals),1)
        self.assertEqual(proposals[0].symbol,"T")
        sim_t = Simulator({"T":spec_t},risk=config())
        row = frame.iloc[121]
        sim_t.step([Bar("T",at-M,*map(float,(row.open,row.high,row.low,row.close)))])
        oid,decision = sim_t.submit_many(proposals)[0]
        self.assertIsNotNone(decision.sizing,decision)
        row = frame.iloc[122]
        sim_t.step([Bar("T",at,*map(float,(row.open,row.high,row.low,row.close)))])
        self.assertEqual(sim_t.orders[oid].state,OrderState.REJECTED)
        self.assertEqual(sim_t.orders[oid].reason,"PRICE_GEOMETRY")
        self.assertTrue(sim_t.portfolio.reconcile())
        # A separate, controlled next-open quote remains inside the structural range.
        controlled = Simulator({"T":spec_t},risk=config())
        row = frame.iloc[121]
        controlled.step([Bar("T",at-M,*map(float,(row.open,row.high,row.low,row.close)))])
        oid,_ = controlled.submit_many(proposals)[0]
        price = proposals[0].entry
        controlled.step([Bar("T",at,price,price+.01,price-.01,price)])
        self.assertGreater(controlled.orders[oid].filled_volume,0)
        self.assertTrue(controlled.portfolio.reconcile())
        with self.assertRaises(ValueError): adapter.proposals(full,at+M)

    def test_replay_prefix_and_clock(self):
        import pandas as pd
        from trading_agent.signal_engine.models import SignalBatch
        idx = pd.date_range("2026-01-05",periods=4,freq="min",tz="UTC")
        frame = pd.DataFrame(dict(open=1.1,high=1.1001,low=1.0999,close=1.1,volume=1.),index=idx)
        seen = []
        def pipeline(at,closed):
            self.assertLess(int(closed["EURUSD"].index[-1].value//1_000_000),at)
            seen.append(len(closed["EURUSD"]))
            return SignalBatch(at,(),(),(),())
        s = sim()
        rows = list(replay({"EURUSD":frame},s,pipeline,decision_interval_ms=M))
        self.assertEqual(seen,[1,2,3,4])
        self.assertEqual(len(rows),4)
        self.assertTrue(s.portfolio.reconcile())

    def test_replay_speed_and_future_append_with_real_signal(self):
        import pandas as pd
        from test_signal_engine import make, loose, AT
        from trading_agent.signal_engine import SignalEngine
        from trading_agent.signal_engine.models import SignalBatch
        signal = SignalEngine(loose()).evaluate([make()],at=AT)
        spec_t = spec("T","T","USD",contract_size=100,tick_size=.01,pip_size=.01,spread=.01)
        idx = pd.to_datetime([AT-M,AT,AT+M,AT+2*M],unit="ms",utc=True)
        frame = pd.DataFrame(dict(open=100.,high=100.1,low=99.9,close=100.,volume=1.),index=idx)
        def pipeline(at,closed):
            return signal if at == AT else SignalBatch(at,(),(),(),())
        def run(frame, interleave):
            s = Simulator({"T":spec_t},risk=config())
            it = replay({"T":frame},s,pipeline,decision_interval_ms=M)
            if interleave:
                next(it)
                next(it)
            list(it)
            return s
        a,b = run(frame.iloc[:2],False),run(frame,True)
        self.assertTrue(a.portfolio.trades)
        self.assertEqual(a.portfolio.events,[e for e in b.portfolio.events if e.timestamp <= AT+M])
        self.assertEqual(a.portfolio.ledger,[e for e in b.portfolio.ledger if e.timestamp <= AT+M])

    def test_phase_four_invalidation_queues_next_open_exit(self):
        from trading_agent.signal_engine.models import SignalBatch, Eligibility, EligibilityDecision
        s = sim(); s.step([bar(0)])
        s.submit_many([proposal(source_setup_ids=("setup",))])
        s.step([bar(M)])
        d = EligibilityDecision("strategy","setup","EURUSD",
                                Eligibility(False,False,("SETUP_INVALIDATED",),None))
        SignalAdapter(s.specs).apply_invalidations(SignalBatch(2*M,(),(),(),(),(d,)),s,2*M)
        s.step([bar(2*M)])
        t = next(iter(s.portfolio.trades.values()))
        self.assertEqual(t.exit_reasons,["STRUCTURAL_INVALIDATION"])
        self.assertTrue(s.portfolio.reconcile())

    def test_strategy_exit_policies_do_not_silently_merge(self):
        from test_signal_engine import make, loose, AT
        from trading_agent.signal_engine import SignalEngine
        signal = SignalEngine(loose()).evaluate([make()],at=AT).signals[0]
        grouped = replace(signal,originating_strategy_ids=("a","b"))
        adapter = SignalAdapter({},exits={"a":ExitPolicy(),"b":ExitPolicy(max_hold_ms=M)})
        with self.assertRaises(ValueError): adapter.exit_policy(grouped)


if __name__ == "__main__": unittest.main()
