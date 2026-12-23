"""P2 command line interface: run or compare flow-level routing protocols."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from .config import P2Config, load_p2_config
from .flow_engine import run_flow_simulation


def _apply_overrides(cfg: P2Config, args) -> P2Config:
    raw = cfg.raw
    traffic = raw.setdefault("traffic", {})
    for attr, key in (("n_flows", "n_flows"), ("load_fraction", "load_fraction"), ("active_gs", "active_gs"),
                      ("model", "model"), ("seed", "seed")):
        v = getattr(args, attr, None)
        if v is not None:
            traffic[key] = v
            cfg.flow[key] = v
    for attr, key in (("duration", "duration_s"), ("routing_epoch", "routing_epoch_s"),
                      ("queue_dt", "queue_dt_s"), ("metric_step", "metric_step_s")):
        v = getattr(args, attr, None)
        if v is not None:
            raw[key] = v
            cfg.flow[key] = v
    if getattr(args, "duration", None) is not None:
        cfg.scenario["duration_s"] = args.duration
    return cfg


def _fmt_summary(s: dict) -> dict:
    keys = ["protocol", "scenario_id", "n_sats", "active_gs", "n_flows", "od_pairs", "total_demand_gbps",
            "avg_hops", "fallback_fraction", "avg_sr_header_bytes", "latency_ms_mean", "latency_ms_p95_step_mean",
            "loss_prob_mean", "delivery_ratio", "throughput_gbps_mean", "max_util", "avg_util",
            "peak_queue_mb", "compute_time_s", "routing_epochs", "state_summary", "notes"]
    return {k: s.get(k) for k in keys if k in s}


def cmd_run(args):
    cfg = _apply_overrides(load_p2_config(args.config), args)
    outdir = Path(args.outdir) if args.outdir else None
    res = run_flow_simulation(cfg, args.protocol, save_dir=outdir, verbose=not args.quiet)
    s = _fmt_summary(res["summary"])
    print(json.dumps(s, ensure_ascii=False, indent=2, default=float))
    if outdir:
        (outdir / f"{args.protocol}_summary_pretty.json").write_text(json.dumps(s, ensure_ascii=False, indent=2, default=float), encoding="utf-8")


def cmd_compare(args):
    base_cfg = load_p2_config(args.config)
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    protocols = [p.strip() for p in args.protocols.split(",") if p.strip()]
    rows = []
    for proto in protocols:
        cfg = load_p2_config(args.config)  # fresh copy each protocol
        cfg = _apply_overrides(cfg, args)
        print(f"=== {cfg.scenario_id} / {proto} ===", flush=True)
        res = run_flow_simulation(cfg, proto, save_dir=outdir, verbose=not args.quiet)
        s = res["summary"]
        rows.append(_fmt_summary(s))
        print(json.dumps(_fmt_summary(s), ensure_ascii=False, indent=2, default=float), flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(outdir / "comparison.csv", index=False)
    (outdir / "comparison.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2, default=float), encoding="utf-8")
    print(f"comparison saved to {outdir / 'comparison.csv'}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leo-p2", description="LEO-Sim P2 flow-level engine (alpha)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(q):
        q.add_argument("--config", required=True)
        q.add_argument("--n-flows", dest="n_flows", type=int, default=None)
        q.add_argument("--load-fraction", dest="load_fraction", type=float, default=None)
        q.add_argument("--active-gs", dest="active_gs", type=int, default=None)
        q.add_argument("--model", dest="model", default=None)
        q.add_argument("--seed", dest="seed", type=int, default=None)
        q.add_argument("--duration", dest="duration", type=float, default=None)
        q.add_argument("--routing-epoch", dest="routing_epoch", type=float, default=None)
        q.add_argument("--queue-dt", dest="queue_dt", type=float, default=None)
        q.add_argument("--metric-step", dest="metric_step", type=float, default=None)
        q.add_argument("--quiet", action="store_true")

    q = sub.add_parser("run", help="run one routing protocol")
    add_common(q)
    q.add_argument("--protocol", required=True)
    q.add_argument("--outdir", default=None)
    q.set_defaults(func=cmd_run)

    q = sub.add_parser("compare", help="run several routing protocols and write comparison.csv")
    add_common(q)
    q.add_argument("--protocols", default="sp,load_aware,hierls,geogrid,srv6")
    q.add_argument("--outdir", required=True)
    q.set_defaults(func=cmd_compare)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
