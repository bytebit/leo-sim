"""Collect sub-epoch (15 s vs 60 s routing epoch) results into comparison.csv per scenario dir.

Layout: results_beta/subepoch/<scenario>/<proto>_summary.json
Usage:  python3 scripts/aggregate_subepoch.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "results_beta" / "subepoch"
KEYS = ["protocol", "scenario_id", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps",
        "avg_hops", "fallback_fraction", "avg_sr_header_bytes", "latency_ms_mean", "latency_ms_p95_step_mean",
        "loss_prob_mean", "delivery_ratio", "throughput_gbps_mean", "max_util", "avg_util",
        "peak_queue_mb", "compute_time_s", "routing_epochs", "state_summary", "notes"]

for scen in sorted(p for p in BASE.iterdir() if p.is_dir()):
    rows = []
    for f in sorted(scen.glob("*_summary.json")):
        if f.name.endswith("_summary_pretty.json"):
            continue
        s = json.loads(f.read_text(encoding="utf-8"))
        rows.append({k: s.get(k) for k in KEYS if k in s})
    if rows:
        pd.DataFrame(rows).to_csv(scen / "comparison.csv", index=False)
        print(f"[{scen.name}] {len(rows)} protocols -> comparison.csv")
