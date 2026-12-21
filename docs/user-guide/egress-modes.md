---
title: Egress modes
parent: User guide
nav_order: 17
---
# Egress modes

The mode is set at `project create` time with `--egress` (`open`, `locked` or `allowlist`), or Open or Locked in the **Security** box of the New Project window's folded **Settings** (one badge per mode, **Open** or **Locked**, each with a line on what it allows). The `research` workflow defaults to the operator's configured default (`DEFAULT_EGRESS` in `.env`, `open` unless changed); every other shipped workflow defaults to `locked`.

| Mode | rs-router behavior |
|---|---|
| `open` | Private and tailnet addresses blocked (the host's own LAN, other Docker networks, your Tailscale network); all other outbound allowed. Sensible for research workloads that need pip, apt, package downloads. |
| `locked` | Only TCP/80, TCP/443 and DNS (UDP/TCP 53) to the resolvers configured in `SANDBOX_DNS`; no ICMP; everything else dropped. Use when the project shouldn't egress to anything but HTTPS web traffic. |
| `allowlist` | Only the hosts on the project's list, over TCP/443 and TCP/80, plus any pinned address and port; name lookups answered by the router for listed names only; everything else dropped (UDP/443 and every other port included). |

In every mode the router drops private addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) (MCP servers there are reached through the shared MCP gateway), but it filters only traffic routed through it: a project's root can route around it, and the host answers at the project's bridge gateway. Two firewall rules the operator applies on the host close both paths; see [Security: host hardening](../SECURITY.md#-host-hardening-operator-applied).

To change the egress after creation, open the project's ⚙ window, go to the Project tab, pick the mode in the **Security** box of the Egress row and click Change (or `project update --egress open|locked|allowlist`). The change takes effect at once, whether the project is running or stopped, and nothing restarts. Switching to `locked` or `allowlist` cuts the connections the project has open through the router: web traffic reconnects by itself, any other connection (a VPN, SSH on port 22, a database on another port) stops.

## The allowlist

A project on the allowlist reaches only the hosts on its list. Each entry is an exact host name (`pypi.org`, which allows that name and none of its subdomains) or `*.` and a domain (`*.pythonhosted.org`, which allows every subdomain and not the domain itself). Names are matched without regard to case; an address, a port, a path or a scheme is refused. A host name allows the whole site: `github.com` allows every repository on GitHub.

### The list in layers

The list a project gets is made of four layers, put together every time it is applied:

| Layer | Where it comes from | Who changes it |
|---|---|---|
| Required | What the project carries: each agent in its own container and in each of its boxes, and its workflow. Shown as "required by Claude Code", "required by pi", "required by workflow …". | Nobody: it follows what the project carries |
| Defaults | The operator-wide entries every allowlist project gets (`settings allowlist-defaults`, Host → Defaults) | The operator, once for every project |
| Bundles | The named sets the project turned on (table below) | Per project |
| Own entries | The hosts you list for the project (`--allow`) | Per project |

What is required:

- **Claude Code**: `api.anthropic.com` (its API), `platform.claude.com` (signing in) and `downloads.claude.ai` (its model list and updates).
- **pi**: `pi.dev` (its version check and model lists), plus the host of the provider its model names (the part before the `/` of the project's pi model, `openrouter/…` brings `openrouter.ai`; the `anthropic` provider also brings Claude's sign-in host). A provider RS has no measurement for brings nothing beyond `pi.dev`; add its host yourself. pi's one-time download of its file-search helpers from GitHub is not included: without it pi starts and its find and grep tools lack them.
- **Workflows that clone a repository at create** (`academic-research-skills`, `scientific-agent-skills`, `social-data-pipeline`): `github.com`.

A box added to the project brings its agent's hosts at once, and a box removed takes them away; adding or removing an agent, or changing pi's model, does the same. The `research` workflow's analysis work installs packages as it goes: turn on the PyPI and Conda bundles for it.

### Bundles

| Bundle | For | Hosts |
|---|---|---|
| `pypi` | Python packages with pip | `pypi.org`, `files.pythonhosted.org` |
| `conda` | conda packages (conda-forge and Anaconda's defaults) | `conda.anaconda.org`, `repo.anaconda.com` |
| `docker-hub` | pulling images from Docker Hub | `registry-1.docker.io`, `auth.docker.io`, `production.cloudfront.docker.com`, `production.cloudflare.docker.com` |
| `github` | git over https, the GitHub API, archives, raw files and release downloads | `github.com`, `api.github.com`, `codeload.github.com`, `*.githubusercontent.com` |
| `hugging-face` | models and datasets from the Hugging Face hub | `huggingface.co`, `*.hf.co` |
| `cran` | R packages from CRAN | `cloud.r-project.org` |
| `npm` | JavaScript packages with npm | `registry.npmjs.org` |
| `debian` | apt packages on Debian | `deb.debian.org` |
| `ubuntu` | apt packages on Ubuntu | `archive.ubuntu.com`, `security.ubuntu.com` |

Each set is the list that was measured to work for that tool when nothing else was allowed.

### Pinned entries: traffic with no host name

The filter decides by the host name a program asks for, and some traffic carries none: SSH to a git server, a database protocol. A pinned entry, `host:port`, lets the project reach that TCP port at the addresses the host name resolves to. The name is looked up on the RS host, not in the project, at every apply (a switch, a change of the defaults, a box or an agent added or removed, a change of pi's model, `research start`), and the addresses found are shown with the entry. A name that resolves to a private or tailnet address is refused.

A pinned entry is weaker than a host entry: it allows anything at those addresses on that port, whatever site or service answers there (a shared hosting address serves many), and the addresses are those of the last apply. Use it only for what has no host name, such as `github.com:22` for SSH to GitHub.

### Creating and switching

Create a project on the allowlist:

```
research project create <name> --workflow sandbox --agent claude --egress allowlist --bundle pypi --allow example.org
```

It is on the allowlist from its first moment, with its agent's hosts already there. Switch an existing project:

```
research project update <name> --egress allowlist --allow pypi.org --bundle conda --pin github.com:22
```

Each of `--allow`, `--bundle` and `--pin` replaces the saved entries of its kind; one you leave out keeps them. `--egress allowlist` alone re-applies the saved layers (with no own entries, bundles or defaults, a project reaches only what it carries requires). The switch takes effect at once, running or stopped, nothing restarts, and it cuts the connections the project has open, as the switch to `locked` does. The ⚙ window's Egress row shows `allowlist` for such a project; its Change button switches it back to Open or Locked, and the saved list is kept for the next switch to the allowlist.

What the project sees: an https or http request to a listed host works with no setting inside the project (pip, git over https, apt, `docker pull` inside the project, curl), and so does every container the project starts. A name that is not on the list does not resolve, whichever resolver the program asks; a connection with no host name (https to a bare address) is refused; SSH and every other port are dropped. The filter reads the name the program asks for and connects to that name itself, so a program that sends a listed name to another site's address reaches the listed site.

The project's own entries are kept on the host in `~/.research-sandbox/egress/<project>.allowlist`, and its bundles, pinned entries and their last addresses beside it in `<project>.layers.json`, outside the project, so nothing inside the project can change them. Destroying the project removes both.

### Operator-wide defaults

```
research settings allowlist-defaults example.org '*.example.net'
research settings allowlist-defaults default
```

Until you save a list of your own, the defaults are GitHub's hosts: `github.com`, `api.github.com`, `codeload.github.com` and `*.githubusercontent.com`, so every allowlist project can clone from GitHub and fetch its release downloads (pi fetches its file-search tools there at its first start). The list replaces the saved one, an empty list gives none, and `default` brings GitHub's hosts back. A change reaches every allowlist project at once, running or stopped, without cutting its connections (a host taken off the defaults is refused for new connections; one already open stays until it closes). A project that could not get the change is named with the reason, and the others still get it.
