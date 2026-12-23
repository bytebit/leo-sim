import numpy as np

from leo_sim.config import P1_ROOT, build_world, load_scenario


def test_s0_snapshot_and_contacts():
    sc = load_scenario(P1_ROOT / "configs" / "s0_smoke.yaml")
    w = build_world(sc)
    snap = w.engine.snapshot(0.0, include_ground=True, include_arrays=True)
    st = snap["isl_stats"]
    assert st["n_candidates"] == 200 and st["n_active"] == 200
    assert st["mean_degree"] == 4.0 and st["zero_degree_sats"] == 0
    assert snap["gs_stats"]["n_gs"] == 5 and snap["gs_stats"]["n_links"] > 0
    # active edges respect terminal count
    assert np.all(snap["term_u"] < 4) and np.all(snap["term_v"] < 4)
    r = w.engine.contact_intervals(duration_s=600, step_s=10, include_ground=True)
    assert r["isl_summary"]["n_contacts"] == 200
    assert abs(r["isl_summary"]["mean_duration_s"] - 595.0) < 1e-6  # 600 - 5s acquisition
    assert r["ground_summary"]["n_contacts"] > 0


def test_s6_tle_world_snapshot_and_contacts():
    sc = load_scenario(P1_ROOT / "configs" / "s6_tle_starlink.yaml")
    w = build_world(sc)
    assert w.catalog.source == "tle" and w.catalog.n_sats >= 5000
    assert 5000 <= w.edges.n_edges <= 4 * w.catalog.n_sats // 2 + 100
    deg = np.zeros(w.catalog.n_sats, dtype=int)
    np.add.at(deg, w.edges.u, 1)
    np.add.at(deg, w.edges.v, 1)
    assert deg.max() <= 4
    snap = w.engine.snapshot(0.0, include_ground=True, include_arrays=False)
    assert snap["isl_stats"]["n_active"] > 5000
    assert snap["gs_stats"]["n_gs"] == 50
    r = w.engine.contact_intervals(duration_s=120, step_s=20, include_ground=False)
    assert r["isl_summary"]["n_contacts"] > 5000
    assert r["ground_summary"] is None
