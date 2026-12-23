"""Candidate topology construction: Walker ring grids and TLE geometric k-NN mesh."""
from __future__ import annotations

from dataclasses import dataclass, field
import numpy as np

from .geometry import R_E_MEAN_KM, isl_observables
from .orbit import WalkerConstellation
from .tle import TLEConstellation


@dataclass
class EdgeSet:
    u: np.ndarray
    v: np.ndarray
    kind: np.ndarray
    shell_index: np.ndarray
    term_u: np.ndarray
    term_v: np.ndarray
    meta: dict = field(default_factory=dict)

    @property
    def n_edges(self) -> int:
        return int(len(self.u))

    def to_dict(self) -> dict:
        return {
            "n_edges": self.n_edges,
            "n_intra": int(np.sum(self.kind == "intra")),
            "n_inter": int(np.sum(np.isin(self.kind, ["inter", "hub_inter", "match_inter"]))),
            "n_geometric": int(np.sum(self.kind == "geometric")),
            "meta": self.meta,
        }


def _empty_like() -> dict:
    return {"u": [], "v": [], "kind": [], "shell": [], "tu": [], "tv": []}


def build_walker_edges(cat: WalkerConstellation, terminals: int = 4) -> EdgeSet:
    if terminals not in (3, 4):
        raise ValueError("Walker topology currently supports terminals = 3 or 4")
    acc = _empty_like()
    for si, sh in enumerate(cat.shells):
        off, T = cat.shell_offsets[sh.id]
        P, S = sh.planes, sh.sats_per_plane
        p = np.repeat(np.arange(P, dtype=np.int64), S)
        k = np.tile(np.arange(S, dtype=np.int64), P)
        idx = off + p * S + k

        if terminals == 4:
            # Intra-plane ring: all k -> k+1
            acc["u"].append(idx)
            acc["v"].append(off + p * S + (k + 1) % S)
            acc["kind"].append(np.full(T, "intra", dtype=object))
            acc["shell"].append(np.full(T, si, dtype=np.int16))
            acc["tu"].append(np.zeros(T, dtype=np.int8))
            acc["tv"].append(np.ones(T, dtype=np.int8))
            # Inter-plane ring: all p -> p+1, same slot (each sat gets 2 inter neighbours)
            acc["u"].append(idx)
            acc["v"].append(off + ((p + 1) % P) * S + k)
            acc["kind"].append(np.full(T, "inter", dtype=object))
            acc["shell"].append(np.full(T, si, dtype=np.int16))
            acc["tu"].append(np.full(T, 2, dtype=np.int8))
            acc["tv"].append(np.full(T, 3, dtype=np.int8))
        else:
            # 3-terminal feasible construction:
            # 1) intra-plane chain: remove edge k=0 -> 1, so slot 0 is the hub with one intra edge
            m = k != 0
            acc["u"].append(idx[m])
            acc["v"].append(off + p[m] * S + (k[m] + 1) % S)
            acc["kind"].append(np.full(int(m.sum()), "intra", dtype=object))
            acc["shell"].append(np.full(int(m.sum()), si, dtype=np.int16))
            acc["tu"].append(np.zeros(int(m.sum()), dtype=np.int8))
            acc["tv"].append(np.ones(int(m.sum()), dtype=np.int8))
            # 2) hub ring across planes at slot 0; hubs have no intra edge, use terminals 1 and 2
            mh = k == 0
            acc["u"].append(idx[mh])
            acc["v"].append(off + ((p[mh] + 1) % P) * S + k[mh])
            acc["kind"].append(np.full(int(mh.sum()), "hub_inter", dtype=object))
            acc["shell"].append(np.full(int(mh.sum()), si, dtype=np.int16))
            acc["tu"].append(np.full(int(mh.sum()), 1, dtype=np.int8))
            acc["tv"].append(np.full(int(mh.sum()), 2, dtype=np.int8))
            # 3) matching inter-plane edges for k>0: pair planes (0,1),(2,3),...
            mm = (k > 0) & (p % 2 == 0)
            acc["u"].append(idx[mm])
            acc["v"].append(off + (p[mm] + 1) * S + k[mm])
            acc["kind"].append(np.full(int(mm.sum()), "match_inter", dtype=object))
            acc["shell"].append(np.full(int(mm.sum()), si, dtype=np.int16))
            acc["tu"].append(np.full(int(mm.sum()), 2, dtype=np.int8))
            acc["tv"].append(np.full(int(mm.sum()), 2, dtype=np.int8))
    return EdgeSet(
        u=np.concatenate(acc["u"]).astype(np.int64),
        v=np.concatenate(acc["v"]).astype(np.int64),
        kind=np.concatenate(acc["kind"]).astype(object),
        shell_index=np.concatenate(acc["shell"]).astype(np.int16),
        term_u=np.concatenate(acc["tu"]).astype(np.int8),
        term_v=np.concatenate(acc["tv"]).astype(np.int8),
        meta={"policy": "walker_ring", "terminals": terminals},
    )


def _knn_pairs(pos: np.ndarray, k: int, chunk: int = 256) -> set[tuple[int, int]]:
    """Return undirected candidate pairs from per-node k nearest neighbours."""
    n = len(pos)
    k = min(int(k), n - 1)
    pairs: set[tuple[int, int]] = set()
    for start in range(0, n, chunk):
        stop = min(start + chunk, n)
        block = pos[start:stop]
        d2 = np.sum((block[:, None, :] - pos[None, :, :]) ** 2, axis=2)
        for li in range(stop - start):
            gi = start + li
            d2[li, gi] = np.inf
        idx = np.argpartition(d2, kth=k, axis=1)[:, :k]
        for li in range(stop - start):
            gi = start + li
            for gj in idx[li]:
                a, b = (gi, int(gj)) if gi < int(gj) else (int(gj), gi)
                pairs.add((a, b))
    return pairs


