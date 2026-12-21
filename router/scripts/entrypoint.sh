#!/bin/sh
set -e

echo "=== Sandbox router starting ==="

. /scripts/rules-lib.sh

# The ready marker is for the host: it waits for this file before any rule
# call, so `research start` never interleaves with the replay below. /run is
# a tmpfs (docker-compose.yml), which is what guarantees a restart starts
# without a stale marker; the removal here is belt-and-braces.
rm -f "$READY_MARKER"

# IP forwarding is enabled via docker-compose sysctls (net.ipv4.ip_forward=1)

# --- Base iptables rules ---
# Default FORWARD policy: DROP (fail-closed)
iptables -P FORWARD DROP

# Allow established/related connections (return traffic)
iptables -A FORWARD -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

# NAT: masquerade every new connection the router forwards, whatever its way
# out is called. FORWARD accepts only traffic bound for outside the project
# networks (each bridge's rules drop the private ranges, apart from named MCP
# destinations, which leave the same way), so every forwarded connection leaves
# through the router's way out. Naming that interface (`-o eth0`) broke once the
# rs-sandbox endpoint was reconnected (the gateway re-pin at `research start`)
# or the router restarted with its project networks attached: eth0 then named a
# project network, and traffic from an --internal network (the search
# service's egress), which the host never translates, left with its own address
# and got no reply (B305). Loopback is left alone, so the router's own traffic
# to Docker's resolver keeps its address.
iptables -t nat -A POSTROUTING ! -o lo -j MASQUERADE

# --- The Allowlist filter and resolver (filter-reload.sh) ---
# Their ports answer no one but the allowlist ranges' redirected traffic: each
# allowlist apply inserts its range's accepts above these drops, so another
# project reaches them on no router address (all of them are this router's).
for p in "$FILTER_TLS_PORT" "$FILTER_HTTP_PORT" "$FILTER_DNS_PORT"; do
    iptables -A INPUT -p tcp --dport "$p" -j DROP
done
iptables -A INPUT -p udp --dport "$FILTER_DNS_PORT" -j DROP
# The filter connects out to the names it was asked for, from this router:
# never to a private or tailnet address (a listed name could resolve to one),
# which every mode keeps a project from (PRIVATE_RANGES). Its new connections
# only: what it answers its clients rides their connection.
# Both start before the replay (with nothing allowed until a range's list is
# applied), and only once that guard is in. One that does not start leaves the
# allowlist ranges refused, never open: warned, and the router comes up for
# every other project.
filter_guarded=yes
for r in $PRIVATE_RANGES; do
    iptables -A OUTPUT -m owner --uid-owner nginx -m conntrack --ctstate NEW -d "$r" -j REJECT \
        || filter_guarded=no
done
if [ "$filter_guarded" = yes ]; then
    /scripts/filter-reload.sh \
        || echo "WARNING: the allowlist filter did not start; allowlist projects reach nothing" >&2
else
    echo "WARNING: the allowlist filter's guard could not be set, so it was not started; allowlist projects reach nothing" >&2
fi

# --- Re-apply persisted per-network rules ---
# One bad record never takes the router down: each replay is tolerated and
# announced, the other records still apply (the FORWARD policy stays DROP, so
# a skipped record means that bridge has no egress until `research start`
# re-applies it, never that it has unfiltered egress).
if [ -d "$RULES_DIR" ] && [ "$(ls -A "$RULES_DIR" 2>/dev/null)" ]; then
    echo "Re-applying persisted firewall rules..."
    for rulefile in "$RULES_DIR"/*; do
        case "$(basename "$rulefile")" in
            *.tmp)
                # a record apply-rules.sh was writing when it was killed
                continue
                ;;
            *"$ALLOWLIST_SUFFIX"|*"$PINS_SUFFIX")
                # an allowlist range's list and pinned addresses: its
                # record's replay reads them
                continue
                ;;
            mcp-*)
                SUBNET=$(awk '{print $1}' "$rulefile")
                IP=$(awk '{print $2}' "$rulefile")
                PORT=$(awk '{print $3}' "$rulefile")
                # Fourth field: the protocol (absent on a record written
                # before protocols were recorded — such a record is TCP).
                PROTO=$(awk '{print $4}' "$rulefile")
                PROTO="${PROTO:-tcp}"
                if [ -n "$SUBNET" ] && [ -n "$IP" ] && [ -n "$PORT" ]; then
                    echo "  mcp $SUBNET -> $IP:$PORT/$PROTO"
                    /scripts/mcp-allow.sh "$SUBNET" "$IP" "$PORT" "$PROTO" \
                        || echo "WARNING: replay of $rulefile failed" >&2
                fi
                ;;
            *)
                SUBNET=$(awk '{print $1}' "$rulefile")
                MODE=$(awk '{print $2}' "$rulefile")
                # Third field: the resolvers the record was applied with
                # (absent on a record written before they were recorded —
                # such a locked record replays with no DNS rule, fail-closed).
                RESOLVERS=$(awk '{print $3}' "$rulefile")
                if [ -n "$SUBNET" ] && [ -n "$MODE" ]; then
                    echo "  $SUBNET ($MODE${RESOLVERS:+, dns $RESOLVERS})"
                    /scripts/apply-rules.sh "$SUBNET" "$MODE" "$RESOLVERS" \
                        || echo "WARNING: replay of $rulefile failed" >&2
                fi
                ;;
        esac
    done
fi

mkdir -p "$(dirname "$READY_MARKER")"
: > "$READY_MARKER"
echo "=== Sandbox router ready ==="

# Keep running (accept docker exec calls)
exec sleep infinity
