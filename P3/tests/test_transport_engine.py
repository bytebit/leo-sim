import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from leo_p3.packet_engine import LinkSpec
from leo_p3.slice_builder import link_specs_from_spec
from leo_p3.transport_engine import TransportFlowSpec, TransportSliceSimulator


def _links(caps=(10.0, 10.0), props=(5.0, 10.0), buffer_bytes=12_500_000):
    return [LinkSpec(link_id=i, cap_gbps=caps[i], prop_delay_ms=props[i], buffer_bytes=buffer_bytes)
            for i in range(len(caps))]


def test_tcp_bulk_transfer_no_drops():
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1]], protocol="tcp", start_s=0.0, end_s=0.2)
    s = TransportSliceSimulator(_links(), [flow], 0.5).run()
    f = s["flows"][0]
    assert f["unique_sent"] > 100
    assert f["delivered"] == f["unique_sent"] and f["delivery_ratio"] == 1.0
    assert f["retransmissions"] == 0 and f["sent_packets_total"] == f["unique_sent"]
    p = f["paths"][0]
    assert p["timeouts"] == 0 and p["recoveries"] == 0
    assert p["avg_cwnd_packets"] > 10 and p["max_cwnd_packets"] > p["avg_cwnd_packets"] > 10
    # propagation 15 ms one way (+ tiny serialisation/queueing)
    assert 15.0 <= f["latency_ms_p50"] <= 15.2
    assert 15.0 <= f["latency_ms_p95"] <= 15.5
    assert f["latency_ms_p99"] <= 15.6
    assert f["goodput_gbps"] > 0.0


def test_quic_bulk_transfer_no_drops():
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1]], protocol="quic", start_s=0.0, end_s=0.2)
    s = TransportSliceSimulator(_links(), [flow], 0.5).run()
    f = s["flows"][0]
    assert f["unique_sent"] > 100
    assert f["delivered"] == f["unique_sent"] and f["delivery_ratio"] == 1.0
    assert f["retransmissions"] == 0
    p = f["paths"][0]
    assert p["timeouts"] == 0 and p["recoveries"] == 0
    assert p["avg_cwnd_packets"] > 10
    assert 15.0 <= f["latency_ms_p50"] <= 15.2


def test_tcp_sack_recovers_after_bottleneck_losses():
    # 1 Gbps link, 4-packet buffer, 2 Gbps application offered for 20 ms -> heavy tail drops
    links = [LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=5.0, buffer_bytes=4800)]
    flow = TransportFlowSpec(flow_id=0, paths=[[0]], protocol="tcp", start_s=0.0, end_s=0.02,
                             app_rate_gbps=2.0)
    s = TransportSliceSimulator(links, [flow], 2.0).run()
    f = s["flows"][0]
    assert f["queue_drops"] > 0
    assert f["retransmissions"] > 0
    assert f["paths"][0]["recoveries"] + f["paths"][0]["timeouts"] > 0
    assert f["delivery_ratio"] == 1.0  # SACK recovery + RTO deliver every sequence eventually
    assert f["latency_ms_p95"] > 10.0  # retransmission adds at least one extra RTT


def test_quic_recovers_after_bottleneck_losses():
    links = [LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=5.0, buffer_bytes=4800)]
    flow = TransportFlowSpec(flow_id=0, paths=[[0]], protocol="quic", start_s=0.0, end_s=0.02,
                             app_rate_gbps=2.0)
    s = TransportSliceSimulator(links, [flow], 2.0).run()
    f = s["flows"][0]
    assert f["queue_drops"] > 0
    assert f["paths"][0]["loss_events"] > 0
    assert f["paths"][0]["recoveries"] > 0
    assert f["retransmissions"] > 0
    assert f["delivery_ratio"] == 1.0
    assert f["latency_ms_p95"] > 10.0


def test_mpquic_round_robin_uses_both_paths():
    # equal-delay paths isolate the scheduler from RTT-driven cwnd asymmetry
    links = [LinkSpec(0, 10.0, 5.0, 12_500_000), LinkSpec(1, 10.0, 5.0, 12_500_000),
             LinkSpec(2, 10.0, 5.0, 12_500_000), LinkSpec(3, 10.0, 5.0, 12_500_000)]
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1], [2, 3]], protocol="mpquic", start_s=0.0,
                             end_s=0.2, scheduler="round_robin")
    s = TransportSliceSimulator(links, [flow], 0.6).run()
    f = s["flows"][0]
    assert f["n_paths"] == 2 and f["scheduler"] == "round_robin"
    assert f["delivery_ratio"] == 1.0 and f["retransmissions"] == 0
    assert all(p["sent"] > 0 for p in f["paths"])
    total = sum(p["sent"] for p in f["paths"])
    assert total == f["unique_sent"] == f["delivered"]
    # equal-delay paths: round robin keeps the split within a small tolerance
    assert abs(f["paths"][0]["sent"] - f["paths"][1]["sent"]) <= max(2, 0.05 * total)
    assert f["paths"][0]["prop_delay_ms"] == pytest.approx(10.0)
    assert f["paths"][1]["prop_delay_ms"] == pytest.approx(10.0)


