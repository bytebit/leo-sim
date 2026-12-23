#!/bin/bash
# L4 repeats: reps 4..12 for CC (cubic, bbr, reno) x gap (0, 0.25 s), same slice/commands as experiment.sh
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out
mkdir -p "$OUT"
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
sleep 0.5
bash setup.sh || { echo "SETUP FAILED"; exit 1; }
ip netns exec leo_n0 ping -c 2 -W 2 10.0.6.2 | tail -1
ip netns exec leo_n7 pkill -f "iperf3 -s" 2>/dev/null || true
ip netns exec leo_n7 iperf3 -s -D --logfile /tmp/iperf3_srv.log
sleep 1
for cc in cubic bbr reno; do
  for gap in 0 0.25; do
    for rep in 4 5 6 7 8 9 10 11 12; do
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
ls "$OUT" | grep -c 'iperf3_.*\.json'
echo REPEAT_DONE
