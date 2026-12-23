"""Real-TLE snapshot pipeline and SGP4 propagation wrapper (Vallado sgp4 library)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Iterable

import numpy as np
from sgp4.api import Satrec, SatrecArray, WGS72

from .geometry import MU_KM3_S2, R_E_MEAN_KM
from .timeutil import datetime_to_jd, eci_to_ecef, jd_to_datetime, parse_utc, split_jd


@dataclass
class TLERecord:
    name: str
    line1: str
    line2: str
    satnum: int
    epoch_utc: datetime
    inclination_deg: float
    raan_deg: float
    eccentricity: float
    mean_motion_rev_day: float
    semi_major_km: float
    perigee_km: float
    apogee_km: float
    satrec: Satrec


def tle_checksum_ok(line: str) -> bool:
    if len(line) < 69 or not line[68].isdigit():
        return False
    total = sum(int(c) for c in line[:68] if c.isdigit()) + sum(1 for c in line[:68] if c == "-")
    return total % 10 == int(line[68])


def _elements_from_satrec(sat: Satrec) -> tuple[float, float, float, float, float, float]:
    incl = math.degrees(float(sat.inclo))
    raan = math.degrees(float(sat.nodeo)) % 360.0
    ecc = float(sat.ecco)
    n_rad_s = float(sat.no_kozai) / 60.0
    a = (MU_KM3_S2 / max(n_rad_s * n_rad_s, 1e-18)) ** (1.0 / 3.0)
    perigee = a * (1.0 - ecc) - R_E_MEAN_KM
    apogee = a * (1.0 + ecc) - R_E_MEAN_KM
    rev_day = n_rad_s * 86400.0 / (2.0 * math.pi)
    return incl, raan, ecc, rev_day, a, perigee, apogee


def parse_tle_text(
    text: str,
    name_prefix: str | None = None,
    leo_only: bool = True,
    max_sats: int | None = None,
) -> list[TLERecord]:
    """Parse a 2-line TLE text (name + line1 + line2 triples), dedupe by NORAD ID."""
    lines = text.splitlines()
    records: list[TLERecord] = []
    seen: set[str] = set()
    i, n = 0, len(lines)
    while i + 2 < n:
        name = lines[i].strip()
        l1, l2 = lines[i + 1].rstrip("\r\n "), lines[i + 2].rstrip("\r\n ")
        if not (l1.startswith("1 ") and l2.startswith("2 ")):
            i += 1
            continue
        l1, l2 = l1[:69], l2[:69]
        if not (tle_checksum_ok(l1) and tle_checksum_ok(l2)):
            i += 1
            continue
        satnum = l1[2:7].strip()
        if satnum in seen:
            i += 3
            continue
        try:
            sat = Satrec.twoline2rv(l1, l2, WGS72)
            err, _, _ = sat.sgp4_tsince(0.0)
            if err != 0:
                i += 3
                continue
            incl, raan, ecc, rev_day, a, perigee, apogee = _elements_from_satrec(sat)
        except Exception:
            i += 3
            continue
        if name_prefix and not name.upper().startswith(name_prefix.upper()):
            i += 3
            continue
        if leo_only and not (perigee < 2000.0 and apogee < 2000.0 and perigee > 100.0):
            i += 3
            continue
        epoch_jd = float(sat.jdsatepoch) + float(sat.jdsatepochF)
        rec = TLERecord(
            name=name,
            line1=l1,
            line2=l2,
            satnum=int(satnum),
            epoch_utc=jd_to_datetime(epoch_jd),
            inclination_deg=incl,
            raan_deg=raan,
            eccentricity=ecc,
            mean_motion_rev_day=rev_day,
            semi_major_km=a,
            perigee_km=perigee,
            apogee_km=apogee,
            satrec=sat,
        )
        records.append(rec)
        seen.add(satnum)
        if max_sats is not None and len(records) >= int(max_sats):
            break
        i += 3
    return records


def load_tle_file(path: str | os.PathLike, **kwargs) -> list[TLERecord]:
    return parse_tle_text(Path(path).read_text(encoding="utf-8", errors="replace"), **kwargs)


class TLEConstellation:
    """Propagation catalog for a frozen real-TLE snapshot."""

    source = "tle"

    def __init__(self, records: list[TLERecord], epoch: datetime, snapshot_id: str = "tle", manifest: dict | None = None):
        if not records:
            raise ValueError("no TLE records loaded")
        self.records = list(records)
        self.epoch = epoch
        self.epoch_jd = datetime_to_jd(epoch)
        self.snapshot_id = snapshot_id
        self.manifest = manifest or {}
        self.n_sats = len(records)
        self.sat_names = np.asarray([r.name for r in records], dtype=object)
        self.sat_ids = np.asarray([r.satnum for r in records], dtype=np.int64)
        self.satrecs = [r.satrec for r in records]
        self._array = SatrecArray(self.satrecs)
        self.incl_deg = np.asarray([r.inclination_deg for r in records], dtype=np.float64)
        self.raan_deg = np.asarray([r.raan_deg for r in records], dtype=np.float64)
        self.ecc = np.asarray([r.eccentricity for r in records], dtype=np.float64)
        self.mean_motion_rev_day = np.asarray([r.mean_motion_rev_day for r in records], dtype=np.float64)
        self.alt_km = np.asarray([r.semi_major_km - R_E_MEAN_KM for r in records], dtype=np.float64)
        self.tle_age_days = np.asarray([(epoch - r.epoch_utc).total_seconds() / 86400.0 for r in records], dtype=np.float64)
        self.shell_index = np.zeros(self.n_sats, dtype=np.int16)
        self.plane_id = np.full(self.n_sats, -1, dtype=np.int64)
        self.slot_id = np.arange(self.n_sats, dtype=np.int64)
        self.shell_offsets: dict[str, tuple[int, int]] = {}

    def positions_velocities(self, t_s: float) -> tuple[np.ndarray, np.ndarray]:
        jd = self.epoch_jd + float(t_s) / 86400.0
        j0, fr = split_jd(jd)
        e, r, v = self._array.sgp4(np.asarray([j0], dtype=np.float64), np.asarray([fr], dtype=np.float64))
        bad = np.where(np.asarray(e)[:, 0] != 0)[0]
        if len(bad):
            raise RuntimeError(f"SGP4 returned error codes for {len(bad)} satellites; first indices: {bad[:5].tolist()}")
        return np.asarray(r)[:, 0, :], np.asarray(v)[:, 0, :]

    def ecef(self, t_s: float) -> np.ndarray:
        pos, _ = self.positions_velocities(t_s)
        return eci_to_ecef(pos, self.epoch_jd + float(t_s) / 86400.0)


def load_tle_snapshot(
    manifest_path: str | os.PathLike,
    epoch: str | datetime | None = None,
    max_sats: int | None = None,
    name_prefix: str | None = None,
    leo_only: bool = True,
) -> tuple[TLEConstellation, dict]:
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_path = Path(manifest["raw_file"])
    if not raw_path.is_absolute():
        raw_path = manifest_path.parent / raw_path
    text = raw_path.read_text(encoding="utf-8", errors="replace")
    records = parse_tle_text(text, name_prefix=name_prefix, leo_only=leo_only, max_sats=max_sats)
    if epoch is None:
        # Default: 06:00 UTC on the calendar day of retrieval if parseable, else max TLE epoch rounded up.
        try:
            ret = datetime.fromisoformat(manifest["retrieved_at_utc"].replace("Z", "+00:00"))
            epoch_dt = ret.replace(hour=6, minute=0, second=0, microsecond=0)
        except Exception:
            epoch_dt = max(r.epoch_utc for r in records)
    elif isinstance(epoch, datetime):
        epoch_dt = epoch.astimezone(timezone.utc)
    else:
        epoch_dt = parse_utc(str(epoch))
    catalog = TLEConstellation(records, epoch=epoch_dt, snapshot_id=manifest.get("snapshot_id", "tle"), manifest=manifest)
    return catalog, manifest


def validate_sgp4_reference() -> dict:
    """Validate the installed Vallado SGP4 implementation against its published vectors.

    Uses the first verification case (NORAD 00005) shipped with the sgp4 package.
    """
    import sgp4

    base = Path(sgp4.__file__).resolve().parent
    tle_text = (base / "SGP4-VER.TLE").read_text(encoding="utf-8", errors="replace")
    ver_lines = tle_text.splitlines()
    l1 = next(l for l in ver_lines if l.startswith("1 00005"))
    l2_full = next(l for l in ver_lines if l.startswith("2 00005"))
    sat = Satrec.twoline2rv(l1, l2_full[:69], WGS72)
    out_lines = (base / "tcppver.out").read_text(encoding="utf-8", errors="replace").splitlines()
    ref = []
    for line in out_lines[1:]:
        if not line.startswith(" "):
            break
        parts = line.split()
        if len(parts) < 7:
            continue
        ref.append([float(x) for x in parts[:7]])
    ref_arr = np.asarray(ref, dtype=np.float64)
    times_min = ref_arr[:, 0]
    max_pos = 0.0
    max_vel = 0.0
    n_cases = 0
    for row in ref_arr:
        tmin = float(row[0])
        err, r, v = sat.sgp4_tsince(tmin)
        if err != 0:
            continue
        max_pos = max(max_pos, float(np.max(np.abs(np.asarray(r) - row[1:4]))))
        max_vel = max(max_vel, float(np.max(np.abs(np.asarray(v) - row[4:7]))))
        n_cases += 1
    return {
        "case": "NORAD 00005 (SGP4-VER.TLE / tcppver.out)",
        "n_time_points": n_cases,
        "max_position_error_km": max_pos,
        "max_velocity_error_km_s": max_vel,
        "tolerance_km": 1e-6,
        "passed": bool(n_cases > 0 and max_pos < 1e-6),
    }


def batch_vs_direct_check(catalog: TLEConstellation, t_s: float = 0.0, n: int = 100) -> dict:
    """Compare SatrecArray batch output with direct per-satellite sgp4_tsince calls."""
    n = min(int(n), catalog.n_sats)
    pos, vel = catalog.positions_velocities(t_s)
    jd = catalog.epoch_jd + float(t_s) / 86400.0
    max_pos = 0.0
    max_vel = 0.0
    for i in range(n):
        sat = catalog.satrecs[i]
        tsince_min = (jd - (float(sat.jdsatepoch) + float(sat.jdsatepochF))) * 1440.0
        err, r, v = sat.sgp4_tsince(tsince_min)
        if err != 0:
            continue
        max_pos = max(max_pos, float(np.max(np.abs(pos[i] - np.asarray(r)))))
        max_vel = max(max_vel, float(np.max(np.abs(vel[i] - np.asarray(v)))))
    return {"n_checked": n, "max_position_diff_km": max_pos, "max_velocity_diff_km_s": max_vel}


def snapshot_summary(catalog: TLEConstellation) -> dict:
    ages = catalog.tle_age_days
    return {
        "snapshot_id": catalog.snapshot_id,
        "n_sats": catalog.n_sats,
        "epoch_utc": catalog.epoch.isoformat(),
        "tle_age_days_min": float(np.min(ages)),
        "tle_age_days_median": float(np.median(ages)),
        "tle_age_days_max": float(np.max(ages)),
        "altitude_km_min": float(np.min(catalog.alt_km)),
        "altitude_km_median": float(np.median(catalog.alt_km)),
        "altitude_km_max": float(np.max(catalog.alt_km)),
        "inclination_deg_min": float(np.min(catalog.incl_deg)),
        "inclination_deg_max": float(np.max(catalog.incl_deg)),
        "manifest": catalog.manifest,
    }


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
