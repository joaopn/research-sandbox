#!/usr/bin/env bash
# inner-fence.sh — holds back every container of the project's INNER docker
# daemon until the project's egress route and the inner guard are in place.
#
# The inner daemon restarts kept containers the moment it starts, and the inner
# guard (inner-guard.sh) needs the default route, which the host adds only
# after the project container has started. So the entrypoint runs `up` before it
# starts the daemon, and the host runs `lift` once it has seen the guard in
# place.
#
#   RS-INNER-FENCE     jumped from DOCKER-USER (FORWARD): drops everything.
#   RS-INNER-FENCE-IN  jumped from INPUT: lets loopback and replies through and
#                      drops the rest, so nothing reaches the project container
#                      itself either.
#
# The position of a jump in its chain does not matter: the guard inserts its
# own jumps above these, and its chains only return or drop.
#
# Usage: rs-inner-fence up | lift   (each may be repeated)
# Exit codes: 0 done; anything else: not done (the reason is on stderr).

set -euo pipefail

# The inner guard's lock and its wait (LOCKSTEP: inner-guard.sh, which has the
# reasoning), so a fence run and a guard run never interleave.
LOCK="/dev/shm/rs-inner-guard.lock"
LOCK_WAIT_S="${RS_INNER_GUARD_LOCK_WAIT_S:-30}"
FWD_CHAIN="RS-INNER-FENCE"
IN_CHAIN="RS-INNER-FENCE-IN"

VERB="${1:-}"
if [[ "$VERB" != "up" && "$VERB" != "lift" ]]; then
    echo "usage: rs-inner-fence up|lift" >&2
    exit 1
fi

if [[ -z "${RS_INNER_FENCE_LOCKED:-}" ]]; then
    rc=0
    env RS_INNER_FENCE_LOCKED=1 flock -w "$LOCK_WAIT_S" "$LOCK" "$0" "$VERB" || rc=$?
    [[ "$rc" == 0 ]] || echo "inner-fence: '$VERB' failed (exit $rc)" >&2
    exit "$rc"
fi

# One read of the rules: a failed read ends the run here, so it is never taken
# for "no fence".
RULES="$(sudo iptables -S)"
has() { grep -qxF -e "$1" <<< "$RULES"; }

if [[ "$VERB" == "up" ]]; then
    # Docker keeps a DOCKER-USER chain it finds, with its rules.
    has "-N DOCKER-USER" || sudo iptables -N DOCKER-USER
    # Both chains in one transaction, filled before anything jumps to them.
    sudo iptables-restore --noflush <<EOF
*filter
:${FWD_CHAIN} - [0:0]
:${IN_CHAIN} - [0:0]
-A ${FWD_CHAIN} -j DROP
-A ${IN_CHAIN} -i lo -j RETURN
-A ${IN_CHAIN} -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
-A ${IN_CHAIN} -j DROP
COMMIT
EOF
    has "-A DOCKER-USER -j ${FWD_CHAIN}" || sudo iptables -I DOCKER-USER 1 -j "$FWD_CHAIN"
    has "-A INPUT -j ${IN_CHAIN}" || sudo iptables -I INPUT 1 -j "$IN_CHAIN"
    echo "inner-fence: up"
else
    ! has "-A DOCKER-USER -j ${FWD_CHAIN}" || sudo iptables -D DOCKER-USER -j "$FWD_CHAIN"
    ! has "-A INPUT -j ${IN_CHAIN}" || sudo iptables -D INPUT -j "$IN_CHAIN"
    for chain in "$FWD_CHAIN" "$IN_CHAIN"; do
        if has "-N ${chain}"; then
            sudo iptables -F "$chain"
            sudo iptables -X "$chain"
        fi
    done
    echo "inner-fence: lifted"
fi
