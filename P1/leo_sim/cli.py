"""LEO-Sim P1 command line interface."""
from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np
import pandas as pd

from .api import serve
from .config import P1_ROOT, build_world, load_scenario, world_summary
from .tle import (
    batch_vs_direct_check,
    load_tle_snapshot,
    snapshot_summary,
    validate_sgp4_reference,
)
from .topology import TopologyEngine
from .viz import (
    make_dashboard,
    plot_contact_hist,
    plot_ground_tracks,
    plot_tle_stats,
    plot_world_snapshot,
)


def _default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(type(o))


def _write_json(path: str | Path | None, obj: dict):
    if not path:
        return
    p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=_default), encoding="utf-8")


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=_default))


_ARRAY_KEYS = {"pos_ecef", "lat_deg", "lon_deg", "alt_km", "sat_names", "edge_u", "edge_v", "edge_kind", "edge_shell", "term_u", "term_v", "range_km", "clearance_km", "omega_deg_s", "delay_ms", "valid", "rate_gbps", "ground", "visible_count"}


def _snap_summary(snap: dict) -> dict:
    return {k: v for k, v in snap.items() if k not in _ARRAY_KEYS}


def _ground_default(args, world) -> bool:
    if getattr(args, "ground", None) is not None:
        return bool(args.ground)
    return world.catalog.n_sats <= 20000


def cmd_tle_info(args):
    cat, manifest = load_tle_snapshot(args.manifest, epoch=args.epoch, max_sats=args.max_sats)
    out = {
        "summary": snapshot_summary(cat),
        "sgp4_reference_validation": validate_sgp4_reference(),
        "batch_vs_direct": batch_vs_direct_check(cat, 0.0, 100),
    }
    _write_json(args.out, out)
    _print(out)


def cmd_snapshot(args):
    sc = load_scenario(args.config)
    world = build_world(sc)
    ground = _ground_default(args, world)
    write_csv = bool(args.write_csv)
    snap = world.engine.snapshot(float(args.t), include_ground=ground, include_arrays=write_csv)
    out = {
        "scenario": world_summary(world),
        "snapshot": _snap_summary(snap),
    }
    if args.out_prefix:
        prefix = Path(args.out_prefix); prefix.parent.mkdir(parents=True, exist_ok=True)
        _write_json(prefix.with_suffix(".summary.json") if prefix.suffix == "" else Path(str(prefix) + ".summary.json"), out)
        if write_csv:
            sats = pd.DataFrame({
                "sat_idx": np.arange(snap["n_sats"]),
                "sat_name": snap["sat_names"],
                "lat_deg": snap["lat_deg"], "lon_deg": snap["lon_deg"], "alt_km": snap["alt_km"],
            })
            sats.to_csv(str(prefix) + ".sats.csv", index=False)
            valid = snap["valid"]
            edges = pd.DataFrame({
                "edge_idx": np.where(valid)[0], "u": snap["edge_u"][valid], "v": snap["edge_v"][valid],
                "u_name": snap["sat_names"][snap["edge_u"][valid]], "v_name": snap["sat_names"][snap["edge_v"][valid]],
                "kind": snap["edge_kind"][valid], "shell_index": snap["edge_shell"][valid],
                "range_km": snap["range_km"][valid], "delay_ms": snap["delay_ms"][valid],
                "omega_deg_s": snap["omega_deg_s"][valid], "rate_gbps": snap["rate_gbps"][valid],
                "term_u": snap["term_u"][valid], "term_v": snap["term_v"][valid],
            })
            edges.to_csv(str(prefix) + ".isl_active.csv", index=False)
            if snap["ground"] is not None:
                g = snap["ground"]
                gs = world.ground_stations
                gdf = pd.DataFrame({
                    "gs_id": [gs[int(i)].id for i in g["gs_idx"]], "gs_name": [gs[int(i)].name for i in g["gs_idx"]],
                    "sat_idx": g["sat_idx"], "sat_name": [str(snap["sat_names"][int(i)]) for i in g["sat_idx"]],
                    "elev_deg": g["elev_deg"], "range_km": g["range_km"], "delay_ms": g["delay_ms"], "rate_gbps": g["rate_gbps"],
                })
                gdf.to_csv(str(prefix) + ".ground_links.csv", index=False)
    _print(out)


def cmd_contacts(args):
    sc = load_scenario(args.config)
    world = build_world(sc)
    ground = _ground_default(args, world)
    r = world.engine.contact_intervals(
        duration_s=args.duration, step_s=args.step, include_ground=ground, include_isl=not args.no_isl
    )
    out = {
        "scenario_id": sc.get("scenario_id"),
        "duration_s": r["duration_s"], "step_s": r["step_s"], "n_steps": r["n_steps"],
        "isl_summary": r["isl_summary"], "ground_summary": r["ground_summary"],
        "wall_time_s": r["wall_time_s"], "ground_computed": bool(ground),
    }
    if args.out_prefix:
        prefix = Path(args.out_prefix); prefix.parent.mkdir(parents=True, exist_ok=True)
        _write_json(Path(str(prefix) + ".summary.json"), out)
        if len(r["isl"]):
            r["isl"].to_csv(str(prefix) + ".isl_contacts.csv", index=False)
        if len(r["ground"]):
            r["ground"].to_csv(str(prefix) + ".ground_contacts.csv", index=False)
    _print(out)


