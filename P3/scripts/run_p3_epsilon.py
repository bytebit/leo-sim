#!/usr/bin/env python3
"""P3-epsilon: contact-interval-driven outages from the P1 TLE contact trace.

The slice is built from the S6 prefix-TLE world (P2 s6_tle_flow.yaml: 5,952 TLE satellites, 11,656
ISL candidate edges) and the P1 contact trace `P1/results/contacts/s6_10min.isl_contacts.csv`
(600 s, 10 s step, 5 s acquisition).  A path is "down" whenever one of its ISL edges has a contact
gap (disappear -> reappear); the driver picks the OD with the largest residual capacity at a gap
epoch, sets the flow active interval to straddle the gap start ([a-0.5, a+1.5] s) and compares
TCP / QUIC / DTN / CBR with and without the contact outages.

Variants: <proto>_nogap, <proto>_contact  (4 protocols x 2) -> results_epsilon/epsilon_summary.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
P1_ROOT = P3_ROOT.parent / "P1"
sys.path.insert(0, str(P3_ROOT))
sys.path.insert(0, str(P3_ROOT.parent / "P2"))

from leo_p3.packet_engine import FlowSpec, PacketSliceSimulator
from leo_p3.slice_builder import (build_slice_spec, link_specs_from_spec, probe_epoch_min_residual,
                                  save_spec, load_spec)
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator

EPS_DIR = P3_ROOT / "results_epsilon"
CONTACT_CSV = P1_ROOT / "results" / "contacts" / "s6_10min.isl_contacts.csv"
P2_CONFIG = P3_ROOT.parent / "P2" / "configs" / "s6_tle_flow.yaml"
DATASETS = {
    "prefix": {"p2": "s6_tle_flow.yaml", "contacts": "s6_10min.isl_contacts.csv", "subdir": ""},
    "full": {"p2": "s6_full_tle_flow.yaml", "contacts": "s6_full_10min.isl_contacts.csv", "subdir": "full"},
}
PACKET_BYTES = 1200
TARGET_SCALED_RESIDUAL_GBPS = 0.05      # 50 Mbps scaled bottleneck
FLOW_LEAD_S = 0.5
FLOW_TAIL_S = 1.5
WINDOW_MARGIN_S = 2.5
MIN_GAP_S = 10.0
DTN_CUSTODY_MS = 3000.0
QUIC_PTO_MAX_S = 1.0
P2_OVERRIDES = {"active_gs": 20, "n_flows": 300}
PROTOS = ("tcp", "quic", "dtn", "cbr")
RESUME_PROTOS = ("tcp", "quic")          # flows that ride through the gap and keep sending afterwards
RESUME_TAIL_S = 1.0                      # active period extends this far past the gap end


def select_dataset(name: str) -> None:
    """Set module globals (EPS_DIR, CONTACT_CSV, P2_CONFIG) for the chosen TLE dataset."""
    global EPS_DIR, CONTACT_CSV, P2_CONFIG
    d = DATASETS[name]
    EPS_DIR = (P3_ROOT / "results_epsilon" / d["subdir"]) if d["subdir"] else (P3_ROOT / "results_epsilon")
    CONTACT_CSV = P1_ROOT / "results" / "contacts" / d["contacts"]
    P2_CONFIG = P3_ROOT.parent / "P2" / "configs" / d["p2"]
COLUMNS = ["variant", "protocol", "outages", "active_start_s", "active_end_s", "window_s", "cap_scale",
           "r_scaled_gbps", "offered_rate_gbps", "unique_sent", "delivered", "delivery_ratio",
           "retransmission_ratio", "queue_drops", "goodput_gbps", "latency_ms_p50", "latency_ms_p95",
           "latency_ms_p99", "latency_ms_max", "timeouts", "recoveries", "sent_packets_total", "wall_time_s"]


def _load_contacts():
    by = defaultdict(list)
    for r in csv.DictReader(open(CONTACT_CSV, encoding="utf-8")):
        by[int(r["edge_idx"])].append((float(r["up_start_s"]), float(r["up_end_s"])))
    for k in by:
        by[k].sort()
    return by


def _gaps(contacts):
    out = []
    for a, b in zip(contacts, contacts[1:]):
        if b[0] > a[1] + 1e-9:
            out.append((a[1], b[0]))
    return out


def cmd_build(a) -> int:
    from leo_p2.config import load_p2_config, build_p2_world
    from leo_p2.flow_engine import run_flow_simulation
    from leo_p2.graph import build_epoch_graph
    from leo_p3.slice_builder import _epoch_table, _make_cap_series_fn

    t0 = time.perf_counter()
    cfg = load_p2_config(P2_CONFIG)
    cfg.flow.update(P2_OVERRIDES)
    world = build_p2_world(cfg)
    res = run_flow_simulation(cfg, "sp", world=world, collect_epoch_loads=True, verbose=False)
    s = res["summary"]
    print(f"[build] P2 s6 SP trace: {time.perf_counter() - t0:.1f}s, n_sats={s.get('n_sats')} "
          f"active_gs={s.get('active_gs')} hops={s.get('avg_hops'):.2f} delivery={s.get('delivery_ratio'):.3f}")
    times, lens = _epoch_table(res)
    T = float(lens[0])
    loads = [__import__("numpy").asarray(x, dtype=float) for x in res["epoch_loads"][: len(lens)]]
    active_gs = __import__("numpy").asarray(res["active_gs_indices"], dtype="int64")
    graph = build_epoch_graph(world, active_gs, float(times[0]))
    cap_series = _make_cap_series_fn(world, graph, loads)
    n_isl = 2 * int(world.edges.n_edges)
    contacts = _load_contacts()
    gaps_by_edge = {e: _gaps(c) for e, c in contacts.items()}
    paths = res["paths_first"]

    best = None
    for (sk, dk), p in paths.items():
        if not p:
            continue
        events = []
        for e in p:
            e = int(e)
            if e >= n_isl:
                continue
            for (ga, gb) in gaps_by_edge.get(e // 2, []):
                if gb - ga >= MIN_GAP_S and gb + WINDOW_MARGIN_S <= times[-1] + T:
                    events.append((ga, gb, e // 2, e))
        if not events:
            continue
        for (ga, gb, p1e, e) in events:
            ep = int(ga // T)
            r = min(max(0.0, cap_series(int(e2))[ep] - float(loads[ep][int(e2)])) for e2 in p)
            key = (r, -len(p), -ga)
            if best is None or key > best[0]:
                best = (key, (int(sk), int(dk)), (ga, gb, p1e, e), ep, r)
    if best is None:
        raise SystemExit("no OD with a contact gap found in paths_first")
    _, od_key, (ga, gb, p1e, geid), ep, r_gap = best
    print(f"[build] selected OD {od_key} gap [{ga:.1f}, {gb:.1f}] s ({gb - ga:.1f} s) on P1 edge {p1e} "
          f"(directed id {geid}) at epoch {ep}; path min residual at that epoch {r_gap:.3f} Gbps")
    spec = build_slice_spec(res, world, od_key=od_key, buffer_ms=10.0, protocol="sp")
    spec["scenario_id"] = "s6_tle_contact"
    scale = TARGET_SCALED_RESIDUAL_GBPS / r_gap
    flow_start = ga - FLOW_LEAD_S
    flow_end = ga + FLOW_TAIL_S
    window = gb + WINDOW_MARGIN_S
    # all contact gaps of path ISL edges that overlap the simulated interval
    outages = []
    for e in spec["path"]:
        e = int(e)
        if e >= n_isl:
            continue
        for (xa, xb) in gaps_by_edge.get(e // 2, []):
            if xb > flow_start - 1.0 and xa < window:
                outages.append({"link_id": e, "start_s": xa, "end_s": xb, "p1_edge": e // 2})
    meta = {"dataset": Path(str(CONTACT_CSV)).name, "od": {"src_k": od_key[0], "dst_k": od_key[1]},
            "gap": [ga, gb], "p1_edge": p1e, "gap_epoch": ep,
            "r_gap_gbps": r_gap, "cap_scale": scale, "flow_start_s": flow_start, "flow_end_s": flow_end,
            "window_s": window, "outages": outages, "epoch_T_s": T, "n_sats": int(s.get("n_sats", 0)),
            "n_edges": int(world.edges.n_edges), "path_hops": len(spec["path"]),
            "path_prop_delay_ms": spec["path_prop_delay_ms"]}
    EPS_DIR.mkdir(parents=True, exist_ok=True)
    save_spec(spec, EPS_DIR / "s6_contact_slice.json")
    (EPS_DIR / "s6_contact_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[build] slice: hops={len(spec['path'])} prop={spec['path_prop_delay_ms']:.2f} ms cap_scale={scale:.2e} "
          f"flow active [{flow_start:.2f}, {flow_end:.2f}] s window={window:.2f} s outages={len(outages)} -> {EPS_DIR}")
    return 0


def _variant_specs(var: str):
    proto, kind = var.split("_", 1)
    allowed = ("nogap", "contact", "resume")
    if proto not in PROTOS or kind not in allowed:
        raise SystemExit(f"bad variant {var!r}")
    if kind == "resume" and proto not in RESUME_PROTOS:
        raise SystemExit(f"resume variants exist only for {RESUME_PROTOS}")
    return proto, kind


def run_variant(var: str) -> dict:
    proto, kind = _variant_specs(var)
    use_outage = kind in ("contact", "resume")
    spec = load_spec(EPS_DIR / "s6_contact_slice.json")
    meta = json.loads((EPS_DIR / "s6_contact_meta.json").read_text())
    scale = float(meta["cap_scale"])
    links = link_specs_from_spec(spec, cap_scale=scale)
    if use_outage:
        per_link = defaultdict(list)
        for o in meta["outages"]:
            per_link[int(o["link_id"])].append((float(o["start_s"]), float(o["end_s"])))
        links = [replace(ls, outages=per_link[int(ls.link_id)]) if int(ls.link_id) in per_link else ls for ls in links]
    if proto == "dtn":
        out = []
        for ls in links:
            cap_mean = sum(ls.cap_series) / max(1, len(ls.cap_series))
            out.append(replace(ls, buffer_bytes=max(1, int(round(DTN_CUSTODY_MS * 1e-3 * cap_mean * 1e9 / 8.0)))))
        links = out
    r_scaled = float(meta["r_gap_gbps"]) * scale
    start, end, window = float(meta["flow_start_s"]), float(meta["flow_end_s"]), float(meta["window_s"])
    if kind == "resume":
        end = float(meta["gap"][1]) + RESUME_TAIL_S
    path = [int(e) for e in spec["path"]]
    t0 = time.perf_counter()
    if proto == "cbr":
        flow = FlowSpec(flow_id=0, path=path, rate_gbps=r_scaled, packet_bytes=PACKET_BYTES,
                        start_s=start, end_s=end, protocol="cbr")
        summary = PacketSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {"variant": var, "protocol": "cbr", "outages": int(use_outage),
               "active_start_s": start, "active_end_s": end, "window_s": window, "cap_scale": scale,
               "r_scaled_gbps": r_scaled, "offered_rate_gbps": f["offered_gbps"],
               "unique_sent": f["created"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": 0.0, "queue_drops": f["dropped_queue"], "goodput_gbps": f["goodput_gbps"],
               "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
               "latency_ms_p99": f["latency_ms_p99"], "latency_ms_max": f["latency_ms_max"],
               "timeouts": 0, "recoveries": 0, "sent_packets_total": f["created"]}
    else:
        if proto == "dtn":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="dtn", start_s=start, end_s=end,
                                     packet_bytes=PACKET_BYTES, app_rate_gbps=r_scaled)
        elif proto == "quic":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="quic", start_s=start, end_s=end,
                                     packet_bytes=PACKET_BYTES, pacing=True, pto_max_interval_s=QUIC_PTO_MAX_S)
        else:
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol=proto, start_s=start, end_s=end,
                                     packet_bytes=PACKET_BYTES, pacing=True)
        summary = TransportSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {"variant": var, "protocol": proto, "outages": int(use_outage),
               "active_start_s": start, "active_end_s": end, "window_s": window, "cap_scale": scale,
               "r_scaled_gbps": r_scaled, "offered_rate_gbps": r_scaled if proto == "dtn" else None,
               "unique_sent": f["unique_sent"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
               "goodput_gbps": f["goodput_gbps"], "latency_ms_p50": f["latency_ms_p50"],
               "latency_ms_p95": f["latency_ms_p95"], "latency_ms_p99": f["latency_ms_p99"],
               "latency_ms_max": f["latency_ms_max"],
               "timeouts": sum(p["timeouts"] for p in f["paths"]),
               "recoveries": sum(p["recoveries"] for p in f["paths"]),
               "sent_packets_total": f["sent_packets_total"]}
    row["wall_time_s"] = time.perf_counter() - t0
    out = EPS_DIR / "runs"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{var}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"{var}.row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def _variants():
    out = [f"{p}_{k}" for p in PROTOS for k in ("nogap", "contact")]
    out += [f"{p}_resume" for p in RESUME_PROTOS]
    return out


def cmd_all(a) -> int:
    if not (EPS_DIR / "s6_contact_slice.json").exists() or a.rebuild:
        cmd_build(a)
    t0 = time.perf_counter()
    todo = [v for v in _variants() if not (EPS_DIR / "runs" / f"{v}.row.json").exists()]
    print(f"[all] {len(_variants()) - len(todo)}/{len(_variants())} done; {len(todo)} pending", flush=True)
    for v in todo:
        if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
            print("[all] budget reached; re-run to continue", flush=True)
            return 3
        row = run_variant(v)
        print(f"[all] {v:<15} gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
              f"retr={row['retransmission_ratio']:.4f} p50={row['latency_ms_p50']:.1f} p95={row['latency_ms_p95']:.1f} "
              f"t/o={row['timeouts']} ({row['wall_time_s']:.1f}s)", flush=True)
    return cmd_aggregate(a)


def cmd_aggregate(a) -> int:
    rows = []
    for v in _variants():
        p = EPS_DIR / "runs" / f"{v}.row.json"
        if p.exists():
            rows.append(json.loads(p.read_text()))
    with open(EPS_DIR / "epsilon_summary.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in COLUMNS})
    (EPS_DIR / "epsilon_summary.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'variant':<16}{'proto':<5}{'out':>4}{'gp':>8}{'deliv':>8}{'retr':>7}{'p50':>9}{'p95':>9}{'max':>9}{'drops':>7}{'t/o':>5}{'uniq':>7}")
    for r in rows:
        print(f"{r['variant']:<16}{r['protocol']:<5}{r['outages']:>4}{r['goodput_gbps']:8.4f}{r['delivery_ratio']:8.4f}"
              f"{r['retransmission_ratio']:7.4f}{r['latency_ms_p50']:9.1f}{r['latency_ms_p95']:9.1f}{r['latency_ms_max']:9.1f}"
              f"{r['queue_drops']:7d}{r['timeouts']:5d}{r['unique_sent']:7d}")
    print(f"[aggregate] wrote {EPS_DIR / 'epsilon_summary.csv'} ({len(rows)} rows)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_epsilon.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.set_defaults(func=cmd_build)
    al = sub.add_parser("all"); al.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    al.add_argument("--rebuild", action="store_true"); al.set_defaults(func=cmd_all)
    sub.add_parser("aggregate").set_defaults(func=cmd_aggregate)
    for q in (b, al, sub.choices["aggregate"]):
        q.add_argument("--dataset", default="prefix", choices=list(DATASETS))
    args = p.parse_args(argv)
    select_dataset(args.dataset)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
