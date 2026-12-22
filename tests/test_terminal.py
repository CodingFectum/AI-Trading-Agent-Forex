"""Phase 7 adapters use real engine outputs and read-only historical data."""
import math
import sqlite3

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from trading_agent.replay.data import import_frame
from trading_agent.research import ResearchStore
from trading_agent.replay.api import app
from trading_agent.terminal import service


@pytest.fixture
def terminal_db(tmp_path, monkeypatch):
    replay = str(tmp_path / "replay.sqlite")
    research = str(tmp_path / "research.sqlite")
    monkeypatch.setenv("REPLAY_DB", replay)
    monkeypatch.setenv("RESEARCH_DB", research)
    idx = pd.date_range("2026-09-01", periods=360, freq="min", tz="UTC")
    closes = [1.12 + .001 * math.sin(i / 8) + i * .000001 for i in range(len(idx))]
    frame = pd.DataFrame({"open": closes, "high": [v+.0002 for v in closes],
                          "low": [v-.0002 for v in closes], "close": closes,
                          "volume": [10+i%7 for i in range(len(idx))]}, index=idx)
    import_frame(replay, "EURUSD", frame)
    ResearchStore(research)
    return TestClient(app), frame


def test_catalog_pagination_and_closed_bars(terminal_db):
    client, frame = terminal_db
    cat = client.get("/api/terminal/catalog").json()
    assert cat[0]["symbol"] == "EURUSD" and cat[0]["candles"] == 360
    end = int(frame.index[62].value // 1_000_000)
    params = dict(symbol="EURUSD", timeframe="15m", as_of=end, limit=2)
    first = client.get("/api/terminal/candles", params=params).json()
    assert len(first["candles"]) == 2
    assert all(b["time"]+900000 <= end for b in first["candles"])
    second = client.get("/api/terminal/candles", params={**params, "before": first["next_before"]}).json()
    assert second["candles"][-1]["time"] < first["candles"][0]["time"]
    assert client.get("/api/terminal/candles", params={**params, "timeframe": "bad"}).status_code == 400


def test_analysis_is_causal_and_engine_backed(terminal_db):
    client, frame = terminal_db
    end = int(frame.index[240].value // 1_000_000)
    params = dict(symbol="EURUSD", timeframe="15m", as_of=end, lookback=360, tick_size=.00001)
    response = client.get("/api/terminal/analysis", params=params)
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data["strategy_catalog"]) == 7
    assert len(data["strategies"]) == 7
    assert data["signals"] is not None
    for tf in data["timeframes"].values():
        assert tf["last_close"] is None or tf["last_close"] <= end
        for feature in tf["features"]:
            assert feature["timestamp"] <= feature["updated_at"] <= end
    no_tick = client.get("/api/terminal/analysis", params={k:v for k,v in params.items() if k!="tick_size"}).json()
    assert no_tick["signals"] is None
    assert client.get("/api/terminal/analysis", params={**params,"tick_size":-1}).status_code == 422


def test_readonly_health_and_missing_database(terminal_db, monkeypatch, tmp_path):
    client, _ = terminal_db
    health = client.get("/api/terminal/health").json()
    assert health["Historical database"]["state"] == "healthy"
    assert health["AI service"]["state"] == "unknown"
    assert health["Risk engine"]["state"] == "unknown"
    missing = tmp_path / "missing.sqlite"
    monkeypatch.setenv("REPLAY_DB", str(missing))
    assert client.get("/api/terminal/catalog").status_code == 503
    assert not missing.exists()
    assert client.get("/api/terminal/health").json()["Historical database"]["state"] == "unavailable"


def test_experiment_read_and_comparison(terminal_db):
    client, _ = terminal_db
    store = ResearchStore(service.research_path())
    with store.connect() as db:
        for ident, dataset in (("one","a"),("two","b")):
            db.execute("INSERT INTO research_experiments(id,created,spec,status,report) VALUES (?,?,?,'COMPLETED',?)",
                       (ident,"2026-01-01", '{"name":"Test","dataset_id":"'+dataset+'"}',
                        '{"aggregate":{"net_pnl":12},"qualification":"partial","windows":[]}'))
    assert len(client.get("/api/terminal/experiments").json()) == 2
    result = client.get("/api/terminal/compare",params={"ids":"one,two"})
    assert result.status_code == 200, result.text
    assert result.json()["differences"] == ["dataset_id"]
    assert client.get("/api/terminal/compare",params={"ids":"one,one"}).status_code == 400
    assert client.get("/api/terminal/experiments/missing").status_code == 404
    assert client.get("/terminal/market").status_code == 200


def test_job_stream_initial_snapshot_and_rest_fallback(terminal_db):
    client, _ = terminal_db
    store = ResearchStore(service.research_path())
    with store.connect() as db:
        db.execute("INSERT INTO research_experiments(id,created,spec,status,progress) VALUES (?,?,?,'RUNNING',?)",
                   ("job","2026-01-01",'{"name":"fixture"}',.25))
    status = client.get("/api/terminal/jobs/job").json()
    assert status["progress"] == .25
    with client.websocket_connect("/ws/terminal/jobs/job") as ws:
        message = ws.receive_json()
        assert message["sequence"] == 1
        assert message["job"] == status
    assert client.get("/api/terminal/jobs/unknown").status_code == 404


def test_markers_do_not_expose_future_events(terminal_db):
    client, frame = terminal_db
    store = ResearchStore(service.research_path())
    start = int(frame.index[10].value // 1_000_000)
    end = int(frame.index[30].value // 1_000_000)
    report = {"windows":[{"result":{"trades":[{"trade_id":"trade","symbol":"EURUSD",
              "entry":1.12,"opened_at":start,"closed_at":end+60000}],
              "diagnostics":[{"time":end+60000,"signals":[{"symbol":"EURUSD",
              "signal_id":"future","preferred_entry":1.2,"status":"QUALIFIED"}]}]}}]}
    import json
    with store.connect() as db:
        db.execute("INSERT INTO research_experiments(id,created,spec,status,report) VALUES (?,?,?,'COMPLETED',?)",
                   ("markers","2026-01-01",'{}',json.dumps(report)))
    response = client.get("/api/terminal/experiments/markers/markers",
                          params=dict(symbol="EURUSD",start=start,end=end))
    assert response.status_code == 200
    assert [m["kind"] for m in response.json()["markers"]] == ["Simulated entry"]
    assert all(m["time"] <= end for m in response.json()["markers"])


def test_visual_analytics_uses_recorded_equity_and_trades():
    result = {"equity":[[0,100.],[60000,120.],[120000,90.]],
              "trades":[{"net":-30.,"r_multiple":-1.,"duration_ms":60000}]}
    sim = {"account":{"starting_balance":100},"ledger":[{"timestamp":120000,"balance":90.}]}
    view = service.visual_analytics(result, sim)
    assert view["drawdown"][-1][1] == pytest.approx(.25)
    assert view["balance"] == [[120000,90.]]
    assert sum(x["count"] for x in view["pnl_histogram"]) == 1
    assert view["returns"]["daily"][0][1] == pytest.approx(-.1)
