---
title: Security
parent: User guide
nav_order: 23
---
# Security

Threat model, isolation layers, and what is and isn't enforced.

### Table of Contents

[◾ Threat model](#-threat-model)
[◾ What is enforced](#-what-is-enforced)
[◾ What is not enforced](#-what-is-not-enforced)
[◾ Isolation layers](#-isolation-layers)
[◾ Host hardening (operator-applied)](#-host-hardening-operator-applied)
[◾ MCP server contract](#-mcp-server-contract)
[◾ Egress modes](#-egress-modes)
[◾ Inner-bridge guard (always on)](#-inner-bridge-guard-always-on)
[◾ Inner-bridge firewall](#-inner-bridge-firewall)

---

## ◾ Threat model

The PI runs an LLM agent (Claude Code or pi) with `bypassPermissions` against potentially-untrusted research data, third-party MCP servers, and downloaded code (pip install, papers, datasets). Two things follow:

- **A worker is semi-trusted at best.** Prompt injection from the data the worker is analyzing, from MCP server responses, or from web pages it fetched can compromise the worker.
- **Supervisor compromise via worker is in scope.** A compromised worker can exfiltrate prompts to its own session, and through artifacts it produces (which the supervisor reads) it can attempt to inject the supervisor. We do *not* try to defend against this; the supervisor is treated as untrusted-from-worker's-perspective for some purposes.

**Claude Code runs `rm` without asking.** In bypass mode Claude Code still keeps one prompt of its own: before an `rm` or `rmdir` aimed at the filesystem root, a top-level folder, the home, the working folder, or a target it cannot read in advance. RS turns that prompt off. In terminal tabs, workers and role agents, Claude Code runs `rm` on any path in its container without asking, including the whole project workspace and the agent's home. Every other command already runs that way, and pi runs `rm` that way too. RS sets this itself, with the launch variable `CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS=1`; that is why each Claude Code start in a tab prints a line saying the removal prompt is off. Claude Code in the editor's chat panel, and a Claude started by another Claude, still refuse such removals.

The same Claude Code switch also drops the per-site approval of Claude in Chrome. RS blocks Chrome integration in every project and box by default (a separate switch, "Block links to the Anthropic account"), so this matters only in a project where the operator turned that block off. While the block is on, RS also keeps Claude Code's Chrome safety check on, so the start of Claude Code in a tab shows only the line about `rm`. Where the operator allowed the links, Chrome works as Claude Code's bypass mode leaves it, without the per-site approval, and each start also prints a line about Chrome.

What we *do* defend, in plain language:

- The host is sacred. Nothing the supervisor or workers do should be able to extract host secrets, modify host configuration, or affect other projects.
- A worker can only reach the network and files the PI explicitly granted.
- Tearing down a project removes everything it touched.

What we explicitly do *not* defend against:

- The PI executing malicious code the supervisor (or a compromised worker via the supervisor) tricked them into running. This is the same problem any tool that produces executable artifacts has.
- A determined adversary inside the worker chaining a kernel CVE through sysbox or runc. 
- Supply-chain attacks via the worker's image (pip packages, conda channels). The worker image is yours; pin and audit as you would any container.

## ◾ What is enforced

These are enforced:

| Property | Mechanism |
|---|---|
| Supervisor cannot read host filesystem outside its workspace | Under sysbox: user-namespacing + bind-mount limits (no host paths bind-mounted in besides `/workspace/<proj>` and the registry RO). Not under `--privileged` (the automatic fallback, or `--dind privileged`; see below) |
| Supervisor cannot reach the host's docker socket | None pass-through; inner daemon is its own dockerd |
| Supervisor cannot reach the host's LAN or tailnet through the router | rs-router DROPs private destinations (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) in every egress mode; the two paths around the router are closed only by the operator-applied [host rules](#-host-hardening-operator-applied) |
| Supervisor cannot reach another project's workspace | Per-project bind-mount, per-project network namespace. Not under `--privileged` (see below) |
| Worker cannot reach an MCP server at a private or tailnet address that its project wasn't granted | The mcp-proxy has no route to it; the inner guard and rs-router drop a direct connection |
| Worker is told only of the MCP servers named at its spawn | The `--mcps` check and the worker's `.mcp.json`. This is configuration, not a wall: through the mcp-proxy a worker can call any server granted to its project |
| Worker cannot reach the host filesystem | No host bind-mounts in the worker; only `/workspace/shared/` (RO) from the supervisor |
| Worker cannot reach another worker's workspace | Each worker's workdir is a separate bind-mount |
| Worker cannot egress beyond the configured policy | rs-router iptables on the per-project subnet |
| `project destroy` removes everything | Container, network, workspace dir, credentials snapshot, router rules |
| A tab served through an origin port carries none of RS's own sign-in cookies into a project | The browser sends every cookie of the RS host to every port, so the webui removes its own sign-in cookies (Management's and every project's tab session, for any webui port) and the shared Gitea's sign-in from every request it relays on an origin port; only the Gitea tab keeps Gitea's, in both directions. It drops a response's `Set-Cookie` under any other of those names and every `Clear-Site-Data` header. Other cookies pass both ways |
| A tab served through an origin port takes changes and live connections only from its own page | The tab sign-in does not say which page sent a request, so after checking it the webui also checks the sender: a WebSocket, and any request other than GET, HEAD or OPTIONS, is passed on only when the browser marks it as coming from the tab's own address (`Sec-Fetch-Site: same-origin`, or an `Origin` equal to that address), and is answered 403 otherwise. This holds between two tabs of one project too. Pass-through tabs are relayed untouched and are not covered |

## ◾ What is not enforced

Worth being explicit:

- **A compromised worker can compromise the supervisor.** Prompt injection through deliverables (`research_log.md`, `summary.md`, file names, plot titles, etc.) is possible. The supervisor reads these; an adversarial worker can attempt to mislead. The PI reviewing artifacts is the backstop, by design — *"short enough to skim, complete enough to verify from"*. Don't treat the supervisor's report as gospel for security-relevant assertions.
- **A compromised supervisor can exfiltrate its own OAuth token.** That token is per-project and per-PI; revoking via the Anthropic console invalidates it. Treat token exposure as a "rotate the key, destroy the project" event, not a host compromise. A pi project's provider API key (OpenRouter or another provider) sits at the same trust level: revoke it at its provider.
- **Under `--privileged` the project's root is host-root-equivalent.** Without Sysbox (or with `--dind privileged`), RS runs inner-Docker projects `--privileged`: the project container's root is a real root, so the user-namespace and bind-mount limits in the table above do not hold, and a compromised project can reach the host and every other project's workspace. Install Sysbox, then destroy and recreate each existing inner-Docker project: a project keeps the runtime it was created with.
- **A GitHub SSH key you give a box is readable by the agent in that box.** The optional key (`RS_GITHUB_SSH_KEY_FILE`, or the create form's Authentication box) is installed at `~/.ssh/github` inside the container. Boxes run their agent under `bypassPermissions`, and that agent reads repo content which may be adversarial — so an account-wide key is a prompt-injection-to-force-push path. RS **cannot** scope the key: unlike a PAT, which GitHub lets you make fine-grained and per-repo, an SSH key carries whatever access its GitHub account has. **Use a per-repo deploy key**, read-only unless the box genuinely needs to push. The create form requires an explicit acknowledgment tick before accepting a key; that is a prompt, not an enforcement. Rotate/revoke on GitHub if a box is compromised — the same "rotate the key, destroy the project" posture as the OAuth token above.
- **The key and the git identity transit host disk during a container swap.** A sysbox `project start` and a docker-box editor toggle both destroy the container, so `~/.ssh/` and `~/.gitconfig` are moved into the project workspace (`.ssh-stash`, `.gitconfig-stash`) and moved back at next boot — the same mechanism the Claude credentials already use. The window is the swap itself, not the project's running lifetime. `~/.git-credentials` is deliberately *not* carried, so a dev supervisor's gitea token is never parked on host disk.
- **External-MCP tokens you put in the registry are visible to the supervisor.** `${VAR}` interpolation resolves on registry load; the resolved value is in the supervisor's view. Treat any token in `~/.research-sandbox/mcp-registry.json` as exposed at the supervisor's trust level.
- **The host port your `external` MCP listens on must be chosen carefully.** rs-router rules are dest-IP-and-port-keyed. If another service runs on the same port the registry pointed at, the project would reach it. Admin discipline, not code-enforced.
- **Workers' direct internet egress is allowed by default.** A research project takes the operator's configured default, open unless changed, and `--egress open` lets workers reach anywhere except the private ranges the router drops (and the router sees only routed traffic: see [Host hardening](#-host-hardening-operator-applied) for the paths around it). If you want strict "MCP-mediated only" egress, use `--egress locked` (HTTP/HTTPS, and DNS to the configured resolvers only) and/or `--inner-firewall`. Even then, "locked" allows arbitrary HTTPS endpoints — true offline-only would be a separate egress mode.

## ◾ Isolation layers

Each project sits inside multiple boundaries that must all be crossed for a worker to reach an arbitrary destination on the host or another project. Top to bottom:

### 1. Host kernel

- [Sysbox](https://github.com/nestybox/sysbox) (preferred): runs the supervisor in a Linux user namespace, with no `--privileged` and no host-kernel-config exposure. UID 0 inside the container is not UID 0 on the host. The fallback is `--privileged` DIND, which is *less* isolated; use sysbox where you can.
- The supervisor's inner Docker daemon uses `crun` as its runtime (avoids sysbox's procfs incompatibility with newer runc versions). Workers under that daemon are normal runc containers within the supervisor's user namespace.

### 2. Per-project network

- Every project gets its own bridge: `rs-net-<project>` (unique /24).
- The supervisor's default route is replaced to point at `rs-router` — the only path out.
- Other projects' subnets are not reachable; docker's default isolation between user-defined bridges holds.

### 3. rs-router (egress filter)

- Alpine + iptables, sits on `rs-sandbox` (the shared "outside" network from the projects' perspective).
- iptables FORWARD rules keyed on the project subnet:
  - In every mode: drop private destinations (RFC1918 and link-local: the host's LAN, other docker bridges) and 100.64.0.0/10, the shared range Tailscale uses (the operator's tailnet). This holds for traffic routed through the router; a project's root can route around it, and the host answers at the bridge gateway, until the operator applies the [host rules](#-host-hardening-operator-applied) below.
  - `--egress open`: allow everything else.
  - `--egress locked`: allow only TCP/80, TCP/443, and UDP/TCP 53 to the resolvers configured in `SANDBOX_DNS`; no ICMP (errors still arrive as related traffic; echo does not).
  - Per-MCP allow rules added by `project mcp allow`: ACCEPT specifically for `(project_subnet, mcp_ip, mcp_port)`.
- Rules are persisted under `/etc/sandbox/rules/` in the router so they survive a router restart.

### 4. mcp-proxy (in-supervisor)

- One per supervisor, listening on `mcp-proxy:8888` on the inner `rs-inner` bridge.
- Renders config from `/workspace/.orchestrator/mcp-proxy/config.json` (which is in turn rendered from the per-project allowlist).
- Routes `/<name>/<rest>` → `<upstream-ip>:<port>/<rest>`. Pinning `Host: mcp-proxy:8888` on every upstream request gives MCP servers a stable allowlist value.
- Rejects `..` segments (incl. URL-encoded) in the upstream path.
- Audit log at `/workspace/.orchestrator/logs/mcp-proxy.jsonl` — one JSON line per request, with `{ts, src, mcp, method, path, status, bytes_in, bytes_out}`. A `status` of 499 means the client disconnected before its response was delivered: the proxy shut the upstream connection down, and the record also carries `error` and, when the upstream had answered, `upstream_status`. A success reply the upstream broke off after it began (a failed read, or a body shorter than its stated length) keeps the upstream's `status` and carries an `error` saying the reply was cut short; the proxy closes the client's connection, so the client sees the body end early.

### 5. Worker config (`.mcp.json`)

- Generated by `rs-worker spawn` from the per-project allowlist + the worker's `--mcps` arg.
- Workers don't know about MCPs not in this file.
- Through the proxy, a worker can also call a server that is granted to the project but missing from this file. The proxy does not check who calls, and it adds the request headers stored for that server. A name the project wasn't granted gets a 404.
- Directly, a worker cannot reach a server at a private or tailnet address outside the inner network. The role services are on the inner network and answer any worker or box without a credential. A server at a public address, granted or not, is reachable as far as the [egress mode](#-egress-modes) allows, and the proxy does not log such a call.

### 6. Inner-bridge firewall (opt-in)

`--inner-firewall` adds an iptables ACL on the supervisor's `rs-inner` bridge. Bridge-boundary, not intra-bridge — which means worker-to-mcp-proxy on the same bridge is L2-switched and unfiltered (the path we want allowed), while worker-to-anywhere-off-bridge is L3-routed and filtered. Default-OFF until the opt-in path has been dogfooded; the firewall is independent of the rs-router policy and complements it.

### 7. Inner-bridge guard (always on)

Every box, worker and role service is a container of the project's *inner* Docker daemon and leaves the project by NAT through the project container, so without a guard it reaches everything one hop from the project: the project container itself (its sshd, its editor), the host at the project bridge's gateway (its sshd), the box registry, Gitea, the webui — none of which the egress router sees. The guard runs in every dind project at boot and drops new connections from the inner bridges toward private and tailnet addresses and toward the project container, keeping exactly what the lanes use: the internet, Gitea's HTTP port at the staged address (dev, fetch and history boxes clone and push through it), and the MCP proxy's registered upstreams. Details under "Inner-bridge guard" below.

### 8. Box images: a read-only registry, pulls pinned by digest

The box images every dind project runs come from a local registry. Two instances share one storage directory: `rs-registry`, the one every project's inner Docker daemon pulls from, is read-only (it answers 405 to any upload, manifest write or delete) and sits on the project networks; `rs-registry-push`, the only writable one, listens on the operator's loopback port and is where `research` pushes. A project — or anything inside it — can therefore never replace a box image the fleet pulls. On top of that, every delivery records the digest the registry served for the pushed tag in the project's marker and pulls by that digest afterwards, so a tag cannot be redirected and a tampered blob fails the pull. Each publish uses a tag of its own, so the recorded digest is exactly what the operator's machine published; when a project's image differs from the operator's current build, the operator's machine publishes that build for it again at the project's next start.

### 9. The webui listens on the router network only

The webui joins every project network so it can open terminals to supervisors, but it listens only on its own address inside the router network (`rs-sandbox`), where Docker delivers the operator's published ports; the login page, the origin ports and the pass-through ports refuse a connection that arrives from a project's own bridge. Two other paths lead to those listeners. The first is through the router, to the address the webui is bound to: the router drops the private ranges and 100.64.0.0/10, the shared range Tailscale uses, so a webui bound to a LAN or tailnet address is not reachable that way, while one bound to a public address is reachable from an open-egress project. The second is Docker's port forwarding at the bridge gateway: a webui published on every host address (`0.0.0.0`) would be reachable there from every project, so RS refuses that bind: `research webui start` will not publish the webui on every address, and `research start` neither resumes nor keeps running one that was (host rule 1 below closes the same path as defence in depth). Bind the webui to loopback or to one specific address, and apply the host rules if it must listen on a tailnet or LAN address: they close the paths around the router.

### 10. The MCP gateway (shared)

`rs-mcpgw` is one shared container that holds the addresses and secret request headers of the MCP servers listed under Services → MCP (`research mcp server …`). The list lives on the host in a file only the operator can read and is mounted read-only into the gateway, which runs as the operator's uid; a secret is never shown again once saved, never passed on a command line or in an environment, and never copied into a project.

A project's agent or a box can use a listed server only when the operator wired it (Services → MCP → Wiring, or `research mcp wire`). Each wired consumer gets its own token, written into that agent's own MCP server list inside its container; the gateway forwards a call only when the token is known, the call arrives from that token's own project network, and the server is on that consumer's list. The token never goes to the server: the gateway replaces it with the server's own secret headers. The host keeps the tokens in a file only the operator can read; the copy the gateway mounts holds their SHA-256 only. A token is readable inside its own project (it is that project's secret, and within a Docker-in-Docker project a box's token is readable by the project's root), and it is refused from any other project's network. Because the gateway makes the outbound call, a project with locked egress can use a wired server it could not reach itself: wiring is the operator's explicit grant.

The gateway is attached to each project's network at one fixed address, the last usable address of that network's range, initiates no connection except to the listed servers, and forwards no packets between networks. A box reaches it through one exception in the inner-bridge guard (that address, TCP 8888), beside the guard's existing Gitea and registered-MCP exceptions; every other private address stays dropped. The gateway follows no redirect, and the page's Test follows one only to the same server. It is separate from the per-project `mcp-proxy` above, which keeps serving the servers registered with `research mcp add`.

### 11. MCP servers RS runs (shared)

A server on the gateway list can be one RS runs from a container image (`rs-mcpsrv-<name>`). Its settings (secret or not) are written by RS into a file on the host that only the operator can read (`~/.research-sandbox/mcp-run/<name>.env`, outside the folder the gateway mounts) and handed to the container with `docker run --env-file`: they never appear on a command line, in a project, a box, a worker, a workspace file, the broker's logs or the folders the webui reads, and a secret is never shown again. Residual: the values are visible in `docker inspect` of that container to anyone who can run Docker on the host, who is root-equivalent there anyway.

Each server sits on a network of its own, created `--internal` and shared only with the gateway and the router, so no project and no other server can reach it, and it reaches neither. It has no route out of its own: RS injects its default route through `rs-router` after every start, and the router applies a locked project's rules to its range (ports 80 and 443, DNS to the configured resolvers, private ranges dropped) plus one allow per destination the operator named, resolved once when it is added. Docker never restarts the container by itself: a server that crashes, or that was running when Docker or the host restarted, stays stopped and its row says why, until Start, Restart or the next `research start` brings it back with its route. Should anything else start it, its network gives it no route out until RS injects one. The container runs with every capability dropped and `no-new-privileges`, publishes no port, mounts no host folder (its only storage is a named volume) and runs the image pinned by content digest at Add or Update, never a floating tag. Everyone wired to a server acts with its one credential.

A server RS runs from an npm or PyPI package runs in RS's own image (`rs-mcp-runner`) with the same network, router rules, settings file and hardening. The package is installed only at Add, at an Edit of its version and at Update, at the one exact version the operator gave (ranges and tags are refused), by a one-shot container on the server's own network that is given no setting and no secret header: the package's install scripts run there and never see a secret. It installs into a fresh package volume, which the server's container mounts read-only; a start runs what is installed and fetches nothing. The package name, version and command are each checked against the registry's own grammar and passed to the installer and the bridge as single arguments, never through a shell. The installed code itself runs with the server's settings, like an image's: a package is trusted with the credential it is given.
### 12. Offline copies and the offline library

An offline copy (⚙ → Project → Save for offline) is one HTML file holding a project's research as it stood: a lab project's record with its reports and figures, or a researcher's or companion's pages. It is built only for a Management session and holds no secret of RS's (no password, token or sign-in), but it holds the research itself in the clear, including whatever text the project's agents wrote: anyone who gets the file, or the browser that keeps it, can read it. A policy inside the file forbids it any request, so opening it sends nothing anywhere.

A browser where RS's service worker runs (the installed app on a phone, or any browser reaching RS on an address whose certificate it trusts) also keeps each saved copy in its offline library, in the site's own storage. A library copy opens in a sandbox: the worker serves it with a `sandbox` policy that does not allow the same origin, so the page gets an opaque origin of its own. Text an agent wrote, and the lab copy's scripts, therefore cannot read RS's cookies (the Management sign-in among them) or the page's storage, and cannot send RS a signed-in request; the same policy forbids every network request and form. The worker answers only the library, the library page's own files and a start of the app with no network; it never answers or keeps RS's live requests (`/broker/`, terminals, sessions, project pages), so nothing behind the sign-in is stored by it. The library page and the manifest are served without a sign-in and hold only the product's files. Clearing the site's data in the browser deletes the library.

## ◾ Host hardening (operator-applied)

RS installs nothing on the host outside its own containers: it never writes a host firewall rule, never changes a host service, and never checks whether you did. Two paths out of a project can only be closed on the host, so this section lists them as suggestions you apply yourself, with your own privileges.

**What is open without them.** A project container's root (a user-namespaced root under sysbox, a real root under privileged dind) holds `CAP_NET_ADMIN` over the container's own network stack — the inner Docker daemon needs it — so it can replace the default route RS injected — pointing it at the bridge's gateway instead of `rs-router` — and the host forwards and masquerades that traffic like any Docker network: the egress policy is bypassed. The same gateway address is the host itself, so any host service listening on all interfaces (sshd by default) answers to a project directly, without passing the router. Both hold for the sysbox and privileged dind substrates; a plain `docker`-substrate project (the `sandbox` workflow) has Docker's default capability set, which lacks `CAP_NET_ADMIN`, and cannot re-route.

**Every bridge RS creates for a project, the reviewer or an image build has a recognisable host interface name.** Those bridges (`rs-net-<project>`, `rs-reviewer`, and the `rs-image-build-<name>` network each image build makes and removes, named after the repo in lower case) get a host interface named `rsn` followed by twelve hex characters, instead of Docker's `br-<id>`, so two generic rules cover every project, present and future, and are installed once. The shared `rs-sandbox` bridge, through which the shared containers reach the internet, deliberately keeps Docker's `br-*` name so rule 1 never matches it. Projects created before this naming keep their `br-*` interface and are covered only after a destroy + recreate; an `rs-reviewer` network from an earlier version likewise — while no review runs, detach the router and remove it by hand (`docker network disconnect rs-reviewer rs-router 2>/dev/null; docker network rm rs-reviewer` — the router may still be attached from the last review, and a network removed under a stopped router would brick the router's next start), and the next review recreates it with the prefix.

**Order matters.** Run `research start` on this version of RS first: it pins every shared container's default route (router, webui, registry, Gitea, the MCP gateway) to `rs-sandbox`, which Docker otherwise places on a project bridge. Installed before that, the first rule below would drop the router's own outbound traffic.

**Rule 1 — containment.** New connections entering from an RS bridge may not leave by any other interface. This closes the re-route (the project's traffic can only go to neighbours on its own bridge, where `rs-router` is) and leaves intact: the router path (on-bridge), published ports (connections enter from outside; replies are established traffic), same-project neighbours, and external MCPs (the router reaches `host.docker.internal` from `rs-sandbox`, not from a project bridge).

```bash
sudo iptables -I DOCKER-USER 1 -i rsn+ ! -o rsn+ -m conntrack --ctstate NEW -j DROP
```

**Rule 2 — the host itself.** New connections from an RS bridge to the host are dropped. This closes the host's sshd (and anything else bound to `0.0.0.0`) from every project and from every box inside one.

```bash
sudo iptables -I INPUT 1 -i rsn+ -m conntrack --ctstate NEW -j DROP
```

Both rules are idempotent to check (`iptables -C …` with the same arguments) and to remove (`iptables -D …`). Persist them with your distribution's mechanism (`iptables-persistent`, a `DOCKER-USER` snippet in your firewall tool); Docker recreates its own chains at daemon start but leaves `DOCKER-USER` and `INPUT` to you. On Docker's nftables backend there is no `DOCKER-USER` chain: the same two expressions go into a chain of your own on the `forward` and `input` hooks that runs before Docker's — `iifname "rsn*" oifname != "rsn*" ct state new drop` and `iifname "rsn*" ct state new drop`.

**sshd.** Independently of rule 2, bind the host's sshd to the address you actually use (`ListenAddress <LAN address>` in `sshd_config`) rather than every interface; a service that does not listen on the bridges has nothing to be reached at.

## ◾ MCP server contract

For an MCP server to integrate cleanly with the research-sandbox proxy:

1. **Speak streamable-HTTP** (JSON-RPC over POST). Stdio MCPs are deferred.
2. **Listen at `/mcp`** (the Python SDK default), or register with `--path <its-path>`.
3. **Allowlist `mcp-proxy:8888`** in the server's DNS-rebinding-protection settings. The proxy pins this `Host` value on all upstream requests; without the allowlist entry, the server rejects with `421 Misdirected Request`.

A minimal Python-SDK server that satisfies the contract:

```python
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("my-mcp")
mcp.settings.host = "0.0.0.0"
mcp.settings.port = 8000
mcp.settings.transport_security.allowed_hosts = ["mcp-proxy:8888"]

@mcp.tool()
def lookup(query: str) -> str: ...

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
```

## ◾ Egress modes

Set per-project at `project create` (or in the create form). It can be changed later from the project's ⚙ window (Project tab, Egress), and the change takes effect at once. The `research` workflow defaults to the operator's configured default (`DEFAULT_EGRESS` in `.env`, `open` unless changed); every other shipped workflow defaults to `locked`.

| Mode | What's allowed |
|---|---|
| `open` | All TCP/UDP/ICMP outbound except private (RFC1918 and link-local) and tailnet (100.64.0.0/10) destinations |
| `locked` | TCP/80, TCP/443, and UDP/TCP 53 to the configured resolvers (`SANDBOX_DNS`) only; no ICMP |

Plus per-MCP ACCEPT rules added by `project mcp allow`, which take precedence over the egress policy for the specific destination IP+port. Both modes filter only traffic that passes the router; the paths around it are closed by the operator-applied [host rules](#-host-hardening-operator-applied).

The egress mode is set at `rs-router` and applies to *all* traffic from the project's subnet, including the supervisor's own outbound (e.g. for Claude Code's own API calls — those need 443 in either mode) and worker traffic.

## ◾ Inner-bridge guard (always on)

`rs-inner-guard` installs two chains in the project container's own iptables at every boot, re-applies them after every MCP allowlist change (through `mcp-reload`) and after the host stages the project's Gitea wiring. Both are rebuilt in one transaction, so a live jump never points at an empty chain.

```
RS-INNER-GUARD (jumped to from DOCKER-USER, i.e. FORWARD):
  RETURN  -i <uplink>                 (traffic entering from the project network: the webui's probes into boxes, the published SSH port)
  RETURN  RELATED,ESTABLISHED
  DROP    ctstate DNAT                (a box reaching a published port through the project's address, whichever box it lands on)
  RETURN  ! -o <uplink>               (inner-to-inner: Docker's own isolation decides)
  RETURN  -d <gitea address> -p tcp --dport 3000                                 (when the project's Gitea wiring is staged)
  RETURN  -i <rs-inner bridge> -s 192.168.99.2 -d <ip> -p tcp --dport <port>   (one per upstream in the project's MCP allowlist)
  DROP    -d 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10

RS-INNER-GUARD-IN (jumped to from INPUT):
  RETURN  -i lo                       (the project's own loopback traffic)
  RETURN  -i <uplink>
  RETURN  RELATED,ESTABLISHED
  DROP
```

The uplink is the interface of the project's default route. The Gitea address and the upstream pairs are read from the project's staged wiring and validated as one IPv4 address and one port each; a value that fails validation is announced and skipped, the drops stand regardless. What the guard closes, measured: a box's connection to its project's sshd and editor, to the host's sshd at the bridge gateway, to the registry, and to another box's published port. What it keeps: the internet (a public destination's next hop is the private router, but the rule keys on the destination), Gitea over HTTP, the proxy's upstreams, and everything the project initiates toward its boxes. Residuals: boxes on one bridge still reach each other directly (a dev box has its own bridge for that reason); a box's `ping` of its gateway fails; the project's own root can remove the rules — that side is the operator's host hardening above.

## ◾ Inner-bridge firewall

`--inner-firewall` (opt-in) installs a chain in the supervisor's local iptables:

```
RS-INNER-FW chain (jumped to from FORWARD for source=192.168.99.0/24):
  RETURN  RELATED,ESTABLISHED    (return traffic)
  RETURN  -s 192.168.99.2        (mcp-proxy's pinned IP — its egress to upstreams)
  RETURN  192.168.99.4-192.168.99.9    (role services)
  RETURN  192.168.99.10-192.168.99.25   (boxes)
  RETURN  -d <MCP gateway> -p tcp --dport 8888   (the shared MCP gateway, from any inner address)
  LOG     (rate-limited)
  DROP
```

Analysis workers are pinned to 192.168.99.128-192.168.99.254, outside every range the chain lets through, so a worker can never end up on an address the chain lets through. An inner network created after this change also hands any container joined without a fixed address an address from that same pool; a privileged-dind project keeps the inner network it was created with across a recreate, so there an un-pinned container can still take a low address until the project is destroyed and created again.

What the chain lets through RETURNs rather than ACCEPTs, so the always-on inner guard (above) and Docker's own inter-bridge isolation still apply to it.

Worker → mcp-proxy on rs-inner is L2-bridged and bypasses FORWARD entirely (so always allowed). Worker → anywhere off-bridge is L3-routed through the supervisor's netns and hits the chain, which DROPs it, the internet included, unless it goes to the shared MCP gateway on TCP 8888. The proxy, the role services and the boxes are let through by source address, so they keep their own connections.

The firewall is *defense-in-depth* on top of layers 1–5 above, not a replacement for them. It stops a compromised worker from connecting directly to a server outside the inner network instead of through the proxy. It does not limit which of the project's servers a worker can call through the proxy.