def test_mpquic_min_rtt_prefers_faster_path():
    links = [LinkSpec(0, 10.0, 5.0, 12_500_000), LinkSpec(1, 10.0, 5.0, 12_500_000),
             LinkSpec(2, 10.0, 8.0, 12_500_000), LinkSpec(3, 10.0, 8.0, 12_500_000)]
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1], [2, 3]], protocol="mpquic", start_s=0.0,
                             end_s=0.1, scheduler="min_rtt")
    s = TransportSliceSimulator(links, [flow], 0.5).run()
    f = s["flows"][0]
    assert f["delivery_ratio"] == 1.0
    # min_rtt prefers the 10 ms path and only spills onto the 16 ms path when its cwnd is full
    assert f["paths"][0]["sent"] > 1.5 * f["paths"][1]["sent"]
    assert f["latency_ms_p50"] < 12.0


def test_mpquic_redundant_sends_every_packet_on_every_path():
    links = [LinkSpec(0, 10.0, 5.0, 12_500_000), LinkSpec(1, 10.0, 5.0, 12_500_000),
             LinkSpec(2, 10.0, 8.0, 12_500_000), LinkSpec(3, 10.0, 8.0, 12_500_000)]
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1], [2, 3]], protocol="mpquic", start_s=0.0,
                             end_s=0.05, scheduler="redundant")
    s = TransportSliceSimulator(links, [flow], 0.4).run()
    f = s["flows"][0]
    assert f["delivery_ratio"] == 1.0 and f["retransmissions"] == 0
    assert f["sent_packets_total"] == 2 * f["unique_sent"]
    assert all(p["sent"] == f["unique_sent"] for p in f["paths"])
    # first copy wins: latency equals the faster path's propagation delay
    assert f["latency_ms_p50"] == pytest.approx(10.0, abs=0.3)


def test_app_limited_flow_sends_only_its_data_budget():
    links = _links(caps=(10.0, 10.0), props=(5.0, 10.0))
    flow = TransportFlowSpec(flow_id=0, paths=[[0, 1]], protocol="tcp", start_s=0.0, end_s=0.05,
                             app_rate_gbps=0.1, init_cwnd_packets=600)
    s = TransportSliceSimulator(links, [flow], 0.5).run()
    f = s["flows"][0]
    budget_bytes = 0.1e9 / 8.0 * 0.05
    assert f["unique_sent"] == int(budget_bytes // 1200) + 1 == 521
    assert f["delivery_ratio"] == 1.0 and f["retransmissions"] == 0


def test_deterministic_replay():
    def once():
        flow = TransportFlowSpec(flow_id=3, paths=[[0, 1]], protocol="quic", start_s=0.0, end_s=0.1)
        return TransportSliceSimulator(_links(), [flow], 0.4).run()["flows"][0]

    a, b = once(), once()
    for k in ("unique_sent", "delivered", "retransmissions", "latency_ms_p50", "latency_ms_p95", "goodput_gbps"):
        assert a[k] == b[k]


def test_transport_validation_errors():
    links = _links(caps=(1.0, 1.0), props=(1.0, 1.0), buffer_bytes=60_000)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1]], protocol="udp")], 1.0)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [], protocol="tcp")], 1.0)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1], [1, 0]], protocol="tcp")], 1.0)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 7]], protocol="quic")], 1.0)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1]], protocol="tcp"),
                                        TransportFlowSpec(0, [[0, 1]], protocol="tcp")], 1.0)


