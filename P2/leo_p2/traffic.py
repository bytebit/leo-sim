"""Deterministic traffic matrix and flow generator for the flow-level engine."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd

from .p1bridge import look_angles


@dataclass
class FlowSet:
    flows: pd.DataFrame
    od_table: pd.DataFrame
    active_gs_indices: np.ndarray
    total_demand_gbps: float
    seed: int
    model: str
    load_fraction: float

    def od_demand(self) -> dict[tuple[int, int], float]:
        return {(int(r.src_k), int(r.dst_k)): float(r.demand_gbps) for r in self.od_table.itertuples()}

    def od_flow_counts(self) -> dict[tuple[int, int], int]:
        return {(int(r.src_k), int(r.dst_k)): int(r.n_flows) for r in self.od_table.itertuples()}


def _select_active_gs(world, count: int, duration_s: float = 0.0, check_step_s: float = 60.0) -> np.ndarray:
    gs = world.ground_stations
    n = len(gs)
    if n == 0:
        raise ValueError("no ground stations in scenario")
    # Keep GS that can see at least one satellite at both ends of the flow window.
    good = np.ones(n, dtype=bool)
    if n > 0:
        if world.catalog.n_sats <= 20000:
            check_times = list(np.arange(0.0, float(duration_s) + 1e-9, max(float(check_step_s), 1.0)))
        else:
            check_times = sorted({0.0, float(duration_s)})
        for t in check_times:
            pos_ecef, _, _, _ = world.engine.satellite_ecef(t)
            for gi, g in enumerate(gs):
                if not good[gi]:
                    continue
                el, rng = look_angles(pos_ecef, world.engine.gs_ecef[gi], world.engine.gs_up[gi])
                vis = el >= g.elevation_mask_deg
                if g.max_range_km is not None:
                    vis &= rng <= g.max_range_km
                if not bool(np.any(vis)):
                    good[gi] = False
    cand = np.where(good)[0]
    if len(cand) < 2:
        cand = np.arange(n)
    k = max(2, min(int(count), len(cand)))
    order = cand[np.argsort([gs[int(i)].lon_deg for i in cand], kind="stable")]
    picks = np.linspace(0, len(order) - 1, k, dtype=int)
    return np.sort(order[picks]).astype(np.int64)


def generate_flows(world, flow_cfg: dict) -> FlowSet:
    seed = int(flow_cfg.get("seed", 20261221))
    rng = np.random.default_rng(seed)
    model = str(flow_cfg.get("model", "gravity")).lower()
    n_flows = int(flow_cfg.get("n_flows", 1000))
    load_fraction = float(flow_cfg.get("load_fraction", 0.3))
    duration = float(flow_cfg.get("duration_s", 600.0))
    k_cfg = int(flow_cfg.get("active_gs", min(30, len(world.ground_stations))))
    active = _select_active_gs(world, k_cfg, duration_s=duration, check_step_s=float(flow_cfg.get('routing_epoch_s', 60.0)))
    K = len(active)
    if K < 2:
        raise ValueError("traffic requires at least two active ground stations")
    gs = world.ground_stations
    pos = world.engine.gs_ecef[active]
    diff = pos[:, None, :] - pos[None, :, :]
    dist = np.linalg.norm(diff, axis=2)

    pairs = [(i, j) for i in range(K) for j in range(K) if i != j]
    src_idx = np.array([p[0] for p in pairs], dtype=np.int64)
    dst_idx = np.array([p[1] for p in pairs], dtype=np.int64)
    d = dist[src_idx, dst_idx]
    if model == "uniform":
        w = np.ones(len(pairs), dtype=np.float64)
    elif model == "hotspot":
        w = 1.0 / (d + 500.0) ** 1.0
        h = int(flow_cfg.get("hotspot_gs", 3))
        boost = float(flow_cfg.get("hotspot_boost", 4.0))
        hot = np.zeros(K, dtype=bool)
        hot[np.linspace(0, K - 1, min(h, K), dtype=int)] = True
        w *= np.where(hot[src_idx] | hot[dst_idx], boost, 1.0)
    elif model == "gravity":
        w = 1.0 / (d + 500.0) ** 1.2
    else:
        raise ValueError(f"unknown traffic model: {model}")
    w = w / w.sum()

    cap_per_gs = np.asarray([gs[int(i)].feeder_capacity_gbps * max(gs[int(i)].antennas, 1) for i in active], dtype=np.float64)
    total_demand = float(load_fraction * cap_per_gs.sum())

    # P2-beta option: capacity-aware OD matrix via iterative proportional fitting (IPF).
    # Row/column targets are load_fraction * per-GS capacity, so no gateway is offered more
    # traffic than its access capacity; this lets routing differences appear instead of a
    # global access overload.
    pair_dem = total_demand * w
    w_eff = w
    if bool(flow_cfg.get("capacity_aware", False)):
        W = np.zeros((K, K), dtype=np.float64)
        np.add.at(W, (src_idx, dst_idx), w)
        D = W * (total_demand / W.sum()) if W.sum() > 0 else W
        target = load_fraction * cap_per_gs
        for _ in range(200):
            rs = D.sum(axis=1)
            D = np.where(rs[:, None] > 1e-12, D * (target / np.maximum(rs, 1e-12))[:, None], D)
            cs = D.sum(axis=0)
            D = np.where(cs[None, :] > 1e-12, D * (target / np.maximum(cs, 1e-12))[None, :], D)
        pair_dem = D[src_idx, dst_idx]
        if pair_dem.sum() > 0:
            w_eff = pair_dem / pair_dem.sum()
            total_demand = float(pair_dem.sum())
    n_pairs = len(pairs)
    if n_flows >= n_pairs:
        counts = np.ones(n_pairs, dtype=np.int64)
        extra = rng.multinomial(n_flows - n_pairs, w_eff)
        counts += extra
    else:
        top = np.argsort(-w_eff)[:n_flows]
        counts = np.zeros(n_pairs, dtype=np.int64)
        counts[top] = 1

    od_rows, flow_rows = [], []
    flow_id = 0
    for p_i, (i, j) in enumerate(pairs):
        c = int(counts[p_i])
        if c <= 0:
            continue
        demand = float(pair_dem[p_i])
        rate = demand / c
        od_rows.append({
            "od_idx": len(od_rows), "src_k": i, "dst_k": j,
            "src_gs_idx": int(active[i]), "dst_gs_idx": int(active[j]),
            "src_gs_id": gs[int(active[i])].id, "dst_gs_id": gs[int(active[j])].id,
            "demand_gbps": demand, "n_flows": c, "flow_rate_gbps": rate,
            "distance_km": float(dist[i, j]),
        })
        for _ in range(c):
            flow_rows.append({
                "flow_id": flow_id, "od_idx": od_rows[-1]["od_idx"], "src_k": i, "dst_k": j,
                "src_gs_idx": int(active[i]), "dst_gs_idx": int(active[j]),
                "rate_gbps": rate, "start_s": 0.0, "end_s": duration, "class": "cbr",
            })
            flow_id += 1
    flows = pd.DataFrame(flow_rows)
    ods = pd.DataFrame(od_rows)
    return FlowSet(flows=flows, od_table=ods, active_gs_indices=active, total_demand_gbps=total_demand,
                   seed=seed, model=model, load_fraction=load_fraction)
