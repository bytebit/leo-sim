"""Routing plugins for the P2 flow-level engine (alpha set).

Implemented baselines:
  - sp          : centralized snapshot shortest path (delay metric, oracle upper bound)
  - srv6        : source-routed paths over SP (SRv6-style segment list overhead accounting)
  - load_aware  : SP with congestion penalty from previous-epoch link utilisation
  - geogrid     : greedy geographic forwarding toward destination GS with SP fallback
  - hierls      : two-level hub/area routing (local hub trees + area graph + GS bridges)
"""
from __future__ import annotations

from dataclasses import dataclass, field
import heapq
import math
import time

import numpy as np

from .p1bridge import ecef_to_geodetic

INF = float("inf")


@dataclass
class RoutingSolution:
    protocol: str
    paths: dict[tuple[int, int], list[int]]
    fallback_fraction: float = 0.0
    avg_hops: float = 0.0
    avg_segments: float = 0.0
    avg_sr_header_bytes: float = 0.0
    state_summary: dict = field(default_factory=dict)
    notes: str = ""
    compute_time_s: float = 0.0
    splits: dict | None = None      # optional multipath: (sk,dk) -> {directed edge id: demand fraction}


def dijkstra(adj, weight, src: int, n_nodes: int):
    dist = [INF] * n_nodes
    prev_node = [-1] * n_nodes
    prev_edge = [-1] * n_nodes
    dist[src] = 0.0
    pq = [(0.0, src)]
    heappop, heappush = heapq.heappop, heapq.heappush
    while pq:
        d, u = heappop(pq)
        if d != dist[u]:
            continue
        for v, eid in adj[u]:
            nd = d + float(weight[eid])
            if nd < dist[v]:
                dist[v] = nd
                prev_node[v] = u
                prev_edge[v] = eid
                heappush(pq, (nd, v))
    return dist, prev_node, prev_edge


def reconstruct_path(prev_node, prev_edge, src: int, dst: int) -> list[int] | None:
    if src == dst:
        return []
    if prev_edge[dst] == -1:
        return None
    path = []
    cur = dst
    seen = 0
    while cur != src:
        eid = prev_edge[cur]
        if eid == -1:
            return None
        path.append(int(eid))
        cur = prev_node[cur]
        seen += 1
        if seen > len(prev_node) + 2:
            return None
    path.reverse()
    return path


def validate_path(graph, path: list[int], src_node: int, dst_node: int) -> bool:
    cur = int(src_node)
    for eid in path:
        if eid < 0 or eid >= graph.n_dir or not graph.active_dir[eid]:
            return False
        if int(graph.dir_from[eid]) == cur:
            cur = int(graph.dir_to[eid])
        elif int(graph.dir_to[eid]) == cur:
            cur = int(graph.dir_from[eid])
        else:
            return False
    return cur == int(dst_node)


def _ods(flow_set):
    return [(int(r.src_k), int(r.dst_k), float(r.demand_gbps)) for r in flow_set.od_table.itertuples()]


def _hop_stats(paths: dict, flow_set) -> tuple[float, float]:
    demand = flow_set.od_demand()
    total = sum(demand.values())
    if total <= 0 or not paths:
        return 0.0, 0.0
    weighted = sum(len(paths[k]) * demand[k] for k in paths if k in demand)
    max_h = max((len(p) for p in paths.values()), default=0)
    return float(weighted / total), float(max_h)


def _sp_paths(graph, flow_set, weight) -> tuple[dict, float, dict]:
    n = graph.n_nodes
    demand = flow_set.od_demand()
    by_src: dict[int, list[int]] = {}
    for (sk, dk) in demand:
        by_src.setdefault(sk, []).append(dk)
    paths: dict[tuple[int, int], list[int]] = {}
    for sk, dsts in by_src.items():
        src_node = graph.gs_node(sk)
        dist, pn, pe = dijkstra(graph.adj, weight, src_node, n)
        for dk in dsts:
            dst_node = graph.gs_node(dk)
            p = reconstruct_path(pn, pe, src_node, dst_node)
            if p is None:
                raise RuntimeError(f"no path for OD ({sk},{dk}) in {graph.t_s}s graph")
            paths[(sk, dk)] = p
    return paths, float(len(by_src)), {"per_source_dijkstra": True}


