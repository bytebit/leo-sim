"""P2-beta demand-perturbation ensemble on S1 (1.6k): 5 lognormal demand draws (sigma=0.2, total demand kept
constant) x 6 protocols -> mean, sd and 95% CI half-width (t, n=5) for routing-comparison metrics.

(`capacity_aware: true` makes the OD matrix deterministic, so a traffic-seed change gives zero variance;
perturbing the OD demand is the meaningful ensemble for PC.)
Outputs: results_beta/s1_ci/ci_rows.csv/.json and ci_summary.csv.
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from leo_p2.config import build_p2_world, load_p2_config
from leo_p2.flow_engine import run_flow_simulation
from leo_p2.traffic import FlowSet, generate_flows

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "results_beta" / "s1_ci"
OUT.mkdir(parents=True, exist_ok=True)
N_REP = 5
SIGMA = 0.2
PROTOS = ["sp", "load_aware", "srv6", "hierls", "geogrid", "cgr_lite"]
METRICS = ["delivery_ratio", "latency_ms_mean", "avg_hops", "max_util", "loss_prob_mean", "throughput_gbps_mean"]
T975 = {2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571, 7: 2.447}

base_cfg = load_p2_config(ROOT / "configs" / "s1_flow.yaml")
world = build_p2_world(base_cfg)
fs0 = generate_flows(world, base_cfg.flow)
total0 = float(fs0.od_table["demand_gbps"].sum())

rows = []
# unperturbed reference (rep = -1)
for proto in PROTOS:
    cfg = load_p2_config(ROOT / "configs" / "s1_flow.yaml")
    s = run_flow_simulation(cfg, proto, world=world, flow_set=fs0, verbose=False)["summary"]
    rows.append({"rep": -1, "protocol": proto, **{k: s.get(k) for k in METRICS}})
for rep in range(N_REP):
    rng = np.random.default_rng(7000 + rep)
    od = fs0.od_table.copy()
    noise = rng.lognormal(mean=0.0, sigma=SIGMA, size=len(od))
    d = od["demand_gbps"].to_numpy(dtype=float) * noise
    d *= total0 / d.sum()
    od["demand_gbps"] = d
    fs = FlowSet(flows=fs0.flows, od_table=od, active_gs_indices=fs0.active_gs_indices,
                 total_demand_gbps=float(d.sum()), seed=fs0.seed, model=fs0.model, load_fraction=fs0.load_fraction)
    for proto in PROTOS:
        cfg = load_p2_config(ROOT / "configs" / "s1_flow.yaml")
        s = run_flow_simulation(cfg, proto, world=world, flow_set=fs, verbose=False)["summary"]
        rows.append({"rep": rep, "protocol": proto, **{k: s.get(k) for k in METRICS}})
    print(f"rep {rep} done", flush=True)

df = pd.DataFrame(rows)
df.to_csv(OUT / "ci_rows.csv", index=False)
(OUT / "ci_rows.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
ens = df[df["rep"] >= 0]
summ = []
for proto in PROTOS:
    sub = ens[ens["protocol"] == proto]
    rec = {"protocol": proto, "n": int(len(sub))}
    for m in METRICS:
        vals = sub[m].astype(float).to_numpy()
        mean, sd = float(vals.mean()), float(vals.std(ddof=1))
        rec[f"{m}_mean"] = mean; rec[f"{m}_sd"] = sd
        rec[f"{m}_ci95_half"] = float(T975.get(len(vals), 1.96) * sd / np.sqrt(max(len(vals), 1)))
        rec[f"{m}_base"] = float(df[(df["rep"] == -1) & (df["protocol"] == proto)][m].iloc[0])
    summ.append(rec)
sdf = pd.DataFrame(summ)
sdf.to_csv(OUT / "ci_summary.csv", index=False)
print(f"{'protocol':<10}{'deliv mean±ci':>22}{'latency ms mean±ci':>24}{'hops mean±ci':>18}{'max_util mean±ci':>22}")
for _, r in sdf.iterrows():
    print(f"{r['protocol']:<10}{r['delivery_ratio_mean']:>10.4f} ± {r['delivery_ratio_ci95_half']:.4f}  "
          f"{r['latency_ms_mean_mean']:>9.2f} ± {r['latency_ms_mean_ci95_half']:>5.2f}  "
          f"{r['avg_hops_mean']:>6.2f} ± {r['avg_hops_ci95_half']:>4.2f}  "
          f"{r['max_util_mean']:>7.3f} ± {r['max_util_ci95_half']:.3f}")
print("wrote", OUT / "ci_summary.csv")
