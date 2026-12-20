---
title: Egress modes
parent: User guide
nav_order: 17
---
# Egress modes

Set at `project create` time with `--egress`, or in the create form. The `research` workflow defaults to the operator's configured default (`DEFAULT_EGRESS` in `.env`, `open` unless changed); every other shipped workflow defaults to `locked`.

| Mode | rs-router behavior |
|---|---|
| `open` | Private and tailnet addresses blocked (the host's own LAN, other Docker networks, your Tailscale network); all other outbound allowed. Sensible for research workloads that need pip, apt, package downloads. |
| `locked` | Only TCP/80, TCP/443 and DNS (UDP/TCP 53) to the resolvers configured in `SANDBOX_DNS`; no ICMP; everything else dropped. Use when the project shouldn't egress to anything but HTTPS web traffic. |

In both modes the router drops private addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10), except the address and port of an MCP server granted to the project, but it filters only traffic routed through it: a project's root can route around it, and the host answers at the project's bridge gateway. Two firewall rules the operator applies on the host close both paths; see [Security: host hardening](../SECURITY.md#-host-hardening-operator-applied).

In a research project, `--inner-firewall` (off by default) adds a limit of its own in either mode. It drops every connection an analysis worker opens out of the project's inner network, the internet included, except to the shared MCP gateway (TCP 8888). Role services, boxes and the mcp-proxy keep their own connections. Calls to the mcp-proxy stay inside the inner network, so the firewall does not limit which of the project's MCP servers a worker can call.

To change the egress after creation, open the project's ⚙ window, go to the Project tab, choose the mode under Egress and click Change (or `project update --egress open|locked`). The change takes effect at once, whether the project is running or stopped, and nothing restarts. Switching to `locked` cuts the connections the project has open: web traffic and granted MCP servers reconnect by themselves, any other connection (a VPN, SSH on port 22, a database on another port) stops.
