#!/bin/bash
# Build step 4 runs (PROGRESS "Step 4"). Results do not depend on cores or workers (lock-step clock).
#   1. test seeds 1000-1099 (N = 100): the four strategy runs of the main table, the ablations, the ETF Q sweep, the latency probe
#   2. test seeds 1000-1049 (N = 50): the four robustness markets, `full` and `bond_final` in each
#   3. dev seeds 0-49: every strategy run of steps 2-3 again, because D36 changed the order of messages inside a tick
#      (the baselines idle, random_taker and naive_bond do not use that code and are not rerun)
cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"      # TASKSET="taskset -c 8-15" pins the cores (what the logged runs used); empty by default
run() { $TASKSET "$PY" scripts/run_sessions.py --config "$1" --seeds "$2" --workers "${WORKERS:-2}"; }
for c in bond_only bond_final bond_adr full full_no_bond full_no_adr full_no_etf full_no_skew full_no_convert \
         full_etfq10 full_etfq20 full_etfq50 full_delay1; do
  run $c 1000:1100
done
for s in no_dislocation high_vol more_informed tight_books; do
  run full_$s 1000:1050
  run bond_final_$s 1000:1050
done
for c in bond_only bond_nosoft bond_nopenny bond_nosoft_wide bond_nopenny_wide bond_final bond_adr bond_adr_s30 bond_adr_pair_only \
         bond_adr_noskew bond_adr_hedge0 full full_delay1; do
  run $c 0:50
done
