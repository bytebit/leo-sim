#!/usr/bin/env bash
# Reproduce P1 deliverables from the P1 directory.
# Usage: bash scripts/run_p1.sh            (full)
#        bash scripts/run_p1.sh quick      (tests + small scenarios only)
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results/snapshots results/contacts results/benchmarks results/tle_analysis results/viz_s1 results/viz_s6

echo "[1/8] tests"
python3 -m pytest -q

echo "[2/8] TLE snapshot info + SGP4 reference validation"
python3 -m leo_sim.cli tle-info --manifest data/tle/starlink_20261221/manifest.json \
  --out results/tle_info.json > results/tle_info.log

echo "[3/8] TLE analysis (records CSV + plots)"
python3 -m leo_sim.cli tle-analyze --config configs/s6_tle_starlink.yaml --outdir results/tle_analysis > results/tle_analysis.log

if [ "${1:-full}" = "quick" ]; then
  echo "quick mode: skipping contacts/benchmarks/visualizations"
  exit 0
fi

echo "[4/8] snapshots with CSV (S6 real TLE, S1 Walker)"
python3 -m leo_sim.cli snapshot --config configs/s6_tle_starlink.yaml --t 0 --write-csv --out-prefix results/snapshots/s6_tle_t0 > results/snapshots/s6_tle_t0.log
python3 -m leo_sim.cli snapshot --config configs/s1_starlink1.yaml --t 0 --write-csv --out-prefix results/snapshots/s1_t0 > results/snapshots/s1_t0.log
python3 -m leo_sim.cli snapshot --config configs/s0_smoke.yaml --t 0 --write-csv --out-prefix results/snapshots/s0_t0 > results/snapshots/s0_t0.log

echo "[5/8] contact intervals (S6 10 min, S1 90 min, S5 100k 10 min)"
python3 -m leo_sim.cli contacts --config configs/s6_tle_starlink.yaml --duration 600 --step 10 --ground --out-prefix results/contacts/s6_10min > results/contacts/s6_10min.log
python3 -m leo_sim.cli contacts --config configs/s1_starlink1.yaml --duration 5400 --step 30 --ground --out-prefix results/contacts/s1_90min > results/contacts/s1_90min.log
python3 -m leo_sim.cli contacts --config configs/s5_100k_stress.yaml --duration 600 --step 10 --no-ground --out-prefix results/contacts/s5_100k_10min > results/contacts/s5_100k_10min.log

echo "[6/8] benchmarks (S1, S4 50k, S5 100k)"
python3 -m leo_sim.cli benchmark --config configs/s1_starlink1.yaml --repeats 5 --out results/benchmark_s1.json > results/benchmark_s1.log
python3 -m leo_sim.cli benchmark --config configs/s4_50k.yaml --repeats 5 --out results/benchmark_s4_50k.json > results/benchmark_s4_50k.log
python3 -m leo_sim.cli benchmark --config configs/s5_100k_stress.yaml --repeats 5 --out results/benchmark_s5_100k.json > results/benchmark_s5_100k.log

echo "[7/8] visualizations"
python3 -m leo_sim.cli visualize --config configs/s6_tle_starlink.yaml --t 0 --outdir results/viz_s6 > results/viz_s6.log
python3 -m leo_sim.cli visualize --config configs/s1_starlink1.yaml --t 0 --outdir results/viz_s1 --tracks --track-duration 1800 --track-step 30 > results/viz_s1.log

echo "[8/8] combined dashboard"
PYTHONPATH=. python3 scripts/make_p1_assets.py > results/viz_dashboard.log

echo "done. Dashboard: results/viz/index.html"
