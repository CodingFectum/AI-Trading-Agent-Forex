"""Deterministic signal evaluation for research. No trading execution."""
from .models import (SignalConfig, Instrument, SessionEvidence, SignalInput, Signal, SignalBatch,
                     State, Priority, LifecycleEvent, Transition, Eligibility, EvidenceAssessment)
from .eligibility import EligibilityValidator
from .confluence import ConfluenceEvaluator
from .lifecycle import StateMachine
from .engine import SignalEngine


def replay_signals(batches, engine=None):
    """Consume (UTC replay clock, inputs, lifecycle events) in increasing order."""
    engine = engine or SignalEngine()
    for at, inputs, events in batches:
        yield engine.evaluate(inputs, at=at, events=events)


__all__ = ["SignalConfig","Instrument","SessionEvidence","SignalInput","Signal","SignalBatch",
           "State","Priority","LifecycleEvent","Transition","Eligibility","EvidenceAssessment",
           "EligibilityValidator","ConfluenceEvaluator","StateMachine","SignalEngine","replay_signals"]
