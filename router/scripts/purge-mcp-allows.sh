#!/bin/sh
# purge-mcp-allows.sh <subnet>
# Removes every per-MCP allow the router holds for a source subnet, with its
# record, and then every other FORWARD rule still keyed on that source (a rule
# whose record was lost, e.g. a kill between mcp-allow.sh's insert and its
# record write; any leftover egress rule), every nat PREROUTING and INPUT rule
# keyed on it (an allowlist range's redirects to the filter and its accepts
# there; its pinned allows and their redirect exemptions), and the range's
# stored allowlist, which the filter then forgets, pinned addresses and
# record of refused names.
#
# The HOST runs this over stdin (`docker exec -i rs-router sh -s -- <subnet>`,
# purge_router_range in cli/rscore.py): the bytes of the installed RS run
# whatever router image is up, so the copy the image carries under /scripts is
# never used. Hence self-contained: it sources nothing, and nothing in it may
# read stdin (stdin IS this script) — every read is redirected.
#
# Run at project destroy and before a network range is (re)used (project
# create, every review's rs-reviewer setup): an allow left on a range must
# never reach the next project docker hands that range to.
set -e

SUBNET="${1:-}"

if [ -z "$SUBNET" ]; then
    echo "Usage: purge-mcp-allows.sh <subnet>" >&2
    exit 1
fi

# Matched on the record's content (its first field is the subnet the host
# passed to mcp-allow.sh), never on the filename token. The record goes first:
# a kill after it leaves only a live rule, which no router restart replays.
# Both protocols' rules go, whatever the record's fourth field says (a record
# without one is TCP); the sweep below takes anything else on the range.
for f in /etc/sandbox/rules/mcp-*; do
    [ -f "$f" ] || continue
    read -r s ip port rest < "$f" || true
    [ "$s" = "$SUBNET" ] || continue
    rm -f "$f"
    if [ -n "$ip" ] && [ -n "$port" ]; then
        for proto in tcp udp; do
            while iptables -D FORWARD -s "$SUBNET" -d "$ip" -p "$proto" --dport "$port" -j ACCEPT 2>/dev/null; do :; done
        done
    fi
done

# The sweep. The listing is captured first and iterated from a here-document,
# never streamed into a loop that deletes (no pipe, no subshell: a failing
# delete exits the script non-zero under set -e). Word-split on purpose: RS
# rules carry no quoted arguments; set -f keeps the split from globbing.
# One pass per table and chain a rule of the range can sit in.
for spec in "filter FORWARD" "nat PREROUTING" "filter INPUT"; do
    table="${spec% *}"
    chain="${spec#* }"
    rules="$(iptables -t "$table" -S "$chain")"
    set -f
    while IFS= read -r line; do
        case "$line" in
            "-A $chain -s $SUBNET "*)
                iptables -t "$table" -D ${line#-A }
                ;;
        esac
    done <<EOF
$rules
EOF
    set +f
done

# Its stored pinned addresses (rules-lib.sh pinfile_for); their allows and
# redirect exemptions went with the sweep above.
rm -f "/etc/sandbox/rules/$(echo "$SUBNET" | tr '/' '_').pins"

# Its record of the names it was refused (rules-lib.sh blocked_file_for: on
# the /run tmpfs, under the range's key), so the next project on the range
# sees none of them. An older router has none.
rm -f "/run/rs-blocked/$(echo "$SUBNET" | tr '/' '_')"

# The range's stored allowlist (rules-lib.sh allowfile_for: the record's name
# plus .allowlist), so a range handed to the next project carries no list.
# The filter is reloaded without it when this router has one (an older image
# has no filter, and no list either).
ALLOWFILE="/etc/sandbox/rules/$(echo "$SUBNET" | tr '/' '_').allowlist"
if [ -f "$ALLOWFILE" ]; then
    rm -f "$ALLOWFILE"
    if [ -x /scripts/filter-reload.sh ]; then
        /scripts/filter-reload.sh </dev/null \
            || echo "WARNING: the filter could not drop $SUBNET's list" >&2
    fi
fi

echo "Purged $SUBNET"