def route_sp(graph, flow_set, weight, protocol="sp") -> RoutingSolution:
    t0 = time.perf_counter()
    paths, _, state = _sp_paths(graph, flow_set, weight)
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h, state_summary=state,
                           notes=f"centralized snapshot Dijkstra; max_hops={max_h:.0f}", compute_time_s=time.perf_counter() - t0)


def route_srv6(graph, flow_set, weight) -> RoutingSolution:
    t0 = time.perf_counter()
    paths, _, state = _sp_paths(graph, flow_set, weight)
    demand = flow_set.od_demand()
    total = sum(demand.values()) or 1.0
    # IPv6 base header 40 B + SRH fixed 8 B + 16 B per 128-bit SID
    hdr = sum((40.0 + 8.0 + 16.0 * len(paths[k])) * demand[k] for k in paths if k in demand) / total
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(protocol="srv6", paths=paths, avg_hops=avg_h, avg_segments=avg_h, avg_sr_header_bytes=float(hdr),
                           state_summary={**state, "header_model": "40B IPv6 + 8B SRH + 16B per segment"},
                           notes="source-routed SRv6-style paths over SP; header bytes counted, flow-level path same as SP",
                           compute_time_s=time.perf_counter() - t0)


def congestion_penalty(prev_load_gbps: np.ndarray, cap_gbps: np.ndarray, active_dir: np.ndarray,
                       congestion_weight: float = 2.0, scale_ms: float = 25.0) -> np.ndarray:
    util = np.where(cap_gbps > 0, prev_load_gbps / np.maximum(cap_gbps, 1e-9), 0.0)
    util = np.clip(util, 0.0, 2.0)
    pen = scale_ms * congestion_weight * util * util
    return np.where(active_dir, pen, 0.0)


def route_load_aware(graph, flow_set, weight, protocol="load_aware") -> RoutingSolution:
    t0 = time.perf_counter()
    paths, _, state = _sp_paths(graph, flow_set, weight)
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h,
                           state_summary={**state, "cost": "delay + congestion_penalty(prev epoch utilisation^2)"},
                           notes=f"congestion-aware Dijkstra; max_hops={max_h:.0f}", compute_time_s=time.perf_counter() - t0)


def route_hop_count(graph, flow_set, weight=None, protocol="hop_count") -> RoutingSolution:
    """Example plug-in protocol: least-hop routing with a tiny delay tie-break.

    This is the template used in docs/如何仿真一个新的星间路由协议.md: ignore the delay-based
    `weight` passed by the engine, build your own per-directed-edge weight of length graph.n_dir
    (inactive edges get a huge cost), call Dijkstra/reconstruct_path per source, and return a
    RoutingSolution with a path for every OD in flow_set.od_demand().
    """
    t0 = time.perf_counter()
    hop_weight = np.where(graph.active_dir, 1.0 + 1e-3 * graph.delay_ms, 1e12)
    paths, _, state = _sp_paths(graph, flow_set, hop_weight)
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h,
                           state_summary={**state, "cost": "1 per hop + 1e-3*delay_ms tie-break"},
                           notes=f"least-hop routing (delay tie-break); max_hops={max_h:.0f}",
                           compute_time_s=time.perf_counter() - t0)


RIP_MAX_HOPS = 15


