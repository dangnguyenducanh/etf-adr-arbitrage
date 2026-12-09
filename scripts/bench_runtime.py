"""M1 runtime check: one full-length session with random_taker, 5 repetitions, one process.

  taskset -c 22 python scripts/bench_runtime.py

Writes results/runtime_m1.csv (wall seconds, load average and peak RSS per repetition). Wall time
depends on host load, so the load average is recorded next to each number; PnL does not (lock step).
"""
import asyncio
import os
import resource
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pandas as pd

from bot import baselines
from scripts.run_sessions import build_cfg, run_async

rows = []
for rep in range(5):
    cfg = build_cfg({})
    t0 = time.perf_counter()
    cpu0 = time.process_time()
    session, _ = asyncio.run(run_async(cfg, 7, baselines.RandomTaker(7)))
    rows.append(dict(rep=rep, ticks=session.t, wall_s=time.perf_counter() - t0, cpu_s=time.process_time() - cpu0,
                     load1=os.getloadavg()[0], pnl=session.eng.pnl(), log_sha256=session.result()["log_sha256"][:16],
                     peak_rss_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024))
df = pd.DataFrame(rows)
assert df.log_sha256.nunique() == 1       # same seed, same bytes, every repetition
df.to_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "runtime_m1.csv"), index=False)
print(df.round(3).to_string(index=False))
print(f"median wall {df.wall_s.median():.2f}s, median cpu {df.cpu_s.median():.2f}s, min {df.wall_s.min():.2f}, max {df.wall_s.max():.2f}")
