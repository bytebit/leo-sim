"""Command line interface for the P3 packet-level slice (K3-alpha).

Examples
--------
# build a slice spec from a P2 flow-level run (the K2 run is re-executed with trace collection)
python3 -m leo_p3.cli build --p2-config ../P2/configs/s1_flow.yaml --protocol sp \
    --strategy max_headroom --outdir results/s1_slice_headroom

# sweep probe rates over an existing slice spec
python3 -m leo_p3.cli sweep --slice results/s1_slice_headroom/slice_spec.json \
    --fractions 0.25,0.5,0.75,0.9,1.0,1.1,1.25,1.5 --probe-duration 0.02 \
    --outdir results/s1_slice_headroom

# build + sweep in one call
python3 -m leo_p3.cli run --p2-config ../P2/configs/s1_flow.yaml --protocol sp \
    --outdir results/s1_run
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

P3_ROOT = Path(__file__).resolve().parents[1]
P2_ROOT = P3_ROOT.parent / "P2"
if str(P2_ROOT) not in sys.path:
    sys.path.insert(0, str(P2_ROOT))

from .packet_engine import sweep_rate
from .slice_builder import (build_slice_spec, clean_link_specs, link_specs_from_spec, load_spec,
                            make_probe_flow, probe_epoch_min_residual, save_spec)

P2_SUMMARY_KEYS = ("protocol", "scenario_id", "n_sats", "active_gs", "n_flows", "od_pairs",
                   "total_demand_gbps", "avg_hops", "delivery_ratio", "latency_ms_mean", "routing_epochs")


def _apply_p2_overrides(cfg, args):
    raw = cfg.raw
    traffic = raw.setdefault("traffic", {})
    for attr, key in (("n_flows", "n_flows"), ("load_fraction", "load_fraction"),
                      ("active_gs", "active_gs"), ("seed", "seed")):
        v = getattr(args, attr, None)
        if v is not None:
            traffic[key] = v
            cfg.flow[key] = v
    for attr, key in (("duration", "duration_s"), ("routing_epoch", "routing_epoch_s")):
        v = getattr(args, attr, None)
        if v is not None:
            raw[key] = v
            cfg.flow[key] = v
    if getattr(args, "duration", None) is not None:
        cfg.scenario["duration_s"] = args.duration
    return cfg


def _build_spec(args) -> dict:
    from leo_p2.config import build_p2_world, load_p2_config
    from leo_p2.flow_engine import run_flow_simulation

    t0 = time.perf_counter()
    cfg = _apply_p2_overrides(load_p2_config(args.p2_config), args)
    world = build_p2_world(cfg)
    od_key = None
    if args.od:
        parts = [int(x) for x in args.od.replace(":", ",").split(",") if x.strip() != ""]
        if len(parts) != 2:
            raise SystemExit("--od must look like 'src_k,dst_k'")
        od_key = (parts[0], parts[1])
    res = run_flow_simulation(cfg, args.protocol, world=world, collect_epoch_loads=True,
                              verbose=not args.quiet)
    spec = build_slice_spec(res, world, od_key=od_key, strategy=args.strategy,
                            buffer_ms=args.buffer_ms, protocol=args.protocol)
    spec["scenario_id"] = cfg.scenario_id
    spec["p2_config"] = str(args.p2_config)
    spec["p2_summary"] = {k: res["summary"].get(k) for k in P2_SUMMARY_KEYS}
    spec["built_wall_time_s"] = round(time.perf_counter() - t0, 3)
    return spec


def _run_sweep(spec: dict, args, outdir: Path) -> dict:
    t0 = time.perf_counter()
    outdir.mkdir(parents=True, exist_ok=True)
    links = link_specs_from_spec(spec)
    start = float(args.probe_start)
    probe_dur = float(args.probe_duration)
    pkt = int(args.packet_bytes)
    window = float(spec["window"]["duration_s"])
    if start < 0 or probe_dur <= 0:
        raise SystemExit("--probe-start must be >= 0 and --probe-duration > 0")
    if start + probe_dur > window + 1e-9:
        raise SystemExit(f"probe ends at {start + probe_dur} s, beyond the slice window {window} s")
    r_epoch = probe_epoch_min_residual(spec, start)
    fractions = None
    if args.rates:
        rates = [float(x) for x in args.rates.split(",") if x.strip()]
    else:
        fractions = [float(x) for x in args.fractions.split(",") if x.strip()]
        if r_epoch <= 0:
            raise SystemExit("probe-epoch min residual is 0 Gbps; pass --rates explicitly "
                             "or choose a slice/probe epoch with headroom")
        rates = [round(f * r_epoch, 6) for f in fractions]
    if not rates:
        raise SystemExit("no probe rates")
    tpl = make_probe_flow(spec, rate_gbps=1.0, packet_bytes=pkt, start_s=start, probe_duration_s=probe_dur)
    rows = sweep_rate(links, tpl, rates, window)
    for i, row in enumerate(rows):
        row["rate_fraction"] = (fractions[i] if fractions is not None
                                else (row["offered_gbps"] / r_epoch if r_epoch > 0 else None))
        row["probe_epoch_min_residual_gbps"] = r_epoch
    if args.clean_control:
        clean_rows = sweep_rate(clean_link_specs(spec), tpl, rates, window)
        for row, c in zip(rows, clean_rows):
            row["clean_delivery_ratio"] = c["delivery_ratio"]
            row["clean_goodput_gbps"] = c["goodput_gbps"]
            row["clean_latency_ms_p95"] = c["latency_ms_p95"]
    wall = time.perf_counter() - t0
    out = {
        "slice_id": f"{spec.get('scenario_id', 'p2')}-{spec['od']['src_k']}-{spec['od']['dst_k']}",
        "protocol": spec["protocol"],
        "od": spec["od"], "path_len_hops": spec["path_len_hops"],
        "bottleneck": spec["bottleneck"],
        "probe": {"start_s": start, "duration_s": probe_dur, "packet_bytes": pkt,
                  "rates_gbps": rates, "fractions": fractions,
                  "probe_epoch_min_residual_gbps": r_epoch, "clean_control": bool(args.clean_control)},
        "window_s": window,
        "rows": rows,
        "wall_time_s": round(wall, 3),
    }
    (outdir / "sweep_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(outdir / "sweep.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    print(f"scenario={spec.get('scenario_id')} od={spec['od']['src_k']}->{spec['od']['dst_k']} "
          f"hops={spec['path_len_hops']} propagation={spec['path_prop_delay_ms']:.1f} ms "
          f"bottleneck_residual={spec['bottleneck']['residual_mean_gbps']:.3f} Gbps "
          f"probe_epoch_residual={r_epoch:.3f} Gbps")
    print(f"{'rate_Gbps':>10} {'frac':>6} {'deliv':>7} {'qdrop':>7} {'goodput':>9} {'p50_ms':>8} {'p95_ms':>8} {'p99_ms':>9}")
    for r in rows:
        frac = r["rate_fraction"]
        print(f"{r['offered_gbps']:10.3f} {('%.2f' % frac) if frac is not None else '-':>6} "
              f"{r['delivery_ratio']:7.4f} {r['queue_drop_ratio']:7.4f} {r['goodput_gbps']:9.4f} "
              f"{r['latency_ms_p50']:8.2f} {r['latency_ms_p95']:8.2f} {r['latency_ms_p99']:9.2f}")
    return out


def cmd_build(args):
    spec = _build_spec(args)
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    save_spec(spec, outdir / "slice_spec.json")
    od = spec["od"]; bn = spec["bottleneck"]
    print(f"slice built: scenario={spec['scenario_id']} od={od['src_k']}->{od['dst_k']} "
          f"demand={od['demand_gbps']:.3f} Gbps hops={spec['path_len_hops']} "
          f"prop={spec['path_prop_delay_ms']:.1f} ms bottleneck_link={bn['link_id']} ({bn['kind']}) "
          f"residual_mean={bn['residual_mean_gbps']:.3f} Gbps epoch0_min_residual={spec['min_residual_epoch0_gbps']:.3f} Gbps")
    print(f"saved {outdir / 'slice_spec.json'}")


def cmd_sweep(args):
    spec = load_spec(args.slice)
    outdir = Path(args.outdir) if args.outdir else Path(args.slice).resolve().parent
    _run_sweep(spec, args, outdir)


def cmd_run(args):
    spec = _build_spec(args)
    outdir = Path(args.outdir); outdir.mkdir(parents=True, exist_ok=True)
    save_spec(spec, outdir / "slice_spec.json")
    _run_sweep(spec, args, outdir)


def _add_p2_args(q):
    q.add_argument("--p2-config", required=True, help="P2 flow scenario yaml")
    q.add_argument("--protocol", default="sp", help="P2 routing protocol used for the background")
    q.add_argument("--od", default=None, help="explicit OD as 'src_k,dst_k' (default: strategy)")
    q.add_argument("--strategy", default="max_headroom",
                   choices=("max_demand", "min_demand", "median_demand", "max_headroom"))
    q.add_argument("--buffer-ms", dest="buffer_ms", type=float, default=1.0,
                   help="per-link buffer expressed as milliseconds of effective capacity")
    q.add_argument("--n-flows", dest="n_flows", type=int, default=None)
    q.add_argument("--load-fraction", dest="load_fraction", type=float, default=None)
    q.add_argument("--active-gs", dest="active_gs", type=int, default=None)
    q.add_argument("--duration", type=float, default=None)
    q.add_argument("--routing-epoch", dest="routing_epoch", type=float, default=None)
    q.add_argument("--seed", type=int, default=None)
    q.add_argument("--quiet", action="store_true")


def _add_sweep_args(q):
    q.add_argument("--fractions", default="0.25,0.5,0.75,0.9,1.0,1.25,1.5",
                   help="probe rates as fractions of the probe-epoch minimum residual capacity")
    q.add_argument("--rates", default=None,
                   help="explicit probe rates in Gbps (overrides --fractions)")
    q.add_argument("--probe-start", dest="probe_start", type=float, default=0.0)
    q.add_argument("--probe-duration", dest="probe_duration", type=float, default=0.02,
                   help="probe burst length in seconds (short bursts keep high-capacity slices tractable)")
    q.add_argument("--packet-bytes", dest="packet_bytes", type=int, default=1200)
    q.add_argument("--clean-control", dest="clean_control", action="store_true",
                   help="also run the same probe sweep with the K2 background removed")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leo-p3", description="LEO-Sim P3 packet-level slice engine (K3-alpha)")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="run the K2 flow engine with trace collection and save a slice spec")
    _add_p2_args(b); b.add_argument("--outdir", required=True); b.set_defaults(func=cmd_build)

    s = sub.add_parser("sweep", help="run probe-rate sweeps over a saved slice spec")
    s.add_argument("--slice", required=True); s.add_argument("--outdir", default=None)
    _add_sweep_args(s); s.set_defaults(func=cmd_sweep)

    r = sub.add_parser("run", help="build a slice spec and sweep probe rates in one call")
    _add_p2_args(r); _add_sweep_args(r); r.add_argument("--outdir", required=True)
    r.set_defaults(func=cmd_run)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
