#!/bin/sh
# filter-reload.sh [resolvers]
# Generate the Allowlist filter's config (nginx) and the resolver's (CoreDNS)
# from every allowlist range's list on the rules volume, then reload both, or
# start whichever is not running. Run by the entrypoint before its replay (no
# list yet: both start with nothing allowed), by apply-rules.sh for an
# allowlist range, and whenever a range stops being one (apply of another
# mode, remove-rules.sh, the host's purge).
#
# `resolvers` (comma-separated IPv4 literals, the host's `SANDBOX_DNS`) are the
# upstream both use to look names up; when absent, the ones recorded with an
# allowlist range are used. A reload keeps every open connection: nginx's old
# workers finish theirs, and CoreDNS swaps its config in place (SIGUSR1).
#
# Matching: a name is compared case-insensitively. An exact entry admits that
# name only (never its subdomains); `*.domain` admits every subdomain of the
# domain, never the domain itself. A range whose list is empty reaches nothing.
#
# Fail closed: a client of an allowlist range whose filter or resolver is not
# running is refused at once (its traffic is redirected to a port nothing
# answers on; nothing of it is forwarded).
set -e

. /scripts/rules-lib.sh

RESOLVERS="${1:-}"

# The ranges that are allowlist ranges: those with a list on the volume.
lists=""
for f in "$RULES_DIR"/*"$ALLOWLIST_SUFFIX"; do
    [ -f "$f" ] || continue
    key="$(basename "$f" "$ALLOWLIST_SUFFIX")"
    # the record's key: the range with / as _ (rulefile_for)
    case "$key" in
        *[!0-9._]*|"") echo "filter-reload.sh: skipping $f (not a range's list)" >&2; continue ;;
    esac
    if ! valid_allowlist "$f"; then
        echo "filter-reload.sh: skipping $f (an entry is not a host name or *.domain)" >&2
        continue
    fi
    lists="$lists $f"
    if [ -z "$RESOLVERS" ]; then
        RESOLVERS="$(file_resolvers "$(echo "$key" | tr '_' '/')" || true)"
    fi
done

mkdir -p "$FILTER_DIR"
NGINX_CONF="$FILTER_DIR/nginx.conf"
COREFILE="$FILTER_DIR/Corefile"
NGINX_PID="$FILTER_DIR/nginx.pid"
COREDNS_PID="$FILTER_DIR/coredns.pid"
UPSTREAM="$(echo "$RESOLVERS" | tr ',' ' ')"
if [ -n "$lists" ] && [ -z "$UPSTREAM" ]; then
    echo "filter-reload.sh: no resolvers to look the listed names up with" >&2
    exit 1
fi

# One awk program writes both files from the lists (file name = the range's
# key). Entries were validated above, so the only character a regex needs
# escaped is the dot.
# shellcheck disable=SC2086
awk -v tls="$FILTER_TLS_PORT" -v http="$FILTER_HTTP_PORT" -v dns="$FILTER_DNS_PORT" \
    -v up="$UPSTREAM" -v nginx_conf="$NGINX_CONF.tmp" -v corefile="$COREFILE.tmp" \
    -v suffix="$ALLOWLIST_SUFFIX" -v pidfile="$NGINX_PID" '
function rx(name) { gsub(/\./, "\\.", name); return name }
function key_of(path,   k) { k = path; sub(/.*\//, "", k); sub(suffix "$", "", k); return k }
# whether a *. entry of range k admits every name ending in "." name
function covered(k, name,   i, w) {
    for (i = 1; i <= nw[k]; i++) {
        w = wild[k, i]
        if (length(name) > length(w) && substr(name, length(name) - length(w)) == "." w) return 1
    }
    return 0
}
FNR == 1 {
    k = key_of(FILENAME); nk++; keys[nk] = k
    cidr = k; sub(/_/, "/", cidr); cidrs[k] = cidr
    tag = "r" k; gsub(/[._]/, "_", tag); tags[k] = tag
}
NF {
    e = $1
    if (e ~ /^\*\./) { z = substr(e, 3); alt = "(?:[a-z0-9-]+\\.)+" rx(z); sub_ok[k, z] = 1; nw[k]++; wild[k, nw[k]] = z }
    else { z = e; alt = rx(z); apex_ok[k, z] = 1 }
    if (nalt[k]++) alts[k] = alts[k] "|" alt
    else alts[k] = alt
    if (!seen[k, z]++) { nz[k]++; zone[k, nz[k]] = z }
}
END {
    # --- nginx ---
    o = nginx_conf
    print "load_module /usr/lib/nginx/modules/ngx_stream_module.so;" > o
    print "user nginx;" > o
    print "pid " pidfile ";" > o
    print "error_log stderr warn;" > o
    print "events {}" > o
    for (s = 0; s < 2; s++) {
        print (s == 0 ? "stream {" : "http {") > o
        if (up != "") print "  resolver " up " ipv6=off;" > o
        print "  access_log off;" > o
        # the range a client is in, by its own source address
        print (s == 0 ? "  geo $remote_addr $rs_range {" : "  geo $rs_range {") > o
        print "    default \"\";" > o
        for (i = 1; i <= nk; i++) print "    " cidrs[keys[i]] " " tags[keys[i]] ";" > o
        print "  }" > o
        if (s == 0) {
            # a listed name: connect to that name (never to the address the
            # client aimed at); anything else: 127.0.0.1:9, where nothing
            # listens (the discard port), so the connection is refused at once
            print "  map \"$rs_range $ssl_preread_server_name\" $rs_upstream {" > o
            print "    default 127.0.0.1:9;" > o
            for (i = 1; i <= nk; i++) if (nalt[keys[i]])
                print "    \"~*^" tags[keys[i]] " (" alts[keys[i]] ")$\" $ssl_preread_server_name:443;" > o
            print "  }" > o
            print "  server {" > o
            print "    listen " tls ";" > o
            print "    ssl_preread on;" > o
            print "    proxy_pass $rs_upstream;" > o
            print "  }" > o
        } else {
            print "  map \"$rs_range $host\" $rs_allowed {" > o
            print "    default 0;" > o
            for (i = 1; i <= nk; i++) if (nalt[keys[i]])
                print "    \"~*^" tags[keys[i]] " (" alts[keys[i]] ")$\" 1;" > o
            print "  }" > o
            print "  server {" > o
            print "    listen " http " default_server;" > o
            print "    location / {" > o
            print "      if ($rs_allowed = 0) { return 403 \"not on this project'\''s allowlist: $host\\n\"; }" > o
            print "      proxy_pass http://$host$request_uri;" > o
            print "      proxy_set_header Host $http_host;" > o
            print "      proxy_http_version 1.1;" > o
            print "      proxy_buffering off;" > o
            print "      proxy_request_buffering off;" > o
            # no cap on what a client sends (an upload): nginx would refuse
            # bodies over 1 MiB by default, which no allowed site asked for
            print "      client_max_body_size 0;" > o
            print "    }" > o
            print "  }" > o
        }
        print "}" > o
    }
    close(o)
    # --- CoreDNS: one block per range and zone, chosen by the client range ---
    c = corefile
    printf "" > c
    for (i = 1; i <= nk; i++) {
        k = keys[i]
        for (j = 1; j <= nz[k]; j++) {
            z = zone[k, j]
            print z ":" dns " {" > c
            print "    view " tags[k] "_" j " {" > c
            print "        expr incidr(client_ip(), '\''" cidrs[k] "'\'')" > c
            print "    }" > c
            # an exact entry: its subdomains get no such name, and a *. entry:
            # the domain itself gets none, unless another entry of the range
            # admits them (CoreDNS answers from the most specific zone, so
            # this block alone decides for every name under it)
            if (!sub_ok[k, z] && !covered(k, z)) {
                print "    template ANY ANY {" > c
                print "        match \"(?i)\\." rx(z) "\\.$\"" > c
                print "        rcode NXDOMAIN" > c
                print "        fallthrough" > c
                print "    }" > c
            }
            if (!apex_ok[k, z] && !covered(k, z)) {
                print "    template ANY ANY {" > c
                print "        match \"(?i)^" rx(z) "\\.$\"" > c
                print "        rcode NXDOMAIN" > c
                print "        fallthrough" > c
                print "    }" > c
            }
            print "    forward . " up > c
            print "}" > c
        }
    }
    # everything else, from anyone: no such name
    print ".:" dns " {" > c
    print "    template ANY ANY {" > c
    print "        rcode NXDOMAIN" > c
    print "    }" > c
    print "}" > c
    close(c)
}' $lists /dev/null

nginx -t -q -c "$NGINX_CONF.tmp" \
    || { echo "filter-reload.sh: the generated filter config was refused" >&2; exit 1; }
mv "$NGINX_CONF.tmp" "$NGINX_CONF"
mv "$COREFILE.tmp" "$COREFILE"

running() {  # <pidfile>
    [ -s "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null
}

# Both write to the router's own log (the output of its first process): this
# script also runs under `docker exec`, whose output stream ends with it, and
# a daemon left writing to it would die on the closed pipe.
LOG=/proc/1/fd/2

if running "$NGINX_PID"; then
    nginx -c "$NGINX_CONF" -s reload 2>>"$LOG"
else
    nginx -c "$NGINX_CONF" 2>>"$LOG"
fi

if running "$COREDNS_PID"; then
    kill -USR1 "$(cat "$COREDNS_PID")"
else
    rm -f "$COREDNS_PID"
    # -pidfile is how a reload finds it; CoreDNS writes it once it serves
    coredns -conf "$COREFILE" -pidfile "$COREDNS_PID" -quiet >>"$LOG" 2>&1 &
    waited=0
    until running "$COREDNS_PID"; do
        if [ "$waited" -ge "$FILTER_START_WAIT_S" ]; then
            echo "filter-reload.sh: the resolver did not start within ${FILTER_START_WAIT_S}s" >&2
            exit 1
        fi
        sleep 1
        waited=$((waited + 1))
    done
fi
