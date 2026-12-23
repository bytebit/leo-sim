#!/usr/bin/env python3
"""P3-iota: L4 replay (real Linux TCP CUBIC/BBR/Reno) vs K3 abstraction + CUBIC/BBR abstractions.

K3 side: slice s1_maxdemand (cap_scale 1e-3), 2 s flows, 4 s window, pacing on; protocol tcp/quic x
cc reno/cubic/bbr x gap {0, 0.25 s at t=0.5 s on the egress GS hop (same placement as gamma)}.

L4 side: results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/l4_summary.csv (iperf3 3.5,
kernel 4.18 tcp_cubic/tcp_bbr/tcp_reno, same netem path, 3 reps per condition; produced by
scripts/parse_l4_replay.py from the raw iperf3 JSON + ss traces collected on the root host).

Sub-commands: run <variant>, all [--budget-s S], aggregate.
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

from leo_p3.slice_builder import link_specs_from_spec, load_spec, probe_epoch_min_residual
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator
from run_p3_beta import SLICES, _spec_path

IOTA_DIR = P3_ROOT / "results_iota"
L4_DIR = P3_ROOT / "results_l4_replay" / "s1_maxdemand_gap0.25" / "host_run_2026-12-23"
PACKET_BYTES = 1200

CFG = {"slice": "s1_maxdemand", "active_s": 2.0, "window_s": 4.0, "gap_start_s": 0.5,
       "gaps": [0.0, 0.25], "protocols": ("tcp", "quic"), "ccs": ("reno", "cubic", "bbr"),
       # optional HyStart variants (delay-based slow-start exit; no effect on cc=bbr)
       "hs_protocols": ("tcp", "quic"), "hs_ccs": ("reno", "cubic"),
       # HyStart + ACK-train detector (tcp only; negative result, see report)
       "hsat_protocols": ("tcp",), "hsat_ccs": ("reno", "cubic")}

COLUMNS = ["experiment", "variant", "protocol", "cc", "hystart", "hystart_ack_train", "gap_s", "gap_start_s", "bottleneck_gbps",
           "unique_sent", "delivered", "delivery_ratio", "retransmissions", "retransmission_ratio",
           "queue_drops", "first_drop_s", "last_drop_s", "goodput_gbps", "latency_ms_p50", "latency_ms_p95", "latency_ms_p99",
           "rtt_ms_p50", "rtt_ms_p95", "buffer_delay_pct", "transfer_efficiency",
           "avg_cwnd_packets", "max_cwnd_packets", "final_cwnd_packets", "timeouts", "recoveries",
           "wall_time_s"]


def _gap_label(gap: float) -> str:
    return "nogap" if gap <= 0 else f"gap{gap:g}"


def _variants():
    base = [f"{p}_{cc}_{_gap_label(g)}" for p in CFG["protocols"] for cc in CFG["ccs"] for g in CFG["gaps"]]
    hs = [f"{p}_{cc}_hs_{_gap_label(g)}" for p in CFG["hs_protocols"] for cc in CFG["hs_ccs"] for g in CFG["gaps"]]
    hsat = [f"{p}_{cc}_hsat_{_gap_label(g)}" for p in CFG["hsat_protocols"] for cc in CFG["hsat_ccs"] for g in CFG["gaps"]]
    return base + hs + hsat


def _is_hs(variant: str) -> bool:
    return "_hs_" in variant


def run_variant(variant: str) -> dict:
    proto, cc, gap_label = variant.split("_", 2)
    hystart = ack_train = False
    if gap_label.startswith("hsat_"):
        hystart = ack_train = True
        gap_label = gap_label[5:]
    elif gap_label.startswith("hs_"):
        hystart, gap_label = True, gap_label[3:]
    gap = 0.0 if gap_label == "nogap" else float(gap_label[3:])
    spec = load_spec(_spec_path(CFG["slice"]))
    scale = float(SLICES[CFG["slice"]]["cap_scale"])
    bottleneck = probe_epoch_min_residual(spec, 0.0) * scale
    path = [int(e) for e in spec["path"]]
    links = link_specs_from_spec(spec, cap_scale=scale)
    if gap > 0:
        links = [replace(ls, outages=[(CFG["gap_start_s"], CFG["gap_start_s"] + gap)]) if ls.link_id == path[-1] else ls
                 for ls in links]
    flow = TransportFlowSpec(flow_id=0, paths=[path], protocol=proto, start_s=0.0, end_s=float(CFG["active_s"]),
                             packet_bytes=PACKET_BYTES, pacing=True, cc=cc, hystart=hystart,
                             hystart_ack_train=ack_train)
    t0 = time.perf_counter()
    summary = TransportSliceSimulator(links, [flow], float(CFG["window_s"])).run()
    wall = time.perf_counter() - t0
    f = summary["flows"][0]
    p = f["paths"][0]
    dt = [(l["first_drop_s"], l["last_drop_s"]) for l in summary["links"]
          if l.get("queue_drops", 0) > 0 and l.get("first_drop_s") is not None]
    first_drop = min(t for t, _ in dt) if dt else None
    last_drop = max(t for _, t in dt) if dt else None
    row = {"experiment": "k3", "variant": variant, "protocol": proto, "cc": cc, "hystart": bool(hystart),
           "hystart_ack_train": bool(ack_train), "gap_s": gap,
           "gap_start_s": CFG["gap_start_s"], "bottleneck_gbps": bottleneck,
           "unique_sent": f["unique_sent"], "delivered": f["delivered"], "delivery_ratio": f["delivery_ratio"],
           "retransmissions": f["retransmissions"], "retransmission_ratio": f["retransmission_ratio"],
           "queue_drops": f["queue_drops"], "first_drop_s": first_drop, "last_drop_s": last_drop,
           "goodput_gbps": f["goodput_gbps"],
           "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
           "latency_ms_p99": f["latency_ms_p99"],
           "rtt_ms_p50": f["rtt_ms_p50"], "rtt_ms_p95": f["rtt_ms_p95"],
           "buffer_delay_pct": f["buffer_delay_pct"], "transfer_efficiency": f["transfer_efficiency"],
           "avg_cwnd_packets": p["avg_cwnd_packets"], "max_cwnd_packets": p["max_cwnd_packets"],
           "final_cwnd_packets": p["final_cwnd_packets"],
           "timeouts": sum(x["timeouts"] for x in f["paths"]),
           "recoveries": sum(x["recoveries"] for x in f["paths"]), "wall_time_s": wall}
    out = IOTA_DIR / "k3"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{variant}.summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / f"{variant}.row.json").write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def _done(variant: str) -> Path:
    return IOTA_DIR / "k3" / f"{variant}.row.json"


def cmd_run(a) -> int:
    row = run_variant(a.variant)
    print(f"[k3] {row['variant']:<22} gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
          f"retr={row['retransmission_ratio']:.4f} p95={row['latency_ms_p95']:.1f} t/o={row['timeouts']} "
          f"rec={row['recoveries']} wall={row['wall_time_s']:.2f}s")
    return 0


def cmd_all(a) -> int:
    t0 = time.perf_counter()
    variants = _variants()
    todo = [v for v in variants if not _done(v).exists()]
    print(f"[all] {len(variants) - len(todo)}/{len(variants)} runs already done; {len(todo)} pending", flush=True)
    for v in todo:
        if a.budget_s > 0 and time.perf_counter() - t0 > a.budget_s:
            print(f"[all] budget reached after {time.perf_counter() - t0:.1f}s; re-run to continue", flush=True)
            return 3
        row = run_variant(v)
        print(f"[all] {v:<22} gp={row['goodput_gbps']:.4f} deliv={row['delivery_ratio']:.4f} "
              f"retr={row['retransmission_ratio']:.4f} p95={row['latency_ms_p95']:.1f} ({row['wall_time_s']:.2f}s)", flush=True)
    if any(not _done(v).exists() for v in variants):
        print("[all] MORE", flush=True)
        return 3
    return cmd_aggregate(a)


def _fmt_gp(x) -> float:
    try:
        return round(float(x), 4)
    except (TypeError, ValueError):
        return 0.0


def cmd_aggregate(a) -> int:
    rows = [json.loads(_done(v).read_text()) for v in _variants() if _done(v).exists()]
    with open(IOTA_DIR / "iota_k3.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader(); w.writerows(rows)
    (IOTA_DIR / "iota_k3.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- L4 vs K3 (TCP rows; L4 = iperf3 on the same slice / gap) --------------------------------
    l4_path = L4_DIR / "l4_summary.csv"
    comp = []
    if l4_path.exists():
        l4 = list(csv.DictReader(open(l4_path, encoding="utf-8")))
        k3 = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows if r["protocol"] == "tcp" and not r.get("hystart")}
        k3_hs = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows
                 if r["protocol"] == "tcp" and r.get("hystart") and not r.get("hystart_ack_train")}
        k3_hsat = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows
                   if r["protocol"] == "tcp" and r.get("hystart") and r.get("hystart_ack_train")}
        for r in l4:
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3.get(key)
            if k is None:
                continue
            comp.append({
                "cc": r["cc"], "gap_s": key[1],
                "l4_sent_mbps": round(float(r["sent_mbps_mean"]), 2),
                "l4_recv_mbps": round(float(r["recv_mbps_mean"]), 2),
                "l4_retransmits_mean": round(float(r["retransmits_mean"]), 1),
                "l4_retrans_ratio": round(float(r["retrans_ratio_mean"]), 4),
                "l4_int1_mbps": round(float(r["int1_mbps_mean"]), 1),
                "l4_int2_mbps": round(float(r["int2_mbps_mean"]), 1),
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "k3_delivery_ratio": _fmt_gp(k["delivery_ratio"]),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"],
                "k3_timeouts": k["timeouts"], "k3_recoveries": k["recoveries"],
                "k3_latency_ms_p95": round(float(k["latency_ms_p95"]), 1),
                "k3_rtt_ms_p95": round(float(k["rtt_ms_p95"]), 1),
                "k3_buffer_delay_pct": round(float(k["buffer_delay_pct"]), 1),
                "k3_avg_cwnd_packets": round(float(k["avg_cwnd_packets"]), 1),
                "k3_max_cwnd_packets": round(float(k["max_cwnd_packets"]), 1),
                "k3_final_cwnd_packets": round(float(k["final_cwnd_packets"]), 1),
                "k3_transfer_efficiency": round(float(k["transfer_efficiency"]), 4),
                "l4_over_k3_goodput": round(float(r["sent_mbps_mean"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
            })
        with open(IOTA_DIR / "iota_l4_vs_k3.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(comp[0].keys()))
            w.writeheader(); w.writerows(comp)
        (IOTA_DIR / "iota_l4_vs_k3.json").write_text(json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8")

        # same table for the HyStart K3 variants (hystart=True), if they were run
        comp_hs = []
        for r in l4:
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3_hs.get(key)
            if k is None:
                continue
            c = dict(comp[[i for i, x in enumerate(comp) if (x["cc"], round(x["gap_s"], 2)) == key][0]]) if any((x["cc"], round(x["gap_s"], 2)) == key for x in comp) else {"cc": r["cc"], "gap_s": key[1], "l4_sent_mbps": round(float(r["sent_mbps_mean"]), 2), "l4_recv_mbps": round(float(r["recv_mbps_mean"]), 2)}
            c.update({
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "k3_delivery_ratio": _fmt_gp(k["delivery_ratio"]),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"], "k3_timeouts": k["timeouts"], "k3_recoveries": k["recoveries"],
                "k3_latency_ms_p95": round(float(k["latency_ms_p95"]), 1), "k3_rtt_ms_p95": round(float(k["rtt_ms_p95"]), 1),
                "k3_buffer_delay_pct": round(float(k["buffer_delay_pct"]), 1),
                "k3_avg_cwnd_packets": round(float(k["avg_cwnd_packets"]), 1),
                "k3_max_cwnd_packets": round(float(k["max_cwnd_packets"]), 1),
                "k3_final_cwnd_packets": round(float(k["final_cwnd_packets"]), 1),
                "k3_transfer_efficiency": round(float(k["transfer_efficiency"]), 4),
                "l4_over_k3_goodput": round(float(r["sent_mbps_mean"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
                "k3_hystart": True,
            })
            comp_hs.append(c)
        if comp_hs:
            with open(IOTA_DIR / "iota_l4_vs_k3_hystart.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(comp_hs[0].keys()))
                w.writeheader(); w.writerows(comp_hs)
            (IOTA_DIR / "iota_l4_vs_k3_hystart.json").write_text(json.dumps(comp_hs, ensure_ascii=False, indent=2), encoding="utf-8")

        # HyStart + ACK-train (negative result: the ACK-train fires on paced bursts)
        comp_hsat = []
        for r in l4:
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3_hsat.get(key)
            if k is None:
                continue
            comp_hsat.append({
                "cc": r["cc"], "gap_s": key[1],
                "l4_sent_mbps": round(float(r["sent_mbps_mean"]), 2),
                "l4_recv_mbps": round(float(r["recv_mbps_mean"]), 2),
                "l4_retrans_ratio": round(float(r["retrans_ratio_mean"]), 4),
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "l4_over_k3_goodput": round(float(r["sent_mbps_mean"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
                "k3_delivery_ratio": _fmt_gp(k["delivery_ratio"]),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"], "k3_recoveries": k["recoveries"],
                "k3_final_cwnd_packets": round(float(k["final_cwnd_packets"]), 1),
            })
        if comp_hsat:
            with open(IOTA_DIR / "iota_l4_vs_k3_hsat.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(comp_hsat[0].keys()))
                w.writeheader(); w.writerows(comp_hsat)
            (IOTA_DIR / "iota_l4_vs_k3_hsat.json").write_text(json.dumps(comp_hsat, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- L4 quic (aioquic) vs K3 quic ------------------------------------------------------------
    qcomp = []
    q_path = L4_DIR / "l4_quic_summary.csv"
    if q_path.exists():
        ql4 = list(csv.DictReader(open(q_path, encoding="utf-8")))
        k3q = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows if r["protocol"] == "quic" and not r.get("hystart")}
        for r in ql4:
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3q.get(key)
            if k is None:
                continue
            qcomp.append({
                "cc": r["cc"], "gap_s": key[1],
                "l4_quic_mbps_2s": float(r["mbps_2s"]), "l4_quic_mbps_4s": float(r["mbps_4s"]),
                "l4_quic_bytes_2s_mb": float(r["bytes_2s_mb"]), "l4_quic_completion_s": r["completion_s"] or "",
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "l4_over_k3_goodput": round(float(r["mbps_2s"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
                "k3_delivery_ratio": _fmt_gp(k["delivery_ratio"]),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"], "k3_timeouts": k["timeouts"],
                "k3_latency_ms_p95": round(float(k["latency_ms_p95"]), 1),
            })
        if qcomp:
            with open(IOTA_DIR / "iota_l4_quic_vs_k3.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(qcomp[0].keys()))
                w.writeheader(); w.writerows(qcomp)
            (IOTA_DIR / "iota_l4_quic_vs_k3.json").write_text(json.dumps(qcomp, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- quiche (Rust, has BBR) quic download vs K3 quic ------------------------------------------
    qucomp = []
    qq_path = L4_DIR / "l4_quiche_summary.csv"
    if qq_path.exists():
        qq = list(csv.DictReader(open(qq_path, encoding="utf-8")))
        k3q2 = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows if r["protocol"] == "quic" and not r.get("hystart")}
        for r in qq:
            if str(r.get("hystart")).lower() not in ("true", "1"):
                continue
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3q2.get(key)
            if k is None:
                continue
            qucomp.append({
                "cc": r["cc"], "gap_s": key[1],
                "l4_quiche_mbps": float(r["mbps"]), "l4_quiche_elapsed_s": float(r["elapsed_s"]),
                "l4_quiche_payload_mb": round(float(r.get("response_bytes", 0)) / 1e6, 3),
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "l4_over_k3_goodput": round(float(r["mbps"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"], "k3_timeouts": k["timeouts"],
            })
        if qucomp:
            with open(IOTA_DIR / "iota_l4_quiche_vs_k3.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(qucomp[0].keys()))
                w.writeheader(); w.writerows(qucomp)
            (IOTA_DIR / "iota_l4_quiche_vs_k3.json").write_text(json.dumps(qucomp, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- quiche POST upload (client sends; same direction as the slice) vs K3 quic ---------------
    qupost = []
    qp_path = L4_DIR / "l4_quiche_post_summary.csv"
    if qp_path.exists():
        qp = list(csv.DictReader(open(qp_path, encoding="utf-8")))
        k3q3 = {(r["cc"], round(float(r["gap_s"]), 2)): r for r in rows if r["protocol"] == "quic" and not r.get("hystart")}
        for r in qp:
            key = (r["cc"], round(float(r["gap_s"]), 2))
            k = k3q3.get(key)
            if k is None:
                continue
            qupost.append({
                "cc": r["cc"], "gap_s": key[1],
                "l4_quiche_post_mbps": float(r["mbps"]), "l4_quiche_post_elapsed_s": float(r["elapsed_s"]),
                "k3_goodput_gbps": _fmt_gp(k["goodput_gbps"]),
                "k3_goodput_mbps": round(float(k["goodput_gbps"]) * 1000.0, 2),
                "l4_over_k3_goodput": round(float(r["mbps"]) / max(float(k["goodput_gbps"]) * 1000.0, 1e-9), 3),
                "k3_retransmission_ratio": _fmt_gp(k["retransmission_ratio"]),
                "k3_queue_drops": k["queue_drops"], "k3_timeouts": k["timeouts"],
            })
        if qupost:
            with open(IOTA_DIR / "iota_l4_quiche_post_vs_k3.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(qupost[0].keys()))
                w.writeheader(); w.writerows(qupost)
            (IOTA_DIR / "iota_l4_quiche_post_vs_k3.json").write_text(json.dumps(qupost, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{'variant':<22}{'gp':>8}{'deliv':>7}{'retr':>7}{'p95':>8}{'t/o':>4}{'rec':>4}")
    for r in rows:
        print(f"{r['variant']:<22}{r['goodput_gbps']:8.4f}{r['delivery_ratio']:7.3f}{r['retransmission_ratio']:7.3f}"
              f"{r['latency_ms_p95']:8.1f}{r['timeouts']:4d}{r['recoveries']:4d}")
    if comp:
        for title, table in (("L4 vs K3 (hystart=False)", comp), ("L4 vs K3 (hystart=True)", comp_hs),
                             ("L4 vs K3 (hystart + ACK-train; negative result)", comp_hsat)):
            if not table:
                continue
            print(f"\n{title}\n{'cc':<6}{'gap':>5}{'L4 sent':>9}{'L4 recv':>9}{'K3 gp':>8}{'L4/K3':>7}{'L4 retr%':>9}{'K3 retr%':>9}{'K3 drops':>9}")
            for c in table:
                print(f"{c['cc']:<6}{c['gap_s']:5.2f}{c['l4_sent_mbps']:9.1f}{c['l4_recv_mbps']:9.1f}"
                      f"{c['k3_goodput_mbps']:8.1f}{c['l4_over_k3_goodput']:7.2f}{100*c['l4_retrans_ratio']:9.1f}"
                      f"{100*c['k3_retransmission_ratio']:9.1f}{c['k3_queue_drops']:9d}")
    if qcomp:
        print(f"\nL4 quic (aioquic) vs K3 quic\n{'cc':<6}{'gap':>5}{'L4 Mb/s@2s':>11}{'K3 gp Mb/s':>11}{'L4/K3':>7}{'K3 retr%':>9}{'K3 drops':>9}")
        for c in qcomp:
            print(f"{c['cc']:<6}{c['gap_s']:5.2f}{c['l4_quic_mbps_2s']:11.1f}{c['k3_goodput_mbps']:11.1f}"
                  f"{c['l4_over_k3_goodput']:7.2f}{100 * c['k3_retransmission_ratio']:9.1f}{c['k3_queue_drops']:9d}")
    if qucomp:
        print(f"\nL4 quiche (Rust, HyStart++ on) vs K3 quic\n{'cc':<6}{'gap':>5}{'L4 Mb/s':>9}{'elapsed s':>10}{'K3 gp Mb/s':>11}{'L4/K3':>7}")
        for c in qucomp:
            print(f"{c['cc']:<6}{c['gap_s']:5.2f}{c['l4_quiche_mbps']:9.1f}{c['l4_quiche_elapsed_s']:10.3f}"
                  f"{c['k3_goodput_mbps']:11.1f}{c['l4_over_k3_goodput']:7.2f}")
    if qupost:
        print(f"\nL4 quiche POST upload (client sends, hop0 first) vs K3 quic\n{'cc':<6}{'gap':>5}{'L4 Mb/s':>9}{'elapsed s':>10}{'K3 gp Mb/s':>11}{'L4/K3':>7}")
        for c in qupost:
            print(f"{c['cc']:<6}{c['gap_s']:5.2f}{c['l4_quiche_post_mbps']:9.1f}{c['l4_quiche_post_elapsed_s']:10.3f}"
                  f"{c['k3_goodput_mbps']:11.1f}{c['l4_over_k3_goodput']:7.2f}")
    print(f"[aggregate] wrote {IOTA_DIR / 'iota_k3.csv'} ({len(rows)} rows)"
          + (f", {IOTA_DIR / 'iota_l4_vs_k3.csv'} ({len(comp)} rows)" if comp else ""))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run_p3_iota.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--variant", required=True); r.set_defaults(func=cmd_run)
    a = sub.add_parser("all"); a.add_argument("--budget-s", dest="budget_s", type=float, default=0.0)
    a.set_defaults(func=cmd_all)
    sub.add_parser("aggregate").set_defaults(func=cmd_aggregate)
    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
