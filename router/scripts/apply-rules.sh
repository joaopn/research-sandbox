#!/bin/sh
# apply-rules.sh <subnet> <locked|open|allowlist> [resolvers]
# Idempotent: deletes this subnet's existing rules (every shape this router ever
# emitted, see rules-lib.sh) before appending the new set, then records what was
# applied. `resolvers` is the comma-separated list of the project's configured
# DNS servers (validated IPv4 literals, the host's `SANDBOX_DNS`): under
# `locked`, 53 is open to those addresses only — a project can resolve names
# through its configured resolvers and nowhere else, and there is no ICMP
# accept (ICMP errors ride the established/related accept, so path-MTU and
# unreachables still work; echo does not). A locked record with no resolvers
# (one written before the resolvers were recorded) applies with no 53 rule at
# all and a warning: fail-closed, never a refusal — the entrypoint's replay
# must survive it, and `research start` re-applies every record with the
# configured resolvers right after.
#
# `allowlist`: the range reaches only the hosts on its list, through the filter
# and the resolver this router runs (filter-reload.sh). Its 443 and 80 (TCP)
# and 53 (UDP and TCP), whatever address they are aimed at, are redirected to
# them; everything else it sends is dropped (UDP 443 included). The list must
# already be stored (allowlist-set.sh, which the host runs first; every replay
# finds it there), and the resolvers are required: the filter and the resolver
# look the listed names up through them. Its pinned addresses, when stored
# (pins-set.sh), are the one direct way out: each `ADDRESS PORT` is accepted
# after the private-range drops and before the range's final drop, and
# exempted from the redirects so the filter never takes it. A range that
# stops being an allowlist one loses its stored list and pinned addresses,
# and the filter forgets it.
set -e

SUBNET="$1"
MODE="$2"
RESOLVERS="${3:-}"

if [ -z "$SUBNET" ] || [ -z "$MODE" ]; then
    echo "Usage: apply-rules.sh <subnet> <locked|open|allowlist> [resolvers]" >&2
    exit 1
fi
case "$MODE" in
    locked|open|allowlist) ;;
    *)
        echo "apply-rules.sh: mode must be locked, open or allowlist, got '$MODE'" >&2
        exit 1
        ;;
esac

. /scripts/rules-lib.sh

ALLOWFILE="$(allowfile_for "$SUBNET")"
PINFILE="$(pinfile_for "$SUBNET")"
# Refusals come before any rule is touched: the range keeps what it had.
if [ "$MODE" = "allowlist" ]; then
    if [ -z "$RESOLVERS" ]; then
        echo "apply-rules.sh: allowlist for $SUBNET needs the resolvers the filter looks names up with" >&2
        exit 1
    fi
    if [ ! -f "$ALLOWFILE" ]; then
        echo "apply-rules.sh: no allowlist is stored for $SUBNET" >&2
        exit 1
    fi
    if ! valid_allowlist "$ALLOWFILE"; then
        echo "apply-rules.sh: the stored allowlist of $SUBNET has a line that is not a host name or *.domain" >&2
        exit 1
    fi
    if [ -f "$PINFILE" ] && ! valid_pins "$PINFILE"; then
        echo "apply-rules.sh: the stored pinned addresses of $SUBNET have a line that is not an IPv4 address and a port" >&2
        exit 1
    fi
fi

# The record is left in place until the new set is fully applied (below).
delete_subnet_rules "$SUBNET" "$RESOLVERS"

# Block the private and tailnet destinations (every mode; see rules-lib.sh)
for r in $PRIVATE_RANGES; do
    iptables -A FORWARD -s "$SUBNET" -d "$r" -j DROP
done

if [ "$MODE" = "locked" ]; then
    # Allow only HTTP, HTTPS and DNS to the configured resolvers.
    iptables -A FORWARD -s "$SUBNET" -p tcp --dport 80 -j ACCEPT
    iptables -A FORWARD -s "$SUBNET" -p tcp --dport 443 -j ACCEPT
    if [ -z "$RESOLVERS" ]; then
        echo "WARNING: $SUBNET locked with no resolver list — no DNS rule applied; run \`research start\` to re-apply with the configured resolvers" >&2
    fi
    for r in $(echo "$RESOLVERS" | tr ',' ' '); do
        iptables -A FORWARD -s "$SUBNET" -d "$r" -p udp --dport 53 -j ACCEPT
        iptables -A FORWARD -s "$SUBNET" -d "$r" -p tcp --dport 53 -j ACCEPT
    done
    iptables -A FORWARD -s "$SUBNET" -j DROP
