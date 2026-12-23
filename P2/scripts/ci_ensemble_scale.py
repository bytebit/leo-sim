#!/usr/bin/env python3
"""Demand-perturbation ensemble CI for S3/S4/S5 (generalises scripts/ci_ensemble.py to larger scenarios).

`capacity_aware: true` makes the OD matrix deterministic (traffic seed has no effect), so the
meaningful ensemble perturbs the OD demand: each realisation multiplies the OD demands by
lognormal(0, sigma) and rescales to the original total.  Rows are appended to
results_beta/<scenario>_ci/ci_rows.jsonl (resume per rep); `--summarize` builds ci_summary.csv.

Usage:
  python3 scripts/ci_ensemble_scale.py --scenario s4 --protocols sp --rep 0
  python3 scripts/ci_ensemble_scale.py --scenario s4 --protocols sp --summarize
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation
from leo_p2.traffic import FlowSet, generate_flows

CFG = {"s1": "configs/s1_flow.yaml", "s3": "configs/s3_10k_flow.yaml", "s4": "configs/s4_50k_flow.yaml", "s5": "configs/s5_100k_flow.yaml"}
METRICS = ["delivery_ratio", "latency_ms_mean", "avg_hops", "max_util", "loss_prob_mean", "throughput_gbps_mean"]
T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262}


def out_dir(scen: str, load: float | None = None) -> Path:
    d = ROOT / "results_beta" / f"{scen}_ci"
    if load is not None:
        d = d / f"load{load:g}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def run_reps(scen: str, protos: list[str], reps: list[int], sigma: float, load: float | None = None) -> None:
    d = out_dir(scen, load)
    jl = d / "ci_rows.jsonl"
    have = {(r["rep"], r["protocol"]) for r in load_rows(jl)}
    cfg = load_p2_config(ROOT / CFG[scen])
    if load is not None:
        cfg.flow["load_fraction"] = float(load)
        cfg.raw.setdefault("traffic", {})["load_fraction"] = float(load)
    world = build_p2_world(cfg)
    fs0 = generate_flows(world, cfg.flow)
    total0 = float(fs0.od_table["demand_gbps"].sum())
    with open(jl, "a", encoding="utf-8") as fh:
        for rep in reps:
            todo = [p for p in protos if (rep, p) not in have]
            if not todo:
                print(f"[ci] skip {scen} rep={rep} (all present)", flush=True)
                continue
            rng = np.random.default_rng(7000 + rep)
            od = fs0.od_table.copy()
            noise = rng.lognormal(mean=0.0, sigma=sigma, size=len(od))
            dem = od["demand_gbps"].to_numpy(dtype=float) * noise
            dem *= total0 / dem.sum()
            od["demand_gbps"] = dem
            fs = FlowSet(flows=fs0.flows, od_table=od, active_gs_indices=fs0.active_gs_indices,
                         total_demand_gbps=float(dem.sum()), seed=fs0.seed, model=fs0.model,
                         load_fraction=fs0.load_fraction)
            for proto in todo:
                c = load_p2_config(ROOT / CFG[scen])
                if load is not None:
                    c.flow["load_fraction"] = float(load)
                    c.raw.setdefault("traffic", {})["load_fraction"] = float(load)
                s = run_flow_simulation(c, proto, world=world, flow_set=fs, verbose=False)["summary"]
                row = {"rep": rep, "protocol": proto, "load": load, **{k: s.get(k) for k in METRICS}}
                fh.write(json.dumps(row, default=float) + "\n")
                fh.flush()
                print(f"[ci] {scen} rep={rep} {proto}: deliv={s['delivery_ratio']:.4f} lat={s['latency_ms_mean']:.2f} "
                      f"max_util={s['max_util']:.3f} hops={s['avg_hops']:.2f}", flush=True)


def run_rep(scen: str, protos: list[str], rep: int, sigma: float, load: float | None = None) -> None:
    run_reps(scen, protos, [rep], sigma, load)


def summarize(scen: str, load: float | None = None) -> None:
    d = out_dir(scen, load)
    rows = load_rows(d / "ci_rows.jsonl")
    df = pd.DataFrame(rows)[["rep", "protocol"] + METRICS]
    df.to_csv(d / "ci_rows.csv", index=False)
    summ = []
    for proto in sorted(df.protocol.unique()):
        sel = df[df.protocol == proto]
        n = len(sel)
        row = {"protocol": proto, "n": n, "load": load}
        for m in METRICS:
            x = sel[m].astype(float)
            row[f"{m}_mean"] = round(float(x.mean()), 4)
            row[f"{m}_sd"] = round(float(x.std(ddof=1)), 4) if n > 1 else 0.0
            row[f"{m}_ci95_half"] = round(float(T975.get(n - 1, 1.96) * x.std(ddof=1) / np.sqrt(n)), 4) if n > 1 else 0.0
        summ.append(row)
    with open(d / "ci_summary.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summ[0].keys()))
        w.writeheader(); w.writerows(summ)
    (d / "ci_summary.json").write_text(json.dumps(summ, indent=2), encoding="utf-8")
    print(pd.DataFrame(summ)[["protocol", "n", "delivery_ratio_mean", "delivery_ratio_ci95_half",
                               "latency_ms_mean_mean", "latency_ms_mean_ci95_half",
                               "max_util_mean", "max_util_ci95_half"]].round(4).to_string(index=False))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ci_ensemble_scale.py")
    ap.add_argument("--scenario", required=True, choices=sorted(CFG))
    ap.add_argument("--protocols", default="sp")
    ap.add_argument("--rep", type=int, default=None)
    ap.add_argument("--rep-range", dest="rep_range", default=None, help="START,END (exclusive) in one process")
    ap.add_argument("--sigma", type=float, default=0.2)
    ap.add_argument("--load-fraction", dest="load_fraction", type=float, default=None)
    ap.add_argument("--summarize", action="store_true")
    a = ap.parse_args(argv)
    protos = [p.strip() for p in a.protocols.split(",") if p.strip()]
    if a.rep_range:
        a0, a1 = [int(x) for x in a.rep_range.split(",")]
        run_reps(a.scenario, protos, list(range(a0, a1)), a.sigma, a.load_fraction)
    elif a.rep is not None:
        run_rep(a.scenario, protos, a.rep, a.sigma, a.load_fraction)
    if a.summarize:
        summarize(a.scenario, a.load_fraction)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
