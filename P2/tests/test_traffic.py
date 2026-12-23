import numpy as np

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.p1bridge import P2_ROOT
from leo_p2.traffic import generate_flows


def test_flows_are_deterministic_and_conservative():
    cfg = load_p2_config(P2_ROOT / "configs" / "s1_flow.yaml")
    cfg.flow.update({"active_gs": 6, "n_flows": 40, "load_fraction": 0.4, "duration_s": 60.0})
    world = build_p2_world(cfg)
    f1 = generate_flows(world, cfg.flow)
    f2 = generate_flows(world, cfg.flow)
    assert len(f1.flows) == 40
    assert len(f1.od_table) > 0
    assert f1.flows["flow_id"].is_unique
    assert np.isclose(f1.flows["rate_gbps"].sum(), f1.total_demand_gbps, rtol=1e-9)
    assert np.allclose(f1.od_table["demand_gbps"].sum(), f1.total_demand_gbps, rtol=1e-9)
    assert f1.flows.equals(f2.flows)
    # per-OD flow counts add up and rates are demand / count
    for r in f1.od_table.itertuples():
        sub = f1.flows[f1.flows["od_idx"] == r.od_idx]
        assert len(sub) == r.n_flows
        assert np.allclose(sub["rate_gbps"], r.demand_gbps / r.n_flows)
    # total demand = load_fraction * sum(feeder_capacity * antennas)
    gs = world.ground_stations
    cap = sum(gs[int(i)].feeder_capacity_gbps * gs[int(i)].antennas for i in f1.active_gs_indices)
    assert np.isclose(f1.total_demand_gbps, 0.4 * cap, rtol=1e-9)
