"""Collect P2-beta per-protocol summaries into comparison.csv/json per scenario (mirrors cli compare fields)."""
from __future__ import annotations
import json
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results_beta"
KEYS = ["protocol", "scenario_id", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps",
        "avg_hops", "fallback_fraction", "avg_sr_header_bytes", "latency_ms_mean", "latency_ms_p95_step_mean",
        "loss_prob_mean", "delivery_ratio", "throughput_gbps_mean", "max_util", "avg_util",
        "peak_queue_mb", "compute_time_s", "routing_epochs", "state_summary", "notes"]
ORDER = ["sp", "load_aware", "srv6", "hierls", "geogrid", "cgr_lite"]

for scen_dir in sorted(RES.iterdir()):
    if not scen_dir.is_dir():
        continue
    rows = []
    for proto in ORDER:
        p = scen_dir / f"{proto}_summary.json"
        if not p.exists():
            continue
        s = json.loads(p.read_text(encoding="utf-8"))
        rows.append({k: s.get(k) for k in KEYS if k in s})
    if not rows:
        continue
    df = pd.DataFrame(rows)
    df.to_csv(scen_dir / "comparison.csv", index=False)
    (scen_dir / "comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    print(f"[{scen_dir.name}] {len(rows)} protocols -> comparison.csv")
