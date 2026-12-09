"""M1 retune check (SPEC 3.5): how often is the ADR / ETF book one-sided as maker intensity varies?

  taskset -c 22 python scripts/liquidity_sweep.py

Idle bot on dev seeds 0-9, so no strategy profit can influence the choice. Writes
results/liquidity_sweep_m1.csv. The SPEC's sanity target is a two-sided book on >= 95% of ticks.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import pandas as pd

from bot import baselines
from scripts.run_sessions import build_cfg, run_async

GRID = [(0.25, 0.3), (0.3, 0.3), (0.35, 0.3), (0.4, 0.3), (0.5, 0.3), (0.4, 0.4), (0.4, 0.45), (0.4, 0.5)]
rows = []
for lam_adr, lam_etf in GRID:
    cfg = build_cfg({"market": {"agents": {"ADR": {"lam": lam_adr}, "ETF": {"lam": lam_etf}}}})
    res = [asyncio.run(run_async(cfg, seed, baselines.Idle()))[0].result() for seed in range(10)]
    rows.append(dict(lam_adr=lam_adr, lam_etf=lam_etf,
                     adr_onesided_mean=sum(r["onesided_pct_ADR"] for r in res) / 10,
                     adr_onesided_max=max(r["onesided_pct_ADR"] for r in res),
                     etf_onesided_mean=sum(r["onesided_pct_ETF"] for r in res) / 10,
                     etf_onesided_max=max(r["onesided_pct_ETF"] for r in res)))
df = pd.DataFrame(rows)
df.to_csv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "results", "liquidity_sweep_m1.csv"), index=False)
print(df.round(2).to_string(index=False))
