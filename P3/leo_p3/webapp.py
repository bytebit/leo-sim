"""LEO-Sim P3 本地 Web 界面（标准库 http.server，无第三方依赖）。

用法：
    cd P3
    python3 -m leo_p3.webapp --port 8765
浏览器打开 http://127.0.0.1:8765/ 。页面包含四个视图：总览、切片、实验结果、在线试跑。
只监听 127.0.0.1；所有数据都从 P3 目录下的切片规格 / CSV / JSON 结果读取。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

P3_ROOT = Path(__file__).resolve().parents[1]
WEB_FILE = Path(__file__).resolve().parent / "webui.html"

SLICE_SOURCES = [
    {"id": "alpha_headroom", "label": "S1 headroom（alpha 单路径）", "path": P3_ROOT / "results" / "s1_headroom" / "slice_spec.json"},
    {"id": "alpha_maxdemand", "label": "S1 maxdemand（alpha 单路径）", "path": P3_ROOT / "results" / "s1_maxdemand" / "slice_spec.json"},
    {"id": "beta_headroom", "label": "S1 headroom（beta 双路径）", "path": P3_ROOT / "results_beta" / "slices" / "s1_headroom.json"},
    {"id": "beta_maxdemand", "label": "S1 maxdemand（beta 双路径）", "path": P3_ROOT / "results_beta" / "slices" / "s1_maxdemand.json"},
    {"id": "eps_prefix", "label": "S6 前缀 TLE 接触切片（epsilon）", "path": P3_ROOT / "results_epsilon" / "s6_contact_slice.json"},
    {"id": "eps_full", "label": "S6 完整 TLE 接触切片（zeta）", "path": P3_ROOT / "results_epsilon" / "full" / "s6_contact_slice.json"},
]

RUN_SLICES = {
    "s1_maxdemand": {"label": "s1_maxdemand（7 跳 · 18.1 ms · 瓶颈 57.4 Mbps）",
                     "spec": P3_ROOT / "results_beta" / "slices" / "s1_maxdemand.json", "cap_scale": 1e-3},
    "s1_headroom": {"label": "s1_headroom（22 跳 · 59.6 ms · 瓶颈 32.6 Mbps）",
                    "spec": P3_ROOT / "results_beta" / "slices" / "s1_headroom.json", "cap_scale": 5e-4},
}
RUN_PROTOCOLS = ("cbr", "tcp", "quic", "mpquic_rr", "dtn")
RUN_GAPS = (0.0, 0.25, 0.5, 0.75)
RUN_ACTIVE = (1.0, 1.5, 2.0, 2.5)

EXP_SOURCES = [
    ("alpha_headroom", "alpha · S1 headroom 速率扫描", P3_ROOT / "results" / "s1_headroom" / "sweep.csv"),
    ("alpha_maxdemand", "alpha · S1 maxdemand 速率扫描", P3_ROOT / "results" / "s1_maxdemand" / "sweep.csv"),
    ("beta", "beta · 18 次传输运行", P3_ROOT / "results_beta" / "beta_summary.csv"),
    ("gamma_outage", "gamma · 中断 / DTN", P3_ROOT / "results_gamma" / "gamma_outage.csv"),
    ("gamma_fairness", "gamma · 多流公平性", P3_ROOT / "results_gamma" / "gamma_fairness.csv"),
    ("delta", "delta · 中断相位与参数对照", P3_ROOT / "results_delta" / "delta_summary.csv"),
    ("epsilon_prefix", "epsilon · S6 前缀接触间隙", P3_ROOT / "results_epsilon" / "epsilon_summary.csv"),
    ("epsilon_full", "zeta · S6 完整目录接触间隙", P3_ROOT / "results_epsilon" / "full" / "epsilon_summary.csv"),
]

STAGES = [
    ("alpha", "K3-alpha", "CBR 探测流 + FIFO 字节队列 + 残差容量与逐跳时延；S1 两条切片的速率扫描与逐字节核对。", "docs/P3_阶段报告.md"),
    ("beta", "K3-beta", "TCP-SACK / QUIC / MPQUIC 传输抽象；容量缩放切片上的 18 次运行。", "docs/P3_beta_阶段报告.md"),
    ("gamma", "P3-gamma", "链路中断窗口、DTN 存储-转发补充模式与多流公平性。", "docs/P3_gamma_阶段报告.md"),
    ("delta", "P3-delta", "中断相位、DTN 速率/缓冲对照、周期中断与 IW-32。", "docs/P3_delta_阶段报告.md"),
    ("epsilon", "P3-epsilon", "P1 TLE 接触表驱动的 25 s 接触中断（S6 前缀目录）。", "docs/P3_epsilon_阶段报告.md"),
    ("zeta", "P3-zeta", "完整 10,532 颗 TLE 目录的 35 s 接触中断与间隙后 resume 恢复。", "docs/P3_zeta_阶段报告.md"),
]


# --------------------------------------------------------------------------- data helpers
def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8") as fh:
        return [dict(r) for r in csv.DictReader(fh)]


def _load_json(path: Path):
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _experiments() -> dict:
    return {key: _read_csv(p) for key, _label, p in EXP_SOURCES}


def _count_tests() -> int:
    n = 0
    for p in (P3_ROOT / "tests").glob("test_*.py"):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("def test_"):
                n += 1
    return n


def _slice_summary(src: dict) -> dict:
    spec = _load_json(src["path"])
    out = {"id": src["id"], "label": src["label"], "exists": spec is not None}
    if spec:
        out.update({
            "hops": spec.get("path_len_hops", len(spec.get("path", []))),
            "prop_ms": round(float(spec.get("path_prop_delay_ms", 0.0)), 2),
            "od": spec.get("od"),
            "n_paths": spec.get("n_paths", 1),
            "window_s": (spec.get("window") or {}).get("duration_s"),
        })
    return out


def _slice_detail(sid: str) -> dict:
    src = next((s for s in SLICE_SOURCES if s["id"] == sid), None)
    if src is None:
        raise ValueError(f"unknown slice id {sid!r}")
    spec = _load_json(src["path"])
    if spec is None:
        raise ValueError(f"slice spec not found: {src['path'].name}")
    out = {
        "id": sid, "label": src["label"], "od": spec.get("od"),
        "path": spec.get("path", []), "path_len_hops": spec.get("path_len_hops", len(spec.get("path", []))),
        "path_prop_delay_ms": spec.get("path_prop_delay_ms"), "bottleneck": spec.get("bottleneck"),
        "window": spec.get("window"), "n_paths": spec.get("n_paths", 1),
        "paths": spec.get("paths", [spec.get("path", [])]), "path_infos": spec.get("path_infos"),
        "min_residual_epoch0_gbps": spec.get("min_residual_epoch0_gbps"),
        "buffer_ms": spec.get("buffer_ms"),
        "links": [
            {k: r.get(k) for k in ("link_id", "kind", "from_node", "to_node", "cap_nominal_gbps", "delay_ms",
                                   "cap_eff_gbps", "bg_gbps", "residual_gbps")}
            for r in spec.get("links", [])
        ],
    }
    if sid in ("eps_prefix", "eps_full"):
        meta = _load_json(src["path"].parent / "s6_contact_meta.json")
        if meta is not None:
            out["meta"] = meta
    return out


def _overview() -> dict:
    from . import __version__
    exps = _experiments()
    ds_meta = [{"id": k, "label": label, "rows": len(exps.get(k, []))} for k, label, _p in EXP_SOURCES]
    runs = {
        "alpha": len(exps.get("alpha_headroom", [])) + len(exps.get("alpha_maxdemand", [])),
        "beta": len(exps.get("beta", [])),
        "gamma": len(exps.get("gamma_outage", [])) + len(exps.get("gamma_fairness", [])),
        "delta": len(exps.get("delta", [])),
        "epsilon": len(exps.get("epsilon_prefix", [])),
        "zeta": len(exps.get("epsilon_full", [])),
    }
    first_ds = {"alpha": "alpha_headroom", "beta": "beta", "gamma": "gamma_outage", "delta": "delta",
                "epsilon": "epsilon_prefix", "zeta": "epsilon_full"}
    stages = []
    for i, (sid, title, desc, doc) in enumerate(STAGES, 1):
        stages.append({"index": i, "id": sid, "title": title, "desc": desc, "doc": doc,
                       "runs": runs.get(sid, 0), "dataset": first_ds.get(sid)})
    return {
        "version": __version__, "stages": stages, "datasets": ds_meta,
        "slices": [_slice_summary(s) for s in SLICE_SOURCES],
        "total_runs": sum(runs.values()), "tests": _count_tests(),
        "run_options": {"slices": [{"id": k, "label": v["label"]} for k, v in RUN_SLICES.items()],
                        "protocols": list(RUN_PROTOCOLS), "gaps": list(RUN_GAPS), "active": list(RUN_ACTIVE)},
    }


# --------------------------------------------------------------------------- live run
def run_custom(params: dict) -> dict:
    """在线试跑：与 gamma 同构的简化场景（s1 双路径切片、出口 GS 边中断 [0.5, 0.5+gap]）。"""
    from .packet_engine import FlowSpec, PacketSliceSimulator
    from .slice_builder import link_specs_from_spec, load_spec, probe_epoch_min_residual
    from .transport_engine import TransportFlowSpec, TransportSliceSimulator

    sid = str(params.get("slice", "s1_maxdemand"))
    proto = str(params.get("protocol", "tcp"))
    if sid not in RUN_SLICES:
        raise ValueError(f"未知切片 {sid!r}，可选：{list(RUN_SLICES)}")
    if proto not in RUN_PROTOCOLS:
        raise ValueError(f"未知协议 {proto!r}，可选：{list(RUN_PROTOCOLS)}")
    try:
        gap = float(params.get("gap_s", 0.0))
        active = float(params.get("active_s", 2.0))
    except (TypeError, ValueError):
        raise ValueError("gap_s 与 active_s 必须是数字")
    if not (0.0 <= gap <= 0.75):
        raise ValueError("gap_s 需在 [0, 0.75] 秒内（在线试跑限制）")
    if not (0.5 <= active <= 2.5):
        raise ValueError("active_s 需在 [0.5, 2.5] 秒内（在线试跑限制）")

    info = RUN_SLICES[sid]
    spec = load_spec(info["spec"])
    scale = float(info["cap_scale"])
    r_scaled = probe_epoch_min_residual(spec, 0.0) * scale
    window = active + gap + 2.0
    path = [int(e) for e in spec["path"]]
    base_links = link_specs_from_spec(spec, cap_scale=scale)
    cust_ms = 3000.0      # DTN custody buffer: 3 s of effective capacity (same as zeta experiments)
    links = []
    for ls in base_links:
        kw = {}
        if gap > 0 and int(ls.link_id) == path[-1]:
            kw["outages"] = [(0.5, 0.5 + gap)]
        if proto == "dtn":
            cap_mean = sum(ls.cap_series) / max(1, len(ls.cap_series))
            kw["buffer_bytes"] = max(1, int(round(cust_ms * 1e-3 * cap_mean * 1e9 / 8.0)))
        links.append(replace(ls, **kw) if kw else ls)

    t0 = time.perf_counter()
    if proto == "cbr":
        flow = FlowSpec(flow_id=0, path=path, rate_gbps=r_scaled, packet_bytes=1200, start_s=0.0,
                        end_s=active, protocol="cbr")
        summary = PacketSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {"goodput_gbps": f["goodput_gbps"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": 0.0, "queue_drops": f["dropped_queue"],
               "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
               "latency_ms_p99": f["latency_ms_p99"], "timeouts": 0, "recoveries": 0,
               "unique_sent": f["created"], "delivered": f["delivered"],
               "sent_packets_total": f["created"]}
    else:
        if proto == "mpquic_rr":
            flow = TransportFlowSpec(flow_id=0, paths=[[int(e) for e in p] for p in spec["paths"]],
                                     protocol="mpquic", start_s=0.0, end_s=active, packet_bytes=1200,
                                     scheduler="round_robin", pacing=True)
        elif proto == "dtn":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="dtn", start_s=0.0, end_s=active,
                                     packet_bytes=1200, app_rate_gbps=r_scaled)
        elif proto == "quic":
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol="quic", start_s=0.0, end_s=active,
                                     packet_bytes=1200, pacing=True, pto_max_interval_s=1.0)
        else:
            flow = TransportFlowSpec(flow_id=0, paths=[path], protocol=proto, start_s=0.0, end_s=active,
                                     packet_bytes=1200, pacing=True)
        summary = TransportSliceSimulator(links, [flow], window).run()
        f = summary["flows"][0]
        row = {"goodput_gbps": f["goodput_gbps"], "delivery_ratio": f["delivery_ratio"],
               "retransmission_ratio": f["retransmission_ratio"], "queue_drops": f["queue_drops"],
               "latency_ms_p50": f["latency_ms_p50"], "latency_ms_p95": f["latency_ms_p95"],
               "latency_ms_p99": f["latency_ms_p99"],
               "timeouts": sum(p["timeouts"] for p in f["paths"]),
               "recoveries": sum(p["recoveries"] for p in f["paths"]),
               "unique_sent": f["unique_sent"], "delivered": f["delivered"],
               "sent_packets_total": f["sent_packets_total"]}
    wall = time.perf_counter() - t0
    return {"ok": True, "slice": sid, "protocol": proto, "gap_s": gap, "active_s": active,
            "window_s": window, "r_scaled_gbps": r_scaled, "outage": ([0.5, 0.5 + gap] if gap > 0 else None),
            "row": row, "wall_s": wall}


# --------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LeoSimP3/1.0"

    def log_message(self, fmt, *args):  # quieter console
        return

    def _send(self, code: int, body: str | bytes, ctype: str = "application/json; charset=utf-8") -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, WEB_FILE.read_text(encoding="utf-8"), "text/html; charset=utf-8")
            if u.path == "/api/overview":
                return self._json(200, _overview())
            if u.path == "/api/experiments":
                return self._json(200, {"ok": True, "datasets": _experiments()})
            if u.path == "/api/slice":
                sid = (parse_qs(u.query).get("id") or [""])[0]
                return self._json(200, {"ok": True, "slice": _slice_detail(sid)})
            return self._json(404, {"ok": False, "error": "not found"})
        except ValueError as e:
            return self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:  # pragma: no cover - defensive
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def do_POST(self):  # noqa: N802
        if urlparse(self.path).path != "/api/run":
            return self._json(404, {"ok": False, "error": "not found"})
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
            params = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            return self._json(200, run_custom(params))
        except ValueError as e:
            return self._json(400, {"ok": False, "error": str(e)})
        except Exception as e:  # pragma: no cover
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def main(argv=None):
    p = argparse.ArgumentParser(prog="leo-p3-webapp", description="LEO-Sim P3 本地 Web 界面")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    a = p.parse_args(argv)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"[leo-p3 web] serving on http://{a.host}:{a.port}/  (Ctrl+C 退出)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
