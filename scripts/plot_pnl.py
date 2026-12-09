"""results/pnl_over_time.png: mean mark-to-market PnL against tick, with 10-90% bands across sessions (SPEC section 7).

  python scripts/plot_pnl.py [--out results/pnl_over_time.png]

Reads data/runs/<run>/ticks.parquet (written by scripts/run_sessions.py, one row per session every 10 ticks).
Lines: BOND alone (50 / 70), BOND + ADR, and the full bot, all on test seeds 1000-1099. The band is the
spread between sessions, so it shows how steadily each line is earned, not just how much.
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
# (run, label, colour): three colours that stay apart for the common colour-vision deficiencies
LINES = [("bond_final_test", "BOND only", "#0072B2"), ("bond_adr_test", "BOND + ADR", "#E69F00"),
         ("full_test", "BOND + ADR + ETF (full)", "#009E73")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="results/pnl_over_time.png")
    a = ap.parse_args()
    fig, ax = plt.subplots(figsize=(8, 4.8), dpi=110)
    for run, label, colour in LINES:
        t = pd.read_parquet(os.path.join(ROOT, "data", "runs", run, "ticks.parquet"), columns=["seed", "t", "pnl_mtm"])
        g = t.groupby("t")["pnl_mtm"]
        n = t["seed"].nunique()
        ax.fill_between(g.quantile(0.1).index, g.quantile(0.1), g.quantile(0.9), color=colour, alpha=0.18, lw=0)
        ax.plot(g.mean().index, g.mean(), color=colour, lw=2, label=f"{label}: {g.mean().iloc[-1]:,.0f} at t = {g.mean().index[-1]}")
    ax.set_xlabel("tick (session length 2000)")
    ax.set_ylabel("mark-to-market PnL")
    ax.set_title(f"Mean PnL over a session, {n} test sessions (band: 10th to 90th percentile)", fontsize=10)
    ax.grid(alpha=0.3)
    ax.legend(loc="upper left", frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(os.path.join(ROOT, a.out))


if __name__ == "__main__":
    main()
