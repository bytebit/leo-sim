import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from leo_p3.packet_engine import FlowSpec, LinkSpec, PacketSliceSimulator, sweep_rate


def test_single_hop_latency_and_delivery():
    link = LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=10.0, buffer_bytes=1_000_000)
    flow = FlowSpec(flow_id=0, path=[0], rate_gbps=0.1, packet_bytes=1200, start_s=0.0, end_s=0.9)
    s = PacketSliceSimulator([link], [flow], 1.0).run()
    f = s["flows"][0]
    assert f["created"] == 9376  # packets at k*96 us <= 0.9 s
    assert f["delivered"] == f["created"]
    assert f["delivery_ratio"] == 1.0
    assert f["dropped_queue"] == 0
    # propagation 10 ms + serialisation 1200*8/10 Gbps = 0.00096 ms
    assert 10.0 <= f["latency_ms_mean"] <= 10.01
    assert f["latency_ms_p95"] <= 10.01
    # 9376 packets x 9600 bits delivered inside the 1 s window
    assert abs(f["goodput_gbps"] - 9376 * 9600 / 0.9e9) < 2e-3
    assert s["links"][0]["tx_packets"] == f["delivered"]


def test_multi_hop_path_carries_hop_index():
    links = [
        LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=5.0, buffer_bytes=1_000_000),
        LinkSpec(link_id=1, cap_gbps=10.0, prop_delay_ms=10.0, buffer_bytes=1_000_000),
        LinkSpec(link_id=2, cap_gbps=10.0, prop_delay_ms=20.0, buffer_bytes=1_000_000),
    ]
    flow = FlowSpec(flow_id=7, path=[0, 1, 2], rate_gbps=0.1, packet_bytes=1200, start_s=0.0, end_s=0.4)
    s = PacketSliceSimulator(links, [flow], 0.5).run()
    f = s["flows"][0]
    assert f["delivered"] == f["created"] and f["delivery_ratio"] == 1.0
    assert f["path_len"] == 3
    # 35 ms propagation + 3 * 0.00096 ms serialisation
    assert 35.0 <= f["latency_ms_mean"] <= 35.01
    assert [l["tx_packets"] for l in s["links"]] == [f["delivered"]] * 3
    assert all(l["queue_drops"] == 0 for l in s["links"])


def test_bottleneck_link_tail_drop_and_goodput_cap():
    links = [
        LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=1.0, buffer_bytes=1_000_000),
        LinkSpec(link_id=1, cap_gbps=1.0, prop_delay_ms=1.0, buffer_bytes=48_000),
    ]
    flow = FlowSpec(flow_id=0, path=[0, 1], rate_gbps=2.0, packet_bytes=1200, start_s=0.0, end_s=0.2)
    s = PacketSliceSimulator(links, [flow], 0.2).run()
    f = s["flows"][0]
    l0, l1 = s["links"]
    assert f["created"] == 41667
    assert l0["queue_drops"] == 0
    assert l1["queue_drops"] > 0
    assert f["dropped_queue"] == l1["queue_drops"]
    assert f["delivery_ratio"] < 1.0
    assert f["loss_ratio"] == pytest.approx(1.0 - f["delivery_ratio"])
    # the 1 Gbps bottleneck caps the delivered goodput near 1 Gbps
    assert 0.85 <= f["goodput_gbps"] <= 1.001
    assert 0.85 <= l1["util_cap"] <= 1.001
    assert l1["max_queue_bytes"] <= 48_000


def test_background_trace_reduces_residual_rate():
    def run(bg):
        links = [LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=5.0, buffer_bytes=60_000,
                          bg_gbps=bg, bg_step_s=1.0)]
        flow = FlowSpec(flow_id=0, path=[0], rate_gbps=1.0, packet_bytes=1200, start_s=0.0, end_s=2.9)
        return PacketSliceSimulator(links, [flow], 3.0).run()

    clean = run(None)
    loaded = run([9.5, 5.0, 9.5])
    assert clean["flows"][0]["delivery_ratio"] == 1.0
    assert clean["links"][0]["queue_drops"] == 0

    f = loaded["flows"][0]
    l = loaded["links"][0]
    assert l["queue_drops"] > 0
    assert f["delivery_ratio"] < 1.0
    assert l["bg_min_gbps"] == 5.0 and l["bg_max_gbps"] == 9.5
    assert l["bg_mean_gbps"] == pytest.approx(8.0)
    assert l["residual_mean_gbps"] == pytest.approx(2.0)
    assert f["goodput_gbps"] < 0.7  # residual 0.5 Gbps in 2 of 3 seconds


def test_zero_residual_link_retries_at_next_background_step():
    # Background saturates the link during the first second; nothing may be sent until t=1 s.
    links = [LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=5.0, buffer_bytes=100_000_000,
                      bg_gbps=[1.0, 0.0], bg_step_s=1.0)]
    flow = FlowSpec(flow_id=0, path=[0], rate_gbps=0.2, packet_bytes=1200, start_s=0.0, end_s=2.0)
    s = PacketSliceSimulator(links, [flow], 2.0).run()
    f = s["flows"][0]
    assert f["created"] == 41667
    assert f["dropped_queue"] == 0
    assert f["delivered"] == f["created"]  # all created packets must drain after t=1 s
    assert f["delivery_ratio"] == 1.0
    # packets created in the first second wait until t=1 s (draining at 1 Gbps takes ~0.2 s)
    assert f["latency_ms_mean"] > 250.0
    assert f["latency_ms_p95"] > 900.0
    assert s["links"][0]["tx_packets"] == f["delivered"]


