#!/usr/bin/env python3
"""Path-set MCF reference for one routing epoch (min-max-util and max-throughput LPs).

For a scenario/epoch we collect a candidate path per OD from several routing heuristics and from three
congestion-weighted shortest-path rounds, then solve two linear programs over the candidate paths
(scipy.optimize.linprog, HiGHS):

  min-congestion : minimise U  s.t.  sum_p x_{od,p} = D_od,
                                        sum_{od,p: e in p} x <= U * cap_e   (ISL edge e)
                                        sum_{od,p: e in p, e in (g,dir)} x <= U * C_g   (shared gateway group)
  max-throughput : maximise sum x  s.t. sum_p x_{od,p} <= D_od and the same capacity rows with U = 1.

Gateway capacity is the shared per-station per-direction ceiling C_g = feeder_gbps * antennas (the same
Eq. (1) as the simulator); ISL capacity is the link rate.  The candidate set is a restriction (a smaller
feasible set than unrestricted MCF), so both optima are achievable by a split-flow routing over these
paths; the true unrestricted MCF optimum can only be better.  Results are per epoch; heuristic values are
read from results_beta/<scenario>/comparison.csv for comparison.

Usage: python3 scripts/mcf_reference.py --scenario s4 [--load-fraction 0.8] [--epoch-s 0]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scipy import sparse
from scipy.optimize import linprog

from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.graph import build_epoch_graph
from leo_p2.routing import _sp_paths, compute_routes
from leo_p2.traffic import generate_flows

CFG = {"s1": "configs/s1_flow.yaml", "s3": "configs/s3_10k_flow.yaml", "s4": "configs/s4_50k_flow.yaml",
       "s5": "configs/s5_100k_flow.yaml", "s6": "configs/s6_tle_flow.yaml",
       "s6m": "configs/s6_matched_walker_flow.yaml"}
HEUR = {"s1": "results_beta/s1_compare/comparison.csv", "s3": "results_beta/s3_10k/load0.8/comparison.csv",
        "s4": "results_beta/s4_50k/comparison.csv", "s5": "results_beta/s5_100k/comparison.csv",
        "s6": "results_beta/s6_tle/comparison.csv", "s6m": "results_beta/s6_matched_walker/comparison.csv"}
OUT = ROOT / "results_beta" / "mcf"


def _edge_key(eid: int, graph, world, active_gs, A: int):
    """Return ('isl', eid) or ('gs', k, direction) constraint-group key for a directed edge id."""
    n_isl = graph.n_isl_dir
    if eid < n_isl:
        return ("isl", int(eid))
    off = int(eid) - n_isl
    slot = off // 2
    parity = off % 2
    k = slot // A
    return ("gs", k, parity)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mcf_reference.py")
    ap.add_argument("--scenario", required=True, choices=sorted(CFG))
    ap.add_argument("--load-fraction", type=float, default=None)
    ap.add_argument("--epoch-s", type=float, default=0.0)
    a = ap.parse_args(argv)
    t0 = time.perf_counter()
    cfg = load_p2_config(ROOT / CFG[a.scenario])
    if a.load_fraction is not None:
        cfg.flow["load_fraction"] = float(a.load_fraction)
        cfg.raw.setdefault("traffic", {})["load_fraction"] = float(a.load_fraction)
    world = build_p2_world(cfg)
    fs = generate_flows(world, cfg.flow)
    g = build_epoch_graph(world, fs.active_gs_indices, float(a.epoch_s))
    demand = fs.od_demand()
    ods = sorted(demand)
    A = int(g.antennas)
    gs_cap = {}
    for k_gs in range(len(fs.active_gs_indices)):
        gi = int(fs.active_gs_indices[k_gs])
        gs_ = world.ground_stations[gi]
        gs_cap[k_gs] = float(gs_.feeder_capacity_gbps) * max(int(gs_.antennas), 1)
    weight = g.active_weights()
    d = g.delay_ms

    # candidate paths per OD
    cand: dict[tuple[int, int], dict[tuple[int, ...], None]] = {od: {} for od in ods}

    def add(paths):
        for od in ods:
            p = paths.get(od)
            if p:
                cand[od][tuple(int(e) for e in p)] = None

    add(_sp_paths(g, fs, weight)[0])
    add(_sp_paths(g, fs, np.where(g.active_dir, 1.0, 1e12))[0])
    for proto in ("hierls", "geogrid", "load_aware"):
        try:
            add(compute_routes(proto, g, fs, world, penalty_ms=None, routing_cfg=cfg.raw.get("routing", {})).paths)
        except Exception:
            pass
    # congestion-weighted rounds from the SP load
    sp_paths = _sp_paths(g, fs, weight)[0]
    load = np.zeros(g.n_dir)
    for od in ods:
        if sp_paths.get(od):
            np.add.at(load, np.asarray(sp_paths[od], dtype=np.int64), demand[od])
    util = np.where(g.cap_gbps > 0, load / np.maximum(g.cap_gbps, 1e-12), 0.0)
    # SP's load expressed on the LP's congestion scale: max(ISL edge load/cap, gateway group load / C_g)
    def _lp_util(lvec):
        u = 0.0
        n_isl_ = g.n_isl_dir
        if n_isl_:
            u = float(np.max(lvec[:n_isl_] / np.maximum(g.cap_gbps[:n_isl_], 1e-12))) if n_isl_ else 0.0
        for k_gs in range(len(fs.active_gs_indices)):
            for par in (0, 1):
                dirs = [g.gs_attach_to_sat_dir[k_gs, a] if par == 0 else g.gs_attach_to_gs_dir[k_gs, a]
                        for a in range(A)]
                dirs = [int(x) for x in dirs if int(x) >= 0]
                if dirs:
                    u = max(u, float(np.sum(lvec[dirs])) / max(1e-9, float(gs_cap[k_gs])))
        return u
    u_sp_lp = _lp_util(load)
    for lam in (10.0, 50.0, 200.0):
        w2 = weight + lam * np.clip(util, 0.0, 20.0) ** 2 * g.active_dir
        p2 = _sp_paths(g, fs, w2)[0]
        add(p2)
        l2 = np.zeros(g.n_dir)
        for od in ods:
            if p2.get(od):
                np.add.at(l2, np.asarray(p2[od], dtype=np.int64), demand[od])
        util = np.where(g.cap_gbps > 0, l2 / np.maximum(g.cap_gbps, 1e-12), 0.0)

    var_od, var_path = [], []
    for od in ods:
        for p in cand[od]:
            var_od.append(od)
            var_path.append(p)
    n = len(var_od)
    # capacity rows
    key_of_e = {e: _edge_key(e, g, world, fs.active_gs_indices, A) for e in range(g.n_dir)}
    keys = sorted({key_of_e[e] for p in var_path for e in p})
    row_of_key = {k: i for i, k in enumerate(keys)}
    cap_row = np.zeros(len(keys))
    for key, ri in row_of_key.items():
        if key[0] == "isl":
            cap_row[ri] = float(g.cap_gbps[key[1]])
        else:
            cap_row[ri] = gs_cap[key[1]]
    # sparse incidence: each (var, edge) -> row
    rows, cols = [], []
    for vi, p in enumerate(var_path):
        for e in p:
            rows.append(row_of_key[key_of_e[e]])
            cols.append(vi)
    S = sparse.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(keys), n)).tocsc()
    # equality: one row per OD
    od_of_var = {od: [i for i, o in enumerate(var_od) if o == od] for od in ods}
    eq_rows, eq_cols, eq_b = [], [], []
    for ri, od in enumerate(ods):
        for vi in od_of_var[od]:
            eq_rows.append(ri); eq_cols.append(vi)
        eq_b.append(demand[od])
    A_eq = sparse.coo_matrix((np.ones(len(eq_cols)), (eq_rows, eq_cols)), shape=(len(ods), n)).tocsc()
    b_eq = np.asarray(eq_b)
    # ---- min-congestion LP: variables [x (n), U]
    c = np.zeros(n + 1); c[n] = 1.0
    A_eq_u = sparse.hstack([A_eq, sparse.csc_matrix((len(ods), 1))], format="csc")
    A_ub_u = sparse.hstack([S, sparse.csc_matrix(-cap_row.reshape(-1, 1))], format="csc")
    b_ub_u = np.zeros(len(keys))
    bounds = [(0, None)] * n + [(0, None)]
    r1 = linprog(c, A_ub=A_ub_u, b_ub=b_ub_u, A_eq=A_eq_u, b_eq=b_eq, bounds=bounds, method="highs")
    U_star = float(r1.fun) if r1.success else float("nan")
    # ---- max-throughput LP: variables x
    c2 = -np.ones(n)
    # sum_p x_od,p <= D_od  (bind OD rows to variables)
    od_row_idx = {od: ri for ri, od in enumerate(ods)}
    A_od = sparse.coo_matrix((np.ones(n), ([od_row_idx[o] for o in var_od], np.arange(n))),
                             shape=(len(ods), n)).tocsc()
    A_ub2 = sparse.vstack([S, A_od], format="csc")
    b_ub2 = np.concatenate([cap_row, b_eq])
    r2 = linprog(c2, A_ub=A_ub2, b_ub=b_ub2, bounds=[(0, None)] * n, method="highs")
    T_star = float(-r2.fun) if r2.success else float("nan")
    total_d = float(sum(demand.values()))
    res = {
        "scenario": a.scenario, "epoch_s": float(a.epoch_s), "n_sats": int(g.n_sats if hasattr(g, "n_sats") else world.catalog.n_sats),
        "n_od": len(ods), "n_candidate_paths": n, "candidate_paths_per_od": round(n / len(ods), 2),
        "n_capacity_rows": len(keys), "min_max_util_U": round(U_star, 4), "max_throughput_gbps": round(T_star, 2),
        "total_demand_gbps": round(total_d, 2), "max_throughput_frac": round(T_star / total_d, 4),
        "lp_status": [r1.status, r2.status],
        "sp_lp_util": round(u_sp_lp, 4), "seconds": round(time.perf_counter() - t0, 1),
    }
    # heuristic reference from comparison.csv
    hp = ROOT / HEUR[a.scenario]
    if hp.exists():
        with open(hp, newline="", encoding="utf-8") as fh:
            rows_h = list(csv.DictReader(fh))
        best = max(rows_h, key=lambda r: float(r["delivery_ratio"]))
        sp = next((r for r in rows_h if r["protocol"] == "sp"), None)
        if sp:
            res["heur_sp_max_util"] = round(float(sp["max_util"]), 3)
            res["heur_sp_delivery"] = round(float(sp["delivery_ratio"]), 4)
        res["heur_best_protocol"] = best["protocol"]
        res["heur_best_delivery"] = round(float(best["delivery_ratio"]), 4)
        res["heur_best_max_util"] = round(float(best["max_util"]), 3)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{a.scenario}.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    cfile = OUT / "mcf_summary.csv"
    new = not cfile.exists()
    with open(cfile, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(res.keys()))
        if new:
            w.writeheader()
        w.writerow(res)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