def cmd_tle_analyze(args):
    sc = load_scenario(args.config)
    world = build_world(sc, build_edges=False)
    cat = world.catalog
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    recs = []
    for r in cat.records:
        recs.append({
            "satnum": r.satnum, "name": r.name, "epoch_utc": r.epoch_utc.isoformat(),
            "tle_age_days": (cat.epoch - r.epoch_utc).total_seconds() / 86400.0,
            "inclination_deg": r.inclination_deg, "raan_deg": r.raan_deg, "eccentricity": r.eccentricity,
            "mean_motion_rev_day": r.mean_motion_rev_day, "alt_proxy_km": r.semi_major_km - 6371.0,
            "perigee_km": r.perigee_km, "apogee_km": r.apogee_km,
        })
    pd.DataFrame(recs).to_csv(outdir / "tle_records.csv", index=False)
    summary = snapshot_summary(cat)
    out = {
        "summary": summary,
        "sgp4_reference_validation": validate_sgp4_reference(),
        "batch_vs_direct": batch_vs_direct_check(cat, 0.0, 100),
        "plots": {},
    }
    out["plots"]["tle_stats"] = plot_tle_stats(cat, outdir / "tle_stats.png")
    _write_json(outdir / "tle_summary.json", out)
    _print(out)


def cmd_visualize(args):
    sc = load_scenario(args.config)
    world = build_world(sc)
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    ground = _ground_default(args, world)
    snap = world.engine.snapshot(float(args.t), include_ground=ground, include_arrays=True)
    sid = sc.get("scenario_id", "scenario")
    png = plot_world_snapshot(snap, world, outdir / f"{sid}_snapshot_t{int(float(args.t))}.png")
    images = [(Path(png).name, "Topology snapshot: satellites, active ISL edges, and ground stations (equirectangular lat/lon projection).")]
    plots = {"snapshot": png}
    if world.catalog.source == "tle":
        p2 = plot_tle_stats(world.catalog, outdir / "tle_stats.png")
        images.append((Path(p2).name, "Real-TLE snapshot statistics: proxy altitude/inclination/TLE age."))
        plots["tle_stats"] = p2
    if args.tracks:
        p3 = plot_ground_tracks(world, outdir / f"{sid}_tracks.png", duration_s=args.track_duration, step_s=args.track_step)
        images.append((Path(p3).name, "Ground tracks of sampled satellites and ground stations."))
        plots["ground_tracks"] = p3
    stats = {
        "n_sats": snap["n_sats"],
        "n_active_isl": snap["isl_stats"]["n_active"],
        "active_capacity_tbps": snap["isl_stats"]["active_capacity_tbps"],
        "mean_degree": snap["isl_stats"]["mean_degree"],
        "zero_degree_sats": snap["isl_stats"]["zero_degree_sats"],
    }
    if snap["gs_stats"]:
        stats.update({"ground_links": snap["gs_stats"]["n_links"], "feeder_capacity_tbps": snap["gs_stats"]["feeder_capacity_tbps"]})
        plots["stats"] = str(outdir / "snapshot_summary.json")
        _write_json(outdir / "snapshot_summary.json", {"scenario": world_summary(world), "snapshot": _snap_summary(snap)})
    html_path = make_dashboard(
        outdir, f"LEO-Sim P1 · {sid}",
        "P1 可视化：真实 TLE / 合成 Walker 星座的终端受限激光 ISL 拓扑快照。所有数值为 P1 原型输出，保真度边界见 README 与阶段报告。",
        images, stats,
    )
    out = {"plots": plots, "dashboard": html_path}
    _write_json(outdir / "viz_manifest.json", out)
    _print(out)


def cmd_serve(args):
    world = build_world(load_scenario(args.config))
    serve(world, host=args.host, port=args.port)


