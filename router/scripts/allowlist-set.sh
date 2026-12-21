#!/bin/sh
# allowlist-set.sh <subnet>
# Store a range's allowlist, read from stdin (one entry per line: an exact
# host name or `*.domain`, lower-case; nothing at all is an empty list), beside
# the range's record (rules-lib.sh allowfile_for). The host keeps the list and
# pushes it here before it applies the allowlist mode (apply-rules.sh reads
# it from here, and so does every replay). A list with any line that is not
# an entry is refused whole and the stored one is left as it was.
set -e

SUBNET="${1:-}"
if [ -z "$SUBNET" ]; then
    echo "Usage: allowlist-set.sh <subnet>  (entries on stdin)" >&2
    exit 1
fi

. /scripts/rules-lib.sh

ALLOWFILE="$(allowfile_for "$SUBNET")"
mkdir -p "$RULES_DIR"
# blank lines are dropped; anything else must be an entry
grep -v '^$' > "$ALLOWFILE.tmp" || true
if ! valid_allowlist "$ALLOWFILE.tmp"; then
    rm -f "$ALLOWFILE.tmp"
    echo "allowlist-set.sh: an entry for $SUBNET is not a host name or *.domain; nothing was stored" >&2
    exit 1
fi
mv "$ALLOWFILE.tmp" "$ALLOWFILE"
echo "Stored the allowlist of $SUBNET ($(grep -c . "$ALLOWFILE" || true) entries)"
