#!/bin/sh
# rules-lib.sh — shared by apply-rules.sh, remove-rules.sh, reapply-rules.sh,
# allowlist-set.sh, pins-set.sh, filter-reload.sh and the entrypoint.
# Sourced, not executed. Busybox sh.
#
# A project's firewall record is /etc/sandbox/rules/<subnet with / as _>,
# one line: `SUBNET MODE [RESOLVERS]`, RESOLVERS comma-separated (locked and
# allowlist modes only; under allowlist the filter and the resolver use them
# upstream). The record names what was APPLIED, so removal deletes exactly that;
# a record without resolvers predates the resolver-pinned rules and replays
# with no 53 rule at all under locked (fail-closed until `research start`
# re-applies every record with the configured resolvers).
#
# Deleting rules never touches the record: apply-rules.sh writes the new record
# (temp + rename) only after every iptables call succeeded, so a record never
# names a set that was not fully applied when it was written (after a kill
# mid-apply the old record may name a set since deleted — fail-closed, redone
# by the next apply or reapply); remove-rules.sh removes it last.

RULES_DIR="/etc/sandbox/rules"
# Written by the entrypoint after its replay; the host waits for it before any
# rule call so a `research start` never interleaves with the boot replay. /run
# is a tmpfs (docker-compose.yml), so a restart never starts with a stale one.
READY_MARKER="/run/rs-router-ready"
# The ranges every mode drops: the private ones, and 100.64.0.0/10, the shared
# range Tailscale uses (the operator's tailnet). Config's resolver validation
# (cli/rscore.py PRIVATE_RESOLVER_RANGES) refuses the same ones plus loopback;
# keep the two in lockstep. The inner guard (container/supervisor/
# inner-guard.sh) drops the same ranges for a project's inner containers: the
# private ones for the neighbours a box reaches without crossing this router,
# and 100.64.0.0/10 so that a named allow on a project's range (mcp-allow.sh)
# never lets one of its inner containers reach a tailnet address.
PRIVATE_RANGES="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10"

rulefile_for() {  # <subnet> -> path of its record
    echo "$RULES_DIR/$(echo "$1" | tr '/' '_')"
}

# The Allowlist filter (nginx: TLS server name and HTTP Host) and resolver
# (CoreDNS) run inside this router and listen on ports of their own. An
# allowlist range's 443, 80 and 53 are redirected to them (nat PREROUTING), so
# the client keeps its own source address and the filter tells the ranges
# apart by it. Not 443, 80 or 53 themselves: the router must never answer as
# a web server or a resolver on its own addresses (and 53 would collide with
# Docker's embedded resolver behind 127.0.0.11), so a project that is not an
# allowlist one reaches nothing there. Read as 15000 + the service's port, and
# below Linux's ephemeral range (32768 and up), so no outgoing connection of
# the router ever holds one of them as its local port.
FILTER_TLS_PORT=15443
FILTER_HTTP_PORT=15080
FILTER_DNS_PORT=15053
# The configs generated from every allowlist range's list (filter-reload.sh):
# on the /run tmpfs, rebuilt at every apply and at every boot from the lists.
FILTER_DIR="/run/rs-filter"
# How long a start of the resolver may take to serve before it counts as
# failed. CoreDNS serves within a second (measured); ten covers a loaded host,
# and one that is not up by then has failed and is reported, not waited on.
FILTER_START_WAIT_S=10
# An allowlist range's list: one entry per line (an exact host name, or
# `*.domain` for its subdomains, lower-case), beside its record and keyed the
# same way. Written by allowlist-set.sh from what the host pushes; the host
# keeps the list itself and pushes it at every switch to allowlist.
ALLOWLIST_SUFFIX=".allowlist"

allowfile_for() {  # <subnet> -> path of its allowlist
    echo "$(rulefile_for "$1")$ALLOWLIST_SUFFIX"
}

# An allowlist range's pinned addresses (traffic with no host name, such as
# SSH): one `ADDRESS PORT` per line (an IPv4 address the host resolved a
# pinned name to, a TCP port), beside its record like the list. Written by
# pins-set.sh from what the host pushes; apply-rules.sh lets the range reach
# exactly those addresses on those ports, after the private-range drops and
# before the range's final drop (and past the filter's redirects, so a pinned
# 443 or 80 is not taken by the filter). Every such rule carries this
# comment, which is how the deletes below find them whatever the file says.
PINS_SUFFIX=".pins"
PIN_COMMENT="rs-allowlist-pin"

pinfile_for() {  # <subnet> -> path of its pinned addresses
    echo "$(rulefile_for "$1")$PINS_SUFFIX"
}

# A pinned line: an IPv4 address (four numbers to 255) and a port (1 to
# 65535), one space between. The host checks the same and more (public
# addresses only, cli/rscore.py resolve_pins); the router checks again
# because rules are made from these lines.
valid_pins() {  # <file> -> 0 when every line is a pinned address
    awk '
        $0 !~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+ [0-9]+$/ { bad = 1; exit }
        { k = split($1, o, "."); for (i = 1; i <= k; i++) if (o[i] + 0 > 255) { bad = 1; exit } }
        { if ($2 + 0 < 1 || $2 + 0 > 65535) { bad = 1; exit } }
        END { exit bad }
    ' "$1"
}