def test_capacity_scaling_preserves_ratios_and_buffer_time():
    spec = {
        "window": {"epoch_len_s": 60.0, "n_epochs": 1, "duration_s": 60.0},
        "buffer_ms": 1.0,
        "links": [{"link_id": 5, "kind": "gs", "from_node": 0, "to_node": 1,
                   "cap_nominal_gbps": 80.0, "delay_ms": 2.0, "buffer_bytes": 10_000_000,
                   "cap_eff_gbps": [80.0, 40.0, 80.0], "bg_gbps": [10.0, 20.0, 10.0],
                   "residual_gbps": [70.0, 20.0, 70.0]}],
    }
    base = link_specs_from_spec(spec)[0]
    scaled = link_specs_from_spec(spec, cap_scale=1e-3)[0]
    assert base.residual_at(0.0) == pytest.approx(70.0)
    assert scaled.cap_gbps == pytest.approx(0.08)
    assert scaled.residual_at(0.0) == pytest.approx(0.07)
    assert scaled.residual_at(65.0) == pytest.approx(0.02)
    assert scaled.residual_at(130.0) == pytest.approx(0.07)
    # ratio residual/capacity is preserved at every epoch
    for t in (0.0, 65.0, 130.0):
        assert scaled.residual_at(t) / scaled.cap_at(t) == pytest.approx(base.residual_at(t) / base.cap_at(t))
    # buffer time = 1 ms of the scaled *mean* effective capacity (mean 66.67 Mbps -> 8,333 bytes)
    mean_scaled = 1e-3 * (sum(scaled.cap_series) / len(scaled.cap_series)) * 1e9 / 8.0
    assert scaled.buffer_bytes == int(round(mean_scaled)) == 8333
    with pytest.raises(ValueError):
        link_specs_from_spec(spec, cap_scale=0.0)


def test_pacing_avoids_initial_window_micro_burst():
    links = [LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=20.0, buffer_bytes=14_400)]  # 12-packet buffer
    kw = dict(flow_id=0, paths=[[0]], protocol="quic", start_s=0.0, end_s=0.05,
              init_cwnd_packets=32, app_rate_gbps=1e6)
    paced = TransportSliceSimulator(links, [TransportFlowSpec(pacing=True, **kw)], 0.5).run()["flows"][0]
    unpaced = TransportSliceSimulator(links, [TransportFlowSpec(pacing=False, **kw)], 0.5).run()["flows"][0]
    assert unpaced["queue_drops"] > 0          # a 32-packet initial window into a 4-packet buffer
    assert paced["queue_drops"] == 0           # token-bucket pacing spreads the same window
    assert paced["delivery_ratio"] == 1.0 and unpaced["delivery_ratio"] == 1.0
    assert paced["retransmissions"] == 0


def test_dtn_store_and_forward_rides_out_outage():
    links = [LinkSpec(0, 1.0, 5.0, 8_000_000, outages=[(0.05, 0.15)])]   # custody buffer 8 MB
    flow = TransportFlowSpec(0, [[0]], protocol="dtn", start_s=0.0, end_s=0.25, app_rate_gbps=0.5)
    s = TransportSliceSimulator(links, [flow], 0.5).run()
    f = s["flows"][0]
    assert f["delivery_ratio"] == 1.0
    assert f["retransmissions"] == 0 and f["sent_packets_total"] == f["unique_sent"]
    assert f["paths"][0]["timeouts"] == 0 and f["paths"][0]["recoveries"] == 0
    assert f["paths"][0]["avg_cwnd_packets"] == 0.0        # no congestion window in DTN mode
    # bundles generated during the 100 ms outage wait in the custody buffer
    assert f["latency_ms_p95"] > 80.0
    assert f["latency_ms_p50"] > 30.0


def test_dtn_shallow_buffer_drops_but_never_retransmits():
    links = [LinkSpec(0, 1.0, 5.0, 48_000, outages=[(0.05, 0.15)])]    # 40-packet buffer
    flow = TransportFlowSpec(0, [[0]], protocol="dtn", start_s=0.0, end_s=0.2, app_rate_gbps=0.5)
    s = TransportSliceSimulator(links, [flow], 0.4).run()
    f = s["flows"][0]
    assert f["queue_drops"] > 0
    assert 0.3 < f["delivery_ratio"] < 0.8
    assert f["retransmissions"] == 0 and f["sent_packets_total"] == f["unique_sent"]
    assert f["paths"][0]["timeouts"] == 0


def test_dtn_validation_requires_single_path():
    links = _links(caps=(1.0, 1.0), props=(1.0, 1.0), buffer_bytes=60_000)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1], [1, 0]], protocol="dtn")], 1.0)


