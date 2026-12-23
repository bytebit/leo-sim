#!/bin/bash
# Samples the per-hop netem dropped counters every ~50-70 ms during an iperf3 run
# (cubic with and without the 0.25 s outage on hop 6); writes t_s,hop,dropped rows.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out_qdisc
mkdir -p "$OUT"
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
ip netns exec leo_n7 pkill -x iperf3 2>/dev/null || true
ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
sleep 1
snap() {
  for i in $(seq 0 6); do
    ip netns exec leo_n$i tc -s qdisc show dev v${i}a 2>/dev/null | tr '\n' ' ' \
      | sed -nE 's/.*Sent ([0-9]+) bytes ([0-9]+) pkt \(dropped ([0-9]+).*/\3/p' | head -1 \
      | awk -v h=$i '{print h, $1}'
  done
}
for cc in cubic; do
  for gap in 0 0.25; do
    F="$OUT/timeline_${cc}_gap${gap}.csv"; echo "t_s,hop,dropped" > "$F"
    if [ "$gap" != "0" ]; then bash outage.sh 0.5 0.25 >/dev/null 2>&1 & OP=$!; fi
    ip netns exec leo_n0 iperf3 -c 10.0.6.2 -C "$cc" -t 2 -w 1M --json > /dev/null 2>&1 &
    IP=$!
    T0=$(date +%s.%N)
    for k in $(seq 1 60); do
      TS=$(date +%s.%N); DT=$(awk -v a="$TS" -v b="$T0" 'BEGIN{printf "%.3f", a-b}')
      snap | awk -v t="$DT" -F' ' '{print t","$1","$2}' >> "$F"
      sleep 0.005
    done
    wait $IP 2>/dev/null || true
    if [ "$gap" != "0" ]; then wait $OP 2>/dev/null || true; fi
    echo "done $cc gap=$gap"
    bash cleanup.sh >/dev/null 2>&1 || true
    bash setup.sh > /dev/null
    ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
    sleep 1
  done
done
ip netns exec leo_n7 pkill -x iperf3 2>/dev/null || true
bash cleanup.sh >/dev/null 2>&1 || true
echo TIMELINE_DONE
