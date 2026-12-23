import numpy as np

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.graph import build_epoch_graph
from leo_p2.p1bridge import P2_ROOT
from leo_p2.routing import compute_routes, validate_path
from leo_p2.traffic import generate_flows


def _setup():
    cfg = load_p2_config(P2_ROOT / "configs" / "s1_flow.yaml")
    cfg.flow.update({"active_gs": 5, "n_flows": 20, "load_fraction": 0.4, "duration_s": 60.0})
    world = build_p2_world(cfg)
    fs = generate_flows(world, cfg.flow)
    g = build_epoch_graph(world, fs.active_gs_indices, 0.0, gs_links_per_gs=1)
    return cfg, world, fs, g


def test_graph_has_isl_and_gs_edges_and_degree_budget():
    cfg, world, fs, g = _setup()
    assert g.n_gs == 5
    assert g.n_nodes == g.n_sats + 5
    assert g.n_dir == 2 * g.n_edges + 2 * 5 * 1
    # every active GS has exactly one logical feeder link (top elevation)
    assert np.all(g.gs_attach_sat[:, 0] >= 0)
    # directed edge ids of ISL reverse pairs
    e = 10
    assert g.rev[2 * e] == 2 * e + 1 and g.rev[2 * e + 1] == 2 * e
    # logical feeder capacity aggregates the gateway's 4 antennas x 20 Gbps
    slot_dir = g.gs_attach_to_sat_dir[0, 0]
    assert abs(g.cap_gbps[slot_dir] - 80.0) < 1e-9


def test_sp_srv6_loadaware_hierls_geogrid_paths_valid():
    cfg, world, fs, g = _setup()
    w = g.active_weights()
    for proto in ["sp", "srv6", "load_aware", "hierls", "geogrid"]:
        sol = compute_routes(proto, g, fs, world, penalty_ms=None, routing_cfg=cfg.raw["routing"])
        assert len(sol.paths) == len(fs.od_table)
        for r in fs.od_table.itertuples():
            key = (int(r.src_k), int(r.dst_k))
            p = sol.paths[key]
            assert len(p) > 0
            assert validate_path(g, p, g.gs_node(key[0]), g.gs_node(key[1])), (proto, key)
        assert sol.avg_hops > 0
    sp = compute_routes("sp", g, fs, world, routing_cfg=cfg.raw["routing"])
    srv6 = compute_routes("srv6", g, fs, world, routing_cfg=cfg.raw["routing"])
    assert srv6.avg_sr_header_bytes > 40.0
    assert all(sp.paths[k] == srv6.paths[k] for k in sp.paths)
