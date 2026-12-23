"""Bridge to the P1 orbit/topology kernel without duplicating its code."""
from __future__ import annotations

import sys
from pathlib import Path

P2_ROOT = Path(__file__).resolve().parent.parent
P1_ROOT = P2_ROOT.parent / "P1"
if str(P1_ROOT) not in sys.path:
    sys.path.insert(0, str(P1_ROOT))

from leo_sim.config import build_world as p1_build_world, load_scenario as p1_load_scenario, world_summary  # noqa: E402
from leo_sim.geometry import C_KM_S, R_E_MEAN_KM, ecef_to_geodetic, isl_observables, look_angles, rate_for_range  # noqa: E402
from leo_sim.timeutil import eci_to_ecef  # noqa: E402
from leo_sim.topology import GroundStation, TopologyEngine  # noqa: E402

__all__ = [
    "P2_ROOT", "P1_ROOT", "p1_build_world", "p1_load_scenario", "world_summary",
    "C_KM_S", "R_E_MEAN_KM", "ecef_to_geodetic", "isl_observables", "look_angles", "rate_for_range",
    "eci_to_ecef", "GroundStation", "TopologyEngine",
]