def route_rip_like(graph, flow_set, weight=None, protocol="rip_like", max_hops: int = RIP_MAX_HOPS) -> RoutingSolution:
    """RIP-style reference: pure hop count plus the classic 15-hop diameter limit.

    RIP is a distance-vector protocol whose metric is the hop count with "16 = infinity".
    Inside this platform (no control plane) the metric is simply the least-hop shortest path;
    the engine requires a path for every OD, so paths longer than `max_hops` are still returned
    but counted in `state_summary` (`ods_over_limit`, `demand_fraction_over_limit`) - that
    share is what a real RIP domain could not reach.
    """
    t0 = time.perf_counter()
    hop_weight = np.where(graph.active_dir, 1.0, 1e12)       # pure hops (no delay tie-break)
    paths, _, state = _sp_paths(graph, flow_set, hop_weight)
    demand = flow_set.od_demand()
    total = sum(demand.values()) or 1.0
    over = [k for k, p_ in paths.items() if len(p_) > max_hops]
    over_demand = sum(demand.get(k, 0.0) for k in over)
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h,
                           state_summary={**state, "rip_max_hops": int(max_hops),
                                          "ods_over_limit": len(over),
                                          "demand_fraction_over_limit": float(over_demand / total)},
                           notes=(f"RIP-style hop count; {len(over)} ODs ({100.0 * over_demand / total:.1f}% of demand) "
                                  f"exceed the {max_hops}-hop RIP limit; max_hops={max_h:.0f}"),
                           compute_time_s=time.perf_counter() - t0)


def route_ospf_like(graph, flow_set, weight=None, protocol="ospf_like", ref_gbps: float = 100.0) -> RoutingSolution:
    """OSPF-style reference: integer interface cost = max(1, floor(reference_bw / link_bw)).

    With this repository's capacities (ISL 100-200 Gbps, GS feeder 80 Gbps) and a typical
    reference bandwidth (10-100 Gbps) every active link rounds to cost 1, so the default OSPF
    metric degenerates to least-hop routing - and without a delay term the equal-hop ties are
    broken arbitrarily (OSPF would spread them as ECMP; here one shortest-tree path is kept).
    `state_summary` reports how many active links actually got cost 1.
    """
    t0 = time.perf_counter()
    cost = np.maximum(1.0, np.floor(ref_gbps / np.maximum(graph.cap_gbps, 1e-9)))
    ospf_weight = np.where(graph.active_dir, cost, 1e12)
    paths, _, state = _sp_paths(graph, flow_set, ospf_weight)
    avg_h, max_h = _hop_stats(paths, flow_set)
    act = graph.active_dir
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h,
                           state_summary={**state, "ospf_reference_gbps": float(ref_gbps),
                                          "active_edges": int(np.sum(act)),
                                          "active_edges_cost_1": int(np.sum(act & (ospf_weight <= 1.0)))},
                           notes=(f"OSPF-style cost = max(1, floor({ref_gbps:g} Gbps / link bw)); "
                                  f"{int(np.sum(act & (ospf_weight <= 1.0)))}/{int(np.sum(act))} active links cost 1; "
                                  f"max_hops={max_h:.0f}"),
                           compute_time_s=time.perf_counter() - t0)


def _reverse_adj(graph):
    rev = [[] for _ in range(graph.n_nodes)]
    for u in range(graph.n_nodes):
        for v, eid in graph.adj[u]:
            rev[v].append((u, int(eid)))
    return rev


