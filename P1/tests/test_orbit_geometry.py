import math
import numpy as np

from leo_sim.geometry import (
    C_KM_S,
    R_E_MEAN_KM,
    ecef_to_geodetic,
    geodetic_to_ecef,
    geodetic_up,
    isl_observables,
    rate_for_range,
    segment_clearance,
)
from leo_sim.orbit import ShellSpec, WalkerConstellation, orbital_period_s
from leo_sim.timeutil import datetime_to_jd, eci_to_ecef, gmst_rad, parse_utc


def test_orbital_period_550km():
    assert abs(orbital_period_s(550.0) / 60.0 - 95.5) < 0.2


def test_walker_radius_velocity_and_raan_drift():
    epoch = parse_utc("2026-12-21T06:00:00Z")
    cat = WalkerConstellation([ShellSpec("s1", 550.0, 53.0, 10, 10, 1.0)], epoch=epoch, j2=True)
    assert cat.n_sats == 100
    pos, vel = cat.positions_velocities(0.0)
    radii = np.linalg.norm(pos, axis=1)
    speeds = np.linalg.norm(vel, axis=1)
    assert np.allclose(radii, R_E_MEAN_KM + 550.0, atol=1e-9)
    assert abs(float(speeds.mean()) - 7.59) < 0.03
    # J2 nodal drift for 550 km / 53 deg is about -4.5 deg/day
    drift_deg_day = math.degrees(float(cat.raan_dot[0]) * 86400.0)
    assert -4.8 < drift_deg_day < -4.2
    # ECEF preserves radius
    ecef = eci_to_ecef(pos, cat.epoch_jd)
    assert np.allclose(np.linalg.norm(ecef, axis=1), radii, atol=1e-9)


def test_gmst_known_value():
    jd = datetime_to_jd(parse_utc("2000-01-01T12:00:00Z"))
    # GMST at J2000.0 noon is ~280.46 deg
    assert abs(math.degrees(gmst_rad(jd)) - 280.46) < 0.05


def test_geodetic_ecef_roundtrip():
    lat = np.array([39.9042, -33.8688, 0.0, 80.0])
    lon = np.array([116.4074, 151.2093, -120.0, -45.0])
    alt = np.array([0.05, 0.02, 10.0, 0.5])
    ecef = geodetic_to_ecef(lat, lon, alt)
    lat2, lon2, alt2 = ecef_to_geodetic(ecef)
    assert np.allclose(lat2, lat, atol=1e-7)
    assert np.allclose(lon2, lon, atol=1e-7)
    assert np.allclose(alt2, alt, atol=1e-4)


def test_look_angle_and_clearance():
    gs = geodetic_to_ecef(0.0, 0.0, 0.0)
    up = geodetic_up(0.0, 0.0)
    sat = np.array([[R_E_MEAN_KM + 550.0, 0.0, 0.0]])
    delta = sat[0] - gs
    rng = np.linalg.norm(delta)
    el = math.degrees(math.asin(float(delta @ up / rng)))
    assert abs(el - 90.0) < 1e-6
    r = R_E_MEAN_KM + 550.0
    x = math.sqrt(r ** 2 - 500.0 ** 2)
    a = np.array([[x, -500.0, 0.0]])
    b = np.array([[x, 500.0, 0.0]])
    clear = segment_clearance(a, b)[0]
    assert abs(clear - x) < 1e-6


def test_isl_observables_and_rate_profile():
    r = R_E_MEAN_KM + 550.0
    pos = np.array([[r, 0.0, 0.0], [r, 600.0, 0.0]])
    vel = np.array([[0.0, 7.5, 0.0], [0.0, 7.5, 0.0]])
    obs = isl_observables(pos, vel, np.array([0]), np.array([1]))
    assert abs(obs["range_km"][0] - 600.0) < 1e-9
    assert abs(obs["delay_ms"][0] - 600.0 / C_KM_S * 1000.0) < 1e-9
    assert obs["clearance_km"][0] > R_E_MEAN_KM
    rates = rate_for_range(np.array([1000.0, 3500.0, 6000.0]), [{"max_range_km": 3000, "gbps": 200}, {"max_range_km": 5400, "gbps": 100}])
    assert rates.tolist() == [200.0, 100.0, 0.0]
