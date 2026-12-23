#!/usr/bin/env python3
"""Resumable driver for the P3-alpha slice sweeps.

`sweep` runs each (mode, rate) task separately and records it in `<outdir>/sweep_tasks.jsonl`, so
the same command can be called repeatedly from short-lived shells with `--budget-s` until it
reports DONE.  With the default `--budget-s 0` it runs everything in one go and finalizes.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P3_ROOT))
sys.path.insert(0, str(P3_ROOT.parent / "P2"))

from leo_p3.packet_engine import sweep_rate
from leo_p3.slice_builder import (clean_link_specs, link_specs_from_spec, load_spec,
                                  make_probe_flow, probe_epoch_min_residual)

CSV_COLUMNS = ["offered_gbps", "rate_fraction", "delivery_ratio", "loss_ratio", "queue_drop_ratio",
               "goodput_gbps", "latency_ms_mean", "latency_ms_p50", "latency_ms_p95", "latency_ms_p99",
               "probe_epoch_min_residual_gbps", "clean_delivery_ratio", "clean_goodput_gbps",
               "clean_latency_ms_p95", "wall_time_s"]


def _load_state(path: Path) -> dict:
    latest = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                e = json.loads(line)
                latest[(e["mode"], e["idx"])] = e
    return latest


def cmd_sweep(a) -> int:
    spec = load_spec(a.slice)
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    fractions = [float(x) for x in a.fractions.split(",") if x.strip()]
    r_epoch = probe_epoch_min_residual(spec, a.probe_start)
    if r_epoch <= 0:
        raise SystemExit("probe-epoch min residual is 0 Gbps; choose another slice or probe-start")
    rates = [round(f * r_epoch, 6) for f in fractions]
    clean_fractions = None
    if a.clean_fractions:
        clean_fractions = [float(x) for x in a.clean_fractions.split(",") if x.strip()]
    tasks = [("bg", i) for i in range(len(fractions))]
    if a.clean_control:
        tasks += [("clean", i) for i, f in enumerate(fractions)
                  if clean_fractions is None or any(abs(f - cf) < 1e-9 for cf in clean_fractions)]

    state_path = outdir / "sweep_tasks.jsonl"
    state = _load_state(state_path)
    pending = [t for t in tasks if t not in state]
    print(f"[sweep] {len(tasks) - len(pending)}/{len(tasks)} tasks done; "
          f"probe_epoch_min_residual={r_epoch:.3f} Gbps; clean_control={a.clean_control}", flush=True)

    links_bg = link_specs_from_spec(spec)
    links_clean = clean_link_specs(spec)
    window = float(spec["window"]["duration_s"])
    t0 = time.perf_counter()
    with open(state_path, "a", encoding="utf-8") as fh:
        for mode, idx in pending:
            if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
                print(f"[sweep] budget reached after {time.perf_counter() - t0:.1f}s; re-run to continue", flush=True)
                return 3
            links = links_bg if mode == "bg" else links_clean
            tpl = make_probe_flow(spec, rate_gbps=rates[idx], packet_bytes=a.packet_bytes,
                                  start_s=a.probe_start, probe_duration_s=a.probe_duration)
            row = sweep_rate(links, tpl, [rates[idx]], window)[0]
            row.update({"mode": mode, "idx": idx, "rate_fraction": fractions[idx],
                        "probe_epoch_min_residual_gbps": r_epoch})
            fh.write(json.dumps({"mode": mode, "idx": idx, "rate": rates[idx],
                                 "fraction": fractions[idx], "row": row}) + "\n")
            fh.flush()
            print(f"[sweep] {mode:5s} {idx} rate={rates[idx]:8.3f} Gbps deliv={row['delivery_ratio']:.4f} "
                  f"p95={row['latency_ms_p95']:8.2f} ms  ({time.perf_counter() - t0:.1f}s)", flush=True)

    state = _load_state(state_path)
    if any(t not in state for t in tasks):
        print("[sweep] MORE", flush=True)
        return 3
    # ---------------------------------------------------------------- finalize
    rows = []
    clean_by_idx = {i: state[("clean", i)]["row"] for i in range(len(fractions)) if ("clean", i) in state}
    for i in range(len(fractions)):
        row = dict(state[("bg", i)]["row"])
        if i in clean_by_idx:
            c = clean_by_idx[i]
            row["clean_delivery_ratio"] = c["delivery_ratio"]
            row["clean_goodput_gbps"] = c["goodput_gbps"]
            row["clean_latency_ms_p95"] = c["latency_ms_p95"]
        rows.append(row)
    out = {
        "slice_id": f"{spec.get('scenario_id', 'p2')}-{spec['od']['src_k']}-{spec['od']['dst_k']}",
        "protocol": spec["protocol"], "od": spec["od"], "path_len_hops": spec["path_len_hops"],
        "path_prop_delay_ms": spec["path_prop_delay_ms"], "bottleneck": spec["bottleneck"],
        "probe": {"start_s": a.probe_start, "duration_s": a.probe_duration,
                  "packet_bytes": a.packet_bytes, "rates_gbps": rates, "fractions": fractions,
                  "probe_epoch_min_residual_gbps": r_epoch, "clean_control": bool(a.clean_control),
                  "clean_fractions": clean_fractions},
        "window_s": window,
        "rows": rows,
    }
    (outdir / "sweep_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(outdir / "sweep.csv", "w", newline="", encoding="utf-8") as fh:
        cols = CSV_COLUMNS + [k for k in rows[0].keys() if k not in CSV_COLUMNS]
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader(); w.writerows(rows)
    print(f"[sweep] DONE: wrote {outdir / 'sweep.csv'} and sweep_summary.json", flush=True)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_alpha.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sweep")
    s.add_argument("--slice", required=True)
    s.add_argument("--outdir", required=True)
    s.add_argument("--fractions", default="0.25,0.5,0.75,0.9,1.0,1.1,1.25,1.5")
    s.add_argument("--probe-start", dest="probe_start", type=float, default=0.0)
    s.add_argument("--probe-duration", dest="probe_duration", type=float, default=0.02)
    s.add_argument("--packet-bytes", dest="packet_bytes", type=int, default=1200)
    s.add_argument("--clean-control", dest="clean_control", action="store_true")
    s.add_argument("--clean-fractions", dest="clean_fractions", default="0.25,1.0,1.5")
    s.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    s.set_defaults(func=cmd_sweep)
    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
