#!/usr/bin/env python3
"""Delay-ECMP tie statistics across routing epochs and scenarios (for the ECMP claim).

For each selected epoch we build the epoch graph, run one reverse Dijkstra per destination ground station
on the propagation-delay weight, and for every OD count the next hops at the source that satisfy
dist[v] + w(e) <= dist[u] + tol (tol = 1e-6 ms; delay weight in ms from float64 geometry).  Reported:
ODs with >1 equal-cost next hop (at the source), their fraction, the maximum multiplicity, and the
smallest positive gap (second-best minus best next-hop cost) over the ODs of that epoch.

Usage: python3 scripts/ecmp_tie_stats.py --scenario s1 --epochs 10
       python3 scripts/ecmp_tie_stats.py --scenario s3 --epochs 20 --stride 4
Output: results_beta/ecmp_ties/<scenario>_ties.csv (+ .json)
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.graph import build_epoch_graph
from leo_p2.routing import _reverse_adj, dijkstra
from leo_p2.traffic import generate_flows

CFG = {"s1": "configs/s1_flow.yaml", "s3": "configs/s3_10k_flow.yaml", "s4": "configs/s4_50k_flow.yaml", "s5": "configs/s5_100k_flow.yaml", "s6": "configs/s6_tle_flow.yaml"}
TOL = 1e-6


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ecmp_tie_stats.py")
    ap.add_argument("--scenario", default="s1", choices=sorted(CFG))
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--stride", type=int, default=1)
    ap.add_argument("--step-s", type=float, default=None)
    a = ap.parse_args(argv)
    cfg = load_p2_config(ROOT / CFG[a.scenario])
    world = build_p2_world(cfg)
    fs = generate_flows(world, cfg.flow)
    step = a.step_s or float(cfg.flow.get("routing_epoch_s", 60.0))
    times = [i * step for i in range(0, a.epochs, a.stride)]
    rows = []
    for t in times:
        g = build_epoch_graph(world, fs.active_gs_indices, float(t))
        w = g.active_weights()
        rev = _reverse_adj(g)
        n = g.n_nodes
        aligned = sum(1 for e in range(g.n_dir) if g.active_dir[e] and abs(w[e] - g.delay_ms[e]) > 1e-9)
        ks = sorted({int(r.src_k) for r in fs.od_table.itertuples()})
        kd = sorted({int(r.dst_k) for r in fs.od_table.itertuples()})
        multi = 0
        max_mult = 1
        min_gap = float("inf")
        n_od = 0
        for dk in kd:
            dist, _, _ = dijkstra(rev, w, g.gs_node(dk), n)
            for sk in ks:
                if sk == dk:
                    continue
                u = g.gs_node(sk)
                if not np.isfinite(dist[u]):
                    continue
                costs = sorted(dist[v] + w[eid] for (v, eid) in g.adj[u] if g.active_dir[eid])
                n_od += 1
                best = dist[u]
                ties = [c for c in costs if c <= best + TOL]
                if len(ties) > 1:
                    multi += 1
                    max_mult = max(max_mult, len(ties))
                if len(costs) > 1:
                    gap = costs[1] - costs[0]
                    if gap > TOL:
                        min_gap = min(min_gap, float(gap))
        rows.append({"scenario": a.scenario, "t_s": float(t), "n_od": n_od,
                     "ods_multiple_next_hops": multi, "frac": round(multi / max(n_od, 1), 4),
                     "max_next_hops": max_mult,
                     "min_positive_gap_ms": (None if not np.isfinite(min_gap) else round(min_gap, 6)),
                     "aligned_nonzero_weights": aligned})
        print(f"[ties] {a.scenario} t={t:.0f}s od={n_od} multi={multi} max={max_mult} "
              f"min_gap={rows[-1]['min_positive_gap_ms']} ms", flush=True)
    out = ROOT / "results_beta" / "ecmp_ties"
    out.mkdir(parents=True, exist_ok=True)
    if rows:
        with open(out / f"{a.scenario}_ties.csv", "w", newline="", encoding="utf-8") as fh:
            w_ = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w_.writeheader(); w_.writerows(rows)
        (out / f"{a.scenario}_ties.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
        print(f"[ties] wrote {out / f'{a.scenario}_ties.csv'} ({len(rows)} epochs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
