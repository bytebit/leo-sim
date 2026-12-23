#!/bin/bash
# QUIC (aioquic) bulk replay over the same 7-hop netns path: cc x gap, 1 run each.
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
OUT=/home/bytebit/leo_l4/out_quic
mkdir -p "$OUT" /home/bytebit/leo_l4/certs
cd "$D"
if [ ! -f /home/bytebit/leo_l4/certs/cert.pem ]; then
  openssl req -x509 -newkey rsa:2048 -keyout /home/bytebit/leo_l4/certs/key.pem \
      -out /home/bytebit/leo_l4/certs/cert.pem -days 2 -nodes -subj "/CN=leo-test" >/dev/null 2>&1
fi
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
for cc in reno cubic; do
  for gap in 0 0.25; do
    ip netns exec leo_n7 env PYTHONPATH=/home/bytebit/leo_l4/pydeps /usr/bin/python3 /home/bytebit/leo_l4/quic_bulk.py server --cc "$cc" --gap "$gap" \
        --duration 7.5 --out "$OUT/server_${cc}_gap${gap}.json" > "$OUT/server_${cc}_gap${gap}.log" 2>&1 &
    SP=$!
    sleep 1.2
    ip netns exec leo_n0 env PYTHONPATH=/home/bytebit/leo_l4/pydeps /usr/bin/python3 /home/bytebit/leo_l4/quic_bulk.py client --cc "$cc" \
        --gap "$gap" --outage-script "$D/outage.sh" --duration 5.0 > "$OUT/client_${cc}_gap${gap}.log" 2>&1
    wait $SP 2>/dev/null || true
    echo "done $cc gap=$gap"
    sleep 0.4
  done
done
bash cleanup.sh >/dev/null 2>&1 || true
echo QUIC_DONE
