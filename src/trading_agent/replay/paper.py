"""Opt-in MT5 demo decider using the same causal setup gate as historical replay."""
import pandas as pd

from .engine import DURATION, MINUTE, PreparedRules


class ReplayPaperDecider:
    def __init__(self, timeframe, llm=None):
        self.timeframe, self.llm = timeframe, llm
        self.name = "replay_hybrid" if llm else "replay_rules"

    def decide(self, symbol, df, position):
        if df.empty:
            raise ValueError("No closed candles")
        if len(df) < 55:
            from trading_agent.trader import Decision
            return Decision("hold", "Insufficient history")
        base = DURATION[self.timeframe]
        higher = next((t for t in ("1h", "4h", "1d") if DURATION[t] > base), None)
        frames = {self.timeframe: df}
        if higher:
            minutes = DURATION[higher] // MINUTE
            r = df.resample(f"{minutes}min", origin="epoch", closed="left", label="left")
            bars = r.agg(dict(open="first", high="max", low="min", close="last", volume="sum"))
            frames[higher] = bars.loc[r.close.count() == DURATION[higher]//base].dropna()
        rules = PreparedRules({symbol:frames}, self.timeframe)
        decision = rules.decide(symbol, len(df)-1, position)
        if self.llm and decision.action != "hold":
            return self.llm.decide(symbol, df, position)
        return decision
