---
title: Egress modes
parent: User guide
nav_order: 17
---
# Egress modes

The mode is set at `project create` time with `--egress` (`open`, `locked` or `allowlist`), or in the **Security** box of the New Project window's folded **Settings** (one badge per mode, **Open**, **Locked** or **Allowlist**, each with a line on what it allows; picking **Allowlist** shows the Allowlist under the badges, read-only). A project created without a choice is `locked`.

| Mode | rs-router behavior |
|---|---|
| `open` | Private and tailnet addresses blocked (the host's own LAN, other Docker networks, your Tailscale network); all other outbound allowed. Sensible for research workloads that need pip, apt, package downloads. |
| `locked` | Only TCP/80, TCP/443 and DNS (UDP/TCP 53) to the resolvers configured in `SANDBOX_DNS`; no ICMP; everything else dropped. Use when the project shouldn't egress to anything but HTTPS web traffic. |
| `allowlist` | Only the hosts on the Allowlist, over TCP/443 and TCP/80, plus any pinned address and port; name lookups answered by the router for listed names only; everything else dropped (UDP/443 and every other port included). |

In every mode the router drops private addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) (MCP servers there are reached through the shared MCP gateway). A project's network has no side on the host, so the router is the project's only way out: its root cannot route around it, and no host service answers on that network. No host firewall rule is needed; see [Security: host hardening](../SECURITY.md#-host-hardening-operator-applied).

To change the egress after creation, open the project's ⚙ window, pick the mode under **Egress** in its General section and click Change (or `project update --egress open|locked|allowlist`). The change takes effect at once, whether the project is running or stopped, and nothing restarts. RS keeps the mode in the project's record on the host, outside the workspace, and applies it again at every start. Switching to `locked` or `allowlist` cuts the connections the project has open through the router: web traffic reconnects by itself, any other connection (a VPN, SSH on port 22, a database on another port) stops.

## The Allowlist

The installation has one Allowlist, and every project on the `allowlist` egress reaches exactly the hosts on it. It comes with default values and you can edit it freely, including removing a host an agent needs.

Each line is one of:

- an exact host name (`pypi.org`, which allows that name and none of its subdomains);
- `*.` and a domain (`*.pythonhosted.org`, which allows every subdomain and not the domain itself);
- a pinned `host:port` (`github.com:22`), for traffic that carries no host name (below).

Names are matched without regard to case; an address, a path or a scheme is refused, and a pinned line names one host, never `*.domain`. A host name allows the whole site: `github.com` allows every repository on GitHub.

### The default values

Until you save a list of your own, the Allowlist holds:

| For | Hosts |
|---|---|
| Claude Code (its API, signing in, its model list and updates) | `api.anthropic.com`, `platform.claude.com`, `downloads.claude.ai` |
| pi (its version check and model lists) | `pi.dev` |
| GitHub (git over https, the API, archives, raw files and release downloads) | `github.com`, `api.github.com`, `codeload.github.com`, `*.githubusercontent.com` |
| PyPI (pip) | `pypi.org`, `files.pythonhosted.org` |
| conda (conda-forge and Anaconda's defaults) | `conda.anaconda.org`, `repo.anaconda.com` |
| npm | `registry.npmjs.org` |
| CRAN (R packages) | `cloud.r-project.org` |
| Debian (apt) | `deb.debian.org` |
| Ubuntu (apt) | `archive.ubuntu.com`, `security.ubuntu.com` |
| Docker Hub (`docker pull`) | `registry-1.docker.io`, `auth.docker.io`, `production.cloudfront.docker.com`, `production.cloudflare.docker.com` |
| Hugging Face (models and datasets) | `huggingface.co`, `*.hf.co` |

Each group is the list that was measured to work for that tool when nothing else was allowed. A pi model provider's own host is not among them: add it (for example `openrouter.ai` for an `openrouter/…` model).

### Editing it

In the browser: **Host → Defaults**, the **Allowlist** row; **Save** keeps your list, **Back to default** returns to the default values. From the command line:

```
research settings allowlist api.anthropic.com pypi.org '*.example.net' github.com:22
research settings allowlist default
```

The list you save replaces the whole Allowlist, the default values included: a saved list without `pypi.org` means pip no longer works in any allowlist project, and an empty list means they reach no host at all. A change reaches every allowlist project at once, running or stopped, without cutting its connections (a host taken off the list is refused for new connections; one already open stays until it closes). A project that could not get the change is named with the reason, and the others still get it. `research settings` shows the list and whether it is saved or the default values.

### Pinned entries: traffic with no host name

The filter decides by the host name a program asks for, and some traffic carries none: SSH to a git server, a database protocol. A pinned line, `host:port`, lets the projects reach that TCP port at the addresses the host name resolves to. The name is looked up on the RS host, not in a project, when the list is saved and at every push (a save, a switch to the allowlist, a create on it, a start of RS or of an allowlist project), and the addresses found last are shown with the line. A name that cannot be looked up, or resolves to a private or tailnet address, is refused, and a save with such a line changes nothing.

A pinned line is weaker than a host line: it allows anything at those addresses on that port, whatever site or service answers there (a shared hosting address serves many), and the addresses are those of the last push. Use it only for what has no host name, such as `github.com:22` for SSH to GitHub.

### Creating and switching

A project picks the mode only; the hosts come from the Allowlist.

```
research project create <name> --workflow sandbox --agent claude --egress allowlist
research project update <name> --egress allowlist
```

In the browser, pick **Allowlist**: in the New Project window's Security box, or under Egress in the ⚙ window's General section, followed by Change. Either shows the Allowlist under the badges, read-only, with a pointer to Host → Defaults, where it is edited. A project created this way is on the allowlist from its first moment. The switch takes effect at once, running or stopped, nothing restarts, and it cuts the connections the project has open, as the switch to `locked` does. The ⚙ window's Egress shows `allowlist` for such a project; its Change button switches it back to Open or Locked.

What the project sees: an https or http request to a listed host works with no setting inside the project (pip, git over https, apt, `docker pull` inside the project, curl), and so does every container the project starts. A name that is not on the list does not resolve, whichever resolver the program asks; a connection with no host name (https to a bare address) is refused; SSH and every other port are dropped unless a pinned line opens it. The filter reads the name the program asks for and connects to that name itself, so a program that sends a listed name to another site's address reaches the listed site.

The Allowlist is kept on the host in RS's settings file, outside every project, so nothing inside a project can change it.

### Blocked recently: finding a missing host

When something in an allowlist project fails because a host is not on the list, the ⚙ window shows which one. Beside the Allowlist, under the Egress of an allowlist project (General section), **Blocked recently** lists the names the router refused the project, newest first: each with how many attempts were refused, how long ago the last one was, and how it was asked for (DNS for a name lookup, TLS for https, HTTP for plain http). For example: `files.pythonhosted.org`, 14 attempts, 2 min ago, DNS, TLS. **Refresh** reads the list again; "Nothing was refused recently" means the router refused nothing, and a line saying the list could not be read (the router not running, for instance) is shown instead when it could not be read.

**Allow** beside a name adds exactly that name to the Allowlist and saves it, as Host → Defaults does: every allowlist project reaches it at once, and the name leaves the list. For a site that needs a whole domain, add `*.domain` in Host → Defaults instead. Refusals with no host name (https to a bare address, http without a Host header) are counted as "(no host name)" and have no Allow; a pinned `host:port` line in Host → Defaults is the way to allow traffic that carries no host name.

What a project does can make a row appear; only the operator, in the browser, turns it into an entry. The router keeps only the name, the count, the time and the kind, never a path or anything the program sent. The list is recent history: it keeps the last 200 names of each project, a restart of the router starts it empty, and switching the project to Open or Locked, or destroying it, clears it.
