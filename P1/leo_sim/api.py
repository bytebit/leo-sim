"""Tiny standard-library HTTP query API for topology snapshots and contact summaries."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from urllib.parse import parse_qs, urlparse

import numpy as np

from .config import world_summary


def _json_default(o):
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _as_bool(q: dict, key: str, default: bool) -> bool:
    if key not in q:
        return default
    return str(q[key][0]).lower() in {"1", "true", "yes", "on"}


def make_handler(world):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LEO-Sim-P1/0.1"

        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False, default=_json_default).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            try:
                parsed = urlparse(self.path)
                q = parse_qs(parsed.query)
                path = parsed.path.rstrip("/") or "/"
                if path == "/health":
                    return self._send(200, {"status": "ok", "scenario_id": world.scenario.get("scenario_id"), "source": world.catalog.source})
                if path == "/meta":
                    return self._send(200, world_summary(world))
                if path == "/topology":
                    t = float(q.get("t", ["0"])[0])
                    ground = _as_bool(q, "ground", True)
                    edges = _as_bool(q, "edges", False)
                    limit = max(0, min(int(q.get("limit", ["5000"])[0]), 100000))
                    snap = world.engine.snapshot(t, include_ground=ground, include_arrays=edges)
                    out = {
                        "scenario_id": world.scenario.get("scenario_id"),
                        "t_s": snap["t_s"], "epoch_utc": snap["epoch_utc"], "n_sats": snap["n_sats"],
                        "isl_stats": snap["isl_stats"], "gs_stats": snap["gs_stats"],
                        "wall_time_ms": snap["wall_time_ms"],
                    }
                    if edges:
                        idx = np.where(snap["valid"])[0]
                        truncated = len(idx) > limit
                        idx = idx[:limit]
                        out["edges"] = [
                            {
                                "u": int(snap["edge_u"][i]), "v": int(snap["edge_v"][i]),
                                "u_name": str(snap["sat_names"][snap["edge_u"][i]]),
                                "v_name": str(snap["sat_names"][snap["edge_v"][i]]),
                                "kind": str(snap["edge_kind"][i]),
                                "range_km": float(snap["range_km"][i]),
                                "delay_ms": float(snap["delay_ms"][i]),
                                "rate_gbps": float(snap["rate_gbps"][i]),
                                "term_u": int(snap["term_u"][i]), "term_v": int(snap["term_v"][i]),
                            }
                            for i in idx
                        ]
                        out["edges_truncated"] = bool(truncated)
                        out["edge_limit"] = limit
                        out["n_active_edges"] = int(snap["isl_stats"]["n_active"])
                        if snap["ground"] is not None:
                            g = snap["ground"]
                            out["ground_links"] = [
                                {"gs_id": world.ground_stations[int(g["gs_idx"][i])].id, "sat_idx": int(g["sat_idx"][i]),
                                 "elev_deg": float(g["elev_deg"][i]), "range_km": float(g["range_km"][i]), "rate_gbps": float(g["rate_gbps"][i])}
                                for i in range(len(g["sat_idx"]))
                            ]
                    return self._send(200, out)
                if path == "/contacts":
                    duration = max(1.0, min(float(q.get("duration", [str(world.scenario.get("duration_s", 600.0))])[0]), 3600.0))
                    step = max(1.0, float(q.get("step", [str(world.scenario.get("contact_step_s", 10.0))])[0]))
                    ground = _as_bool(q, "ground", False)
                    n_rows = max(0, min(int(q.get("rows", ["20"])[0]), 5000))
                    r = world.engine.contact_intervals(duration_s=duration, step_s=step, include_ground=ground, include_isl=True)
                    return self._send(200, {
                        "scenario_id": world.scenario.get("scenario_id"), "duration_s": r["duration_s"], "step_s": r["step_s"],
                        "isl_summary": r["isl_summary"], "ground_summary": r["ground_summary"],
                        "wall_time_s": r["wall_time_s"],
                        "isl_head": r["isl"].head(n_rows).to_dict(orient="records") if n_rows else [],
                        "ground_head": r["ground"].head(n_rows).to_dict(orient="records") if (ground and n_rows) else [],
                    })
                return self._send(404, {"error": "not_found", "paths": ["/health", "/meta", "/topology", "/contacts"]})
            except Exception as exc:  # noqa: BLE001 - API boundary should return JSON errors
                return self._send(500, {"error": type(exc).__name__, "message": str(exc)})

    return Handler


def serve(world, host: str = "127.0.0.1", port: int = 8080) -> None:
    server = ThreadingHTTPServer((host, int(port)), make_handler(world))
    print(f"[leo-sim-p1] serving {world.scenario.get('scenario_id')} on http://{host}:{port}")
    print("  /health  /meta  /topology?t=0&ground=1&edges=1  /contacts?duration=600&step=10&ground=0")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
