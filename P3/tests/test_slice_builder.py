import json
import sys
from pathlib import Path

import pytest

P3 = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(P3))
sys.path.insert(0, str(P3.parent / "P2"))

from leo_p3.packet_engine import PacketSliceSimulator
from leo_p3.slice_builder import (build_slice_spec, clean_link_specs, link_specs_from_spec,
                                  load_spec, make_probe_flow, probe_epoch_min_residual, save_spec,
                                  select_od)


def test_select_od_strategies_are_deterministic():
    paths = {(0, 1): [10, 11], (0, 2): [], (1, 2): [20, 21, 22], (2, 3): [30, 31], (3, 4): [40]}
    demand = {(0, 1): 2.0, (0, 2): 9.0, (1, 2): 2.0, (2, 3): 5.0, (3, 4): 1.0}
    # empty (fallback) paths are never candidates, even with the highest demand
    assert select_od(paths, demand, "max_demand") == (2, 3)
    assert select_od(paths, demand, "min_demand") == (3, 4)
    assert select_od(paths, demand, "median_demand") == (0, 1)  # lower median, ties by (src, dst)
    headroom = {(0, 1): 1.0, (1, 2): 5.0, (2, 3): 5.0, (3, 4): 5.0}
    # equal headroom is broken by lower demand, then by (src, dst)
    assert select_od(paths, demand, "max_headroom", headroom_fn=lambda k: headroom[k]) == (3, 4)
    assert select_od(paths, demand, "max_demand", od_key=(0, 1)) == (0, 1)
    with pytest.raises(ValueError):
        select_od(paths, demand, od_key=(0, 2))
    with pytest.raises(KeyError):
        select_od(paths, demand, od_key=(9, 9))
    with pytest.raises(ValueError):
        select_od({}, {}, "max_demand")


def test_slice_builder_from_p2_trace_and_probe():
    from leo_p2.config import build_p2_world, load_p2_config
    from leo_p2.flow_engine import run_flow_simulation

    cfg = load_p2_config(P3.parent / "P2" / "configs" / "s1_flow.yaml")
    cfg.flow.update({"active_gs": 5, "n_flows": 30, "load_fraction": 0.3,
                     "duration_s": 60.0, "routing_epoch_s": 30.0})
    world = build_p2_world(cfg)
    res = run_flow_simulation(cfg, "sp", world=world, collect_epoch_loads=True, verbose=False)
    spec = build_slice_spec(res, world, strategy="max_headroom", buffer_ms=0.5, protocol="sp")
    assert spec["window"]["n_epochs"] == 2 and spec["window"]["epoch_len_s"] == 30.0
    assert spec["path"] and len(spec["links"]) == len(spec["path"]) == spec["path_len_hops"]
    for r in spec["links"]:
        assert len(r["bg_gbps"]) == 2 and len(r["cap_eff_gbps"]) == 2 and len(r["residual_gbps"]) == 2
        assert all(x >= 0 for x in r["residual_gbps"])
        assert r["buffer_bytes"] > 0
    assert abs(sum(r["delay_ms"] for r in spec["links"]) - spec["path_prop_delay_ms"]) < 1e-6
    assert spec["od"]["demand_gbps"] > 0
    assert spec["max_residual_epoch0_gbps"] >= spec["min_residual_epoch0_gbps"] >= 0

    links = link_specs_from_spec(spec)
    clean = clean_link_specs(spec)
    assert all(all(x == 0.0 for x in (ls.bg_gbps or [0.0])) for ls in clean)
    r_epoch = probe_epoch_min_residual(spec, 0.0)
    assert r_epoch == pytest.approx(spec["min_residual_epoch0_gbps"])
    if r_epoch > 0:
        flow = make_probe_flow(spec, rate_gbps=0.1 * r_epoch, probe_duration_s=0.005)
        out = PacketSliceSimulator(links, [flow], spec["window"]["duration_s"]).run()
        f = out["flows"][0]
        assert f["created"] > 0 and f["delivered"] > 0
        by_id = {l["link_id"]: l for l in out["links"]}
        first = spec["links"][0]
        assert by_id[first["link_id"]]["prop_delay_ms"] == pytest.approx(first["delay_ms"])
    # spec survives a json round trip
    tmp = P3 / "results" / "_test_slice_spec.json"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    save_spec(spec, tmp)
    assert load_spec(tmp)["path"] == spec["path"]
    tmp.unlink()
