"""Independent strategy dispatch. Errors are returned alongside successful results."""
from collections.abc import Mapping

from .models import StrategyConfig, ExecutionError, RegistryResult
from .strategies import STRATEGIES


class StrategyRegistry:
    def __init__(self, configurations=None):
        self.strategies = {cls.id: cls() for cls in STRATEGIES}
        self.configurations = {key: StrategyConfig() for key in self.strategies}
        for key, value in (configurations or {}).items():
            if key not in self.strategies:
                raise ValueError(f"Unknown strategy: {key}")
            if isinstance(value, Mapping):
                value = StrategyConfig(**value)
            if not isinstance(value, StrategyConfig):
                raise TypeError(f"Invalid configuration for {key}")
            self.configurations[key] = value

    def evaluate(self, context):
        results, errors = [], []
        for key, strategy in self.strategies.items():
            cfg = self.configurations[key]
            if not cfg.enabled:
                continue
            try:
                results.append(strategy.evaluate(context, cfg))
            except Exception as exc:
                errors.append(ExecutionError(key, type(exc).__name__, str(exc)))
        return RegistryResult(tuple(results), tuple(errors))


def replay_snapshots(symbol, timeframe, frames, clocks, intelligence, registry, **context_info):
    """Evaluate at explicit replay closes without changing the existing replay engine."""
    previous = None
    for clock in clocks:
        if previous is not None and clock <= previous:
            raise ValueError("Replay clocks must be strictly increasing")
        from .core import StrategyContext
        ctx = StrategyContext.from_frames(symbol, timeframe, clock, frames, intelligence, **context_info)
        yield clock, registry.evaluate(ctx)
        previous = clock
