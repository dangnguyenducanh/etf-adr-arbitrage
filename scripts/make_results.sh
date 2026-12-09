#!/bin/bash
# Rebuild every summary table, the headline numbers and the plot from results/sessions/*.csv and data/runs/*.
# Run the sessions first (see README "Reproduce"). Nothing here runs a market session.
set -e
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
S="$PY scripts/summarize.py"
ALL=""; echo "step 1: sanity bots"
$S sanity --runs idle_dev random_taker_dev --out results/sanity_m1.csv >/dev/null
echo "step 2: BOND alone (dev seeds)"
$S table --runs naive_bond_dev naive_bond_k30_dev bond_nopenny_dev bond_nosoft_dev bond_only_dev --out results/summary_m2_dev.csv \
  --pair bond_only_dev:naive_bond_dev --pair bond_only_dev:naive_bond_k30_dev --pair bond_nosoft_dev:naive_bond_k30_dev \
  --pair bond_nopenny_dev:naive_bond_k30_dev --pair bond_nosoft_dev:bond_nopenny_dev --pair bond_only_dev:bond_nosoft_dev \
  --pair-out results/paired_m2_dev.csv >/dev/null
$S table --runs bond_nopenny_wide_dev bond_nosoft_wide_dev --out results/summary_m2_wide_dev.csv \
  --pair bond_nosoft_wide_dev:bond_nopenny_wide_dev --pair-out results/paired_m2_wide_dev.csv >/dev/null
$S bond-checks --runs naive_bond_dev naive_bond_k30_dev bond_nopenny_dev bond_nosoft_dev bond_only_dev --out results/bond_checks_m2_dev.csv >/dev/null
$S bond-checks --runs bond_nopenny_wide_dev bond_nosoft_wide_dev --out results/bond_checks_m2_wide_dev.csv >/dev/null
echo "step 3: ADR and ETF (dev seeds), then the main table on test seeds"
$S main --runs bond_only_dev bond_final_dev bond_adr_dev full_dev full_delay1_dev --out results/summary_m3_dev.csv \
  --pair full_dev:bond_adr_dev --pair full_delay1_dev:full_dev --pair-out results/paired_m3_delay_dev.csv >/dev/null
$S main --runs bond_only_dev bond_adr_pair_only_dev bond_adr_s30_dev bond_adr_noskew_dev bond_adr_hedge0_dev bond_final_dev bond_adr_dev full_dev \
  --out results/summary_m3_adr_dev.csv --pair bond_adr_pair_only_dev:bond_only_dev --pair bond_adr_s30_dev:bond_adr_pair_only_dev \
  --pair bond_adr_s30_dev:bond_adr_noskew_dev --pair bond_adr_s30_dev:bond_adr_hedge0_dev --pair bond_adr_dev:bond_final_dev \
  --pair full_dev:bond_adr_dev --pair full_dev:bond_final_dev --pair-out results/paired_m3_dev.csv >/dev/null
$S main --runs random_taker_test naive_bond_test bond_only_test bond_final_test bond_adr_test full_test --out results/summary_main.csv \
  --pair bond_final_test:naive_bond_test --pair bond_adr_test:bond_final_test --pair full_test:bond_adr_test \
  --pair full_test:bond_final_test --pair full_test:naive_bond_test --pair-out results/paired_main.csv >/dev/null
$S by-strategy --runs full_test --out results/by_strategy.csv >/dev/null
$S edge-check --runs full_test bond_adr_test --out results/edge_check_m3.csv >/dev/null
echo "step 4: ablation, skew, ETF Q sweep, robustness, headline, plot"
$S ablation --runs full_test full_no_bond_test full_no_adr_test full_no_etf_test full_no_skew_test full_no_convert_test --out results/ablation.csv >/dev/null
$S skew-check --runs full_test full_no_skew_test --out results/skew_vs_as.csv >/dev/null
$S sweep-q --runs full_etfq10_test full_etfq20_test full_etfq50_test full_test --out results/sweep_etf_q.csv >/dev/null
R=""; P=""
for s in no_dislocation high_vol more_informed tight_books; do
  R="$R bond_final_${s}_test full_${s}_test"; P="$P --pair full_${s}_test:bond_final_${s}_test"
done
$S main --runs bond_final_test@50 full_test@50 $R full_test full_delay1_test --out results/robustness.csv \
  --pair full_test@50:bond_final_test@50 $P --pair full_delay1_test:full_test --pair-out results/paired_robustness.csv >/dev/null
$S headline --runs full_test --out results/headline.json >/dev/null
$PY scripts/plot_pnl.py
echo done
