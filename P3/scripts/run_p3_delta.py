#!/usr/bin/env python3
"""P3-delta experiments: outage phase sweep, DTN rate/buffer controls, periodic outages, IW-32 controls.

All runs use the s1_maxdemand slice (cap_scale 1e-3, active 2.0 s, window 4.0 s, path0 egress GS link
switched off for the listed outage windows).  Single deterministic runs; resumable per variant.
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

DELTA_DIR = P3_ROOT / "results_delta"
PACKET_BYTES = 1200
BASE = {"slice": "s1_maxdemand", "active_s": 2.0, "window_s": 4.0}
CUSTODY_MS = 1000.0
GAP_SINGLE = 0.25
START_SWEEP = [0.3, 0.7, 1.1]
PERIODIC = {"period_s": 0.6, "duty_s": 0.25, "first_start_s": 0.3}

COLUMNS = ["experiment", "variant", "protocol", "gaps", "buffer_ms", "offered_rate_gbps", "init_cwnd_packets",
           "unique_sent", "delivered", "delivery_ratio", "retransmission_ratio", "queue_drops", "goodput_gbps",
           "latency_ms_p50", "latency_ms_p95", "latency_ms_p99", "latency_ms_max", "timeouts", "recoveries",
           "sent_packets_total", "wall_time_s"]


def _periodic_windows() -> list[tuple[float, float]]:
    out = []
    t = PERIODIC["first_start_s"]
    while t + PERIODIC["duty_s"] <= BASE["active_s"] + 1e-9:
        out.append((round(t, 6), round(t + PERIODIC["duty_s"], 6)))
        t += PERIODIC["period_s"]
    return out


def _cases():
    """(experiment, variant, protocol, gaps, buffer_ms, rate_factor, init_cwnd, pacing)"""
    cases = []
    # A. outage start sweep (fixed 0.25 s gap, single window)
    for proto in ("tcp", "quic", "dtn"):
        for st in START_SWEEP:
            cases.append(("start_sweep", f"{proto}_s{st:g}", proto, [(st, st + GAP_SINGLE)], None, 1.0, 10, True))
    # B. DTN controls: source rate 0.8x bottleneck (drain tail) and tiny custody buffer (drops)
    cases.append(("dtn_controls", "dtn_src0.8_nogap", "dtn", [], None, 0.8, 10, True))
    cases.append(("dtn_controls", "dtn_src0.8_gap0.5", "dtn", [(0.5, 1.0)], None, 0.8, 10, True))
    cases.append(("dtn_controls", "dtn_tinybuf_gap0.25", "dtn", [(0.5, 0.75)], 10.0, 1.0, 10, True))
    cases.append(("dtn_controls", "dtn_tinybuf_gap0.5", "dtn", [(0.5, 1.0)], 10.0, 1.0, 10, True))
    # C. periodic outages (period 0.6 s, off 0.25 s, first at 0.3 s) -> [0.3,0.55],[0.9,1.15],[1.5,1.75]
    for proto in ("tcp", "quic", "dtn", "cbr"):
        cases.append(("periodic", f"{proto}_periodic", proto, _periodic_windows(), None, 1.0, 10, True))
    # D. IW-32 controls (no outage) for the slow-start overshoot
    cases.append(("iw", "tcp_iw32", "tcp", [], None, 1.0, 32, True))
    cases.append(("iw", "quic_iw32", "quic", [], None, 1.0, 32, True))
    return cases


def _gaps_label(gaps) -> str:
    return ";".join(f"{a:g}-{b:g}" for a, b in gaps) if gaps else "none"


def _apply(links, link_id: int, gaps, buffer_ms: float | None):
    out = []
    for ls in links:
        kw = {}
        if gaps and ls.link_id == link_id:
            kw["outages"] = [(float(a), float(b)) for a, b in gaps]
        if buffer_ms is not None:
            cap_mean = sum(ls.cap_series) / max(1, len(ls.cap_series))
            kw["buffer_bytes"] = max(1, int(round(buffer_ms * 1e-3 * cap_mean * 1e9 / 8.0)))
        out.append(replace(ls, **kw) if kw else ls)
    return out


def run_case(case, save: bool = True) -> dict:
    exp, variant, proto, gaps, buffer_ms, rate_factor, iw, pacing = case
    spec = load_spec(_spec_path(BASE["slice"]))
    scale = float(SLICES[BASE["slice"]]["cap_scale"])
    r_scaled = probe_epoch_min_residual(spec, 0.0) * scale
    path = [int(e) for e in spec["path"]]
    links = link_specs_from_spec(spec, cap_scale=scale)
    if proto == "dtn":
        buffer_ms = CUSTODY_MS if buffer_ms is None else buffer_ms
    links = _apply(links, path[-1], gaps, buffer_ms)
    active, window = float(BASE["active_s"]), float(BASE["window_s"])
    t0 = time.perf_counter()
    if proto == "cbr":
        flow = FlowSpec(flow_id=0, path=path, rate_gbps=rate_factor * r_scaled, packet_bytes=PACKET_BYTES,
                        start_s=0.0, end_s=active, protocol="cbr")
        summary = PacketSliceSimulator(links, [flow], window).run()
        wall = time.perf_counter() - t0
        f = summary["flows"][0]
        row = {"experiment": exp, "variant": variant, "protocol": "cbr", "gaps": _gaps_label(gaps),
               "buffer_ms": float(buffer_ms) if buffer_ms is not None else float(spec.get("buffer_ms", 10.0)),
               "offered_rate_gbps": f["offered_gbps"], "init_cwnd_packets": None,
               "unique_sent": f["created"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": 0.0, "queue_drops": f["dropped_queue"], "goodput_gbps": f["goodput_gbps"],
               "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
               "latency_ms_p99": f["latency_ms_p99"], "latency_ms_max": f["latency_ms_max"],
               "timeouts": 0, "recoveries": 0, "sent_packets_total": f["created"], "wall_time_s": wall}
    else:
        if proto == "dtn":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="dtn", start_s=0.0, end_s=active,
                                     packet_bytes=PACKET_BYTES, app_rate_gbps=rate_factor * r_scaled)
        else:
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol=proto, start_s=0.0, end_s=active,
                                     packet_bytes=PACKET_BYTES, init_cwnd_packets=int(iw), pacing=bool(pacing))
        summary = TransportSliceSimulator(links, [flow], window).run()
        wall = time.perf_counter() - t0
        f = summary["flows"][0]
        row = {"experiment": exp, "variant": variant, "protocol": proto, "gaps": _gaps_label(gaps),
               "buffer_ms": float(buffer_ms) if buffer_ms is not None else float(spec.get("buffer_ms", 10.0)),
               "offered_rate_gbps": rate_factor * r_scaled if proto == "dtn" else None,
               "init_cwnd_packets": int(iw),
               "unique_sent": f["unique_sent"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
               "goodput_gbps": f["goodput_gbps"], "latency_ms_p50": f["latency_ms_p50"],
               "latency_ms_p95": f["latency_ms_p95"], "latency_ms_p99": f["latency_ms_p99"],
               "latency_ms_max": f["latency_ms_max"],
               "timeouts": sum(p["timeouts"] for p in f["paths"]),
               "recoveries": sum(p["recoveries"] for p in f["paths"]),
               "sent_packets_total": f["sent_packets_total"], "wall_time_s": wall}
    if save:
        out = DELTA_DIR / "runs"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{variant}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (out / f"{variant}.row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def _done(variant: str) -> Path:
    return DELTA_DIR / "runs" / f"{variant}.row.json"


def cmd_all(a) -> int:
    t0 = time.perf_counter()
    cases = _cases()
    todo = [c for c in cases if not _done(c[1]).exists()]
    print(f"[all] {len(cases) - len(todo)}/{len(cases)} cases done; {len(todo)} pending", flush=True)
    for c in todo:
        if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
            print(f"[all] budget reached after {time.perf_counter() - t0:.1f}s; re-run to continue", flush=True)
            return 3
        row = run_case(c)
        print(f"[all] {row['experiment']:<12} {row['variant']:<22} gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
              f"retr={row['retransmission_ratio']:.4f} p50={row['latency_ms_p50']:.1f} p95={row['latency_ms_p95']:.1f} "
              f"t/o={row['timeouts']} ({row['wall_time_s']:.1f}s)", flush=True)
    if any(not _done(c[1]).exists() for c in cases):
        print("[all] MORE", flush=True)
        return 3
    return cmd_aggregate(a)


def cmd_aggregate(a) -> int:
    rows = [json.loads(_done(c[1]).read_text()) for c in _cases() if _done(c[1]).exists()]
    with open(DELTA_DIR / "delta_summary.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in COLUMNS})
    (DELTA_DIR / "delta_summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'experiment':<12}{'variant':<22}{'proto':<5}{'gp':>8}{'deliv':>8}{'retr':>7}{'p50':>8}{'p95':>8}{'p99':>8}"
          f"{'drops':>7}{'t/o':>5}{'rec':>5}{'uniq':>7}")
    for r in rows:
        print(f"{r['experiment']:<12}{r['variant']:<22}{r['protocol']:<5}{r['goodput_gbps']:8.4f}{r['delivery_ratio']:8.4f}"
              f"{r['retransmission_ratio']:7.4f}{r['latency_ms_p50']:8.1f}{r['latency_ms_p95']:8.1f}{r['latency_ms_p99']:8.1f}"
              f"{r['queue_drops']:7d}{r['timeouts']:5d}{r['recoveries']:5d}{r['unique_sent']:7d}")
    print(f"[aggregate] wrote {DELTA_DIR / 'delta_summary.csv'} ({len(rows)} rows)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_delta.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("all"); a.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    a.set_defaults(func=cmd_all)
    sub.add_parser("aggregate").set_defaults(func=cmd_aggregate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
