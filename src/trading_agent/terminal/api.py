"""Local read-only dashboard adapters over historical data and research results."""
from pathlib import Path
import json
import sqlite3
from urllib.request import urlopen

from fastapi import APIRouter, HTTPException, Query

from . import service as s
from .cache import cached_snapshot

router=APIRouter(prefix="/api/terminal",tags=["terminal"])


def call(fn,*args):
    try: return fn(*args)
    except KeyError: raise HTTPException(404,"Record not found")
    except FileNotFoundError: raise HTTPException(503,"Database unavailable")
    except (ValueError,TypeError) as exc: raise HTTPException(400,str(exc))
    except sqlite3.Error: raise HTTPException(503,"Database unavailable or incompatible")


@router.get("/catalog")
def catalog(): return call(s.catalog)


@router.get("/broker-profile")
def broker_profile():
    from .broker_profile import broker_profile
    return call(broker_profile)


@router.get("/candles")
def candles(symbol:str, timeframe:str="15m", as_of:int=Query(0,ge=0),
            limit:int=Query(150,ge=1,le=300), before:int|None=Query(None,ge=0), experiment:str|None=None):
    if timeframe not in s.TF or not as_of: raise HTTPException(400,"Valid timeframe and as_of required")
    calendar=call(s.configured_calendar,experiment,symbol)
    return call(s.candles,symbol,timeframe,as_of,limit,before,calendar)


@router.get("/analysis")
def analysis(symbol:str, timeframe:str="15m", as_of:int=Query(0,ge=0),
             lookback:int=Query(10080,ge=60,le=129600), tick_size:float|None=Query(None,gt=0), experiment:str|None=None):
    if timeframe not in s.TF or not as_of: raise HTTPException(400,"Valid timeframe and as_of required")
    return call(cached_snapshot,symbol,timeframe,as_of,lookback,tick_size,experiment)


@router.get("/experiments")
def experiments(): return call(s.research_list)


@router.get("/experiments/{ident}")
def experiment(ident:str,window:int=Query(0,ge=0),offset:int=Query(0,ge=0)):
    return call(s.experiment_view,ident,window,offset)


@router.get("/health")
def health(check_ai:bool=False):
    checks={}
    for label,path,query in [
        ("Historical database",s.replay_path(),"SELECT MAX(ts) FROM replay_candles"),
        ("Research database",s.research_path(),"SELECT COUNT(*) FROM research_experiments")]:
        try:
            with s.readonly(path) as db: value=db.execute(query).fetchone()[0]
            checks[label]={"state":"healthy","value":value,"detail":"Read-only query succeeded"}
        except (OSError,sqlite3.Error):
            checks[label]={"state":"unavailable","detail":"Database or expected table unavailable"}
    checks["AI service"]={"state":"unknown","detail":"Not checked"}
    if check_ai:
        try:
            with urlopen("http://127.0.0.1:11434/api/tags",timeout=2) as response:
                models=[x["name"] for x in json.load(response).get("models",[])]
            checks["AI service"]={"state":"healthy","detail":"Ollama responded","models":models}
        except (OSError,ValueError,KeyError):
            checks["AI service"]={"state":"unavailable","detail":"Ollama did not respond"}
    for name in ("Market intelligence","Strategy engine","Signal engine","Risk engine","Execution simulator"):
        checks[name]={"state":"unknown","detail":"On-demand engine; no continuous health probe"}
    return checks


@router.get("/compare")
def compare(ids:str=Query(...,max_length=400)):
    return call(s.compare_experiments,ids.split(","))


@router.get("/jobs/{ident}")
def job_status(ident:str):
    return call(s.experiment_status,ident)


@router.get("/experiments/{ident}/markers")
def markers(ident:str,symbol:str,start:int=Query(...,ge=0),end:int=Query(...,ge=0),window:int=Query(0,ge=0)):
    return call(s.report_markers,ident,window,symbol,start,end)


@router.get("/datasets")
def datasets(): return call(s.dataset_catalog)


@router.get("/strategies")
def strategies(): return call(s.strategy_catalog)


@router.get("/experiments/{ident}/trades/{trade_id}")
def trade(ident:str,trade_id:str,window:int=Query(0,ge=0)):
    return call(s.trade_detail,ident,window,trade_id)


from . import records


@router.get("/experiments/{ident}/observations")
def observations(ident:str,window:int=Query(0,ge=0),strategy:str="",state:str="",
                 start:int=Query(0,ge=0),end:int=Query(0,ge=0),offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=200)):
    return call(records.observations,ident,window,strategy,state,start,end,offset,limit)


@router.get("/experiments/{ident}/trace")
def trace(ident:str,kind:str,record_id:str,window:int=Query(0,ge=0)):
    return call(records.trace,ident,window,kind,record_id)


@router.get("/experiments/{ident}/portfolio")
def portfolio(ident:str,window:int=Query(0,ge=0)):
    return call(records.portfolio,ident,window)


@router.get("/quality")
def quality(symbol:str,start:int=Query(...,ge=0),end:int=Query(...,ge=0),experiment:str|None=None):
    return call(records.quality,symbol,start,end,experiment)