def build_tle_edges(
    cat: TLEConstellation,
    sample_times_s: list[float] | np.ndarray,
    terminals: int = 4,
    max_range_km: float = 5400.0,
    atmosphere_clearance_km: float = 100.0,
    max_tracking_rate_deg_s: float = 1.0,
    k_candidates: int = 8,
    chunk: int = 256,
    selector: str = "mean_range",
) -> EdgeSet:
    """Build a static terminal-constrained geometric mesh for a TLE window.

    Candidate pairs are the union of k-nearest neighbours at sampled times that pass
    range/LOS/tracking constraints. Edges are greedily selected subject to each
    satellite's terminal budget. ``selector`` is one of:
      - ``mean_range``: rank by mean range over valid sample times (legacy default);
      - ``available_at_t0``: keep only edges valid at the first sample time, then mean range;
      - ``availability_aware``: rank by number of valid sample times, then mean range.
    Dynamic re-allocation is P2 work.
    """
    times = [float(t) for t in sample_times_s]
    if not times:
        raise ValueError("sample_times_s must not be empty")
    clearance_floor = R_E_MEAN_KM + float(atmosphere_clearance_km)
    cand: set[tuple[int, int]] = set()
    for t in times:
        pos, vel = cat.positions_velocities(t)
        pairs = _knn_pairs(pos, k_candidates, chunk=chunk)
        arr = np.asarray(list(pairs), dtype=np.int64)
        if len(arr) == 0:
            continue
        obs = isl_observables(pos, vel, arr[:, 0], arr[:, 1])
        ok = (
            (obs["range_km"] <= float(max_range_km))
            & (obs["clearance_km"] > clearance_floor)
            & (obs["omega_deg_s"] <= float(max_tracking_rate_deg_s))
        )
        cand.update((int(a), int(b)) for a, b in arr[ok])

    if not cand:
        return EdgeSet(
            u=np.zeros(0, dtype=np.int64), v=np.zeros(0, dtype=np.int64), kind=np.zeros(0, dtype=object),
            shell_index=np.zeros(0, dtype=np.int16), term_u=np.zeros(0, dtype=np.int8), term_v=np.zeros(0, dtype=np.int8),
            meta={"policy": "tle_knn", "terminals": terminals, "selector": selector,
                  "n_union_candidates": 0, "selected": 0},
        )

    arr = np.asarray(sorted(cand), dtype=np.int64)
    # score by mean range across sampled times (vectorized per time)
    range_sum = np.zeros(len(arr), dtype=np.float64)
    range_cnt = np.zeros(len(arr), dtype=np.int64)
    valid_t0 = np.zeros(len(arr), dtype=bool)
    for ti, t in enumerate(times):
        pos, vel = cat.positions_velocities(t)
        obs = isl_observables(pos, vel, arr[:, 0], arr[:, 1])
        ok = (
            (obs["range_km"] <= float(max_range_km))
            & (obs["clearance_km"] > clearance_floor)
            & (obs["omega_deg_s"] <= float(max_tracking_rate_deg_s))
        )
        if ti == 0:
            valid_t0 = ok.copy()
        range_sum[ok] += obs["range_km"][ok]
        range_cnt[ok] += 1
    score = np.where(range_cnt > 0, range_sum / np.maximum(range_cnt, 1), np.inf)
    if selector == "mean_range":
        order = np.argsort(score)
    elif selector == "available_at_t0":
        score = np.where(valid_t0, score, np.inf)
        order = np.argsort(score)
    elif selector == "availability_aware":
        order = np.lexsort((score, -range_cnt))
    else:
        raise ValueError(f"unknown selector: {selector}")

    used = np.zeros(cat.n_sats, dtype=np.int16)
    selected = []
    for ei in order:
        u, v = int(arr[ei, 0]), int(arr[ei, 1])
        if used[u] >= terminals or used[v] >= terminals:
            continue
        if not np.isfinite(score[ei]):
            continue
        selected.append(ei)
        used[u] += 1
        used[v] += 1

    sel = arr[np.asarray(selected, dtype=np.int64)] if selected else np.zeros((0, 2), dtype=np.int64)
    # Assign terminal indices deterministically after selection (lowest free slot at each node)
    term_u = np.zeros(len(sel), dtype=np.int8)
    term_v = np.zeros(len(sel), dtype=np.int8)
    if len(sel):
        free_mask = np.ones((cat.n_sats, terminals), dtype=bool)
        for i, (u, v) in enumerate(sel):
            fu = int(np.argmax(free_mask[u]))
            fv = int(np.argmax(free_mask[v]))
            term_u[i], term_v[i] = fu, fv
            free_mask[u, fu] = False
            free_mask[v, fv] = False
    return EdgeSet(
        u=sel[:, 0].astype(np.int64) if len(sel) else np.zeros(0, dtype=np.int64),
        v=sel[:, 1].astype(np.int64) if len(sel) else np.zeros(0, dtype=np.int64),
        kind=np.full(len(sel), "geometric", dtype=object),
        shell_index=np.zeros(len(sel), dtype=np.int16),
        term_u=term_u,
        term_v=term_v,
        meta={
            "policy": "tle_knn",
            "terminals": terminals,
            "selector": selector,
            "k_candidates": k_candidates,
            "sample_times_s": times,
            "n_union_candidates": int(len(arr)),
            "selected": int(len(sel)),
            "max_range_km": float(max_range_km),
            "atmosphere_clearance_km": float(atmosphere_clearance_km),
            "max_tracking_rate_deg_s": float(max_tracking_rate_deg_s),
        },
    )
