#!/usr/bin/env python3
"""Minimal QUIC bulk-transfer replay (aioquic 1.x) for the L4 netns path.

server: accepts one client; records (seconds since first byte, cumulative bytes received)
        samples (>= 20 ms apart) and writes them to --out JSON when --duration elapses.
client: after the handshake sends a fixed payload on one bidirectional stream; if --gap > 0
        starts the hop-6 outage script (gap start, gap duration) at the same moment.

QUIC congestion control: aioquic 1.10 ships 'reno' and 'cubic' (no bbr).
Packet size: aioquic default max_datagram_size = 1200 B (same order as the K3 packet_bytes).
"""
import argparse
import asyncio
import json
import ssl
import subprocess
import time

from aioquic.asyncio import connect, serve
from aioquic.asyncio.protocol import QuicConnectionProtocol
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.events import StreamDataReceived

ALPN = ["leo-bulk/1"]


class ServerProto(QuicConnectionProtocol):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.received = 0
        self.t0 = None
        self.samples = []
        self._last = 0.0

    def quic_event_received(self, event):
        if isinstance(event, StreamDataReceived):
            now = time.monotonic()
            if self.t0 is None:
                self.t0 = now
            self.received += len(event.data)
            if now - self._last >= 0.02:
                self._last = now
                self.samples.append([round(now - self.t0, 4), self.received])


async def run_server(a):
    cfg = QuicConfiguration(is_client=False, alpn_protocols=ALPN, max_data=1 << 30,
                            max_stream_data=1 << 30, congestion_control_algorithm=a.cc)
    cfg.load_cert_chain(a.cert, a.key)
    holders = {}

    def factory(*args, **kwargs):
        p = ServerProto(*args, **kwargs)
        holders["p"] = p
        return p

    server = await serve(a.host, a.port, configuration=cfg, create_protocol=factory)
    try:
        await asyncio.sleep(a.duration)
    finally:
        p = holders.get("p")
        out = {"cc": a.cc, "gap": a.gap, "samples": p.samples if p else []}
        with open(a.out, "w") as fh:
            json.dump(out, fh)
        server.close()


async def run_client(a):
    cfg = QuicConfiguration(is_client=True, alpn_protocols=ALPN, congestion_control_algorithm=a.cc,
                            verify_mode=ssl.CERT_NONE, idle_timeout=10.0,
                            max_data=1 << 30, max_stream_data=1 << 30)
    payload = b"x" * int(a.payload_mb * 1024 * 1024)
    async with connect(a.host, a.port, configuration=cfg) as client:
        sid = client._quic.get_next_available_stream_id()
        client._quic.send_stream_data(sid, payload)
        client.transmit()
        if a.gap > 0 and a.outage_script:
            subprocess.Popen(["bash", a.outage_script, str(a.gap_start), str(a.gap)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        await asyncio.sleep(a.duration)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("role", choices=["server", "client"])
    ap.add_argument("--host", default="10.0.6.2")
    ap.add_argument("--port", type=int, default=4433)
    ap.add_argument("--cc", default="reno")
    ap.add_argument("--payload-mb", type=float, default=24.0)
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--gap", type=float, default=0.0)
    ap.add_argument("--gap-start", type=float, default=0.5)
    ap.add_argument("--outage-script", default=None)
    ap.add_argument("--cert", default="/home/bytebit/leo_l4/certs/cert.pem")
    ap.add_argument("--key", default="/home/bytebit/leo_l4/certs/key.pem")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    if a.role == "server":
        asyncio.run(run_server(a))
    else:
        asyncio.run(run_client(a))


if __name__ == "__main__":
    main()
