# CoreDNS answers name lookups for Allowlist projects. Alpine's own coredns
# package is built without the `view` plugin, which tells the projects apart by
# their source range, so the upstream static binary is taken from the official
# image instead; pinned because an image tag is the only way to name it (1.11.3
# is the version the filter was measured with).
FROM coredns/coredns:1.11.3 AS coredns

FROM alpine:3.20

# nginx with the stream module (ssl_preread) is the Allowlist filter: it reads
# the name a client asks for (TLS server name, HTTP Host) and connects to that
# name itself.
RUN apk add --no-cache iptables conntrack-tools nginx nginx-mod-stream

COPY --from=coredns /coredns /usr/local/bin/coredns
COPY scripts/ /scripts/
RUN chmod +x /scripts/*.sh && mkdir -p /etc/sandbox/rules

ENTRYPOINT ["/scripts/entrypoint.sh"]
