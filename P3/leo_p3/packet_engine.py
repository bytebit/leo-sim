"""K3-alpha: deterministic packet-level slice engine with fluid background injection.

The engine is deliberately small and dependency-free (standard library only) so that it can
be paired with K2 (flow-level) background traces and used as a reference for later transport
models. It models:
  - one or more foreground CBR flows on a slice path (list of directed link ids);
  - FIFO byte queues per link with tail-drop buffer;
  - per-link residual service rate C_res(t) = max(0, C - lambda_bg(t)) from a sampled K2 background;
  - propagation delay per link; packets traverse the path hop by hop;
  - per-flow/packet latency, goodput, drop reasons and link utilisation/queue statistics.

Modelling approximations (documented, intentional for the alpha slice):
  - background traffic is fluid: it never queues on the slice links, it only reduces capacity;
  - the residual rate is sampled when a packet starts service; a background change during an
    in-flight packet takes effect at the next packet (rate-change pre-emption is P3-beta work);
  - packets are served at the full residual rate (no per-packet control overhead).

It does NOT model TCP/QUIC/MPQUIC state machines yet (P3-beta), nor AQM/ECN, nor a control plane.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import csv
import heapq
import json
import math
from pathlib import Path
import time


class Packet:
    __slots__ = ("flow_id", "seq", "size_bytes", "t_created")

    def __init__(self, flow_id: int, seq: int, size_bytes: int, t_created: float):
        self.flow_id = flow_id
        self.seq = seq
        self.size_bytes = size_bytes
        self.t_created = t_created


@dataclass
class LinkSpec:
    link_id: int
    cap_gbps: float
    prop_delay_ms: float
    buffer_bytes: int
    bg_gbps: list[float] | None = None
    bg_step_s: float = 60.0
    name: str = ""
    cap_series: list[float] | None = None      # optional per-step capacity (e.g. shared-GS allocation)
    outages: list[tuple[float, float]] | None = None   # [(t_start_s, t_end_s)] link unavailable (DTN studies)

    def _step_index(self, t_s: float, n: int) -> int:
        step = max(float(self.bg_step_s), 1e-9)
        idx = int(max(0.0, t_s) // step)
        return min(idx, n - 1)

    def bg_at(self, t_s: float) -> float:
        bg = self.bg_gbps
        if not bg:
            return 0.0
        return max(0.0, float(bg[self._step_index(t_s, len(bg))]))

    def cap_at(self, t_s: float) -> float:
        if self.cap_series:
            return max(0.0, float(self.cap_series[self._step_index(t_s, len(self.cap_series))]))
        return float(self.cap_gbps)

    def in_outage(self, t_s: float) -> bool:
        if not self.outages:
            return False
        for a, b in self.outages:
            if a <= t_s < b:
                return True
        return False

    def residual_at(self, t_s: float) -> float:
        if self.in_outage(t_s):
            return 0.0
        return max(0.0, self.cap_at(t_s) - self.bg_at(t_s))


@dataclass
class FlowSpec:
    flow_id: int
    path: list[int]              # directed link ids in slice order
    rate_gbps: float             # offered CBR rate
    packet_bytes: int = 1200
    start_s: float = 0.0
    end_s: float = 10.0
    protocol: str = "cbr"
    meta: dict = field(default_factory=dict)


class _LinkState:
    __slots__ = ("spec", "queue", "queue_bytes", "busy", "max_queue_bytes",
                 "tx_packets", "tx_bytes", "queue_drops", "busy_time", "retry_scheduled")

    def __init__(self, spec: LinkSpec):
        self.spec = spec
        self.queue: deque = deque()          # entries are (Packet, hop_index)
        self.queue_bytes = 0
        self.busy = False
        self.max_queue_bytes = 0
        self.tx_packets = 0
        self.tx_bytes = 0
        self.queue_drops = 0
        self.busy_time = 0.0
        self.retry_scheduled = False


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return float(values[0])
    xs = sorted(values)
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    frac = pos - lo
    return float(xs[lo] * (1.0 - frac) + xs[hi] * frac)


def _next_bg_boundary(spec: LinkSpec, t_s: float) -> float:
    """Time of the next change of the residual rate: background step or outage start/end."""
    cands = []
    bg = spec.bg_gbps
    if bg:
        step = max(float(spec.bg_step_s), 1e-9)
        idx = int(max(0.0, t_s) // step)
        if idx < len(bg) - 1:
            cands.append((idx + 1) * step)
    if spec.outages:
        for a, b in spec.outages:
            for x in (float(a), float(b)):
                if x > t_s + 1e-12:
                    cands.append(x)
    return min(cands) if cands else t_s + 1e-3


class PacketSliceSimulator:
    def __init__(self, links: list[LinkSpec], flows: list[FlowSpec], duration_s: float):
        self.links_spec = list(links)
        self.flows_spec = list(flows)
        self.duration_s = float(duration_s)
        if self.duration_s <= 0:
            raise ValueError("duration_s must be positive")
        self._by_id = {}
        for l in self.links_spec:
            if int(l.link_id) in self._by_id:
                raise ValueError(f"duplicate link id {l.link_id}")
            if l.cap_gbps <= 0:
                raise ValueError(f"link {l.link_id} has non-positive capacity")
            if l.cap_series is not None and (not l.cap_series or min(l.cap_series) < 0):
                raise ValueError(f"link {l.link_id} has an invalid cap_series")
            if l.buffer_bytes <= 0:
                raise ValueError(f"link {l.link_id} has non-positive buffer")
            self._by_id[int(l.link_id)] = l
        seen_flows = set()
        for f in self.flows_spec:
            if int(f.flow_id) in seen_flows:
                raise ValueError(f"duplicate flow id {f.flow_id}")
            seen_flows.add(int(f.flow_id))
            if not f.path:
                raise ValueError(f"flow {f.flow_id} has an empty path")
            missing = [eid for eid in f.path if int(eid) not in self._by_id]
            if missing:
                raise ValueError(f"flow {f.flow_id} references unknown link ids: {missing}")

    # ------------------------------------------------------------------ simulation
    def run(self) -> dict:
        t0_wall = time.perf_counter()
        dur = self.duration_s
        links = sorted(self.links_spec, key=lambda s: int(s.link_id))
        link_by_id = {int(s.link_id): _LinkState(s) for s in links}

        flow_by_id: dict[int, dict] = {}
        for f in self.flows_spec:
            flow_by_id[int(f.flow_id)] = {
                "flow_id": int(f.flow_id), "created": 0, "dropped_queue": 0, "dropped_bytes": 0,
                "delivered": 0, "delivered_bytes": 0, "latencies_ms": [],
            }
        flow_spec_by_id = {int(f.flow_id): f for f in self.flows_spec}

        events: list[tuple] = []
        seq = 0
        # Source generation events (CBR). Only packets created inside the simulation window count.
        for f in self.flows_spec:
            if f.rate_gbps <= 0 or f.packet_bytes <= 0 or f.end_s <= f.start_s:
                continue
            interval = f.packet_bytes * 8.0 / (f.rate_gbps * 1e9)
            meta = flow_by_id[int(f.flow_id)]
            k = 0
            while True:
                t = float(f.start_s) + k * interval
                if t > float(f.end_s) + 1e-12 or t > dur + 1e-12:
                    break
                pkt = Packet(int(f.flow_id), k, int(f.packet_bytes), t)
                meta["created"] += 1
                heapq.heappush(events, (t, seq, "ARRIVE", pkt, int(f.path[0]), 0))
                seq += 1
                k += 1

        def start_next(ls: _LinkState, t: float) -> None:
            """Pop from the front of the queue and start service, or schedule a retry when starved."""
            nonlocal seq
            if ls.busy or not ls.queue or ls.retry_scheduled:
                return
            pkt, hop = ls.queue[0]
            rate = ls.spec.residual_at(t)
            if rate <= 0.0:
                # Background fully occupies the link: schedule a retry at the next rate change.
                ls.retry_scheduled = True
                heapq.heappush(events, (_next_bg_boundary(ls.spec, t), seq, "RETRY", None, ls.spec.link_id, 0))
                seq += 1
                return
            ls.queue.popleft()
            ls.queue_bytes -= pkt.size_bytes
            ls.busy = True
            service_s = pkt.size_bytes * 8.0 / (rate * 1e9)
            ls.busy_time += service_s
            # The FINISH event carries the hop index on which the packet is being served.
            heapq.heappush(events, (t + service_s, seq, "FINISH", pkt, ls.spec.link_id, hop))
            seq += 1

        while events:
            t, _, kind, pkt, lid, hop = heapq.heappop(events)
            if t > dur + 1e-9:
                break
            ls = link_by_id[int(lid)]
            if kind == "ARRIVE":
                if ls.queue_bytes + pkt.size_bytes > int(ls.spec.buffer_bytes):
                    ls.queue_drops += 1
                    m = flow_by_id[pkt.flow_id]
                    m["dropped_queue"] += 1
                    m["dropped_bytes"] += pkt.size_bytes
                    continue
                ls.queue.append((pkt, hop))
                ls.queue_bytes += pkt.size_bytes
                if ls.queue_bytes > ls.max_queue_bytes:
                    ls.max_queue_bytes = ls.queue_bytes
                if not ls.busy:
                    start_next(ls, t)
            elif kind == "RETRY":
                ls.retry_scheduled = False
                start_next(ls, t)
            elif kind == "FINISH":
                ls.busy = False
                ls.tx_packets += 1
                ls.tx_bytes += pkt.size_bytes
                fs = flow_spec_by_id[int(pkt.flow_id)]
                next_hop = hop + 1
                if next_hop >= len(fs.path):
                    m = flow_by_id[pkt.flow_id]
                    m["delivered"] += 1
                    m["delivered_bytes"] += pkt.size_bytes
                    # Egress propagation on the final link is part of the end-to-end latency.
                    t_deliver = t + float(ls.spec.prop_delay_ms) / 1000.0
                    m["latencies_ms"].append((t_deliver - pkt.t_created) * 1000.0)
                else:
                    arr_t = t + float(ls.spec.prop_delay_ms) / 1000.0
                    heapq.heappush(events, (arr_t, seq, "ARRIVE", pkt, int(fs.path[next_hop]), next_hop))
                    seq += 1
                start_next(ls, t)

        # Summaries -------------------------------------------------------------------------
        flows_out = []
        for f in self.flows_spec:
            m = flow_by_id[int(f.flow_id)]
            created = int(m["created"])
            delivered = int(m["delivered"])
            dropped = int(m["dropped_queue"])
            unfinished = max(0, created - delivered - dropped)
            lat = m["latencies_ms"]
            active_s = max(1e-9, min(float(f.end_s), dur) - float(f.start_s)) if float(f.start_s) < dur else 1e-9
            goodput_gbps = float(m["delivered_bytes"] * 8.0 / active_s / 1e9)
            flows_out.append({
                "flow_id": int(f.flow_id), "protocol": f.protocol, "path_len": len(f.path),
                "offered_gbps": float(f.rate_gbps), "packet_bytes": int(f.packet_bytes),
                "created": created, "delivered": delivered, "dropped_queue": dropped,
                "unfinished_at_end": unfinished,
                "delivery_ratio": delivered / created if created else 0.0,
                "loss_ratio": (created - delivered) / created if created else 0.0,
                "queue_drop_ratio": dropped / created if created else 0.0,
                "goodput_gbps": goodput_gbps,
                "latency_ms_mean": (sum(lat) / len(lat)) if lat else 0.0,
                "latency_ms_p50": _percentile(lat, 0.50),
                "latency_ms_p95": _percentile(lat, 0.95),
                "latency_ms_p99": _percentile(lat, 0.99),
                "latency_ms_max": max(lat) if lat else 0.0,
            })

        links_out = []
        for spec in links:
            ls = link_by_id[int(spec.link_id)]
            bg = list(spec.bg_gbps) if spec.bg_gbps else [0.0]
            # Time-weighted background over the simulation window on this link's uniform grid.
            n_steps = max(1, int(math.ceil(dur / max(spec.bg_step_s, 1e-9))))
            bg_series = [spec.bg_at(min(i * spec.bg_step_s, dur)) for i in range(n_steps)]
            cap_series = [spec.cap_at(min(i * spec.bg_step_s, dur)) for i in range(n_steps)]
            bg_mean = sum(bg_series) / len(bg_series)
            cap_mean = sum(cap_series) / len(cap_series)
            residual_mean = sum(max(0.0, c - b) for c, b in zip(cap_series, bg_series)) / len(cap_series)
            util_cap = ls.tx_bytes * 8.0 / (max(cap_mean, 1e-9) * 1e9 * dur)
            links_out.append({
                "link_id": int(spec.link_id), "name": spec.name,
                "cap_gbps": float(spec.cap_gbps),
                "prop_delay_ms": float(spec.prop_delay_ms),
                "buffer_bytes": int(spec.buffer_bytes),
                "tx_packets": int(ls.tx_packets), "tx_bytes": int(ls.tx_bytes),
                "queue_drops": int(ls.queue_drops), "max_queue_bytes": int(ls.max_queue_bytes),
                "busy_fraction": float(min(1.0, ls.busy_time / dur)),
                "util_cap": float(util_cap),
                "bg_min_gbps": float(min(bg)), "bg_max_gbps": float(max(bg)),
                "bg_mean_gbps": float(bg_mean), "residual_mean_gbps": float(residual_mean),
                "cap_eff_mean_gbps": float(cap_mean), "cap_eff_min_gbps": float(min(cap_series)),
                "cap_eff_max_gbps": float(max(cap_series)),
                "residual_min_gbps": float(min(max(0.0, c - b) for c, b in zip(cap_series, bg_series))),
            })

        total_created = sum(f["created"] for f in flows_out)
        total_delivered = sum(f["delivered"] for f in flows_out)
        delivered_latency_sum = sum(f["latency_ms_mean"] * f["delivered"] for f in flows_out)
        summary = {
            "engine": "K3-alpha packet slice",
            "duration_s": float(dur),
            "n_links": len(links_out), "n_flows": len(flows_out),
            "total_created_packets": total_created,
            "total_delivered_packets": total_delivered,
            "aggregate_delivery_ratio": total_delivered / total_created if total_created else 0.0,
            "aggregate_goodput_gbps": sum(f["goodput_gbps"] for f in flows_out),
            "aggregate_latency_ms_mean": (delivered_latency_sum / total_delivered) if total_delivered else 0.0,
            "events_scheduled": int(seq),
            "wall_time_s": float(time.perf_counter() - t0_wall),
            "flows": flows_out,
            "links": links_out,
        }
        return summary


def sweep_rate(links: list[LinkSpec], flow_template: FlowSpec, rates_gbps: list[float],
               duration_s: float) -> list[dict]:
    """Run one probe flow per offered rate; returns one row per rate."""
    rows = []
    for rate in rates_gbps:
        flow = FlowSpec(
            flow_id=int(flow_template.flow_id), path=list(flow_template.path), rate_gbps=float(rate),
            packet_bytes=int(flow_template.packet_bytes), start_s=float(flow_template.start_s),
            end_s=float(flow_template.end_s), protocol=flow_template.protocol, meta=dict(flow_template.meta),
        )
        summary = PacketSliceSimulator(links, [flow], duration_s).run()
        f = summary["flows"][0]
        rows.append({
            "offered_gbps": float(rate),
            "delivery_ratio": f["delivery_ratio"],
            "loss_ratio": f["loss_ratio"],
            "queue_drop_ratio": f["queue_drop_ratio"],
            "goodput_gbps": f["goodput_gbps"],
            "latency_ms_mean": f["latency_ms_mean"],
            "latency_ms_p50": f["latency_ms_p50"],
            "latency_ms_p95": f["latency_ms_p95"],
            "latency_ms_p99": f["latency_ms_p99"],
            "wall_time_s": summary["wall_time_s"],
        })
    return rows


def save_summary(summary: dict, save_dir: str | Path, tag: str = "p3") -> None:
    out = Path(save_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{tag}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out / f"{tag}_flows.csv", "w", newline="", encoding="utf-8") as fh:
        rows = summary.get("flows", [])
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
    with open(out / f"{tag}_links.csv", "w", newline="", encoding="utf-8") as fh:
        rows = summary.get("links", [])
        if rows:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader(); w.writerows(rows)
              