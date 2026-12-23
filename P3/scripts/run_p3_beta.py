#!/usr/bin/env python3
"""P3-beta experiments: CBR reference vs TCP-SACK / QUIC / MPQUIC on capacity-scaled S1 slices.

Everything is resumable per (slice, variant): each run writes results_beta/runs/<slice>__<variant>/
and is skipped on re-run.  With --budget-s the driver stops between runs (for short-lived shells).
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

from leo_p3.packet_engine import FlowSpec, PacketSliceSimulator
from leo_p3.slice_builder import (build_multipath_spec, link_specs_from_spec, load_spec,
                                  probe_epoch_min_residual, save_spec)
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator

BETA_DIR = P3_ROOT / "results_beta"
CAP_SCALE = 1e-3          # default capacity/background scale (keeps BDP at a few hundred packets)
PACKET_BYTES = 1200
BUFFER_MS = 10.0          # 10 ms of effective capacity (~0.1-0.4 BDP; fits the 10-packet initial window)

SLICES = {
    # cap_scale chosen per slice so that the scaled BDP is a few hundred packets and one run fits a 2-core VM
    "s1_maxdemand": {"strategy": "max_demand", "active_s": 1.5, "window_s": 3.0, "cap_scale": 1e-3},
    "s1_headroom": {"strategy": "max_headroom", "active_s": 3.0, "window_s": 5.0, "cap_scale": 5e-4},
}
VARIANTS = {
    "cbr_1.00": {"protocol": "cbr", "rate_factor": 1.0},
    "cbr_1.25": {"protocol": "cbr", "rate_factor": 1.25},
    "tcp": {"protocol": "tcp", "delayed_ack": True, "pacing": True},
    "tcp_nodelack": {"protocol": "tcp", "delayed_ack": False, "pacing": True},
    "quic": {"protocol": "quic", "pacing": True},
    "quic_nopacing": {"protocol": "quic", "pacing": False},
    "mpquic_rr": {"protocol": "mpquic", "scheduler": "round_robin", "pacing": True},
    "mpquic_minrtt": {"protocol": "mpquic", "scheduler": "min_rtt", "pacing": True},
    "mpquic_red": {"protocol": "mpquic", "scheduler": "redundant", "pacing": True},
}
ROW_COLUMNS = ["slice", "variant", "protocol", "scheduler", "n_paths", "offered_gbps", "unique_sent", "delivered",
               "delivery_ratio", "retransmission_ratio", "queue_drops", "goodput_gbps", "latency_ms_p50",
               "latency_ms_p95", "latency_ms_p99", "timeouts", "recoveries", "loss_events",
               "avg_cwnd_packets_sum", "max_cwnd_packets_sum", "sent_packets_total", "path_sent",
               "wall_time_s", "r_epoch_scaled_gbps", "active_s", "cap_scale"]


def _spec_path(tag: str) -> Path:
    return BETA_DIR / "slices" / f"{tag}.json"


def cmd_build(a) -> int:
    from leo_p2.config import build_p2_world, load_p2_config
    from leo_p2.flow_engine import run_flow_simulation

    BETA_DIR.joinpath("slices").mkdir(parents=True, exist_ok=True)
    cfg = load_p2_config(P3_ROOT.parent / "P2" / "configs" / "s1_flow.yaml")
    world = build_p2_world(cfg)
    t0 = time.perf_counter()
    res = run_flow_simulation(cfg, "sp", world=world, collect_epoch_loads=True, verbose=False)
    print(f"[build] P2 S1 SP trace in {time.perf_counter() - t0:.1f}s")
    for tag, info in SLICES.items():
        t1 = time.perf_counter()
        spec = build_multipath_spec(res, world, strategy=info["strategy"], buffer_ms=BUFFER_MS,
                                    protocol="sp", n_alt=1)
        spec["p2_config"] = "../P2/configs/s1_flow.yaml"
        save_spec(spec, _spec_path(tag))
        print(f"[build] {tag}: paths={spec['n_paths']} links={len(spec['links'])} "
              f"built in {time.perf_counter() - t1:.2f}s")
        for pi in spec["path_infos"]:
            print(f"         path{pi['path_id']}: hops={pi['hops']} prop={pi['prop_delay_ms']:.2f} ms "
                  f"min_residual_epoch0={pi['min_residual_epoch0_gbps']:.3f} Gbps "
                  f"min_residual_mean={pi['min_residual_mean_gbps']:.3f} Gbps")
    return 0


def _run_dir(tag: str, variant: str) -> Path:
    return BETA_DIR / "runs" / f"{tag}__{variant}"


def run_one(tag: str, variant: str) -> dict:
    spec = load_spec(_spec_path(tag))
    info = SLICES[tag]
    v = VARIANTS[variant]
    active = float(info["active_s"])
    window = float(info["window_s"])
    scale = float(info.get("cap_scale", CAP_SCALE))
    r_epoch = probe_epoch_min_residual(spec, 0.0)
    r_scaled = r_epoch * scale
    links = link_specs_from_spec(spec, cap_scale=scale)
    t0 = time.perf_counter()
    if v["protocol"] == "cbr":
        rate = float(v["rate_factor"]) * r_scaled
        flow = FlowSpec(flow_id=0, path=[int(e) for e in spec["path"]], rate_gbps=rate,
                        packet_bytes=PACKET_BYTES, start_s=0.0, end_s=active, protocol="cbr")
        summary = PacketSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {
            "slice": tag, "variant": variant, "protocol": "cbr", "scheduler": "", "n_paths": 1,
            "offered_gbps": f["offered_gbps"], "unique_sent": f["created"], "delivered": f["delivered"],
            "delivery_ratio": f["delivery_ratio"], "retransmission_ratio": 0.0,
            "queue_drops": f["dropped_queue"], "goodput_gbps": f["goodput_gbps"],
            "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
            "latency_ms_p99": f["latency_ms_p99"], "timeouts": 0, "recoveries": 0, "loss_events": 0,
            "avg_cwnd_packets_sum": None, "max_cwnd_packets_sum": None,
            "sent_packets_total": f["created"], "path_sent": [f["created"]],
            "wall_time_s": float(time.perf_counter() - t0),
            "r_epoch_scaled_gbps": r_scaled, "active_s": active, "cap_scale": scale,
        }
        extra = {"kind": "cbr"}
    else:
        proto = v["protocol"]
        if proto == "mpquic":
            paths = [[int(e) for e in p] for p in spec["paths"]]
            flow = TransportFlowSpec(flow_id=0, paths=paths, protocol="mpquic", start_s=0.0, end_s=active,
                                     packet_bytes=PACKET_BYTES, scheduler=v["scheduler"],
                                     pacing=bool(v.get("pacing", True)))
        else:
            flow = TransportFlowSpec(flow_id=0, paths=[[int(e) for e in spec["path"]]], protocol=proto,
                                     start_s=0.0, end_s=active, packet_bytes=PACKET_BYTES,
                                     delayed_ack=bool(v.get("delayed_ack", True)),
                                     pacing=bool(v.get("pacing", True)))
        summary = TransportSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {
            "slice": tag, "variant": variant, "protocol": proto, "scheduler": f["scheduler"],
            "n_paths": f["n_paths"], "offered_gbps": None, "unique_sent": f["unique_sent"],
            "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
            "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
            "goodput_gbps": f["goodput_gbps"], "latency_ms_p50": f["latency_ms_p50"],
            "latency_ms_p95": f["latency_ms_p95"], "latency_ms_p99": f["latency_ms_p99"],
            "timeouts": sum(p["timeouts"] for p in f["paths"]),
            "recoveries": sum(p["recoveries"] for p in f["paths"]),
            "loss_events": sum(p["loss_events"] for p in f["paths"]),
            "avg_cwnd_packets_sum": sum(p["avg_cwnd_packets"] for p in f["paths"]),
            "max_cwnd_packets_sum": sum(p["max_cwnd_packets"] for p in f["paths"]),
            "sent_packets_total": f["sent_packets_total"],
            "path_sent": [p["sent"] for p in f["paths"]],
            "wall_time_s": float(time.perf_counter() - t0),
            "r_epoch_scaled_gbps": r_scaled, "active_s": active, "cap_scale": scale,
        }
        extra = {"kind": "transport"}
    out = _run_dir(tag, variant)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "meta.json").write_text(json.dumps({"slice": tag, "variant": variant, "config": v, "slice_info": info,
                                               "cap_scale": scale, "r_epoch_scaled_gbps": r_scaled,
                                               "extra": extra}, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def _all_pairs():
    return [(tag, var) for tag in SLICES for var in VARIANTS]


def cmd_run(a) -> int:
    row = run_one(a.slice, a.variant)
    print(f"[run] {a.slice} / {a.variant}: goodput={row['goodput_gbps']:.3f} Gbps "
          f"delivery={row['delivery_ratio']:.4f} retrans={row['retransmission_ratio']:.4f} "
          f"p50={row['latency_ms_p50']:.2f} p95={row['latency_ms_p95']:.2f} ms "
          f"timeouts={row['timeouts']} recoveries={row['recoveries']} wall={row['wall_time_s']:.1f}s")
    return 0


def cmd_all(a) -> int:
    t0 = time.perf_counter()
    pairs = _all_pairs()
    todo = [(s, v) for s, v in pairs if not (_run_dir(s, v) / "row.json").exists()]
    print(f"[all] {len(pairs) - len(todo)}/{len(pairs)} runs already done; {len(todo)} pending", flush=True)
    for tag, var in todo:
        if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
            print(f"[all] budget reached after {time.perf_counter() - t0:.1f}s; re-run to continue", flush=True)
            return 3
        row = run_one(tag, var)
        print(f"[all] {tag} / {var}: goodput={row['goodput_gbps']:.3f} delivery={row['delivery_ratio']:.4f} "
              f"retrans={row['retransmission_ratio']:.4f} p95={row['latency_ms_p95']:.2f}ms "
              f"({row['wall_time_s']:.1f}s)", flush=True)
    remaining = [(s, v) for s, v in pairs if not (_run_dir(s, v) / "row.json").exists()]
    if remaining:
        print("[all] MORE", flush=True)
        return 3
    return cmd_aggregate(a)


def cmd_aggregate(a) -> int:
    rows = []
    for tag, var in _all_pairs():
        p = _run_dir(tag, var) / "row.json"
        if p.exists():
            rows.append(json.loads(p.read_text(encoding="utf-8")))
    out_csv = BETA_DIR / "beta_summary.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ROW_COLUMNS)
        w.writeheader()
        for r in rows:
            d = dict(r)
            d["path_sent"] = "/".join(str(x) for x in r["path_sent"])
            w.writerow({k: ("" if d.get(k) is None else d.get(k)) for k in ROW_COLUMNS})
    (BETA_DIR / "beta_summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'slice':<13}{'variant':<15}{'goodput':>8}{'deliv':>8}{'retr':>7}{'p50':>8}{'p95':>8}{'p99':>9}"
          f"{'t/o':>6}{'rec':>5}{'cwnd':>7}{'sent':>8}{'paths':>12}")
    for r in rows:
        cw = r["avg_cwnd_packets_sum"]
        print(f"{r['slice']:<13}{r['variant']:<15}{r['goodput_gbps']:8.3f}{r['delivery_ratio']:8.4f}"
              f"{r['retransmission_ratio']:7.4f}{r['latency_ms_p50']:8.2f}{r['latency_ms_p95']:8.2f}"
              f"{r['latency_ms_p99']:9.2f}{r['timeouts']:6d}{r['recoveries']:5d}"
              f"{(f'{cw:7.1f}' if cw is not None else '      -')}{r['sent_packets_total']:8d}"
              f"{str(r['path_sent']):>12}")
    print(f"[aggregate] wrote {out_csv} ({len(rows)} rows)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_beta.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(func=cmd_build)
    r = sub.add_parser("run"); r.add_argument("--slice", required=True, choices=list(SLICES))
    r.add_argument("--variant", required=True, choices=list(VARIANTS)); r.set_defaults(func=cmd_run)
    a = sub.add_parser("all"); a.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    a.set_defaults(func=cmd_all)
    g = sub.add_parser("aggregate"); g.set_defaults(func=cmd_aggregate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
