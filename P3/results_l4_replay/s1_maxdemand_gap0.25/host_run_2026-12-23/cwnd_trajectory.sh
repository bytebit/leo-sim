#!/bin/bash
# Samples the iperf3 client socket's TCP info (cwnd, rtt, lost, retrans) every ~50 ms during a
# 2 s run for cubic / bbr / reno, with and without the 0.25 s outage on hop 6.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
sleep 1
for cc in cubic bbr reno; do
  for gap in 0 0.25; do
    f="$OUT/traj_${cc}_gap${gap}.txt"; : > "$f"
    if [ "$gap" != "0" ]; then bash outage.sh 0.5 0.25 >/dev/null 2>&1 & OP=$!; fi
    ip netns exec leo_n0 iperf3 -c 10.0.6.2 -C "$cc" -t 2 -w 1M --json > /dev/null 2>&1 &
    IP=$!
    T0=$(date +%s.%N)
    for k in $(seq 1 40); do
      sleep 0.04
      TS=$(date +%s.%N)
      DT=$(awk -v a="$TS" -v b="$T0" 'BEGIN{printf "%.3f", a-b}')
      LINE=$(ip netns exec leo_n0 ss -tin state established '( dport = :5201 )' 2>/dev/null | tr '\n' ' ' | sed 's/  */ /g')
      echo "T=$DT $LINE" >> "$f"
    done
    wait $IP 2>/dev/null || true
    if [ "$gap" != "0" ]; then wait $OP 2>/dev/null || true; fi
    sleep 0.6
  done
done
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
bash cleanup.sh >/dev/null 2>&1 || true
echo TRAJ_DONE