def route_ecmp(graph, flow_set, weight, protocol="ecmp", tol=1e-6, slack_ms=0.0) -> RoutingSolution:
    """Equal-cost multipath (ECMP) over the per-destination shortest-path DAG (fluid model).

    For every destination GS, Dijkstra from the destination over the reversed graph gives
    dist[u] (cost to the destination).  At each node u the traffic is split **equally** among
    the next hops v with dist[u] = w(u,v) + dist[v]; the split is propagated from the source in
    decreasing dist order, so `splits[(sk,dk)]` maps every directed edge id to the fraction of
    that OD's demand carried on it.  `paths[(sk,dk)]` keeps one primary shortest path (first
    next hop in adjacency order) for tooling that needs a single path (e.g. P3 slicing).

    With the engine's delay weight exact ties are rare (ECMP then equals SP); the `ecmp_hop`
    registration uses one unit per active edge so that ties (and splitting) actually occur.
    Per-OD sampled latency still follows the primary path - an accepted approximation.

    ``slack_ms > 0`` relaxes the tie set: a next hop qualifies when ``dist[v] + w <= dist[u] + slack_ms``
    and ``dist[v] < dist[u]`` (strictly decreasing distance keeps the DAG acyclic).  With the LoadAware
    weight (delay + congestion penalty of the previous epoch) this becomes a congestion-aware multipath
    (``load_aware_ecmp``): near-cost paths are used and congestion pushes traffic to the cheaper ones.
    """
    t0 = time.perf_counter()
    demand = flow_set.od_demand()
    by_dst: dict[int, list[int]] = {}
    for (sk, dk) in demand:
        by_dst.setdefault(dk, []).append(sk)
    rev = _reverse_adj(graph)
    n = graph.n_nodes
    w = np.asarray(weight, dtype=np.float64)
    paths: dict[tuple[int, int], list[int]] = {}
    splits: dict[tuple[int, int], dict[int, float]] = {}
    n_tied = 0
    exp_hops = 0.0
    total = float(sum(demand.values())) or 1.0
    for dk, srcs in by_dst.items():
        dst_node = graph.gs_node(dk)
        dist, _, _ = dijkstra(rev, w, dst_node, n)
        for sk in srcs:
            src_node = graph.gs_node(sk)
            if not math.isfinite(dist[src_node]):
                raise RuntimeError(f"no path for OD ({sk},{dk}) in {graph.t_s}s graph")

            def _nexts(u):
                if slack_ms > 0.0:
                    limit = dist[u] + slack_ms + tol
                    return [(v, eid) for (v, eid) in graph.adj[u]
                            if dist[v] < dist[u] and dist[v] + w[eid] <= limit]
                return [(v, eid) for (v, eid) in graph.adj[u] if dist[v] + w[eid] <= dist[u] + tol]

            # forward propagation from the source (nodes are visited in decreasing dist order)
            prob: dict[int, float] = {src_node: 1.0}
            done: set[int] = set()
            heap = [(-dist[src_node], src_node)]
            shares: dict[int, float] = {}
            while heap:
                _, u = heapq.heappop(heap)
                if u in done:
                    continue
                done.add(u)
                pu = prob.get(u, 0.0)
                if u == dst_node or pu <= 0.0:
                    continue
                nxt = _nexts(u)
                if not nxt:
                    continue
                k = len(nxt)
                for v, eid in nxt:
                    shares[int(eid)] = shares.get(int(eid), 0.0) + pu / k
                    prob[v] = prob.get(v, 0.0) + pu / k
                    heapq.heappush(heap, (-dist[v], v))
            if len(_nexts(src_node)) > 1:
                n_tied += 1
            # primary path: always take the first next hop
            path: list[int] = []
            cur = src_node
            guard = 0
            while cur != dst_node and guard <= n:
                nxt = _nexts(cur)
                if not nxt:
                    break
                v, eid = nxt[0]
                path.append(int(eid))
                cur = v
                guard += 1
            key = (int(sk), int(dk))
            paths[key] = path
            splits[key] = shares
            exp_hops += float(demand[key]) * sum(shares.values())
    avg_h = exp_hops / total
    return RoutingSolution(protocol=protocol, paths=paths, avg_hops=avg_h, avg_segments=avg_h,
                           state_summary={"per_destination_dijkstra": True, "n_ods": len(paths),
                                          "ods_with_multiple_next_hops": int(n_tied),
                                          "multipath_mean_edges_per_od":
                                              float(sum(len(s) for s in splits.values()) / max(len(splits), 1)),
                                          "slack_ms": float(slack_ms),
                                          "split": ("equal among near-cost next hops within slack_ms (per destination DAG)"
                                                    if slack_ms > 0 else
                                                    "equal among equal-cost next hops (per destination SPT)")},
                           notes=(f"ECMP: {n_tied}/{len(paths)} ODs have >1 equal-cost next hop at the source "
                                  f"(delay weight -> ECMP == SP when no tie)"),
                           compute_time_s=time.perf_counter() - t0, splits=splits)


