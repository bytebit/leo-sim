"""Assemble P1 figures and a combined HTML dashboard from generated results."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pandas as pd

from leo_sim.viz import make_dashboard, plot_contact_hist

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
VIZ = RES / "viz"
VIZ.mkdir(parents=True, exist_ok=True)


def copy(src: Path, name: str) -> str:
    dst = VIZ / name
    if src.exists():
        shutil.copyfile(src, dst)
    return name


images = []
# S6 visuals
copy(RES / "viz_s6" / "s6_tle_starlink_snapshot_t0.png", "s6_tle_snapshot.png")
copy(RES / "viz_s6" / "tle_stats.png", "tle_stats.png")
images.append(("s6_tle_snapshot.png", "真实 TLE 场景 S6 @ t=0：5,952 颗在轨卫星、终端受限几何 ISL 与 50 个地面站（等距柱状投影）。"))
images.append(("tle_stats.png", "真实 TLE 快照统计：代理高度—倾角分布、TLE 年龄分布与高度分布。"))
# S1 visuals
copy(RES / "viz_s1" / "s1_starlink1_snapshot_t0.png", "s1_snapshot.png")
copy(RES / "viz_s1" / "s1_starlink1_tracks.png", "s1_tracks.png")
images.append(("s1_snapshot.png", "合成 Walker S1（1,584 星，550 km / 53°）@ t=0：2×T 条环形网格 ISL 全部可用。"))
images.append(("s1_tracks.png", "S1 抽样卫星 30 分钟星下点轨迹与 50 个地面站。"))

# Contact plots
p = RES / "contacts" / "s6_10min.isl_contacts.csv"
if p.exists():
    df = pd.read_csv(p)
    out = plot_contact_hist(df, VIZ / "s6_isl_contacts.png", f"S6 real TLE: ISL contacts in 600 s (n={len(df):,})")
    images.append(("s6_isl_contacts.png", "S6 真实 TLE 10 分钟窗口的 ISL 接触时长分布（离散 10 s 步长，扣除 5 s 捕获时间）。"))
p = RES / "contacts" / "s6_10min.ground_contacts.csv"
if p.exists():
    df = pd.read_csv(p)
    out = plot_contact_hist(df, VIZ / "s6_gs_contacts.png", f"S6 real TLE: ground-station contacts in 600 s (n={len(df):,})")
    images.append(("s6_gs_contacts.png", "S6 真实 TLE 10 分钟窗口的地面站接触时长分布（每站 4 副天线、10° 仰角门限）。"))
p = RES / "contacts" / "s1_90min.ground_contacts.csv"
if p.exists():
    df = pd.read_csv(p)
    out = plot_contact_hist(df, VIZ / "s1_gs_contacts.png", f"S1 Walker: ground-station contacts in 5400 s (n={len(df):,})")
    images.append(("s1_gs_contacts.png", "S1 合成星座 90 分钟窗口的地面站接触时长分布（50 站 × 4 天线）。"))

# Stats cards
cards = {}
bench_s5 = RES / "benchmark_s5_100k.json"
if bench_s5.exists():
    b = json.loads(bench_s5.read_text())
    r = b["results"]["snapshot_s"]
    cards["100k snapshot (mean)"] = f"{r['mean']*1000:.1f} ms ({r['snapshots_per_s']:.1f}/s)"
    cards["100k 1h contacts (30s step)"] = f"{b['results']['contacts_1h_30s']['wall_time_s']:.1f} s"
    cards["100k max RSS"] = f"{b['results']['max_rss_mb']:.0f} MB"
s6snap = RES / "snapshots" / "s6_tle_t0.summary.json"
if s6snap.exists():
    d = json.loads(s6snap.read_text())["snapshot"]
    cards["S6 real-TLE sats"] = d["n_sats"]
    cards["S6 active ISL"] = d["isl_stats"]["n_active"]
    cards["S6 mean degree"] = round(d["isl_stats"]["mean_degree"], 3)
s6c = RES / "contacts" / "s6_10min.summary.json"
if s6c.exists():
    d = json.loads(s6c.read_text())
    cards["S6 ISL contacts (10 min)"] = d["isl_summary"]["n_contacts"]
    cards["S6 GS contacts (10 min)"] = d["ground_summary"]["n_contacts"]
    cards["S6 GS handovers/station"] = round(d["ground_summary"]["handovers_per_gs"], 1)

links = [("S6 可视化目录（含 TLE 统计）", "../viz_s6/index.html"), ("S1 可视化目录", "../viz_s1/index.html"),
         ("TLE 分析 JSON", "../tle_analysis/tle_summary.json"), ("S6 接触汇总", "../contacts/s6_10min.summary.json"),
         ("100k 基准", "../benchmark_s5_100k.json")]
# build links with relative paths from results/viz
html = make_dashboard(
    VIZ, "LEO-Sim P1 · 阶段一结果看板",
    "轨道/拓扑底座 + 真实 TLE 管道 + 终端受限激光 ISL + 接触区间 + 100k 快照/接触基准。所有结果由 P1 代码在本机生成，边界与假设见 README 与 docs/P1_阶段报告.md。",
    images, cards, links=links,
)
print(html)
