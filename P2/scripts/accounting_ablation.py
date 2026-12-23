#!/usr/bin/env python3
"""S4 (50k, 0.8 load) SP ablation: shared-gateway capacity x capacity-aware (IPF) demand.

Two of the three changes between the alpha and beta accounting are separable here:
  shared_ipf   : shared per-station gateway capacity + capacity-aware IPF demand (current model) -> delivery 0.210
  shared_noipf : shared per-station gateway capacity, plain gravity demand (no IPF)
The alpha number (0.823) used per-logical-link 80 Gbps x4 with non-IPF demand and is read from
results/s4_50k/sp/sp_summary.json (kept as the historical baseline).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation

out = {}
for tag, aware in [("shared_ipf", True), ("shared_noipf", False)]:
    cfg = load_p2_config(ROOT / "configs/s4_50k_flow.yaml")
    cfg.flow["capacity_aware"] = aware
    cfg.raw.setdefault("traffic", {})["capacity_aware"] = aware
    world = build_p2_world(cfg)
    s = run_flow_simulation(cfg, "sp", world=world, verbose=False)["summary"]
    out[tag] = {k: round(float(s[k]), 5) for k in ["delivery_ratio", "latency_ms_mean", "avg_hops", "max_util"]}
    print(tag, out[tag], flush=True)
(ROOT / "results_beta" / "accounting_ablation.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
print("ABLATION_DONE")
