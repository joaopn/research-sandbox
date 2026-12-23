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
[◾ Egress modes](#-egress-modes)
[◾ Inner-bridge guard (always on)](#-inner-bridge-guard-always-on)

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
| Supervisor cannot reach the host's LAN or tailnet through the router | rs-router DROPs private destinations (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) in every egress mode; a project's network has no side on the host, so the router is its only way out ([Host hardening](#-host-hardening-operator-applied)) |
| Supervisor cannot reach another project's workspace | Per-project bind-mount, per-project network namespace. Not under `--privileged` (see below) |
| Worker cannot reach an MCP server at a private or tailnet address directly | The inner guard and rs-router drop the connection; MCP servers are reached through the shared MCP gateway |
| Worker is told only of the MCP servers named at its spawn | The `--mcps` check and the worker's `.mcp.json`. For the Services → MCP servers ticked for analysis workers this is configuration, not a wall: the workers share one token. In a research (legacy) project any worker can call every role service of the project through the mcp-proxy |
| A box reaches only the Services → MCP servers ticked for it | Each box has its own token; the shared MCP gateway refuses a call without a known token, and one for a server not ticked for that box |
| Worker cannot reach the host filesystem | No host bind-mounts in the worker; only `/workspace/shared/` (RO) from the supervisor |
| Worker cannot reach another worker's workspace | Each worker's workdir is a separate bind-mount |
| Worker cannot egress beyond the configured policy | rs-router iptables on the per-project subnet |
| `project destroy` removes everything | Container, network, workspace dir, credentials snapshot, router rules |
| A tab served through an origin port carries none of RS's own sign-in cookies into a project | The browser sends every cookie of the RS host to every port, so the webui removes its own sign-in cookies (Management's and every project's tab session, for any webui port) and the shared Gitea's sign-in from every request it relays on an origin port; only the Gitea tab keeps Gitea's, in both directions. It drops a response's `Set-Cookie` under any other of those names and every `Clear-Site-Data` header. Other cookies pass both ways, apart from the next row |
| An app's `HttpOnly` cookie reaches only its own project's tabs | The webui stores an `HttpOnly` cookie an app sets under a name that carries its owner (the project, or Gitea or Aldine for their shared tabs) and the webui's port, sends it back under its original name only on that owner's tabs, and drops it on every other tab. A response that tries to set a name stored this way is dropped, so another project's app cannot replace or clear it. Cookies that page scripts can read are not covered (see below) |
| A tab served through an origin port takes changes and live connections only from its own page | The tab sign-in does not say which page sent a request, so after checking it the webui also checks the sender: a WebSocket, and any request other than GET, HEAD or OPTIONS, is passed on only when the browser marks it as coming from the tab's own address (`Sec-Fetch-Site: same-origin`, or an `Origin` equal to that address), and is answered 403 otherwise. This holds between two tabs of one project too. Pass-through tabs are relayed untouched and are not covered |

## ◾ What is not enforced

Worth being explicit:

- **A compromised worker can compromise the supervisor.** Prompt injection through deliverables (`research_log.md`, `summary.md`, file names, plot titles, etc.) is possible. The supervisor reads these; an adversarial worker can attempt to mislead. The PI reviewing artifacts is the backstop, by design — *"short enough to skim, complete enough to verify from"*. Don't treat the supervisor's report as gospel for security-relevant assertions.
- **A compromised supervisor can exfiltrate its own OAuth token.** That token is per-project and per-PI; revoking via the Anthropic console invalidates it. Treat token exposure as a "rotate the key, destroy the project" event, not a host compromise. A pi project's provider API key (OpenRouter or another provider) sits at the same trust level: revoke it at its provider.
- **A search can leak the credential of its account.** The search agent reads hostile pages with internet access while it holds the credential: the Claude token, or, for a searcher on pi, the API key of its model's provider. It holds that one only. The [runner](architecture/Runner.md), the service that starts the search agents and the reviewers, holds the credentials of every [account](architecture/Accounts.md), in memory. They are handed to it over stdin, never on a command line, in an answer or in a log. Revoke a leaked one at its provider. With pi, that provider receives the questions and the pages searches read.
- **A security review sends the diff to the reviewer's provider.** With Claude Code as the reviewer that is Anthropic; with pi it is the provider of the chosen model, such as OpenRouter. The diff goes there, private code included, with the title and description of the pull request or commit. Choose a provider you may show that code to. In the review's container, Claude Code sends Anthropic no telemetry or error reports; beside the model's requests it only asks Anthropic for the account's policy limits and the organization's settings.
- **The accounts' tokens and keys are stored unencrypted on the host.** They are in `services/search/accounts/` of RS's data folder (`RS_DATA` in `.env`), one file each, readable by the operator's user only. One saved in the browser passes through the web interface once; no page, answer or log shows it again. A review's container gets the credential of its own account and no other; it is on no command line. It never gets a Gitea token and has no route to Gitea. pi runs there without tools, so a hostile diff cannot make it read its key into its output. RS takes back only the reviewer's answer and, when a review fails, the last of what the reviewer wrote. Revoke a token or key at its provider; Remove under Services → Accounts only deletes the copies RS has. Files with tokens and keys from before there were accounts stay on the host until **Delete these files** on that page removes them.
- **Under `--privileged` the project's root is host-root-equivalent.** Without Sysbox (or with `--dind privileged`), RS runs inner-Docker projects `--privileged`: the project container's root is a real root, so the user-namespace and bind-mount limits in the table above do not hold, and a compromised project can reach the host and every other project's workspace. Install Sysbox, then destroy and recreate each existing inner-Docker project: a project keeps the runtime it was created with.
- **A GitHub SSH key you give a box is readable by the agent in that box.** The optional key (`RS_GITHUB_SSH_KEY_FILE`, or the create form's Authentication box) is installed at `~/.ssh/github` inside the container. Boxes run their agent under `bypassPermissions`, and that agent reads repo content which may be adversarial — so an account-wide key is a prompt-injection-to-force-push path. RS **cannot** scope the key: unlike a PAT, which GitHub lets you make fine-grained and per-repo, an SSH key carries whatever access its GitHub account has. **Use a per-repo deploy key**, read-only unless the box genuinely needs to push. The create form requires an explicit acknowledgment tick before accepting a key; that is a prompt, not an enforcement. Rotate/revoke on GitHub if a box is compromised — the same "rotate the key, destroy the project" posture as the OAuth token above.
- **The key and the git identity transit host disk during a container swap.** A project's Update, and switching a single-container project's editor, give the project a new container, so `~/.ssh/` and `~/.gitconfig` are copied into the project workspace (`.ssh-stash`, `.gitconfig-stash`) and moved back at next boot — the same mechanism the Claude credentials already use. Meanwhile the previous container keeps its own copies, and is removed once the new one has passed its start checks. The window is the swap itself, not the project's running lifetime. After an Update that failed or was cut off while copying, what it had copied stays in the workspace (an unfinished piece under a name ending in `.partial`) until the project's next Start takes it back or its next Update replaces it; an unfinished piece waits for the Update. When the new container does not pass its start checks, what is left of the copy is removed before the previous container is put back; when the Update was cut off after the copying, the next Update removes it. `~/.git-credentials` is deliberately *not* carried, so a dev supervisor's gitea token is never parked on host disk.
- **Workers can reach the internet, and no setting limits them to MCP servers only.** Workers' internet access is the project's egress mode. A research project takes the operator's configured default, open unless changed. Open lets workers reach anywhere except the private and tailnet ranges the router drops. Locked limits them to web ports (80 and 443) and DNS to the configured resolvers; the Services → MCP servers ticked for them are reached through the shared gateway. Locked still allows any website. A project's network has no other way out than the router: see [Host hardening](#-host-hardening-operator-applied).
- **Cookies that page scripts can read are shared by every tab.** All tabs are ports of one host name, so they share one cookie jar. An app's cookie set without `HttpOnly` reaches every project's tabs and can be read or replaced from any of them; an app that keeps its sign-in in such a cookie shares it. An `HttpOnly` cookie set before RS stored them per owner keeps reaching other tabs until the app sets it again or it expires.

## ◾ Isolation layers

Each project sits inside multiple boundaries that must all be crossed for a worker to reach an arbitrary destination on the host or another project. Top to bottom:

### 1. Host kernel

- [Sysbox](https://github.com/nestybox/sysbox) (preferred): runs the supervisor in a Linux user namespace, with no `--privileged` and no host-kernel-config exposure. UID 0 inside the container is not UID 0 on the host. The fallback is `--privileged` DIND, which is *less* isolated; use sysbox where you can.
- The supervisor's inner Docker daemon uses `crun` as its runtime (avoids sysbox's procfs incompatibility with newer runc versions). Workers under that daemon are normal runc containers within the supervisor's user namespace.

### 2. Per-project network

- Every project gets its own network: `rs-net-<project>` (unique /24), a macvlan network with no parent interface. It has no side on the host: the host has no address and no route on it, so no host service answers on it and nothing on it can be routed through the host.
- The supervisor's default route is replaced to point at `rs-router` — the only path out.
- Other projects' subnets are not reachable: each project network is a separate network with no route to another.
- Docker publishes no port on such a network, so the project's SSH port is published by a small relay container, `rs-ssh-<project>`, on `rs-sandbox`. It forwards that port to the project's SSH server, starts and stops with the project, and forwards no packets.
- Every shared container joined to the project networks (the webui, the box registry, Gitea, the MCP gateway) runs with packet forwarding off, so a project cannot route its traffic through one of them past the router; the router is the only shared container that forwards.

### 3. rs-router (egress filter)

- Alpine + iptables, sits on `rs-sandbox` (the shared "outside" network from the projects' perspective).
- iptables FORWARD rules keyed on the project subnet:
  - In every mode: drop private destinations (RFC1918 and link-local: the host's LAN, other docker bridges) and 100.64.0.0/10, the shared range Tailscale uses (the operator's tailnet). A project's network has no other way out, so this holds for all of a project's traffic.
  - `--egress open`: allow everything else.
  - `--egress locked`: allow only TCP/80, TCP/443, and UDP/TCP 53 to the resolvers configured in `SANDBOX_DNS`; no ICMP (errors still arrive as related traffic; echo does not).
  - `allowlist`: forward nothing. The range's TCP/443, TCP/80 and UDP/TCP 53, whatever address they are aimed at, are redirected (nat PREROUTING) to a filter and a resolver that run inside the router: nginx reads the TLS server name or the HTTP Host header without decrypting anything and, for a name on the Allowlist, connects to that name itself; CoreDNS answers listed names only, through `SANDBOX_DNS`, and "no such name" for everything else. Everything else from the range is dropped, UDP/443 included, except its pinned addresses: each pinned `ADDRESS PORT` gets one FORWARD accept (TCP, that address and port only, after the private-range drops and before the range's final drop) and one exemption from the redirects, both marked with the comment `rs-allowlist-pin`.
  - In every mode: drop a packet whose source address does not belong to the network it arrived on (strict reverse-path checking), so a project cannot borrow another project's range and leave under that project's rules.
  - A project's range gets no per-MCP rule: MCP servers are reached through the shared gateway. Per-destination ACCEPT rules exist only on the ranges of the servers RS runs and of the search service's VPN exits.
- The filter's and the resolver's ports (15443, 15080, 15053) accept only redirected traffic from an allowlist range and drop everyone else, on every router address, so another project cannot reach them. The filter's own outgoing connections to private and tailnet addresses are refused, so a listed name that resolves to one leads nowhere. A filter or resolver that is down leaves the allowlist projects refused at once, never forwarded.
- Rules are persisted under `/etc/sandbox/rules/` in the router so they survive a router restart; an allowlist range's list and pinned addresses are stored beside its record and replayed with it. Removing a range's rules (destroy, and the purge before a range is reused) also removes its nat and INPUT rules, its pinned allows, its list, its pinned addresses and its record of refused names.
- The filter and the resolver log each refusal of an allowlist range: the time, the client's address, the kind (TLS, HTTP or DNS) and the name asked for, never a path, a header other than the name, or anything the client sent. A recorder in the router folds them into one record per range (each distinct name with its attempts, last time and kinds; at most 200 names, the oldest dropped), kept in the router's memory under `/run` only: a router restart empties it, and switching the range away, destroying the project or the purge before a range is reused removes it. The ⚙ Project tab shows it; its Allow saves the Allowlist through the operator's own settings save, so nothing a project does can add an entry.

### 4. mcp-proxy (research legacy only)

- One per research (legacy) project, listening on `mcp-proxy:8888` on the inner `rs-inner` bridge. No other project type runs one.
- Renders config from `/workspace/.orchestrator/mcp-proxy/config.json`, which is in turn rendered from the project's worker services (`role-mcps.json`): it routes to the role services only.
- Routes `/<name>/<rest>` → `<role-ip>:<port>/<rest>`, pinning `Host: mcp-proxy:8888` on every request.
- Rejects `..` segments (incl. URL-encoded) in the upstream path.
- Audit log at `/workspace/.orchestrator/logs/mcp-proxy.jsonl` — one JSON line per request, with `{ts, src, mcp, method, path, status, bytes_in, bytes_out}`. A `status` of 499 means the client disconnected before its response was delivered: the proxy shut the upstream connection down, and the record also carries `error` and, when the upstream had answered, `upstream_status`. A success reply the upstream broke off after it began (a failed read, or a body shorter than its stated length) keeps the upstream's `status` and carries an `error` saying the reply was cut short; the proxy closes the client's connection, so the client sees the body end early.

### 5. Worker config (`.mcp.json`)

- Generated by `rs-worker spawn` from the worker's `--mcps` arg, which names role services of the project and the Services → MCP servers ticked for its analysis workers.
- Workers don't know about MCPs not in this file.
- Through the gateway, a worker can call any server ticked for the project's analysis workers (one token serves them all). Through the proxy, it can call any role service of the project; the proxy does not check who calls.
- Directly, a worker cannot reach a server at a private or tailnet address outside the inner network. The role services are on the inner network and answer any worker or box without a credential. A server at a public address is reachable as far as the [egress mode](#-egress-modes) allows.

### 6. Inner-bridge guard (always on)

Every box, worker and role service is a container of the project's *inner* Docker daemon and leaves the project by NAT through the project container, so without a guard it reaches everything one hop from the project: the project container itself (its sshd, its editor), the box registry, Gitea, the webui — none of which the egress router sees. The guard is in place in every dind project before anything in its inner Docker can reach anything: until then a second set of rules, the fence, drops every connection those containers make, and a create or a start whose protections cannot be confirmed fails. The guard drops new connections from the inner bridges toward private and tailnet addresses and toward the project container, keeping exactly what the lanes use: the internet, Gitea's HTTP port at the staged address (dev, fetch and history boxes clone and push through it), and the shared MCP gateway's port at its fixed address. Details under "Inner-bridge guard" below.

### 7. Box images: a read-only registry, pulls pinned by digest

The box images every dind project runs come from a local registry. Two instances share one storage directory: `rs-registry`, the one every project's inner Docker daemon pulls from, is read-only (it answers 405 to any upload, manifest write or delete) and sits on the project networks; `rs-registry-push`, the only writable one, listens on the operator's loopback port and is where `research` pushes. A project — or anything inside it — can therefore never replace a box image the fleet pulls. On top of that, every delivery records the digest the registry served for the pushed tag in the project's marker and pulls by that digest afterwards, so a tag cannot be redirected and a tampered blob fails the pull. Each publish uses a tag of its own, so the recorded digest is exactly what the operator's machine published; when a project's image differs from the operator's current build, the operator's machine publishes that build for it again at the project's Update.

### 8. The webui listens on the router network only

The webui joins every project network so it can open terminals to supervisors, but it listens only on its own address inside the router network (`rs-sandbox`), where Docker delivers the operator's published ports; the login page, the origin ports and the pass-through ports refuse a connection that arrives from a project's own network. A project whose root may change its own routes (every project with an inner Docker) can still send a packet to that listening address over its own network, and Linux accepts a packet for any of the webui's addresses on any of its networks. So the webui also checks every connection itself, on every port: it asks the kernel which of its own addresses would answer the caller, and refuses the connection unless that is its router-network address or loopback. The operator's browser always arrives over the router network, so it is answered from there; a caller inside a project, or on the Research viewer's network, would be answered from the webui's address on that network. The login page and the origin ports answer such a caller 403 before any sign-in is looked at, and a pass-through port closes the connection without a byte. This matters because the browser sends every cookie of the RS host to every port, a project's pass-through port included, so a program behind one can receive the operator's Management and tab sign-ins; with this check they are worth nothing from inside a project. Two other paths lead to those listeners. The first is through the router, to the address the webui is bound to: the router drops the private ranges and 100.64.0.0/10, the shared range Tailscale uses, so a webui bound to a LAN or tailnet address is not reachable that way, while one bound to a public address is reachable from an open-egress project. The second was Docker's port forwarding at a project bridge's gateway on the host; project networks have no side on the host any more, and RS still refuses a webui published on every host address (`0.0.0.0`): `research webui start` will not publish the webui on every address, and `research start` neither resumes nor keeps running one that was. Bind the webui to loopback or to one specific address.

### 9. The MCP gateway (shared)

`rs-mcpgw` is one shared container that holds the addresses and secret request headers of the MCP servers listed under Services → MCP (`research mcp …`). The list lives on the host in a file only the operator can read and is mounted read-only into the gateway, which runs as the operator's uid; a secret is never shown again once saved, never passed on a command line or in an environment, and never copied into a project.

A project's agent or a box can use a listed server only when the operator wired it (Services → MCP → Wiring, the box window when a box is added, or `research mcp wire`). Each wired consumer gets its own token, written into that agent's own MCP server list inside its container; the gateway forwards a call only when the token is known, the call arrives from that token's own project network, and the server is on that consumer's list. The token never goes to the server: the gateway replaces it with the server's own secret headers. The host keeps the tokens in a file only the operator can read; the copy the gateway mounts holds their SHA-256 only. A token is readable inside its own project (it is that project's secret, and within a Docker-in-Docker project a box's token is readable by the project's root), and it is refused from any other project's network. Because the gateway makes the outbound call, a project with locked egress can use a wired server it could not reach itself: wiring is the operator's explicit grant.

The gateway is attached to each project's network at one fixed address, the last usable address of that network's range, initiates no connection except to the listed servers, and forwards no packets between networks. A box reaches it through one exception in the inner-bridge guard (that address, TCP 8888), beside the guard's Gitea exception; every other private address stays dropped. The gateway follows no redirect, and the page's Test follows one only to the same server. It is the only way to an MCP server of this list; a research (legacy) project's `mcp-proxy` above routes to its role services only.

### 10. MCP servers RS runs (shared)

A server on the gateway list can be one RS runs from a container image (`rs-mcpsrv-<name>`). Its settings (secret or not) are written by RS into a file on the host that only the operator can read (`services/mcp/run/<name>.env` in RS's data folder, outside the folder the gateway mounts) and handed to the container with `docker run --env-file`: they never appear on a command line, in a project, a box, a worker, a workspace file, the broker's logs or the folders the webui reads, and a secret is never shown again. Residual: the values are visible in `docker inspect` of that container to anyone who can run Docker on the host, who is root-equivalent there anyway.

Each server sits on a network of its own, created `--internal` and shared only with the gateway and the router, so no project and no other server can reach it, and it reaches neither. It has no route out of its own: RS injects its default route through `rs-router` after every start, and the router applies a locked project's rules to its range (ports 80 and 443, DNS to the configured resolvers, private ranges dropped) plus one allow per destination the operator named, resolved once when it is added. Docker never restarts the container by itself: a server that crashes, or that was running when Docker or the host restarted, stays stopped and its row says why, until Start, Restart or the next `research start` brings it back with its route. Should anything else start it, its network gives it no route out until RS injects one. The container runs with every capability dropped and `no-new-privileges`, publishes no port, mounts no host folder (its only storage is a named volume) and runs the image pinned by content digest at Add or Update, never a floating tag. Everyone wired to a server acts with its one credential.

A server RS runs from an npm or PyPI package runs in RS's own image (`rs-mcp-runner`) with the same network, router rules, settings file and hardening. The package is installed only at Add, at an Edit of its version and at Update, at the one exact version the operator gave (ranges and tags are refused), by a one-shot container on the server's own network that is given no setting and no secret header: the package's install scripts run there and never see a secret. It installs into a fresh package volume, which the server's container mounts read-only; a start runs what is installed and fetches nothing. The package name, version and command are each checked against the registry's own grammar and passed to the installer and the bridge as single arguments, never through a shell. The installed code itself runs with the server's settings, like an image's: a package is trusted with the credential it is given.
### 11. Offline copies and the offline library

An offline copy (⚙ → Project → Save for offline) is one HTML file holding a project's research as it stood: a lab project's record with its reports and figures, or a researcher's or companion's pages. It is built only for a Management session and holds no secret of RS's (no password, token or sign-in), but it holds the research itself in the clear, including whatever text the project's agents wrote: anyone who gets the file, or the browser that keeps it, can read it. A policy inside the file forbids it any request, so opening it sends nothing anywhere.

A browser where RS's service worker runs (the installed app on a phone, or any browser reaching RS on an address whose certificate it trusts) also keeps each saved copy in its offline library, in the site's own storage. A library copy opens in a sandbox: the worker serves it with a `sandbox` policy that does not allow the same origin, so the page gets an opaque origin of its own. Text an agent wrote, and the lab copy's scripts, therefore cannot read RS's cookies (the Management sign-in among them) or the page's storage, and cannot send RS a signed-in request; the same policy forbids every network request and form. The worker answers only the library, the library page's own files and a start of the app with no network; it never answers or keeps RS's live requests (`/broker/`, terminals, sessions, project pages), so nothing behind the sign-in is stored by it. The library page and the manifest are served without a sign-in and hold only the product's files. Clearing the site's data in the browser deletes the library.

## ◾ Host hardening (operator-applied)

RS installs nothing on the host outside its own containers: it never writes a host firewall rule, never changes a host service, and never checks whether you did.

**The projects need no host rule.** A project container's root (a user-namespaced root under sysbox, a real root under privileged dind) holds `CAP_NET_ADMIN` over the container's own network stack — the inner Docker daemon needs it — so it can replace the default route RS injected. On a Docker bridge that let it send traffic through the host past `rs-router`, and reach any host service listening on all interfaces (sshd by default) at the bridge's gateway. Every project network and each image build's network is therefore a macvlan network with no parent interface: Docker gives it a dummy parent that goes nowhere, and the host has no address and no route on it. A re-routed project can only send to its own neighbours: the router, which applies its egress rules, and the shared containers, which forward nothing. No host service answers on it.

Earlier versions of this page asked for two host firewall rules (a `DOCKER-USER` rule and an `INPUT` rule on interfaces named `rsn*`). They are no longer needed, and you can remove them (`iptables -D …` with the arguments you added them with). A project created before this change moves onto a network of the new kind at its next start and keeps its address range, its egress mode, its MCP servers and its SSH port. Reviews no longer have a network on the host: they run on the [runner](architecture/Runner.md), and `research start` removes their old network, `rs-reviewer`.

**What it costs.** Docker publishes no port on a network of this kind, so each project has a small relay container, `rs-ssh-<project>`, which publishes the project's SSH port and forwards it to the project. A machine whose Docker cannot make a macvlan network refuses to create or start projects, with an error that says so. A public address the host holds directly is not private: an open project reaches it through the router like any other internet address, so a service the host offers on such an address is as reachable from an open project as from the internet.

**sshd.** Bind the host's sshd to the address you actually use (`ListenAddress <LAN address>` in `sshd_config`) rather than every interface. Projects cannot reach it, but anything else on the host's own networks still can.

## ◾ Egress modes

The mode is set per-project at `project create` (Open, Locked or Allowlist also in the create form's Security box). The mode can be changed later from the project's ⚙ window (Project tab, Egress) or with `project update --egress`, and the change takes effect at once. The `research` workflow defaults to the operator's configured default (`DEFAULT_EGRESS` in `.env`, `open` unless changed); every other shipped workflow defaults to `locked`.

| Mode | What's allowed |
|---|---|
| `open` | All TCP/UDP/ICMP outbound except private (RFC1918 and link-local) and tailnet (100.64.0.0/10) destinations |
| `locked` | TCP/80, TCP/443, and UDP/TCP 53 to the configured resolvers (`SANDBOX_DNS`) only; no ICMP |
| `allowlist` | TCP/443 and TCP/80 to the hosts on the Allowlist only, through the router's filter (by the name the client asks for, never the address); name lookups answered by the router for listed names only; TCP to each pinned address and port; nothing else |

A project's network has no other way out, so this is all of its traffic.

The egress mode is set at `rs-router` and applies to *all* traffic from the project's subnet, including the supervisor's own outbound (e.g. for Claude Code's own API calls — those need 443 in every mode; under the allowlist the hosts Claude Code needs are among the Allowlist's default values, and the operator can remove them) and worker traffic.

The Allowlist is one list for the whole installation: every allowlist project gets exactly it. It is kept on the host in RS's settings file (`node/settings.json` in RS's data folder), outside every project, and changed only by the operator (Host → Defaults, or `research settings allowlist`); nothing a project writes in its own workspace or record changes what it may reach. It starts with default values (the agents' hosts, GitHub and the common package sources), and a saved list replaces them entirely. A save is pushed to every allowlist project at once.

**Pinned allows.** Traffic that carries no host name (SSH to a git server, a database protocol) can only be allowed by a pinned entry, `host:port`: the name is looked up on the RS host (never through a project's resolver) when the list is saved and at every push, and the router accepts TCP from each allowlist project's range to exactly those addresses on that port, ahead of the filter. A name that resolves to a private, tailnet, loopback or other non-public address is refused, and the router drops the private ranges before any pinned accept anyway. A pinned entry is weaker than a host entry: it allows anything that answers at that address and port, whatever its name, and the addresses are those of the last push until the next one.

The allowlist's residuals: a host name allows its whole site (`github.com` allows every repository on GitHub); a site behind a shared CDN that serves other sites under a listed name (domain fronting) is reachable through that name; a pinned address shared by several services (shared hosting, a CDN) opens all of them on that port; a bare-address https request is refused.

## ◾ Inner-bridge guard (always on)

`rs-inner-guard` installs two chains in the project container's own iptables. It is applied at every start before anything in the inner Docker may connect (see "The fence at start" below), and again after the host stages the project's Gitea wiring. Both are rebuilt in one transaction, so a live jump never points at an empty chain.

```
RS-INNER-GUARD (jumped to from DOCKER-USER, i.e. FORWARD):
  RETURN  -i <uplink>                 (traffic entering from the project network: the webui's probes into boxes, the published SSH port)
  RETURN  RELATED,ESTABLISHED
  DROP    ctstate DNAT                (a box reaching a published port through the project's address, whichever box it lands on)
  RETURN  ! -o <uplink>               (inner-to-inner: Docker's own isolation decides)
  RETURN  -d <gateway address> -p tcp --dport 8888                               (the shared MCP gateway: the last usable address of the project's network)
  RETURN  -d <gitea address> -p tcp --dport 3000                                 (when the project's Gitea wiring is staged)
  DROP    -d 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10

RS-INNER-GUARD-IN (jumped to from INPUT):
  RETURN  -i lo                       (the project's own loopback traffic)
  RETURN  -i <uplink>
  RETURN  RELATED,ESTABLISHED
  DROP
```

The uplink is the interface of the project's default route. The MCP gateway's address is computed from the uplink's own network at every start; the gateway itself decides who may use which server. The Gitea address is read from the project's staged wiring and validated as one IPv4 address; a value that fails validation is announced and skipped, the drops stand regardless. What the guard closes, measured: a box's connection to its project's sshd and editor, to the registry, and to another box's published port. What it keeps: the internet (a public destination's next hop is the private router, but the rule keys on the destination), Gitea over HTTP, the MCP gateway, and everything the project initiates toward its boxes. Residuals: boxes on one bridge still reach each other directly (a dev box has its own bridge for that reason); a box's `ping` of its gateway fails; the project's own root can remove the rules, and then reaches what the project itself reaches: its own network's neighbours and the router (see [Host hardening](#-host-hardening-operator-applied)).

**The fence at start.** The inner Docker restarts the containers it kept (boxes, role services) as soon as it starts, and the guard can only be applied once the project has its route through the egress router. So at every create, start and Update of a dind project, `rs-inner-fence` puts two chains up before the inner Docker starts:

```
RS-INNER-FENCE (jumped to from DOCKER-USER, i.e. FORWARD):
  DROP

RS-INNER-FENCE-IN (jumped to from INPUT):
  RETURN  -i lo
  RETURN  RELATED,ESTABLISHED
  DROP
```

While the fence is up, nothing in the inner Docker reaches the project container, a neighbour or the internet. RS puts the route in, applies the guard, reads the rules back (both jumps and the drop of all five private and tailnet ranges), and only then removes the fence. If the fence cannot go up, the inner Docker is not started; if the guard cannot be confirmed, the fence stays. Either way the create, start or Update fails and says that the project's boxes have no network; stop the project and start it again. A project image from before the fence is refused before anything is changed, until Rebuild all. The project's own root can remove the fence, as it can remove the guard. The containers of the search service and of image builds run from the same image without a fence: neither restarts an inner container by itself.
