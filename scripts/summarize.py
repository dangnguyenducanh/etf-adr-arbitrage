"""Summaries of results/sessions/*.csv (SPEC 3.7).

  python scripts/summarize.py sanity --runs idle_dev random_taker_dev --out results/sanity_m1.csv
  python scripts/summarize.py table  --runs naive_bond_dev bond_only_dev --out results/summary_m2_dev.csv \
      --pair bond_only_dev:naive_bond_dev --pair-out results/paired_m2_dev.csv
  python scripts/summarize.py bond-checks --runs naive_bond_dev bond_only_dev --out results/bond_checks_m2_dev.csv

`table` is the "Main" table of SPEC section 7 (later steps add columns). `--pair a:b` gives the paired
difference X_i(a) - X_i(b) over the seeds both runs share, with a 95% bootstrap CI: because the fair
path and the marketplace draws are the same for a seed whatever the bot does (CRN, D6), the pairing
removes most of the market noise from the comparison.
"""
import argparse
import os
import sys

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


def sessions(run):
    return pd.read_csv(os.path.join(ROOT, "results", "sessions", f"{run}.csv"))


def describe(run, df):
    x = df["pnl_final"].to_numpy()
    lo, hi = bootstrap_ci(x)
    sd = x.std(ddof=1) if len(x) > 1 else float("nan")
    return dict(run=run, n=len(x), pnl_mean=x.mean(), ci95_lo=lo, ci95_hi=hi, pnl_median=np.median(x),
                pnl_std=sd, sharpe=x.mean() / sd if sd and sd > 0 else float("nan"),
                p_loss=float((x < 0).mean()), max_inv_pct=df["max_inv_pct"].max(),
                limit_rejects=int(df["n_reject_limit"].sum()), blow_outs=int(df["blown_out"].sum()))


def describe_main(run, df):
    """SPEC section 7 "Main" columns. Sharpe is per session, not annualised: mean / std (ddof=1)."""
    row = describe(run, df)
    row["max_inv_pct_median"] = df["max_inv_pct"].median()
    row["max_q_bond_max"] = int(df["maxabs_BOND"].max())
    row["max_q_bond_median"] = float(df["maxabs_BOND"].median())
    sent = df["shares_sent"].sum()
    row["fill_rate"] = df["shares_filled"].sum() / sent if sent else float("nan")   # pooled filled / sent shares
    row["converts_per_session"] = df["n_converts"].mean()
    row["other_rejects"] = int(df["n_reject_other"].sum())
    row["self_trades"] = int(df["n_self_trades"].sum())
    return row


def paired(a, b):
    """Paired difference of two runs on the same seeds: mean, 95% CI, and how often a beats b."""
    da, db = sessions(a), sessions(b)
    m = da.merge(db, on="seed", suffixes=("_a", "_b"))
    assert len(m) == len(da) == len(db), "runs must cover the same seeds"
    d = (m["pnl_final_a"] - m["pnl_final_b"]).to_numpy()
    lo, hi = bootstrap_ci(d)
    return dict(a=a, b=b, n=len(d), delta_mean=d.mean(), ci95_lo=lo, ci95_hi=hi, delta_median=np.median(d),
                frac_a_better=float((d > 0).mean()))


def bond_checks(run):
    """M2 acceptance checks from the fill log: edge >= 0 on every BOND fill, and the BOND PnL identity
    PnL = sum over fills of sign * size * (1000 - price) for every session (needs a BOND-only bot)."""
    s = sessions(run)
    f = pd.read_parquet(os.path.join(ROOT, "data", "runs", run, "fills.parquet"))
    f = f[f.kind == "fill"].copy()
    assert set(f.symbol) == {"BOND"}, f"{run}: trades in {sorted(set(f.symbol))}; the identity needs BOND only"
    sign = np.where(f["dir"] == "BUY", 1, -1)
    f["edge"] = sign * (1000 - f["price"])                      # per share, vs the known fair value
    f["pnl"] = f["edge"] * f["size"]
    ident = f.groupby("seed")["pnl"].sum().reindex(s["seed"]).fillna(0.0).to_numpy()
    diff = np.abs(ident - s["pnl_final"].to_numpy())
    by = f.groupby("purpose").apply(lambda g: (g["edge"] * g["size"]).sum() / g["size"].sum(), include_groups=False)
    return dict(run=run, n=len(s), n_fills=len(f), min_edge=int(f["edge"].min()),
                mean_edge_per_share=float(f["pnl"].sum() / f["size"].sum()),
                mean_edge_make=float(by.get("make", np.nan)), mean_edge_take=float(by.get("take", np.nan)),
                max_identity_diff=float(diff.max()), limit_rejects=int(s["n_reject_limit"].sum()),
                other_rejects=int(s["n_reject_other"].sum()), self_trades=int(s["n_self_trades"].sum()),
                blow_outs=int(s["blown_out"].sum()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["sanity", "table", "bond-checks"])
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pair", action="append", default=[], metavar="A:B", help="paired difference A - B (table)")
    ap.add_argument("--pair-out")
    a = ap.parse_args()
    if a.what == "sanity":
        rows = [describe(r, sessions(r)) for r in a.runs]
    elif a.what == "table":
        rows = [describe_main(r, sessions(r)) for r in a.runs]
    else:
        rows = [bond_checks(r) for r in a.runs]
    out = pd.DataFrame(rows)
    out.to_csv(os.path.join(ROOT, a.out), index=False)
    print(out.round(3).to_string(index=False))
    if a.pair:
        p = pd.DataFrame([paired(*x.split(":")) for x in a.pair])
        p.to_csv(os.path.join(ROOT, a.pair_out), index=False)
        print(p.round(3).to_string(index=False))
    if a.what == "bond-checks":
        bad = out[(out.min_edge < 0) | (out.max_identity_diff >= 1e-9) | (out.limit_rejects > 0)
                  | (out.other_rejects > 0) | (out.self_trades > 0)]
        if len(bad):
            sys.exit("BOND CHECKS FAILED:\n" + bad.to_string(index=False))
        print("all BOND checks passed")


if __name__ == "__main__":
    main()
