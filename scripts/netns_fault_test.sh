#!/usr/bin/env bash
# Run the UDP gateway and a client in separate Linux network namespaces joined by
# a veth pair, make the network drop packets, and check the gateway's book still
# equals the Python oracle (exactly-once delivery despite loss).
#
#   sudo scripts/netns_fault_test.sh
#
# Env: GATEWAY (binary), LOSS (percent dropped on each side, default 20),
#      MESSAGES (default 400), SEED (default 3), DELAY_MS (netem delay, optional).
# Needs root, iproute2 and iptables with the `statistic` match. Packet loss uses
# iptables so it works without the netem qdisc; delay is added only when the
# kernel has netem, and skipped with a notice otherwise.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "run as root (sudo)"; exit 2; fi
root=$(cd "$(dirname "$0")/.." && pwd)
GATEWAY=${GATEWAY:-$root/build/release/apps/tickmatch_gateway}
LOSS=${LOSS:-20}
MESSAGES=${MESSAGES:-400}
SEED=${SEED:-3}
DELAY_MS=${DELAY_MS:-}
SRV=tm_srv_$$ CLI=tm_cli_$$
PORT=9000
gw_pid=""

cleanup() {
    [[ -n "$gw_pid" ]] && kill "$gw_pid" 2>/dev/null || true
    ip netns del "$SRV" 2>/dev/null || true
    ip netns del "$CLI" 2>/dev/null || true
}
trap cleanup EXIT

ip netns add "$SRV"; ip netns add "$CLI"
ip link add vsrv type veth peer name vcli
ip link set vsrv netns "$SRV"; ip link set vcli netns "$CLI"
ip -n "$SRV" addr add 10.77.0.1/24 dev vsrv; ip -n "$CLI" addr add 10.77.0.2/24 dev vcli
ip -n "$SRV" link set vsrv up; ip -n "$SRV" link set lo up
ip -n "$CLI" link set vcli up; ip -n "$CLI" link set lo up

# Drop a random LOSS percent of packets arriving at either end: requests and replies.
prob=$(python3 -c "print($LOSS/100)")
ip netns exec "$SRV" iptables -A INPUT -p udp --dport $PORT -m statistic --mode random --probability "$prob" -j DROP
ip netns exec "$CLI" iptables -A INPUT -p udp -m statistic --mode random --probability "$prob" -j DROP

if [[ -n "$DELAY_MS" ]]; then
    if ip netns exec "$CLI" tc qdisc add dev vcli root netem delay "${DELAY_MS}ms" "$((DELAY_MS / 2))ms" 2>/dev/null &&
       ip netns exec "$SRV" tc qdisc add dev vsrv root netem delay "${DELAY_MS}ms" "$((DELAY_MS / 2))ms" 2>/dev/null; then
        echo "netem: ${DELAY_MS} ms delay with jitter (reorders packets) on both ends"
    else
        echo "netem is not available in this kernel; running with loss only"
    fi
fi

stats=$(mktemp)
ip netns exec "$SRV" "$GATEWAY" --bind 10.77.0.1 --port $PORT --stats-json "$stats" > /dev/null &
gw_pid=$!
sleep 0.5

echo "loss ${LOSS}% each way, $MESSAGES messages, seed $SEED"
status=0
PYTHONPATH="$root/client" ip netns exec "$CLI" python3 -m tickmatch_client.udp_drive \
    --host 10.77.0.1 --port $PORT --messages "$MESSAGES" --seed "$SEED" || status=$?

kill -TERM "$gw_pid"; wait "$gw_pid" || true; gw_pid=""
echo "gateway counters: $(cat "$stats")"
python3 - "$stats" <<'PY' || status=1
import json, sys
s = json.load(open(sys.argv[1]))
assert s["invariants_ok"], s
assert s["duplicates_suppressed"] > 0, "no retransmission reached the gateway; loss was not exercised"
print(f"duplicates suppressed: {s['duplicates_suppressed']} (retransmissions answered from cache, not re-applied)")
PY
exit $status
