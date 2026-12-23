#!/usr/bin/env bash
# Reproduce P3-alpha (K3 packet slice) results.  Runtime: roughly 4-6 minutes on a 2-core VM.
# For short-lived shells set P3_BUDGET_S (e.g. 36) and re-run the script until it completes:
# completed (mode, rate) tasks are recorded in results/<slice>/sweep_tasks.jsonl.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results/logs

FRACTIONS="0.25,0.5,0.75,0.9,1.0,1.1,1.25,1.5"
CLEAN_FRACTIONS="0.25,1.0,1.5"
BUDGET="${P3_BUDGET_S:-0}"

run_sweep() {  # slice outdir logfile
  local rc=0
  python3 scripts/run_p3_alpha.py sweep --slice "$1" --outdir "$2" \
    --fractions "$FRACTIONS" --clean-control --clean-fractions "$CLEAN_FRACTIONS" \
    --probe-duration 0.02 --budget-s "$BUDGET" 2>&1 | tee "$3" || rc=${PIPESTATUS[0]}
  return "$rc"
}

if [ "${P3_SKIP_TESTS:-0}" != "1" ]; then
  echo "[1/6] tests"
  python3 -m pytest -q
fi

if [ "${P3_SKIP_BUILD:-0}" != "1" ]; then
  echo "[2/6] build S1 slices (SP background, s1_flow.yaml)"
  python3 -m leo_p3.cli build --p2-config ../P2/configs/s1_flow.yaml --protocol sp \
    --strategy max_headroom --outdir results/s1_headroom > results/logs/p3_build_s1_headroom.log
  python3 -m leo_p3.cli build --p2-config ../P2/configs/s1_flow.yaml --protocol sp \
    --strategy max_demand --outdir results/s1_maxdemand > results/logs/p3_build_s1_maxdemand.log
fi

echo "[3/6] sweep: S1 max-headroom slice (22 hops, 59.6 ms propagation)"
rc=0; run_sweep results/s1_headroom/slice_spec.json results/s1_headroom results/logs/p3_sweep_s1_headroom.log || rc=$?
if [ "$rc" = "3" ]; then echo "budget reached; re-run to continue"; exit 0; elif [ "$rc" != "0" ]; then exit "$rc"; fi

echo "[4/6] sweep: S1 max-demand slice (7 hops, 18.1 ms propagation)"
rc=0; run_sweep results/s1_maxdemand/slice_spec.json results/s1_maxdemand results/logs/p3_sweep_s1_maxdemand.log || rc=$?
if [ "$rc" = "3" ]; then echo "budget reached; re-run to continue"; exit 0; elif [ "$rc" != "0" ]; then exit "$rc"; fi

echo "[5/6] long-burst check: 1.5x on the 7-hop slice (60 ms burst, ~15 s)"
python3 -m leo_p3.cli sweep --slice results/s1_maxdemand/slice_spec.json \
  --rates 86.166 --probe-duration 0.06 --outdir results/s1_maxdemand_longburst \
  > results/logs/p3_sweep_longburst.log

echo "[6/6] done"
