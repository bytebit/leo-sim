#!/usr/bin/env python3
"""Routing-epoch sweep: build P2/results_beta/subepoch/epoch_sweep.{csv,json,png}.

Reads the comparison.csv files produced by `leo_p2.cli compare` at several routing epochs:
  S1 (1,584 sats, 380 OD, 600 s window): 15 / 30 / 60 / 120 s  (results_beta/subepoch/s1_epoch*, results/s1_compare)
  S6 full TLE (10,532 sats, 870 OD, 120 s window): 15 / 30 / 60 / 120 s (results_beta/subepoch/s6_120_epoch*)

Use for PC (routing scalability / control-plane cost): compute time and path quality vs epoch length.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / "results_beta" / "subepoch"
OUT = BASE

SCENARIOS = {
    "s1_1584": {
        "label": "S1 (1,584 sats, 380 OD, 600 s)",
        "runs": {15: BASE / "s1_epoch15", 30: BASE / "s1_epoch30",
                 60: ROOT / "results" / "s1_compare", 120: BASE / "s1_epoch120"},
    },
    "s6_full_tle": {
        "label": "S6 full TLE (10,532 sats, 870 OD, 120 s)",
        "runs": {15: BASE / "s6_120_epoch15", 30: BASE / "s6_120_epoch30",
                 60: BASE / "s6_120_epoch60", 120: BASE / "s6_120_epoch120"},
    },
}
KEEP = ["protocol", "routing_epochs", "n_sats", "od_pairs", "avg_hops", "latency_ms_mean",
        "max_util", "loss_prob_mean", "delivery_ratio", "compute_time_s", "peak_queue_mb"]


def build_table() -> pd.DataFrame:
    rows = []
    for scen, info in SCENARIOS.items():
        for epoch_s, d in sorted(info["runs"].items()):
            f = d / "comparison.csv"
            if not f.exists():
                print(f"[skip] {f} missing")
                continue
            df = pd.read_csv(f)
            for _, r in df.iterrows():
                row = {"scenario": scen, "epoch_s": epoch_s}
                for k in KEEP:
                    row[k] = r[k] if k in df.columns else None
                row["compute_per_epoch_s"] = round(float(r["compute_time_s"]) / max(1.0, float(r["routing_epochs"])), 4)
                rows.append(row)
    return pd.DataFrame(rows)


def make_figure(df: pd.DataFrame) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), dpi=150)
    colors = {"s1_1584": "#1f77b4", "s6_full_tle": "#d62728"}
    names = {"s1_1584": "S1 (1,584 sats)", "s6_full_tle": "S6 full TLE (10,532 sats)"}

    ax = axes[0]
    for scen in SCENARIOS:
        for proto, ls in (("sp", "-"), ("cgr_lite", "--"), ("hierls", ":")):
            s = df[(df.scenario == scen) & (df.protocol == proto)].sort_values("epoch_s")
            if s.empty:
                continue
            ax.plot(s.epoch_s, s.compute_time_s, ls, marker="o", ms=4, color=colors[scen],
                    label=f"{names[scen]} · {proto}")
    ax.set_xscale("log", base=2)
    ax.set_yscale("log")
    ax.set_xticks([15, 30, 60, 120])
    ax.set_xticklabels(["15", "30", "60", "120"])
    ax.set_xlabel("routing epoch (s)")
    ax.set_ylabel("route-computation time (s, full window)")
    ax.set_title("(a) Routing compute cost vs epoch length")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=7)

    ax = axes[1]
    for scen in SCENARIOS:
        for proto, ls in (("sp", "-"), ("hierls", ":")):
            s = df[(df.scenario == scen) & (df.protocol == proto)].sort_values("epoch_s")
            if s.empty:
                continue
            ax.plot(s.epoch_s, s.latency_ms_mean, ls, marker="s", ms=4,
                    color=colors[scen], label=f"{names[scen]} · {proto}")
    ax.set_xscale("log", base=2)
    ax.set_xticks([15, 30, 60, 120])
    ax.set_xticklabels(["15", "30", "60", "120"])
    ax.set_xlabel("routing epoch (s)")
    ax.set_ylabel("demand-weighted mean latency (ms)")
    ax.set_title("(b) Path quality vs epoch length (flat: < 2 % spread)")
    ax.grid(True, alpha=0.3)
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "epoch_sweep.png", dpi=150)
    plt.close(fig)


def main() -> int:
    df = build_table()
    df.to_csv(OUT / "epoch_sweep.csv", index=False)
    df.to_json(OUT / "epoch_sweep.json", orient="records", indent=2)
    make_figure(df)
    piv = df.pivot_table(index=["scenario", "protocol"], columns="epoch_s", values=["compute_time_s", "latency_ms_mean"])
    print(piv.round(3).to_string())
    print(f"[epoch_sweep] wrote {OUT / 'epoch_sweep.csv'} ({len(df)} rows), epoch_sweep.json, epoch_sweep.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
