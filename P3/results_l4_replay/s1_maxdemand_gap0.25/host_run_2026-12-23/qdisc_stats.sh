#!/bin/bash
# Collects per-hop netem drop counters (tc -s qdisc) around each iperf3 run.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out_qdisc
mkdir -p "$OUT"
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
sleep 1

snap() {  # prints: hop dropped sent_pkts for hops 0..6
  for i in $(seq 0 6); do
    line=$(ip netns exec leo_n$i tc -s qdisc show dev v${i}a 2>/dev/null | tr '\n' ' ')
    echo "$line" | sed -nE 's/.*Sent ([0-9]+) bytes ([0-9]+) pkt \(dropped ([0-9]+).*/\2 \3/p' | head -1 | awk -v h=$i '{print h, $2, $1}'
  done
}

for cc in cubic bbr reno; do
  for gap in 0 0.25; do
    snap > /tmp/q_before.txt
    if [ "$gap" != "0" ]; then bash outage.sh 0.5 0.25 >/dev/null 2>&1 & OP=$!; fi
    ip netns exec leo_n0 iperf3 -c 10.0.6.2 -C "$cc" -t 2 -w 1M --json > "$OUT/iperf3_${cc}_gap${gap}.json" 2>/dev/null
    if [ "$gap" != "0" ]; then wait $OP 2>/dev/null || true; fi
    sleep 0.5
    snap > /tmp/q_after.txt
    echo "== cc=$cc gap=$gap  (hop: dropped_delta, sent_delta)" > "$OUT/qdisc_${cc}_gap${gap}.txt"
    paste -d' ' /tmp/q_before.txt /tmp/q_after.txt | awk '{printf "hop%d dropped=%d sent=%d\n", $1, $5-$2, $6-$3}' >> "$OUT/qdisc_${cc}_gap${gap}.txt"
    echo "done $cc gap=$gap"
    # reset counters: replace the netem qdiscs by re-running setup for a clean baseline
    bash cleanup.sh >/dev/null 2>&1 || true
    bash setup.sh > /dev/null
    ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
    sleep 1
  done
done

echo "== per-run files =="; cat "$OUT"/qdisc_*.txt
echo "== stop =="
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
bash cleanup.sh >/dev/null 2>&1 || true
echo QDISC_DONE