def test_quic_pto_cap_shortens_recovery_after_long_outage():
    # one link down for 0.6 s; a capped PTO keeps probing at a bounded interval instead of
    # backing off exponentially through the outage
    def run(cap):
        # 100-packet buffer: the packets queued during the outage are dropped, so recovery
        # depends on the next PTO probe after the link comes back at 0.65 s
        links = [LinkSpec(0, 1.0, 5.0, 120_000, outages=[(0.05, 0.65)])]
        flow = TransportFlowSpec(0, [[0]], protocol="quic", start_s=0.0, end_s=0.15,
                                 app_rate_gbps=0.5, pto_max_interval_s=cap)
        return TransportSliceSimulator(links, [flow], 3.0).run()["flows"][0]

    capped = run(0.05)
    uncapped = run(None)
    assert capped["delivery_ratio"] == 1.0 and uncapped["delivery_ratio"] == 1.0
    assert capped["queue_drops"] > 0
    assert capped["latency_ms_p95"] < uncapped["latency_ms_p95"]
    assert capped["paths"][0]["timeouts"] > uncapped["paths"][0]["timeouts"]


def test_istn_metrics_present_and_consistent():
    # queue-building QUIC transfer on a 1 Gbps link (10 ms RTT, 50-packet buffer)
    links = [LinkSpec(0, 1.0, 5.0, 60_000)]
    flow = TransportFlowSpec(0, [[0]], protocol="quic", start_s=0.0, end_s=0.2, app_rate_gbps=1e6,
                             init_cwnd_packets=32, pacing=True)
    f = TransportSliceSimulator(links, [flow], 0.4).run()["flows"][0]
    assert f["rtt_samples"] > 10
    assert f["rtt_ms_p50"] == pytest.approx(10.0, abs=1.0)      # propagation RTT 2 x 5 ms
    assert f["rtt_ms_p50"] <= f["rtt_ms_p95"] <= f["rtt_ms_p99"]
    assert f["rtt_min_ms"] >= 9.9 and f["rtt_min_ms"] <= f["rtt_ms_mean"]
    assert f["transfer_efficiency"] == pytest.approx(1.0 - f["retransmission_ratio"])
    assert f["buffer_delay_pct"] >= 0.0
    assert f["paths"][0]["rtt_samples"] == f["rtt_samples"]

    # DTN has no ACKs -> zero RTT samples, zero buffer delay, no retransmissions
    dflow = TransportFlowSpec(0, [[0]], protocol="dtn", start_s=0.0, end_s=0.05, app_rate_gbps=0.5)
    df = TransportSliceSimulator(links, [dflow], 0.2).run()["flows"][0]
    assert df["rtt_samples"] == 0 and df["buffer_delay_pct"] == 0.0
    assert df["transfer_efficiency"] == 1.0


def test_cc_validation_and_summary_field():
    links = _links(caps=(1.0, 1.0), props=(1.0, 1.0), buffer_bytes=60_000)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1]], protocol="tcp", cc="vegas")], 1.0)
    with pytest.raises(ValueError):
        TransportSliceSimulator(links, [TransportFlowSpec(0, [[0, 1]], protocol="dtn", cc="bbr")], 1.0)
    for cc in ("reno", "cubic", "bbr"):
        flow = TransportFlowSpec(0, [[0, 1]], protocol="tcp", start_s=0.0, end_s=0.05, cc=cc, pacing=True)
        f = TransportSliceSimulator(_links(), [flow], 0.4).run()["flows"][0]
        assert f["cc"] == cc
        assert f["delivery_ratio"] == 1.0 and f["retransmissions"] == 0


