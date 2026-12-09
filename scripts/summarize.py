"""Summaries of results/sessions/*.csv (SPEC 3.7). Step 1 has the sanity table; later steps add more.

  python scripts/summarize.py sanity --runs idle_dev random_taker_dev --out results/sanity_m1.csv
"""
import argparse
import os

import numpy as np
import pandas as pd

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def bootstrap_ci(x, n_boot=10_000, seed=0, stat=np.mean):
    """95% percentile bootstrap CI of stat(x): resample sessions with replacement."""
    x = np.asarray(x, dtype=float)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), size=(n_boot, len(x)))
    s = stat(x[idx], axis=1)
    return float(np.percentile(s, 2.5)), float(np.percentile(s, 97.5))


def describe(run, df):
    x = df["pnl_final"].to_numpy()
    lo, hi = bootstrap_ci(x)
    sd = x.std(ddof=1) if len(x) > 1 else float("nan")
    return dict(run=run, n=len(x), pnl_mean=x.mean(), ci95_lo=lo, ci95_hi=hi, pnl_median=np.median(x),
                pnl_std=sd, sharpe=x.mean() / sd if sd and sd > 0 else float("nan"),
                p_loss=float((x < 0).mean()), max_inv_pct=df["max_inv_pct"].max(),
                limit_rejects=int(df["n_reject_limit"].sum()), blow_outs=int(df["blown_out"].sum()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["sanity"])
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = [describe(r, pd.read_csv(os.path.join(ROOT, "results", "sessions", f"{r}.csv"))) for r in a.runs]
    out = pd.DataFrame(rows)
    out.to_csv(os.path.join(ROOT, a.out), index=False)
    print(out.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