def _bench_one(world, repeats: int, t_step: float = 60.0, contact_duration: float = 600.0, contact_step: float = 10.0, do_contacts: bool = True) -> dict:
    times = []
    n_active = None
    for i in range(repeats + 1):
        t0 = time.perf_counter()
        snap = world.engine.snapshot(i * t_step, include_ground=False, include_arrays=True)
        dt = time.perf_counter() - t0
        if i > 0:
            times.append(dt)
        n_active = snap["isl_stats"]["n_active"]
    out = {
        "snapshot_s": {"repeats": repeats, "mean": float(np.mean(times)), "min": float(np.min(times)), "max": float(np.max(times)),
                       "snapshots_per_s": float(1.0 / np.mean(times)), "n_active_at_last": int(n_active)},
    }
    if do_contacts:
        t0 = time.perf_counter()
        r = world.engine.contact_intervals(duration_s=contact_duration, step_s=contact_step, include_ground=False, include_isl=True)
        dt = time.perf_counter() - t0
        out["contacts"] = {
            "duration_s": contact_duration, "step_s": contact_step, "wall_time_s": float(dt),
            "n_contacts": r["isl_summary"]["n_contacts"], "n_edges": world.edges.n_edges,
        }
        # optional 1-hour coarse benchmark (only if not too large)
        if contact_duration <= 600 and world.edges.n_edges <= 250000:
            t0 = time.perf_counter()
            r2 = world.engine.contact_intervals(duration_s=3600, step_s=30, include_ground=False, include_isl=True)
            dt2 = time.perf_counter() - t0
            out["contacts_1h_30s"] = {
                "duration_s": 3600, "step_s": 30, "wall_time_s": float(dt2),
                "n_contacts": r2["isl_summary"]["n_contacts"], "n_edges": world.edges.n_edges,
                "mean_duration_s": r2["isl_summary"]["mean_duration_s"],
                "p95_duration_s": r2["isl_summary"]["p95_duration_s"],
                "by_kind": r2["isl_summary"]["by_kind"],
            }
    out["max_rss_mb"] = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0)
    return out


def cmd_benchmark(args):
    sc = load_scenario(args.config)
    t0 = time.perf_counter()
    world = build_world(sc)
    build_s = time.perf_counter() - t0
    out = {
        "scenario": world_summary(world),
        "build_world_s": float(build_s),
        "results": _bench_one(world, repeats=args.repeats, contact_duration=args.contact_duration, contact_step=args.contact_step, do_contacts=not args.no_contacts),
    }
    _write_json(args.out, out)
    _print(out)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leo-sim-p1", description="LEO-Sim P1: orbit, real-TLE pipeline, terminal-constrained topology")
    sub = p.add_subparsers(dest="cmd", required=True)

    q = sub.add_parser("tle-info", help="inspect and validate a frozen TLE snapshot")
    q.add_argument("--manifest", required=True)
    q.add_argument("--epoch", default=None)
    q.add_argument("--max-sats", type=int, default=None)
    q.add_argument("--out", default=None)
    q.set_defaults(func=cmd_tle_info)

    q = sub.add_parser("snapshot", help="compute a topology snapshot at time t")
    q.add_argument("--config", required=True)
    q.add_argument("--t", type=float, default=0.0)
    g = q.add_mutually_exclusive_group()
    g.add_argument("--ground", dest="ground", action="store_true")
    g.add_argument("--no-ground", dest="ground", action="store_false")
    q.set_defaults(ground=None)
    q.add_argument("--write-csv", action="store_true")
    q.add_argument("--out-prefix", default=None)
    q.set_defaults(func=cmd_snapshot)

    q = sub.add_parser("contacts", help="compute ISL/ground contact intervals")
    q.add_argument("--config", required=True)
    q.add_argument("--duration", type=float, default=None)
    q.add_argument("--step", type=float, default=None)
    g = q.add_mutually_exclusive_group()
    g.add_argument("--ground", dest="ground", action="store_true")
    g.add_argument("--no-ground", dest="ground", action="store_false")
    q.set_defaults(ground=None)
    q.add_argument("--no-isl", action="store_true")
    q.add_argument("--out-prefix", default=None)
    q.set_defaults(func=cmd_contacts)

    q = sub.add_parser("tle-analyze", help="analyze a real TLE snapshot and write CSV/plots")
    q.add_argument("--config", required=True)
    q.add_argument("--outdir", required=True)
    q.set_defaults(func=cmd_tle_analyze)

    q = sub.add_parser("visualize", help="render snapshot PNG and HTML dashboard")
    q.add_argument("--config", required=True)
    q.add_argument("--t", type=float, default=0.0)
    q.add_argument("--outdir", required=True)
    g = q.add_mutually_exclusive_group()
    g.add_argument("--ground", dest="ground", action="store_true")
    g.add_argument("--no-ground", dest="ground", action="store_false")
    q.set_defaults(ground=None)
    q.add_argument("--tracks", action="store_true")
    q.add_argument("--track-duration", type=float, default=1800.0)
    q.add_argument("--track-step", type=float, default=30.0)
    q.set_defaults(func=cmd_visualize)

    q = sub.add_parser("serve", help="serve topology query API")
    q.add_argument("--config", required=True)
    q.add_argument("--host", default="127.0.0.1")
    q.add_argument("--port", type=int, default=8080)
    q.set_defaults(func=cmd_serve)

    q = sub.add_parser("benchmark", help="benchmark snapshot and contact generation")
    q.add_argument("--config", required=True)
    q.add_argument("--repeats", type=int, default=5)
    q.add_argument("--contact-duration", type=float, default=600.0)
    q.add_argument("--contact-step", type=float, default=10.0)
    q.add_argument("--no-contacts", action="store_true")
    q.add_argument("--out", default=None)
    q.set_defaults(func=cmd_benchmark)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
