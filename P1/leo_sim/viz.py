"""P1 visualization v0: matplotlib figures + static HTML dashboard (no external services)."""
from __future__ import annotations

import html
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import numpy as np
import pandas as pd


def _edge_segments(lon, lat, u, v, mask=None, max_edges=25000, rng=None):
    if mask is not None:
        u, v = u[mask], v[mask]
    if len(u) == 0:
        return []
    if len(u) > max_edges:
        rng = rng or np.random.default_rng(0)
        sel = rng.choice(len(u), size=max_edges, replace=False)
        u, v = u[sel], v[sel]
    lon1, lon2 = lon[u].copy(), lon[v].copy()
    lat1, lat2 = lat[u], lat[v]
    d = lon2 - lon1
    lon2 = np.where(d > 180.0, lon2 - 360.0, lon2)
    lon2 = np.where(d < -180.0, lon2 + 360.0, lon2)
    return [((lon1[i], lat1[i]), (lon2[i], lat2[i])) for i in range(len(u))]


def plot_world_snapshot(snap: dict, world, out_png: str | Path, title: str | None = None, max_sats: int = 25000, max_edges: int = 25000) -> str:
    out_png = Path(out_png)
    lon = np.asarray(snap["lon_deg"])
    lat = np.asarray(snap["lat_deg"])
    n = len(lon)
    rng = np.random.default_rng(0)
    if n > max_sats:
        sel = rng.choice(n, size=max_sats, replace=False)
        lon_s, lat_s = lon[sel], lat[sel]
    else:
        lon_s, lat_s = lon, lat
    fig, ax = plt.subplots(figsize=(12.5, 6.4), dpi=140)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("#f7f9fc")
    segs = _edge_segments(lon, lat, snap["edge_u"], snap["edge_v"], snap["valid"], max_edges=max_edges, rng=rng)
    if segs:
        ax.add_collection(LineCollection(segs, colors="#2a6fdb", linewidths=0.35, alpha=0.18, zorder=1))
    ax.scatter(lon_s, lat_s, s=2.2, c="#1f3b5c", alpha=0.55, linewidths=0, zorder=2, label=f"sats ({n:,})")
    if world.ground_stations:
        gs = world.ground_stations
        ax.scatter([g.lon_deg for g in gs], [g.lat_deg for g in gs], s=26, marker="^", c="#d9480f", edgecolors="white", linewidths=0.5, zorder=4, label=f"ground stations ({len(gs)})")
    ax.set_xlim(-180, 180)
    ax.set_ylim(-90, 90)
    ax.set_xticks(np.arange(-180, 181, 60))
    ax.set_yticks(np.arange(-90, 91, 30))
    ax.grid(color="#c9d3df", linewidth=0.5, alpha=0.7)
    ax.set_xlabel("Longitude (deg)")
    ax.set_ylabel("Latitude (deg)")
    st = snap["isl_stats"]
    title = title or f"{world.scenario.get('scenario_id', 'scenario')} @ t={snap['t_s']:.0f}s | active ISL {st['n_active']:,} / {st['n_candidates']:,} | mean degree {st['mean_degree']:.2f}"
    ax.set_title(title, fontsize=11)
    ax.legend(loc="lower left", fontsize=8, markerscale=2.2, framealpha=0.9)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)
    return str(out_png)


def plot_ground_tracks(world, out_png: str | Path, duration_s: float = 1800.0, step_s: float = 30.0, n_tracks: int = 12) -> str:
    out_png = Path(out_png)
    n = world.catalog.n_sats
    idx = np.linspace(0, n - 1, min(n_tracks, n), dtype=int)
    times = np.arange(0.0, duration_s + 1e-9, step_s)
    fig, ax = plt.subplots(figsize=(12.5, 6.4), dpi=140)
    ax.set_facecolor("#f7f9fc")
    for i in idx:
        lons, lats = [], []
        for t in times:
            lat, lon, _ = _sat_latlon_one(world, float(t), int(i))
            lons.append(lon)
            lats.append(lat)
        lons = np.asarray(lons); lats = np.asarray(lats)
        # split at dateline jumps
        cut = np.where(np.abs(np.diff(lons)) > 180.0)[0] + 1
        for a, b in zip(np.r_[0, cut], np.r_[cut, len(lons)]):
            if b - a > 1:
                ax.plot(lons[a:b], lats[a:b], linewidth=1.0, alpha=0.75)
        ax.scatter(lons[:1], lats[:1], s=10, marker="o")
    if world.ground_stations:
        gs = world.ground_stations
        ax.scatter([g.lon_deg for g in gs], [g.lat_deg for g in gs], s=24, marker="^", c="#d9480f", zorder=5, label="ground stations")
        ax.legend(loc="lower left", fontsize=8, markerscale=1.8)
    ax.set_xlim(-180, 180); ax.set_ylim(-90, 90)
    ax.set_xticks(np.arange(-180, 181, 60)); ax.set_yticks(np.arange(-90, 91, 30))
    ax.grid(color="#c9d3df", linewidth=0.5, alpha=0.7)
    ax.set_xlabel("Longitude (deg)"); ax.set_ylabel("Latitude (deg)")
    ax.set_title(f"{world.scenario.get('scenario_id', 'scenario')} ground tracks | {len(idx)} sats | {duration_s/60:.0f} min", fontsize=11)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)
    return str(out_png)


def _sat_latlon_one(world, t_s: float, sat_idx: int):
    pos, _ = world.catalog.positions_velocities(t_s)
    from .timeutil import eci_to_ecef
    from .geometry import ecef_to_geodetic
    ecef = eci_to_ecef(pos[sat_idx:sat_idx + 1], world.catalog.epoch_jd + t_s / 86400.0)
    lat, lon, alt = ecef_to_geodetic(ecef)
    return float(lat[0]), float(lon[0]), float(alt[0])


