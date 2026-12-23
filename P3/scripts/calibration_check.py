#!/usr/bin/env python3
"""P3 calibration check: K3 / link-budget numbers vs public Starlink measurements.

Inputs (all in-repo, no network access):
  data/measurements_reference.csv          public Starlink measurements (WetLinks TMA'24, Mohan WWW'24,
                                           Bülo ICC'24) with source URLs
  results_iota/iota_k3.csv                 K3 abstract transport runs (s1_maxdemand, cap_scale 1e-3)
  results_beta/slices/s1_maxdemand.json    the slice (path delays, link capacities)

Outputs (results_calibration/):
  calibration_rtt.csv       model RTT (propagation floor, K3 observed) vs each measured RTT statistic
  calibration_link_budget.csv  per-link range (from propagation delay) vs configured capacity vs the
                            default parametric LinkBudget capacity
  calibration.json          summary + notes on what is / is not comparable

Interpretation rules (written into the JSON as `notes`):
  * RTT: comparable. K3 s1_maxdemand is a pure bent-pipe path (GS -> sat -> ISL ... -> sat -> GS) with
    zero processing/queueing at the floor, so it should be compared with the *bent-pipe* measurements
    (WetLinks 31.1-34.6 ms mean, Mohan 35-50 ms); full-route measurements add PoP/backbone RTT.
  * Throughput: NOT comparable. K3 runs at cap_scale 1e-3 to keep the BDP at a few hundred packets, and
    the user access link (where WetLinks measures 100-240 Mbps) is not part of the slice at all.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
for p in (P3_ROOT, P3_ROOT / "scripts", P3_ROOT.parent / "P2", P3_ROOT.parent / "P1"):
    sys.path.insert(0, str(p))

from run_p3_beta import _spec_path  # noqa: E402
from leo_p3.slice_builder import load_spec  # noqa: E402
from leo_sim.link_budget import LinkBudget  # noqa: E402

REF_CSV = P3_ROOT / "data" / "measurements_reference.csv"
K3_CSV = P3_ROOT / "results_iota" / "iota_k3.csv"
OUT_DIR = P3_ROOT / "results_calibration"
C_KM_PER_MS = 299792.458 * 1e-3 / 2.0  # one-way range per ms of propagation delay (divide by 2 for RTT)


def _f(x):
    return None if x in (None, "") else float(x)


def load_reference():
    with open(REF_CSV, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["value_low"], r["value_high"] = _f(r["value_low"]), _f(r["value_high"])
    return rows


def load_k3_rtt():
    with open(K3_CSV, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    base = [r for r in rows if "_hs_" not in r["variant"] and "_hsat_" not in r["variant"]
            and r["experiment"] == "k3"]
    nogap = [r for r in base if float(r["gap_s"]) == 0.0]
    by_cc = {}
    for r in nogap:
        key = f"{r['protocol']}_{r['cc']}"
        by_cc.setdefault(key, []).append(float(r["rtt_ms_p50"]))
    return {
        "n_variants": len(rows),
        "base_nogap_rtt_p50_ms": sorted(float(r["rtt_ms_p50"]) for r in nogap),
        "base_nogap_rtt_p95_ms": sorted(float(r["rtt_ms_p95"]) for r in nogap),
        "min_rtt_p50_ms": min(float(r["rtt_ms_p50"]) for r in nogap),
        "by_protocol_cc_mean_rtt_p50_ms": {k: round(sum(v) / len(v), 2) for k, v in sorted(by_cc.items())},
        "base_nogap_goodput_gbps": [round(float(r["goodput_gbps"]), 4) for r in nogap],
    }


def rtt_table(k3, ref):
    spec = load_spec(_spec_path("s1_maxdemand"))
    prop_ms = {f"path{p['path_id']}": 2.0 * float(p["prop_delay_ms"]) for p in spec["path_infos"]}
    model_points = [("propagation_floor_rtt", f"path0_7hops", prop_ms["path0"], "ms"),
                    ("propagation_floor_rtt", f"path1_17hops", prop_ms["path1"], "ms"),
                    ("k3_observed_rtt_p50", "min_base_nogap_all_cc", k3["min_rtt_p50_ms"], "ms")]
    measured = [r for r in ref
                if r["metric"] in ("rtt", "rtt_bent_pipe", "latency_bent_pipe", "latency")
                and r["statistic"] != "std"]
    out = []
    for mtype, mname, mval, unit in model_points:
        for r in measured:
            lo, hi = r["value_low"], r["value_high"]
            out.append({
                "model_quantity": mtype, "model_variant": mname, "model_value_ms": round(mval, 3),
                "reference_source": r["source"], "reference_cohort": r["cohort"],
                "reference_metric": r["metric"], "reference_statistic": r["statistic"],
                "ref_low_ms": lo, "ref_high_ms": hi, "ref_unit": r["unit"],
                "delta_vs_low_ms": round(mval - lo, 2), "delta_vs_high_ms": round(mval - hi, 2),
                "ratio_to_low": round(mval / lo, 3), "within_ref_range": bool(lo - 1e-9 <= mval <= hi + 1e-9),
                "url": r["url"],
            })
    return out, {"propagation_floor_ms": prop_ms, "slice": "s1_maxdemand",
                 "path_len_hops": [int(p["hops"]) for p in spec["path_infos"]]}


def link_budget_table():
    spec = load_spec(_spec_path("s1_maxdemand"))
    b = LinkBudget()
    out = []
    for ls in spec["links"]:
        delay_ms = float(ls["delay_ms"])
        range_km = delay_ms * C_KM_PER_MS
        cap = b.capacity_gbps(range_km)
        out.append({"link_id": int(ls["link_id"]), "kind": ls["kind"], "delay_ms": round(delay_ms, 4),
                    "range_km": round(range_km, 1), "cap_nominal_gbps": float(ls["cap_nominal_gbps"]),
                    "budget_capacity_gbps": round(float(cap), 1),
                    "budget_minus_nominal_gbps": round(float(cap) - float(ls["cap_nominal_gbps"]), 1),
                    "budget_below_nominal": bool(cap < float(ls["cap_nominal_gbps"]))})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="calibration_check.py")
    ap.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ref = load_reference()
    k3 = load_k3_rtt()
    rtt_rows, meta = rtt_table(k3, ref)
    lb_rows = link_budget_table()

    with open(OUT_DIR / "calibration_rtt.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rtt_rows[0].keys()))
        w.writeheader()
        w.writerows(rtt_rows)
    with open(OUT_DIR / "calibration_link_budget.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(lb_rows[0].keys()))
        w.writeheader()
        w.writerows(lb_rows)

    bent_links = [r for r in lb_rows if r["kind"] == "isl"]
    gs_links = [r for r in lb_rows if r["kind"] == "gs"]
    summary = {
        "k3": k3,
        "slice": meta,
        "rtt_rows": len(rtt_rows),
        "link_budget": {
            "default_params": {"wavelength_nm": 1550, "tx_power_w": 0.5, "aperture_m": 0.10,
                               "efficiency": 0.5, "bandwidth_ghz": 12.5, "noise_figure_db": 5.0,
                               "implementation_margin_db": 3.0, "hardware_cap_gbps": 200.0},
            "isl_range_km": [min(r["range_km"] for r in bent_links), max(r["range_km"] for r in bent_links)],
            "gs_range_km": [min(r["range_km"] for r in gs_links), max(r["range_km"] for r in gs_links)],
            "links_below_nominal": [r["link_id"] for r in lb_rows if r["budget_below_nominal"]],
            "min_budget_margin_gbps": min(r["budget_minus_nominal_gbps"] for r in lb_rows),
            "note": "LinkBudget with default parameters is optimistic relative to the configured profile: "
                    "every GS/ISL hop except a ~985 km ISL (166.9 vs 200 Gbps) exceeds nominal capacity.",
        },
        "notes": [
            "RTT is comparable: K3 s1_maxdemand is a bent-pipe path (GS-sat-ISL*-sat-GS) with no "
            "processing or PoP/backbone delay at the propagation floor, so compare with bent-pipe RTT "
            "(WetLinks mean 31.1-34.6 ms; Mohan range 35-50 ms), not with full-route RTT (61.5-63.5 ms).",
            "Throughput is NOT comparable: K3 uses cap_scale 1e-3 (BDP ~ a few hundred packets) and the "
            "user access link where WetLinks/Bulo measure 100-240 Mbps downlink is not in the slice.",
            "The reference numbers are terminal measurements including user-terminal link and scheduling "
            "effects; the model is a propagation-delay floor for the transport path.",
        ],
    }
    (OUT_DIR / "calibration.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{'model':<26}{'variant':<22}{'ms':>8}  {'ref (metric/stat)':<34}{'range ms':>16}{'ratio':>7}")
    for r in rtt_rows:
        rng = f"{r['ref_low_ms']:g}..{r['ref_high_ms']:g}"
        print(f"{r['model_quantity']:<26}{r['model_variant']:<22}{r['model_value_ms']:8.2f}  "
              f"{r['reference_source'] + ' ' + r['reference_metric'] + '/' + r['reference_statistic']:<34}"
              f"{rng:>16}{r['ratio_to_low']:7.2f}")
    print(f"[calibration] wrote {OUT_DIR / 'calibration_rtt.csv'} ({len(rtt_rows)} rows), "
          f"{OUT_DIR / 'calibration_link_budget.csv'} ({len(lb_rows)} rows), calibration.json")
    print(f"[link-budget] ISL range {summary['link_budget']['isl_range_km']} km, GS {summary['link_budget']['gs_range_km']} km, "
          f"links below nominal: {summary['link_budget']['links_below_nominal']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
