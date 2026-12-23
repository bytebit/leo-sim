"""Scenario loading and world assembly (catalog + edge set + ground stations + engine)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import math

import numpy as np
import yaml

from .edges import EdgeSet, build_tle_edges, build_walker_edges
from .orbit import WalkerConstellation, build_walker_catalog
from .timeutil import parse_utc
from .tle import TLEConstellation, load_tle_snapshot
from .topology import GroundStation, TopologyEngine

P1_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class World:
    scenario: dict
    catalog: WalkerConstellation | TLEConstellation
    edges: EdgeSet
    ground_stations: list[GroundStation]
    engine: TopologyEngine
    config_path: str = ""


def load_scenario(path: str | Path) -> dict:
    path = Path(path)
    if not path.is_absolute():
        candidate = (P1_ROOT / path)
        path = candidate if candidate.exists() else Path.cwd() / path
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"scenario {path} is not a mapping")
    data["_config_path"] = str(path.resolve())
    data.setdefault("epoch_utc", "2026-12-21T06:00:00Z")
    data.setdefault("duration_s", 600.0)
    data.setdefault("contact_step_s", 10.0)
    data.setdefault("terminals", {"count": 4})
    return data


def _fibonacci_stations(count: int, gs_cfg: dict) -> list[GroundStation]:
    """Quasi-uniform global ground stations (deterministic, avoids poles above ~80 deg)."""
    phase = float(gs_cfg.get("phase_deg", 15.0))
    golden = 137.50776405
    out = []
    for i in range(int(count)):
        z = 1.0 - 2.0 * (i + 0.5) / count
        z = float(np.clip(z * 0.985, -1.0, 1.0))
        lat = math.degrees(math.asin(z))
        lon = ((i * golden + phase + 180.0) % 360.0) - 180.0
        out.append(GroundStation.from_dict({
            "id": f"GS{i:03d}",
            "name": f"GS{i:03d}",
            "lat_deg": lat,
            "lon_deg": lon,
            "alt_km": float(gs_cfg.get("alt_km", 0.05)),
            "elevation_mask_deg": float(gs_cfg.get("elevation_mask_deg", 10.0)),
            "antennas": int(gs_cfg.get("antennas_per_station", gs_cfg.get("antennas", 4))),
            "feeder_capacity_gbps": float(gs_cfg.get("feeder_capacity_gbps", 20.0)),
        }, i))
    return out


def build_ground_stations(gs_cfg: dict) -> list[GroundStation]:
    items = gs_cfg.get("items")
    if items:
        return [GroundStation.from_dict(d, i) for i, d in enumerate(items)]
    count = int(gs_cfg.get("count", 0))
    if count <= 0:
        return []
    placement = str(gs_cfg.get("placement", "fibonacci")).lower()
    if placement in {"fibonacci", "stratified", "uniform"}:
        return _fibonacci_stations(count, gs_cfg)
    raise ValueError(f"unsupported ground station placement: {placement}")


def _resolve_tle_manifest(scenario: dict) -> Path:
    raw = Path(str(scenario["constellation"]["tle_snapshot"]))
    if raw.is_absolute():
        return raw
    for base in (P1_ROOT, Path(scenario["_config_path"]).parent, Path.cwd()):
        cand = base / raw
        if cand.exists():
            return cand.resolve()
    raise FileNotFoundError(f"TLE manifest not found: {raw}")


def build_world(scenario: dict, build_edges: bool = True) -> World:
    epoch: datetime = parse_utc(scenario.get("epoch_utc", "2026-12-21T06:00:00Z"))
    duration = float(scenario.get("duration_s", 600.0))
    con = scenario["constellation"]
    source = str(con.get("source", "walker")).lower()
    terminals = int(scenario.get("terminals", {}).get("count", 4))
    isl_cfg = dict(scenario.get("isl", {}))
    isl_cfg.setdefault("max_range_km", 5400.0)
    isl_cfg.setdefault("atmosphere_clearance_km", 100.0)
    isl_cfg.setdefault("max_tracking_rate_deg_s", 1.0)
    isl_cfg.setdefault("acquisition_s", 5.0)
    isl_cfg.setdefault("rate_profile", [{"max_range_km": 3000.0, "gbps": 200.0}, {"max_range_km": 5400.0, "gbps": 100.0}])

    if source == "tle":
        manifest_path = _resolve_tle_manifest(scenario)
        catalog, _ = load_tle_snapshot(
            manifest_path,
            epoch=con.get("epoch_utc", scenario.get("epoch_utc")),
            max_sats=con.get("max_sats"),
            name_prefix=con.get("name_prefix"),
            leo_only=bool(con.get("leo_only", True)),
        )
        if build_edges:
            sample_times = con.get("candidate_sample_times_s") or [0.0, duration / 2.0, duration]
            edges = build_tle_edges(
                catalog,
                sample_times_s=sample_times,
                terminals=terminals,
                max_range_km=float(isl_cfg["max_range_km"]),
                atmosphere_clearance_km=float(isl_cfg["atmosphere_clearance_km"]),
                max_tracking_rate_deg_s=float(isl_cfg["max_tracking_rate_deg_s"]),
                k_candidates=int(con.get("k_candidates", 8)),
                selector=str(con.get("selector", "mean_range")),
            )
        else:
            edges = EdgeSet(np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=object),
                            np.zeros(0, dtype=np.int16), np.zeros(0, dtype=np.int8), np.zeros(0, dtype=np.int8), {})
    elif source == "walker":
        catalog = build_walker_catalog(con["shells"], epoch=epoch, j2=bool(con.get("j2", True)))
        edges = build_walker_edges(catalog, terminals=terminals) if build_edges else EdgeSet(
            np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.int64), np.zeros(0, dtype=object),
            np.zeros(0, dtype=np.int16), np.zeros(0, dtype=np.int8), np.zeros(0, dtype=np.int8), {})
    else:
        raise ValueError(f"unknown constellation source: {source}")

    stations = build_ground_stations(scenario.get("ground_stations", {}))
    engine = TopologyEngine(scenario, catalog, edges, stations, isl_cfg)
    return World(scenario=scenario, catalog=catalog, edges=edges, ground_stations=stations, engine=engine,
                 config_path=scenario.get("_config_path", ""))


def world_summary(world: World) -> dict:
    cat = world.catalog
    return {
        "scenario_id": world.scenario.get("scenario_id", "unnamed"),
        "source": cat.source,
        "epoch_utc": cat.epoch.isoformat(),
        "n_sats": int(cat.n_sats),
        "n_shells": len(getattr(cat, "shells", [])) if cat.source == "walker" else 0,
        "n_ground_stations": len(world.ground_stations),
        "n_candidate_edges": int(world.edges.n_edges),
        "terminals": int(world.scenario.get("terminals", {}).get("count", 4)),
        "edge_meta": world.edges.meta,
        "isl": {
            "max_range_km": world.engine.max_range_km,
            "atmosphere_clearance_km": float(world.engine.clearance_floor - 6371.0),
            "max_tracking_rate_deg_s": world.engine.max_tracking,
            "acquisition_s": world.engine.acquisition_s,
            "rate_profile": world.engine.rate_profile,
        },
        "duration_s": float(world.scenario.get("duration_s", 600.0)),
        "contact_step_s": float(world.scenario.get("contact_step_s", 10.0)),
        "config_path": world.config_path,
    }
