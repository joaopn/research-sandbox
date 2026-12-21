---
title: Egress modes
parent: User guide
nav_order: 17
---
# Egress modes

Open or Locked is set at `project create` time with `--egress`, or in the **Security** box of the New Project window's folded **Settings** (one badge per mode, **Open** or **Locked**, each with a line on what it allows). The `research` workflow defaults to the operator's configured default (`DEFAULT_EGRESS` in `.env`, `open` unless changed); every other shipped workflow defaults to `locked`.

| Mode | rs-router behavior |
|---|---|
| `open` | Private and tailnet addresses blocked (the host's own LAN, other Docker networks, your Tailscale network); all other outbound allowed. Sensible for research workloads that need pip, apt, package downloads. |
| `locked` | Only TCP/80, TCP/443 and DNS (UDP/TCP 53) to the resolvers configured in `SANDBOX_DNS`; no ICMP; everything else dropped. Use when the project shouldn't egress to anything but HTTPS web traffic. |
| `allowlist` | Only the hosts on the project's own list, over TCP/443 and TCP/80; name lookups answered by the router for listed names only; everything else dropped (UDP/443 and every other port included). Set after create, never at create. |

In every mode the router drops private addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) (MCP servers there are reached through the shared MCP gateway), but it filters only traffic routed through it: a project's root can route around it, and the host answers at the project's bridge gateway. Two firewall rules the operator applies on the host close both paths; see [Security: host hardening](../SECURITY.md#-host-hardening-operator-applied).

To change the egress after creation, open the project's ⚙ window, go to the Project tab, pick the mode in the **Security** box of the Egress row and click Change (or `project update --egress open|locked|allowlist`). The change takes effect at once, whether the project is running or stopped, and nothing restarts. Switching to `locked` or `allowlist` cuts the connections the project has open through the router: web traffic reconnects by itself, any other connection (a VPN, SSH on port 22, a database on another port) stops.

## The allowlist

A project on the allowlist reaches only the hosts you list for it. Each entry is an exact host name (`pypi.org`, which allows that name and none of its subdomains) or `*.` and a domain (`*.pythonhosted.org`, which allows every subdomain and not the domain itself). Names are matched without regard to case; an address, a port, a path or a scheme is refused. A host name allows the whole site: `github.com` allows every repository on GitHub.

Switch a project to the allowlist with its list:

```
research project update <name> --egress allowlist --allow pypi.org --allow files.pythonhosted.org
```

The list you give replaces the saved one. `--egress allowlist` without `--allow` uses the project's saved list; a project with no saved list gets an empty one and reaches no host at all (the update says so). To change the list, run the same command with the whole new list. The switch takes effect at once, running or stopped, nothing restarts, and it cuts the connections the project has open, as the switch to `locked` does. The ⚙ window's Egress row shows `allowlist` for such a project; its Change button switches it back to Open or Locked, and the saved list is kept for the next switch to the allowlist.

What the project sees: an https or http request to a listed host works with no setting inside the project (pip, git over https, apt, `docker pull` inside the project, curl), and so does every container the project starts. A name that is not on the list does not resolve, whichever resolver the program asks; a connection with no host name (https to a bare address) is refused; SSH and every other port are dropped. The filter reads the name the program asks for and connects to that name itself, so a program that sends a listed name to another site's address reaches the listed site.

The list is kept on the host, in `~/.research-sandbox/egress/<project>.allowlist`, outside the project, so nothing inside the project can change it. Destroying the project removes it.

Hosts some common tools need: pip `pypi.org` and `files.pythonhosted.org`; git over https to GitHub `github.com`; apt on Debian `deb.debian.org`; `docker pull` from Docker Hub `registry-1.docker.io`, `auth.docker.io`, `production.cloudfront.docker.com` and `production.cloudflare.docker.com`; Claude's API `api.anthropic.com`.
