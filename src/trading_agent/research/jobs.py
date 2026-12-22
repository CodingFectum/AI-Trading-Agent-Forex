"""Single-process cooperative background research jobs."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from .experiments import execute, validate_spec, software_version


class ResearchJobs:
    def __init__(self, store):
        self.store = store
        self.pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="research")
        self.lock = Lock()
        # Recover interrupted work after a server restart. Run one API worker per database.
        for job in store.list():
            if job["status"] in ("VALIDATING","RUNNING"):
                store.transition(job["id"],job["status"],"FAILED",error="Server stopped before completion")

    def start(self, ident):
        with self.lock:
            if not self.store.transition(ident,"CREATED","VALIDATING"):
                raise ValueError("Only CREATED experiments can be started")
            self.pool.submit(self._run,ident)

    def _run(self, ident):
        status="VALIDATING"
        def cancelled():
            return bool(self.store.get(ident)["cancel"])
        try:
            spec=self.store.get(ident)["spec"]
            if spec["software"] != software_version():
                raise ValueError("Software version changed since experiment creation")
            validate_spec(spec,self.store.dataset(spec["dataset_id"]))
            if cancelled():
                self.store.transition(ident,status,"CANCELLED")
                return
            self.store.transition(ident,status,"RUNNING")
            status="RUNNING"
            report=execute(self.store,spec,cancelled=cancelled,
                           progress=lambda v:self.store.progress(ident,v))
            if cancelled():
                self.store.transition(ident,status,"CANCELLED")
            else:
                self.store.transition(ident,status,"COMPLETED",report=report)
        except InterruptedError:
            self.store.transition(ident,status,"CANCELLED")
        except Exception as exc:
            self.store.transition(ident,status,"FAILED",error=f"{type(exc).__name__}: {exc}")
