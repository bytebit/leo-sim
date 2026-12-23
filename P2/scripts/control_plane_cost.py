#!/usr/bin/env python3
"""Control-plane cost model (analytical estimates) for the PC routing comparison.

This is NOT a control-plane simulator: we derive two state/signalling estimates per protocol from the
existing P2 results and the routing state reported in the summary files:

  * FIB entries (per window): for destination-based protocols (sp, srv6, load_aware, cgr_lite, ecmp)
    estimated as sum over ODs of the path hops (= upper bound on distinct (node, destination) entries:
    shared prefixes can only reduce it).  HierLS: n_sats local-tree parents + area_graph_nodes x n_areas
    area-level entries (from its state_summary).  GeoGrid: 0 (stateless greedy); its SP fallback, when
    taken, uses the destination-based table of the fallback share.
  * Flooding bytes per epoch: link-state protocols flood one 64-byte LSA per node to every node
    (n_sats^2 x 64 B); HierLS floods inside each area and exchanges area summaries
    (n_sats^2/n_areas + n_areas^2) x 64 B; GeoGrid floods nothing.
    (Per-second rate uses the routing epoch length; the share of nominal capacity uses
    total_demand_gbps / load_fraction as the capacity denominator.)

Convergence time is deliberately NOT reported: the model has no message-level timing and we only state
the path hop count as a lower-bound flood distance elsewhere in the manuscript.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RB = ROOT / "results_beta"
OUT = RB / "control_plane"
LSA_B = 64.0
SCEN = {
    "S1": ("s1_compare/comparison.csv", 60.0, 0.5, "s1_compare/hierls_summary.json"),
    "S4": ("s4_50k/comparison.csv", 120.0, 0.8, "s4_50k/hierls_summary.json"),
    "S5": ("s5_100k/comparison.csv", 120.0, 0.8, "s5_100k/hierls_summary.json"),
    "S6": ("s6_tle/comparison.csv", 60.0, 0.5, "s6_tle/hierls_summary.json"),
}
PROTOS = ["sp", "srv6", "load_aware", "hierls", "geogrid", "cgr_lite"]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for scen, (comp, epoch_s, load, hier_json) in SCEN.items():
        d = pd.read_csv(RB / comp)
        hj = json.loads((RB / hier_json).read_text(encoding="utf-8"))
        st = hj.get("state_summary", {})
        n_areas = int(st.get("n_areas", 0))
        area_graph_nodes = int(st.get("area_graph_nodes", 0))
        n_sats = int(d["n_sats"].iloc[0])
        for proto in PROTOS:
            r = d[d.protocol == proto].iloc[0]
            od = float(r["od_pairs"])
            hops = float(r["avg_hops"])
            demand = float(r["total_demand_gbps"])
            cap_gbps = demand / load if load else float("nan")
            if proto in ("sp", "srv6", "load_aware", "cgr_lite"):
                fib = hops * od
                flood = n_sats * n_sats * LSA_B
                note = "global link-state flooding (analytic)"
            elif proto == "hierls":
                fib = float(n_sats + area_graph_nodes * n_areas)
                flood = ((n_sats * n_sats / max(n_areas, 1)) + n_areas * n_areas) * LSA_B
                note = f"area flooding + area summaries ({n_areas} areas, {area_graph_nodes} area-graph nodes)"
            else:  # geogrid
                fb = float(r.get("fallback_fraction", 0.0) or 0.0)
                fib = fb * hops * od
                flood = 0.0
                note = f"stateless greedy; SP fallback for {fb:.1%} of demand uses the SP-like table"
            per_s = flood / epoch_s
            cap_Bps = cap_gbps * 1e9 / 8.0
            rows.append({
                "scenario": scen, "protocol": proto, "n_sats": n_sats, "od_pairs": int(od),
                "epoch_s": epoch_s, "fib_entries": round(fib, 0), "fib_per_node": round(fib / n_sats, 2),
                "flood_bytes_per_epoch": round(flood, 0), "flood_bytes_per_s": round(per_s, 0),
                "capacity_gbps": round(cap_gbps, 1),
                "flood_pct_of_capacity": round(100.0 * per_s / cap_Bps, 5) if cap_Bps > 0 else 0.0,
                "note": note,
            })
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "cost_model.csv", index=False)
    (OUT / "cost_model.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    pv = df.pivot_table(index=["scenario", "protocol"], values=["fib_per_node", "flood_bytes_per_s", "flood_pct_of_capacity"])
    print(pv.round(3).to_string())
    print(f"[cp] wrote {OUT / 'cost_model.csv'} ({len(df)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
