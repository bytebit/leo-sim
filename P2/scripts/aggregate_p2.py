"""Collect P2 protocol summaries into one CSV/JSON + comparison plots + HTML dashboard."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results"
VIZ = RES / "viz"
VIZ.mkdir(parents=True, exist_ok=True)

SOURCES = {
    "S1_1.6k": RES / "s1_compare",
    "S4_50k": RES / "s4_50k",
    "S5_100k": RES / "s5_100k",
    "S6_TLE": RES / "s6_tle",
    "S4_50k_failure": RES / "s4_50k_failure",
}
KEYS = ["scenario_id", "protocol", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps",
        "avg_hops", "fallback_fraction", "avg_sr_header_bytes", "latency_ms_mean", "latency_ms_p95_step_mean",
        "loss_prob_mean", "delivery_ratio", "throughput_gbps_mean", "max_util", "avg_util",
        "peak_queue_mb", "peak_loss_rate_gbps", "bottleneck_kind_mode", "bottleneck_load_mean_gbps",
        "bottleneck_cap_mean_gbps", "compute_time_s", "routing_epochs"]

rows = []
for scen, folder in SOURCES.items():
    if not folder.exists():
        continue
    for p in sorted(folder.rglob("*_summary.json")):
        if p.name.endswith("pretty.json"):
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        row = {"scenario": scen}
        for k in KEYS:
            if k in d:
                row[k] = d[k]
        rows.append(row)
df = pd.DataFrame(rows)
df.to_csv(RES / "comparison_all.csv", index=False)
(RES / "comparison_all.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
print(df[["scenario", "protocol", "n_sats", "n_flows", "avg_hops", "fallback_fraction", "latency_ms_mean", "loss_prob_mean", "delivery_ratio", "max_util", "compute_time_s"]].round(3).to_string(index=False))


def bar_panel(scen_name: str, out_png: Path):
    sub = df[df["scenario"] == scen_name].copy()
    if sub.empty:
        return None
    sub = sub.sort_values("latency_ms_mean")
    metrics = [("latency_ms_mean", "Mean latency (ms)"), ("loss_prob_mean", "Loss probability"),
               ("avg_hops", "Avg path hops"), ("max_util", "Max link utilisation")]
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.2), dpi=150)
    colors = ["#1f5fbf", "#2a9d8f", "#e76f51", "#8e7dbe", "#495057"]
    for ax, (col, title) in zip(axes.ravel(), metrics):
        vals = sub[col].astype(float).to_numpy()
        labels = sub["protocol"].tolist()
        ax.bar(labels, vals, color=[colors[i % len(colors)] for i in range(len(labels))], alpha=0.9)
        ax.set_title(title, fontsize=10)
        ax.grid(axis="y", alpha=0.3)
        ax.tick_params(axis="x", rotation=20, labelsize=9)
        for i, v in enumerate(vals):
            ax.text(i, v, f"{v:.2f}" if abs(v) < 10 else f"{v:.1f}", ha="center", va="bottom", fontsize=8)
    fig.suptitle(f"P2 flow-level routing comparison · {scen_name}", fontsize=12)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)
    return out_png


plots = {}
for scen in ["S1_1.6k", "S4_50k", "S5_100k", "S6_TLE"]:
    p = bar_panel(scen, VIZ / f"{scen}_routing.png")
    if p:
        plots[scen] = p.name

# latency/loss time series for S4 SP vs load-aware (if steps CSV exist)
fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), dpi=150)
for proto, color in [("sp", "#1f5fbf"), ("load_aware", "#2a9d8f"), ("hierls", "#e76f51")]:
    p = RES / "s4_50k" / proto / f"{proto}_steps.csv"
    if p.exists():
        st = pd.read_csv(p)
        axes[0].plot(st["t_s"], st["avg_latency_ms"], label=proto, color=color, linewidth=1.8)
        axes[1].plot(st["t_s"], st["loss_prob"] * 100.0, label=proto, color=color, linewidth=1.8)
axes[0].set_title("S4 50k: mean latency over time"); axes[0].set_xlabel("t (s)"); axes[0].set_ylabel("ms"); axes[0].grid(alpha=0.3); axes[0].legend(fontsize=8)
axes[1].set_title("S4 50k: loss probability over time"); axes[1].set_xlabel("t (s)"); axes[1].set_ylabel("%"); axes[1].grid(alpha=0.3); axes[1].legend(fontsize=8)
fig.tight_layout(); fig.savefig(VIZ / "S4_50k_timeseries.png", bbox_inches="tight"); plt.close(fig)
plots["S4_50k_timeseries"] = "S4_50k_timeseries.png"

# HTML dashboard
cards = []
for scen in ["S1_1.6k", "S4_50k", "S5_100k", "S6_TLE"]:
    sub = df[df["scenario"] == scen]
    if sub.empty:
        continue
    best = sub.sort_values("latency_ms_mean").iloc[0]
    cards.append((f"{scen}: best latency", f"{best['protocol']} · {best['latency_ms_mean']:.1f} ms"))
    cards.append((f"{scen}: best delivery", f"{sub.sort_values('delivery_ratio', ascending=False).iloc[0]['protocol']} · {sub['delivery_ratio'].max()*100:.1f}%"))

img_tags = "".join(f'<figure><img src="{p}" alt="{k}"><figcaption>{k}</figcaption></figure>' for k, p in plots.items())
cards_html = "".join(f'<div class="card"><div class="k">{k}</div><div class="v">{v}</div></div>' for k, v in cards)
table_cols = ["scenario", "protocol", "n_sats", "n_flows", "avg_hops", "fallback_fraction", "latency_ms_mean",
              "loss_prob_mean", "delivery_ratio", "max_util", "compute_time_s"]
tbl = df[table_cols].copy()
for c in ["fallback_fraction", "loss_prob_mean", "delivery_ratio"]:
    tbl[c] = (tbl[c].astype(float) * 100).round(2).astype(str) + "%"
for c in ["avg_hops", "latency_ms_mean", "max_util", "compute_time_s"]:
    tbl[c] = tbl[c].astype(float).round(2)
html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>LEO-Sim P2 · 流级路由对比看板</title><style>
body{{margin:0;background:#f4f6f9;color:#17212b;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.5}}
header{{background:linear-gradient(120deg,#0d2b4e,#1f5fbf);color:#fff;padding:26px 34px}} header h1{{margin:0 0 6px;font-size:24px}} header p{{margin:0;opacity:.9;max-width:1100px}}
main{{max-width:1300px;margin:22px auto;padding:0 20px 40px}} .cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin-bottom:18px}}
.card{{background:#fff;border:1px solid #dde4ec;border-radius:10px;padding:12px 14px}} .card .k{{font-size:12px;color:#5b6775}} .card .v{{font-size:18px;font-weight:650}}
figure{{margin:0 0 18px;background:#fff;border:1px solid #dde4ec;border-radius:10px;padding:10px}} figure img{{width:100%;height:auto;display:block}} figcaption{{color:#5b6775;font-size:13px;padding:6px 4px 2px}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:13px;border:1px solid #dde4ec}} th,td{{padding:7px 9px;border-bottom:1px solid #e6ebf2;text-align:right}} th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){{text-align:left}} th{{background:#edf2f8;position:sticky;top:0}}
.note{{background:#fff8e6;border:1px solid #f0d58c;border-radius:8px;padding:10px 14px;color:#6b4f00;font-size:13px;margin:16px 0}}
</style></head><body><header><h1>LEO-Sim P2 · 流级路由对比看板</h1><p>流级引擎 alpha：单机流体队列 + 组合卫星/地面站图 + SP / SRv6 / LoadAware / HierLS / GeoGrid。结果为 P2-alpha 目标硬件前的小规模与 50k/100k 压力输出；模型边界见 README 与 docs/P2_阶段报告.md。</p></header>
<main><div class="cards">{cards_html}</div>{img_tags}
<h2>汇总表</h2>{tbl.to_html(index=False, escape=False)}
<div class="note">P2-alpha 边界：地面站按“每站最多 4 条跨壳层逻辑馈电链路、每条链路容量=单链路×天线数”的简化模型，未强制共享节点总容量；无 ECMP（除 LoadAware 间接分流）；接触区间/时变以 routing epoch 离散更新；GeoGrid 为 ECEF 贪心 + SP 回退；100k 仅跑 SP / LoadAware / HierLS 三协议。</div>
</main></body></html>"""
(VIZ / "index.html").write_text(html, encoding="utf-8")
print("dashboard", VIZ / "index.html")