def route_geogrid(graph, flow_set, weight) -> RoutingSolution:
    """Greedy geographic walk on the combined sat+GS graph, SP fallback when stuck."""
    t0 = time.perf_counter()
    n_sat = graph.n_sats
    K = graph.n_gs
    pos = np.vstack([graph.sat_ecef, graph.gs_ecef])  # node -> ECEF
    ods = _ods(flow_set)
    paths = {}
    fallback_demand = 0.0
    total_demand = sum(d for _, _, d in ods) or 1.0
    sp_cache: dict[int, tuple] = {}
    n_fallback = 0
    max_steps = 128

    for sk, dk, dem in ods:
        src_node = graph.gs_node(sk)
        dst_node = graph.gs_node(dk)
        dest_xyz = pos[dst_node]
        visited = {src_node}
        cur = src_node
        path: list[int] = []
        ok = False
        for _ in range(max_steps):
            if cur == dst_node:
                ok = True
                break
            best = None  # (distance_sq, weight, neighbor, edge)
            for nb, eid in graph.adj[cur]:
                if nb in visited:
                    continue
                dx = pos[nb, 0] - dest_xyz[0]
                dy = pos[nb, 1] - dest_xyz[1]
                dz = pos[nb, 2] - dest_xyz[2]
                d2 = float(dx * dx + dy * dy + dz * dz)
                w = float(weight[eid])
                if best is None or d2 < best[0] - 1e-9 or (abs(d2 - best[0]) <= 1e-9 and w < best[1]):
                    best = (d2, w, nb, eid)
            if best is None:
                break
            _, _, nb, eid = best
            path.append(int(eid))
            visited.add(nb)
            cur = int(nb)
        if not ok:
            n_fallback += 1
            fallback_demand += dem
            src_node = graph.gs_node(sk)
            dst_node = graph.gs_node(dk)
            if sk not in sp_cache:
                sp_cache[sk] = dijkstra(graph.adj, weight, src_node, graph.n_nodes)
            dist, pn, pe = sp_cache[sk]
            p = reconstruct_path(pn, pe, src_node, dst_node)
            if p is None:
                raise RuntimeError(f"GeoGrid fallback failed for OD ({sk},{dk})")
            path = p
        paths[(sk, dk)] = path
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(
        protocol="geogrid", paths=paths, fallback_fraction=float(fallback_demand / total_demand),
        avg_hops=avg_h, avg_segments=avg_h,
        state_summary={"max_greedy_steps": max_steps, "fallback_ods": int(n_fallback), "sp_fallback": True},
        notes=f"greedy ECEF distance-to-destination on combined graph; {n_fallback} ODs fell back to SP; max_hops={max_h:.0f}",
        compute_time_s=time.perf_counter() - t0,
    )


