#!/bin/sh
# blocked-record.sh — the refusal recorder. Started by filter-reload.sh (only
# when not already running) before the filter and the resolver, so it runs
# whenever they do; it runs until the router stops.
#
# Every BLOCKED_FOLD_S it folds the refusal lines appended to BLOCKED_RAW since
# its last fold into the per-range records (rules-lib.sh, "The names an
# allowlist range was refused"). Each line is attributed by the client's
# address to the allowlist range it is in (the ranges with a list stored);
# a line of no allowlist range is dropped. A name is lower-cased and loses a
# final dot; one that cannot be an Allowlist entry (an empty server name or
# Host, an underscore, an over-long label) is counted under BLOCKED_NO_NAME.
# A record keeps its BLOCKED_NAMES_MAX newest names. Lines that are not
# refusals (the resolver's own warnings share its output) go to the router's
# log.
#
# It starts at the raw file's current end: what was refused while no recorder
# ran is not counted (that only happens after one died, which the next filter
# reload notices and restarts it).
set -u

. /scripts/rules-lib.sh

mkdir -p "$BLOCKED_DIR"
: >> "$BLOCKED_RAW"
echo $$ > "$BLOCKED_RECORDER_PID"

fold() {  # <from byte> <to byte>
    ranges=""
    for f in "$RULES_DIR"/*"$ALLOWLIST_SUFFIX"; do
        [ -f "$f" ] || continue
        k="$(basename "$f" "$ALLOWLIST_SUFFIX")"
        case "$k" in *[!0-9._]*|"") continue ;; esac
        ranges="$ranges $k"
    done
    touched="$(tail -c +"$(( $1 + 1 ))" "$BLOCKED_RAW" | head -c "$(( $2 - $1 ))" | awk \
        -v ranges="$ranges" -v now="$(date +%s)" -v dir="$BLOCKED_DIR" \
        -v noname="$BLOCKED_NO_NAME" -v logf=/proc/1/fd/2 '
function ipnum(a,   o) {
    if (a !~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/) return -1
    split(a, o, ".")
    return ((o[1] * 256 + o[2]) * 256 + o[3]) * 256 + o[4]
}
function range_of(a,   n, i, d) {
    n = ipnum(a)
    if (n < 0) return ""
    for (i = 1; i <= nr; i++) {
        d = 2 ^ (32 - rlen[i])
        if (int(n / d) == int(rnet[i] / d)) return rkey[i]
    }
    return ""
}
function clean(name,   l, k, i) {
    name = tolower(name)
    sub(/\.$/, "", name)
    if (name !~ /^[a-z0-9-]+(\.[a-z0-9-]+)*$/ || length(name) > 253) return noname
    k = split(name, l, ".")
    for (i = 1; i <= k; i++) if (length(l[i]) > 63) return noname
    return name
}
function addkinds(old, new,   s, out) {
    s = "," old "," new ","
    out = ""
    if (index(s, ",DNS,")) out = out ",DNS"
    if (index(s, ",HTTP,")) out = out ",HTTP"
    if (index(s, ",TLS,")) out = out ",TLS"
    return substr(out, 2)
}
BEGIN {
    nr = 0
    k = split(ranges, rs, " ")
    for (i = 1; i <= k; i++) {
        c = rs[i]; split(c, p, "_")
        if (ipnum(p[1]) < 0 || p[2] !~ /^[0-9]+$/ || p[2] + 0 > 32) continue
        nr++; rkey[nr] = c; rnet[nr] = ipnum(p[1]); rlen[nr] = p[2] + 0
    }
}
{
    # the resolver: "[INFO] ADDRESS DNS NAME" (no time: now); the filter:
    # "SECONDS.MS ADDRESS TLS|HTTP NAME" (an empty name is "-")
    if ($1 == "[INFO]" && NF == 4 && $3 == "DNS") { t = now; a = $2; kind = $3; name = $4 }
    else if ($1 ~ /^[0-9]+(\.[0-9]+)?$/ && ($3 == "TLS" || $3 == "HTTP") && NF >= 3) {
        t = int($1); a = $2; kind = $3; name = (NF == 4 ? $4 : "")
    } else { print > logf; next }
    r = range_of(a)
    if (r == "") next
    name = clean(name)
    id = r SUBSEP name
    if (!(id in cnt)) { names[r] = names[r] SUBSEP name; touched[r] = 1 }
    cnt[id]++
    if (t > last[id]) last[id] = t
    kinds[id] = addkinds(kinds[id], kind)
}
END {
    for (r in touched) {
        f = dir "/" r
        # the record so far: its names merged with the new attempts
        while ((getline line < f) > 0) {
            split(line, x, " ")
            id = r SUBSEP x[1]
            if (id in cnt) {
                cnt[id] += x[2]
                if (x[3] > last[id]) last[id] = x[3]
                kinds[id] = addkinds(kinds[id], x[4])
            } else {
                print line > (f ".new")
            }
        }
        close(f)
        n = split(substr(names[r], 2), nm, SUBSEP)
        for (i = 1; i <= n; i++) {
            id = r SUBSEP nm[i]
            print nm[i], cnt[id], last[id], kinds[id] > (f ".new")
        }
        close(f ".new")
        print r
    }
}')"
    for r in $touched; do
        new="$BLOCKED_DIR/$r.new"
        # newest first, the oldest past the bound dropped; a range that
        # stopped being an allowlist one meanwhile keeps no record
        if [ -f "$RULES_DIR/$r$ALLOWLIST_SUFFIX" ]; then
            sort -k3,3nr -k1,1 "$new" | head -n "$BLOCKED_NAMES_MAX" > "$new.sorted" \
                && mv "$new.sorted" "$BLOCKED_DIR/$r"
        fi
        rm -f "$new" "$new.sorted"
    done
}

off="$(wc -c < "$BLOCKED_RAW")"
while :; do
    size="$(wc -c < "$BLOCKED_RAW")"
    [ "$size" -ge "$off" ] || off=0
    if [ "$size" -gt "$off" ]; then
        fold "$off" "$size" || echo "blocked-record.sh: a fold failed" >&2
        off="$size"
        if [ "$off" -ge "$BLOCKED_RAW_MAX" ]; then
            : > "$BLOCKED_RAW"
            off=0
        fi
    fi
    sleep "$BLOCKED_FOLD_S"
done
