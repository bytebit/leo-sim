"""Epoch graph for flow-level simulation: active ISL + active ground-station feeder links."""
from __future__ import annotations

from dataclasses import dataclass
import numpy as np

from .p1bridge import C_KM_S, eci_to_ecef, look_angles


@dataclass
class EpochGraph:
    t_s: float
    n_sats: int
    n_gs: int
    active_gs_indices: np.ndarray      # global P1 GS indices, length K
    antennas: int                      # A = max antennas among active GS
    n_edges: int                       # P1 ISL candidate edges E
    n_isl_dir: int                     # 2E
    n_dir: int                         # 2E + 2*K*A
    cap_gbps: np.ndarray               # (n_dir,)
    delay_ms: np.ndarray               # (n_dir,)
    active_dir: np.ndarray             # (n_dir,) bool
    kind: np.ndarray                   # (n_dir,) 0=isl, 1=gs
    rev: np.ndarray                    # (n_dir,) reverse directed edge id
    dir_from: np.ndarray               # (n_dir,)
    dir_to: np.ndarray                 # (n_dir,)
    adj: list[list[tuple[int, int]]]   # node -> [(neighbor, directed_edge_id)]
    sat_ecef: np.ndarray               # (n_sats, 3)
    gs_ecef: np.ndarray                # (K, 3) active GS ECEF
    gs_attach_sat: np.ndarray          # (K, A) sat idx or -1
    gs_attach_slot: np.ndarray         # (K, A) terminal/antenna slot (0..A-1)
    gs_attach_delay_ms: np.ndarray     # (K, A)
    gs_attach_elev_deg: np.ndarray     # (K, A)
    gs_attach_to_sat_dir: np.ndarray   # (K, A) directed edge GS -> sat, -1 if unused
    gs_attach_to_gs_dir: np.ndarray    # (K, A) directed edge sat -> GS
    failed_edges: np.ndarray           # (E,) bool

    @property
    def n_nodes(self) -> int:
        return self.n_sats + self.n_gs

    def gs_node(self, k: int) -> int:
        return self.n_sats + int(k)

    def active_weights(self, penalty_ms: np.ndarray | None = None) -> np.ndarray:
        w = self.delay_ms.copy()
        if penalty_ms is not None:
            w = w + penalty_ms
        return np.where(self.active_dir, np.maximum(w, 1e-6), 1e12)


