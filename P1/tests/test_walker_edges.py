from collections import deque
import numpy as np

from leo_sim.edges import build_walker_edges
from leo_sim.orbit import ShellSpec, WalkerConstellation
from leo_sim.timeutil import parse_utc


def _connected(n, u, v):
    adj = [[] for _ in range(n)]
    for a, b in zip(u, v):
        adj[int(a)].append(int(b))
        adj[int(b)].append(int(a))
    seen = {0}
    dq = deque([0])
    while dq:
        x = dq.popleft()
        for y in adj[x]:
            if y not in seen:
                seen.add(y)
                dq.append(y)
    return len(seen) == n, adj


def test_walker_4_terminal_edges_degree_and_connectivity():
    cat = WalkerConstellation([ShellSpec("s1", 550.0, 53.0, 6, 8, 1.0)], epoch=parse_utc("2026-12-21T06:00:00Z"))
    e = build_walker_edges(cat, terminals=4)
    assert e.n_edges == 2 * cat.n_sats
    deg = np.zeros(cat.n_sats, dtype=int)
    np.add.at(deg, e.u, 1)
    np.add.at(deg, e.v, 1)
    assert deg.max() <= 4 and deg.min() == 4
    ok, _ = _connected(cat.n_sats, e.u, e.v)
    assert ok


def test_walker_3_terminal_edges_degree_and_connectivity():
    cat = WalkerConstellation([ShellSpec("s1", 550.0, 53.0, 6, 10, 1.0)], epoch=parse_utc("2026-12-21T06:00:00Z"))
    e = build_walker_edges(cat, terminals=3)
    deg = np.zeros(cat.n_sats, dtype=int)
    np.add.at(deg, e.u, 1)
    np.add.at(deg, e.v, 1)
    assert deg.max() <= 3
    assert deg.min() >= 2
    ok, _ = _connected(cat.n_sats, e.u, e.v)
    assert ok
    # terminal indices stay within [0, 3)
    assert e.term_u.max() < 3 and e.term_v.max() < 3