# Delete every pinned allow of a range (FORWARD) and its exemption from the
# redirects (nat PREROUTING), found by their comment. The listing is captured
# first and walked from a here-document (no pipe: no subshell); word-split on
# purpose (RS rules carry no quoted argument), set -f keeps it from globbing.
delete_pin_rules() {  # <subnet>
    for pin_spec in "filter FORWARD" "nat PREROUTING"; do
        pin_table="${pin_spec% *}"
        pin_chain="${pin_spec#* }"
        pin_rules="$(iptables -t "$pin_table" -S "$pin_chain" 2>/dev/null)" || continue
        set -f
        while IFS= read -r pin_line; do
            case "$pin_line" in
                "-A $pin_chain -s $1 "*"--comment $PIN_COMMENT "*)
                    iptables -t "$pin_table" -D ${pin_line#-A } 2>/dev/null || :
                    ;;
            esac
        done <<PINS_EOF
$pin_rules
PINS_EOF
        set +f
    done
}

# An entry: an exact DNS host name (letters, digits and hyphens, labels of 1
# to 63 characters, DNS's own limits) or `*.` followed by one, lower-case. The
# host validates the same way (cli/rscore.py allowlist_entry); the router
# checks again because the configs are generated from these lines.
valid_allowlist() {  # <file> -> 0 when every line is an entry
    awk '
        $0 !~ /^(\*\.)?[a-z0-9-]+(\.[a-z0-9-]+)*$/ { bad = 1; exit }
        { n = $0; sub(/^\*\./, "", n); if (length(n) > 253) { bad = 1; exit } }
        { k = split(n, l, "."); for (i = 1; i <= k; i++) if (length(l[i]) > 63) { bad = 1; exit } }
        END { exit bad }
    ' "$1"
}

file_resolvers() {  # <subnet> -> the RESOLVERS field of its record, if any
    f="$(rulefile_for "$1")"
    [ -f "$f" ] && awk '{print $3}' "$f"
}

# Delete every rule this router ever emitted for a subnet (FORWARD, and an
# allowlist range's nat PREROUTING redirects, INPUT accepts and pinned
# allows with their redirect exemptions): the legacy
# shapes (the pre-resolver bare 53 and ICMP accepts included, so an upgrade
# cleans them) and the per-resolver shapes for the union of the record's
# resolvers and the ones passed (what is about to be applied). Literal on
# purpose: a generic "every rule with this source" scan would also take the
# per-MCP allows, which live in their own records and must survive an apply
# or reapply. The host takes them separately at destroy and before a range is
# reused (purge-mcp-allows.sh).
delete_subnet_rules() {  # <subnet> [resolvers]
    s="$1"
    for r in $PRIVATE_RANGES; do
        while iptables -D FORWARD -s "$s" -d "$r" -j DROP 2>/dev/null; do :; done
    done
    while iptables -D FORWARD -s "$s" -p icmp -j ACCEPT 2>/dev/null; do :; done
    while iptables -D FORWARD -s "$s" -p tcp --dport 80 -j ACCEPT 2>/dev/null; do :; done
    while iptables -D FORWARD -s "$s" -p tcp --dport 443 -j ACCEPT 2>/dev/null; do :; done
    while iptables -D FORWARD -s "$s" -p udp --dport 53 -j ACCEPT 2>/dev/null; do :; done
    while iptables -D FORWARD -s "$s" -p tcp --dport 53 -j ACCEPT 2>/dev/null; do :; done
    for r in $(printf '%s,%s' "$(file_resolvers "$s")" "${2:-}" | tr ',' ' '); do
        while iptables -D FORWARD -s "$s" -d "$r" -p udp --dport 53 -j ACCEPT 2>/dev/null; do :; done
        while iptables -D FORWARD -s "$s" -d "$r" -p tcp --dport 53 -j ACCEPT 2>/dev/null; do :; done
    done
    while iptables -D FORWARD -s "$s" -j DROP 2>/dev/null; do :; done
    while iptables -D FORWARD -s "$s" -j ACCEPT 2>/dev/null; do :; done
    # allowlist: the redirects to the filter and the resolver, and the INPUT
    # accepts that let the range (and only redirected traffic of it) reach them
    while iptables -t nat -D PREROUTING -s "$s" -p tcp --dport 443 -j REDIRECT --to-ports "$FILTER_TLS_PORT" 2>/dev/null; do :; done
    while iptables -t nat -D PREROUTING -s "$s" -p tcp --dport 80 -j REDIRECT --to-ports "$FILTER_HTTP_PORT" 2>/dev/null; do :; done
    while iptables -t nat -D PREROUTING -s "$s" -p udp --dport 53 -j REDIRECT --to-ports "$FILTER_DNS_PORT" 2>/dev/null; do :; done
    while iptables -t nat -D PREROUTING -s "$s" -p tcp --dport 53 -j REDIRECT --to-ports "$FILTER_DNS_PORT" 2>/dev/null; do :; done
    while iptables -D INPUT -s "$s" -p tcp --dport "$FILTER_TLS_PORT" -m conntrack --ctstate DNAT -j ACCEPT 2>/dev/null; do :; done
    while iptables -D INPUT -s "$s" -p tcp --dport "$FILTER_HTTP_PORT" -m conntrack --ctstate DNAT -j ACCEPT 2>/dev/null; do :; done
    while iptables -D INPUT -s "$s" -p udp --dport "$FILTER_DNS_PORT" -m conntrack --ctstate DNAT -j ACCEPT 2>/dev/null; do :; done
    while iptables -D INPUT -s "$s" -p tcp --dport "$FILTER_DNS_PORT" -m conntrack --ctstate DNAT -j ACCEPT 2>/dev/null; do :; done
    # allowlist: the pinned addresses' allows and their redirect exemptions
    delete_pin_rules "$s"
}

sorted_list() {  # <comma list> -> the same addresses, sorted, comma-joined
    echo "$1" | tr ',' '\n' | grep . | sort | tr '\n' ',' | sed 's/,$//'
}
