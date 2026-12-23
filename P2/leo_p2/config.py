"""P2 flow scenario loader: P1 scenario + flow/routing overrides."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import copy

import yaml

from .p1bridge import P2_ROOT, P1_ROOT, p1_build_world, p1_load_scenario

DEFAULT_FLOW = {
    "duration_s": 600.0,
    "routing_epoch_s": 60.0,
    "queue_dt_s": 1.0,
    "metric_step_s": 5.0,
    "buffer_bdp_multiplier": 1.0,
}


@dataclass
class P2Config:
    raw: dict           # full P2 yaml raw
    scenario: dict      # P1 scenario dict (merged)
    config_path: str
    flow: dict          # traffic + engine parameters

    @property
    def scenario_id(self) -> str:
        return str(self.raw.get("scenario_id", self.scenario.get("scenario_id", "p2")))


def _resolve(path_str: str, bases: list[Path]) -> Path:
    p = Path(path_str)
    if p.is_absolute():
        return p
    for b in bases:
        c = (b / p)
        if c.exists():
            return c.resolve()
    raise FileNotFoundError(f"cannot resolve {path_str} from {bases}")


def load_p2_config(path: str | Path) -> P2Config:
    cp = Path(path)
    if not cp.is_absolute():
        cand = P2_ROOT / cp
        if not cand.exists():
            cand = Path.cwd() / cp
        cp = cand
    raw = yaml.safe_load(cp.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("P2 config must be a mapping")
    base_ref = raw.get("base_scenario")
    if not base_ref:
        raise ValueError("P2 config requires base_scenario (path to a P1 scenario yaml)")
    base_path = _resolve(str(base_ref), [cp.parent, P2_ROOT, P2_ROOT.parent])
    scenario = p1_load_scenario(base_path)
    scenario = copy.deepcopy(scenario)
    # P2 overrides that belong to the P1 scenario (duration, epoch, contact step, ground stations optional)
    for k in ("duration_s", "contact_step_s", "epoch_utc"):
        if k in raw:
            scenario[k] = raw[k]
    scenario["scenario_id"] = str(raw.get("scenario_id", scenario.get("scenario_id", cp.stem)))
    flow = copy.deepcopy(DEFAULT_FLOW)
    for src in (raw.get("flow", {}), raw.get("traffic", {}), raw.get("engine", {})):
        if isinstance(src, dict):
            flow.update(src)
    # Top-level engine/traffic keys in the scenario YAML (e.g. routing_epoch_s, queue_dt_s)
    for k in list(DEFAULT_FLOW.keys()) + ["metric_step_s", "buffer_bdp_multiplier", "gs_links_per_gs"]:
        if k in raw:
            flow[k] = raw[k]
    flow["duration_s"] = float(raw.get("duration_s", scenario.get("duration_s", flow["duration_s"])))
    return P2Config(raw=raw, scenario=scenario, config_path=str(cp.resolve()), flow=flow)


def build_p2_world(cfg: P2Config):
    return p1_build_world(cfg.scenario)
