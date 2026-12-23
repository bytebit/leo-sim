#!/usr/bin/env python3
"""Failure experiments: hotspot ISL edges, whole-satellite failures, random control.

S1 (1,584 sats, 0.5 load) by default; `--scenario s4 --load-fraction 0.8` runs the same variants on
the 50k scenario (5 s queue step).  Variants (all failures active during [240, 360) s = two 60 s epochs):
  baseline   no failure
  hotspot5   top-5 undirected ISL edges by mean load (from an SP baseline with collect_epoch_loads)
  wholesat2  2 random satellites (`n_random_sats: 2`, seed 7)
  random20   20 random ISL edges (the original, statistically invisible control)

Protocols: sp, load_aware, cgr_lite.  Writes results_beta/failures/failure_summary.csv and
failure_epochs.csv (per-epoch loss/latency/max_util + failed_edges to show the transient).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation, _failure_schedule
from leo_p2.traffic import generate_flows

CFG = {"s1": "configs/s1_flow.yaml", "s4": "configs/s4_50k_flow.yaml"}
PROTOS = ["sp", "load_aware", "cgr_lite"]
T0, DUR = 240.0, 120.0


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="failure_experiments.py")
    ap.add_argument("--scenario", default="s1", choices=sorted(CFG))
    ap.add_argument("--load-fraction", type=float, default=None)
    ap.add_argument("--topk", type=int, default=5)
    ap.add_argument("--protocols", default=",".join(PROTOS))
    a = ap.parse_args(argv)
    protos = [x.strip() for x in a.protocols.split(",") if x.strip()]
    out = ROOT / "results_beta" / "failures"
    if a.scenario != "s1" or a.load_fraction is not None:
        tag = f"{a.scenario}" + (f"_load{a.load_fraction:g}" if a.load_fraction is not None else "")
        out = out / tag
    protos = protos
    OUT = out
    OUT.mkdir(parents=True, exist_ok=True)
    cfg = load_p2_config(ROOT / CFG[a.scenario])
    if a.load_fraction is not None:
        cfg.raw.setdefault("traffic", {})["load_fraction"] = float(a.load_fraction)
        cfg.flow["load_fraction"] = float(a.load_fraction)
    world = build_p2_world(cfg)
    fs = generate_flows(world, cfg.flow)
    base = run_flow_simulation(cfg, "sp", world=world, flow_set=fs, collect_epoch_loads=True, verbose=False)
    ep_s = float(cfg.flow.get("routing_epoch_s", 60.0))
    dur = float(cfg.flow.get("duration_s", 600.0))
    ep_t = np.arange(0.0, dur + 1e-9, ep_s)
    sel = [i for i, t in enumerate(ep_t[:-1]) if T0 - 1e-9 <= t < T0 + DUR - 1e-9]
    loads = np.mean(np.stack([base["epoch_loads"][i] for i in sel]), axis=0)
    n_isl_dir = int(world.edges.u.size * 2)
    und = np.maximum(loads[:n_isl_dir:2], loads[1:n_isl_dir:2])
    top5 = np.argsort(und)[-a.topk:][::-1].astype(int).tolist()
    print(f"[fail] top-{a.topk} ISL edges by mean load in the failure window (epochs {sel}): {top5} "
          f"(loads {[round(float(und[e]), 2) for e in top5]} Gbps)")

    K = a.topk
    variants = {
        "baseline": [],
        f"hotspot{K}": [{"name": f"hotspot{K}", "t_start_s": T0, "duration_s": DUR, "edge_indices": top5}],
        "wholesat2": [{"name": "wholesat2", "t_start_s": T0, "duration_s": DUR, "n_random_sats": 2, "seed": 7}],
        "random20": [{"name": "random20", "t_start_s": T0, "duration_s": DUR, "n_random_edges": 20, "seed": 7}],
    }
    summ, ep_rows = [], []
    for vname, fl in variants.items():
        for proto in protos:
            c = load_p2_config(ROOT / CFG[a.scenario])
            if a.load_fraction is not None:
                c.raw.setdefault("traffic", {})["load_fraction"] = float(a.load_fraction)
                c.flow["load_fraction"] = float(a.load_fraction)
            c.raw["failures"] = fl
            res = run_flow_simulation(c, proto, world=world, flow_set=fs, verbose=False)
            s, ep = res["summary"], res["epochs"]
            summ.append({
                "variant": vname, "protocol": proto, "delivery_ratio": s["delivery_ratio"],
                "latency_ms_mean": s["latency_ms_mean"], "avg_hops": s["avg_hops"], "max_util": s["max_util"],
                "loss_prob_mean": s["loss_prob_mean"], "throughput_gbps_mean": s["throughput_gbps_mean"],
                "compute_time_s": s["compute_time_s"],
            })
            for _, r in ep.iterrows():
                ep_rows.append({"variant": vname, "protocol": proto, "epoch": int(r["epoch"]), "t_s": r["t_s"],
                                "failed_edges": int(r["failed_edges"]), "active_isl_edges": int(r["active_isl_edges"]),
                                "loss_prob_epoch": r["loss_prob_epoch"], "avg_latency_ms_epoch": r["avg_latency_ms_epoch"],
                                "max_util_epoch": r["max_util_epoch"], "avg_hops_epoch": r["avg_hops"],
                                "bottleneck_kind": r["bottleneck_kind"]})
            print(f"[fail] {vname:<9} {proto:<10} deliv={s['delivery_ratio']:.4f} lat={s['latency_ms_mean']:.2f} "
                  f"max_util={s['max_util']:.3f}", flush=True)

    df = pd.DataFrame(summ)
    df.to_csv(OUT / "failure_summary.csv", index=False)
    (OUT / "failure_summary.json").write_text(json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(ep_rows).to_csv(OUT / "failure_epochs.csv", index=False)
    print(f"[fail] wrote {OUT / 'failure_summary.csv'} ({len(df)} rows)")
    # show the affected epochs
    e = pd.DataFrame(ep_rows)
    print(e[(e.protocol == "sp") & (e.variant != "baseline")][["variant", "epoch", "t_s", "failed_edges", "loss_prob_epoch"]].round(4).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
