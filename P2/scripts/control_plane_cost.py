#!/usr/bin/env python3
"""Control-plane cost model v2 (analytical; replaces the v1 FIB/flooding proxy after peer review).

Two metrics per protocol, defined on the *object they measure*:

1. Per-node forwarding state (worst case, same unit for every protocol):
   * destination-based protocols (sp, load_aware, cgr_lite, ecmp): every node keeps one next-hop entry per
     active destination ground station -> K entries; plus a link-state database of N LSA records
     (1 per satellite + 1 per gateway) for the global link-state protocols that compute the table.
   * hierls: a satellite keeps 1 parent entry towards its hub and an LSDB of its area; a hub keeps
     n_areas area-graph entries (and the area summaries).
   * geogrid: 0 forwarding entries (stateless greedy on coordinates) and no LSDB.
   * srv6-style: 0 destination FIB entries (the path is in the packet header); local SID table <= hops.
   Entry sizes are assumptions (FIB entry 8 B, LSA record 64 B) so state is reported in bytes per node.

2. Flooding per routing epoch (64-byte LSA, one record per node per epoch), reported per node, in total,
   and against the total active ISL capacity of the scenario (not the gateway capacity):
   * global link-state: every node's LSA reaches all N nodes -> N*(N-1)*64 B per epoch;
   * hierls: each LSA stays in its area (n_areas * area_size^2) + area summaries (n_areas^2) * 64 B;
   * geogrid: 0.
   Also reported: average per-link control load vs average ISL link capacity (total_isl / n_isl_dir).

ISL capacity totals are measured at t=0 from the P1 engine (sum of active ISL rates).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
RB = ROOT / "results_beta"
OUT = RB / "control_plane"
LSA_B = 64.0
FIB_B = 8.0
SCEN = {
    "S1": ("s1_compare/comparison.csv", 60.0, 0.5, "s1_compare/hierls_summary.json", "configs/s1_flow.yaml"),
    "S3": ("s3_10k/load0.8/comparison.csv", 120.0, 0.8, "s3_10k/load0.2/hierls_summary.json", "configs/s3_10k_flow.yaml"),
    "S4": ("s4_50k/comparison.csv", 120.0, 0.8, "s4_50k/hierls_summary.json", "configs/s4_50k_flow.yaml"),
    "S5": ("s5_100k/comparison.csv", 120.0, 0.8, "s5_100k/hierls_summary.json", "configs/s5_100k_flow.yaml"),
    "S6": ("s6_tle/comparison.csv", 60.0, 0.5, "s6_tle/hierls_summary.json", "configs/s6_tle_flow.yaml"),
}
PROTOS = ["sp", "srv6", "load_aware", "hierls", "geogrid", "cgr_lite"]


def isl_capacity(cfg_name: str) -> tuple[int, float]:
    from leo_p2.config import build_p2_world, load_p2_config
    cfg = load_p2_config(ROOT / cfg_name)
    w = build_p2_world(cfg)
    _, _, _, valid, rate = w.engine.isl_state(0.0)
    return int(valid.sum()), float(rate[valid].sum())


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for scen, (comp, epoch_s, load, hier_json, cfg_name) in SCEN.items():
        d = pd.read_csv(RB / comp)
        hj = json.loads((RB / hier_json).read_text(encoding="utf-8"))
        st = hj.get("state_summary", {}) or {}
        n_areas = int(st.get("n_areas", 0))
        area_graph_nodes = int(st.get("area_graph_nodes", 0))
        n_sats = int(d["n_sats"].iloc[0])
        n_gs = int(d["active_gs"].iloc[0])
        n_active_isl, isl_cap_gbps = isl_capacity(cfg_name)
        area_size = n_sats / max(n_areas, 1)
        for proto in PROTOS:
            if proto == "hierls":
                fib_entries = 1.0                      # satellite: one parent entry (hub: n_areas entries)
                lsdb_records = area_size + n_areas     # area LSAs + area summaries
                flood = ((n_areas * area_size * area_size) + n_areas * n_areas) * LSA_B
                note = (f"satellite: 1 parent entry + {area_size:.0f}+{n_areas} records; "
                        f"hub: {n_areas} area-graph entries; area flooding")
            elif proto == "geogrid":
                fib_entries = 0.0
                lsdb_records = 0.0
                flood = 0.0
                note = "stateless (coordinates only); SP fallback would need the destination table"
            elif proto == "srv6":
                fib_entries = 0.0                      # segment list in the packet header
                lsdb_records = float(n_sats + n_gs)    # source still needs a topology view
                flood = (n_sats + n_gs) * (n_sats + n_gs - 1) * LSA_B
                note = "path carried as SID list in header (48+16h B); no destination FIB entries"
            else:
                fib_entries = float(n_gs)              # one next hop per active destination GS
                lsdb_records = float(n_sats + n_gs)    # global link-state database
                flood = (n_sats + n_gs) * (n_sats + n_gs - 1) * LSA_B
                note = "destination-based table (K entries) + global LSDB (N records)"
            state_bytes = fib_entries * FIB_B + lsdb_records * LSA_B
            per_s = flood / epoch_s
            pct_isl = 100.0 * per_s * 8.0 / (isl_cap_gbps * 1e9) if isl_cap_gbps > 0 else 0.0
            rows.append({
                "scenario": scen, "protocol": proto, "n_sats": n_sats, "n_gs": n_gs,
                "fib_entries_per_node": round(fib_entries, 2), "lsdb_records_per_node": round(lsdb_records, 1),
                "state_bytes_per_node": round(state_bytes, 1), "flood_bytes_per_epoch": round(flood, 0),
                "flood_bytes_per_s": round(per_s, 0), "isl_cap_gbps_total": round(isl_cap_gbps, 0),
                "flood_pct_of_isl_cap": round(pct_isl, 5), "note": note,
            })
    df = pd.DataFrame(rows)
    old = OUT / "cost_model.csv"
    if old.exists() and not (OUT / "cost_model_v1_legacy.csv").exists():
        (OUT / "cost_model_v1_legacy.csv").write_bytes(old.read_bytes())
    df.to_csv(old, index=False)
    (OUT / "cost_model.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    pv = df.pivot_table(index=["scenario", "protocol"], values=["state_bytes_per_node", "flood_pct_of_isl_cap"])
    print(pv.round(3).to_string())
    print(f"[cp v2] wrote {old} ({len(df)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
