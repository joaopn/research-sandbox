#!/bin/sh
# blocked-names.sh <subnet>
# Print the names an allowlist range was refused, recently (rules-lib.sh,
# "The names an allowlist range was refused"): one line per distinct name,
# `NAME ATTEMPTS LAST KINDS`, newest first. NAME is lower-case, or
# BLOCKED_NO_NAME for refusals with no usable name; LAST is epoch seconds;
# KINDS is comma-joined from DNS, HTTP and TLS. Nothing at all when nothing
# was refused, or when the range is not an allowlist one. Read-only.
set -e

SUBNET="${1:-}"
case "$SUBNET" in
    */*) ;;
    *) echo "Usage: blocked-names.sh <subnet>" >&2; exit 1 ;;
esac
case "$SUBNET" in
    *[!0-9./]*) echo "blocked-names.sh: '$SUBNET' is not an address range" >&2; exit 1 ;;
esac

. /scripts/rules-lib.sh

f="$(blocked_file_for "$SUBNET")"
if [ -f "$f" ] && [ -f "$(allowfile_for "$SUBNET")" ]; then
    cat "$f"
fi
