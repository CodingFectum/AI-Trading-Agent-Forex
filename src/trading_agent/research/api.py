"""Research routes mounted on the existing replay API."""
from functools import lru_cache
import os
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from fastapi.responses import PlainTextResponse

from .store import ResearchStore
from .jobs import ResearchJobs
from .experiments import validate_spec, software_version
from .reports import markdown, annotate

router=APIRouter(prefix="/api/research",tags=["research"])


@lru_cache
def resources():
    store=ResearchStore(os.getenv("RESEARCH_DB","data/research.sqlite"))
    return store,ResearchJobs(store)


class DatasetRequest(BaseModel):
    symbols: list[str]
    provenance: dict
    start: int | None = None
    end: int | None = None
    allow_conflicting_version: bool = False


class ExperimentRequest(BaseModel):
    name: str
    description: str = ""
    dataset_id: str
    symbols: list[str]
    timeframes: list[str]
    instruments: dict
    calendars: dict = Field(default_factory=dict)
    candidates: list[dict]
    windows: list[dict]
    qualification_rules: dict = Field(default_factory=dict)
    compare_candidates: bool = False
    warmup_days: int = Field(default=90, ge=0)
    seed: int = 42
    min_validation_trades: int = 10
    min_qualification_trades: int = 30
    cost_multipliers: list[float] = Field(default_factory=lambda:[1.,1.5])


class AnnotationRequest(BaseModel):
    model: str = "qwen3:4b"


def get_job(ident):
    try: return resources()[0].get(ident)
    except KeyError: raise HTTPException(404,"Experiment not found")


@router.post("/datasets")
def register_dataset(req: DatasetRequest):
    from trading_agent.replay.data import load_frame
    path=os.getenv("REPLAY_DB","data/replay.sqlite")
    if not req.symbols or len(set(req.symbols))!=len(req.symbols):
        raise HTTPException(400,"Select unique symbols")
    try:
        frames={s:load_frame(path,s,req.start,req.end) for s in req.symbols}
        ident=resources()[0].register(frames,req.provenance,allow_conflicting_version=req.allow_conflicting_version)
        return {"id":ident}
    except (ValueError,TypeError,KeyError) as exc: raise HTTPException(400,str(exc))


@router.get("/datasets")
def list_datasets(): return resources()[0].list_datasets()


@router.post("/experiments")
def create_experiment(req: ExperimentRequest):
    store,_=resources()
    spec=req.model_dump()
    spec["software"]=software_version()
    prior=[store.get(j["id"]) for j in store.list()]
    related=[j for j in prior if j["spec"]["dataset_id"]==spec["dataset_id"]]
    spec["research_history"]={"prior_experiments_on_dataset":len(related),
        "prior_completed":sum(j["status"]=="COMPLETED" for j in related),
        "warning":"Review earlier OOS access before starting another experiment on this dataset."}
    try:
        validate_spec(spec,store.dataset(spec["dataset_id"]))
        return {"id":store.create(spec),"status":"CREATED"}
    except KeyError as exc: raise HTTPException(404,f"Missing dataset or field: {exc}")
    except (ValueError,TypeError) as exc: raise HTTPException(400,str(exc))


@router.get("/experiments")
def list_experiments(): return resources()[0].list()


@router.get("/experiments/{ident}")
def experiment(ident: str): return get_job(ident)


@router.get("/experiments/{ident}/status")
def status(ident: str):
    r=get_job(ident)
    return {k:r[k] for k in ("id","status","progress","error","started","completed")}


@router.post("/experiments/{ident}/start")
def start(ident: str):
    get_job(ident)
    try: resources()[1].start(ident)
    except ValueError as exc: raise HTTPException(409,str(exc))
    return {"id":ident,"status":"VALIDATING"}


@router.post("/experiments/{ident}/cancel")
def cancel(ident: str):
    get_job(ident)
    resources()[0].cancel(ident)
    return status(ident)


@router.get("/experiments/{ident}/results/{section}")
def section(ident: str, section: str):
    r=get_job(ident)
    if r["status"]!="COMPLETED": raise HTTPException(409,"Experiment is not completed")
    keys={"performance":"aggregate","walk-forward":"windows","robustness":"robustness",
          "strategies":"comparison_summary","groups":"groups","report":None}
    if section not in keys: raise HTTPException(404,"Unknown report section")
    return r["report"] if keys[section] is None else r["report"][keys[section]]


@router.get("/experiments/{ident}/report.md",response_class=PlainTextResponse)
def report(ident: str):
    try: return markdown(get_job(ident))
    except ValueError as exc: raise HTTPException(409,str(exc))


@router.get("/compare")
def compare(ids: str):
    jobs=[get_job(i) for i in ids.split(",") if i]
    if len(jobs)<2 or any(j["status"]!="COMPLETED" for j in jobs):
        raise HTTPException(400,"Select at least two completed experiments")
    return [{"id":j["id"],"dataset_id":j["spec"]["dataset_id"],
             "configuration_fingerprint":j["report"]["configuration_fingerprint"],
             "metrics":j["report"]["aggregate"],"qualification":j["report"]["qualification"]}
            for j in jobs]


@router.post("/experiments/{ident}/annotations")
def annotation(ident: str, req: AnnotationRequest):
    get_job(ident)
    try: return annotate(resources()[0],ident,model=req.model)
    except ValueError as exc: raise HTTPException(409,str(exc))
    except (OSError,KeyError) as exc: raise HTTPException(503,f"Annotation unavailable: {type(exc).__name__}")