def test_cubic_congestion_event_and_growth_helpers():
    from types import SimpleNamespace
    from leo_p3.transport_engine import CUBIC_BETA, _cubic_congestion_event, _cubic_growth

    mss = 1200
    p = SimpleNamespace(cwnd=100 * mss, ssthresh=float("inf"), cubic_wmax=0.0, cubic_k=0.0,
                        cubic_epoch=0.0, srtt=0.04)
    _cubic_congestion_event(p, now=1.0, mss=mss)
    assert p.ssthresh == pytest.approx(CUBIC_BETA * 100 * mss)       # beta = 0.7 decrease
    assert p.cwnd == p.ssthresh
    assert p.cubic_wmax == 100 * mss                                # W_max = cwnd before the event
    assert p.cubic_k == pytest.approx((100 * 0.3 / 0.4) ** (1.0 / 3.0))   # K = cbrt(W_max (1-beta) / C)
    assert p.cubic_epoch == 1.0

    cwnd0 = p.cwnd
    _cubic_growth(p, acked=2 * mss, now=1.04, mss=mss)
    assert p.cwnd > cwnd0
    t = 0.04 + p.srtt
    w_target = p.cubic_wmax + 0.4 * ((t - p.cubic_k) ** 3) * mss
    assert p.cwnd <= cwnd0 + max(0.0, w_target - cwnd0) + 1e-6      # never above the cubic target
    # Reno-friendly region: far from W_max the target is below cwnd -> +1 MSS per RTT
    p2 = SimpleNamespace(cwnd=50 * mss, ssthresh=40 * mss, cubic_wmax=100 * mss, cubic_k=10.0,
                         cubic_epoch=0.0, srtt=0.04)
    _cubic_growth(p2, acked=2 * mss, now=0.04, mss=mss)
    assert p2.cwnd == pytest.approx(50 * mss + mss * 2 * mss / (50 * mss))
    # fast convergence: a congestion event below W_max shrinks W_max to cwnd*(1+beta)/2
    cw = p.cwnd
    _cubic_congestion_event(p, now=1.2, mss=mss)
    assert p.cubic_wmax == pytest.approx(cw * (1 + CUBIC_BETA) / 2)


def test_bbr_state_machine_helpers():
    from collections import deque
    from types import SimpleNamespace
    import leo_p3.transport_engine as te

    def fresh():
        return SimpleNamespace(
            bbr_mode="STARTUP", bbr_btl_bw=0.0, bbr_bw_round_max=0.0, bbr_bw_window=deque(maxlen=10),
            bbr_round_time=0.0, bbr_full_bw=0.0, bbr_full_bw_cnt=0, bbr_cycle_idx=0, bbr_cycle_time=0.0,
            bbr_probe_rtt_end=-1.0, bbr_pacing_gain=te.BBR_HIGH_GAIN, bbr_cwnd_gain=te.BBR_HIGH_GAIN,
            bbr_rtprop=None, bbr_rtt_window=deque(), bbr_rtprop_time=0.0, bbr_recovery_until=0.0,
            srtt=0.04, in_flight_bytes=0.0, cwnd=10 * 1200.0)

    p = fresh()
    # RTprop = min RTT over the trailing 10 s window
    te._bbr_rtt_sample(p, 0.050, now=0.0)
    te._bbr_rtt_sample(p, 0.040, now=1.0)
    te._bbr_rtt_sample(p, 0.045, now=2.0)
    assert p.bbr_rtprop == pytest.approx(0.040)
    # bandwidth samples: delivered bytes since the packet was sent / its RTT
    fs = SimpleNamespace(delivered_bytes=120_000)
    rec = SimpleNamespace(retrans=False, t_sent=0.9, deliv=0)
    te._bbr_bandwidth_sample(p, fs, rec, 1.0)
    assert p.bbr_btl_bw == pytest.approx(120_000 / 0.1)
    # STARTUP -> DRAIN after 3 rounds without >= 25 % bandwidth growth
    for k in range(4):
        p.bbr_bw_round_max = 1.0e6 if k == 0 else 5.0e5
        te._bbr_round_tick(p)
    assert p.bbr_mode == "DRAIN"
    assert p.bbr_pacing_gain == pytest.approx(1.0 / te.BBR_HIGH_GAIN)
    assert p.bbr_btl_bw == pytest.approx(1.0e6)          # windowed max, not the latest round
    # DRAIN -> PROBE_BW once in-flight <= BDP, then the 8-phase gain cycle advances every RTprop
    p.bbr_round_time = 100.0
    p.bbr_cycle_time = 0.0
    te._bbr_advance(p, 0.1)                              # in_flight (0) <= bdp -> PROBE_BW
    assert p.bbr_mode == "PROBE_BW"
    assert p.bbr_pacing_gain == pytest.approx(te.BBR_PROBE_BW_GAINS[0])
    te._bbr_advance(p, 0.15)                             # 0.05 s >= rtprop(0.04 s) -> next phase
    assert p.bbr_cycle_idx == 1 and p.bbr_pacing_gain == pytest.approx(te.BBR_PROBE_BW_GAINS[1])
    # PROBE_RTT after 10 s without a new RTprop minimum, then back to PROBE_BW after 0.2 s
    p.bbr_rtprop_time = 0.0
    p.bbr_round_time = 200.0
    p.bbr_probe_rtt_end = -1.0
    te._bbr_advance(p, 10.5)
    assert p.bbr_mode == "PROBE_RTT" and p.bbr_cwnd_gain == pytest.approx(1.0)
    te._bbr_advance(p, 10.8)
    assert p.bbr_mode == "PROBE_BW"


