"""K3-beta transport slice engine: TCP-SACK / QUIC / MPQUIC abstractions over the K3 slice.

Event-driven, standard library only.  The link model is the same as `packet_engine`: FIFO byte
queues with tail drop, per-hop propagation (including the egress hop) and a residual service rate
C_res(t) = max(0, C_eff(t) - bg(t)) driven by a K2 background trace.

Transport abstractions (slice-level, not wire-compatible):
  - data packets are MTU-sized and carry a per-flow data sequence number `seq`;
  - ACKs are small control packets that return on the reverse of the path with propagation delay
    only (no queueing, no ACK loss);
  - TCP (`tcp`): sequence-numbered stream; cumulative ACK + SACK ranges; NewReno slow start /
    congestion avoidance; 3 duplicate ACKs -> SACK fast recovery; RFC 6298 RTO + exponential
    backoff; optional delayed ACK (40 ms for a single in-order packet);
  - QUIC (`quic`): packet numbers `wire` distinct from data `seq` (retransmissions get a new wire
    number); ACK ranges over wire numbers; RFC 9002-style loss detection (packet threshold 3,
    time threshold 9/8 * max(srtt, latest_rtt), PTO timer with exponential backoff); NewReno
    congestion control (slow start, congestion avoidance, halve on a new congestion event,
    2*MSS floor);
  - MPQUIC (`mpquic`): one path controller per path (own cwnd, wire numbers, loss detection and
    recovery); flow-level `seq`; schedulers `round_robin`, `min_rtt` and `redundant` (send every
    packet on every path).
  - Congestion control (`cc`, tcp/quic/mpquic): `reno` (default; NewReno as above), `cubic`
    (RFC 8312: beta=0.7, W_cubic(t) = C (t-K)^3 + W_max, Reno-friendly region) and `bbr`
    (BBR-style rate/latency model: STARTUP -> DRAIN -> PROBE_BW 8-phase gain cycle (+ PROBE_RTT),
    windowed-max bandwidth samples, 10 s RTT-prop window, pacing rate = pacing_gain * btl_bw).
No handshake, no flow-control limits, no AQM/ECN.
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

from .packet_engine import LinkSpec, _percentile

INF = float("inf")


@dataclass
class TransportFlowSpec:
    flow_id: int
    paths: list[list[int]]           # one path for tcp/quic, 1..n paths for mpquic
    protocol: str = "tcp"            # tcp | quic | mpquic
    start_s: float = 0.0
    end_s: float = 2.0
    packet_bytes: int = 1200
    app_rate_gbps: float = 1e6       # application data rate (bulk by default)
    init_cwnd_packets: int = 10
    min_cwnd_packets: int = 2
    delayed_ack: bool = True         # TCP: ACK every second in-order packet (+ ack delay timer)
    ack_delay_s: float | None = None # None -> 0.04 s for TCP with delayed_ack, else 0
    rto_min_s: float = 0.05
    rto_max_s: float = 2.0
    timer_granularity_s: float = 0.001
    max_ack_delay_s: float = 0.025
    scheduler: str = "round_robin"   # round_robin | min_rtt | redundant (mpquic)
    pacing: bool = False             # token-bucket pacing of new data (not retransmissions)
    pacing_gain_ss: float = 2.0      # pacing rate = gain * cwnd / srtt in slow start
    pacing_gain_ca: float = 1.25     # ... and in congestion avoidance
    pacing_burst_packets: int = 10   # token bucket burst size
    pto_max_interval_s: float | None = None   # optional cap on the exponentially backed-off PTO
    cc: str = "reno"                 # congestion control: reno | cubic | bbr (tcp/quic/mpquic)
    hystart: bool = False            # delay-based slow-start exit (Reno/CUBIC); off by default
    hystart_ack_train: bool = False  # HyStart ACK-train detector (only with hystart=True)
    meta: dict = field(default_factory=dict)


class TPacket:
    __slots__ = ("flow_id", "seq", "wire", "size_bytes", "t_created", "path_id", "retrans")

    def __init__(self, flow_id: int, seq: int, wire: int, size_bytes: int, t_created: float,
                 path_id: int, retrans: bool):
        self.flow_id = flow_id
        self.seq = seq
        self.wire = wire
        self.size_bytes = size_bytes
        self.t_created = t_created
        self.path_id = path_id
        self.retrans = retrans


class _Rec:
    __slots__ = ("seq", "t_sent", "size", "retrans", "deliv", "pending")

    def __init__(self, seq: int, t_sent: float, size: int, retrans: bool, deliv: int = 0):
        self.seq = seq
        self.t_sent = t_sent
        self.size = size
        self.retrans = retrans
        self.deliv = deliv           # flow-level acked bytes when this copy was sent (BBR rate sample)
        self.pending = False         # lost, waiting for a BBR pacing token to be retransmitted


class _LinkState:
    __slots__ = ("spec", "queue", "queue_bytes", "busy", "max_queue_bytes",
                 "tx_packets", "tx_bytes", "queue_drops", "busy_time", "retry_scheduled",
                 "first_drop_t", "last_drop_t")

    def __init__(self, spec: LinkSpec):
        self.spec = spec
        self.queue: deque = deque()
        self.queue_bytes = 0
        self.busy = False
        self.max_queue_bytes = 0
        self.tx_packets = 0
        self.tx_bytes = 0
        self.queue_drops = 0
        self.busy_time = 0.0
        self.retry_scheduled = False
        self.first_drop_t: float | None = None    # time of the first / last queue drop
        self.last_drop_t: float | None = None


def _step_index(spec: LinkSpec, t_s: float, n: int) -> int:
    step = max(float(spec.bg_step_s), 1e-9)
    return min(int(max(0.0, t_s) // step), n - 1)


def _next_bg_boundary(spec: LinkSpec, t_s: float) -> float:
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


def _in_outage(spec: LinkSpec, t_s: float) -> bool:
    if not spec.outages:
        return False
    for a, b in spec.outages:
        if a <= t_s < b:
            return True
    return False


def _ranges(seqs) -> tuple:
    """Coalesce a set of integers into sorted inclusive (lo, hi) ranges."""
    if not seqs:
        return ()
    xs = sorted(seqs)
    out = []
    lo = hi = xs[0]
    for x in xs[1:]:
        if x == hi + 1:
            hi = x
        else:
            out.append((lo, hi))
            lo = hi = x
    out.append((lo, hi))
    return tuple(out)


def _in_ranges(x: int, ranges: tuple) -> bool:
    for lo, hi in ranges:
        if x < lo:
            return False
        if x <= hi:
            return True
    return False


CUBIC_C = 0.4                 # RFC 8312 scaling constant (packets / s^3)
CUBIC_BETA = 0.7              # multiplicative decrease of CUBIC
BBR_HIGH_GAIN = 2.89          # STARTUP / DRAIN pacing and cwnd gain (v1)
BBR_MIN_CWND_PACKETS = 4      # PROBE_RTT cwnd
BBR_PROBE_BW_GAINS = (1.25, 0.75, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0)
BBR_RT_PROP_WINDOW_S = 10.0   # RTprop is the min RTT over the last 10 s
BBR_PROBE_RTT_S = 0.2


def _cubic_congestion_event(path, now: float, mss: int, cwnd_ref: float | None = None) -> None:
    """CUBIC congestion event (RFC 8312): W_max update (fast convergence), K, epoch, beta decrease.

    `cwnd_ref` overrides the cwnd used for the W_max/ssthresh computation (an RTO must use the
    flight size, since a previous timeout may already have shrunk cwnd to 1 MSS).
    """
    cwnd = path.cwnd if cwnd_ref is None else float(cwnd_ref)
    if cwnd < path.cubic_wmax:
        path.cubic_wmax = cwnd * (1.0 + CUBIC_BETA) / 2.0
    else:
        path.cubic_wmax = cwnd
    w_pkts = max(path.cubic_wmax / mss, 1e-9)
    path.cubic_k = (w_pkts * (1.0 - CUBIC_BETA) / CUBIC_C) ** (1.0 / 3.0)
    path.cubic_epoch = now
    path.ssthresh = max(cwnd * CUBIC_BETA, 2.0 * mss)
    path.cwnd = path.ssthresh


def _cubic_growth(path, acked: float, now: float, mss: int) -> None:
    if path.cwnd < path.ssthresh:              # slow start: same as Reno
        path.cwnd += acked
        return
    t = (now - path.cubic_epoch) + path.srtt
    w_target = path.cubic_wmax + CUBIC_C * ((t - path.cubic_k) ** 3) * mss
    if w_target > path.cwnd:
        path.cwnd += (w_target - path.cwnd) * acked / max(path.cwnd, 1.0)
    else:                                      # TCP-friendly region: +1 MSS per RTT
        path.cwnd += mss * acked / max(path.cwnd, 1.0)


def _bbr_set_gains(path) -> None:
    if path.bbr_mode == "STARTUP":
        path.bbr_pacing_gain, path.bbr_cwnd_gain = BBR_HIGH_GAIN, BBR_HIGH_GAIN
    elif path.bbr_mode == "DRAIN":
        path.bbr_pacing_gain, path.bbr_cwnd_gain = 1.0 / BBR_HIGH_GAIN, BBR_HIGH_GAIN
    elif path.bbr_mode == "PROBE_BW":
        path.bbr_pacing_gain = BBR_PROBE_BW_GAINS[path.bbr_cycle_idx]
        path.bbr_cwnd_gain = 2.0
    else:                                      # PROBE_RTT
        path.bbr_pacing_gain, path.bbr_cwnd_gain = 1.0, 1.0


def _bbr_rtt_sample(path, rtt_s: float, now: float) -> None:
    win = path.bbr_rtt_window
    win.append((now, rtt_s))
    while win and now - win[0][0] > BBR_RT_PROP_WINDOW_S:
        win.popleft()
    rtprop = min(r for _, r in win)
    if path.bbr_rtprop is None or rtprop < path.bbr_rtprop - 1e-9:
        path.bbr_rtprop = rtprop
        path.bbr_rtprop_time = now


def _bbr_bandwidth_sample(path, fs, rec, now: float) -> None:
    """Per-ACK delivery-rate sample: bytes delivered since this packet was sent / its RTT."""
    if rec.retrans:
        return
    dt = now - rec.t_sent
    if dt <= 0.0:
        return
    delivered = fs.delivered_bytes - rec.deliv
    if delivered <= 0:
        return
    rate = delivered / dt
    if rate > path.bbr_bw_round_max:
        path.bbr_bw_round_max = rate
    if rate > path.bbr_btl_bw:
        path.bbr_btl_bw = rate


def _bbr_round_tick(path) -> None:
    win = path.bbr_bw_window
    win.append(path.bbr_bw_round_max)
    path.bbr_bw_round_max = 0.0
    if win:
        path.bbr_btl_bw = max(win)
    if path.bbr_mode == "STARTUP":
        if path.bbr_btl_bw >= path.bbr_full_bw * 1.25:
            path.bbr_full_bw = path.bbr_btl_bw
            path.bbr_full_bw_cnt = 0
        else:
            path.bbr_full_bw_cnt += 1
            if path.bbr_full_bw_cnt >= 3:      # bandwidth plateau for 3 rounds -> DRAIN
                path.bbr_mode = "DRAIN"
                _bbr_set_gains(path)


def _bbr_advance(path, now: float) -> None:
    """BBR state machine: round tick (~one SRTT), DRAIN -> PROBE_BW cycle, PROBE_RTT."""
    if path.bbr_round_time == 0.0:
        path.bbr_round_time = now
    if now - path.bbr_round_time >= max(path.srtt, 1e-3):
        path.bbr_round_time = now
        _bbr_round_tick(path)
    rtprop = path.bbr_rtprop if path.bbr_rtprop else max(path.srtt, 1e-3)
    bdp = path.bbr_btl_bw * rtprop
    if path.bbr_mode == "DRAIN":
        if path.in_flight_bytes <= bdp + 1e-9:
            path.bbr_mode = "PROBE_BW"
            path.bbr_cycle_idx = 0
            path.bbr_cycle_time = now
            _bbr_set_gains(path)
    elif path.bbr_mode == "PROBE_BW":
        if now - path.bbr_cycle_time >= rtprop:
            path.bbr_cycle_idx = (path.bbr_cycle_idx + 1) % len(BBR_PROBE_BW_GAINS)
            path.bbr_cycle_time = now
            _bbr_set_gains(path)
    if (path.bbr_mode != "PROBE_RTT" and path.bbr_rtprop is not None
            and now - path.bbr_rtprop_time > BBR_RT_PROP_WINDOW_S):
        path.bbr_mode = "PROBE_RTT"
        path.bbr_probe_rtt_end = now + BBR_PROBE_RTT_S
        _bbr_set_gains(path)
    if path.bbr_mode == "PROBE_RTT" and now >= path.bbr_probe_rtt_end:
        path.bbr_mode = "PROBE_BW"
        path.bbr_cycle_idx = 2
        path.bbr_cycle_time = now
        _bbr_set_gains(path)


def _bbr_on_ack(path, acked: float, now: float, mss: int) -> None:
    rtprop = path.bbr_rtprop if path.bbr_rtprop else max(path.srtt, 1e-3)
    if path.bbr_btl_bw <= 0.0:                 # no rate sample yet: slow-start-like growth
        path.cwnd += acked
        return
    bdp = path.bbr_btl_bw * rtprop
    target = max(path.bbr_cwnd_gain * bdp, BBR_MIN_CWND_PACKETS * mss)
    if path.bbr_mode == "PROBE_RTT":
        target = BBR_MIN_CWND_PACKETS * mss
    if now < path.bbr_recovery_until:          # packet conservation for one SRTT after a loss
        if path.cwnd > target:
            path.cwnd = target
        return
    if path.cwnd < target:
        path.cwnd = min(path.cwnd + acked, target)
    else:
        path.cwnd = target


def _bbr_pacing_rate(path) -> float:
    if path.bbr_btl_bw > 0.0:
        return max(path.bbr_pacing_gain * path.bbr_btl_bw, 1.0)
    return path.bbr_pacing_gain * path.cwnd / max(path.srtt, 1e-3)


HYSTART_MIN_CWND_PACKETS = 16     # HyStart only after cwnd has grown past this
HYSTART_DELAY_MIN_S = 0.0015      # absolute RTT-increase threshold (1.5 ms)
HYSTART_DELAY_FRAC = 0.03125      # relative threshold: 1/32 of the base RTT
HYSTART_WINDOW_FRAC = 0.25        # delay-increase window: 1/4 of SRTT
HYSTART_ACK_DELTA_S = 0.002       # ACKs closer than this belong to the same ACK train (Linux: 2 ms)


def _hystart_rtt_sample(path, rtt_s: float, now: float, mss: int) -> None:
    """HyStart-style delay-based slow-start exit (Reno/CUBIC).

    A sliding window of the last SRTT seconds tracks the minimum RTT sample (Linux uses the
    per-round minimum `curr_rtt`; a sliding window reacts without the round-boundary lag that
    would let a fast slow start overshoot the buffer first).  If the window minimum rises above
    the base RTT by more than max(1.5 ms, base/32) while cwnd >= 16 MSS and we are still in slow
    start, exit slow start as a loss would but without any loss: ssthresh = cwnd/2,
    cwnd = ssthresh.  For CUBIC the W_max/K epoch is initialised so the cubic curve climbs back
    to W_max.
    """
    if path.hs_done:
        return
    if path.hs_base_rtt is None or rtt_s < path.hs_base_rtt:
        path.hs_base_rtt = rtt_s
    win = path.hs_rtt_window
    win.append((now, rtt_s))
    horizon = now - max(path.srtt * HYSTART_WINDOW_FRAC, 1e-3)
    while win and win[0][0] < horizon:
        win.popleft()
    if path.cwnd < path.ssthresh and path.cwnd >= HYSTART_MIN_CWND_PACKETS * mss:
        rmin = min(r for _, r in win)
        thresh = max(HYSTART_DELAY_MIN_S, HYSTART_DELAY_FRAC * path.hs_base_rtt)
        if rmin > path.hs_base_rtt + thresh:
            _hystart_exit(path, now, mss)


def _hystart_exit(path, now: float, mss: int) -> None:
    """Enter congestion avoidance at the current cwnd (no loss, no retransmission)."""
    cwnd_before = path.cwnd
    path.ssthresh = cwnd_before
    if path.cc == "cubic":
        path.cubic_wmax = cwnd_before
        path.cubic_k = 0.0
        path.cubic_epoch = now
    path.hs_done = True


def _hystart_ack_train(path, now: float, mss: int) -> None:
    """HyStart ACK-train detector (Linux: `now - last_ack <= 2 ms` sustained for > base RTT/16).

    Back-to-back ACKs mean a full queue is building; exit slow start once the train has lasted
    longer than base_rtt / 16.  The train restarts whenever an ACK gap exceeds 2 ms.
    """
    if path.hs_done:
        return
    if (path.cwnd >= path.ssthresh or path.cwnd < HYSTART_MIN_CWND_PACKETS * mss
            or path.hs_base_rtt is None):
        path.hs_last_ack = now
        path.hs_round_start = now
        return
    if path.hs_last_ack is not None and now - path.hs_last_ack <= HYSTART_ACK_DELTA_S:
        if now - path.hs_round_start > path.hs_base_rtt / 16.0:
            _hystart_exit(path, now, mss)
            return
    else:
        path.hs_round_start = now
    path.hs_last_ack = now


class _PathCtl:
    __slots__ = ("path_id", "edges", "prop_s", "rev_s", "cwnd", "ssthresh", "in_flight", "in_flight_bytes",
                 "srtt", "rttvar", "rtt_min", "latest_rtt", "has_sample", "rto", "dupacks", "in_recovery",
                 "recover_seq", "last_cum", "recovery_start", "pto_count", "largest_acked", "next_wire",
                 "highest_sent", "retransmitted", "timer_token", "sent", "retrans", "loss", "timeouts",
                 "recoveries", "cwnd_sum", "cwnd_n", "max_cwnd", "wire_mode", "last_cum_wire", "flight_order",
                 "tokens_bytes", "pacing_last_t", "rto_recover_to", "rto_next", "rtt_samples",
                 "cc", "cubic_wmax", "cubic_k", "cubic_epoch",
                 "bbr_mode", "bbr_btl_bw", "bbr_bw_round_max", "bbr_bw_window", "bbr_round_time",
                 "bbr_full_bw", "bbr_full_bw_cnt", "bbr_cycle_idx", "bbr_cycle_time", "bbr_probe_rtt_end",
                 "bbr_pacing_gain", "bbr_cwnd_gain", "bbr_rtprop", "bbr_rtt_window", "bbr_rtprop_time",
                 "bbr_recovery_until", "retx_pending", "ready_at",
                 "hs_done", "hs_base_rtt", "hs_rtt_window", "hs_last_ack", "hs_round_start")

    def __init__(self, path_id: int, edges: list[int], prop_s: float, rev_s: float, mss: int, spec: TransportFlowSpec):
        self.path_id = path_id
        self.edges = list(edges)
        self.prop_s = float(prop_s)
        self.rev_s = float(rev_s)
        self.cwnd = INF if spec.protocol == "dtn" else float(spec.init_cwnd_packets * mss)
        self.ssthresh = INF
        self.in_flight: dict[int, _Rec] = {}
        self.in_flight_bytes = 0.0
        rtt0 = max(self.prop_s + self.rev_s, 1e-4)
        self.srtt = rtt0
        self.rttvar = rtt0 / 2.0
        self.rtt_min = rtt0
        self.latest_rtt = rtt0
        self.has_sample = False
        self.rtt_samples: list[float] = []   # per-ACK RTT samples in ms (for ISTN tail-RTT metrics)
        self.rto = min(max(self.srtt + max(spec.timer_granularity_s, 4.0 * self.rttvar), spec.rto_min_s), spec.rto_max_s)
        self.dupacks = 0
        self.in_recovery = False
        self.recover_seq = -1
        self.last_cum = -1
        self.recovery_start = -INF
        self.pto_count = 0
        self.largest_acked = -1
        self.next_wire = 0
        self.last_cum_wire = -1
        self.flight_order: deque = deque()   # in-flight keys in send/wire order (lazy deletion)
        self.tokens_bytes = float(spec.pacing_burst_packets * mss)
        self.pacing_last_t = 0.0
        self.rto_recover_to = -1      # TCP: after an RTO, retransmit seqs up to this sequence
        self.rto_next = 0
        self.highest_sent = -1
        self.retransmitted: set[int] = set()
        self.timer_token = -1
        self.wire_mode = spec.protocol in ("quic", "mpquic")
        self.sent = 0
        self.retrans = 0
        self.loss = 0
        self.timeouts = 0
        self.recoveries = 0
        self.cwnd_sum = 0.0
        self.cwnd_n = 0
        self.max_cwnd = self.cwnd
        # congestion-control state
        self.cc = spec.cc
        self.cubic_wmax = 0.0          # bytes; W_max of the last congestion event
        self.cubic_k = 0.0             # seconds; time for W_cubic to climb back to W_max
        self.cubic_epoch = 0.0
        self.bbr_mode = "STARTUP"
        self.bbr_btl_bw = 0.0          # bytes/s; windowed max of delivery-rate samples
        self.bbr_bw_round_max = 0.0
        self.bbr_bw_window: deque = deque(maxlen=10)
        self.bbr_round_time = 0.0
        self.bbr_full_bw = 0.0
        self.bbr_full_bw_cnt = 0
        self.bbr_cycle_idx = 0
        self.bbr_cycle_time = 0.0
        self.bbr_probe_rtt_end = -1.0
        self.bbr_pacing_gain = BBR_HIGH_GAIN
        self.bbr_cwnd_gain = BBR_HIGH_GAIN
        self.bbr_rtprop = None
        self.bbr_rtt_window: deque = deque()
        self.bbr_rtprop_time = 0.0
        self.bbr_recovery_until = 0.0   # packet-conservation window after a loss event
        self.retx_pending: deque = deque()   # BBR: lost data seqs queued for paced retransmission
        self.ready_at: float | None = None   # earliest pending SEND_READY pushed by pacing (dedupe)
        self.hs_done = False            # HyStart: slow start already exited on delay/ack-train
        self.hs_base_rtt: float | None = None
        self.hs_rtt_window: deque = deque()   # (time, rtt) samples of the last SRTT
        self.hs_last_ack: float | None = None # ACK-train detector state
        self.hs_round_start = 0.0


class _FlowState:
    __slots__ = ("spec", "flow_id", "packet_bytes", "app_bps", "paths", "path_edges", "wire_mode",
                 "next_seq", "unique_sent", "first_tx", "delivered", "latencies", "total_transmissions",
                 "retransmissions", "queue_drops", "rcv_nxt", "received", "in_order_count", "ack_pending",
                 "pending_ack_path", "ack_token", "wire_seen", "wire_rcv_next", "rr_pointer",
                 "delivered_bytes")

    def __init__(self, spec: TransportFlowSpec, path_edges: list[list[int]], path_ctls: list[_PathCtl]):
        self.spec = spec
        self.flow_id = int(spec.flow_id)
        self.packet_bytes = int(spec.packet_bytes)
        self.app_bps = float(spec.app_rate_gbps) * 1e9
        self.paths = path_ctls
        self.path_edges = path_edges
        self.wire_mode = spec.protocol in ("quic", "mpquic")
        self.next_seq = 0
        self.unique_sent: set[int] = set()
        self.first_tx: dict[int, float] = {}
        self.delivered: dict[int, tuple[float, int]] = {}
        self.latencies: list[float] = []
        self.total_transmissions = 0
        self.retransmissions = 0
        self.queue_drops = 0
        # TCP receiver state
        self.rcv_nxt = 0
        self.received: set[int] = set()
        self.in_order_count = 0
        self.ack_pending = False
        self.pending_ack_path = 0
        self.ack_token = 0
        self.delivered_bytes = 0        # cumulative newly-ACKed bytes (BBR delivery-rate samples)
        # wire-mode receiver state (per path)
        self.wire_seen: list[set[int]] = [set() for _ in path_edges]
        self.wire_rcv_next: list[int] = [0 for _ in path_edges]
        self.rr_pointer = 0


class TransportSliceSimulator:
    def __init__(self, links: list[LinkSpec], flows: list[TransportFlowSpec], duration_s: float):
        self.links_spec = list(links)
        self.flows_spec = list(flows)
        self.duration_s = float(duration_s)
        if self.duration_s <= 0:
            raise ValueError("duration_s must be positive")
        self._by_id: dict[int, LinkSpec] = {}
        for l in self.links_spec:
            if int(l.link_id) in self._by_id:
                raise ValueError(f"duplicate link id {l.link_id}")
            if l.cap_gbps <= 0 or l.buffer_bytes <= 0:
                raise ValueError(f"link {l.link_id} has non-positive capacity or buffer")
            if l.cap_series is not None and (not l.cap_series or min(l.cap_series) < 0):
                raise ValueError(f"link {l.link_id} has an invalid cap_series")
            self._by_id[int(l.link_id)] = l
        seen = set()
        for f in self.flows_spec:
            if int(f.flow_id) in seen:
                raise ValueError(f"duplicate flow id {f.flow_id}")
            seen.add(int(f.flow_id))
            if f.protocol not in ("tcp", "quic", "mpquic", "dtn"):
                raise ValueError(f"unknown transport protocol {f.protocol!r}")
            if f.cc not in ("reno", "cubic", "bbr"):
                raise ValueError(f"unknown congestion control {f.cc!r}")
            if f.protocol == "dtn" and f.cc != "reno":
                raise ValueError("dtn has no congestion control; cc must be 'reno'")
            if not f.paths:
                raise ValueError(f"flow {f.flow_id} has no path")
            if f.protocol in ("tcp", "quic", "dtn") and len(f.paths) != 1:
                raise ValueError(f"flow {f.flow_id}: {f.protocol} expects exactly one path")
            for p in f.paths:
                if not p:
                    raise ValueError(f"flow {f.flow_id} has an empty path")
                missing = [e for e in p if int(e) not in self._by_id]
                if missing:
                    raise ValueError(f"flow {f.flow_id} references unknown link ids {missing}")

    # ------------------------------------------------------------------ helpers
    def _path_delays(self, edges: list[int]) -> tuple[float, float]:
        prop_ms = sum(float(self._by_id[int(e)].prop_delay_ms) for e in edges)
        return prop_ms / 1000.0, prop_ms / 1000.0

    def run(self) -> dict:
        t0_wall = time.perf_counter()
        dur = self.duration_s
        links = sorted(self.links_spec, key=lambda s: int(s.link_id))
        link_by_id = {int(s.link_id): _LinkState(s) for s in links}
        events: list[tuple] = []
        seq = 0
        tok_counter = 0

        # flow states
        flow_by_id: dict[int, _FlowState] = {}
        for f in self.flows_spec:
            path_edges = [[int(e) for e in p] for p in f.paths]
            ctls = []
            for pid, edges in enumerate(path_edges):
                prop_s, rev_s = self._path_delays(edges)
                ctls.append(_PathCtl(pid, edges, prop_s, rev_s, int(f.packet_bytes), f))
            flow_by_id[int(f.flow_id)] = _FlowState(f, path_edges, ctls)

        def push(t: float, kind: str, payload, lid=None) -> None:
            nonlocal seq
            heapq.heappush(events, (t, seq, kind, payload, lid))
            seq += 1

        def residual_at(spec: LinkSpec, t: float) -> float:
            if _in_outage(spec, t):
                return 0.0
            cap = float(spec.cap_at(t)) if hasattr(spec, "cap_at") else float(spec.cap_gbps)
            bg = 0.0
            if spec.bg_gbps:
                bg = max(0.0, float(spec.bg_gbps[_step_index(spec, t, len(spec.bg_gbps))]))
            return max(0.0, cap - bg)

        # ---- link queue service (same discipline as packet_engine) -----------------
        def start_next(ls: _LinkState, t: float) -> None:
            if ls.busy or not ls.queue or ls.retry_scheduled:
                return
            pkt, hop = ls.queue[0]
            rate = residual_at(ls.spec, t)
            if rate <= 0.0:
                ls.retry_scheduled = True
                push(_next_bg_boundary(ls.spec, t), "RETRY", None, ls.spec.link_id)
                return
            ls.queue.popleft()
            ls.queue_bytes -= pkt.size_bytes
            ls.busy = True
            service_s = pkt.size_bytes * 8.0 / (rate * 1e9)
            ls.busy_time += service_s
            push(t + service_s, "FINISH", (pkt, hop), ls.spec.link_id)

        # ---- timers -----------------------------------------------------------------
        def arm_timer(fs: _FlowState, path: _PathCtl, now: float, reset: bool = False) -> None:
            nonlocal tok_counter
            if fs.spec.protocol == "dtn":
                return
            if not path.in_flight:
                path.timer_token = -1
                return
            if path.timer_token != -1 and not reset:
                return
            tok_counter += 1
            tok = tok_counter
            path.timer_token = tok
            spec = fs.spec
            if fs.wire_mode:
                pto = (path.srtt + max(4.0 * path.rttvar, spec.timer_granularity_s) + spec.max_ack_delay_s) * (2.0 ** path.pto_count)
                if spec.pto_max_interval_s is not None:
                    pto = min(pto, float(spec.pto_max_interval_s))
                deadline = now + max(pto, spec.timer_granularity_s)
                push(deadline, "TIMER", (fs.flow_id, path.path_id, "PTO", tok))
            else:
                deadline = now + max(path.rto, spec.timer_granularity_s)
                push(deadline, "TIMER", (fs.flow_id, path.path_id, "RTO", tok))

        # ---- sending ----------------------------------------------------------------
        def send_packet(fs: _FlowState, path: _PathCtl, now: float, seq_no: int, retrans: bool) -> None:
            nonlocal tok_counter
            mss = fs.packet_bytes
            if fs.wire_mode:
                wire = path.next_wire
                path.next_wire += 1
            else:
                wire = seq_no
            pkt = TPacket(fs.flow_id, seq_no, wire, mss, now, path.path_id, retrans)
            push(now, "ARRIVE", (pkt, 0), int(fs.path_edges[path.path_id][0]))
            if retrans:
                path.retrans += 1
                fs.retransmissions += 1
            else:
                path.sent += 1
                if math.isfinite(path.cwnd):
                    path.cwnd_sum += path.cwnd
                    path.cwnd_n += 1
                    if path.cwnd > path.max_cwnd:
                        path.max_cwnd = path.cwnd
                fs.unique_sent.add(seq_no)
                if seq_no not in fs.first_tx:
                    fs.first_tx[seq_no] = now
            fs.total_transmissions += 1
            if fs.wire_mode:
                path.in_flight[wire] = _Rec(seq_no, now, mss, retrans, fs.delivered_bytes)
                path.flight_order.append(wire)
            else:
                rec = path.in_flight.get(seq_no)
                if rec is None:
                    path.in_flight[seq_no] = _Rec(seq_no, now, mss, retrans, fs.delivered_bytes)
                    path.in_flight_bytes += mss
                    path.flight_order.append(seq_no)
                else:
                    rec.t_sent = now
                    rec.retrans = True
                    rec.deliv = fs.delivered_bytes
                    rec.pending = False
            if fs.wire_mode:
                path.in_flight_bytes += mss
            if seq_no > path.highest_sent:
                path.highest_sent = seq_no
            arm_timer(fs, path, now, reset=False)

        def budget_ok(fs: _FlowState, seq_no: int, now: float) -> bool:
            spec = fs.spec
            if now < spec.start_s:
                return False
            budget = fs.app_bps / 8.0 * (min(now, spec.end_s) - spec.start_s)
            return seq_no * fs.packet_bytes <= budget + 1e-9

        def ready_time(fs: _FlowState, seq_no: int) -> float:
            return fs.spec.start_s + seq_no * fs.packet_bytes * 8.0 / fs.app_bps

        def schedule_ready(fs: _FlowState, seq_no: int, now: float) -> None:
            t_ready = ready_time(fs, seq_no)
            if t_ready <= fs.spec.end_s + 1e-12:
                push(max(t_ready, now + 1e-12, fs.spec.start_s), "SEND_READY", (fs.flow_id,))

        def refill_tokens(fs: _FlowState, p: _PathCtl, now: float) -> float:
            """Refill the pacing token bucket of one path; returns the current pacing rate in bytes/s."""
            spec = fs.spec
            if p.cc == "bbr":
                rate = _bbr_pacing_rate(p)       # pacing_gain * bottleneck-bandwidth estimate
            else:
                gain = spec.pacing_gain_ss if p.cwnd < p.ssthresh else spec.pacing_gain_ca
                rate = gain * p.cwnd / max(p.srtt, 1e-3)
            dt = max(0.0, now - p.pacing_last_t)
            burst = float(spec.pacing_burst_packets * fs.packet_bytes)
            p.tokens_bytes = min(burst, p.tokens_bytes + rate * dt)
            p.pacing_last_t = now
            return rate

        def path_cwnd_open(p: _PathCtl, mss: int) -> bool:
            return p.in_flight_bytes + mss <= p.cwnd + 1e-9

        def path_can_send(fs: _FlowState, p: _PathCtl, mss: int) -> bool:
            if not path_cwnd_open(p, mss):
                return False
            if fs.spec.pacing and p.tokens_bytes < mss - 1e-9:
                return False
            return True

        def pacing_wait(fs: _FlowState, path_list: list[_PathCtl], rates: dict[int, float], mss: int) -> float | None:
            """Earliest time until a cwnd-open path has a full token bucket (None if none is cwnd-open)."""
            waits = []
            for p in path_list:
                if p.in_flight_bytes + mss <= p.cwnd + 1e-9 and p.tokens_bytes < mss - 1e-9:
                    waits.append((mss - p.tokens_bytes) / max(rates.get(p.path_id, 1e-9), 1e-9))
            return min(waits) if waits else None

        def arm_ready(fs: _FlowState, p: _PathCtl, when: float) -> None:
            """Schedule a path's paced SEND_READY; at most one pending wake-up per path."""
            if p.ready_at is None or when < p.ready_at - 1e-12:
                p.ready_at = when
                push(when, "SEND_READY", (fs.flow_id,))

        def pick_path(fs: _FlowState, now: float, mss: int) -> _PathCtl | None:
            n = len(fs.paths)
            sch = fs.spec.scheduler
            if sch == "min_rtt":
                # prefer the lowest-SRTT path whenever its congestion window has room; the alternate
                # path is used only when the preferred path is cwnd-limited (pacing tokens do not
                # count as unavailability here: the sender waits for the preferred path instead)
                best = None
                for p in fs.paths:
                    if path_cwnd_open(p, mss):
                        if best is None or p.srtt < best.srtt - 1e-12:
                            best = p
                return best
            # round_robin (default)
            for k in range(n):
                pid = (fs.rr_pointer + k) % n
                p = fs.paths[pid]
                if path_can_send(fs, p, mss):
                    fs.rr_pointer = (pid + 1) % n
                    return p
            return None

        def try_send_all(fid: int, now: float) -> None:
            fs = flow_by_id[fid]
            spec = fs.spec
            mss = fs.packet_bytes
            pacing = bool(spec.pacing)
            if now + 1e-12 < spec.start_s:
                push(spec.start_s, "SEND_READY", (fid,))
                return
            proto = spec.protocol
            if proto == "tcp" and fs.paths[0].rto_recover_to >= 0:
                # after an RTO the scoreboard was cleared: retransmit unacknowledged data in order,
                # within the slow-start window, before any new data is sent (RFC 6675 RTO behaviour).
                # This also runs after end_s: retransmissions must continue after new data stops.
                path = fs.paths[0]
                while path.in_flight_bytes + mss <= path.cwnd + 1e-9 and path.rto_next <= path.rto_recover_to:
                    if path.rto_next <= path.last_cum or path.rto_next in path.in_flight:
                        path.rto_next += 1
                        continue
                    send_packet(fs, path, now, path.rto_next, True)
                    path.rto_next += 1
                if path.rto_next <= path.rto_recover_to:
                    return
                path.rto_recover_to = -1
            if proto in ("tcp", "quic") and fs.paths[0].cc == "bbr" and fs.paths[0].retx_pending:
                # BBR paces retransmissions through the same token bucket as new data (Linux TCP
                # paces every segment); they are sent before any new data, also after end_s.
                path = fs.paths[0]
                rate = refill_tokens(fs, path, now) if pacing else 0.0
                while path.retx_pending and path.in_flight_bytes + mss <= path.cwnd + 1e-9:
                    if pacing and path.tokens_bytes < mss - 1e-9:
                        wait = (mss - path.tokens_bytes) / max(rate, 1e-9)
                        arm_ready(fs, path, now + max(wait, 1e-9))
                        return
                    if pacing:
                        path.tokens_bytes -= mss
                    send_packet(fs, path, now, path.retx_pending.popleft(), True)
                if path.retx_pending:
                    return          # cwnd full of pending retransmissions: no new data before them
            if now >= spec.end_s:
                return
            if proto == "dtn":
                # store-and-forward bundles: no congestion window, no ACKs, no pacing; bundles queue
                # in the per-link custody buffer during outages and move on when the link resumes
                path = fs.paths[0]
                while True:
                    s = fs.next_seq
                    if not budget_ok(fs, s, now):
                        schedule_ready(fs, s, now)
                        break
                    send_packet(fs, path, now, s, False)
                    fs.next_seq += 1
                return
            if proto in ("tcp", "quic"):
                path = fs.paths[0]
                rate = refill_tokens(fs, path, now) if pacing else 0.0
                while path.in_flight_bytes + mss <= path.cwnd + 1e-9:
                    s = fs.next_seq
                    if not budget_ok(fs, s, now):
                        schedule_ready(fs, s, now)
                        break
                    if pacing:
                        if path.tokens_bytes < mss - 1e-9:
                            wait = (mss - path.tokens_bytes) / max(rate, 1e-9)
                            arm_ready(fs, path, now + max(wait, 1e-9))
                            break
                        path.tokens_bytes -= mss
                    send_packet(fs, path, now, s, False)
                    fs.next_seq += 1
            elif proto == "mpquic":
                rates = {p.path_id: refill_tokens(fs, p, now) if pacing else 0.0 for p in fs.paths}
                if spec.scheduler == "redundant":
                    while True:
                        if any(p.in_flight_bytes + mss > p.cwnd + 1e-9 for p in fs.paths):
                            break
                        s = fs.next_seq
                        if not budget_ok(fs, s, now):
                            schedule_ready(fs, s, now)
                            break
                        if pacing and any(p.tokens_bytes < mss - 1e-9 for p in fs.paths):
                            w = pacing_wait(fs, fs.paths, rates, mss)
                            if w is not None:
                                push(now + max(w, 1e-9), "SEND_READY", (fid,))
                            break
                        for p in fs.paths:
                            if pacing:
                                p.tokens_bytes -= mss
                            send_packet(fs, p, now, s, False)
                        fs.next_seq += 1
                else:
                    while True:
                        s = fs.next_seq
                        if not budget_ok(fs, s, now):
                            schedule_ready(fs, s, now)
                            break
                        p = pick_path(fs, now, mss)
                        if p is None:
                            if pacing:
                                w = pacing_wait(fs, fs.paths, rates, mss)
                                if w is not None:
                                    push(now + max(w, 1e-9), "SEND_READY", (fid,))
                            break
                        if pacing:
                            if p.tokens_bytes < mss - 1e-9:
                                # min_rtt chose a cwnd-open path that is only pacing-limited: wait for it
                                w = (mss - p.tokens_bytes) / max(rates.get(p.path_id, 1e-9), 1e-9)
                                push(now + max(w, 1e-9), "SEND_READY", (fid,))
                                break
                            p.tokens_bytes -= mss
                        send_packet(fs, p, now, s, False)
                        fs.next_seq += 1

        # ---- receiver / ACK -----------------------------------------------------------
        def ack_delay_of(spec: TransportFlowSpec) -> float:
            if spec.ack_delay_s is not None:
                return float(spec.ack_delay_s)
            if spec.protocol == "tcp" and spec.delayed_ack:
                return 0.04
            return 0.0

        def send_ack(fs: _FlowState, path_id: int, now: float) -> None:
            spec = fs.spec
            fs.ack_pending = False
            fs.ack_token += 1
            fs.in_order_count = 0
            if fs.wire_mode:
                cum = fs.wire_rcv_next[path_id] - 1      # cumulative wire number
                rng = _ranges(fs.wire_seen[path_id])
            else:
                cum = fs.rcv_nxt - 1                     # cumulative data sequence number
                rng = _ranges(fs.received)
            push(now + fs.paths[path_id].rev_s, "ACK", (fs.flow_id, path_id, cum, rng))

        def on_delivery(fid: int, pkt: TPacket, t: float) -> None:
            fs = flow_by_id[fid]
            pid = pkt.path_id
            spec = fs.spec
            mss = fs.packet_bytes
            if spec.protocol == "dtn":
                if pkt.seq not in fs.delivered:
                    fs.delivered[pkt.seq] = (t, pid)
                    fs.latencies.append((t - fs.first_tx[pkt.seq]) * 1000.0)
                return
            if fs.wire_mode:
                seen = fs.wire_seen[pid]
                is_new_wire = pkt.wire not in seen
                if is_new_wire:
                    seen.add(pkt.wire)
                # in-order bookkeeping on wire numbers
                ooo = pkt.wire > fs.wire_rcv_next[pid]
                if pkt.wire == fs.wire_rcv_next[pid]:
                    old_next = fs.wire_rcv_next[pid]
                    nxt = old_next + 1
                    while nxt in seen:
                        nxt += 1
                    fs.wire_rcv_next[pid] = nxt
                    for w_ in range(old_next, nxt):      # seen keeps only out-of-order wires
                        seen.discard(w_)
                # data delivery (dedupe by seq)
                if pkt.seq not in fs.delivered:
                    fs.delivered[pkt.seq] = (t, pid)
                    fs.latencies.append((t - fs.first_tx[pkt.seq]) * 1000.0)
                if not is_new_wire:
                    send_ack(fs, pid, t)
                    return
                need = ooo
                if not ooo:
                    fs.in_order_count += 1
                    need = fs.in_order_count >= 2
                if need:
                    send_ack(fs, pid, t)
                elif not fs.ack_pending:
                    fs.ack_pending = True
                    fs.pending_ack_path = pid
                    fs.ack_token += 1
                    tok = fs.ack_token
                    push(t + ack_delay_of(spec), "ACK_TIMER", (fid, tok))
                return
            # TCP: seq-based receiver
            if pkt.seq in fs.delivered:
                send_ack(fs, pid, t)  # duplicate segment -> immediate ACK
                return
            fs.delivered[pkt.seq] = (t, pid)
            fs.latencies.append((t - fs.first_tx[pkt.seq]) * 1000.0)
            in_order = pkt.seq == fs.rcv_nxt
            if in_order:
                nxt = pkt.seq + 1
                while nxt in fs.received:
                    fs.received.discard(nxt)
                    nxt += 1
                fs.rcv_nxt = nxt
            else:
                fs.received.add(pkt.seq)
            if not in_order:
                send_ack(fs, pid, t)
                return
            fs.in_order_count += 1
            if fs.in_order_count >= 2:
                send_ack(fs, pid, t)
            elif not fs.ack_pending:
                fs.ack_pending = True
                fs.pending_ack_path = pid
                fs.ack_token += 1
                tok = fs.ack_token
                push(t + ack_delay_of(spec), "ACK_TIMER", (fid, tok))

        def on_ack_timer(fid: int, tok: int, t: float) -> None:
            fs = flow_by_id[fid]
            if not fs.ack_pending or tok != fs.ack_token:
                return
            send_ack(fs, fs.pending_ack_path, t)

        # ---- ACK processing -------------------------------------------------------------
        def on_ack_tcp(fs: _FlowState, path: _PathCtl, cum: int, ranges: tuple, now: float) -> None:
            """TCP-SACK ACK processing: cumulative + SACK ranges, 3-packet SACK loss threshold."""
            mss = fs.packet_bytes
            spec = fs.spec
            if spec.hystart and spec.hystart_ack_train:
                _hystart_ack_train(path, now, mss)
            newly: dict[int, _Rec] = {}
            for s in list(path.in_flight.keys()):
                if s <= cum or _in_ranges(s, ranges):
                    rec = path.in_flight.pop(s)
                    path.in_flight_bytes -= rec.size
                    newly[s] = rec
            if newly:
                fs.delivered_bytes += sum(r.size for r in newly.values())
            cum_advanced = cum > path.last_cum
            if cum_advanced:
                rec = newly.get(cum)
                if rec is not None and not rec.retrans:
                    rtt = max(now - rec.t_sent, 0.0)
                    path.rtt_samples.append(rtt * 1000.0)
                    if not path.has_sample:
                        path.srtt = rtt; path.rttvar = rtt / 2.0; path.has_sample = True
                    else:
                        path.rttvar = 0.75 * path.rttvar + 0.25 * abs(path.srtt - rtt)
                        path.srtt = 0.875 * path.srtt + 0.125 * rtt
                    path.rtt_min = min(path.rtt_min, rtt)
                    path.latest_rtt = rtt
                    path.rto = min(max(path.srtt + max(0.001, 4.0 * path.rttvar), spec.rto_min_s), spec.rto_max_s)
                    if path.cc == "bbr":
                        _bbr_rtt_sample(path, rtt, now)
                    elif spec.hystart:
                        _hystart_rtt_sample(path, rtt, now, mss)
                path.last_cum = cum
                if path.rto_recover_to >= 0:
                    if cum >= path.rto_recover_to:
                        path.rto_recover_to = -1
                    elif path.rto_next <= cum:
                        path.rto_next = cum + 1
            if path.cc == "bbr" and newly:
                # delivery-rate sample from the most recently sent packet that was acked
                cand = None
                for r_ in newly.values():
                    if not r_.retrans and (cand is None or r_.t_sent > cand.t_sent):
                        cand = r_
                if cand is not None:
                    _bbr_bandwidth_sample(path, fs, cand, now)
            # cwnd growth for data acknowledged out of the recovery period
            growth = sum(r.size for r in newly.values() if r.t_sent > path.recovery_start)
            if growth > 0:
                if path.cc == "cubic":
                    _cubic_growth(path, growth, now, mss)
                elif path.cc == "bbr":
                    _bbr_on_ack(path, growth, now, mss)
                elif path.cwnd < path.ssthresh:
                    path.cwnd += growth
                else:
                    path.cwnd += mss * growth / max(path.cwnd, 1e-9)
            # SACK scoreboard loss detection: >= 3 higher sequence numbers are ACKed/SACKed
            highest = cum
            if ranges:
                highest = max(highest, ranges[-1][1])

            def acked_above(x: int) -> int:
                cnt = max(0, cum - x) if cum > x else 0
                for lo, hi in ranges:
                    if hi > x:
                        cnt += hi - max(lo, x + 1) + 1
                return cnt

            lost: list[tuple[int, _Rec]] = []
            rtt_gate = max(path.srtt, 0.001)
            for sq in sorted(path.in_flight.keys()):
                if sq > highest:
                    continue
                rec = path.in_flight[sq]
                if rec.pending:                      # already waiting for a paced retransmission
                    continue
                # at most one retransmission per RTT for a given sequence number
                if now - rec.t_sent < rtt_gate:
                    continue
                if acked_above(sq) >= 3:
                    lost.append((sq, rec))
            if lost:
                defer = path.cc == "bbr" and bool(spec.pacing)
                new_loss = any(rec.t_sent > path.recovery_start for _, rec in lost)
                for sq, rec in lost:
                    if defer:
                        rec.pending = True
                        rec.t_sent = now                 # restart the one-retransmission-per-RTT gate
                        path.retx_pending.append(sq)
                    else:
                        del path.in_flight[sq]
                        path.in_flight_bytes -= rec.size
                path.loss += len(lost)
                if new_loss:
                    path.recovery_start = now
                    if path.cc == "cubic":
                        _cubic_congestion_event(path, now, mss)
                    elif path.cc == "reno":
                        path.ssthresh = max(path.cwnd * 0.5, 2.0 * mss)
                        path.cwnd = path.ssthresh
                    # bbr: rate-based; a loss does not reduce the congestion window, but it ends
                    # STARTUP (a full bottleneck queue) and enables one SRTT of packet conservation
                    if path.cc == "bbr":
                        path.bbr_recovery_until = now + max(path.srtt, 1e-3)
                        if path.bbr_mode == "STARTUP":
                            path.bbr_mode = "DRAIN"
                            _bbr_set_gains(path)
                    path.recoveries += 1
                if not defer:
                    for sq, _ in lost:
                        send_packet(fs, path, now, sq, True)
            if path.cc == "bbr" and newly:
                _bbr_advance(path, now)
            arm_timer(fs, path, now, reset=bool(cum_advanced or lost))
            try_send_all(fs.flow_id, now)

        def on_ack_wire(fs: _FlowState, path: _PathCtl, cum: int, ranges: tuple, now: float) -> None:
            """QUIC/MPQUIC ACK processing: cumulative wire number + ACK ranges; RFC 9002-style loss detection."""
            mss = fs.packet_bytes
            spec = fs.spec
            if spec.hystart and spec.hystart_ack_train:
                _hystart_ack_train(path, now, mss)
            newly: dict[int, _Rec] = {}
            # cumulative wire prefix (queue is in increasing wire order, lazy deletion)
            while path.flight_order:
                w = path.flight_order[0]
                if w > cum:
                    break
                path.flight_order.popleft()
                rec = path.in_flight.pop(w, None)
                if rec is not None:
                    path.in_flight_bytes -= rec.size
                    newly[w] = rec
            # ACK ranges (out-of-order wires)
            for lo, hi in ranges:
                for w in range(lo, hi + 1):
                    rec = path.in_flight.pop(w, None)
                    if rec is not None:
                        path.in_flight_bytes -= rec.size
                        newly[w] = rec
            if not newly:
                return
            fs.delivered_bytes += sum(r.size for r in newly.values())
            largest = max(max(newly.keys()), cum)
            rec = newly.get(largest)
            if rec is None:
                rec = newly[max(newly.keys())]
            if not rec.retrans:
                rtt = max(now - rec.t_sent, 0.0)
                path.rtt_samples.append(rtt * 1000.0)
                if not path.has_sample:
                    path.srtt = rtt; path.rttvar = rtt / 2.0; path.has_sample = True
                else:
                    path.rttvar = 0.75 * path.rttvar + 0.25 * abs(path.srtt - rtt)
                    path.srtt = 0.875 * path.srtt + 0.125 * rtt
                path.rtt_min = min(path.rtt_min, rtt)
                path.latest_rtt = rtt
                path.rto = min(max(path.srtt + max(0.001, 4 * path.rttvar), spec.rto_min_s), spec.rto_max_s)
                if path.cc == "bbr":
                    _bbr_rtt_sample(path, rtt, now)
                elif spec.hystart:
                    _hystart_rtt_sample(path, rtt, now, mss)
            if largest > path.largest_acked:
                path.largest_acked = largest
            if path.cc == "bbr":
                _bbr_bandwidth_sample(path, fs, rec, now)
            acked_growth = sum(r.size for r in newly.values() if r.t_sent > path.recovery_start)
            if acked_growth > 0:
                if path.cc == "cubic":
                    _cubic_growth(path, acked_growth, now, mss)
                elif path.cc == "bbr":
                    _bbr_on_ack(path, acked_growth, now, mss)
                elif path.cwnd < path.ssthresh:
                    path.cwnd += acked_growth
                else:
                    path.cwnd += mss * acked_growth / max(path.cwnd, 1e-9)
            # loss detection: both conditions are prefix-monotone in queue order (see notes above)
            rtt_ref = max(path.srtt, path.latest_rtt)
            t_thresh = 1.125 * rtt_ref
            lost: list[tuple[int, _Rec]] = []
            while path.flight_order:
                w = path.flight_order[0]
                r2 = path.in_flight.get(w)
                if r2 is None:
                    path.flight_order.popleft()
                    continue
                if w <= path.largest_acked - 3 or (now - r2.t_sent) > t_thresh:
                    path.flight_order.popleft()
                    del path.in_flight[w]
                    path.in_flight_bytes -= r2.size
                    lost.append((w, r2))
                    continue
                break
            if lost:
                path.loss += len(lost)
                if any(r.t_sent > path.recovery_start for _, r in lost):
                    path.recovery_start = now
                    if path.cc == "cubic":
                        _cubic_congestion_event(path, now, mss)
                    elif path.cc == "reno":
                        path.cwnd = max(path.cwnd * 0.5, spec.min_cwnd_packets * mss)
                        path.ssthresh = path.cwnd
                    # bbr: rate-based; a loss does not reduce the congestion window, but it ends
                    # STARTUP (a full bottleneck queue) and enables one SRTT of packet conservation
                    if path.cc == "bbr":
                        path.bbr_recovery_until = now + max(path.srtt, 1e-3)
                        if path.bbr_mode == "STARTUP":
                            path.bbr_mode = "DRAIN"
                            _bbr_set_gains(path)
                    path.recoveries += 1
                for _, r in lost:
                    if path.cc == "bbr" and spec.pacing:
                        path.retx_pending.append(r.seq)
                    else:
                        send_packet(fs, path, now, r.seq, True)
            if path.cc == "bbr":
                _bbr_advance(path, now)
            path.pto_count = 0
            arm_timer(fs, path, now, reset=True)
            try_send_all(fs.flow_id, now)

        def on_timer(fid: int, pid: int, kind: str, tok: int, now: float) -> None:
            fs = flow_by_id[fid]
            path = fs.paths[pid]
            if path.timer_token != tok:
                return
            path.timer_token = -1
            if not path.in_flight:
                return
            spec = fs.spec
            if kind == "RTO":
                path.timeouts += 1
                mss = fs.packet_bytes
                flight = path.in_flight_bytes
                if path.cc == "cubic":
                    # only the first timeout of a flight is a congestion event; a repeated timeout
                    # while cwnd is already 1 MSS keeps ssthresh (no double reduction, no W_max reset)
                    if path.cwnd > 1.5 * mss:
                        _cubic_congestion_event(path, now, mss, cwnd_ref=max(path.cwnd, flight))
                else:
                    path.ssthresh = max(flight * 0.5, 2.0 * mss)
                path.cwnd = 1.0 * mss  # RFC 5681: restart with 1 MSS after an RTO
                path.dupacks = 0
                path.in_recovery = False
                path.retransmitted.clear()
                path.rto = min(max(path.rto * 2.0, spec.rto_min_s), spec.rto_max_s)
                # scoreboard reset (RFC 6675): all unacknowledged data is presumed lost; retransmit
                # in order from the first unacknowledged sequence up to the highest one sent
                high = max([int(x) for x in path.in_flight.keys()] + ([path.rto_recover_to] if path.rto_recover_to >= 0 else [path.highest_sent]))
                path.in_flight.clear()
                path.flight_order.clear()
                path.in_flight_bytes = 0.0
                path.rto_recover_to = int(high)
                path.rto_next = int(path.last_cum) + 1
                try_send_all(fid, now)
                arm_timer(fs, path, now, reset=True)
            else:  # PTO
                path.timeouts += 1
                probes = sorted(path.in_flight.items())[:2]
                seqs = [r.seq for _, r in probes]
                path.pto_count += 1
                for s in seqs:
                    send_packet(fs, path, now, s, True)
                arm_timer(fs, path, now, reset=True)

        # ---- initial SEND_READY events ------------------------------------------------
        for f in self.flows_spec:
            push(float(f.start_s), "SEND_READY", (int(f.flow_id),))

        # ---- main loop -------------------------------------------------------------------
        while events:
            t, _, kind, payload, lid = heapq.heappop(events)
            if t > dur + 1e-9:
                break
            if kind == "ARRIVE":
                pkt, hop = payload
                ls = link_by_id[int(lid)]
                if ls.queue_bytes + pkt.size_bytes > int(ls.spec.buffer_bytes):
                    ls.queue_drops += 1
                    if ls.first_drop_t is None:
                        ls.first_drop_t = t
                    ls.last_drop_t = t
                    flow_by_id[pkt.flow_id].queue_drops += 1
                    continue
                ls.queue.append((pkt, hop))
                ls.queue_bytes += pkt.size_bytes
                if ls.queue_bytes > ls.max_queue_bytes:
                    ls.max_queue_bytes = ls.queue_bytes
                if not ls.busy:
                    start_next(ls, t)
            elif kind == "RETRY":
                ls = link_by_id[int(lid)]
                ls.retry_scheduled = False
                start_next(ls, t)
            elif kind == "FINISH":
                pkt, hop = payload
                ls = link_by_id[int(lid)]
                ls.busy = False
                ls.tx_packets += 1
                ls.tx_bytes += pkt.size_bytes
                fs = flow_by_id[pkt.flow_id]
                edges = fs.path_edges[pkt.path_id]
                if hop + 1 >= len(edges):
                    push(t + float(ls.spec.prop_delay_ms) / 1000.0, "DELIVER", (pkt.flow_id, pkt))
                else:
                    push(t + float(ls.spec.prop_delay_ms) / 1000.0, "ARRIVE", (pkt, hop + 1), int(edges[hop + 1]))
                start_next(ls, t)
            elif kind == "DELIVER":
                fid, pkt = payload
                on_delivery(fid, pkt, t)
            elif kind == "ACK":
                fid, pid, cum, ranges = payload
                fs = flow_by_id[fid]
                path = fs.paths[pid]
                if fs.wire_mode:
                    on_ack_wire(fs, path, cum, ranges, t)
                else:
                    on_ack_tcp(fs, path, cum, ranges, t)
            elif kind == "TIMER":
                fid, pid, tkind, tok = payload
                on_timer(fid, pid, tkind, tok, t)
            elif kind == "ACK_TIMER":
                fid, tok = payload
                on_ack_timer(fid, tok, t)
            elif kind == "SEND_READY":
                (fid,) = payload
                for p in flow_by_id[fid].paths:
                    if p.ready_at is not None and t >= p.ready_at - 1e-12:
                        p.ready_at = None
                try_send_all(fid, t)

        # ---- summaries ---------------------------------------------------------------------
        flows_out = []
        for f in self.flows_spec:
            fs = flow_by_id[int(f.flow_id)]
            mss = fs.packet_bytes
            active_s = max(1e-9, min(float(f.end_s), dur) - float(f.start_s)) if float(f.start_s) < dur else 1e-9
            delivered = len(fs.delivered)
            unique_sent = len(fs.unique_sent)
            lat = fs.latencies
            per_path = []
            for p in fs.paths:
                per_path.append({
                    "path_id": p.path_id, "hops": len(p.edges),
                    "prop_delay_ms": p.prop_s * 1000.0,
                    "sent": int(p.sent), "retransmissions": int(p.retrans),
                    "loss_events": int(p.loss), "timeouts": int(p.timeouts), "recoveries": int(p.recoveries),
                    "avg_cwnd_packets": (p.cwnd_sum / p.cwnd_n / mss) if p.cwnd_n else 0.0,
                    "final_cwnd_packets": (p.cwnd / mss) if math.isfinite(p.cwnd) else 0.0,
                    "max_cwnd_packets": (p.max_cwnd / mss) if math.isfinite(p.max_cwnd) else 0.0,
                    "srtt_ms": p.srtt * 1000.0, "rto_ms": p.rto * 1000.0,
                    "rtt_samples": len(p.rtt_samples),
                    "rtt_ms_p50": _percentile(p.rtt_samples, 0.50), "rtt_ms_p90": _percentile(p.rtt_samples, 0.90),
                    "rtt_ms_p95": _percentile(p.rtt_samples, 0.95), "rtt_ms_p99": _percentile(p.rtt_samples, 0.99),
                })
            rtt_all = [x for p in fs.paths for x in p.rtt_samples]
            rtt_min_ms = min(rtt_all) if rtt_all else 0.0
            rtt_mean_ms = (sum(rtt_all) / len(rtt_all)) if rtt_all else 0.0
            buffer_delay_pct = (100.0 * (rtt_mean_ms - rtt_min_ms) / rtt_min_ms) if (rtt_all and rtt_min_ms > 0) else 0.0
            transfer_eff = (1.0 - fs.retransmissions / fs.total_transmissions) if fs.total_transmissions else 1.0
            flows_out.append({
                "flow_id": int(f.flow_id), "protocol": f.protocol, "cc": f.cc, "scheduler": f.scheduler,
                "n_paths": len(fs.paths), "packet_bytes": mss,
                "app_rate_gbps": float(f.app_rate_gbps), "start_s": float(f.start_s), "end_s": float(f.end_s),
                "unique_sent": unique_sent, "delivered": delivered,
                "delivery_ratio": delivered / unique_sent if unique_sent else 0.0,
                "loss_ratio": (unique_sent - delivered) / unique_sent if unique_sent else 0.0,
                "sent_packets_total": int(fs.total_transmissions),
                "retransmissions": int(fs.retransmissions),
                "retransmission_ratio": fs.retransmissions / fs.total_transmissions if fs.total_transmissions else 0.0,
                "queue_drops": int(fs.queue_drops),
                "goodput_gbps": delivered * mss * 8.0 / active_s / 1e9,
                "latency_ms_mean": (sum(lat) / len(lat)) if lat else 0.0,
                "latency_ms_p50": _percentile(lat, 0.50), "latency_ms_p95": _percentile(lat, 0.95),
                "latency_ms_p99": _percentile(lat, 0.99), "latency_ms_max": max(lat) if lat else 0.0,
                # IETF BMWG ISTN-style transport metrics (draft-lai-bmwg-istn-transport-01):
                "transfer_efficiency": transfer_eff,
                "rtt_ms_mean": rtt_mean_ms, "rtt_min_ms": rtt_min_ms,
                "rtt_ms_p50": _percentile(rtt_all, 0.50), "rtt_ms_p90": _percentile(rtt_all, 0.90),
                "rtt_ms_p95": _percentile(rtt_all, 0.95), "rtt_ms_p99": _percentile(rtt_all, 0.99),
                "rtt_samples": len(rtt_all),
                "buffer_delay_pct": buffer_delay_pct,
                "paths": per_path,
            })

        links_out = []
        for spec in links:
            ls = link_by_id[int(spec.link_id)]
            n_steps = max(1, int(math.ceil(dur / max(spec.bg_step_s, 1e-9))))
            bg_series = [max(0.0, float(spec.bg_gbps[_step_index(spec, min(i * spec.bg_step_s, dur), len(spec.bg_gbps))])) if spec.bg_gbps else 0.0 for i in range(n_steps)]
            caps = [float(spec.cap_series[_step_index(spec, min(i * spec.bg_step_s, dur), len(spec.cap_series))]) if spec.cap_series else float(spec.cap_gbps) for i in range(n_steps)]
            bg_mean = sum(bg_series) / len(bg_series)
            cap_mean = sum(caps) / len(caps)
            residual_mean = sum(max(0.0, c - b) for c, b in zip(caps, bg_series)) / len(caps)
            links_out.append({
                "link_id": int(spec.link_id), "name": spec.name, "cap_gbps": float(spec.cap_gbps),
                "prop_delay_ms": float(spec.prop_delay_ms), "buffer_bytes": int(spec.buffer_bytes),
                "tx_packets": int(ls.tx_packets), "tx_bytes": int(ls.tx_bytes),
                "queue_drops": int(ls.queue_drops), "max_queue_bytes": int(ls.max_queue_bytes),
                "first_drop_s": ls.first_drop_t, "last_drop_s": ls.last_drop_t,
                "bg_mean_gbps": float(bg_mean), "cap_eff_mean_gbps": float(cap_mean),
                "residual_mean_gbps": float(residual_mean),
            })

        total_sent = sum(f["unique_sent"] for f in flows_out)
        total_del = sum(f["delivered"] for f in flows_out)
        return {
            "engine": "K3-beta transport slice",
            "duration_s": float(dur), "n_links": len(links_out), "n_flows": len(flows_out),
            "total_unique_sent": total_sent, "total_delivered": total_del,
            "aggregate_delivery_ratio": total_del / total_sent if total_sent else 0.0,
            "total_transmissions": sum(f["sent_packets_total"] for f in flows_out),
            "total_retransmissions": sum(f["retransmissions"] for f in flows_out),
            "events_scheduled": int(seq), "wall_time_s": float(time.perf_counter() - t0_wall),
            "flows": flows_out, "links": links_out,
        }


def save_transport_summary(summary: dict, save_dir: str | Path, tag: str = "p3beta") -> None:
    out = Path(save_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{tag}_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = summary.get("flows", [])
    if rows:
        with open(out / f"{tag}_flows.csv", "w", newline="", encoding="utf-8") as fh:
            cols = [k for k in rows[0].keys() if k != "paths"]
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                w.writerow({k: r[k] for k in cols})
        with open(out / f"{tag}_paths.csv", "w", newline="", encoding="utf-8") as fh:
            prow = []
            for r in rows:
                for p in r["paths"]:
                    d = {"flow_id": r["flow_id"], "protocol": r["protocol"]}
                    d.update(p)
                    prow.append(d)
            if prow:
                w = csv.DictWriter(fh, fieldnames=list(prow[0].keys()))
                w.writeheader(); w.writerows(prow)
    lrows = summary.get("links", [])
    if lrows:
        with open(out / f"{tag}_links.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(lrows[0].keys()))
            w.writeheader(); w.writerows(lrows)
