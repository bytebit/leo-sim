#!/bin/bash
# quiche (Rust) HTTP/3 upload replay: the CLIENT sends 24 MiB as a POST body, so the shaped
# direction is the original n0 -> n7 slice path (hop0 first, hop6 last = outage hop).
# Uses a patched quiche_apps (common.rs: POST -> 200 + request-body drain).
set -uo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/usr/local/bin
D=/home/bytebit/leo_l4/s1_maxdemand_gap0.25
Q=/home/bytebit/leo_l4/quiche-master/target/release
CERT=/home/bytebit/leo_l4/quiche-master/quiche/examples/cert.crt
KEY=/home/bytebit/leo_l4/quiche-master/quiche/examples/cert.key
ROOT=/home/bytebit/leo_l4/quiche_root
OUT=/home/bytebit/leo_l4/out_quiche_post
mkdir -p "$OUT" /tmp/qresp
SIZE=$(stat -c %s "$ROOT/big.bin")
cd "$D"
sysctl -qw net.core.wmem_max=8388608 net.core.rmem_max=8388608 net.core.wmem_default=1048576 net.core.rmem_default=1048576
for i in $(seq 0 7); do ip netns del leo_n$i 2>/dev/null || true; done
bash setup.sh > /dev/null
CCS=${CCS:-"cubic bbr reno"}
GAPS=${GAPS:-"0 0.25"}
for cc in $CCS; do
  for gap in $GAPS; do
    ip netns exec leo_n7 "$Q/quiche-server" --listen 10.0.6.2:4433 --cert "$CERT" --key "$KEY" \
        --root "$ROOT" --max-data 200000000 --max-window 400000000 --max-stream-data 200000000 \
        --max-stream-window 400000000 > "$OUT/server_${cc}_gap${gap}.log" 2>&1 &
    SP=$!
    sleep 0.8
    if [ "$gap" != "0" ]; then bash "$D/outage.sh" 0.5 0.25 >/dev/null 2>&1 & OP=$!; fi
    T0=$(date +%s.%N)
    timeout 20 ip netns exec leo_n0 "$Q/quiche-client" --no-verify --cc-algorithm "$cc" \
        --method POST --body "$ROOT/big.bin" \
        --max-data 200000000 --max-window 400000000 --max-stream-data 200000000 --max-stream-window 400000000 \
        --dump-responses /tmp/qresp "https://10.0.6.2:4433/upload" > "$OUT/client_${cc}_gap${gap}.log" 2>&1
    RC=$?
    T1=$(date +%s.%N)
    if [ "$gap" != "0" ]; then wait $OP 2>/dev/null || true; fi
    kill $SP 2>/dev/null || true
    wait $SP 2>/dev/null || true
    EL=$(awk -v a="$T1" -v b="$T0" 'BEGIN{printf "%.3f", a-b}')
    printf "cc=%s gap=%s rc=%s elapsed_s=%s\n%s\n" "$cc" "$gap" "$RC" "$EL" "$SIZE" > "$OUT/quiche_post_${cc}_gap${gap}.txt"
    rm -f /tmp/qresp/*
    echo "done $cc gap=$gap rc=$RC t=$EL"
    sleep 0.5
  done
done
bash cleanup.sh >/dev/null 2>&1 || true
echo QUICHE_POST_DONE
