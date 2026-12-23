#!/bin/bash
# quiche (Rust) HTTP/3 download replay over the same 7-hop netns path.
# The server sends a 24 MiB file (this is the congestion-controlled sender: --cc-algorithm).
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
Q=/home/bytebit/leo_l4/quiche-master/target/release
CERT=/home/bytebit/leo_l4/quiche-master/quiche/examples/cert.crt
KEY=/home/bytebit/leo_l4/quiche-master/quiche/examples/cert.key
ROOT=/home/bytebit/leo_l4/quiche_root
OUT=/home/bytebit/leo_l4/out_quiche
mkdir -p "$OUT" "$ROOT" /tmp/qresp
if [ ! -f "$ROOT/big.bin" ]; then
  head -c 25165824 /dev/zero > "$ROOT/big.bin"
fi
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
# quiche download: the SERVER sends, so move the shaping to the reverse direction (n7 -> n0)
/usr/bin/python3 /home/bytebit/leo_l4/mirror_netem.py
CCS=${CCS:-"cubic bbr reno"}
GAPS=${GAPS:-"0 0.25"}
for cc in $CCS; do
  for gap in $GAPS; do
    ip netns exec leo_n7 "$Q/quiche-server" --listen 10.0.6.2:4433 --cert "$CERT" --key "$KEY" \
        --root "$ROOT" --cc-algorithm "$cc" ${SERVER_EXTRA:-} > "$OUT/server_${cc}_gap${gap}.log" 2>&1 &
    SP=$!
    sleep 0.8
    if [ "$gap" != "0" ]; then bash /home/bytebit/leo_l4/outage_rev.sh 0.5 0.25 >/dev/null 2>&1 & OP=$!; fi
    T0=$(date +%s.%N)
    timeout 14 ip netns exec leo_n0 "$Q/quiche-client" --no-verify --cc-algorithm cubic \
        --max-data 100000000 --max-window 200000000 --max-stream-data 100000000 --max-stream-window 200000000 \
        --dump-responses /tmp/qresp "https://10.0.6.2:4433/big.bin" > "$OUT/client_${cc}_gap${gap}.log" 2>&1
    RC=$?
    T1=$(date +%s.%N)
    if [ "$gap" != "0" ]; then wait $OP 2>/dev/null || true; fi
    kill $SP 2>/dev/null || true
    wait $SP 2>/dev/null || true
    EL=$(awk -v a="$T1" -v b="$T0" 'BEGIN{printf "%.3f", a-b}')
    echo "cc=$cc gap=$gap rc=$RC elapsed_s=$EL" > "$OUT/quiche_${cc}_gap${gap}.txt"
    ls -la /tmp/qresp/* 2>/dev/null | awk '{print $5}' | tail -1 >> "$OUT/quiche_${cc}_gap${gap}.txt"
    rm -f /tmp/qresp/*
    echo "done $cc gap=$gap rc=$RC t=$EL"
    sleep 0.5
  done
done
bash cleanup.sh >/dev/null 2>&1 || true
echo QUICHE_DONE
