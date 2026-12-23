#!/usr/bin/env python3
"""Random-failure ensemble on S1: distribution over seeds and an edge-count-matched control.

For each seed s (seeds 100+s) and variant:
  wholesat2    2 random satellites (n_random_sats=2) - their incident ISL edges fail
  matched_k    k random ISL edges, where k = number of distinct edges actually removed by wholesat2 for
               the same seed (edge-count-matched control)
  random20     20 random ISL edges (fixed-size control)
plus the deterministic hotspot5 (top-5 ISL edges by load in the failure window) and the baseline.
All failures are active during [240, 360) s; protocol SP (S1, load 0.5).  Rows are appended to
results_beta/failures/random_ensemble_s1.jsonl (resume per seed); --summarize writes the summary CSV.

Usage: python3 scripts/failure_random_ensemble.py --seed 0
       python3 scripts/failure_random_ensemble.py --seeds 0,5
       python3 scripts/failure_random_ensemble.py --summarize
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
from leo_p2.flow_engine import run_flow_simulation, _failure_schedule
from leo_p2.traffic import generate_flows

CFG = "configs/s1_flow.yaml"
OUT = ROOT / "results_beta" / "failures"
T0, DUR, PROTO = 240.0, 120.0, "sp"
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262,
        10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110,
        18: 2.101, 19: 2.093, 20: 2.086}


def _run(cfg0, world, fs, failures):
    c = load_p2_config(ROOT / CFG)
    c.raw["failures"] = failures
    s = run_flow_simulation(c, PROTO, world=world, flow_set=fs, verbose=False)["summary"]
    return {k: float(s[k]) for k in ("delivery_ratio", "latency_ms_mean", "avg_hops", "max_util")}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="failure_random_ensemble.py")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--seeds", default=None, help="START,END (exclusive)")
    ap.add_argument("--summarize", action="store_true")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    jl = OUT / "random_ensemble_s1.jsonl"
    rows = [json.loads(l) for l in jl.read_text(encoding="utf-8").splitlines() if l.strip()] if jl.exists() else []
    have = {(r["seed"], r["variant"]) for r in rows}
    seeds = []
    if a.seed is not None:
        seeds = [a.seed]
    elif a.seeds:
        s0, s1 = [int(x) for x in a.seeds.split(",")]
        seeds = list(range(s0, s1))
    if seeds:
        cfg0 = load_p2_config(ROOT / CFG)
        world = build_p2_world(cfg0)
        fs = generate_flows(world, cfg0.flow)
        E = int(world.edges.n_edges)
        base = _run(cfg0, world, fs, [])
        if (-1, "baseline") not in have:
            with open(jl, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"seed": -1, "variant": "baseline", "k_edges": 0, **base}) + "\n")
            rows.append({"seed": -1, "variant": "baseline", "k_edges": 0, **base})
        have.add((-1, "baseline"))
        # deterministic hotspot5 on the failure window (load from SP baseline)
        res = run_flow_simulation(cfg0, PROTO, world=world, flow_set=fs, collect_epoch_loads=True, verbose=False)
        ep_t = np.arange(0.0, float(cfg0.flow.get("duration_s", 600.0)) + 1e-9, float(cfg0.flow.get("routing_epoch_s", 60.0)))
        sel = [i for i, t in enumerate(ep_t[:-1]) if T0 - 1e-9 <= t < T0 + DUR - 1e-9]
        loads = np.mean(np.stack([res["epoch_loads"][i] for i in sel]), axis=0)
        n_isl_dir = int(world.edges.u.size * 2)
        und = np.maximum(loads[:n_isl_dir:2], loads[1:n_isl_dir:2])
        top5 = np.argsort(und)[-5:][::-1].astype(int).tolist()
        if (-1, "hotspot5") not in have:
            m = _run(cfg0, world, fs, [{"name": "hotspot5", "t_start_s": T0, "duration_s": DUR, "edge_indices": top5}])
            with open(jl, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"seed": -1, "variant": "hotspot5", "k_edges": 5, **m}) + "\n")
            rows.append({"seed": -1, "variant": "hotspot5", "k_edges": 5, **m})
        with open(jl, "a", encoding="utf-8") as fh:
            for si in seeds:
                sd = 100 + si
                ws_f = [{"name": "wholesat2", "t_start_s": T0, "duration_s": DUR, "n_random_sats": 2, "seed": sd}]
                sch = _failure_schedule(ws_f, E, int(cfg0.flow.get("seed", 20261221)), world)
                k = int(len(sch[0]["edges"]))
                for vname, fl, kk in [
                    ("wholesat2", ws_f, k),
                    ("matched_k", [{"name": "matched_k", "t_start_s": T0, "duration_s": DUR,
                                    "n_random_edges": max(k, 1), "seed": 1000 + si}], k),
                    ("random20", [{"name": "random20", "t_start_s": T0, "duration_s": DUR,
                                   "n_random_edges": 20, "seed": sd}], 20),
                ]:
                    if (sd, vname) in have:
                        continue
                    m = _run(cfg0, world, fs, fl)
                    row = {"seed": sd, "variant": vname, "k_edges": kk, **m}
                    fh.write(json.dumps(row) + "\n"); fh.flush()
                    rows.append(row)
                    print(f"[fens] seed={sd} {vname:<10} k={kk:<3} deliv={m['delivery_ratio']:.4f} "
                          f"lat={m['latency_ms_mean']:.3f} hops={m['avg_hops']:.3f} util={m['max_util']:.3f}", flush=True)
    # summarise
    rows = [json.loads(l) for l in jl.read_text(encoding="utf-8").splitlines() if l.strip()]
    with open(OUT / "random_ensemble_s1.csv", "w", newline="", encoding="utf-8") as fh:
        cols = ["seed", "variant", "k_edges", "delivery_ratio", "latency_ms_mean", "avg_hops", "max_util"]
        w = csv.DictWriter(fh, fieldnames=cols); w.writeheader(); w.writerows({k: r.get(k) for k in cols} for r in rows)
    base = next(r for r in rows if r["variant"] == "baseline")
    summ = []
    for v in sorted({r["variant"] for r in rows}):
        if v == "baseline":
            continue
        sel = [r for r in rows if r["variant"] == v]
        n = len(sel)
        d = {
            "variant": v, "n": n,
            "k_edges_mean": round(float(np.mean([r["k_edges"] for r in sel])), 2),
            "delivery_mean": round(float(np.mean([r["delivery_ratio"] for r in sel])), 5),
            "delivery_min": round(float(np.min([r["delivery_ratio"] for r in sel])), 5),
            "delivery_max": round(float(np.max([r["delivery_ratio"] for r in sel])), 5),
            "d_delivery_mean": round(float(np.mean([r["delivery_ratio"] - base["delivery_ratio"] for r in sel])), 5),
            "d_latency_mean": round(float(np.mean([r["latency_ms_mean"] - base["latency_ms_mean"] for r in sel])), 3),
            "d_hops_mean": round(float(np.mean([r["avg_hops"] - base["avg_hops"] for r in sel])), 4),
        }
        if n > 1:
            dl = [r["latency_ms_mean"] - base["latency_ms_mean"] for r in sel]
            dd = [r["delivery_ratio"] - base["delivery_ratio"] for r in sel]
            t = T975.get(n - 1, 1.96)
            d["d_latency_ci95"] = round(float(t * np.std(dl, ddof=1) / np.sqrt(n)), 3)
            d["d_delivery_ci95"] = round(float(t * np.std(dd, ddof=1) / np.sqrt(n)), 5)
        summ.append(d)
    (OUT / "random_ensemble_s1_summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
    with open(OUT / "random_ensemble_s1_summary.csv", "w", newline="", encoding="utf-8") as fh:
        keys = sorted({k for d in summ for k in d})
        w = csv.DictWriter(fh, fieldnames=keys); w.writeheader(); w.writerows(summ)
    for d in summ:
        print(d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
