"""Time and Earth-rotation helpers. All simulation times are seconds from epoch."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import numpy as np

JD_UNIX_EPOCH = 2440587.5
SECONDS_PER_DAY = 86400.0


def parse_utc(value: str) -> datetime:
    """Parse an ISO-8601 UTC timestamp (with trailing Z or +00:00)."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def datetime_to_jd(dt: datetime) -> float:
    return dt.timestamp() / SECONDS_PER_DAY + JD_UNIX_EPOCH


def jd_to_datetime(jd: float) -> datetime:
    return datetime.fromtimestamp((jd - JD_UNIX_EPOCH) * SECONDS_PER_DAY, tz=timezone.utc)


def split_jd(jd: float) -> tuple[float, float]:
    """Split a JD into a half-day-aligned part and a fraction in [0, 1)."""
    jd0 = math.floor(jd - 0.5) + 0.5
    return jd0, jd - jd0


def gmst_rad(jd: float | np.ndarray) -> float | np.ndarray:
    """Greenwich mean sidereal time (IAU 1982 approximation), radians."""
    jd_arr = np.asarray(jd, dtype=np.float64)
    T = (jd_arr - 2451545.0) / 36525.0
    theta_deg = (
        280.46061837
        + 360.98564736629 * (jd_arr - 2451545.0)
        + 0.000387933 * T * T
        - T * T * T / 38710000.0
    ) % 360.0
    out = np.radians(theta_deg)
    if np.ndim(jd) == 0:
        return float(out)
    return out


def eci_to_ecef(r_eci: np.ndarray, jd: float) -> np.ndarray:
    """Rotate ECI/TEME positions (..., 3) into ECEF/PEF using GMST only.

    Polar motion and the equation of the equinoxes are intentionally omitted in P1;
    this is documented as the P1 frame approximation.
    """
    theta = gmst_rad(jd)
    c, s = math.cos(theta), math.sin(theta)
    arr = np.asarray(r_eci, dtype=np.float64)
    x = c * arr[..., 0] + s * arr[..., 1]
    y = -s * arr[..., 0] + c * arr[..., 1]
    z = arr[..., 2]
    return np.stack([x, y, z], axis=-1)


def ecef_to_eci(r_ecef: np.ndarray, jd: float) -> np.ndarray:
    theta = gmst_rad(jd)
    c, s = math.cos(theta), math.sin(theta)
    arr = np.asarray(r_ecef, dtype=np.float64)
    x = c * arr[..., 0] - s * arr[..., 1]
    y = s * arr[..., 0] + c * arr[..., 1]
    z = arr[..., 2]
    return np.stack([x, y, z], axis=-1)


def time_grid(epoch: datetime, duration_s: float, step_s: float) -> tuple[np.ndarray, np.ndarray]:
    """Return (t_s, jd) arrays covering [0, duration_s] at step_s resolution."""
    if step_s <= 0:
        raise ValueError("step_s must be positive")
    n = int(math.floor(duration_s / step_s + 1e-9)) + 1
    times = np.arange(n, dtype=np.float64) * float(step_s)
    jds = datetime_to_jd(epoch) + times / SECONDS_PER_DAY
    return times, jds