# ---------------- HierLS (hub/area hierarchy) ----------------
def _area_assignment(graph, world, planes_per_area: int = 5, tle_lat_bins: int = 6, tle_lon_bins: int = 6):
    cat = world.catalog
    n = graph.n_sats
    if getattr(cat, "source", "") == "walker":
        shells = np.asarray(cat.shell_index, dtype=np.int64)
        planes = np.asarray(cat.plane_id, dtype=np.int64)
        grp = planes // max(int(planes_per_area), 1)
        key = shells * 100000 + grp
    else:
        lat, lon, _ = ecef_to_geodetic(graph.sat_ecef)
        lb = np.clip(np.floor((lat + 90.0) / 180.0 * tle_lat_bins).astype(np.int64), 0, tle_lat_bins - 1)
        ob = np.clip(np.floor((lon + 180.0) / 360.0 * tle_lon_bins).astype(np.int64), 0, tle_lon_bins - 1)
        key = lb * tle_lon_bins + ob
    _, area = np.unique(key, return_inverse=True)
    area = area.astype(np.int64)
    n_areas = int(area.max()) + 1 if n else 0
    hubs = np.zeros(n_areas, dtype=np.int64)
    slot0 = np.asarray(getattr(cat, "slot_id", np.zeros(n, dtype=np.int64)), dtype=np.int64)
    for a in range(n_areas):
        members = np.where(area == a)[0]
        if len(members) == 0:
            continue
        if getattr(cat, "source", "") == "walker":
            cand = members[slot0[members] == 0]
            hubs[a] = int(cand[0]) if len(cand) else int(members[0])
        else:
            mean = graph.sat_ecef[members].mean(axis=0)
            d2 = ((graph.sat_ecef[members] - mean) ** 2).sum(axis=1)
            hubs[a] = int(members[int(np.argmin(d2))])
    return area, hubs, n_areas


def _local_hub_trees(graph, weight, area, n_areas, hubs):
    n = graph.n_sats
    hub_dist = np.full(n, INF, dtype=np.float64)
    parent_node = np.full(n, -1, dtype=np.int64)
    parent_edge = np.full(n, -1, dtype=np.int64)
    for a in range(n_areas):
        hub = int(hubs[a])
        dist = {hub: 0.0}
        pq = [(0.0, hub)]
        hub_dist[hub] = 0.0
        while pq:
            d, u = heapq.heappop(pq)
            if d != dist.get(u, INF):
                continue
            for v, eid in graph.adj[u]:
                if v >= n or area[v] != a:
                    continue
                nd = d + float(weight[eid])
                if nd < dist.get(v, INF):
                    dist[v] = nd
                    parent_node[v] = u
                    parent_edge[v] = eid
                    heapq.heappush(pq, (nd, v))
        for v, d in dist.items():
            hub_dist[v] = d
    return hub_dist, parent_node, parent_edge


def _dijkstra_meta(adj_meta, src: int, n_nodes: int):
    dist = [INF] * n_nodes
    prev_node = [-1] * n_nodes
    prev_meta = [None] * n_nodes
    dist[src] = 0.0
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        for v, cost, meta in adj_meta[u]:
            nd = d + float(cost)
            if nd < dist[v]:
                dist[v] = nd
                prev_node[v] = u
                prev_meta[v] = meta
                heapq.heappush(pq, (nd, v))
    return dist, prev_node, prev_meta


