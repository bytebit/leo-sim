import numpy as np
import pytest

from leo_p2.config import load_p2_config
from leo_p2.flow_engine import run_flow_simulation
from leo_p2.p1bridge import P2_ROOT


def _cfg(**over):
    cfg = load_p2_config(P2_ROOT / "configs" / "s1_flow.yaml")
    cfg.flow.update({"active_gs": 5, "n_flows": 20, "load_fraction": 0.4, "duration_s": 60.0,
                     "routing_epoch_s": 30.0, "queue_dt_s": 1.0, "metric_step_s": 5.0})
    cfg.flow.update(over)
    return cfg


def test_run_sp_summary_consistency():
    res = run_flow_simulation(_cfg(), "sp")
    s = res["summary"]
    assert s["n_flows"] == 20 and s["active_gs"] == 5 and s["routing_epochs"] == 2
    assert abs(s["total_demand_gbps"] - 160.0) < 1e-6  # 5 GS * 80 Gbps * 0.4 = 160 Gbps
    assert s["delivery_ratio"] >= 0.0
    assert s["latency_ms_mean"] > 0
    assert s["avg_hops"] > 0
    assert len(res["steps"]) >= 2
    assert set(res["steps"].columns) >= {"t_s", "avg_latency_ms", "loss_prob", "max_util"}
    assert np.all(res["steps"]["avg_latency_ms"] >= 0)


def test_failure_changes_epoch_graph_and_protocols_run():
    cfg = _cfg()
    # fail 3 ISL edges in the second epoch
    cfg.raw["failures"] = [{"name": "test", "t_start_s": 30.0, "duration_s": 30.0, "edge_indices": [0, 1, 2]}]
    res = run_flow_simulation(cfg, "hierls")
    ep = res["epochs"]
    assert ep.iloc[0]["failed_edges"] == 0
    assert ep.iloc[1]["failed_edges"] == 3
    assert res["summary"]["delivery_ratio"] >= 0.0


def test_cgr_lite_runs_on_small_scenario():
    res = run_flow_simulation(_cfg(), "cgr_lite")
    s = res["summary"]
    assert s["protocol"] == "cgr_lite"
    assert s["delivery_ratio"] >= 0.0 and s["avg_hops"] > 0


def test_whole_satellite_failure_excludes_edges():
    cfg = _cfg()
    cfg.raw["failures"] = [{"name": "sat_burst", "t_start_s": 30.0, "duration_s": 30.0,
                            "n_random_sats": 2, "seed": 3}]
    res = run_flow_simulation(cfg, "sp")
    ep = res["epochs"]
    assert ep.iloc[0]["failed_edges"] == 0
    assert ep.iloc[1]["failed_edges"] > 0
    assert res["summary"]["delivery_ratio"] >= 0.0


def test_rip_and_ospf_like_reference_protocols_degenerate_to_least_hop():
    cfg = _cfg()
    sp = run_flow_simulation(cfg, "sp")["summary"]
    hc = run_flow_simulation(cfg, "hop_count")["summary"]
    ospf = run_flow_simulation(cfg, "ospf_like")["summary"]
    rip = run_flow_simulation(cfg, "rip_like")["summary"]
    for name, s in (("ospf_like", ospf), ("rip_like", rip)):
        assert s["protocol"] == name and s["n_flows"] == 20
        assert s["avg_hops"] > 0 and s["avg_hops"] <= sp["avg_hops"] + 1e-9
        assert s["avg_hops"] == pytest.approx(hc["avg_hops"])      # same least-hop distances on S1
        assert s["delivery_ratio"] >= 0.0
    # OSPF default cost (100 Gbps reference) is 1 on every active link of this scenario
    st = ospf["state_summary"]
    assert st["active_edges"] > 0 and st["active_edges_cost_1"] == st["active_edges"]
    # RIP's 15-hop diameter limit is only *counted* (the engine needs a path for every OD):
    # in this small scenario (5 active GS) some ODs already exceed 15 hops
    st_r = rip["state_summary"]
    assert st_r["rip_max_hops"] == 15
    assert 0 <= st_r["ods_over_limit"] <= 20
    assert 0.0 <= st_r["demand_fraction_over_limit"] <= 1.0
    if st_r["ods_over_limit"] == 0:
        assert st_r["demand_fraction_over_limit"] == 0.0


def test_hop_count_example_protocol_runs_and_is_shorter_than_sp():
    cfg = _cfg()
    sp = run_flow_simulation(cfg, "sp")["summary"]
    hc = run_flow_simulation(cfg, "hop_count")["summary"]
    assert hc["protocol"] == "hop_count" and hc["n_flows"] == 20
    assert hc["avg_hops"] > 0 and hc["avg_hops"] <= sp["avg_hops"] + 1e-9
    assert hc["delivery_ratio"] >= 0.0
