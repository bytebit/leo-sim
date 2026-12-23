#!/usr/bin/env python3
"""Epoch sweep with repeats and full quality metrics (for the PC review's S5 concern).

Runs a scenario at routing epochs 15/30/60/120 s for the requested protocols and repeats, and records
compute_time_s (engine-reported), wall_time_s (perf_counter around the call), hops, latency, delivery
and max_util.  Resumable via a JSONL file; writes a CSV next to it.

Examples:
  python3 scripts/epoch_sweep_runs.py --scenario s1 --protocols sp --repeats 3
  python3 scripts/epoch_sweep_runs.py --scenario s6full --protocols sp --repeats 3
  python3 scripts/epoch_sweep_runs.py --scenario s3 --protocols sp,load_aware,srv6,hierls,geogrid,cgr_lite --load-fraction 0.8
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation
from leo_p2.traffic import generate_flows

CFG = {"s1": "configs/s1_flow.yaml", "s3": "configs/s3_10k_flow.yaml", "s6full": "configs/s6_full_tle_flow.yaml"}
DUR = {"s1": 600.0, "s3": 600.0, "s6full": 120.0}
COLS = ["scenario", "rep", "epoch_s", "protocol", "routing_epochs", "compute_time_s", "wall_time_s",
        "avg_hops", "latency_ms_mean", "delivery_ratio", "max_util", "fallback_fraction"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="epoch_sweep_runs.py")
    ap.add_argument("--scenario", required=True, choices=sorted(CFG))
    ap.add_argument("--protocols", default="sp")
    ap.add_argument("--epochs", default="15,30,60,120")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--load-fraction", type=float, default=None)
    ap.add_argument("--tag", default=None)
    a = ap.parse_args(argv)
    protos = [p.strip() for p in a.protocols.split(",") if p.strip()]
    epochs = [float(e) for e in a.epochs.split(",") if e.strip()]
    tag = a.tag or (a.scenario + (f"_load{a.load_fraction:g}" if a.load_fraction is not None else ""))
    out = ROOT / "results_beta" / "epoch_runs"
    out.mkdir(parents=True, exist_ok=True)
    jl = out / f"{tag}.jsonl"
    have = set()
    if jl.exists():
        for line in jl.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                have.add((r["rep"], r["epoch_s"], r["protocol"]))
    cfg0 = load_p2_config(ROOT / CFG[a.scenario])
    if a.load_fraction is not None:
        cfg0.flow["load_fraction"] = float(a.load_fraction)
        cfg0.raw.setdefault("traffic", {})["load_fraction"] = float(a.load_fraction)
    world = build_p2_world(cfg0)
    fs = generate_flows(world, cfg0.flow)
    with open(jl, "a", encoding="utf-8") as fh:
        for rep in range(a.repeats):
            for ep in epochs:
                for proto in protos:
                    if (rep, ep, proto) in have:
                        continue
                    c = load_p2_config(ROOT / CFG[a.scenario])
                    c.flow["routing_epoch_s"] = ep
                    c.flow["duration_s"] = DUR[a.scenario]
                    c.raw["routing_epoch_s"] = ep
                    c.raw["duration_s"] = DUR[a.scenario]
                    if a.load_fraction is not None:
                        c.flow["load_fraction"] = float(a.load_fraction)
                        c.raw.setdefault("traffic", {})["load_fraction"] = float(a.load_fraction)
                    t0 = time.perf_counter()
                    s = run_flow_simulation(c, proto, world=world, flow_set=fs, verbose=False)["summary"]
                    wall = time.perf_counter() - t0
                    row = {"scenario": a.scenario, "rep": rep, "epoch_s": ep, "protocol": proto,
                           "routing_epochs": s.get("routing_epochs"), "compute_time_s": s.get("compute_time_s"),
                           "wall_time_s": round(wall, 3), "avg_hops": s.get("avg_hops"),
                           "latency_ms_mean": s.get("latency_ms_mean"), "delivery_ratio": s.get("delivery_ratio"),
                           "max_util": s.get("max_util"), "fallback_fraction": s.get("fallback_fraction")}
                    fh.write(json.dumps(row, default=float) + "\n")
                    fh.flush()
                    print(f"[ep] {tag} rep={rep} ep={ep:g} {proto}: compute={s.get('compute_time_s'):.2f}s "
                          f"wall={wall:.2f}s lat={s.get('latency_ms_mean'):.2f} deliv={s.get('delivery_ratio'):.3f} "
                          f"util={s.get('max_util'):.3f}", flush=True)
    rows = [json.loads(l) for l in jl.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows.sort(key=lambda r: (r["rep"], r["epoch_s"], r["protocol"]))
    with open(out / f"{tag}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader(); w.writerows({k: r.get(k) for k in COLS} for r in rows)
    print(f"[ep] wrote {out / (tag + '.csv')} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
