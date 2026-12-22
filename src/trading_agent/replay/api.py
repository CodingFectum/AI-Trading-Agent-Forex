"""Local, simulation-only REST and WebSocket API."""
import asyncio
import os
from dataclasses import asdict

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .data import datasets, TIMEFRAMES
from .engine import Settings, INSTRUMENTS, Instrument
from .service import Manager, DB

app = FastAPI(title="Historical replay")
manager = Manager()


class RunRequest(BaseModel):
    symbols: list[str] = Field(default_factory=lambda: ["XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "AUDUSD"])
    timeframe: str = "15m"
    mode: str = "hybrid"
    start: int | None = None
    end: int | None = None
    cash: float = Field(default=10000, gt=0)
    leverage: float = Field(default=100, gt=0, le=1000)
    risk: float = Field(default=0.005, gt=0, le=0.05)
    max_positions: int = Field(default=3, ge=1, le=5)
    daily_loss: float = Field(default=0.02, gt=0, le=1)
    max_exposure: float = Field(default=2, gt=0, le=100)
    commission_per_lot: float = Field(default=0, ge=0)
    slippage: float = Field(default=0, ge=0)
    warmup: int = Field(default=60, ge=55, le=6000)
    speed: int = 0
    model: str = "qwen3:4b"
    ai_timeout: int = Field(default=30, ge=5, le=120)
    ai_retries: int = Field(default=1, ge=0, le=2)
    sessions: dict[str, dict] = Field(default_factory=dict)
    # Override broker-specific contract, spread and lot specifications.
    instruments: dict[str, Instrument] | None = None


class Control(BaseModel):
    action: str
    speed: int | None = None


@app.get("/api/datasets")
def get_datasets():
    return dict(datasets=datasets(DB), instruments={s:asdict(v) for s,v in INSTRUMENTS.items()},
                timeframes=TIMEFRAMES)


@app.post("/api/runs")
def start_run(req: RunRequest):
    available = {d["symbol"] for d in datasets(DB)}
    if not req.symbols or len(set(req.symbols)) != len(req.symbols):
        raise HTTPException(400, "Select unique symbols")
    specs = dict(INSTRUMENTS)
    specs.update(req.instruments or {})
    for s in req.symbols:
        if s not in available or s not in specs:
            raise HTTPException(400, f"Missing data or instrument specification for {s}")
        i = specs[s]
        if i.contract <= 0 or i.spread < 0 or i.step <= 0 or i.minimum <= 0 or i.maximum < i.minimum or i.quote not in ("USD", "JPY"):
            raise HTTPException(400, f"Invalid instrument specification for {s}")
    if req.timeframe not in TIMEFRAMES or req.mode not in ("rules", "hybrid", "llm"):
        raise HTTPException(400, "Invalid timeframe or mode")
    if req.speed not in (0, 1, 10, 100, 1000) or (req.start is not None and req.end is not None and req.start >= req.end):
        raise HTTPException(400, "Invalid speed or date range")
    if any(specs[s].quote == "JPY" and s != "USDJPY" for s in req.symbols) and "USDJPY" not in req.symbols:
        raise HTTPException(400, "JPY conversion requires USDJPY in the run")
    from .sessions import calendar_from_config
    if set(req.sessions) - set(req.symbols):
        raise HTTPException(400, "Session configurations must refer to selected symbols")
    try:
        for spec in req.sessions.values():
            calendar_from_config(spec)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, f"Invalid session calendar: {exc}")
    settings = Settings(symbols=req.symbols, timeframe=req.timeframe, mode=req.mode, cash=req.cash,
        leverage=req.leverage, risk=req.risk, max_positions=req.max_positions, daily_loss=req.daily_loss,
        max_exposure=req.max_exposure, commission_per_lot=req.commission_per_lot, slippage=req.slippage,
        warmup=req.warmup, instruments=specs, sessions=req.sessions)
    return manager.start(settings, req.start, req.end, req.speed, req.model, req.ai_timeout, req.ai_retries)


@app.get("/api/runs")
def list_runs():
    return manager.list()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    try:
        return manager.get(run_id)
    except KeyError:
        raise HTTPException(404, "Run not found")


@app.post("/api/runs/{run_id}/control")
def control(run_id: str, body: Control):
    try:
        return manager.control(run_id, body.action, body.speed)
    except KeyError:
        raise HTTPException(404, "Run not found")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/runs/{run_id}/events")
def events(run_id: str, kind: str = "trade", after: int = 0, limit: int = Query(500, ge=1, le=5000)):
    if kind not in ("trade", "decision", "equity", "execution", "ai"):
        raise HTTPException(400, "Invalid event kind")
    try:
        return manager.events_page(run_id, kind, after, limit)
    except KeyError:
        raise HTTPException(404, "Run not found")


@app.websocket("/ws/runs/{run_id}")
async def stream(ws: WebSocket, run_id: str):
    await ws.accept()
    try:
        while True:
            try:
                view = manager.get(run_id)
            except KeyError:
                await ws.close(code=1008)
                return
            await ws.send_json(view)
            if view["status"] in ("completed", "failed", "stopped", "interrupted"):
                await ws.close()
                return
            await asyncio.sleep(0.3)
    except (WebSocketDisconnect, RuntimeError):
        pass


# Research routes share this application without changing legacy replay behavior.
from trading_agent.research.api import router as research_router
app.include_router(research_router)

from trading_agent.terminal.api import router as terminal_router
app.include_router(terminal_router)

# Route-based terminal pages share the production SPA entry point.
@app.get("/replay", include_in_schema=False)
@app.get("/terminal/{page:path}", include_in_schema=False)
def terminal_page(page: str = ""):
    from fastapi.responses import FileResponse
    entry = "replay-ui/dist/index.html"
    if not os.path.isfile(entry):
        raise HTTPException(404,"Build the terminal or use the Vite dev server")
    return FileResponse(entry)

@app.websocket("/ws/terminal/jobs/{ident}")
async def terminal_job_stream(ws: WebSocket, ident: str):
    """Stream persisted job status only. Reconnects receive a fresh full snapshot."""
    from trading_agent.terminal.service import experiment_status
    import sqlite3
    await ws.accept()
    previous = None
    sequence = 0
    try:
        while True:
            try:
                status = await asyncio.to_thread(experiment_status, ident)
            except KeyError:
                await ws.close(code=1008)
                return
            except (OSError, sqlite3.Error):
                await ws.close(code=1011)
                return
            if status != previous:
                sequence += 1
                await ws.send_json({"sequence":sequence,"job":status})
                previous = status
            if status["status"] in ("COMPLETED","FAILED","CANCELLED"):
                await ws.close()
                return
            await asyncio.sleep(1)
    except (WebSocketDisconnect, RuntimeError):
        pass


# Optional production build. During development Vite proxies /api and /ws.
if os.path.isdir("replay-ui/dist"):
    app.mount("/", StaticFiles(directory="replay-ui/dist", html=True), name="replay-ui")


