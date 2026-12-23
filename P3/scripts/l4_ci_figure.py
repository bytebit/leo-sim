#!/usr/bin/env python3
"""PD figure: L4 (Linux TCP / aioquic) repeats with 95% CI vs the K3 abstraction.

Reads (after parse_l4_replay.py):
  results_l4_replay/s1_maxdemand_gap0.25/host_run_2026-12-23/l4_summary.csv        (TCP, n=12)
  .../l4_quic_repeats_summary.csv                                                  (aioquic, n=7)
  results_iota/iota_l4_vs_k3.csv                                                   (K3 TCP vs L4, best-effort)
  results_iota/iota_k3.csv                                                         (K3 QUIC reference)

Writes: .../l4_vs_k3_ci.png  (2x2: TCP goodput, TCP retrans, QUIC 2 s rate, ratio table is in CSV)
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

P3_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = P3_ROOT / "results_l4_replay" / "s1_maxdemand_gap0.25" / "host_run_2026-12-23"
IOTA_DIR = P3_ROOT / "results_iota"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="l4_ci_figure.py")
    ap.add_argument("--dir", default=str(DEFAULT_DIR))
    a = ap.parse_args(argv)
    d = Path(a.dir)

    s = pd.read_csv(d / "l4_summary.csv")
    k3t = pd.read_csv(IOTA_DIR / "iota_l4_vs_k3.csv")
    k3 = pd.read_csv(IOTA_DIR / "iota_k3.csv")

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ccs = [c for c in ("reno", "cubic", "bbr") if c in set(s.cc)]
    labels = [f"{c}\n{'no gap' if g == 0 else '+0.25 s gap'}" for c in ccs for g in (0.0, 0.25)]
    x = list(range(len(labels)))
    gapkey = [(c, g) for c in ccs for g in (0.0, 0.25)]

    def _sel(df, c, g, col):
        r = df[(df.cc == c) & (df.gap_s == g)]
        return float(r.iloc[0][col]) if len(r) else float("nan")

    fig, axes = plt.subplots(1, 3, figsize=(14.5, 4.3), dpi=150)

    ax = axes[0]
    sent = [_sel(s, c, g, "sent_mbps_mean") for c, g in gapkey]
    sent_ci = [_sel(s, c, g, "sent_mbps_ci95") for c, g in gapkey]
    recv = [_sel(s, c, g, "recv_mbps_mean") for c, g in gapkey]
    recv_ci = [_sel(s, c, g, "recv_mbps_ci95") for c, g in gapkey]
    w = 0.38
    ax.bar([v - w / 2 for v in x], sent, w, yerr=sent_ci, capsize=3, label="L4 TCP sent (mean ± 95% CI)", color="#1f77b4")
    ax.bar([v + w / 2 for v in x], recv, w, yerr=recv_ci, capsize=3, label="L4 TCP recv", color="#7fb3d5")
    k3g = [_sel(k3t, c, g, "k3_goodput_mbps") if len(k3t[(k3t.cc == c) & (k3t.gap_s == g)]) else float("nan") for c, g in gapkey]
    ax.plot(x, k3g, "D", color="#d62728", ms=7, label="K3 goodput (deterministic)")
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("Mbps (bottleneck 57.44)")
    ax.set_title("(a) TCP goodput: L4 repeats (n=12) vs K3")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)

    ax = axes[1]
    rr = [_sel(s, c, g, "retrans_ratio_mean") for c, g in gapkey]
    rr_ci = [_sel(s, c, g, "retrans_ratio_ci95") for c, g in gapkey]
    k3r = [_sel(k3t, c, g, "k3_retransmission_ratio") if len(k3t[(k3t.cc == c) & (k3t.gap_s == g)]) else float("nan") for c, g in gapkey]
    ax.bar(x, rr, 0.55, yerr=rr_ci, capsize=3, label="L4 retransmission ratio", color="#2ca02c")
    ax.plot(x, k3r, "D", color="#d62728", ms=7, label="K3 retransmission ratio")
    ax.set_xticks(x); ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("retransmitted / sent")
    ax.set_title("(b) Retransmission ratio: L4 vs K3")
    ax.legend(fontsize=7)
    ax.grid(axis="y", alpha=0.3)

    ax = axes[2]
    qs = d / "l4_quic_repeats_summary.csv"
    if qs.exists():
        q = pd.read_csv(qs)
        qcc = [c for c in ("reno", "cubic") if c in set(q.cc)]
        qlabels = [f"{c}\n{'no gap' if g == 0 else '+0.25 s gap'}" for c in qcc for g in (0.0, 0.25)]
        qx = list(range(len(qlabels)))
        vals = [_sel(q, c, g, "mbps_2s_mean") for c in qcc for g in (0.0, 0.25)]
        cis = [_sel(q, c, g, "mbps_2s_ci95") for c in qcc for g in (0.0, 0.25)]
        ax.bar(qx, vals, 0.55, yerr=cis, capsize=3, label="aioquic mbps@2s (mean ± 95% CI)", color="#9467bd")
        k3q = []
        for c in qcc:
            for g in (0.0, 0.25):
                v = k3[(k3.protocol == "quic") & (k3.cc == c) & (k3.gap_s == g) & (k3.variant.str.contains("hs") == False)]
                k3q.append(float(v.iloc[0]["goodput_gbps"]) * 1000.0 if len(v) else float("nan"))
        ax.plot(qx, k3q, "D", color="#d62728", ms=7, label="K3 QUIC goodput")
        ax.set_xticks(qx); ax.set_xticklabels(qlabels, fontsize=8)
        ax.set_ylabel("Mbps")
        ax.set_title("(c) QUIC: aioquic repeats (n=7) vs K3")
        ax.legend(fontsize=7)
        ax.grid(axis="y", alpha=0.3)
    else:
        ax.text(0.5, 0.5, "l4_quic_repeats_summary.csv not found", ha="center", va="center")
        ax.set_axis_off()

    fig.tight_layout()
    out = d / "l4_vs_k3_ci.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    print(f"[l4_ci_figure] wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
