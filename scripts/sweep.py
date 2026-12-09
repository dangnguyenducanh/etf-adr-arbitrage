"""Grid search over bot parameters on DEV seeds only (SPEC D5). One row per grid point.

  python scripts/sweep.py --config bond_only --seeds 0:50 --out results/tuning_bond_m2.csv \
      --set params.bond.k=5,10,20 --set params.bond.soft=30,50,70 --set risk.max_age=null,20

`--set a.b.c=v1,v2` replaces experiments.yaml[config][a][b][c] (values parsed as YAML: 5, 0.1, null).
Every point runs the same seeds, so points are paired. Test seeds are refused: parameters are never
chosen on them.
"""
import os
import sys

if __name__ == "__main__":
    if os.environ.get("PYTHONHASHSEED") != "0":
        os.environ["PYTHONHASHSEED"] = "0"
        os.execv(sys.executable, [sys.executable] + sys.argv)
    for _v in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(_v, "2")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import argparse
import copy
import itertools
from multiprocessing import Pool

import numpy as np
import pandas as pd
import yaml

from scripts.run_sessions import ROOT, parse_seeds, run_one


def set_path(d, path, value):
    *head, last = path.split(".")
    for k in head:
        d = d.setdefault(k, {})
    d[last] = value


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--set", action="append", default=[], metavar="PATH=V1,V2")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    seeds = parse_seeds(a.seeds)
    if max(seeds) >= 1000:
        sys.exit("sweeps run on dev seeds (< 1000) only")
    with open(os.path.join(ROOT, "configs", "experiments.yaml")) as f:
        base = yaml.safe_load(f)[a.config]
    axes = []
    for s in a.set:
        path, _, vals = s.partition("=")
        axes.append((path, [yaml.safe_load(v) for v in vals.split(",")]))
    rows = []
    with Pool(a.workers) as pool:
        for combo in itertools.product(*[v for _, v in axes]):
            exp = copy.deepcopy(base)
            for (path, _), v in zip(axes, combo):
                set_path(exp, path, v)
            res = pool.map(run_one, [(a.config, exp, s, None) for s in seeds], chunksize=1)
            r = pd.DataFrame([x[0] for x in res])
            row = {path: v for (path, _), v in zip(axes, combo)}
            row.update(n=len(r), pnl_mean=r.pnl_final.mean(), pnl_median=r.pnl_final.median(),
                       pnl_std=r.pnl_final.std(ddof=1), max_inv_pct=r.max_inv_pct.max(),
                       fill_rate=r.fill_rate.mean(), shares_filled=r.shares_filled.mean(),
                       n_cancels=r.n_cancels.mean(), limit_rejects=int(r.n_reject_limit.sum()),
                       other_rejects=int(r.n_reject_other.sum()))
            rows.append(row)
            print({k: (round(float(v), 4) if isinstance(v, (float, np.floating)) else v) for k, v in row.items()}, flush=True)
    pd.DataFrame(rows).to_csv(os.path.join(ROOT, a.out), index=False)


if __name__ == "__main__":
    main()
