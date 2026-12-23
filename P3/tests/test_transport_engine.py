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