def test_bbr_beats_reno_after_outage_without_cwnd_collapse():
    # 1 Gbps, 10 ms one way, 50-packet buffer, 0.2 s outage: Reno has to RTO (cwnd -> 1 MSS);
    # BBR keeps its rate-based window and recovers with fewer retransmissions.
    links = [LinkSpec(0, 1.0, 10.0, 60_000, outages=[(0.1, 0.3)])]
    res = {}
    for cc in ("reno", "bbr"):
        flow = TransportFlowSpec(0, [[0]], protocol="tcp", start_s=0.0, end_s=0.4, cc=cc, pacing=True)
        res[cc] = TransportSliceSimulator(links, [flow], 1.5).run()["flows"][0]
    reno, bbr = res["reno"], res["bbr"]
    assert reno["delivery_ratio"] == 1.0 and bbr["delivery_ratio"] == 1.0
    assert bbr["goodput_gbps"] > reno["goodput_gbps"]
    assert bbr["retransmissions"] < reno["retransmissions"]
    assert bbr["latency_ms_p95"] < reno["latency_ms_p95"]
    assert bbr["paths"][0]["final_cwnd_packets"] > reno["paths"][0]["final_cwnd_packets"]


def test_hystart_exits_slow_start_on_delay_increase():
    from collections import deque
    from types import SimpleNamespace
    import leo_p3.transport_engine as te

    mss = 1200
    p = SimpleNamespace(cwnd=100 * mss, ssthresh=float("inf"), srtt=0.04, hs_done=False,
                        hs_base_rtt=None, hs_rtt_window=deque(), cc="cubic",
                        cubic_wmax=0.0, cubic_k=0.0, cubic_epoch=0.0)
    for k in range(10):                                   # steady 40 ms RTT: no exit
        te._hystart_rtt_sample(p, 0.040, k * 0.01, mss)
    assert p.hs_done is False and p.cwnd == 100 * mss
    for k in range(20):                                   # RTT 45 ms: window minimum > 40 ms + 1.5 ms
        te._hystart_rtt_sample(p, 0.045, 0.2 + k * 0.005, mss)
    assert p.hs_done is True
    assert p.ssthresh == 100 * mss and p.cwnd == 100 * mss    # congestion avoidance at the current cwnd
    assert p.cubic_wmax == 100 * mss and p.cubic_k == 0.0 and p.cubic_epoch > 0.0
    # below 16 MSS the delay signal is ignored (HyStart disabled in the first rounds)
    p2 = SimpleNamespace(cwnd=10 * mss, ssthresh=float("inf"), srtt=0.04, hs_done=False,
                         hs_base_rtt=None, hs_rtt_window=deque(), cc="reno",
                         cubic_wmax=0.0, cubic_k=0.0, cubic_epoch=0.0)
    for k in range(10):
        te._hystart_rtt_sample(p2, 0.040, k * 0.01, mss)
    for k in range(20):
        te._hystart_rtt_sample(p2, 0.050, 0.2 + k * 0.005, mss)
    assert p2.hs_done is False and p2.ssthresh == float("inf")


def test_hystart_ack_train_detector():
    from collections import deque
    from types import SimpleNamespace
    import leo_p3.transport_engine as te

    mss = 1200

    def fresh(cwnd_pkts=100):
        return SimpleNamespace(cwnd=cwnd_pkts * mss, ssthresh=float("inf"), srtt=0.04, hs_done=False,
                               hs_base_rtt=0.04, hs_rtt_window=deque(), hs_last_ack=None, hs_round_start=0.0,
                               cc="cubic", cubic_wmax=0.0, cubic_k=0.0, cubic_epoch=0.0)

    # a train of back-to-back ACKs (1 ms apart) lasting > base_rtt/16 (2.5 ms) exits slow start
    p = fresh()
    for k in range(6):
        te._hystart_ack_train(p, 1.0 + 0.001 * k, mss)
    assert p.hs_done is True and p.ssthresh == 100 * mss
    # ACKs spaced 5 ms apart are not a train: nothing happens
    p2 = fresh()
    for k in range(10):
        te._hystart_ack_train(p2, 1.0 + 0.005 * k, mss)
    assert p2.hs_done is False
    # below 16 MSS the detector is inactive
    p3 = fresh(cwnd_pkts=8)
    for k in range(10):
        te._hystart_ack_train(p3, 1.0 + 0.001 * k, mss)
    assert p3.hs_done is False
