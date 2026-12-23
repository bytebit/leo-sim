#!/bin/bash
# L4 replay experiment on the remote root host (s1_maxdemand_gap0.25 slice).
# Matrix: CC (cubic, bbr, reno) x gap (0, 0.25 s) x 3 reps; iperf3 -w 1M; 2 s flows.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out
mkdir -p "$OUT"
cd "$D"

echo "== sysctls (host; inherited by fresh netns) + cleanup old netns"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
sleep 0.5

echo "== setup"
bash setup.sh || { echo "SETUP FAILED"; exit 1; }

echo "== ping test"
ip netns exec leo_n0 ping -c 2 -W 2 10.0.6.2 | tail -2

echo "== start iperf3 server in leo_n7"
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
sleep 1

for cc in cubic bbr reno; do
  for gap in 0 0.25; do
    for rep in 1 2 3; do
      if [ "$gap" != "0" ]; then
        bash outage.sh 0.5 0.25 > /dev/null 2>&1 &
        OP=$!
      fi
      ip netns exec leo_n0 iperf3 -c 10.0.6.2 -C "$cc" -t 2 -w 1M --json \
        > "$OUT/iperf3_${cc}_gap${gap}_r${rep}.json" 2> "$OUT/iperf3_${cc}_gap${gap}_r${rep}.err" \
        || echo "RUN FAILED $cc $gap $rep"
      if [ "$gap" != "0" ]; then wait "$OP" 2>/dev/null || true; fi
      echo "done $cc gap=$gap rep=$rep"
      sleep 0.7
    done
  done
done

echo "== stop server, cleanup"
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
bash cleanup.sh || true
ls "$OUT" | wc -l
echo EXPERIMENT_DONE
