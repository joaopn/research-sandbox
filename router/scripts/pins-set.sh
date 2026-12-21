#!/bin/sh
# pins-set.sh <subnet>
# Store a range's pinned addresses, read from stdin (one `ADDRESS PORT` per
# line: an IPv4 address and a TCP port; nothing at all is none), beside the
# range's record (rules-lib.sh pinfile_for). The host resolves each pinned
# name and pushes the addresses here, right after the list and before it
# applies the allowlist mode (apply-rules.sh reads them from here, and so does
# every replay). A set with any line that is not a pinned address is refused
# whole and the stored one is left as it was.
set -e

SUBNET="${1:-}"
if [ -z "$SUBNET" ]; then
    echo "Usage: pins-set.sh <subnet>  (ADDRESS PORT lines on stdin)" >&2
    exit 1
fi

. /scripts/rules-lib.sh

PINFILE="$(pinfile_for "$SUBNET")"
mkdir -p "$RULES_DIR"
# blank lines are dropped; anything else must be a pinned address
grep -v '^$' > "$PINFILE.tmp" || true
if ! valid_pins "$PINFILE.tmp"; then
    rm -f "$PINFILE.tmp"
    echo "pins-set.sh: a pinned address for $SUBNET is not an IPv4 address and a port; nothing was stored" >&2
    exit 1
fi
mv "$PINFILE.tmp" "$PINFILE"
echo "Stored the pinned addresses of $SUBNET ($(grep -c . "$PINFILE" || true) entries)"