def route_hierls(graph, flow_set, weight, world, planes_per_area: int = 5, tle_lat_bins: int = 6, tle_lon_bins: int = 6) -> RoutingSolution:
    t0 = time.perf_counter()
    n = graph.n_sats
    K = graph.n_gs
    area, hubs, n_areas = _area_assignment(graph, world, planes_per_area, tle_lat_bins, tle_lon_bins)
    hub_dist, parent_node, parent_edge = _local_hub_trees(graph, weight, area, n_areas, hubs)

    # GS attachment lookup (k, sat) -> antenna slot
    attach_lookup: dict[tuple[int, int], int] = {}
    for k in range(K):
        for a in range(graph.antennas):
            s = int(graph.gs_attach_sat[k, a])
            if s >= 0:
                attach_lookup[(k, s)] = a

    n_ag = n_areas + K
    best_edges: list[dict[int, tuple[float, tuple]]] = [dict() for _ in range(n_ag)]

    def upd(u: int, v: int, cost: float, meta: tuple):
        if not np.isfinite(cost):
            return
        cur = best_edges[u].get(v)
        if cur is None or cost < cur[0] - 1e-12:
            best_edges[u][v] = (float(cost), meta)

    # GS <-> area hub edges
    for k in range(K):
        gnode = n_areas + k
        for a in range(graph.antennas):
            s = int(graph.gs_attach_sat[k, a])
            if s < 0:
                continue
            ar = int(area[s])
            if not np.isfinite(hub_dist[s]):
                continue
            cost = float(graph.gs_attach_delay_ms[k, a] + hub_dist[s])
            upd(gnode, ar, cost, ("gs", k, s, ar))
            upd(ar, gnode, cost, ("gs_rev", k, s, ar))

    # Inter-area hub edges (best boundary ISL per ordered area pair)
    act_e = np.where(graph.active_dir[0:graph.n_isl_dir:2])[0]
    u_arr, v_arr = graph.dir_from[0:graph.n_isl_dir:2], graph.dir_to[0:graph.n_isl_dir:2]
    # Note: dir_from[2e] = edges.u[e]; dir_to[2e] = edges.v[e]
    for e in act_e.tolist():
        u, v = int(u_arr[e]), int(v_arr[e])
        au, av = int(area[u]), int(area[v])
        if au == av:
            continue
        if np.isfinite(hub_dist[u]) and np.isfinite(hub_dist[v]):
            d_uv = float(weight[2 * e])
            d_vu = float(weight[2 * e + 1])
            upd(au, av, hub_dist[u] + d_uv + hub_dist[v], ("inter", u, v, 2 * e))
            upd(av, au, hub_dist[v] + d_vu + hub_dist[u], ("inter", v, u, 2 * e + 1))
    adj_meta = [[(v, c, m) for v, (c, m) in d.items()] for d in best_edges]

    def hub_to_sat(s: int) -> list[int]:
        out = []
        cur = int(s)
        while parent_edge[cur] != -1:
            out.append(int(parent_edge[cur]))
            cur = int(parent_node[cur])
        out.reverse()
        return out

    def sat_to_hub(s: int) -> list[int]:
        out = []
        cur = int(s)
        while parent_edge[cur] != -1:
            out.append(int(graph.rev[parent_edge[cur]]))
            cur = int(parent_node[cur])
        return out

    def realize(nodes: list[int], metas: list[tuple]) -> list[int] | None:
        full: list[int] = []
        for meta in metas:
            tag = meta[0]
            if tag == "gs":
                _, k, s, _ = meta
                a = attach_lookup.get((k, s))
                if a is None:
                    return None
                full.append(int(graph.gs_attach_to_sat_dir[k, a]))
                full.extend(sat_to_hub(s))
            elif tag == "inter":
                _, us, vs, de = meta
                full.extend(hub_to_sat(us))
                full.append(int(de))
                full.extend(sat_to_hub(vs))
            elif tag == "gs_rev":
                _, k, s, _ = meta
                full.extend(hub_to_sat(s))
                a = attach_lookup.get((k, s))
                if a is None:
                    return None
                full.append(int(graph.gs_attach_to_gs_dir[k, a]))
            else:
                return None
        return full

    demand = flow_set.od_demand()
    by_src: dict[int, list[int]] = {}
    for sk, dk in demand:
        by_src.setdefault(sk, []).append(dk)
    paths: dict[tuple[int, int], list[int]] = {}
    total_dem = sum(demand.values()) or 1.0
    fallback_dem = 0.0
    n_fallback = 0
    sp_cache: dict[int, tuple] = {}
    for sk, dsts in by_src.items():
        src_ag = n_areas + sk
        dist, pn, pm = _dijkstra_meta(adj_meta, src_ag, n_ag)
        for dk in dsts:
            dst_ag = n_areas + dk
            nodes, metas = [], []
            cur = dst_ag
            if dist[cur] < INF / 2:
                while cur != src_ag:
                    nodes.append(cur)
                    metas.append(pm[cur])
                    cur = pn[cur]
                nodes.append(src_ag)
                nodes.reverse(); metas.reverse()
                p = realize(nodes, metas)
                if p is not None and validate_path(graph, p, graph.gs_node(sk), graph.gs_node(dk)):
                    paths[(sk, dk)] = p
                    continue
            # fallback
            n_fallback += 1
            fallback_dem += demand[(sk, dk)]
            if sk not in sp_cache:
                sp_cache[sk] = dijkstra(graph.adj, weight, graph.gs_node(sk), graph.n_nodes)
            _, spn, spe = sp_cache[sk]
            p = reconstruct_path(spn, spe, graph.gs_node(sk), graph.gs_node(dk))
            if p is None:
                raise RuntimeError(f"HierLS fallback failed for OD ({sk},{dk})")
            paths[(sk, dk)] = p
    avg_h, max_h = _hop_stats(paths, flow_set)
    return RoutingSolution(
        protocol="hierls", paths=paths, fallback_fraction=float(fallback_dem / total_dem), avg_hops=avg_h,
        avg_segments=avg_h,
        state_summary={"n_areas": n_areas, "area_graph_nodes": n_ag, "local_tree_parents": n,
                       "fallback_ods": n_fallback, "planes_per_area": planes_per_area},
        notes=f"two-level hub/area routing (local trees + area graph + GS bridges); {n_fallback} ODs fell back to SP; max_hops={max_h:.0f}",
        compute_time_s=time.perf_counter() - t0,
    )


