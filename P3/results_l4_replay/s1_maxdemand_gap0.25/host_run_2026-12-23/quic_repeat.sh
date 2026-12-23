#!/bin/bash
# aioquic QUIC repeats: reps 2..7 for cc (reno, cubic) x gap (0, 0.25 s)
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out_quic
mkdir -p "$OUT"
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
for cc in reno cubic; do
  for gap in 0 0.25; do
    for rep in 2 3 4 5 6 7; do
      ip netns exec leo_n7 env PYTHONPATH=/home/bytebit/leo_l4/pydeps /usr/bin/python3 /home/bytebit/leo_l4/quic_bulk.py server --cc "$cc" --gap "$gap" \
          --duration 7.5 --out "$OUT/server_${cc}_gap${gap}_r${rep}.json" > "$OUT/server_${cc}_gap${gap}_r${rep}.log" 2>&1 &
      SP=$!
      sleep 1.2
      ip netns exec leo_n0 env PYTHONPATH=/home/bytebit/leo_l4/pydeps /usr/bin/python3 /home/bytebit/leo_l4/quic_bulk.py client --cc "$cc" \
          --gap "$gap" --outage-script "$D/outage.sh" --duration 5.0 > "$OUT/client_${cc}_gap${gap}_r${rep}.log" 2>&1
      wait $SP 2>/dev/null || true
      echo "done $cc gap=$gap rep=$rep"
      sleep 0.4
    done
  done
done
bash cleanup.sh >/dev/null 2>&1 || true
ls "$OUT" | grep -c 'server_.*_r.*json'
echo QUIC_REPEAT_DONE