def test_validation_errors():
    link = LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=1.0, buffer_bytes=10_000)
    with pytest.raises(ValueError):
        PacketSliceSimulator([link], [FlowSpec(0, [1], 0.1)], 1.0)
    with pytest.raises(ValueError):
        PacketSliceSimulator([link], [FlowSpec(0, [], 0.1)], 1.0)
    with pytest.raises(ValueError):
        PacketSliceSimulator([link], [FlowSpec(0, [0], 0.1), FlowSpec(0, [0], 0.1)], 1.0)
    with pytest.raises(ValueError):
        PacketSliceSimulator([link], [FlowSpec(0, [0], 0.1)], 0.0)


def test_sweep_rate_saturation_shape():
    links = [LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=5.0, buffer_bytes=96_000)]
    tpl = FlowSpec(flow_id=0, path=[0], rate_gbps=0.1, packet_bytes=1200, start_s=0.0, end_s=0.2)
    rows = sweep_rate(links, tpl, [0.2, 0.9, 2.0], 0.2)
    assert [r["offered_gbps"] for r in rows] == [0.2, 0.9, 2.0]
    assert rows[0]["delivery_ratio"] == 1.0 and rows[0]["queue_drop_ratio"] == 0.0
    assert rows[1]["delivery_ratio"] > 0.9
    assert rows[2]["delivery_ratio"] < 0.8
    assert rows[2]["goodput_gbps"] <= 1.05
    assert rows[2]["latency_ms_p95"] > rows[0]["latency_ms_p95"]


def test_created_packets_outside_window_are_not_counted():
    link = LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=1.0, buffer_bytes=1_000_000)
    flow = FlowSpec(flow_id=0, path=[0], rate_gbps=0.1, packet_bytes=1200, start_s=0.0, end_s=0.9)
    s = PacketSliceSimulator([link], [flow], 1.0).run()
    f = s["flows"][0]
    assert f["created"] == 9376
    assert f["delivered"] == f["created"]


def test_bit_accounting_identities_with_two_flows():
    links = [
        LinkSpec(link_id=0, cap_gbps=10.0, prop_delay_ms=1.0, buffer_bytes=1_000_000),
        LinkSpec(link_id=1, cap_gbps=1.0, prop_delay_ms=1.0, buffer_bytes=60_000,
                 bg_gbps=[0.6], bg_step_s=1.0),
    ]
    flows = [
        FlowSpec(flow_id=0, path=[0, 1], rate_gbps=1.2, packet_bytes=1200, start_s=0.0, end_s=0.2),
        FlowSpec(flow_id=1, path=[0, 1], rate_gbps=0.2, packet_bytes=1200, start_s=0.0, end_s=0.2),
    ]
    s = PacketSliceSimulator(links, flows, 0.2).run()
    assert [f["flow_id"] for f in s["flows"]] == [0, 1]
    for f in s["flows"]:
        assert f["created"] == f["delivered"] + f["dropped_queue"] + f["unfinished_at_end"]
        assert f["loss_ratio"] == pytest.approx(1.0 - f["delivery_ratio"])
        # goodput is delivered bits over the 0.2 s flow-active interval
        assert f["goodput_gbps"] == pytest.approx(f["delivered"] * 1200 * 8 / 0.2 / 1e9, rel=1e-9)
        assert f["goodput_gbps"] <= f["offered_gbps"] + 1e-9
    assert s["flows"][0]["dropped_queue"] > 0
    assert s["flows"][1]["delivered"] > 0
    assert s["flows"][0]["delivered"] + s["flows"][1]["delivered"] == s["total_delivered_packets"]
    for l in s["links"]:
        assert l["tx_bytes"] == l["tx_packets"] * 1200
        # the 1 Gbps link with 0.6 Gbps background cannot send more than its 0.2 s x 1 Gbps capacity
        assert l["tx_bytes"] * 8 / 0.2 / 1e9 <= l["cap_gbps"] + 1e-6


def test_outage_zeroes_residual_and_retries_when_link_resumes():
    from leo_p3.packet_engine import _next_bg_boundary

    link = LinkSpec(link_id=0, cap_gbps=1.0, prop_delay_ms=5.0, buffer_bytes=2_000_000,
                    outages=[(0.05, 0.15)])
    assert link.residual_at(0.04) == pytest.approx(1.0)
    assert link.residual_at(0.05) == 0.0 and link.residual_at(0.1499) == 0.0
    assert link.residual_at(0.15) == pytest.approx(1.0)
    assert _next_bg_boundary(link, 0.01) == pytest.approx(0.05)   # outage start
    assert _next_bg_boundary(link, 0.05) == pytest.approx(0.15)   # outage end
    flow = FlowSpec(flow_id=0, path=[0], rate_gbps=0.1, packet_bytes=1200, start_s=0.0, end_s=0.22)
    s = PacketSliceSimulator([link], [flow], 0.4).run()
    f = s["flows"][0]
    assert f["delivery_ratio"] == 1.0 and f["dropped_queue"] == 0
    # packets generated during the 100 ms outage wait for the link to come back
    assert f["latency_ms_p95"] > 60.0
    assert s["links"][0]["tx_packets"] == f["delivered"]
