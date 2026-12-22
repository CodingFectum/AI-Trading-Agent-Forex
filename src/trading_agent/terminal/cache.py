"""Small process-local cache for expensive, deterministic historical snapshots."""
from collections import OrderedDict
from concurrent.futures import Future
from pathlib import Path
from threading import Lock

from .service import replay_path, research_path, configured_calendar, snapshot

_lock=Lock()
_ready=OrderedDict()
_pending={}


def database_version():
    path=Path(replay_path()).resolve()
    def stat(p):
        try:
            s=p.stat()
            return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns
        except FileNotFoundError:
            return None
    return str(path),stat(path),stat(Path(str(path)+"-wal"))


def cached_snapshot(symbol,tf,as_of,lookback,tick_size=None,experiment=None):
    version=database_version()
    calendar=configured_calendar(experiment,symbol) if experiment else None
    # The serialized calendar is part of the key, including its timezone and closures.
    import json
    key=(version,symbol,tf,as_of,lookback,tick_size,json.dumps(calendar,sort_keys=True))
    with _lock:
        if key in _ready:
            _ready.move_to_end(key)
            return _ready[key]
        owner=key not in _pending
        if owner: _pending[key]=Future()
        future=_pending[key]
    if not owner:
        return future.result()
    try:
        result=snapshot(symbol,tf,as_of,lookback,tick_size,calendar)
        with _lock:
            if database_version()==version:
                _ready[key]=result
                while len(_ready)>4: _ready.popitem(last=False)
            _pending.pop(key,None)
        future.set_result(result)
        return result
    except BaseException as exc:
        with _lock: _pending.pop(key,None)
        future.set_exception(exc)
        raise
