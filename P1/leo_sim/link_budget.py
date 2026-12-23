"""Parametric optical ISL link-budget model: range -> SNR -> Shannon capacity (Gbps).

d (km)  ->  FSPL = (4*pi*d/lambda)^2  ->  P_rx = P_tx * G_t * G_r / FSPL
        ->  SNR = P_rx / (k*T*B*NF)   ->  C = B * log2(1 + SNR / margin)  ->  min(C, cap)

The aperture gains use the ideal diffraction-limited antenna gain (pi*D/lambda)^2 times an
optical throughput factor.  NOT modelled: pointing/aberration losses beyond the efficiencies,
scintillation, turbulence, background light, atmospheric loss, per-modulation/coding curves
(Shannon + implementation margin instead).  Use it for **sensitivity studies** ("what happens to
the rate profile if the aperture drops from 10 cm to 5 cm?"), not for a hardware link design.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
import math

import numpy as np

K_BOLTZMANN = 1.380649e-23
T_NOISE_K = 290.0


@dataclass
class LinkBudget:
    wavelength_nm: float = 1550.0
    tx_power_w: float = 0.5            # per terminal (~27 dBm)
    tx_aperture_m: float = 0.10        # telescope diameter
    rx_aperture_m: float = 0.10
    tx_efficiency: float = 0.5         # optics / pointing throughput
    rx_efficiency: float = 0.5
    bandwidth_ghz: float = 12.5        # receiver electrical bandwidth
    noise_figure_db: float = 5.0
    implementation_margin_db: float = 3.0
    hardware_cap_gbps: float = 200.0

    @classmethod
    def from_dict(cls, d: dict | None) -> "LinkBudget":
        names = {f.name for f in fields(cls)}
        kw = {k: float(v) for k, v in (d or {}).items() if k in names}
        return cls(**kw)

    def _lambda_m(self) -> float:
        return float(self.wavelength_nm) * 1e-9

    def gain_db(self) -> float:
        lam = self._lambda_m()
        gt = (math.pi * self.tx_aperture_m / lam) ** 2 * self.tx_efficiency
        gr = (math.pi * self.rx_aperture_m / lam) ** 2 * self.rx_efficiency
        return 10.0 * math.log10(gt) + 10.0 * math.log10(gr)

    def noise_dbm(self) -> float:
        n_w = K_BOLTZMANN * T_NOISE_K * (self.bandwidth_ghz * 1e9) * 10.0 ** (self.noise_figure_db / 10.0)
        return 10.0 * math.log10(n_w * 1000.0)

    def fspl_db(self, range_km) -> np.ndarray:
        d_m = np.maximum(np.asarray(range_km, dtype=np.float64), 1e-9) * 1000.0
        return 20.0 * np.log10(4.0 * math.pi * d_m / self._lambda_m())

    def snr_db(self, range_km) -> np.ndarray:
        p_tx_dbm = 10.0 * math.log10(self.tx_power_w * 1000.0)
        return p_tx_dbm + self.gain_db() - self.fspl_db(range_km) - self.noise_dbm()

    def capacity_gbps(self, range_km) -> np.ndarray:
        snr_lin = 10.0 ** (self.snr_db(range_km) / 10.0)
        eff = snr_lin / 10.0 ** (self.implementation_margin_db / 10.0)
        cap = self.bandwidth_ghz * np.log2(1.0 + np.maximum(eff, 0.0))
        return np.minimum(cap, float(self.hardware_cap_gbps))

    def max_range_km(self, rate_gbps: float) -> float:
        """Range at which the Shannon capacity (with margin) equals `rate_gbps`."""
        r = float(rate_gbps)
        if r <= 0.0:
            return float("inf")
        if r >= self.hardware_cap_gbps:
            return float("nan")          # capped by hardware: range is not budget-limited
        snr_req_lin = (2.0 ** (r / self.bandwidth_ghz) - 1.0) * 10.0 ** (self.implementation_margin_db / 10.0)
        snr_req_db = 10.0 * math.log10(snr_req_lin)
        p_tx_dbm = 10.0 * math.log10(self.tx_power_w * 1000.0)
        fspl_max = p_tx_dbm + self.gain_db() - self.noise_dbm() - snr_req_db
        d_m = self._lambda_m() / (4.0 * math.pi) * 10.0 ** (fspl_max / 20.0)
        return d_m / 1000.0
