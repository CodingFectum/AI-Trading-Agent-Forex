"""Optional replay observation log. It never qualifies or ranks a setup."""
from dataclasses import dataclass
from .models import Status


@dataclass(frozen=True)
class SetupTransition:
    symbol: str
    timeframe: str
    strategy_id: str
    setup_id: str
    timestamp: int
    previous: Status | None
    current: Status
    reason: str
    evidence_ids: tuple[str, ...]


class SetupTimeline:
    """Track selected setup IDs per symbol/timeframe across increasing clocks."""
    def __init__(self):
        self.last_clock = {}
        self.selected = {}

    def record(self, symbol, timeframe, clock, evaluation):
        stream = symbol, timeframe
        if stream in self.last_clock and clock <= self.last_clock[stream]:
            raise ValueError("Timeline clocks must be strictly increasing")
        if any((r.symbol, r.timeframe, r.evaluation_timestamp) != (symbol, timeframe, clock)
               for r in evaluation.results):
            raise ValueError("Result does not match timeline clock")
        self.last_clock[stream] = clock
        transitions = []
        for r in evaluation.results:
            key = (*stream, r.strategy_id)
            previous = self.selected.get(key)
            if previous and previous.setup_id != r.setup_id:
                if previous.status not in (Status.INVALIDATED, Status.EXPIRED):
                    transitions.append(SetupTransition(symbol, timeframe, r.strategy_id, previous.setup_id,
                        clock, previous.status, Status.EXPIRED, "Setup no longer selected", previous.evidence_ids))
                self.selected.pop(key, None)
                previous = None
            if not r.setup_id:
                continue
            if previous is None or previous.status != r.status:
                transitions.append(SetupTransition(symbol, timeframe, r.strategy_id, r.setup_id, clock,
                    previous.status if previous else None, r.status, r.explanation, r.evidence_ids))
            self.selected[key] = r
        # Registry errors leave the last observation intact.
        return tuple(transitions)
