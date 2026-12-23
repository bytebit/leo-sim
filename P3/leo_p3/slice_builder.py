"""K3-alpha slice builder: turn a K2 flow-level run (with epoch loads) into a packet-level slice.

A slice is one OD path taken from the flow-level routing solution.  Every directed link on the
path becomes a packet-level link whose capacity is reduced by the K2 background load in each
routing epoch (including the shared ground-station capacity accounting of P2-beta).  The probe
flow is an *additional* foreground flow placed on the same path; it never replaces background
traffic, so its own packets compete only for the residual capacity.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .packet_engine import FlowSpec, LinkSpec

STRATEGIES = ("max_demand", "min_demand", "median_demand", "max_headroom")


# --------------------------------------------------------------------------- epoch helpers
def _epoch_table(result: dict) -> tuple[list[float], list[float]]:
    """Return epoch start times and lengths, restricted to the leading uniform-length prefix."""
    times = [float(t) for t in result["epoch_times"]]
    epochs = result.get("epochs")
    cols = list(getattr(epochs, "columns", []))
    if "T_epoch_s" in cols:
        lens = [float(x) for x in epochs["T_epoch_s"].tolist()][: len(times)]
    elif "t_s" in cols:
        ts = [float(x) for x in epochs["t_s"].tolist()][: len(times)]
        lens = [(ts[i + 1] - ts[i]) if i + 1 < len(ts) else (ts[-1] - ts[0] if len(ts) > 1 else 0.0) for i in range(len(ts))]
    else:
        lens = [times[i + 1] - times[i] for i in range(len(times) - 1)] + [1.0]
    if not lens or lens[0] <= 0:
        raise ValueError("flow-level result has no usable epochs")
    t0 = lens[0]
    n = 1
    while n < len(lens) and abs(lens[n] - t0) <= 1e-6 * max(1.0, t0):
        n += 1
    return times[:n], lens[:n]


def _gs_edge_dirs(graph, edge_id: int):
    """For a ground-station feeder edge return (k, slot_dir_ids) in the same direction."""
    for k in range(len(graph.gs_attach_sat)):
        to_sat = [int(x) for x in graph.gs_attach_to_sat_dir[k] if int(x) >= 0]
        if edge_id in to_sat:
            return k, to_sat
        to_gs = [int(x) for x in graph.gs_attach_to_gs_dir[k] if int(x) >= 0]
        if edge_id in to_gs:
            return k, to_gs
    return None, []


def _make_cap_series_fn(world, graph, loads: list[np.ndarray]):
    """Per-epoch effective capacity of a directed edge, replicating P2-beta shared-GS accounting."""
    cache: dict[int, list[float]] = {}

    def cap_series(edge_id) -> list[float]:
        e = int(edge_id)
        if e in cache:
            return cache[e]
        if int(graph.kind[e]) == 0:
            out = [float(graph.cap_gbps[e])] * len(loads)
        else:
            k, dirs = _gs_edge_dirs(graph, e)
            if k is None:
                out = [float(graph.cap_gbps[e])] * len(loads)
            else:
                gi = int(graph.active_gs_indices[k])
                gs = world.ground_stations[gi]
                total_cap = float(gs.feeder_capacity_gbps) * max(int(gs.antennas), 1)
                out = []
                for load in loads:
                    tot = float(sum(float(load[d]) for d in dirs))
                    if tot > total_cap:
                        out.append(total_cap * float(load[e]) / tot if tot > 0 else 0.0)
                    else:
                        out.append(total_cap)
        cache[e] = out
        return out

    return cap_series


# --------------------------------------------------------------------------- OD selection
def select_od(paths: dict, demand: dict, strategy: str = "max_demand", od_key=None, headroom_fn=None):
    """Pick the OD whose path becomes the slice.  Deterministic tie-breaking by (src, dst)."""
    if strategy not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy!r}; choose from {STRATEGIES}")
    if od_key is not None:
        key = (int(od_key[0]), int(od_key[1]))
        if key not in paths:
            raise KeyError(f"OD {key} is not in paths_first")
        if not paths[key]:
            raise ValueError(f"OD {key} has an empty (fallback) path and cannot be sliced")
        return key
    cands = [tuple(k) for k, p in paths.items() if p]
    if not cands:
        raise ValueError("no OD with a non-empty path")

    def dem(k):
        return float(demand.get(k, 0.0))

    if strategy == "max_demand":
        return max(cands, key=lambda k: (dem(k), -int(k[0]), -int(k[1])))
    if strategy == "min_demand":
        return min(cands, key=lambda k: (dem(k), int(k[0]), int(k[1])))
    if strategy == "median_demand":
        cs = sorted(cands, key=lambda k: (dem(k), int(k[0]), int(k[1])))
        return cs[(len(cs) - 1) // 2]
    if headroom_fn is None:
        raise ValueError("strategy max_headroom requires headroom_fn")
    return max(cands, key=lambda k: (float(headroom_fn(k)), -dem(k), -int(k[0]), -int(k[1])))


# --------------------------------------------------------------------------- slice construction
def _link_row(graph, e: int, loads: list[np.ndarray], cap_series, buffer_ms: float) -> dict:
    """One packet-level link description (per-epoch background and effective capacity)."""
    e = int(e)
    n_ep = len(loads)
    kind = int(graph.kind[e])
    cap_nom = float(graph.cap_gbps[e])
    delay = float(graph.delay_ms[e])
    cs = [float(x) for x in cap_series(e)]
    bg = [float(loads[ep][e]) for ep in range(n_ep)]
    res = [max(0.0, c - b) for c, b in zip(cs, bg)]
    cap_buf = float(np.mean(cs)) if float(np.mean(cs)) > 0 else cap_nom
    buf = int(round(float(buffer_ms) * 1e-3 * cap_buf * 1e9 / 8.0))
    if buf <= 0:
        raise ValueError(f"link {e} would have a zero-byte buffer (effective capacity is zero)")
    return {
        "link_id": e, "kind": "isl" if kind == 0 else "gs",
        "from_node": int(graph.dir_from[e]), "to_node": int(graph.dir_to[e]),
        "from_type": "sat" if int(graph.dir_from[e]) < int(graph.n_sats) else "gs",
        "to_type": "sat" if int(graph.dir_to[e]) < int(graph.n_sats) else "gs",
        "cap_nominal_gbps": cap_nom, "delay_ms": delay, "buffer_bytes": buf,
        "cap_eff_gbps": cs, "bg_gbps": bg, "residual_gbps": res,
    }


def build_slice_spec(result: dict, world, od_key=None, strategy: str = "max_demand",
                     buffer_ms: float = 1.0, protocol: str = "sp") -> dict:
    if "epoch_loads" not in result:
        raise ValueError("flow-level result must be produced with collect_epoch_loads=True")
    from leo_p2.graph import build_epoch_graph

    times, lens = _epoch_table(result)
    loads = [np.asarray(a, dtype=np.float64) for a in result["epoch_loads"][: len(lens)]]
    n_ep = len(loads)
    T = float(lens[0])
    active_gs = np.asarray(result["active_gs_indices"], dtype=np.int64)
    graph = build_epoch_graph(world, active_gs, float(times[0]))
    cap_series = _make_cap_series_fn(world, graph, loads)
    paths = {tuple(k): v for k, v in result["paths_first"].items()}
    demand = result["flow_set"].od_demand()

    def headroom(k):
        best = float("inf")
        for e in paths[k]:
            cs = cap_series(e)
            for ep in range(n_ep):
                best = min(best, max(0.0, cs[ep] - float(loads[ep][int(e)])))
        return best

    key = select_od(paths, demand, strategy=strategy, od_key=od_key, headroom_fn=headroom)
    path = [int(e) for e in paths[key]]
    if not path:
        raise ValueError(f"OD {key} has an empty path")
    for e in path:
        if e < 0 or e >= int(graph.n_dir):
            raise ValueError(f"path edge {e} is outside the epoch graph (n_dir={graph.n_dir})")

    link_rows = []
    for e in path:
        link_rows.append(_link_row(graph, e, loads, cap_series, buffer_ms))

    util = []
    for r in link_rows:
        m = float(np.mean(r["cap_eff_gbps"]))
        util.append(float(np.mean(r["bg_gbps"])) / m if m > 0 else math.inf)
    bi = int(np.argmax(util))
    spec = {
        "slice_version": "p3alpha-1",
        "protocol": protocol,
        "strategy": strategy if od_key is None else "explicit",
        "od": {"src_k": int(key[0]), "dst_k": int(key[1]),
               "demand_gbps": float(demand.get(tuple(key), 0.0)),
               "src_gs_index": int(active_gs[int(key[0])]), "dst_gs_index": int(active_gs[int(key[1])])},
        "window": {"duration_s": float(n_ep * T), "epoch_len_s": float(T), "n_epochs": int(n_ep),
                   "epoch_times_s": [float(x) for x in times]},
        "buffer_ms": float(buffer_ms),
        "path": path, "path_len_hops": len(path),
        "path_prop_delay_ms": float(sum(r["delay_ms"] for r in link_rows)),
        "links": link_rows,
        "bottleneck": {"link_id": link_rows[bi]["link_id"], "kind": link_rows[bi]["kind"],
                       "util_mean": util[bi] if math.isfinite(util[bi]) else None,
                       "cap_eff_mean_gbps": float(np.mean(link_rows[bi]["cap_eff_gbps"])),
                       "bg_mean_gbps": float(np.mean(link_rows[bi]["bg_gbps"])),
                       "residual_mean_gbps": float(np.mean(link_rows[bi]["residual_gbps"]))},
        "min_residual_gbps": float(min(min(r["residual_gbps"]) for r in link_rows)),
        "min_residual_epoch0_gbps": float(min(r["residual_gbps"][0] for r in link_rows)),
        "max_residual_epoch0_gbps": float(max(r["residual_gbps"][0] for r in link_rows)),
        "packet_bytes_default": 1200,
    }
    return spec


def build_multipath_spec(result: dict, world, od_key=None, strategy: str = "max_headroom",
                         buffer_ms: float = 1.0, protocol: str = "sp", n_alt: int = 1,
                         penalty_ms: float = 1e6) -> dict:
    """Slice spec with 1..n_alt edge-disjoint alternate paths for the same OD (for MPQUIC).

    Alternate paths are computed on the epoch-0 graph with the primary path edges heavily penalised
    (Dijkstra on `graph.active_weights(penalty)`); a path that shares any edge with an earlier one is
    rejected.  All paths share the same OD, window and per-epoch background series.
    """
    from leo_p2.graph import build_epoch_graph
    from leo_p2.routing import dijkstra, reconstruct_path

    spec = build_slice_spec(result, world, od_key=od_key, strategy=strategy, buffer_ms=buffer_ms, protocol=protocol)
    if n_alt < 1:
        return spec
    times, lens = _epoch_table(result)
    loads = [np.asarray(a, dtype=np.float64) for a in result["epoch_loads"][: len(lens)]]
    active_gs = np.asarray(result["active_gs_indices"], dtype=np.int64)
    graph = build_epoch_graph(world, active_gs, float(times[0]))
    cap_series = _make_cap_series_fn(world, graph, loads)
    src = int(graph.gs_node(spec["od"]["src_k"]))
    dst = int(graph.gs_node(spec["od"]["dst_k"]))
    known = {int(r["link_id"]) for r in spec["links"]}
    penalized = list(spec["path"])
    alt_paths: list[list[int]] = []
    for _ in range(int(n_alt)):
        penalty = np.zeros(int(graph.n_dir), dtype=np.float64)
        penalty[penalized] = float(penalty_ms)
        _, pn, pe = dijkstra(graph.adj, graph.active_weights(penalty), src, int(graph.n_nodes))
        p = reconstruct_path(pn, pe, src, dst)
        if not p or (set(int(e) for e in p) & set(penalized)):
            break
        alt_paths.append([int(e) for e in p])
        penalized.extend(int(e) for e in p)
        for e in p:
            e = int(e)
            if e not in known:
                spec["links"].append(_link_row(graph, e, loads, cap_series, buffer_ms))
                known.add(e)
    if not alt_paths:
        raise ValueError("no edge-disjoint alternate path found for this OD")
    spec["slice_version"] = "p3beta-1"
    spec["alt_paths"] = alt_paths
    spec["paths"] = [list(spec["path"])] + alt_paths
    spec["n_paths"] = len(spec["paths"])
    row_by_id = {int(r["link_id"]): r for r in spec["links"]}
    infos = []
    for pid, p in enumerate(spec["paths"]):
        rows = [row_by_id[int(e)] for e in p]
        utils = [float(np.mean(r["bg_gbps"])) / max(float(np.mean(r["cap_eff_gbps"])), 1e-12) for r in rows]
        infos.append({
            "path_id": pid, "hops": len(p),
            "prop_delay_ms": float(sum(r["delay_ms"] for r in rows)),
            "min_residual_epoch0_gbps": float(min(r["residual_gbps"][0] for r in rows)),
            "min_residual_mean_gbps": float(min(float(np.mean(r["residual_gbps"])) for r in rows)),
            "bottleneck_link": int(rows[int(np.argmax(utils))]["link_id"]),
        })
    spec["path_infos"] = infos
    return spec


# --------------------------------------------------------------------------- spec -> simulator inputs
def link_specs_from_spec(spec: dict, cap_scale: float = 1.0) -> list[LinkSpec]:
    """Build LinkSpec objects from a slice spec; `cap_scale` scales capacities AND background loads.

    Scaling both keeps the residual/capacity ratio, buffer time constant (`buffer_ms`) and all
    propagation delays unchanged while shrinking the bandwidth-delay product (useful for transport
    experiments that would otherwise need millions of in-flight packets).
    """
    scale = float(cap_scale)
    if scale <= 0:
        raise ValueError("cap_scale must be positive")
    out = []
    T = float(spec["window"]["epoch_len_s"])
    buffer_ms = float(spec.get("buffer_ms", 1.0))
    for r in spec["links"]:
        cs = [float(x) * scale for x in r["cap_eff_gbps"]]
        bg = [float(x) * scale for x in r["bg_gbps"]]
        if scale == 1.0:
            buf = int(r["buffer_bytes"])
        else:
            cap_mean = sum(cs) / max(1, len(cs))
            if cap_mean <= 0:
                raise ValueError(f"link {r['link_id']} has zero mean effective capacity after scaling")
            buf = max(1, int(round(buffer_ms * 1e-3 * cap_mean * 1e9 / 8.0)))
        out.append(LinkSpec(
            link_id=int(r["link_id"]), cap_gbps=float(r["cap_nominal_gbps"]) * scale,
            prop_delay_ms=float(r["delay_ms"]), buffer_bytes=buf,
            bg_gbps=bg, bg_step_s=T, cap_series=cs,
            name=f"{r['kind']}:{r['from_node']}->{r['to_node']}"))
    return out


def clean_link_specs(spec: dict, cap_scale: float = 1.0) -> list[LinkSpec]:
    """Same links with the K2 background removed (zero-background capacity control)."""
    out = []
    for ls in link_specs_from_spec(spec, cap_scale=cap_scale):
        out.append(LinkSpec(link_id=ls.link_id, cap_gbps=ls.cap_gbps, prop_delay_ms=ls.prop_delay_ms,
                            buffer_bytes=ls.buffer_bytes, bg_gbps=[0.0] * max(1, len(ls.bg_gbps or [0.0])),
                            bg_step_s=ls.bg_step_s, cap_series=ls.cap_series, name=ls.name))
    return out


def make_probe_flow(spec: dict, rate_gbps: float, packet_bytes: int = 1200, start_s: float = 0.0,
                    probe_duration_s: float = 2.0, flow_id: int = 0, protocol: str = "cbr") -> FlowSpec:
    return FlowSpec(flow_id=int(flow_id), path=[int(r["link_id"]) for r in spec["links"]],
                    rate_gbps=float(rate_gbps), packet_bytes=int(packet_bytes),
                    start_s=float(start_s), end_s=float(start_s) + float(probe_duration_s), protocol=protocol)


def probe_epoch_min_residual(spec: dict, probe_start_s: float = 0.0) -> float:
    """Minimum residual capacity over path links in the epoch in which the probe starts."""
    T = float(spec["window"]["epoch_len_s"])
    idx = int(max(0.0, float(probe_start_s)) // T)
    best = math.inf
    for r in spec["links"]:
        res = r["residual_gbps"]
        best = min(best, float(res[min(idx, len(res) - 1)]))
    return float(best)


def save_spec(spec: dict, path: str | Path) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")


def load_spec(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))
