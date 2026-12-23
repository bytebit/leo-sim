"""Earth geometry, ground-station look angles, and ISL link geometry."""
from __future__ import annotations

import numpy as np

R_E_MEAN_KM = 6371.0
R_E_EQ_KM = 6378.137
WGS84_F = 1.0 / 298.257223563
WGS84_E2 = WGS84_F * (2.0 - WGS84_F)
MU_KM3_S2 = 398600.4418
C_KM_S = 299792.458
J2 = 1.08262668e-3


def geodetic_to_ecef(lat_deg, lon_deg, alt_km=0.0) -> np.ndarray:
    lat = np.radians(np.asarray(lat_deg, dtype=np.float64))
    lon = np.radians(np.asarray(lon_deg, dtype=np.float64))
    alt = np.asarray(alt_km, dtype=np.float64)
    sin_lat, cos_lat = np.sin(lat), np.cos(lat)
    n = R_E_EQ_KM / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
    x = (n + alt) * cos_lat * np.cos(lon)
    y = (n + alt) * cos_lat * np.sin(lon)
    z = (n * (1.0 - WGS84_E2) + alt) * sin_lat
    return np.stack([x, y, z], axis=-1)


def geodetic_up(lat_deg, lon_deg) -> np.ndarray:
    lat = np.radians(np.asarray(lat_deg, dtype=np.float64))
    lon = np.radians(np.asarray(lon_deg, dtype=np.float64))
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


def ecef_to_geodetic(r_ecef: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bowring-style iterative geodetic conversion (vectorized)."""
    p = np.asarray(r_ecef, dtype=np.float64)
    x, y, z = p[..., 0], p[..., 1], p[..., 2]
    rho = np.hypot(x, y)
    lon = np.arctan2(y, x)
    lat = np.arctan2(z, rho * (1.0 - WGS84_E2))
    alt = np.zeros_like(lat)
    for _ in range(5):
        sin_lat = np.sin(lat)
        n = R_E_EQ_KM / np.sqrt(1.0 - WGS84_E2 * sin_lat * sin_lat)
        alt = np.where(np.abs(np.cos(lat)) > 1e-8, rho / np.cos(lat) - n, np.abs(z) - n * (1.0 - WGS84_E2))
        lat = np.arctan2(z, rho * (1.0 - WGS84_E2 * n / (n + alt)))
    return np.degrees(lat), np.degrees(lon), alt


def look_angles(sat_ecef: np.ndarray, gs_ecef: np.ndarray, gs_up: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (elevation_deg, slant_range_km) for one GS against many satellites."""
    delta = np.asarray(sat_ecef, dtype=np.float64) - np.asarray(gs_ecef, dtype=np.float64)[None, :]
    rng = np.linalg.norm(delta, axis=1)
    rng_safe = np.maximum(rng, 1e-9)
    sin_el = (delta @ np.asarray(gs_up, dtype=np.float64)) / rng_safe
    el = np.degrees(np.arcsin(np.clip(sin_el, -1.0, 1.0)))
    return el, rng


def ground_visibility(
    sat_ecef: np.ndarray,
    gs_ecef: np.ndarray,
    gs_up: np.ndarray,
    mask_deg: float | np.ndarray,
    max_range_km: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (elev_deg, range_km, visible) with shape (n_gs, n_sats)."""
    n_gs = len(gs_ecef)
    n_sats = len(sat_ecef)
    elev = np.empty((n_gs, n_sats), dtype=np.float64)
    rng = np.empty((n_gs, n_sats), dtype=np.float64)
    for gi in range(n_gs):
        elev[gi], rng[gi] = look_angles(sat_ecef, gs_ecef[gi], gs_up[gi])
    visible = elev >= np.asarray(mask_deg)[..., None] if np.ndim(mask_deg) else elev >= float(mask_deg)
    if max_range_km is not None:
        visible &= rng <= float(max_range_km)
    return elev, rng, visible


def segment_clearance(r_a: np.ndarray, r_b: np.ndarray) -> np.ndarray:
    """Minimum distance from Earth's center to line segment a-b (km), vectorized."""
    a = np.asarray(r_a, dtype=np.float64)
    b = np.asarray(r_b, dtype=np.float64)
    d = b - a
    denom = np.einsum("ij,ij->i", d, d)
    s = np.clip(-np.einsum("ij,ij->i", a, d) / np.maximum(denom, 1e-12), 0.0, 1.0)
    closest = a + s[:, None] * d
    return np.linalg.norm(closest, axis=1)


def isl_observables(
    pos: np.ndarray,
    vel: np.ndarray,
    edge_u: np.ndarray,
    edge_v: np.ndarray,
) -> dict[str, np.ndarray]:
    """Compute range, Earth clearance, LOS angular rate, and propagation delay."""
    u = np.asarray(edge_u, dtype=np.int64)
    v = np.asarray(edge_v, dtype=np.int64)
    ra, rb = pos[u], pos[v]
    dr = rb - ra
    rng = np.linalg.norm(dr, axis=1)
    clearance = segment_clearance(ra, rb)
    dv = vel[v] - vel[u]
    cross = np.cross(dr, dv)
    rng_sq = np.maximum(rng * rng, 1e-9)
    omega_deg_s = np.degrees(np.linalg.norm(cross, axis=1) / rng_sq)
    delay_ms = rng / C_KM_S * 1000.0
    return {
        "range_km": rng,
        "clearance_km": clearance,
        "omega_deg_s": omega_deg_s,
        "delay_ms": delay_ms,
    }


def rate_for_range(range_km: np.ndarray, profile: list[dict]) -> np.ndarray:
    """Select the first rate profile entry whose max_range_km covers the range."""
    rng = np.asarray(range_km, dtype=np.float64)
    out = np.zeros_like(rng)
    if not profile:
        return out
    ordered = sorted(profile, key=lambda p: float(p["max_range_km"]))
    matched = np.zeros(rng.shape, dtype=bool)
    for entry in ordered:
        mask = (~matched) & (rng <= float(entry["max_range_km"]))
        out[mask] = float(entry["gbps"])
        matched |= mask
    return out
