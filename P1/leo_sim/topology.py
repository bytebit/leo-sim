"""Terminal-constrained topology snapshots and contact intervals."""
from __future__ import annotations

from dataclasses import dataclass
import math
import time as _time

import numpy as np
import pandas as pd

from .edges import EdgeSet
from .link_budget import LinkBudget
from .geometry import (
    C_KM_S,
    R_E_MEAN_KM,
    ecef_to_geodetic,
    geodetic_to_ecef,
    geodetic_up,
    isl_observables,
    look_angles,
    rate_for_range,
)
from .timeutil import datetime_to_jd, eci_to_ecef


@dataclass
class GroundStation:
    id: str
    name: str
    lat_deg: float
    lon_deg: float
    alt_km: float = 0.0
    elevation_mask_deg: float = 10.0
    antennas: int = 4
    feeder_capacity_gbps: float = 20.0
    max_range_km: float | None = None

    @classmethod
    def from_dict(cls, d: dict, index: int = 0) -> "GroundStation":
        return cls(
            id=str(d.get("id", f"GS{index:03d}")),
            name=str(d.get("name", d.get("id", f"GS{index:03d}"))),
            lat_deg=float(d["lat_deg"]),
            lon_deg=float(d["lon_deg"]),
            alt_km=float(d.get("alt_km", 0.0)),
            elevation_mask_deg=float(d.get("elevation_mask_deg", 10.0)),
            antennas=int(d.get("antennas", 4)),
            feeder_capacity_gbps=float(d.get("feeder_capacity_gbps", 20.0)),
            max_range_km=float(d["max_range_km"]) if d.get("max_range_km") is not None else None,
        )


