"""Local Phase 6 command line. All execution is simulated."""
import argparse
import json
import os
from pathlib import Path

from .store import ResearchStore
from .experiments import validate_spec, software_version, execute
from .reports import markdown


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",default=os.getenv("RESEARCH_DB","data/research.sqlite"))
    sub=p.add_subparsers(dest="command",required=True)
    reg=sub.add_parser("register",help="Freeze a snapshot of existing replay candles")
    reg.add_argument("--replay-db",default=os.getenv("REPLAY_DB","data/replay.sqlite"))
    reg.add_argument("--symbols",nargs="+",required=True)
    reg.add_argument("--source",required=True)
    reg.add_argument("--price-basis",choices=["bid","ask","mid","unknown"],required=True)
    reg.add_argument("--provenance",help="Optional JSON file with source details and cost-data limitations")
    reg.add_argument("--start",type=int)
    reg.add_argument("--end",type=int)
    run=sub.add_parser("run",help="Run an experiment definition JSON")
    run.add_argument("spec")
    sub.add_parser("list")
    rep=sub.add_parser("report")
    rep.add_argument("id")
    rep.add_argument("--format",choices=["json","markdown"],default="markdown")
    rep.add_argument("--output")
    a=p.parse_args()
    store=ResearchStore(a.db)
    if a.command=="register":
        from trading_agent.replay.data import load_frame
        frames={s:load_frame(a.replay_db,s,a.start,a.end) for s in a.symbols}
        provenance=json.loads(Path(a.provenance).read_text(encoding="utf-8")) if a.provenance else {}
        provenance.update(source=a.source,price_basis=a.price_basis)
        print(store.register(frames,provenance))
    elif a.command=="list":
        print(json.dumps(store.list(),indent=2))
    elif a.command=="run":
        spec=json.loads(Path(a.spec).read_text(encoding="utf-8"))
        spec["software"]=software_version()
        validate_spec(spec,store.dataset(spec["dataset_id"]))
        ident=store.create(spec)
        print("Experiment:",ident,flush=True)
        store.transition(ident,"CREATED","VALIDATING")
        store.transition(ident,"VALIDATING","RUNNING")
        try:
            result=execute(store,spec)
            store.transition(ident,"RUNNING","COMPLETED",report=result)
        except KeyboardInterrupt:
            store.transition(ident,"RUNNING","CANCELLED")
            raise SystemExit(130)
        except Exception as exc:
            store.transition(ident,"RUNNING","FAILED",error=f"{type(exc).__name__}: {exc}")
            raise
        print("COMPLETED",ident)
    else:
        job=store.get(a.id)
        if job["status"]!="COMPLETED": raise SystemExit("Experiment is not completed")
        result=json.dumps(job["report"],indent=2,allow_nan=False) if a.format=="json" else markdown(job)
        if a.output: Path(a.output).write_text(result,encoding="utf-8")
        else: print(result)


if __name__=="__main__": main()
