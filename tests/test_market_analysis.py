import unittest
from unittest.mock import patch

from trading_agent.agent.llm import LLMDecider, MarketAnalysis, TradeDecision, _parse_json_reply
from trading_agent.agent.margin import MarginDecision, MarginLLMDecider
from trading_agent.trader import Decision

ANALYSIS = dict(market_state="Rising trend", expected_direction="Unclear over the next hour",
                setup_conditions="Wait for a pullback", entry_trigger="Close above EMA20 after pullback",
                invalidation="Close below the recent swing low")


class AnalysisTests(unittest.TestCase):
    def test_both_schemas_require_all_five_fields(self):
        for schema in (TradeDecision, MarginDecision):
            self.assertIn("analysis", schema.model_fields)
            self.assertTrue(schema.model_fields["analysis"].is_required())
        self.assertEqual(set(MarketAnalysis.model_fields), set(ANALYSIS))
        self.assertTrue(all(f.is_required() for f in MarketAnalysis.model_fields.values()))

    def test_hold_keeps_analysis_after_risk_filter(self):
        verdict = MarginDecision(analysis=ANALYSIS, reasoning="Uncertain", action="long",
                                 confidence=0.1, stop_atr_multiple=2, take_profit_r=2)
        agent = MarginLLMDecider.__new__(MarginLLMDecider)
        from trading_agent.config import LLMConfig, MT5Config
        agent.cfg = LLMConfig()
        agent.limits = MT5Config()
        with patch.object(agent, "snapshot", return_value=({}, 1.0)), patch.object(agent, "ask", return_value=verdict):
            decision = agent.decide("EURUSD", None, None)
        self.assertEqual(decision.action, "hold")
        self.assertEqual(decision.analysis, ANALYSIS)

    def test_prompt_json_parsing(self):
        import json
        raw = dict(analysis=ANALYSIS, reasoning="Wait", action="hold", confidence=0.5,
                   stop_atr_multiple=2, take_profit_r=2)
        self.assertEqual(_parse_json_reply(json.dumps(raw), MarginDecision).analysis.model_dump(), ANALYSIS)

    def test_rules_have_no_ai_analysis(self):
        self.assertIsNone(Decision("hold", "No setup").analysis)


if __name__ == "__main__":
    unittest.main()