def plot_tle_stats(catalog, out_png: str | Path) -> str:
    out_png = Path(out_png)
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.3), dpi=140)
    ax = axes[0]
    sc = ax.scatter(catalog.alt_km, catalog.incl_deg, c=catalog.tle_age_days, s=5, cmap="viridis", alpha=0.7, linewidths=0)
    ax.set_xlabel("Proxy altitude (km)")
    ax.set_ylabel("Inclination (deg)")
    ax.set_title("Real TLE: altitude vs inclination")
    cb = fig.colorbar(sc, ax=ax, fraction=0.046, pad=0.03)
    cb.set_label("TLE age at epoch (days)")
    ax.grid(alpha=0.3)
    ax = axes[1]
    ax.hist(catalog.tle_age_days, bins=24, color="#2a6fdb", alpha=0.85)
    ax.set_xlabel("TLE age at scenario epoch (days)")
    ax.set_ylabel("Satellites")
    ax.set_title("TLE age distribution")
    ax.grid(alpha=0.3)
    ax = axes[2]
    ax.hist(catalog.alt_km, bins=40, color="#495057", alpha=0.85)
    ax.set_xlabel("Proxy altitude (km)")
    ax.set_ylabel("Satellites")
    ax.set_title("Altitude distribution")
    ax.grid(alpha=0.3)
    fig.suptitle(f"Real TLE snapshot: {catalog.snapshot_id} | N={catalog.n_sats:,}", fontsize=11)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)
    return str(out_png)


def plot_contact_hist(df: pd.DataFrame, out_png: str | Path, title: str) -> str:
    out_png = Path(out_png)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.0), dpi=140)
    ax = axes[0]
    dur = df["duration_s"].to_numpy() if len(df) else np.array([0.0])
    ax.hist(dur, bins=40, color="#2a6fdb", alpha=0.85)
    ax.set_xlabel("Contact duration (s)")
    ax.set_ylabel("Count")
    ax.set_title("Contact duration histogram")
    ax.grid(alpha=0.3)
    ax = axes[1]
    if len(df):
        x = np.sort(dur)
        y = np.arange(1, len(x) + 1) / len(x)
        ax.plot(x, y, color="#d9480f", linewidth=1.8)
    ax.set_xlabel("Contact duration (s)")
    ax.set_ylabel("CDF")
    ax.set_title("Contact duration CDF")
    ax.grid(alpha=0.3)
    fig.suptitle(title, fontsize=11)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, bbox_inches="tight")
    plt.close(fig)
    return str(out_png)


def make_dashboard(outdir: str | Path, title: str, intro: str, images: list[tuple[str, str]], stats: dict, links: list[tuple[str, str]] | None = None) -> str:
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True)
    cards = []
    for k, v in stats.items():
        if isinstance(v, (int, float)):
            val = f"{v:,.3f}" if isinstance(v, float) else f"{v:,}"
        else:
            val = html.escape(str(v))
        cards.append(f'<div class="card"><div class="k">{html.escape(str(k))}</div><div class="v">{val}</div></div>')
    imgs = []
    for fn, cap in images:
        imgs.append(f'<figure><img src="{html.escape(fn)}" alt="{html.escape(cap)}"><figcaption>{html.escape(cap)}</figcaption></figure>')
    lnks = "".join(f'<a href="{html.escape(h)}">{html.escape(t)}</a>' for t, h in (links or []))
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
:root{{--bg:#f4f6f9;--card:#fff;--ink:#17212b;--muted:#5b6775;--accent:#1f5fbf;}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.55}}
header{{background:linear-gradient(120deg,#0d2b4e,#1f5fbf);color:#fff;padding:28px 36px}}
header h1{{margin:0 0 6px;font-size:26px}} header p{{margin:0;opacity:.9;max-width:1100px}}
main{{max-width:1280px;margin:24px auto;padding:0 22px 40px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-bottom:22px}}
.card{{background:var(--card);border:1px solid #dde4ec;border-radius:10px;padding:12px 14px}}
.card .k{{color:var(--muted);font-size:12px}} .card .v{{font-size:20px;font-weight:650;margin-top:2px}}
figure{{margin:0 0 22px;background:var(--card);border:1px solid #dde4ec;border-radius:10px;padding:10px}}
figure img{{width:100%;height:auto;display:block;border-radius:6px}} figcaption{{color:var(--muted);font-size:13px;padding:8px 4px 2px}}
.links{{margin:14px 0;display:flex;flex-wrap:wrap;gap:10px}} .links a{{background:var(--card);border:1px solid #dde4ec;border-radius:8px;padding:8px 12px;color:var(--accent);text-decoration:none;font-size:13px}}
.note{{background:#fff8e6;border:1px solid #f0d58c;border-radius:8px;padding:10px 14px;color:#6b4f00;font-size:13px;margin:18px 0}}
</style></head><body>
<header><h1>{html.escape(title)}</h1><p>{html.escape(intro)}</p></header>
<main><div class="cards">{''.join(cards)}</div>
<div class="links">{lnks}</div>
{''.join(imgs)}
<div class="note">P1 边界：真实 TLE 场景使用 CelesTrak 快照的完整记录前缀（工具抓取在 1 MB 截断，共 5,952 条）；Walker 为合成星座；接触区间按离散时间步生成并扣除捕获时间；TLE 场景的激光邻居为采样时刻 k-NN 并集上的静态终端分配，动态重分配属于 P2。</div>
</main></body></html>"""
    p = outdir / "index.html"
    p.write_text(doc, encoding="utf-8")
    return str(p)
