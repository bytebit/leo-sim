#!/bin/bash
# outage for the mirrored direction: hop-6 link (same veth pair v6a/v6b) egress from leo_n7 = v6b
set -euo pipefail
START="${1:-0.5}"
DUR="${2:-0.25}"
sleep "$START"
ip netns exec leo_n7 tc qdisc change dev v6b root netem rate 57444kbit delay 1.964ms limit 83 loss 100%
sleep "$DUR"
ip netns exec leo_n7 tc qdisc change dev v6b root netem rate 57444kbit delay 1.964ms limit 83 loss 0%
echo "outage_rev on hop 6 finished"