def compute_routes(protocol: str, graph, flow_set, world, penalty_ms: np.ndarray | None = None, routing_cfg: dict | None = None) -> RoutingSolution:
    protocol = str(protocol).lower()
    cfg = routing_cfg or {}
    weight = graph.active_weights(penalty_ms)
    if protocol in {"sp", "oracle", "sp_oracle"}:
        return route_sp(graph, flow_set, weight, protocol="sp")
    if protocol == "srv6":
        return route_srv6(graph, flow_set, weight)
    if protocol in {"load_aware", "loadaware"}:
        sol = route_load_aware(graph, flow_set, weight)
        return sol
    if protocol in {"hop_count", "min_hop", "least_hop"}:
        return route_hop_count(graph, flow_set, weight, protocol=protocol)
    if protocol in {"rip_like", "rip"}:
        return route_rip_like(graph, flow_set, weight, protocol=protocol)
    if protocol in {"ecmp", "ecmp_delay"}:
        return route_ecmp(graph, flow_set, weight, protocol=protocol)
    if protocol in {"load_aware_ecmp", "la_ecmp", "mlp"}:
        return route_ecmp(graph, flow_set, weight, protocol=protocol,
                          slack_ms=float(cfg.get("ecmp_slack_ms", 5.0)))
    if protocol in {"ecmp_hop", "ecmp_hops"}:
        hop_weight = np.where(graph.active_dir, 1.0, 1e12)
        return route_ecmp(graph, flow_set, hop_weight, protocol=protocol)
    if protocol in {"ospf_like", "ospf"}:
        return route_ospf_like(graph, flow_set, weight, protocol=protocol,
                               ref_gbps=float(cfg.get("ospf_reference_gbps", 100.0)))
    if protocol in {"cgr_lite", "cgr"}:
        sol = route_sp(graph, flow_set, weight, protocol="cgr_lite")
        sol.notes = "CGR-lite: SP with one-epoch contact-lookahead penalty on edges leaving the contact set"
        return sol
    if protocol in {"geogrid", "geo"}:
        return route_geogrid(graph, flow_set, weight)
    if protocol in {"hierls", "hierarchical_ls"}:
        return route_hierls(
            graph, flow_set, weight, world,
            planes_per_area=int(cfg.get("planes_per_area", 5)),
            tle_lat_bins=int(cfg.get("tle_lat_bins", 6)),
            tle_lon_bins=int(cfg.get("tle_lon_bins", 6)),
        )
    raise ValueError(f"unknown routing protocol: {protocol}")
