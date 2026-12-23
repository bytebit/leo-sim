"""Collect the RIP-like / OSPF-like reference results into comparison.csv per scenario.

Layout: results_beta/igp_like/<scenario>/{sp,hop_count,ospf_like,rip_like}_summary.json
Usage:  python3 scripts/aggregate_igp_like.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "results_beta" / "igp_like"
PROTOS = ["sp", "hop_count", "ospf_like", "rip_like"]
KEYS = ["protocol", "scenario_id", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps",
        "avg_hops", "fallback_fraction", "avg_sr_header_bytes", "latency_ms_mean", "latency_ms_p95_step_mean",
        "loss_prob_mean", "delivery_ratio", "throughput_gbps_mean", "max_util", "avg_util",
        "peak_queue_mb", "compute_time_s", "routing_epochs", "state_summary", "notes"]

for scen in sorted(p for p in BASE.iterdir() if p.is_dir()):
    rows = []
    for proto in PROTOS:
        p = scen / f"{proto}_summary.json"
        if not p.exists():
            continue
        s = json.loads(p.read_text(encoding="utf-8"))
        rows.append({k: s.get(k) for k in KEYS if k in s})
    if not rows:
        continue
    pd.DataFrame(rows).to_csv(scen / "comparison.csv", index=False)
    (scen / "comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    print(f"[{scen.name}] {len(rows)} protocols -> comparison.csv")
