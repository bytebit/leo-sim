#!/usr/bin/env python3
"""Congestion-aware multipath: load_aware_ecmp (LoadAware weight + slack ECMP) on S1/S4.

For each scenario and slack value (ms), run the `load_aware_ecmp` protocol (delay + LoadAware
congestion penalty of the previous epoch, equal split over next hops within slack_ms of the shortest)
and collect the same summary metrics as `comparison.csv`.  Baseline rows (sp, load_aware) are read from
the existing comparison files so the table can be compared directly.

Usage: python3 scripts/run_mlp_experiment.py --scenario s1 --slacks 2,5,10
       python3 scripts/run_mlp_experiment.py --scenario s4 --slacks 5
Outputs: results_beta/mlp/<scenario>_mlp_rows.csv / .json
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation

SCEN = {
    "s1": ("configs/s1_flow.yaml", "results_beta/s1_compare/comparison.csv"),
    "s4": ("configs/s4_50k_flow.yaml", "results_beta/s4_50k/comparison.csv"),
    "s5": ("configs/s5_100k_flow.yaml", "results_beta/s5_100k/comparison.csv"),
}
KEEP = ["protocol", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps", "avg_hops",
        "latency_ms_mean", "loss_prob_mean", "delivery_ratio", "max_util", "compute_time_s",
        "routing_epochs", "state_summary", "notes"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="run_mlp_experiment.py")
    ap.add_argument("--scenario", default="s1", choices=sorted(SCEN))
    ap.add_argument("--slacks", default="2,5,10")
    a = ap.parse_args(argv)
    cfg_path, base_csv = SCEN[a.scenario]
    out = ROOT / "results_beta" / "mlp"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    base = Path(ROOT / base_csv)
    if base.exists():
        with open(base, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if r["protocol"] in ("sp", "load_aware", "ecmp", "ecmp_hop"):
                    rows.append({k: r.get(k) for k in KEEP})

    world = None
    for slack in [float(x) for x in a.slacks.split(",") if x.strip()]:
        cfg = load_p2_config(ROOT / cfg_path)
        cfg.raw.setdefault("routing", {})["ecmp_slack_ms"] = slack
        if world is None:
            world = build_p2_world(cfg)
        res = run_flow_simulation(cfg, "load_aware_ecmp", world=world, verbose=False)
        s = res["summary"]
        row = {"protocol": f"load_aware_ecmp_s{slack:g}"}
        row.update({k: s.get(k) for k in KEEP if k != "protocol"})
        rows.append(row)
        print(f"[mlp] {a.scenario} slack={slack:g} hops={s['avg_hops']:.2f} lat={s['latency_ms_mean']:.2f} "
              f"deliv={s['delivery_ratio']:.3f} max_util={s['max_util']:.3f} t={s['compute_time_s']:.1f}s",
              flush=True)

    p_csv = out / f"{a.scenario}_mlp_rows.csv"
    with open(p_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=KEEP)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in KEEP})
    (out / f"{a.scenario}_mlp_rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=str),
                                                     encoding="utf-8")
    print(f"[mlp] wrote {p_csv} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
