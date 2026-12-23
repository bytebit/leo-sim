import copy

import numpy as np
import pytest

from leo_sim.config import P1_ROOT, build_world, load_scenario
from leo_sim.link_budget import LinkBudget


def test_link_budget_is_monotone_positive_and_capped():
    b = LinkBudget()
    rng = np.array([500.0, 1000.0, 3000.0, 5400.0, 8000.0])
    r = b.capacity_gbps(rng)
    assert np.all(r > 0) and np.all(r <= b.hardware_cap_gbps + 1e-9)
    assert np.all(np.diff(r) < 0)                       # farther -> slower
    # SNR drops by 20*log10(d2/d1) dB with distance (free-space path loss)
    d1, d2 = 1000.0, 4000.0
    assert float(b.snr_db(d2) - b.snr_db(d1)) == pytest.approx(-20.0 * np.log10(d2 / d1), abs=1e-9)


def test_link_budget_max_range_matches_target_rate():
    b = LinkBudget()
    for rate in (100.0, 50.0, 150.0):
        d = b.max_range_km(rate)
        assert d > 1000.0
        assert float(b.capacity_gbps(d)) == pytest.approx(rate, rel=1e-3)
    # above the hardware cap the range is not budget-limited
    assert np.isnan(b.max_range_km(500.0))


def test_link_budget_aperture_sensitivity():
    # halving the telescope diameter costs 4x in gain (6 dB): the 100 Gbps range must shrink
    big, small = LinkBudget(), LinkBudget(tx_aperture_m=0.05, rx_aperture_m=0.05)
    assert big.gain_db() - small.gain_db() == pytest.approx(2 * 6.0206, abs=0.05)
    assert small.max_range_km(100.0) < 0.7 * big.max_range_km(100.0)


def test_config_rate_model_link_budget_switches_the_rate_curve():
    sc = load_scenario(P1_ROOT / "configs" / "s0_smoke.yaml")
    w0 = build_world(sc)
    assert w0.engine.link_budget is None
    rng = np.array([1000.0, 5400.0])
    prof = w0.engine._rates(rng)
    assert prof[0] == 200.0 and prof[1] == 100.0       # default profile: 200 Gbps <= 3000 km, 100 <= 5400 km

    sc2 = copy.deepcopy(sc)
    sc2["isl"]["rate_model"] = "link_budget"
    sc2["isl"]["link_budget"] = {"bandwidth_ghz": 12.5, "tx_aperture_m": 0.1, "rx_aperture_m": 0.1}
    w1 = build_world(sc2)
    assert w1.engine.link_budget is not None
    r = w1.engine._rates(rng)
    assert np.all(r < 200.0) and np.all(r > 50.0)
    assert r[0] > r[1]                                # budget-based, decreasing with range
    # the snapshot carries the budget-based rate on the active edges
    snap = w1.engine.snapshot(0.0, include_ground=False, include_arrays=True)
    act = snap["isl"]["active"] if isinstance(snap.get("isl"), dict) else None
    if act is not None:
        assert float(np.max(snap["isl"]["rate_gbps"][act])) <= 200.0 + 1e-9
