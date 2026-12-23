"""Flow-level multi-epoch engine with fluid queues and pluggable routing."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd

from .config import P2Config, build_p2_world
from .graph import EpochGraph, build_epoch_graph
from .routing import RoutingSolution, compute_routes, congestion_penalty
from .traffic import FlowSet, generate_flows


def _failure_schedule(raw_failures: list[dict] | None, n_edges: int, seed: int, world=None) -> list[dict]:
    out = []
    if not raw_failures:
        return out
    rng = np.random.default_rng(seed + 991)
    n_sats = int(world.catalog.n_sats) if world is not None else 0
    eu = world.edges.u if world is not None else None
    ev = world.edges.v if world is not None else None
    for f in raw_failures:
        t0 = float(f.get("t_start_s", 0.0))
        dur = float(f.get("duration_s", 60.0))
        if "edge_indices" in f:
            edges = np.asarray(f["edge_indices"], dtype=np.int64)
        else:
            n = int(f.get("n_random_edges", 0))
            edges = rng.choice(n_edges, size=min(n, n_edges), replace=False).astype(np.int64) if n > 0 else np.zeros(0, dtype=np.int64)
        sats = np.zeros(0, dtype=np.int64)
        if world is not None and ("sat_indices" in f or "n_random_sats" in f):
            if "sat_indices" in f:
                sats = np.asarray(f["sat_indices"], dtype=np.int64)
            else:
                ns = int(f.get("n_random_sats", 0))
                sats = rng.choice(n_sats, size=min(ns, n_sats), replace=False).astype(np.int64) if ns > 0 else np.zeros(0, dtype=np.int64)
            if len(sats):
                inc = np.unique(np.where((np.isin(eu, sats)) | (np.isin(ev, sats)))[0].astype(np.int64))
                edges = np.unique(np.concatenate([edges, inc])).astype(np.int64)
        out.append({"t_start_s": t0, "t_end_s": t0 + dur, "edges": edges, "sats": sats,
                    "name": str(f.get("name", "failure"))})
    return out


def _failed_at(schedule: list[dict], t_s: float, n_edges: int, n_sats: int = 0):
    mask = np.zeros(n_edges, dtype=bool)
    smask = np.zeros(n_sats, dtype=bool)
    for f in schedule:
        if f["t_start_s"] - 1e-9 <= t_s < f["t_end_s"] - 1e-9:
            mask[f["edges"]] = True
            if "sats" in f and len(f["sats"]):
                smask[f["sats"]] = True
    return mask, smask


def _sample_metrics(graph: EpochGraph, od_items: list[tuple[float, list[int]]], edge_delay: np.ndarray, edge_loss: np.ndarray,
                    load: np.ndarray, q_gb: np.ndarray, overflow_gb: np.ndarray, dt: float,
                    cap: np.ndarray | None = None) -> dict:
    lat = np.empty(len(od_items), dtype=np.float64)
    loss = np.empty(len(od_items), dtype=np.float64)
    dem = np.empty(len(od_items), dtype=np.float64)
    thr = np.empty(len(od_items), dtype=np.float64)
    for i, (d, path) in enumerate(od_items):
        dem[i] = d
        if not path:
            lat[i] = 0.0; loss[i] = 0.0; thr[i] = d
            continue
        idx = np.asarray(path, dtype=np.int64)
        lat[i] = float(edge_delay[idx].sum())
        lp = edge_loss[idx]
        # probability at least one loss along path
        loss[i] = 1.0 - float(np.prod(1.0 - np.clip(lp, 0.0, 1.0)))
        thr[i] = d * (1.0 - loss[i])
    total_d = float(dem.sum()) or 1.0
    if cap is None:
        cap = graph.cap_gbps
    active_cap = cap > 0
    util = np.zeros_like(cap)
    util[active_cap] = load[active_cap] / np.maximum(cap[active_cap], 1e-12)
    weighted_lat = float((lat * dem).sum() / total_d)
    weighted_loss = float((loss * dem).sum() / total_d)
    return {
        "avg_latency_ms": weighted_lat,
        "p50_latency_ms": float(np.percentile(lat, 50)),
        "p95_latency_ms": float(np.percentile(lat, 95)),
        "p99_latency_ms": float(np.percentile(lat, 99)),
        "loss_prob": weighted_loss,
        "throughput_gbps": float(thr.sum()),
        "offered_gbps": float(total_d),
        "max_util": float(util[active_cap].max()) if active_cap.any() else 0.0,
        "avg_util": float(load[active_cap].sum() / np.maximum(cap[active_cap].sum(), 1e-12)) if active_cap.any() else 0.0,
        "congested_edges_90": int(np.sum(util > 0.90)),
        "queue_mb": float(q_gb.sum() * 1000.0),
        "loss_rate_gbps": float(overflow_gb.sum() / dt),
    }


def run_flow_simulation(
    cfg: P2Config,
    protocol: str,
    world=None,
    flow_set: FlowSet | None = None,
    save_dir: str | Path | None = None,
    verbose: bool = False,
    collect_epoch_loads: bool = False,
) -> dict:
    t_start = time.perf_counter()
    if world is None:
        world = build_p2_world(cfg)
    fcfg = cfg.flow
    duration = float(fcfg.get("duration_s", 600.0))
    routing_epoch_s = float(fcfg.get("routing_epoch_s", 60.0))
    dt_cfg = float(fcfg.get("queue_dt_s", 1.0))
    metric_step_s = float(fcfg.get("metric_step_s", 5.0))
    buffer_mult = float(fcfg.get("buffer_bdp_multiplier", 1.0))
    if flow_set is None:
        flow_set = generate_flows(world, fcfg)
    ods = [(int(r.src_k), int(r.dst_k), float(r.demand_gbps)) for r in flow_set.od_table.itertuples()]
    od_demand = flow_set.od_demand()
    total_demand = float(sum(d for _, _, d in ods))
    routing_cfg = cfg.raw.get("routing", {}) or {}
    protocol = str(protocol).lower()

    K = len(flow_set.active_gs_indices)
    E = int(world.edges.n_edges)
    gs_links = int(fcfg.get('gs_links_per_gs', 4))
    A = max(1, min(gs_links, max(max(int(world.ground_stations[int(i)].antennas), 1) for i in flow_set.active_gs_indices)))
    D = 2 * E + 2 * K * A
    q = np.zeros(D, dtype=np.float64)
    lost_gb = np.zeros(D, dtype=np.float64)       # overflow accumulated on each directed edge
    arrived_gb = np.zeros(D, dtype=np.float64)
    prev_load = np.zeros(D, dtype=np.float64)

    failures = _failure_schedule(cfg.raw.get("failures"), E, int(fcfg.get("seed", 20261221)), world)
    n_sats_world = int(world.catalog.n_sats)
    epoch_times = list(np.arange(0.0, duration + 1e-9, routing_epoch_s))
    if not epoch_times or abs(epoch_times[-1] - duration) > 1e-9:
        epoch_times.append(duration)

    step_rows: list[dict] = []
    epoch_rows: list[dict] = []
    epoch_loads: list[np.ndarray] = []
    first_paths: dict | None = None
    cw = float(routing_cfg.get("congestion_weight", 2.0))
    penalty_scale = float(routing_cfg.get("congestion_scale_ms", 25.0))
    damping_alpha = float(routing_cfg.get("damping_alpha", 1.0))
    cgr_penalty_ms = float(routing_cfg.get("cgr_outage_penalty_ms", 25.0))
    load_ema = np.zeros(D, dtype=np.float64)

    for ep_i, t_ep in enumerate(epoch_times[:-1]):
        t_next = float(epoch_times[ep_i + 1])
        T_ep = t_next - float(t_ep)
        if T_ep <= 1e-9:
            continue
        failed, failed_sats = _failed_at(failures, float(t_ep) + 1e-6, E, n_sats_world)
        graph = build_epoch_graph(world, flow_set.active_gs_indices, float(t_ep), failed_edges=failed,
                                  gs_links_per_gs=A, failed_sats=failed_sats)
        penalty = None
        if protocol in {"load_aware", "loadaware", "load_aware_ecmp", "la_ecmp", "mlp"}:
            penalty = congestion_penalty(load_ema, graph.cap_gbps, graph.active_dir, congestion_weight=cw, scale_ms=penalty_scale)
        elif protocol in {"cgr_lite", "cgr"}:
            penalty = np.zeros(D, dtype=np.float64)
            # one-epoch contact lookahead: penalise currently-active ISL edges that leave the contact set by t_next
            if t_next <= duration + 1e-9 and graph.n_isl_dir > 0:
                _, _, _, valid_next, _ = world.engine.isl_state(float(t_next))
                e_idx = np.arange(graph.n_isl_dir, dtype=np.int64) // 2
                cur_active = graph.active_dir[:graph.n_isl_dir]
                leave = cur_active & (~valid_next[e_idx])
                penalty[:graph.n_isl_dir] = np.where(leave, cgr_penalty_ms, 0.0)
        sol: RoutingSolution = compute_routes(protocol, graph, flow_set, world, penalty_ms=penalty, routing_cfg=routing_cfg)
        load = np.zeros(D, dtype=np.float64)
        for sk, dk, dem in ods:
            shares = None if sol.splits is None else sol.splits.get((sk, dk))
            if shares:
                # multipath (ECMP): the protocol gave a demand fraction per directed edge
                for eid, fr in shares.items():
                    load[int(eid)] += float(dem) * float(fr)
                continue
            path = sol.paths.get((sk, dk))
            if path is None:
                raise RuntimeError(f"missing path for OD ({sk},{dk}) at epoch {t_ep}")
            if path:
                np.add.at(load, np.asarray(path, dtype=np.int64), dem)
        if collect_epoch_loads:
            epoch_loads.append(load.copy())
        if first_paths is None:
            first_paths = dict(sol.paths)
        cap = graph.cap_gbps.copy()
        # P2-beta: shared gateway capacity in each direction. For every active GS, the total capacity
        # (feeder_capacity x antennas) is shared across the logical feeder slots that actually carry load
        # in that direction. This avoids treating each logical edge as an independent 80 Gbps pipe.
        for k in range(K):
            gi_ = int(flow_set.active_gs_indices[k])
            gs_ = world.ground_stations[gi_]
            total_cap = float(gs_.feeder_capacity_gbps) * max(int(gs_.antennas), 1)
            for dirs in (
                [int(graph.gs_attach_to_sat_dir[k, a]) for a in range(graph.antennas)
                 if int(graph.gs_attach_to_sat_dir[k, a]) >= 0],
                [int(graph.gs_attach_to_gs_dir[k, a]) for a in range(graph.antennas)
                 if int(graph.gs_attach_to_gs_dir[k, a]) >= 0],
            ):
                if not dirs:
                    continue
                loads = np.asarray([load[d] for d in dirs], dtype=np.float64)
                total = float(loads.sum())
                if total > total_cap:
                    # Shared node capacity: allocate proportionally to offered load when overloaded,
                    # so the sum of capacities equals the gateway's total capacity.
                    for d, ld in zip(dirs, loads):
                        cap[d] = total_cap * float(ld) / total if total > 0 else 0.0
                else:
                    for d in dirs:
                        cap[d] = total_cap
        base_delay = graph.delay_ms
        util_load = np.where(cap > 0, load / np.maximum(cap, 1e-12), 0.0)
        bi = int(np.argmax(util_load)) if len(util_load) else -1
        buffer_gb = np.where(cap > 0, buffer_mult * cap * base_delay / 1000.0, 0.0)
        dt = T_ep / max(int(round(T_ep / dt_cfg)), 1)
        n_steps = max(int(round(T_ep / dt)), 1)
        sample_every = max(1, int(round(metric_step_s / dt)))
        od_items = [(dem, sol.paths[(sk, dk)]) for sk, dk, dem in ods]

        for step in range(n_steps):
            arrivals = load * dt
            q = q + arrivals
            overflow = np.maximum(0.0, q - (cap * dt + buffer_gb))
            q = np.clip(q - cap * dt, 0.0, buffer_gb)
            lost_gb += overflow
            arrived_gb += arrivals
            is_sample = ((step + 1) % sample_every == 0) or (step == n_steps - 1)
            if is_sample:
                edge_delay = base_delay + np.where(cap > 0, q / np.maximum(cap, 1e-12) * 1000.0, 0.0)
                edge_loss = np.where(load > 0, np.clip(overflow / np.maximum(arrivals, 1e-12), 0.0, 1.0), 0.0)
                m = _sample_metrics(graph, od_items, edge_delay, edge_loss, load, q, overflow, dt, cap=cap)
                m["t_s"] = float(t_ep) + (step + 1) * dt
                m["epoch"] = int(ep_i)
                m["protocol"] = protocol
                step_rows.append(m)
        ep_samples = [r for r in step_rows if r["epoch"] == ep_i]
        last = ep_samples[-1] if ep_samples else {}
        epoch_rows.append({
            "epoch": int(ep_i), "t_s": float(t_ep), "T_epoch_s": float(T_ep),
            "total_demand_gbps": total_demand, "od_pairs": len(ods), "flows": len(flow_set.flows),
            "avg_hops": sol.avg_hops, "fallback_fraction": sol.fallback_fraction,
            "avg_sr_header_bytes": sol.avg_sr_header_bytes,
            "active_isl_edges": int(np.sum(graph.active_dir[: graph.n_isl_dir:2])),
            "active_gs_links": int(np.sum(graph.gs_attach_sat >= 0)),
            "failed_edges": int(failed.sum()),
            "bottleneck_dir": bi, "bottleneck_kind": ("gs" if bi >= 0 and graph.kind[bi] == 1 else "isl"),
            "bottleneck_load_gbps": float(load[bi]) if bi >= 0 else 0.0,
            "bottleneck_cap_gbps": float(cap[bi]) if bi >= 0 else 0.0,
            "bottleneck_util_load": float(util_load[bi]) if bi >= 0 else 0.0,
            "max_util_epoch": float(last.get("max_util", 0.0)),
            "avg_latency_ms_epoch": float(last.get("avg_latency_ms", 0.0)),
            "loss_prob_epoch": float(last.get("loss_prob", 0.0)),
            "routing_compute_s": round(float(sol.compute_time_s), 4),
        })
        prev_load = load.copy()
        if damping_alpha < 1.0:
            load_ema = damping_alpha * load + (1.0 - damping_alpha) * load_ema
        else:
            load_ema = load.copy()
        if verbose:
            print(f"[{protocol}] epoch {ep_i} t={t_ep:.0f}s hops={sol.avg_hops:.1f} fallback={sol.fallback_fraction:.2%} "
                  f"max_util={last.get('max_util', 0):.2f} lat={last.get('avg_latency_ms', 0):.1f}ms loss={last.get('loss_prob', 0):.3%}")

    steps = pd.DataFrame(step_rows)
    epochs = pd.DataFrame(epoch_rows)
    offered_gb = total_demand * duration
    edge_overflow_gb = float(lost_gb.sum())
    loss_prob_mean = float(steps["loss_prob"].mean()) if len(steps) else 0.0
    delivery_ratio = float(max(0.0, min(1.0, 1.0 - loss_prob_mean)))
    summary = {
        "protocol": protocol,
        "scenario_id": cfg.scenario_id,
        "source": world.catalog.source,
        "n_sats": int(world.catalog.n_sats),
        "n_ground_stations_total": len(world.ground_stations),
        "active_gs": int(K),
        "n_flows": int(len(flow_set.flows)),
        "od_pairs": int(len(ods)),
        "total_demand_gbps": total_demand,
        "load_fraction": float(flow_set.load_fraction),
        "traffic_model": flow_set.model,
        "duration_s": duration,
        "routing_epoch_s": routing_epoch_s,
        "queue_dt_s": float(dt_cfg),
        "buffer_bdp_multiplier": buffer_mult,
        "offered_gb": offered_gb,
        "edge_overflow_gb_sum": edge_overflow_gb,
        "delivery_ratio": delivery_ratio,
        "avg_hops": float(epochs["avg_hops"].mean()) if len(epochs) else 0.0,
        "max_hops": int(max((len(p) for p in []), default=0)) if False else None,
        "fallback_fraction": float(epochs["fallback_fraction"].mean()) if len(epochs) else 0.0,
        "avg_sr_header_bytes": float(epochs["avg_sr_header_bytes"].mean()) if len(epochs) else 0.0,
        "latency_ms_mean": float(steps["avg_latency_ms"].mean()) if len(steps) else 0.0,
        "latency_ms_p50_step_mean": float(steps["p50_latency_ms"].mean()) if len(steps) else 0.0,
        "latency_ms_p95_step_mean": float(steps["p95_latency_ms"].mean()) if len(steps) else 0.0,
        "latency_ms_p99_step_mean": float(steps["p99_latency_ms"].mean()) if len(steps) else 0.0,
        "loss_prob_mean": loss_prob_mean,
        "loss_prob_max": float(steps["loss_prob"].max()) if len(steps) else 0.0,
        "throughput_gbps_mean": float(steps["throughput_gbps"].mean()) if len(steps) else 0.0,
        "max_util": float(steps["max_util"].max()) if len(steps) else 0.0,
        "avg_util": float(steps["avg_util"].mean()) if len(steps) else 0.0,
        "congested_edge_samples_gt90": int(steps["congested_edges_90"].sum()) if len(steps) else 0,
        "peak_queue_mb": float(steps["queue_mb"].max()) if len(steps) else 0.0,
        "peak_loss_rate_gbps": float(steps["loss_rate_gbps"].max()) if len(steps) else 0.0,
        "compute_time_s": float(time.perf_counter() - t_start),
        "bottleneck_kind_mode": (epochs["bottleneck_kind"].mode().iloc[0] if len(epochs) else None),
        "bottleneck_load_mean_gbps": float(epochs["bottleneck_load_gbps"].mean()) if len(epochs) else 0.0,
        "bottleneck_cap_mean_gbps": float(epochs["bottleneck_cap_gbps"].mean()) if len(epochs) else 0.0,
        "state_summary": sol.state_summary,
        "notes": sol.notes,
        "routing_epochs": int(len(epochs)),
    }
    # max hops across epochs (recompute from last solution notes not stored); derive from epoch table unavailable -> omit synthetic value
    summary.pop("max_hops", None)
    if save_dir:
        out = Path(save_dir); out.mkdir(parents=True, exist_ok=True)
        steps.to_csv(out / f"{protocol}_steps.csv", index=False)
        epochs.to_csv(out / f"{protocol}_epochs.csv", index=False)
        flow_set.od_table.to_csv(out / "od_table.csv", index=False)
        (out / f"{protocol}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    out = {"summary": summary, "steps": steps, "epochs": epochs, "flow_set": flow_set}
    if collect_epoch_loads:
        out["epoch_loads"] = epoch_loads
        out["epoch_times"] = [float(t) for t in epoch_times[:-1]]
        out["paths_first"] = first_paths
        out["active_gs_indices"] = flow_set.active_gs_indices
    return out
