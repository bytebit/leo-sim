#!/usr/bin/env python3
"""Mirror the per-hop netem shaping of the manifest to the reverse direction (n7 -> n0).

In the default setup the shaped direction is n0 -> n7 (v{i}a, in leo_n{i}); for the quiche
download the server (leo_n7) is the sender, so the shaped direction must be n7 -> n0 (v{i}b,
in leo_n{i+1}).  Each hop's residual rate / delay / limit is moved to the device the data
leaves through in that direction; the other device keeps the propagation delay only.
"""
import json
import subprocess
import sys

manifest = sys.argv[1] if len(sys.argv) > 1 else "/home/bytebit/leo_l4/s1_maxdemand_gap0.25/manifest.json"
m = json.load(open(manifest))
for h in m["hops"]:
    i = int(h["idx"])
    r, d, lim = h["rate_kbit"], h["delay_ms"], h["limit_pkts"]
    subprocess.run(["ip", "netns", "exec", f"leo_n{i+1}", "tc", "qdisc", "change", "dev", f"v{i}b", "root",
                    "netem", "rate", f"{r}kbit", "delay", f"{d}ms", "limit", str(lim)], check=True)
    subprocess.run(["ip", "netns", "exec", f"leo_n{i}", "tc", "qdisc", "change", "dev", f"v{i}a", "root",
                    "netem", "delay", f"{d}ms"], check=True)
print("mirrored netem: shaped direction n7 -> n0")
