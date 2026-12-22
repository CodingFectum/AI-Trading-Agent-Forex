"""Profile isolated synthetic terminal queries. Does not read or modify project databases."""
import argparse
import math
import os
import tempfile
import time

import pandas as pd

from trading_agent.replay.data import import_frame
from trading_agent.terminal.cache import cached_snapshot
from trading_agent.terminal.service import candles


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--minutes",type=int,default=10080)
    args=parser.parse_args()
    if not 60<=args.minutes<=129600:
        parser.error("minutes must be between 60 and 129600")
    with tempfile.TemporaryDirectory() as directory:
        path=os.path.join(directory,"replay.sqlite")
        os.environ["REPLAY_DB"]=path
        idx=pd.date_range("2026-09-01",periods=args.minutes,freq="min",tz="UTC")
        values=[1.12+.001*math.sin(i/8)+.0004*math.sin(i/59) for i in range(len(idx))]
        frame=pd.DataFrame(dict(open=values,high=[v+.0002 for v in values],
            low=[v-.0002 for v in values],close=values,volume=10),index=idx)
        import_frame(path,"EURUSD",frame)
        end=int(idx[-1].value//1_000_000)+60000
        for label,fn in [
            ("M15 candles",lambda:candles("EURUSD","15m",end,150)),
            ("Cold snapshot",lambda:cached_snapshot("EURUSD","15m",end,args.minutes)),
            ("Cached snapshot",lambda:cached_snapshot("EURUSD","15m",end,args.minutes))]:
            start=time.perf_counter()
            fn()
            print(f"{label}: {time.perf_counter()-start:.3f}s",flush=True)


if __name__=="__main__":
    main()
