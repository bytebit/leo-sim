from pathlib import Path

from leo_sim.config import P1_ROOT
from leo_sim.tle import batch_vs_direct_check, load_tle_snapshot, snapshot_summary, validate_sgp4_reference

MANIFEST = P1_ROOT / "data" / "tle" / "starlink_20261221" / "manifest.json"


def test_sgp4_reference_vectors():
    res = validate_sgp4_reference()
    assert res["passed"], res
    assert res["max_position_error_km"] < 1e-6


def test_real_tle_snapshot_loads_and_is_fresh():
    cat, manifest = load_tle_snapshot(MANIFEST, epoch="2026-12-21T06:00:00Z")
    assert cat.n_sats >= 5000
    assert manifest["n_records"] == cat.n_sats
    s = snapshot_summary(cat)
    assert -0.1 < s["tle_age_days_min"] < 0.5
    assert 0.5 < s["tle_age_days_max"] < 4.0
    pos, vel = cat.positions_velocities(0.0)
    assert pos.shape == (cat.n_sats, 3)
    radii = (pos ** 2).sum(axis=1) ** 0.5
    assert radii.min() > 6500.0 and radii.max() < 7600.0
    chk = batch_vs_direct_check(cat, 0.0, 50)
    assert chk["max_position_diff_km"] < 1e-3
