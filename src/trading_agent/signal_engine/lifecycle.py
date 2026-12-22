"""Explicit replay-clock state transitions. Triggering never submits an order."""
from dataclasses import replace
from trading_agent.strategy_engine.models import stable_id
from .models import State, Priority, Transition

TERMINAL = {State.TRIGGERED, State.EXPIRED, State.INVALIDATED, State.REJECTED, State.CANCELLED}
ALLOWED = {
    State.DETECTED: {State.WATCH, State.QUALIFIED, State.EXPIRED, State.INVALIDATED, State.REJECTED, State.CANCELLED},
    State.WATCH: {State.QUALIFIED, State.EXPIRED, State.INVALIDATED, State.REJECTED, State.CANCELLED},
    State.QUALIFIED: {State.ACTIVE, State.EXPIRED, State.INVALIDATED, State.CANCELLED},
    State.ACTIVE: {State.TRIGGERED, State.EXPIRED, State.INVALIDATED, State.CANCELLED},
}


class StateMachine:
    def detected(self, signal, at):
        if signal.status != State.DETECTED:
            raise ValueError("Initial state must be DETECTED")
        return self.event(signal, None, State.DETECTED, at, "SETUP_OBSERVED", (), "Strategy result observed")

    def event(self, signal, previous, current, at, condition, refs, reason):
        ident = stable_id("transition",signal.signal_id,previous,current,at,condition,sorted(refs))
        return Transition(ident,signal.signal_id,previous,current,at,condition,tuple(sorted(set(refs))),reason)

    def transition(self, signal, state, at, condition, refs=(), reason=""):
        if state not in ALLOWED.get(signal.status, set()):
            raise ValueError(f"Invalid transition {signal.status.value} -> {state.value}")
        if at < signal.detected_at or not condition or not reason:
            raise ValueError("Invalid transition metadata")
        updates = dict(status=state)
        if state == State.QUALIFIED: updates["qualified_at"] = at
        if state == State.ACTIVE: updates["activated_at"] = at
        if state == State.TRIGGERED: updates["triggered_at"] = at
        if state in (State.REJECTED, State.CANCELLED, State.EXPIRED, State.INVALIDATED):
            updates["classification"] = Priority.REJECTED
        event = self.event(signal, signal.status, state, at, condition, refs, reason)
        return replace(signal, **updates), event
