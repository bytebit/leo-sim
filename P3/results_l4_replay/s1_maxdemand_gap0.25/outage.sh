#!/usr/bin/env bash
# outage helper: usage ./outage.sh [start_s] [dur_s]
set -euo pipefail
START="${1:-0.5}"
DUR="${2:-0.25}"
sleep "$START"
ip netns exec leo_n6 tc qdisc change dev v6a root netem rate 57444kbit delay 1.964ms limit 83 loss 100%
sleep "$DUR"
ip netns exec leo_n6 tc qdisc change dev v6a root netem rate 57444kbit delay 1.964ms limit 83 loss 0%
echo "outage on hop 6 finished"
