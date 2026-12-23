#!/usr/bin/env python3
"""Parse the L4 replay results collected on the root host (iperf3 JSON + ss TCP-info traces).

Input : results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/raw/
          iperf3_<cc>_gap<g>_r<rep>.json   -- iperf3 -c ... -t 2 -w 1M --json
          traj_<cc>_gap<g>.txt             -- `ss -tin` samples every ~50 ms during a run
Output: l4_reps.csv, l4_summary.csv, l4_cwnd_trajectory.csv, l4_summary.json (same directory)

Conventions:
  sent_mbps     = iperf3 end.sum_sent.bits_per_second / 1e6    (bytes written to the socket / 2 s)
  recv_mbps     = iperf3 end.sum_received.bits_per_second / 1e6 (counted at the server during 2 s)
  retrans_ratio = retransmits / (retransmits + sent_bytes / mss)   (iperf3 retransmits, TCP_INFO)
  cwnd_pkts     = ss "cwnd:" (could be a huge value when ssthresh is unset; reported as-is)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = P3_ROOT / "results_l4_replay" / "s1_maxdemand_gap0.25" / "host_run_2026-12-23"
BOTTLENECK_KBIT = 57444.0   # hop 6 (egress GS) residual from manifest.json


def _parse_reps(raw: Path):
    rows = []
    for f in sorted(raw.glob("iperf3_*.json")):
        m = re.match(r"iperf3_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)_r(?P<rep>\d+)\.json", f.name)
        if not m:
            continue
        d = json.loads(f.read_text())
        e = d.get("end", {})
        s, r = e.get("sum_sent", {}), e.get("sum_received", {})
        mss = d.get("start", {}).get("tcp_mss_default") or 1448
        ints = [it["sum"]["bits_per_second"] / 1e6 for it in d.get("intervals", [])]
        retr = int(s.get("retransmits", 0) or 0)
        segs = s.get("bytes", 0) / mss
        rows.append({
            "cc": m.group("cc"), "gap_s": float(m.group("gap")), "rep": int(m.group("rep")),
            "seconds": round(float(s.get("seconds", 0.0)), 4),
            "sent_bytes": int(s.get("bytes", 0)), "sent_mbps": round(s.get("bits_per_second", 0.0) / 1e6, 3),
            "recv_bytes": int(r.get("bytes", 0)), "recv_mbps": round(r.get("bits_per_second", 0.0) / 1e6, 3),
            "retransmits": retr, "mss": int(mss),
            "retrans_ratio": round(retr / (retr + segs), 5) if (retr + segs) > 0 else 0.0,
            "int1_mbps": round(ints[0], 2) if len(ints) > 0 else 0.0,
            "int2_mbps": round(ints[1], 2) if len(ints) > 1 else 0.0,
        })
    return rows


def _mean_sd(xs):
    if not xs:
        return 0.0, 0.0
    m = sum(xs) / len(xs)
    if len(xs) < 2:
        return m, 0.0
    sd = (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5
    return m, sd


_T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
         9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
         16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086, 21: 2.080, 22: 2.074,
         23: 2.069, 24: 2.064, 25: 2.060, 26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042}


def _ci95(xs):
    """Half-width of the 95% t-confidence interval for the mean (0 if fewer than 2 samples)."""
    n = len(xs)
    if n < 2:
        return 0.0
    m, sd = _mean_sd(xs)
    return _T975.get(n - 1, 1.96) * sd / (n ** 0.5)


def _summarise(reps):
    out = []
    keys = sorted({(r["cc"], r["gap_s"]) for r in reps})
    for cc, gap in keys:
        sel = [r for r in reps if r["cc"] == cc and r["gap_s"] == gap]
        row = {"cc": cc, "gap_s": gap, "n_reps": len(sel), "bottleneck_mbps": BOTTLENECK_KBIT / 1000.0}
        for col in ("sent_mbps", "recv_mbps", "retransmits", "retrans_ratio", "int1_mbps", "int2_mbps"):
            m, sd = _mean_sd([float(r[col]) for r in sel])
            row[f"{col}_mean"] = round(m, 4)
            if col not in ("int1_mbps", "int2_mbps"):
                row[f"{col}_sd"] = round(sd, 4)
                row[f"{col}_ci95"] = round(_ci95([float(r[col]) for r in sel]), 4)
        row["sent_frac_of_bottleneck"] = round(row["sent_mbps_mean"] / row["bottleneck_mbps"], 4)
        out.append(row)
    return out


_SOCK_START = re.compile(r"(?=0 \d+ 10\.0\.0\.1:\d+ 10\.0\.6\.2:5201)")


def _parse_traj(raw: Path):
    rows = []
    for f in sorted(raw.glob("traj_*.txt")):
        m = re.match(r"traj_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)\.txt", f.name)
        if not m:
            continue
        cc, gap = m.group("cc"), float(m.group("gap"))
        for line in f.read_text().splitlines():
            tm = re.search(r"T=([\d.]+)", line)
            if not tm:
                continue
            best, best_cwnd = None, -1
            for seg in _SOCK_START.split(line):
                cw = re.search(r" cwnd:(\d+)", seg)
                if cw and int(cw.group(1)) > best_cwnd:
                    best, best_cwnd = seg, int(cw.group(1))
            if best is None:
                continue
            g = lambda pat: re.search(pat, best)
            def num(pat, cast=float):
                mm = g(pat)
                return cast(mm.group(1)) if mm else None
            rows.append({
                "cc": cc, "gap_s": gap, "t_s": float(tm.group(1)),
                "cwnd_pkts": best_cwnd, "ssthresh_pkts": num(r" ssthresh:(\d+)", int),
                "rtt_ms": num(r" rtt:([\d.]+)"), "unacked": num(r" unacked:(\d+)", int),
                "retrans": num(r" retrans:(\d+)/", int) or 0, "lost": num(r" lost:(\d+)", int) or 0,
                "pacing_mbps": (num(r" pacing_rate (\d+)bps") or 0.0) / 1e6,
                "delivery_mbps": (num(r" delivery_rate (\d+)bps") or 0.0) / 1e6,
            })
    return rows


def _parse_qdisc(raw: Path):
    """Per-hop netem drop counters collected with `tc -s qdisc` around each iperf3 run."""
    rows = []
    qdir = raw / "qdisc"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("qdisc_*.txt")):
        m = re.match(r"qdisc_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)\.txt", f.name)
        if not m:
            continue
        for line in f.read_text().splitlines():
            mm = re.match(r"hop(\d+) dropped=(\d+) sent=(\d+)", line.strip())
            if mm:
                rows.append({"cc": m.group("cc"), "gap_s": float(m.group("gap")), "hop": int(mm.group(1)),
                             "dropped": int(mm.group(2)), "sent": int(mm.group(3))})
    return rows


QUIC_PAYLOAD_BYTES = 24 * 1024 * 1024     # quic_bulk.py default --payload-mb 24 (MiB)


def _parse_quic(raw: Path):
    """aioquic bulk-transfer replay: server-side (time, cumulative bytes received) samples."""
    rows = []
    qdir = raw / "raw_quic"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("server_*.json")):
        m = re.match(r"server_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)\.json", f.name)
        if not m:
            continue
        samples = json.loads(f.read_text()).get("samples", [])
        if not samples:
            continue

        def at(t):
            best = 0
            for tt, bb in samples:
                if tt <= t:
                    best = bb
            return best

        last_t, last_b = samples[-1]
        completion = None
        for tt, bb in samples:               # the final bytes may fall between samples: 99.5 % counts
            if bb >= 0.995 * QUIC_PAYLOAD_BYTES:
                completion = tt
                break
        rows.append({
            "cc": m.group("cc"), "gap_s": float(m.group("gap")),
            "payload_mb": round(QUIC_PAYLOAD_BYTES / 1e6, 3),
            "bytes_1s_mb": round(at(1.0) / 1e6, 3),
            "bytes_2s_mb": round(at(2.0) / 1e6, 3),
            "mbps_2s": round(at(2.0) * 8 / 2.0 / 1e6, 2),
            "bytes_4s_mb": round(at(4.0) / 1e6, 3),
            "mbps_4s": round(at(4.0) * 8 / 4.0 / 1e6, 2),
            "final_mb": round(last_b / 1e6, 3), "final_t_s": round(last_t, 3),
            "completion_s": round(completion, 3) if completion is not None else None,
            "mean_mbps_to_completion": round(QUIC_PAYLOAD_BYTES * 8 / completion / 1e6, 2) if completion else None,
        })
    return rows


def _parse_quic_reps(raw: Path):
    """aioquic repeats: per-run rows (rep 1 = original un-suffixed files, rep >= 2 = *_rN.json)."""
    rows = []
    qdir = raw / "raw_quic"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("server_*.json")):
        m = re.match(r"server_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)(?:_r(?P<rep>\d+))?\.json", f.name)
        if not m:
            continue
        samples = json.loads(f.read_text()).get("samples", [])
        if not samples:
            continue

        def at(t):
            best = 0
            for tt, bb in samples:
                if tt <= t:
                    best = bb
            return best

        completion = None
        for tt, bb in samples:
            if bb >= 0.995 * QUIC_PAYLOAD_BYTES:
                completion = tt
                break
        rows.append({"cc": m.group("cc"), "gap_s": float(m.group("gap")), "rep": int(m.group("rep") or 1),
                     "mbps_2s": round(at(2.0) * 8 / 2.0 / 1e6, 2),
                     "mbps_4s": round(at(4.0) * 8 / 4.0 / 1e6, 2),
                     "bytes_2s_mb": round(at(2.0) / 1e6, 3),
                     "completion_s": round(completion, 3) if completion is not None else None,
                     "mean_mbps_to_completion": (round(QUIC_PAYLOAD_BYTES * 8 / completion / 1e6, 2)
                                                 if completion else None)})
    return rows


def _summarise_quic_reps(rows):
    out = []
    for cc, gap in sorted({(r["cc"], r["gap_s"]) for r in rows}):
        sel = [r for r in rows if r["cc"] == cc and r["gap_s"] == gap]
        row = {"cc": cc, "gap_s": gap, "n_reps": len(sel)}
        for col in ("mbps_2s", "mbps_4s", "bytes_2s_mb", "completion_s", "mean_mbps_to_completion"):
            xs = [float(r[col]) for r in sel if r[col] is not None]
            m, sd = _mean_sd(xs)
            row[f"{col}_mean"] = round(m, 3)
            row[f"{col}_sd"] = round(sd, 3)
            row[f"{col}_ci95"] = round(_ci95(xs), 3)
            row[f"{col}_n"] = len(xs)
        out.append(row)
    return out


def _parse_qdisc_timeline(raw: Path):
    """First/last drop times per (cc, gap, hop) from the sampled `tc -s qdisc` timelines."""
    rows = []
    qdir = raw / "qdisc"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("timeline_*.csv")):
        m = re.match(r"timeline_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)\.csv", f.name)
        if not m:
            continue
        per_hop = {}
        for r in csv.DictReader(open(f, encoding="utf-8")):
            per_hop.setdefault(int(r["hop"]), []).append((float(r["t_s"]), int(r["dropped"])))
        for hop in sorted(per_hop):
            seq = per_hop[hop]
            first = last = None
            prev = 0
            for t, d in seq:
                if d > prev:
                    if first is None:
                        first = t
                    last = t
                    prev = d
            rows.append({"cc": m.group("cc"), "gap_s": float(m.group("gap")), "hop": hop,
                         "total_drops": prev, "first_drop_s": first, "last_drop_s": last,
                         "samples": len(seq)})
    return rows


def _parse_quiche_post(d: Path):
    """quiche POST upload (client sends 24 MiB; shaped direction = the slice path)."""
    rows = []
    qdir = d / "raw_quiche_post"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("quiche_post_*.txt")):
        m = re.match(r"quiche_post_(?P<cc>[a-z]+)_gap(?P<gap>[\d.]+)\.txt", f.name)
        if not m:
            continue
        lines = [ln.strip() for ln in f.read_text().splitlines() if ln.strip()]
        me = re.search(r"elapsed_s=([\d.]+)", lines[0]) if lines else None
        rc = re.search(r"rc=(-?\d+)", lines[0]) if lines else None
        if me is None:
            continue
        elapsed = float(me.group(1))
        size = int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else 0
        rows.append({"cc": m.group("cc"), "gap_s": float(m.group("gap")),
                     "rc": int(rc.group(1)) if rc else None,
                     "payload_bytes": size,
                     "completed": bool(rc and rc.group(1) == "0"),
                     "elapsed_s": round(elapsed, 3),
                     "mbps": round(size * 8.0 / elapsed / 1e6, 2) if elapsed > 0 and size else 0.0})
    return rows


def _parse_quiche(d: Path):
    """quiche (Rust) HTTP/3 download: one txt per run with rc / elapsed_s / response bytes."""
    rows = []
    qdir = d / "raw_quiche"
    if not qdir.exists():
        return rows
    for f in sorted(qdir.glob("quiche_*.txt")):
        m = re.match(r"quiche_(?P<cc>[a-z]+)(?P<nohs>_nohs)?_gap(?P<gap>[\d.]+)\.txt", f.name)
        if not m:
            continue
        lines = [ln.strip() for ln in f.read_text().splitlines() if ln.strip()]
        me = re.search(r"elapsed_s=([\d.]+)", lines[0]) if lines else None
        rc = re.search(r"rc=(-?\d+)", lines[0]) if lines else None
        if me is None:
            continue
        elapsed = float(me.group(1))
        size = int(lines[1]) if len(lines) > 1 and lines[1].isdigit() else 0
        rows.append({
            "cc": m.group("cc"), "gap_s": float(m.group("gap")),
            "hystart": not bool(m.group("nohs")),
            "rc": int(rc.group(1)) if rc else None,
            "response_bytes": size, "completed": bool(rc and rc.group(1) == "0" and size > 0),
            "elapsed_s": round(elapsed, 3),
            "mbps": round(size * 8.0 / elapsed / 1e6, 2) if elapsed > 0 and size else 0.0,
        })
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="parse_l4_replay.py")
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    a = ap.parse_args(argv)
    d = Path(a.dir)
    raw = d / "raw"
    reps = _parse_reps(raw)
    summary = _summarise(reps)
    traj = _parse_traj(raw)
    quic = _parse_quic(d)
    quic_reps = _parse_quic_reps(d)
    quic_rep_summary = _summarise_quic_reps(quic_reps)
    quiche = _parse_quiche(d)
    quiche_post = _parse_quiche_post(d)
    timeline = _parse_qdisc_timeline(raw)
    qdisc = _parse_qdisc(raw)
    if qdisc:
        tot = {}
        for q in qdisc:
            tot[(q["cc"], q["gap_s"])] = tot.get((q["cc"], q["gap_s"]), 0) + q["dropped"]
        for r in summary:
            r["qdisc_total_drops"] = tot.get((r["cc"], r["gap_s"]), 0)

    def write_csv(path, rows):
        if not rows:
            return
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)

    write_csv(d / "l4_reps.csv", reps)
    write_csv(d / "l4_summary.csv", summary)
    write_csv(d / "l4_cwnd_trajectory.csv", traj)
    write_csv(d / "l4_qdisc_drops.csv", qdisc)
    write_csv(d / "l4_quic_summary.csv", quic)
    write_csv(d / "l4_quic_reps.csv", quic_reps)
    write_csv(d / "l4_quic_repeats_summary.csv", quic_rep_summary)
    write_csv(d / "l4_quiche_summary.csv", quiche)
    write_csv(d / "l4_quiche_post_summary.csv", quiche_post)
    write_csv(d / "l4_qdisc_timeline.csv", timeline)
    (d / "l4_summary.json").write_text(json.dumps({"bottleneck_mbps": BOTTLENECK_KBIT / 1000.0,
                                                    "reps": reps, "summary": summary}, indent=2), encoding="utf-8")
    print(f"reps={len(reps)} summary={len(summary)} traj_samples={len(traj)} qdisc_rows={len(qdisc)} "
          f"quic_rows={len(quic)} quic_rep_rows={len(quic_reps)} quiche_rows={len(quiche)} -> {d}")
    hdr = f"{'cc':<6}{'gap':>5}{'sent Mbps':>10}{'recv Mbps':>10}{'retr':>8}{'int1':>8}{'int2':>8}{'drops':>7}"
    print(hdr)
    for r in summary:
        print(f"{r['cc']:<6}{r['gap_s']:5.2f}{r['sent_mbps_mean']:10.2f}{r['recv_mbps_mean']:10.2f}"
              f"{r['retransmits_mean']:8.1f}{r['int1_mbps_mean']:8.1f}{r['int2_mbps_mean']:8.1f}"
              f"{r.get('qdisc_total_drops', -1):7d}")
    if quic:
        print(f"{'quic cc':<8}{'gap':>5}{'MB@2s':>8}{'Mbps@2s':>9}{'Mbps@4s':>9}{'compl s':>9}{'mean Mbps':>10}")
        for r in quic:
            print(f"{r['cc']:<8}{r['gap_s']:5.2f}{r['bytes_2s_mb']:8.2f}{r['mbps_2s']:9.1f}{r['mbps_4s']:9.1f}"
                  f"{(r['completion_s'] if r['completion_s'] is not None else float('nan')):9.2f}"
                  f"{(r['mean_mbps_to_completion'] if r['mean_mbps_to_completion'] is not None else float('nan')):10.1f}")
    if quiche:
        print(f"{'quiche':<8}{'gap':>5}{'hystart':>8}{'elapsed s':>10}{'Mbps':>8}")
        for r in quiche:
            print(f"{r['cc']:<8}{r['gap_s']:5.2f}{str(r['hystart']):>8}{r['elapsed_s']:10.3f}{r['mbps']:8.1f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
