#!/usr/bin/env python3
"""P3-gamma experiments: link-outage / DTN store-and-forward and multi-flow fairness.

Outage experiment (slice s1_maxdemand, cap_scale 1e-3): the egress GS feeder link of path 0 is
switched off (LinkSpec.outages -> residual 0) for [0.5, 0.5+gap] s.  TCP-SACK and QUIC use the
default 10 ms buffer; the DTN abstraction (protocol="dtn": no ACK, no congestion window, no
retransmission, per-link custody buffer) gets a 1000 ms custody buffer; CBR at 1.0x residual is the
fixed-rate reference.  Gap durations: 0 (control), 0.25 s, 0.5 s.

Fairness experiment (no outage): two flows share path 0 (or the two-path set for MPQUIC):
2xTCP, 2xQUIC, TCP+QUIC, 2xMPQUIC(round_robin).  Reports per-flow goodput and Jain's index.

All runs are resumable; --budget-s stops between runs.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import replace
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P3_ROOT))
sys.path.insert(0, str(P3_ROOT.parent / "P2"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from leo_p3.packet_engine import FlowSpec, PacketSliceSimulator
from leo_p3.slice_builder import link_specs_from_spec, load_spec, probe_epoch_min_residual
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator
from run_p3_beta import SLICES, _spec_path

GAMMA_DIR = P3_ROOT / "results_gamma"
PACKET_BYTES = 1200

OUTAGE = {"slice": "s1_maxdemand", "active_s": 2.0, "window_s": 4.0, "gap_start_s": 0.5,
          "gap_durations": [0.25, 0.5], "custody_buffer_ms": 1000.0}
OUTAGE_PROTOS = ("tcp", "quic", "dtn", "cbr")

FAIR = {"slice": "s1_maxdemand", "active_s": 1.5, "window_s": 3.0,
        "variants": {"2tcp": ["tcp", "tcp"], "2quic": ["quic", "quic"],
                     "tcp_quic": ["tcp", "quic"], "2mpquic_rr": ["mpquic", "mpquic"]}}

OUTAGE_COLUMNS = ["experiment", "variant", "protocol", "gap_s", "gap_start_s", "buffer_ms", "offered_rate_gbps",
                  "unique_sent", "delivered", "delivery_ratio", "retransmission_ratio", "queue_drops",
                  "goodput_gbps", "latency_ms_p50", "latency_ms_p95", "latency_ms_p99", "timeouts", "recoveries",
                  "sent_packets_total", "wall_time_s"]
FAIR_COLUMNS = ["experiment", "variant", "flows", "n_flows", "flow_goodputs_gbps", "jain",
                "total_goodput_gbps", "flow_delivery_ratios", "flow_retransmission_ratios",
                "total_timeouts", "total_recoveries", "latency_ms_p95_max", "wall_time_s"]


def _gap_label(gap: float) -> str:
    return "nogap" if gap <= 0 else f"gap{gap:g}"


def _outage_variants():
    return [f"{p}_{_gap_label(g)}" for p in OUTAGE_PROTOS for g in [0.0] + list(OUTAGE["gap_durations"])]


def _fair_variants():
    return list(FAIR["variants"])


def _with_outage(links, link_ids, gap_s: float, gap_start_s: float, buffer_ms: float | None = None):
    out = []
    for ls in links:
        kw = {}
        if gap_s > 0 and ls.link_id in link_ids:
            kw["outages"] = [(gap_start_s, gap_start_s + gap_s)]
        if buffer_ms is not None:
            cap_mean = sum(ls.cap_series) / max(1, len(ls.cap_series))
            kw["buffer_bytes"] = max(1, int(round(buffer_ms * 1e-3 * cap_mean * 1e9 / 8.0)))
        out.append(replace(ls, **kw) if kw else ls)
    return out


def _row_cbr(summary: dict, wall: float, var: str, gap: float, buffer_ms: float, spec) -> dict:
    f = summary["flows"][0]
    return {"experiment": "outage", "variant": var, "protocol": "cbr", "gap_s": gap,
            "gap_start_s": OUTAGE["gap_start_s"], "buffer_ms": buffer_ms, "offered_rate_gbps": f["offered_gbps"],
            "unique_sent": f["created"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
            "retransmission_ratio": 0.0, "queue_drops": f["dropped_queue"], "goodput_gbps": f["goodput_gbps"],
            "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
            "latency_ms_p99": f["latency_ms_p99"], "timeouts": 0, "recoveries": 0,
            "sent_packets_total": f["created"], "wall_time_s": wall}


def _row_transport(summary: dict, wall: float, var: str, gap: float, buffer_ms: float, offered) -> dict:
    f = summary["flows"][0]
    return {"experiment": "outage", "variant": var, "protocol": f["protocol"], "gap_s": gap,
            "gap_start_s": OUTAGE["gap_start_s"], "buffer_ms": buffer_ms, "offered_rate_gbps": offered,
            "unique_sent": f["unique_sent"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
            "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
            "goodput_gbps": f["goodput_gbps"], "latency_ms_p50": f["latency_ms_p50"],
            "latency_ms_p95": f["latency_ms_p95"], "latency_ms_p99": f["latency_ms_p99"],
            "timeouts": sum(p["timeouts"] for p in f["paths"]),
            "recoveries": sum(p["recoveries"] for p in f["paths"]),
            "sent_packets_total": f["sent_packets_total"], "wall_time_s": wall}


def run_outage(variant: str) -> dict:
    proto, gap_label = variant.split("_", 1)
    gap = 0.0 if gap_label == "nogap" else float(gap_label[3:])
    spec = load_spec(_spec_path(OUTAGE["slice"]))
    scale = float(SLICES[OUTAGE["slice"]]["cap_scale"])
    r_scaled = probe_epoch_min_residual(spec, 0.0) * scale
    path = [int(e) for e in spec["path"]]
    links = link_specs_from_spec(spec, cap_scale=scale)
    buffer_ms = OUTAGE["custody_buffer_ms"] if proto == "dtn" else float(spec.get("buffer_ms", 10.0))
    links = _with_outage(links, {path[-1]}, gap, OUTAGE["gap_start_s"],
                         buffer_ms=OUTAGE["custody_buffer_ms"] if proto == "dtn" else None)
    active, window = float(OUTAGE["active_s"]), float(OUTAGE["window_s"])
    t0 = time.perf_counter()
    if proto == "cbr":
        flow = FlowSpec(flow_id=0, path=path, rate_gbps=r_scaled, packet_bytes=PACKET_BYTES,
                        start_s=0.0, end_s=active, protocol="cbr")
        summary = PacketSliceSimulator(links, [flow], window).run()
        row = _row_cbr(summary, time.perf_counter() - t0, variant, gap, buffer_ms, spec)
    else:
        if proto == "dtn":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="dtn", start_s=0.0, end_s=active,
                                     packet_bytes=PACKET_BYTES, app_rate_gbps=r_scaled)
        else:
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol=proto, start_s=0.0, end_s=active,
                                     packet_bytes=PACKET_BYTES, pacing=True)
        summary = TransportSliceSimulator(links, [flow], window).run()
        row = _row_transport(summary, time.perf_counter() - t0, variant, gap, buffer_ms, r_scaled)
    out = GAMMA_DIR / "outage"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{variant}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"{variant}.row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def run_fairness(variant: str) -> dict:
    protos = FAIR["variants"][variant]
    spec = load_spec(_spec_path(FAIR["slice"]))
    scale = float(SLICES[FAIR["slice"]]["cap_scale"])
    links = link_specs_from_spec(spec, cap_scale=scale)
    active, window = float(FAIR["active_s"]), float(FAIR["window_s"])
    flows = []
    for i, proto in enumerate(protos):
        if proto == "mpquic":
            flows.append(TransportFlowSpec(flow_id=i, paths=[[int(e) for e in p] for p in spec["paths"]],
                                           protocol="mpquic", start_s=0.0, end_s=active,
                                           packet_bytes=PACKET_BYTES, scheduler="round_robin", pacing=True))
        else:
            flows.append(TransportFlowSpec(flow_id=i, paths=[[int(e) for e in spec["path"]]], protocol=proto,
                                           start_s=0.0, end_s=active, packet_bytes=PACKET_BYTES, pacing=True))
    t0 = time.perf_counter()
    summary = TransportSliceSimulator(links, flows, window).run()
    wall = time.perf_counter() - t0
    fl = summary["flows"]
    goodputs = [f["goodput_gbps"] for f in fl]
    s1 = sum(goodputs)
    s2 = sum(x * x for x in goodputs)
    jain = (s1 * s1) / (len(goodputs) * s2) if s2 > 0 else 0.0
    n_tx = sum(f["sent_packets_total"] for f in fl)
    n_ret = sum(f["retransmissions"] for f in fl)
    row = {"experiment": "fairness", "variant": variant, "flows": "+".join(protos), "n_flows": len(fl),
           "flow_goodputs_gbps": goodputs, "jain": jain, "total_goodput_gbps": s1,
           "flow_delivery_ratios": [f["delivery_ratio"] for f in fl],
           "flow_retransmission_ratios": [f["retransmission_ratio"] for f in fl],
           "total_timeouts": sum(p["timeouts"] for f in fl for p in f["paths"]),
           "total_recoveries": sum(p["recoveries"] for f in fl for p in f["paths"]),
           "latency_ms_p95_max": max(f["latency_ms_p95"] for f in fl), "wall_time_s": wall}
    out = GAMMA_DIR / "fairness"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{variant}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"{variant}.row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def _all_pairs():
    return ([("outage", v) for v in _outage_variants()] + [("fairness", v) for v in _fair_variants()])


def _done(kind: str, variant: str) -> Path:
    return GAMMA_DIR / kind / f"{variant}.row.json"


def cmd_run(a) -> int:
    if a.experiment == "outage":
        row = run_outage(a.variant)
        print(f"[outage] {a.variant:<14} goodput={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
              f"retr={row['retransmission_ratio']:.4f} p95={row['latency_ms_p95']:.1f}ms t/o={row['timeouts']} "
              f"rec={row['recoveries']} wall={row['wall_time_s']:.1f}s")
    else:
        row = run_fairness(a.variant)
        print(f"[fairness] {a.variant:<10} total={row['total_goodput_gbps']:.4f} jain={row['jain']:.3f} "
              f"per-flow={[round(x, 4) for x in row['flow_goodputs_gbps']]} wall={row['wall_time_s']:.1f}s")
    return 0


def cmd_all(a) -> int:
    t0 = time.perf_counter()
    pairs = _all_pairs()
    todo = [(k, v) for k, v in pairs if not _done(k, v).exists()]
    print(f"[all] {len(pairs) - len(todo)}/{len(pairs)} runs already done; {len(todo)} pending", flush=True)
    for kind, variant in todo:
        if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
            print(f"[all] budget reached after {time.perf_counter() - t0:.1f}s; re-run to continue", flush=True)
            return 3
        if kind == "outage":
            row = run_outage(variant)
            print(f"[all] outage {variant:<14} gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
                  f"p95={row['latency_ms_p95']:.1f} t/o={row['timeouts']} ({row['wall_time_s']:.1f}s)", flush=True)
        else:
            row = run_fairness(variant)
            print(f"[all] fairness {variant:<10} total={row['total_goodput_gbps']:.4f} jain={row['jain']:.3f} "
                  f"({row['wall_time_s']:.1f}s)", flush=True)
    if any(not _done(k, v).exists() for k, v in pairs):
        print("[all] MORE", flush=True)
        return 3
    return cmd_aggregate(a)


def cmd_aggregate(a) -> int:
    orows = [json.loads(_done("outage", v).read_text()) for v in _outage_variants() if _done("outage", v).exists()]
    frows = [json.loads(_done("fairness", v).read_text()) for v in _fair_variants() if _done("fairness", v).exists()]
    for name, rows, cols in (("gamma_outage", orows, OUTAGE_COLUMNS), ("gamma_fairness", frows, FAIR_COLUMNS)):
        with open(GAMMA_DIR / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: (json.dumps(r[k]) if isinstance(r.get(k), list) else r.get(k)) for k in cols})
        (GAMMA_DIR / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'variant':<14}{'proto':<6}{'gap':>5}{'gp':>8}{'deliv':>8}{'retr':>7}{'p50':>8}{'p95':>8}{'drops':>7}{'t/o':>5}{'rec':>5}")
    for r in orows:
        print(f"{r['variant']:<14}{r['protocol']:<6}{r['gap_s']:5.2f}{r['goodput_gbps']:8.4f}{r['delivery_ratio']:8.4f}"
              f"{r['retransmission_ratio']:7.4f}{r['latency_ms_p50']:8.1f}{r['latency_ms_p95']:8.1f}"
              f"{r['queue_drops']:7d}{r['timeouts']:5d}{r['recoveries']:5d}")
    print(f"{'fairness':<12}{'flows':<12}{'total':>8}{'jain':>7}{'per-flow goodput':>28}{'p95max':>8}{'t/o':>5}")
    for r in frows:
        print(f"{r['variant']:<12}{r['flows']:<12}{r['total_goodput_gbps']:8.4f}{r['jain']:7.3f}"
              f"{str([round(x, 4) for x in r['flow_goodputs_gbps']]):>28}{r['latency_ms_p95_max']:8.1f}{r['total_timeouts']:5d}")
    print(f"[aggregate] wrote {GAMMA_DIR / 'gamma_outage.csv'} ({len(orows)} rows), "
          f"{GAMMA_DIR / 'gamma_fairness.csv'} ({len(frows)} rows)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_gamma.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--experiment", required=True, choices=["outage", "fairness"])
    r.add_argument("--variant", required=True)
    r.set_defaults(func=cmd_run)
    a = sub.add_parser("all")
    a.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    a.set_defaults(func=cmd_all)
    sub.add_parser("aggregate").set_defaults(func=cmd_aggregate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