def build_epoch_graph(
    world,
    active_gs_indices: np.ndarray | list[int],
    t_s: float,
    failed_edges: np.ndarray | None = None,
    gs_links_per_gs: int = 4,
    failed_sats: np.ndarray | None = None,
) -> EpochGraph:
    active_gs = np.asarray(active_gs_indices, dtype=np.int64)
    K = len(active_gs)
    gs_list = world.ground_stations
    cat = world.catalog
    n = int(cat.n_sats)
    E = int(world.edges.n_edges)
    n_isl = 2 * E
    A = max(1, min(int(gs_links_per_gs), max((max(int(gs_list[int(i)].antennas), 1) for i in active_gs), default=1))) if K else 1
    D = n_isl + 2 * K * A

    pos, vel, obs, valid, rate = world.engine.isl_state(float(t_s))
    jd = cat.epoch_jd + float(t_s) / 86400.0
    sat_ecef = eci_to_ecef(pos, jd)
    valid_e = valid.copy()
    failed = np.zeros(E, dtype=bool)
    if failed_edges is not None:
        fe = np.asarray(failed_edges)
        if fe.dtype == bool:
            # booleans are a mask over the E undirected candidate edges (what flow_engine passes)
            failed = fe.copy()
        else:
            failed[fe.astype(np.int64)] = True
        valid_e &= ~failed
    failed_sat_mask = np.zeros(n, dtype=bool) if failed_sats is None else np.asarray(failed_sats, dtype=bool)
    if failed_sats is not None:
        valid_e &= ~(failed_sat_mask[world.edges.u] | failed_sat_mask[world.edges.v])

    cap = np.zeros(D, dtype=np.float64)
    delay = np.zeros(D, dtype=np.float64)
    active_dir = np.zeros(D, dtype=bool)
    kind = np.zeros(D, dtype=np.int8)
    rev = np.arange(D, dtype=np.int64)
    rev[:n_isl] = np.arange(n_isl, dtype=np.int64) ^ 1  # 2e <-> 2e+1
    dir_from = np.full(D, -1, dtype=np.int64)
    dir_to = np.full(D, -1, dtype=np.int64)

    even = np.arange(0, n_isl, 2, dtype=np.int64)
    odd = even + 1
    r = np.where(valid_e, rate, 0.0)
    d = np.where(valid_e, np.maximum(obs["delay_ms"], 1e-6), 0.0)
    cap[even] = r
    cap[odd] = r
    delay[even] = d
    delay[odd] = d
    active_dir[even] = valid_e
    active_dir[odd] = valid_e
    dir_from[even] = world.edges.u
    dir_to[even] = world.edges.v
    dir_from[odd] = world.edges.v
    dir_to[odd] = world.edges.u

    gs_ecef = world.engine.gs_ecef[active_gs] if K else np.zeros((0, 3))
    gs_up = world.engine.gs_up[active_gs] if K else np.zeros((0, 3))
    attach_sat = np.full((K, A), -1, dtype=np.int64)
    attach_slot = np.zeros((K, A), dtype=np.int64)
    attach_delay = np.zeros((K, A), dtype=np.float64)
    attach_elev = np.zeros((K, A), dtype=np.float64)
    to_sat = np.full((K, A), -1, dtype=np.int64)
    to_gs = np.full((K, A), -1, dtype=np.int64)

    adj: list[list[tuple[int, int]]] = [[] for _ in range(n + K)]
    act_e = np.where(valid_e)[0]
    u = world.edges.u
    v = world.edges.v
    for e in act_e.tolist():
        uu, vv = int(u[e]), int(v[e])
        d0, d1 = 2 * e, 2 * e + 1
        adj[uu].append((vv, d0))
        adj[vv].append((uu, d1))

    if K:
        for k in range(K):
            gi = int(active_gs[k])
            gs = gs_list[gi]
            el, rng = look_angles(sat_ecef, gs_ecef[k], gs_up[k])
            vis = el >= gs.elevation_mask_deg
            if gs.max_range_km is not None:
                vis &= rng <= gs.max_range_km
            idx = np.where(vis)[0]
            if failed_sats is not None and len(idx):
                idx = idx[~failed_sat_mask[idx]]
            if len(idx) == 0:
                continue
            # Select up to A attachments with shell diversity: highest-elevation satellite per visible shell.
            # This lets gateway nodes bridge multi-shell constellations (P2-alpha); single-shell scenarios get 1 link.
            shells = getattr(cat, "shell_index", None)
            candidates = []
            vis_shells = sorted(int(x) for x in np.unique(shells[idx])) if shells is not None else []
            if len(vis_shells) > 1:
                a_eff = min(A, max(int(gs.antennas), 1), len(vis_shells))
                # Spread each gateway's logical links across different shells; rotate the start shell by gateway index
                # so that the active gateway set covers all shells and bridges them (P2-alpha gateway bridging).
                # Consecutive windows (step 1) rotated by gateway index overlap with neighbours,
                # which keeps the shell-bridge graph connected.
                start = k % len(vis_shells)
                sel_shells = []
                for j in range(a_eff):
                    sh = vis_shells[(start + j) % len(vis_shells)]
                    if sh not in sel_shells:
                        sel_shells.append(sh)
                for sh in sel_shells:
                    sub = idx[shells[idx] == sh]
                    candidates.append(int(sub[int(np.argmax(el[sub]))]))
                candidates.sort(key=lambda si_: -float(el[si_]))
                chosen = np.asarray(candidates, dtype=np.int64)
            else:
                aa = min(int(gs.antennas), A)
                if len(idx) > aa:
                    order = np.argsort(-el[idx], kind="stable")[:aa]
                    chosen = idx[order]
                else:
                    chosen = idx
            gnode = n + k
            # Per-slot nominal capacity is the gateway's aggregate capacity; P2-beta enforces the shared
            # node capacity in the flow engine by dividing it across the slots actually used in each direction.
            logical_cap = float(gs.feeder_capacity_gbps) * max(int(gs.antennas), 1)
            for a, si in enumerate(chosen.tolist()):
                slot = k * A + a
                d0 = n_isl + 2 * slot
                d1 = d0 + 1
                cap[d0] = cap[d1] = logical_cap
                dl = float(rng[si]) / C_KM_S * 1000.0
                delay[d0] = delay[d1] = max(dl, 1e-6)
                active_dir[d0] = active_dir[d1] = True
                kind[d0] = kind[d1] = 1
                rev[d0] = d1
                rev[d1] = d0
                attach_sat[k, a] = int(si)
                attach_slot[k, a] = a
                attach_delay[k, a] = dl
                attach_elev[k, a] = float(el[si])
                to_sat[k, a] = d0
                to_gs[k, a] = d1
                adj[gnode].append((int(si), d0))
                adj[int(si)].append((gnode, d1))
                dir_from[d0], dir_to[d0] = gnode, int(si)
                dir_from[d1], dir_to[d1] = int(si), gnode

    return EpochGraph(
        t_s=float(t_s), n_sats=n, n_gs=K, active_gs_indices=active_gs, antennas=A, n_edges=E,
        n_isl_dir=n_isl, n_dir=D, cap_gbps=cap, delay_ms=delay, active_dir=active_dir, kind=kind,
        rev=rev, dir_from=dir_from, dir_to=dir_to, adj=adj, sat_ecef=sat_ecef, gs_ecef=gs_ecef, gs_attach_sat=attach_sat,
        gs_attach_slot=attach_slot, gs_attach_delay_ms=attach_delay, gs_attach_elev_deg=attach_elev,
        gs_attach_to_sat_dir=to_sat, gs_attach_to_gs_dir=to_gs, failed_edges=failed,
    )
