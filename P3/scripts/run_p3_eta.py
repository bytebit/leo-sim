#!/usr/bin/env python3
"""P3-eta: contact-gap ensemble with bootstrap confidence intervals (full 10,532-sat TLE catalogue).

`build` runs the P2 SP trace on the complete-catalogue S6 scenario once, caches it under results_eta/,
enumerates every (OD, contact gap) event whose OD path contains a gap-bearing ISL edge (P1 contact
table `s6_full_10min.isl_contacts.csv`), and selects a deterministic, gap-length-stratified subset of
OD-distinct events.  `run` evaluates tcp / quic / dtn per event (outage = that edge's gap; active window
= [gap_start - 0.5, gap_start + 1.5] s) and appends rows to results_eta/rows.jsonl so it can be chunked
with --budget-s.  `aggregate` reports per-protocol distributions and 95% bootstrap CIs, plus gap-length
buckets.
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

import numpy as np

P3_ROOT = Path(__file__).resolve().parents[1]
P1_ROOT = P3_ROOT.parent / "P1"
P2_ROOT = P3_ROOT.parent / "P2"
sys.path.insert(0, str(P3_ROOT))
sys.path.insert(0, str(P2_ROOT))

from leo_p3.slice_builder import (build_slice_spec, link_specs_from_spec, probe_epoch_min_residual)
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator

ETA_DIR = P3_ROOT / "results_eta"
CONTACT_CSV = P1_ROOT / "results" / "contacts" / "s6_full_10min.isl_contacts.csv"
P2_CONFIG = P2_ROOT / "configs" / "s6_full_tle_flow.yaml"
P2_OVERRIDES = {"active_gs": 20, "n_flows": 300}
TARGET_SCALED_GBPS = 0.05
N_EVENTS = 18
PROTOS = ("tcp", "quic", "dtn")
DTN_CUSTODY_MS = 3000.0
QUIC_PTO_MAX_S = 1.0
BUFFER_MS = 10.0
LEAD_S = 0.5
TAIL_S = 1.5
MARGIN_S = 2.5
MIN_GAP_S = 10.0
GAP_BUCKETS = [(10.0, 20.0), (20.0, 30.0), (30.0, 36.0)]


class _FlowSetLite:
    def __init__(self, demand: dict):
        self._d = {tuple(k.split(",")) if isinstance(k, str) else tuple(k): float(v) for k, v in demand.items()}
        self._d = {(int(a), int(b)): v for (a, b), v in self._d.items()}

    def od_demand(self) -> dict:
        return dict(self._d)


def _load_gaps() -> dict[int, list[tuple[float, float]]]:
    per: dict[int, list[tuple[float, float]]] = defaultdict(list)
    with open(CONTACT_CSV, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            per[int(r["edge_idx"])].append((float(r["up_start_s"]), float(r["up_end_s"])))
    out = {}
    for e, segs in per.items():
        segs.sort()
        g = [(a[1], b[0]) for a, b in zip(segs, segs[1:]) if b[0] > a[1] + 1e-9]
        if g:
            out[e] = g
    return out


# --------------------------------------------------------------------------- build
def cmd_build(a) -> int:
    from leo_p2.config import build_p2_world, load_p2_config
    from leo_p2.flow_engine import run_flow_simulation
    from leo_p2.graph import build_epoch_graph
    from leo_p3.slice_builder import _epoch_table, _make_cap_series_fn

    ETA_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    cfg = load_p2_config(P2_CONFIG)
    cfg.flow.update(P2_OVERRIDES)
    world = build_p2_world(cfg)
    res = run_flow_simulation(cfg, "sp", world=world, collect_epoch_loads=True, verbose=False)
    times, lens = _epoch_table(res)
    T = float(lens[0])
    loads = [np.asarray(x, dtype=np.float64) for x in res["epoch_loads"][: len(lens)]]
    active_gs = np.asarray(res["active_gs_indices"], dtype=np.int64)
    s = res["summary"]
    print(f"[eta build] P2 s6-full SP trace in {time.perf_counter() - t0:.1f}s: n_sats={s.get('n_sats')} "
          f"hops={s.get('avg_hops'):.2f}", flush=True)

    # cache the trace (float32 loads; paths/demand as JSON)
    np.savez_compressed(ETA_DIR / "p2_trace.npz", loads=np.stack([x.astype(np.float32) for x in loads]),
                        times=np.asarray(times, dtype=np.float64), active_gs=active_gs)
    meta = {"T": T, "n_epochs": len(times), "paths": {}, "demand": {}, "n_sats": int(s.get("n_sats", 0)),
            "n_edges": int(world.edges.n_edges)}
    graph = build_epoch_graph(world, active_gs, float(times[0]))
    cap_series = _make_cap_series_fn(world, graph, loads)
    horizon = float(times[-1] + T)
    demand = res["flow_set"].od_demand()
    gaps = _load_gaps()
    n_isl = 2 * int(world.edges.n_edges)
    events = []
    for (sk, dk), path in res["paths_first"].items():
        if not path:
            continue
        meta["paths"][f"{int(sk)},{int(dk)}"] = [int(e) for e in path]
        meta["demand"][f"{int(sk)},{int(dk)}"] = float(demand.get((int(sk), int(dk)), 0.0))
        for e in path:
            e = int(e)
            if e >= n_isl or (e // 2) not in gaps:
                continue
            for (ga, gb) in gaps[e // 2]:
                if gb - ga < MIN_GAP_S or gb + MARGIN_S > horizon:
                    continue
                ep = int(ga // T)
                r_gap = min(max(0.0, cap_series(int(q))[ep] - float(loads[ep][int(q)])) for q in path)
                if r_gap <= 0:
                    continue
                events.append({"od": [int(sk), int(dk)], "edge": e, "p1_edge": e // 2,
                               "gap": [float(ga), float(gb)], "dur": round(gb - ga, 3), "epoch": ep,
                               "r_gap_gbps": round(float(r_gap), 4),
                               "cap_scale": TARGET_SCALED_GBPS / float(r_gap)})
    events.sort(key=lambda x: (x["dur"], x["od"][0], x["od"][1], x["edge"], x["gap"][0]))
    # deterministic, gap-length-stratified selection with distinct ODs (round-robin over duration buckets)
    buckets: dict[int, list[dict]] = defaultdict(list)
    for e in events:
        buckets[int(round(e["dur"]))].append(e)
    for k in buckets:
        buckets[k].sort(key=lambda x: (x["od"][0], x["od"][1], x["edge"], x["gap"][0]))
    ptrs = {k: 0 for k in buckets}
    chosen, used = [], set()
    while len(chosen) < N_EVENTS and any(ptrs[k] < len(buckets[k]) for k in buckets):
        for k in sorted(buckets):
            if len(chosen) >= N_EVENTS:
                break
            while ptrs[k] < len(buckets[k]) and tuple(buckets[k][ptrs[k]]["od"]) in used:
                ptrs[k] += 1
            if ptrs[k] < len(buckets[k]):
                e = buckets[k][ptrs[k]]
                ptrs[k] += 1
                chosen.append(e)
                used.add(tuple(e["od"]))
    chosen.sort(key=lambda x: (x["dur"], x["od"][0], x["od"][1], x["edge"]))
    meta["n_events_total"] = len(events)
    meta["n_ods_total"] = len(meta["paths"])
    meta["n_ods_with_events"] = len({(e["od"][0], e["od"][1]) for e in events})
    meta["horizon_s"] = horizon
    meta["selected"] = chosen
    (ETA_DIR / "p2_trace_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    durs = [e["dur"] for e in chosen]
    print(f"[eta build] events total={len(events)} over {meta['n_ods_with_events']} ODs; "
          f"selected={len(chosen)} events, gap dur min/median/max = {min(durs):.0f}/{np.median(durs):.0f}/{max(durs):.0f} s")
    return 0


# --------------------------------------------------------------------------- run
def _load_trace():
    npz = np.load(ETA_DIR / "p2_trace.npz")
    meta = json.loads((ETA_DIR / "p2_trace_meta.json").read_text(encoding="utf-8"))
    loads = [npz["loads"][i].astype(np.float64) for i in range(npz["loads"].shape[0])]
    times = npz["times"].tolist()
    paths = {tuple(int(x) for x in k.split(",")): v for k, v in meta["paths"].items()}
    res = {"epoch_loads": loads, "epoch_times": times, "paths_first": paths,
           "active_gs_indices": npz["active_gs"].astype(np.int64), "flow_set": _FlowSetLite(meta["demand"]),
           "epochs": None}
    return res, meta


def _read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _apply_dtn_custody(links, buffer_ms: float):
    out = []
    for ls in links:
        cap_mean = sum(ls.cap_series) / max(1, len(ls.cap_series))
        out.append(replace(ls, buffer_bytes=max(1, int(round(buffer_ms * 1e-3 * cap_mean * 1e9 / 8.0)))))
    return out


def _run_event_proto(spec, ev, proto, world):
    scale = float(ev["cap_scale"])
    ga, gb = float(ev["gap"][0]), float(ev["gap"][1])
    start, end, window = ga - LEAD_S, ga + TAIL_S, gb + MARGIN_S
    r_scaled = float(ev["r_gap_gbps"]) * scale
    path = [int(e) for e in spec["path"]]
    links = link_specs_from_spec(spec, cap_scale=scale)
    links = [replace(ls, outages=[(ga, gb)]) if int(ls.link_id) == int(ev["edge"]) else ls for ls in links]
    t0 = time.perf_counter()
    if proto == "dtn":
        links = _apply_dtn_custody(links, DTN_CUSTODY_MS)
        flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="dtn", start_s=start, end_s=end,
                                 packet_bytes=1200, app_rate_gbps=r_scaled)
    elif proto == "quic":
        flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="quic", start_s=start, end_s=end,
                                 packet_bytes=1200, pacing=True, pto_max_interval_s=QUIC_PTO_MAX_S)
    else:
        flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="tcp", start_s=start, end_s=end,
                                 packet_bytes=1200, pacing=True)
    summary = TransportSliceSimulator(links, [flow], window).run()
    f = summary["flows"][0]
    wall = time.perf_counter() - t0
    return {"od": ev["od"], "edge": ev["edge"], "p1_edge": ev["p1_edge"], "gap_start": ga, "gap_end": gb,
            "gap_dur": gb - ga, "epoch": ev["epoch"], "r_gap_gbps": ev["r_gap_gbps"], "protocol": proto,
            "goodput_gbps": f["goodput_gbps"], "delivery_ratio": f["delivery_ratio"],
            "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
            "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
            "latency_ms_p99": f["latency_ms_p99"], "latency_ms_max": f["latency_ms_max"],
            "timeouts": sum(p["timeouts"] for p in f["paths"]),
            "recoveries": sum(p["recoveries"] for p in f["paths"]),
            "unique_sent": f["unique_sent"], "delivered": f["delivered"],
            "sent_packets_total": f["sent_packets_total"], "wall_time_s": wall}


def cmd_run(a) -> int:
    from leo_p2.config import build_p2_world, load_p2_config

    t_all = time.perf_counter()
    res, meta = _load_trace()
    sel = meta["selected"]
    rows_path = ETA_DIR / "rows.jsonl"
    done = {(int(r["event"]), r["protocol"]) for r in _read_rows(rows_path)}
    cfg = load_p2_config(P2_CONFIG); cfg.flow.update(P2_OVERRIDES)
    world = build_p2_world(cfg)
    print(f"[eta run] {len(done)}/{len(sel) * len(PROTOS)} task(s) done; world ready ({time.perf_counter() - t_all:.1f}s)", flush=True)
    with open(rows_path, "a", encoding="utf-8") as fh:
        for i, ev in enumerate(sel):
            pending = [p for p in PROTOS if (i, p) not in done]
            if not pending:
                continue
            if a.budget_s > 0 and time.perf_counter() - t_all > a.budget_s:
                print("[eta run] budget reached; re-run to continue", flush=True)
                return 3
            spec = build_slice_spec(res, world, od_key=tuple(ev["od"]), buffer_ms=BUFFER_MS, protocol="sp")
            for proto in pending:
                if a.budget_s > 0 and time.perf_counter() - t_all > a.budget_s:
                    print("[eta run] budget reached mid-event; re-run to continue", flush=True)
                    return 3
                row = _run_event_proto(spec, ev, proto, world)
                row = {"event": i, **row}
                fh.write(json.dumps(row, ensure_ascii=False) + "\n"); fh.flush()
                print(f"[eta] ev{i:02d} od{ev['od'][0]}->{ev['od'][1]} gap={row['gap_dur']:.0f}s {proto:<4} "
                      f"gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
                      f"p50={row['latency_ms_p50']:.1f} t/o={row['timeouts']} ({row['wall_time_s']:.1f}s)", flush=True)
    return 0


# --------------------------------------------------------------------------- aggregate
def _boot_ci(vals, stat=np.mean, B: int = 4000, seed: int = 0):
    vals = np.asarray(vals, dtype=float)
    if len(vals) == 0:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(vals), size=(B, len(vals)))
    bs = stat(vals[idx], axis=1)
    return float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))


def cmd_aggregate(a) -> int:
    rows = _read_rows(ETA_DIR / "rows.jsonl")
    sel = json.loads((ETA_DIR / "p2_trace_meta.json").read_text(encoding="utf-8"))["selected"]
    n_events = len(sel)
    rows = [r for r in rows if 0 <= int(r["event"]) < n_events]
    print(f"[eta aggregate] {len(rows)} rows / {n_events * len(PROTOS)} tasks ({len({r['event'] for r in rows})}/{n_events} events)")
    by_proto = defaultdict(list)
    for r in rows:
        by_proto[r["protocol"]].append(r)
    out_rows = []
    print(f"{'proto':<5}{'n':>3}{'deliv mean':>11}{'95% CI':>18}{'gp mean':>9}{'95% CI':>16}"
          f"{'retr':>7}{'t/o':>6}{'p50':>8}{'p95':>9}")
    for proto in PROTOS:
        rs = by_proto[proto]
        if not rs:
            continue
        dv = np.array([r["delivery_ratio"] for r in rs]); gp = np.array([r["goodput_gbps"] for r in rs])
        dl, dh = _boot_ci(dv); gl, gh = _boot_ci(gp)
        rec = {"protocol": proto, "n": len(rs), "delivery_mean": float(dv.mean()), "delivery_ci_lo": dl,
               "delivery_ci_hi": dh, "goodput_mean": float(gp.mean()), "goodput_ci_lo": gl, "goodput_ci_hi": gh,
               "retrans_mean": float(np.mean([r["retransmission_ratio"] for r in rs])),
               "timeouts_mean": float(np.mean([r["timeouts"] for r in rs])),
               "latency_p50_median": float(np.median([r["latency_ms_p50"] for r in rs])),
               "latency_p95_median": float(np.median([r["latency_ms_p95"] for r in rs])),
               "latency_shift_mean": float(np.mean([r["latency_ms_p50"] - r["gap_dur"] * 1000.0 for r in rs])),
               "delivery_lt_1_frac": float(np.mean(dv < 0.999)),
               "timeout_frac": float(np.mean([r["timeouts"] > 0 for r in rs]))}
        out_rows.append(rec)
        print(f"{proto:<5}{len(rs):>3}{dv.mean():>11.3f}{f'[{dl:.3f},{dh:.3f}]':>18}{gp.mean():>9.4f}{f'[{gl:.4f},{gh:.4f}]':>16}"
              f"{rec['retrans_mean']:>7.3f}{rec['timeouts_mean']:>6.1f}{rec['latency_p50_median']:>8.1f}{rec['latency_p95_median']:>9.1f}")
    # gap-length buckets
    bucket_rows = []
    print(f"{'bucket':<10}{'proto':<5}{'n':>3}{'deliv':>8}{'gp':>9}{'t/o':>6}{'p50':>8}")
    for lo, hi in GAP_BUCKETS:
        for proto in PROTOS:
            rs = [r for r in by_proto[proto] if lo <= r["gap_dur"] < hi]
            if not rs:
                continue
            dv = np.mean([r["delivery_ratio"] for r in rs]); gp = np.mean([r["goodput_gbps"] for r in rs])
            rec = {"bucket": f"{int(lo)}-{int(hi)}s", "protocol": proto, "n": len(rs),
                   "delivery_mean": float(dv), "goodput_mean": float(gp),
                   "timeouts_mean": float(np.mean([r["timeouts"] for r in rs])),
                   "latency_p50_median": float(np.median([r["latency_ms_p50"] for r in rs]))}
            bucket_rows.append(rec)
            print(f"{rec['bucket']:<10}{proto:<5}{len(rs):>3}{dv:>8.3f}{gp:>9.4f}{rec['timeouts_mean']:>6.1f}{rec['latency_p50_median']:>8.1f}")
    summary = {"n_events": n_events, "n_rows": len(rows), "by_protocol": out_rows, "by_bucket": bucket_rows,
               "gap_durations": [e["dur"] for e in sel]}
    (ETA_DIR / "eta_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(ETA_DIR / "eta_by_protocol.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out_rows[0].keys())); w.writeheader(); w.writerows(out_rows)
    with open(ETA_DIR / "eta_by_bucket.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(bucket_rows[0].keys())); w.writeheader(); w.writerows(bucket_rows)
    print(f"[eta aggregate] wrote {ETA_DIR / 'eta_summary.json'}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_eta.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(func=cmd_build)
    r = sub.add_parser("run"); r.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    r.set_defaults(func=cmd_run)
    sub.add_parser("aggregate").set_defaults(func=cmd_aggregate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
