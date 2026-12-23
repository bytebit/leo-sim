"""Synthetic Walker Delta/Star constellation generator and J2-secular propagator."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import numpy as np

from .geometry import J2, MU_KM3_S2, R_E_EQ_KM, R_E_MEAN_KM
from .timeutil import datetime_to_jd, eci_to_ecef


@dataclass(frozen=True)
class ShellSpec:
    id: str
    altitude_km: float
    inclination_deg: float
    planes: int
    sats_per_plane: int
    phasing: float = 1.0
    raan0_deg: float = 0.0
    u0_deg: float = 0.0
    walker_type: str = "delta"

    @property
    def n_sats(self) -> int:
        return int(self.planes) * int(self.sats_per_plane)

    @classmethod
    def from_dict(cls, d: dict) -> "ShellSpec":
        return cls(
            id=str(d.get("id", "shell")),
            altitude_km=float(d["altitude_km"]),
            inclination_deg=float(d["inclination_deg"]),
            planes=int(d["planes"]),
            sats_per_plane=int(d["sats_per_plane"]),
            phasing=float(d.get("phasing", 1.0)),
            raan0_deg=float(d.get("raan0_deg", 0.0)),
            u0_deg=float(d.get("u0_deg", 0.0)),
            walker_type=str(d.get("walker_type", "delta")).lower(),
        )

    def validate(self) -> None:
        if self.altitude_km <= 100 or self.altitude_km >= 3000:
            raise ValueError(f"shell {self.id}: altitude_km={self.altitude_km} outside LEO range")
        if self.planes < 2 or self.sats_per_plane < 3:
            raise ValueError(f"shell {self.id}: need planes>=2 and sats_per_plane>=3")
        if self.walker_type not in {"delta", "star"}:
            raise ValueError(f"shell {self.id}: walker_type must be delta or star")


def orbital_period_s(altitude_km: float) -> float:
    a = R_E_MEAN_KM + float(altitude_km)
    return 2.0 * math.pi * math.sqrt(a ** 3 / MU_KM3_S2)


class WalkerConstellation:
    """Circular Walker constellation with optional J2 secular precession.

    The synthetic propagator is not a replacement for SGP4 on real objects; it is the
    fast path for synthetic 100–100k satellite stress scenarios.
    """

    source = "walker"

    def __init__(self, shells: list[ShellSpec], epoch: datetime, j2: bool = True):
        self.shells = list(shells)
        if not self.shells:
            raise ValueError("at least one shell is required")
        for s in self.shells:
            s.validate()
        self.epoch = epoch
        self.epoch_jd = datetime_to_jd(epoch)
        self.j2 = bool(j2)

        alt, incl_deg, raan0, u0, n, raan_dot, u_dot = [], [], [], [], [], [], []
        plane_id, slot_id, shell_index, names, shell_offsets = [], [], [], [], {}
        offset = 0
        for si, sh in enumerate(self.shells):
            P, S = sh.planes, sh.sats_per_plane
            T = P * S
            p = np.repeat(np.arange(P, dtype=np.int64), S)
            k = np.tile(np.arange(S, dtype=np.int64), P)
            raan_span = math.pi if sh.walker_type == "star" else 2.0 * math.pi
            raan = math.radians(sh.raan0_deg) + raan_span * p / P
            u0_sh = math.radians(sh.u0_deg) + 2.0 * math.pi * k / S + 2.0 * math.pi * sh.phasing * p / T
            a = R_E_MEAN_KM + sh.altitude_km
            n_sh = math.sqrt(MU_KM3_S2 / a ** 3)
            inc_rad = math.radians(sh.inclination_deg)
            j2_factor = 1.5 * J2 * (R_E_EQ_KM / a) ** 2 * n_sh if self.j2 else 0.0
            raan_rate = -j2_factor * math.cos(inc_rad)
            u_rate = n_sh + j2_factor * (4.0 * math.cos(inc_rad) ** 2 - 1.0) if self.j2 else n_sh
            alt.append(np.full(T, sh.altitude_km, dtype=np.float64))
            incl_deg.append(np.full(T, sh.inclination_deg, dtype=np.float64))
            raan0.append(raan)
            u0.append(u0_sh)
            n.append(np.full(T, n_sh, dtype=np.float64))
            raan_dot.append(np.full(T, raan_rate, dtype=np.float64))
            u_dot.append(np.full(T, u_rate, dtype=np.float64))
            plane_id.append(p)
            slot_id.append(k)
            shell_index.append(np.full(T, si, dtype=np.int16))
            shell_offsets[sh.id] = (offset, T)
            names.extend(f"{sh.id}-P{int(pi):02d}-S{int(ki):03d}" for pi, ki in zip(p, k))
            offset += T

        self.n_sats = offset
        self.alt_km = np.concatenate(alt)
        self.incl_deg = np.concatenate(incl_deg)
        self.incl_rad = np.radians(self.incl_deg)
        self.raan0_rad = np.concatenate(raan0)
        self.u0_rad = np.concatenate(u0)
        self.n_rad_s = np.concatenate(n)
        self.raan_dot = np.concatenate(raan_dot)
        self.u_dot = np.concatenate(u_dot)
        self.plane_id = np.concatenate(plane_id)
        self.slot_id = np.concatenate(slot_id)
        self.shell_index = np.concatenate(shell_index)
        self.sat_names = np.asarray(names, dtype=object)
        self.sat_ids = np.arange(self.n_sats, dtype=np.int64)
        self.shell_offsets = shell_offsets
        self._r_km = R_E_MEAN_KM + self.alt_km

    def positions_velocities(self, t_s: float) -> tuple[np.ndarray, np.ndarray]:
        """ECI position (km) and velocity (km/s) at t_s seconds after epoch."""
        t = float(t_s)
        raan = self.raan0_rad + self.raan_dot * t
        u = self.u0_rad + self.u_dot * t
        cO, sO = np.cos(raan), np.sin(raan)
        cu, su = np.cos(u), np.sin(u)
        ci, si = np.cos(self.incl_rad), np.sin(self.incl_rad)
        r = self._r_km
        x = r * (cO * cu - sO * su * ci)
        y = r * (sO * cu + cO * su * ci)
        z = r * (su * si)
        vx = r * ((-sO * self.raan_dot * cu - cO * su * self.u_dot) - (cO * self.raan_dot * su * ci + sO * cu * self.u_dot * ci))
        vy = r * ((cO * self.raan_dot * cu - sO * su * self.u_dot) + (-sO * self.raan_dot * su * ci + cO * cu * self.u_dot * ci))
        vz = r * (cu * self.u_dot * si)
        return np.stack([x, y, z], axis=1), np.stack([vx, vy, vz], axis=1)

    def ecef(self, t_s: float) -> np.ndarray:
        pos, _ = self.positions_velocities(t_s)
        return eci_to_ecef(pos, self.epoch_jd + float(t_s) / 86400.0)

    def local_index(self, shell_id: str, plane: int, slot: int) -> int:
        if shell_id not in self.shell_offsets:
            raise KeyError(shell_id)
        sh = next(s for s in self.shells if s.id == shell_id)
        offset, _ = self.shell_offsets[shell_id]
        return offset + int(plane) * sh.sats_per_plane + int(slot)


def build_walker_catalog(shell_dicts: list[dict], epoch: datetime, j2: bool = True) -> WalkerConstellation:
    return WalkerConstellation([ShellSpec.from_dict(d) for d in shell_dicts], epoch=epoch, j2=j2)
