"""Summaries of results/sessions/*.csv (SPEC 3.7).

  python scripts/summarize.py sanity --runs idle_dev random_taker_dev --out results/sanity_m1.csv
  python scripts/summarize.py table  --runs naive_bond_dev bond_only_dev --out results/summary_m2_dev.csv \
      --pair bond_only_dev:naive_bond_dev --pair-out results/paired_m2_dev.csv
  python scripts/summarize.py bond-checks --runs naive_bond_dev bond_only_dev --out results/bond_checks_m2_dev.csv
  python scripts/summarize.py main --runs naive_bond_test bond_only_test bond_adr_test full_test --out results/summary_main.csv
  python scripts/summarize.py by-strategy --runs full_test --out results/by_strategy.csv
  python scripts/summarize.py edge-check --runs full_test --out results/edge_check_m3.csv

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


STRATS = ("bond", "adr", "etf")
SYMBOLS_OF = {"bond": ["BOND"], "adr": ["ADR", "CS"], "etf": ["ETF", "AAA", "BBB", "CCC"]}   # what each strategy trades


def config_of(run, df):
    """The experiments.yaml entry a run was made from (the sessions file names it)."""
    import yaml
    with open(os.path.join(ROOT, "configs", "experiments.yaml")) as f:
        return yaml.safe_load(f)[df["config"].iloc[0]]


def describe_strategies(run, df):
    """SPEC 7 "Main" table row, plus which strategies the config runs."""
    row = describe_main(run, df)
    exp = config_of(run, df)
    row["strategies"] = "+".join(exp["strategies"]) if exp["bot"] == "strategies" else exp["bot"]
    row["attribution_max_diff"] = float(abs(df[[f"pnl_{k}" for k in (*STRATS, "other")]].sum(axis=1) - df["pnl_final"]).max())
    row["self_trades"] = int(df["n_self_trades"].sum())
    return row


def by_strategy(run, df):
    """SPEC 7 "By strategy" table: PnL, share of the total, Sharpe across sessions, pooled fill rate."""
    tot = df["pnl_final"].mean()
    fl = pd.read_parquet(os.path.join(ROOT, "data", "runs", run, "fills.parquet"), columns=["kind", "strategy"])
    conv = fl[fl.kind == "convert"].strategy.value_counts() / len(df)
    rows = []
    for k in STRATS:
        x = df[f"pnl_{k}"].to_numpy()
        sent, got = df[f"shares_sent_{k}"].sum(), df[f"shares_filled_{k}"].sum()
        if sent == 0 and not x.any():
            continue
        lo, hi = bootstrap_ci(x)
        sd = x.std(ddof=1)
        row = dict(run=run, strategy=k, pnl_mean=x.mean(), ci95_lo=lo, ci95_hi=hi, share_of_total=x.mean() / tot,
                   sharpe=x.mean() / sd if sd > 0 else float("nan"), fill_rate=got / sent if sent else float("nan"),
                   converts_per_session=float(conv.get(k, 0.0)))
        for s in SYMBOLS_OF[k]:     # exchange-side positions, which are shared: BOND also holds the ETF's BOND leg
            row[f"maxabs_{s}_max"], row[f"maxabs_{s}_median"] = int(df[f"maxabs_{s}"].max()), float(df[f"maxabs_{s}"].median())
        rows.append(row)
    return rows


def edge_check(run, df):
    """M3 reference comparison: realised edge per share of each arbitrage entry against the edge the
    strategy predicted from the book when it entered (pred_best: the touch, pred_avg: after walking
    levels). Both legs are sent together and meet the book we read, so for a balanced entry (both legs
    filled alike) the realised edge must equal pred_avg exactly; the gap to pred_best is the cost of walking
    levels. An entry with unbalanced legs would be legging, and shows up in `share_balanced`."""
    exp = config_of(run, df)
    f = pd.read_parquet(os.path.join(ROOT, "data", "runs", run, "fills.parquet"))
    f = f[(f.kind == "fill") & f.group.notna() & f.strategy.isin(["adr", "etf"])].copy()
    f["cash"] = -np.where(f["dir"] == "BUY", 1, -1) * f["price"] * f["size"]
    import yaml
    with open(os.path.join(ROOT, "configs", "default.yaml")) as fh:
        conv = yaml.safe_load(fh)["public"]["conversions"]
    rows = []
    for k, sym, w in (("adr", "ADR", {"CS": 1}), ("etf", "ETF", {"AAA": 2, "BBB": 3, "CCC": 2})):
        g = f[f.strategy == k]
        if g.empty:
            continue
        Q = exp["params"][k]["Q"]
        c = conv[sym]["fee"] / Q
        out = []
        for (seed, grp), x in g.groupby(["seed", "group"]):
            n = x.loc[x.symbol == sym, "size"].sum()
            balanced = all(x.loc[x.symbol == leg, "size"].sum() * conv[sym]["unit"] == wt * n for leg, wt in w.items())
            side = x.loc[x.symbol == sym, "dir"].iloc[0]
            bond = 0 if k == "adr" else conv["ETF"]["basket"]["BOND"] * 1000 * (n / conv["ETF"]["unit"]) * (1 if side == "BUY" else -1)
            out.append(dict(pred_best=x.pred_best.iloc[0], pred_avg=x.pred_avg.iloc[0], n=n, balanced=balanced,
                            realised=(x.cash.sum() + bond) / n - c))
        o = pd.DataFrame(out)
        b = o[o.balanced]
        rows.append(dict(run=run, strategy=k, n_entries=len(o), share_balanced=float(o.balanced.mean()),
                         mean_pred_best=o.pred_best.mean(), mean_pred_avg=o.pred_avg.mean(),
                         mean_realised=b.realised.mean(), mean_gap_to_pred_avg=float((b.realised - b.pred_avg).mean()),
                         max_abs_gap_to_pred_avg=float((b.realised - b.pred_avg).abs().max()),
                         mean_gap_to_pred_best=float((b.realised - b.pred_best).mean()),
                         shares_per_entry=o.n.mean()))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["sanity", "table", "bond-checks", "main", "by-strategy", "edge-check"])
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pair", action="append", default=[], metavar="A:B", help="paired difference A - B (table)")
    ap.add_argument("--pair-out")
    a = ap.parse_args()
    if a.what == "sanity":
        rows = [describe(r, sessions(r)) for r in a.runs]
    elif a.what == "table":
        rows = [describe_main(r, sessions(r)) for r in a.runs]
    elif a.what == "main":
        rows = [describe_strategies(r, sessions(r)) for r in a.runs]
    elif a.what == "by-strategy":
        rows = [x for r in a.runs for x in by_strategy(r, sessions(r))]
    elif a.what == "edge-check":
        rows = [x for r in a.runs for x in edge_check(r, sessions(r))]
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