class TopologyEngine:
    def __init__(
        self,
        scenario: dict,
        catalog,
        edges: EdgeSet,
        ground_stations: list[GroundStation],
        isl_config: dict,
    ):
        self.scenario = scenario
        self.catalog = catalog
        self.edges = edges
        self.ground_stations = list(ground_stations)
        self.isl = dict(isl_config)
        self.max_range_km = float(isl_config["max_range_km"])
        self.clearance_floor = R_E_MEAN_KM + float(isl_config.get("atmosphere_clearance_km", 100.0))
        self.max_tracking = float(isl_config.get("max_tracking_rate_deg_s", 1.0))
        self.acquisition_s = float(isl_config.get("acquisition_s", 5.0))
        self.rate_profile = list(isl_config.get("rate_profile", []))
        # optional parametric link-budget rate model ("rate_model: link_budget" + "link_budget: {...}")
        self.rate_model = str(isl_config.get("rate_model", "profile")).lower()
        self.link_budget = (LinkBudget.from_dict(isl_config.get("link_budget"))
                            if self.rate_model == "link_budget" else None)
        if self.ground_stations:
            self.gs_ecef = np.asarray([geodetic_to_ecef(g.lat_deg, g.lon_deg, g.alt_km) for g in self.ground_stations])
            self.gs_up = np.asarray([geodetic_up(g.lat_deg, g.lon_deg) for g in self.ground_stations])
        else:
            self.gs_ecef = np.zeros((0, 3))
            self.gs_up = np.zeros((0, 3))

    # ---------- single-time ISL evaluation ----------
    def isl_state(self, t_s: float) -> tuple[np.ndarray, np.ndarray, dict, np.ndarray, np.ndarray]:
        pos, vel = self.catalog.positions_velocities(t_s)
        e = self.edges
        obs = isl_observables(pos, vel, e.u, e.v)
        valid = (
            (obs["range_km"] <= self.max_range_km)
            & (obs["clearance_km"] > self.clearance_floor)
            & (obs["omega_deg_s"] <= self.max_tracking)
        )
        rate = self._rates(obs["range_km"])
        rate = np.where(valid, rate, 0.0)
        return pos, vel, obs, valid, rate

    def _rates(self, range_km):
        """ISL rate vs range: configured profile (default) or the parametric link budget."""
        if self.link_budget is not None:
            return self.link_budget.capacity_gbps(range_km)
        return rate_for_range(range_km, self.rate_profile)

    def satellite_ecef(self, t_s: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        pos_eci, _ = self.catalog.positions_velocities(t_s)
        jd = self.catalog.epoch_jd + float(t_s) / 86400.0
        pos_ecef = eci_to_ecef(pos_eci, jd)
        lat, lon, alt = ecef_to_geodetic(pos_ecef)
        return pos_ecef, lat, lon, alt

    # ---------- ground links at one time ----------
    def _ground_links_at(self, pos_ecef: np.ndarray, policy: str | None = None) -> tuple[dict, np.ndarray]:
        policy = policy or self.scenario.get("ground_stations", {}).get("link_policy", "top_elevation")
        n_sats = len(pos_ecef)
        rows = {"gs_idx": [], "sat_idx": [], "elev_deg": [], "range_km": [], "delay_ms": [], "rate_gbps": []}
        visible_count = np.zeros(len(self.ground_stations), dtype=np.int32)
        for gi, gs in enumerate(self.ground_stations):
            el, rng = look_angles(pos_ecef, self.gs_ecef[gi], self.gs_up[gi])
            vis = el >= gs.elevation_mask_deg
            if gs.max_range_km is not None:
                vis &= rng <= gs.max_range_km
            vis_idx = np.where(vis)[0]
            visible_count[gi] = len(vis_idx)
            if len(vis_idx) == 0:
                continue
            if gs.antennas > 0 and len(vis_idx) > gs.antennas and policy == "top_elevation":
                order = np.argsort(-el[vis_idx], kind="stable")[: gs.antennas]
                chosen = vis_idx[order]
            else:
                chosen = vis_idx
            for si in chosen:
                rows["gs_idx"].append(gi)
                rows["sat_idx"].append(int(si))
                rows["elev_deg"].append(float(el[si]))
                rows["range_km"].append(float(rng[si]))
                rows["delay_ms"].append(float(rng[si]) / C_KM_S * 1000.0)
                rows["rate_gbps"].append(float(gs.feeder_capacity_gbps))
        out = {k: np.asarray(v, dtype=np.int64 if k in {"gs_idx", "sat_idx"} else np.float64) for k, v in rows.items()}
        return out, visible_count

    # ---------- snapshot ----------
    def snapshot(self, t_s: float = 0.0, include_ground: bool = True, include_arrays: bool = True) -> dict:
        t0 = _time.perf_counter()
        pos_eci, vel = self.catalog.positions_velocities(t_s)
        jd = self.catalog.epoch_jd + float(t_s) / 86400.0
        pos_ecef = eci_to_ecef(pos_eci, jd)
        lat, lon, alt = ecef_to_geodetic(pos_ecef)
        obs = isl_observables(pos_eci, vel, self.edges.u, self.edges.v)
        valid = (
            (obs["range_km"] <= self.max_range_km)
            & (obs["clearance_km"] > self.clearance_floor)
            & (obs["omega_deg_s"] <= self.max_tracking)
        )
        rate = self._rates(obs["range_km"])
        rate = np.where(valid, rate, 0.0)
        active_idx = np.where(valid)[0]

        deg = np.zeros(self.catalog.n_sats, dtype=np.int32)
        if len(active_idx):
            np.add.at(deg, self.edges.u[active_idx], 1)
            np.add.at(deg, self.edges.v[active_idx], 1)
        active_kind = self.edges.kind[active_idx]
        isl_stats = {
            "n_candidates": int(self.edges.n_edges),
            "n_active": int(len(active_idx)),
            "active_fraction": float(len(active_idx) / self.edges.n_edges) if self.edges.n_edges else 0.0,
            "active_by_kind": {str(k): int(np.sum(active_kind == k)) for k in sorted(set(self.edges.kind.tolist()))},
            "mean_degree": float(deg.mean()) if len(deg) else 0.0,
            "max_degree": int(deg.max()) if len(deg) else 0,
            "zero_degree_sats": int(np.sum(deg == 0)),
            "active_rate_gbps_sum": float(np.sum(rate[active_idx])) if len(active_idx) else 0.0,
            "active_capacity_tbps": float(np.sum(rate[active_idx]) / 1000.0) if len(active_idx) else 0.0,
        }
        if len(active_idx):
            isl_stats.update({
                "range_km_p50": float(np.percentile(obs["range_km"][active_idx], 50)),
                "range_km_p95": float(np.percentile(obs["range_km"][active_idx], 95)),
                "delay_ms_p50": float(np.percentile(obs["delay_ms"][active_idx], 50)),
                "delay_ms_p95": float(np.percentile(obs["delay_ms"][active_idx], 95)),
                "omega_deg_s_p95": float(np.percentile(obs["omega_deg_s"][active_idx], 95)),
            })

        ground = None
        gs_stats = None
        if include_ground and len(self.ground_stations):
            ground, visible_count = self._ground_links_at(pos_ecef)
            gs_stats = {
                "n_gs": len(self.ground_stations),
                "n_links": int(len(ground["sat_idx"])),
                "visible_sats_per_gs_mean": float(visible_count.mean()),
                "visible_sats_per_gs_max": int(visible_count.max()) if len(visible_count) else 0,
                "gs_with_zero_links": int(np.sum(np.bincount(ground["gs_idx"], minlength=len(self.ground_stations)) == 0))
                if len(ground["gs_idx"]) else len(self.ground_stations),
                "feeder_capacity_tbps": float(np.sum(ground["rate_gbps"]) / 1000.0) if len(ground["rate_gbps"]) else 0.0,
            }

        out = {
            "t_s": float(t_s),
            "epoch_utc": self.catalog.epoch.isoformat(),
            "n_sats": int(self.catalog.n_sats),
            "source": self.catalog.source,
            "isl_stats": isl_stats,
            "gs_stats": gs_stats,
            "wall_time_ms": float((_time.perf_counter() - t0) * 1000.0),
        }
        if include_arrays:
            out.update({
                "pos_ecef": pos_ecef,
                "lat_deg": lat,
                "lon_deg": lon,
                "alt_km": alt,
                "sat_names": self.catalog.sat_names,
                "edge_u": self.edges.u,
                "edge_v": self.edges.v,
                "edge_kind": self.edges.kind,
                "edge_shell": self.edges.shell_index,
                "term_u": self.edges.term_u,
                "term_v": self.edges.term_v,
                "range_km": obs["range_km"],
                "clearance_km": obs["clearance_km"],
                "omega_deg_s": obs["omega_deg_s"],
                "delay_ms": obs["delay_ms"],
                "valid": valid,
                "rate_gbps": rate,
                "ground": ground,
                "visible_count": visible_count if (include_ground and len(self.ground_stations)) else None,
            })
        return out

    # ---------- contacts ----------
    @staticmethod
    def _close_contact(start: float, end: float, acq: float, mean_range: float | None, rate: float | None, delay: float | None) -> dict | None:
        up_start = start + acq
        if end - up_start <= 1e-9:
            return None
        return {
            "geometry_start_s": float(start),
            "geometry_end_s": float(end),
            "up_start_s": float(up_start),
            "up_end_s": float(end),
            "duration_s": float(end - up_start),
            "mean_range_km": (float(mean_range) if mean_range is not None else np.nan),
            "mean_delay_ms": (float(delay) if delay is not None else np.nan),
            "rate_gbps": (float(rate) if rate is not None else np.nan),
        }

    def contact_intervals(
        self,
        duration_s: float | None = None,
        step_s: float | None = None,
        include_ground: bool = True,
        include_isl: bool = True,
        max_ground_sats_check: int = 20000,
    ) -> dict:
        """Compute ISL and optionally ground-station contact intervals.

        ISL contacts are geometry-valid intervals shortened by acquisition_s.
        Ground contacts follow the top-elevation antenna selection policy.
        """
        duration_s = float(self.scenario.get("duration_s", 600.0) if duration_s is None else duration_s)
        step_s = float(self.scenario.get("contact_step_s", 10.0) if step_s is None else step_s)
        if step_s <= 0:
            raise ValueError("step_s must be positive")
        n = int(math.floor(duration_s / step_s + 1e-9)) + 1
        times = np.arange(n, dtype=np.float64) * step_s
        t0 = _time.perf_counter()
        isl_rows: list[dict] = []
        isl_summary = None
        if include_isl:
            e = self.edges
            E = e.n_edges
            open_start = np.full(E, np.nan, dtype=np.float64)
            sum_range = np.zeros(E, dtype=np.float64)
            cnt = np.zeros(E, dtype=np.int64)
            prev = np.zeros(E, dtype=bool)
            isl_sum_start = _time.perf_counter()
            for ti, t in enumerate(times):
                _, _, obs, valid, _ = self.isl_state(float(t))
                up = valid & ~prev
                down = (~valid) & prev
                if up.any():
                    open_start[up] = t
                    sum_range[up] = 0.0
                    cnt[up] = 0
                if valid.any():
                    sum_range[valid] += obs["range_km"][valid]
                    cnt[valid] += 1
                if down.any():
                    for ei in np.where(down)[0]:
                        mr = sum_range[ei] / max(int(cnt[ei]), 1)
                        rec = self._close_contact(
                            open_start[ei], float(t), self.acquisition_s, mr,
                            float(self._rates(np.asarray([mr]))[0]),
                            mr / C_KM_S * 1000.0,
                        )
                        if rec is not None:
                            rec.update({
                                "edge_idx": int(ei), "u": int(e.u[ei]), "v": int(e.v[ei]), "kind": str(e.kind[ei]),
                                "shell_index": int(e.shell_index[ei]), "term_u": int(e.term_u[ei]), "term_v": int(e.term_v[ei]),
                                "right_censored": False,
                            })
                            isl_rows.append(rec)
                        open_start[ei] = np.nan
                prev = valid
            # close intervals still open at the end
            for ei in np.where(prev)[0]:
                end = float(times[-1])
                mr = sum_range[ei] / max(int(cnt[ei]), 1)
                rec = self._close_contact(
                    open_start[ei], end, self.acquisition_s, mr,
                    float(self._rates(np.asarray([mr]))[0]),
                    mr / C_KM_S * 1000.0,
                )
                if rec is not None:
                    rec.update({
                        "edge_idx": int(ei), "u": int(e.u[ei]), "v": int(e.v[ei]), "kind": str(e.kind[ei]),
                        "shell_index": int(e.shell_index[ei]), "term_u": int(e.term_u[ei]), "term_v": int(e.term_v[ei]),
                        "right_censored": True,
                    })
                    isl_rows.append(rec)
            isl_elapsed = _time.perf_counter() - isl_sum_start
            df_isl = pd.DataFrame(isl_rows)
            if len(df_isl):
                df_isl = df_isl.sort_values(["up_start_s", "u", "v"], kind="stable").reset_index(drop=True)
            isl_summary = {
                "n_contacts": int(len(df_isl)),
                "n_edges_with_contact": int(df_isl["edge_idx"].nunique()) if len(df_isl) else 0,
                "mean_duration_s": float(df_isl["duration_s"].mean()) if len(df_isl) else 0.0,
                "p50_duration_s": float(df_isl["duration_s"].quantile(0.5)) if len(df_isl) else 0.0,
                "p95_duration_s": float(df_isl["duration_s"].quantile(0.95)) if len(df_isl) else 0.0,
                "by_kind": {str(k): int(v) for k, v in df_isl["kind"].value_counts().to_dict().items()} if len(df_isl) else {},
                "wall_time_s": float(isl_elapsed),
            }
        else:
            df_isl = pd.DataFrame()
            isl_summary = {"n_contacts": 0}

        df_gs = pd.DataFrame()
        gs_summary = None
        if include_ground and len(self.ground_stations):
            if self.catalog.n_sats > max_ground_sats_check:
                raise ValueError(
                    f"ground contact computation is capped at {max_ground_sats_check} satellites; "
                    "disable ground for this stress run or use snapshot-only ground links"
                )
            gs_rows: list[dict] = []
            open_g: dict[tuple[int, int], dict] = {}
            gs_start = _time.perf_counter()
            for t in times:
                pos_ecef, _, _, _ = self.satellite_ecef(float(t))
                for gi, gs in enumerate(self.ground_stations):
                    el, rng = look_angles(pos_ecef, self.gs_ecef[gi], self.gs_up[gi])
                    vis = el >= gs.elevation_mask_deg
                    if gs.max_range_km is not None:
                        vis &= rng <= gs.max_range_km
                    vis_idx = np.where(vis)[0]
                    if len(vis_idx) == 0:
                        selected: list[int] = []
                    elif gs.antennas > 0 and len(vis_idx) > gs.antennas:
                        order = np.argsort(-el[vis_idx], kind="stable")[: gs.antennas]
                        selected = [int(x) for x in vis_idx[order]]
                    else:
                        selected = [int(x) for x in vis_idx]
                    selected_set = set(selected)
                    # close links for this GS that are no longer selected
                    for key in [k for k in open_g if k[0] == gi and k[1] not in selected_set]:
                        st = open_g.pop(key)
                        if t - st["start"] <= 1e-9:
                            continue
                        gs_rows.append({
                            "gs_idx": gi, "gs_id": gs.id, "gs_name": gs.name, "sat_idx": key[1],
                            "start_s": float(st["start"]), "end_s": float(t), "duration_s": float(t - st["start"]),
                            "mean_elev_deg": float(st["sum_el"] / max(st["cnt"], 1)),
                            "mean_range_km": float(st["sum_range"] / max(st["cnt"], 1)),
                            "rate_gbps": float(gs.feeder_capacity_gbps),
                        })
                    for si in selected:
                        key = (gi, si)
                        if key not in open_g:
                            open_g[key] = {"start": float(t), "sum_el": 0.0, "sum_range": 0.0, "cnt": 0}
                        rec = open_g[key]
                        rec["sum_el"] += float(el[si])
                        rec["sum_range"] += float(rng[si])
                        rec["cnt"] += 1
            end = float(times[-1])
            for (gi, si), st in open_g.items():
                if end - st["start"] <= 1e-9:
                    continue
                gs = self.ground_stations[gi]
                gs_rows.append({
                    "gs_idx": gi, "gs_id": gs.id, "gs_name": gs.name, "sat_idx": si,
                    "start_s": float(st["start"]), "end_s": end, "duration_s": float(end - st["start"]),
                    "mean_elev_deg": float(st["sum_el"] / max(st["cnt"], 1)),
                    "mean_range_km": float(st["sum_range"] / max(st["cnt"], 1)),
                    "rate_gbps": float(gs.feeder_capacity_gbps),
                })
            df_gs = pd.DataFrame(gs_rows)
            if len(df_gs):
                df_gs = df_gs.sort_values(["start_s", "gs_idx", "sat_idx"], kind="stable").reset_index(drop=True)
            gs_summary = {
                "n_contacts": int(len(df_gs)),
                "n_gs_with_contact": int(df_gs["gs_idx"].nunique()) if len(df_gs) else 0,
                "mean_duration_s": float(df_gs["duration_s"].mean()) if len(df_gs) else 0.0,
                "p50_duration_s": float(df_gs["duration_s"].quantile(0.5)) if len(df_gs) else 0.0,
                "p95_duration_s": float(df_gs["duration_s"].quantile(0.95)) if len(df_gs) else 0.0,
                "handovers_per_gs": float(len(df_gs) / max(len(self.ground_stations), 1)),
                "wall_time_s": float(_time.perf_counter() - gs_start),
            }

        return {
            "duration_s": duration_s,
            "step_s": step_s,
            "n_steps": n,
            "isl": df_isl,
            "ground": df_gs,
            "isl_summary": isl_summary,
            "ground_summary": gs_summary,
            "wall_time_s": float(_time.perf_counter() - t0),
        }
