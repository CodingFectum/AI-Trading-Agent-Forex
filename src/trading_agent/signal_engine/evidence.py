"""Index existing Phase 2 evidence without recomputing or mutating it."""
from trading_agent.intelligence.model import Evidence


class EvidenceIndex:
    def __init__(self, snapshot, symbol, at):
        self.features = {}
        self.frames = {}
        self.errors = []
        if snapshot.get("symbol") != symbol or snapshot.get("as_of") != at:
            self.errors.append("SNAPSHOT_CLOCK_MISMATCH")
        for tf, frame in snapshot.get("timeframes", {}).items():
            end = frame.get("last_close")
            if frame.get("symbol") != symbol or frame.get("timeframe") != tf or frame.get("as_of") != at:
                self.errors.append("SNAPSHOT_CLOCK_MISMATCH")
            if end is not None and end > at:
                self.errors.append("FUTURE_DATA_REFERENCE")
            self.frames[tf] = end
            for f in frame.get("features", ()):
                try:
                    Evidence(**f)
                    if f["timeframe"] != tf or f["id"] in self.features:
                        self.errors.append("INVALID_EVIDENCE")
                    if end is None or not f["timestamp"] <= f["updated_at"] <= min(at, end):
                        self.errors.append("FUTURE_DATA_REFERENCE")
                    self.features[f["id"]] = f
                except (KeyError, TypeError, ValueError):
                    self.errors.append("INVALID_EVIDENCE")
        self.errors = tuple(dict.fromkeys(self.errors))

    def root(self, ident):
        """Resolve aliases/origins conservatively; missing/cyclic lineage is unknown."""
        seen = set()
        while ident:
            if ident in seen or ident not in self.features:
                return None
            seen.add(ident)
            if self.features[ident]["confirmation"] != "confirmed":
                return None
            origin = self.features[ident].get("origin")
            if not origin:
                return ident
            ident = origin
        return None
