#!/usr/bin/env bash
# Reproduce P2-alpha results (about 2-3 minutes on the 2-core validation VM).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results/logs

echo "[1/6] tests"
python3 -m pytest -q

echo "[2/6] S1 1.6k: all five protocols"
python3 -m leo_p2.cli compare --config configs/s1_flow.yaml --outdir results/s1_compare > results/logs/s1_compare.log

echo "[3/6] S4 50k: SP / LoadAware / HierLS / GeoGrid / SRv6"
for proto in sp load_aware hierls geogrid srv6; do
  python3 -m leo_p2.cli run --config configs/s4_50k_flow.yaml --protocol "$proto" --outdir "results/s4_50k/$proto" > "results/logs/s4_${proto}.log"
done

echo "[4/6] S5 100k: SP / LoadAware / HierLS"
for proto in sp load_aware hierls; do
  python3 -m leo_p2.cli run --config configs/s5_100k_flow.yaml --protocol "$proto" --outdir "results/s5_100k/$proto" > "results/logs/s5_${proto}.log"
done

echo "[5/6] S6 real TLE: SP / HierLS; S4 failure scenario"
for proto in sp hierls; do
  python3 -m leo_p2.cli run --config configs/s6_tle_flow.yaml --protocol "$proto" --outdir "results/s6_tle/$proto" > "results/logs/s6_${proto}.log"
done
python3 -m leo_p2.cli run --config configs/s4_50k_failure.yaml --protocol sp --outdir results/s4_50k_failure/sp > results/logs/s4_failure.log

echo "[6/6] aggregate + plots + dashboard"
PYTHONPATH=. python3 scripts/aggregate_p2.py > results/logs/aggregate.log
echo "done. Dashboard: results/viz/index.html; table: results/comparison_all.csv"
