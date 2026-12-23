"""Optional local, read-only broker presets for the research form."""
import json
import math
import os
from pathlib import Path

FIELDS = ("tick_size", "contract_size", "min_volume", "max_volume", "volume_step",
          "leverage", "spread", "commission_per_lot", "long_swap_per_lot", "short_swap_per_lot")


def broker_profile():
    path = os.getenv("BROKER_PROFILE_PATH", "").strip()
    if not path:
        return {"available": False, "detail": "Set BROKER_PROFILE_PATH in .env to load a local profile."}
    try:
        file = Path(path)
        if file.stat().st_size > 100_000:
            raise ValueError("Broker profile is too large")
        raw = json.loads(file.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not isinstance(raw.get("instruments"), dict):
            raise ValueError("Broker profile requires an instruments object")
        instruments = {}
        for symbol, values in raw["instruments"].items():
            if not isinstance(symbol, str) or not symbol.isalnum() or not isinstance(values, dict):
                raise ValueError("Invalid instrument in broker profile")
            clean = {}
            for key in FIELDS:
                value = values.get(key)
                if value is not None:
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                        raise ValueError(f"Invalid {key} for {symbol}")
                    if key not in ("long_swap_per_lot", "short_swap_per_lot") and (
                        value < 0 or (value == 0 and key not in ("spread", "commission_per_lot"))):
                        raise ValueError(f"Invalid {key} for {symbol}")
                    clean[key] = value
            instruments[symbol.upper()] = clean
        session = raw.get("session", {})
        if not isinstance(session, dict):
            raise ValueError("Invalid broker session")
        session = {k: session.get(k, "") for k in ("timezone", "open", "close", "closed_dates")}
        if not all(isinstance(v, str) for v in session.values()):
            raise ValueError("Session fields must be strings")
        return {"available": True, "instruments": instruments, "session": session}
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot load broker profile: {exc}") from exc