fi
# open mode: only PRIVATE_RANGES blocked, all other traffic falls through to default
# (which is DROP, but established/related is ACCEPTed, and new outbound needs
#  an explicit ACCEPT)

if [ "$MODE" = "open" ]; then
    iptables -A FORWARD -s "$SUBNET" -j ACCEPT
fi

if [ "$MODE" = "allowlist" ]; then
    # Nothing of the range is forwarded but its pinned addresses: what else
    # it may reach, it reaches through the filter and the resolver below,
    # which connect out themselves.
    if [ -f "$PINFILE" ]; then
        while read -r pin_addr pin_port; do
            [ -n "$pin_addr" ] || continue
            iptables -A FORWARD -s "$SUBNET" -d "$pin_addr" -p tcp --dport "$pin_port" \
                -m comment --comment "$PIN_COMMENT" -j ACCEPT
        done < "$PINFILE"
    fi
    iptables -A FORWARD -s "$SUBNET" -j DROP
    # The filter and the resolver learn this range's list first, so the
    # redirects never reach a filter that does not know it yet.
    /scripts/filter-reload.sh "$RESOLVERS"
    # A pinned address and port leaves as it is, never redirected (ahead of
    # the redirects; a no-op for ports the redirects do not take).
    if [ -f "$PINFILE" ]; then
        while read -r pin_addr pin_port; do
            [ -n "$pin_addr" ] || continue
            iptables -t nat -A PREROUTING -s "$SUBNET" -d "$pin_addr" -p tcp --dport "$pin_port" \
                -m comment --comment "$PIN_COMMENT" -j RETURN
        done < "$PINFILE"
    fi
    iptables -t nat -A PREROUTING -s "$SUBNET" -p tcp --dport 443 -j REDIRECT --to-ports "$FILTER_TLS_PORT"
    iptables -t nat -A PREROUTING -s "$SUBNET" -p tcp --dport 80 -j REDIRECT --to-ports "$FILTER_HTTP_PORT"
    iptables -t nat -A PREROUTING -s "$SUBNET" -p udp --dport 53 -j REDIRECT --to-ports "$FILTER_DNS_PORT"
    iptables -t nat -A PREROUTING -s "$SUBNET" -p tcp --dport 53 -j REDIRECT --to-ports "$FILTER_DNS_PORT"
    # The filter's ports answer this range's redirected traffic only (the
    # entrypoint drops everyone else there, on every router address).
    iptables -I INPUT 1 -s "$SUBNET" -p tcp --dport "$FILTER_TLS_PORT" -m conntrack --ctstate DNAT -j ACCEPT
    iptables -I INPUT 1 -s "$SUBNET" -p tcp --dport "$FILTER_HTTP_PORT" -m conntrack --ctstate DNAT -j ACCEPT
    iptables -I INPUT 1 -s "$SUBNET" -p udp --dport "$FILTER_DNS_PORT" -m conntrack --ctstate DNAT -j ACCEPT
    iptables -I INPUT 1 -s "$SUBNET" -p tcp --dport "$FILTER_DNS_PORT" -m conntrack --ctstate DNAT -j ACCEPT
else
    # Pinned addresses belong to the allowlist mode only: a stored set goes
    # (its rules went with delete_subnet_rules above), and so does its record
    # of refused names.
    rm -f "$PINFILE"
    blocked_forget "$SUBNET"
fi
if [ "$MODE" != "allowlist" ] && [ -f "$ALLOWFILE" ]; then
    # It was an allowlist range: its list goes, and the filter forgets it. A
    # filter that cannot reload keeps a list nothing reaches any more (the
    # redirects are gone): warned, never a refusal of the new mode.
    rm -f "$ALLOWFILE"
    /scripts/filter-reload.sh \
        || echo "WARNING: the filter could not drop $SUBNET's list" >&2
fi

# Record what was applied, atomically, only now that every rule is in.
RULEFILE="$(rulefile_for "$SUBNET")"
mkdir -p "$RULES_DIR"
if [ -n "$RESOLVERS" ] && [ "$MODE" != "open" ]; then
    echo "$SUBNET $MODE $RESOLVERS" > "$RULEFILE.tmp"
else
    echo "$SUBNET $MODE" > "$RULEFILE.tmp"
fi
mv "$RULEFILE.tmp" "$RULEFILE"

if [ "$MODE" != "open" ]; then
    echo "Applied $MODE rules for $SUBNET (dns: ${RESOLVERS:-none})"
else
    echo "Applied $MODE rules for $SUBNET"
fi
