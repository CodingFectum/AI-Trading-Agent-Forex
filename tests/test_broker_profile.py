import json
import pytest
from trading_agent.terminal.broker_profile import broker_profile


def test_optional_profile_and_safe_fields(monkeypatch, tmp_path):
    monkeypatch.delenv("BROKER_PROFILE_PATH", raising=False)
    assert not broker_profile()["available"]
    file = tmp_path / "profile.json"
    file.write_text(json.dumps({"instruments": {"EURUSD": {"tick_size": .00001,
        "commission_per_lot": None, "password": "never returned"}},
        "session": {"timezone": "Etc/GMT-2"}}))
    monkeypatch.setenv("BROKER_PROFILE_PATH", str(file))
    result = broker_profile()
    assert result["instruments"] == {"EURUSD": {"tick_size": .00001}}
    assert result["session"]["timezone"] == "Etc/GMT-2"


def test_invalid_profile_is_rejected(monkeypatch, tmp_path):
    file = tmp_path / "profile.json"
    file.write_text('{"instruments":{"EURUSD":{"tick_size":-1}}}')
    monkeypatch.setenv("BROKER_PROFILE_PATH", str(file))
    with pytest.raises(ValueError):
        broker_profile()
