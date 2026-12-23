---
title: Networking and egress
parent: Architecture
nav_order: 7
---
# Networking and egress

Every RS project has its own network. All outbound traffic from a project goes through one shared router, which applies that project's egress rules. The shared services (the box-image registry, Gitea, the web interface) are attached to each project network directly and do not pass through the router. Inside a project, workers and boxes sit on an inner network. They reach their MCP servers through the shared MCP gateway; in a research (legacy) project, workers reach the project's role services through an MCP proxy inside the project.

```mermaid
flowchart TD
  internet["Internet"]
  subgraph shared["Shared network"]
    router["Router"]
    webui["Web interface"]
    registry["Box-image registry"]
    gitea["Shared Gitea"]
    relayA["SSH relay A"]
  end
  subgraph netA["Project network A"]
    projA["Project container A"]
  end
  subgraph netB["Project network B"]
    projB["Project container B"]
  end
  projA -->|"default route"| router
  projB -->|"default route"| router
  router -->|"rules per project"| internet
  webui -.->|"joined directly"| netA
  registry -.->|"joined directly"| netA
  gitea -.->|"joined directly"| netA
  relayA -.->|"SSH, joined directly"| netA
  webui -.-> netB
```

## Project networks and the router

Each project gets its own Docker network, created with the project and removed when it is destroyed. RS points the project container's default route at the router, which is joined to every project network. Traffic between projects is blocked because each project network is separate, and by the router, which drops private destinations.

The **router** is one small container on the shared network. It filters traffic by source project network and masquerades it out. Its default policy is to drop, so a project without recorded rules has no egress. It also drops a packet whose source address does not belong to the network it arrived on, so a project cannot borrow another project's range to leave under that project's rules. Each project's rules are stored on the router's volume and replayed when the router starts; destroying a project removes them. `research start` builds the router's image each time and re-creates the router only when the image's content or its settings changed, so the running projects' open connections survive a start that changes nothing. A re-created router may join a project network at another address; the start then points each running project's default route at the new address and names the projects it changed.

A project network has **no side on the host**. It is a macvlan network with no parent interface: Docker gives it a dummy parent that goes nowhere, so the host has no address and no route on it. A project's root can change its own routes (its inner Docker daemon needs that right), but the only neighbours it can send to are the router and the shared containers, and none of the shared containers forwards packets. The router's rules therefore see all of a project's traffic, and no host service answers a project. Each image build's network is made the same way, because its container also runs its own Docker daemon.

Docker publishes no port on such a network, so each project has a small **SSH relay** container, `rs-ssh-<project>`, on the shared network. It publishes the project's SSH port on the host and forwards each connection to the project container by name, over the project network; it forwards no packets otherwise. It is made when the project is created or started, stopped with the project and removed when the project is destroyed.

A project made before this kind of network moves onto one at its next start or Update: RS takes the old network down and makes it again on the same address range, detaching and re-attaching the shared containers. The egress mode, the MCP openings and the MCP gateway's fixed address are all keyed on the range, so they carry over unchanged. A machine whose Docker cannot make a macvlan network refuses to create or start projects, with an error that says so.

## Egress modes

A project has one of three egress modes, Open, Locked or the allowlist, from its creation on. Private and link-local addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) are blocked in all three, which covers the operator's LAN, other Docker networks and the operator's tailnet.

| Traffic | Open | Locked | Allowlist |
|---|---|---|---|
| Private, LAN and tailnet addresses | blocked | blocked | blocked |
| Web (TCP 80, 443) | allowed | allowed | listed hosts only, through the filter |
| DNS | allowed | configured resolvers only | answered by the router, listed names only |
| Other ports and protocols (UDP 443 included) | allowed | blocked | blocked, except pinned addresses and ports (TCP) |
| Ping (ICMP echo) | allowed | blocked | blocked |

Projects resolve names through the configured resolvers, by default the public Quad9 servers; RS refuses private, loopback and tailnet addresses there. MCP servers are reached through the shared MCP gateway, never through a rule of the project's own: the router opens a named address and port only for a server RS runs and for the search service's VPN exits, on their own networks. Destroying a project removes every rule the router holds for its network range, and creating a project or building an image clears whatever is left on the range before adding its own rules.

The egress mode is chosen in the create form's Security box (Open, Locked or Allowlist; the Allowlist brings the installation's one list). The research workflow defaults to the operator's configured default (open unless changed); every other shipped workflow defaults to locked.

The mode can be changed later from the project's ⚙ window, on its Project tab, whether the project runs or not. The change rewrites the router's record for the project's network range; the router is the only place the mode is stored, so every later start replays the new mode. If a stopped project's network was removed, starting the project makes it again; the mode went with the old network, so the project comes back locked and the start says so. Switching to locked or to the allowlist also drops the connections the router is tracking for that range, because the router accepts packets of established connections before any per-project rule and would otherwise let them carry on.

## The allowlist filter

An allowlist project's web traffic and name lookups are handled by a **filter** (nginx) and a **resolver** (CoreDNS) that run inside the router, one of each for every allowlist project. The router redirects the project's TCP 443 and 80 and its DNS (port 53, UDP and TCP), whatever address they were aimed at, to them, and forwards nothing else from the project. Nothing inside the project is configured: every program and every container the project starts is covered.

```mermaid
flowchart LR
  proj["Allowlist project"] -->|"443, 80"| filter["Filter (in the router)"]
  proj -->|"DNS, to any resolver"| resolver["Resolver (in the router)"]
  proj -.->|"anything else: dropped"| router["Router"]
  filter -->|"listed name: connects to it"| site["Listed host"]
  resolver -->|"listed names only"| dns["Configured resolvers"]
```

The filter reads the name the client asks for (the TLS server name, or the HTTP Host header) without decrypting anything, checks it against the Allowlist, and connects to that name itself; a name off the list, or a connection with no name, is refused. The resolver answers listed names only and "no such name" for everything else, so the project cannot even learn other hosts' addresses. Both tell projects apart by the project's own address, which the redirect keeps. Their ports answer only allowlist projects' redirected traffic, on every router address. Each entry is an exact host or `*.domain`, matched without regard to case; an exact entry allows no subdomain, a `*.` entry not the domain itself.

Every allowlist project gets the same list: the installation's one **Allowlist**, a host setting the operator edits in Host → Defaults. Until the operator saves a list of their own it holds default values (the hosts Claude Code and pi need, GitHub, and the common package sources: PyPI, conda, npm, CRAN, Debian, Ubuntu, Docker Hub, Hugging Face); a saved list, even an empty one, replaces them entirely, and Back to default returns to them. A project only picks its mode.

```mermaid
flowchart LR
  list["The Allowlist (host settings)"] -->|"host and *.domain lines"| router["Router: filter and resolver, per allowlist range"]
  list -->|"host:port lines"| look["Looked up on the host"]
  look -->|"one accept per address"| router
```

The Allowlist is pushed to the router when a project is created on the allowlist or switched to it, to every allowlist project at once when the operator saves it, and to every allowlist project at `research start`. The router stores each range's copy beside the range's record and replays it with the record at every router start.

Pinned lines carry traffic with no host name (SSH to a git server): `host:port`, looked up on the host when the list is saved and at every push (a refusal when an address is private or tailnet), and the router accepts TCP to exactly those addresses on that port, after the private-range drops and before the project's final drop, and exempts them from the redirects. The last addresses found are recorded on the host for the panels that show the list.

Switching away, destroying the project or clearing a range for reuse removes the router's copy, its redirects, its accepts and its pinned allows (each marked with a comment, so the delete finds them whatever the stored file says). If the filter or the resolver is down, allowlist projects are refused at once; their traffic is never forwarded.

### What was refused

The filter and the resolver write one line for each refusal: the time, the project's address, how the name was asked for (TLS, HTTP or DNS) and the name, nothing else. A recorder in the router folds those lines, every second, into one record per allowlist range: each distinct name with its number of attempts, its last attempt and how it was asked for, at most 200 names, the oldest dropped. A refusal with no usable name (https to a bare address) is counted under one label. The ⚙ Project tab reads the record through the broker and shows it as "Blocked recently", leaving out names the Allowlist admits by now.

```mermaid
flowchart LR
  filter["Filter and resolver"] -->|"one line per refusal"| rec["Recorder (in the router)"]
  rec -->|"per range, 200 names"| record["Record (router memory)"]
  record -->|"broker read"| panel["⚙ Blocked recently"]
  panel -->|"Allow: save the Allowlist plus the name"| list["The Allowlist (host settings)"]
```

The record lives in the router's memory only: a router restart starts it empty, a reload of the filter keeps it, and switching the range away, destroying the project or clearing the range for reuse removes it, so the next project on a range sees none of it. Allow saves the Allowlist with the name added, the same save Host → Defaults makes, so it reaches every allowlist project at once.

## Shared services

The registry, Gitea and the web interface sit on the shared network and are also joined to every project network. A project reaches them by container name over its own network, without the router, which would block their private addresses. Each shared container keeps its own default route on the shared network. None of them forwards packets (only the router does), so a project that points its default route at one of them gets nowhere past the router. If one of these networks was removed while RS was stopped, `research start` detaches the shared containers from it and names it.

| Service | How projects reach it | Operator's side |
|---|---|---|
| Box-image registry | Read-only instance on each project network | Separate writable instance on a loopback port |
| Shared Gitea | Joined to each project network | Loopback port; Gitea tab in the web interface |
| Web interface | Joined to each project network, to open terminals, editors and tabs | Published on the address the operator chose |
| [Aldine](Aldine.md) (when turned on) | Not joined to project networks; only through the MCP gateway | The Aldine tab and Open, through the web interface |

Aldine is the exception to the table's first column: it sits on a network of its own shared only with the web interface and the MCP gateway, because its own login is off; its LaTeX compiler sits on an internal network with no route out.

The web interface joins project networks only to open connections into them; it refuses connections that arrive from a project's network. RS will not publish it on every host address (`0.0.0.0`). The dev lane's reviewer runs on the [runner](Runner.md), on a network of its own there, and leaves through the router under a locked project's rules.

## Inside a project

A project with an inner Docker daemon runs its workers, role services and boxes on an inner network, and a research (legacy) project also its MCP proxy. Their traffic leaves through the project container, so it also goes through the router. Single-container projects have no inner network.

```mermaid
flowchart TD
  subgraph proj["Project container"]
    agent["Project agent"]
    guard["Inner guard"]
    subgraph inner["Inner network"]
      proxy["MCP proxy (research legacy)"]
      workers["Workers"]
      roles["Role services"]
      boxes["Boxes"]
    end
    devbox["Dev box (own network)"]
  end
  workers -->|"role services"| proxy
  proxy --> roles
  agent -->|"starts"| workers
  inner --> guard
  devbox --> guard
  guard -->|"internet"| router["Router"]
  guard -->|"Gitea, MCP gateway"| shared["Shared services on the project's network"]
```

Workers, role services and boxes reach the MCP servers ticked for them under Services → MCP through the shared MCP gateway, which checks every caller's token (see [MCP servers](MCP-servers.md#wiring)).

The **MCP proxy** runs only in a research (legacy) project. It gives each of the project's role services one address, `mcp-proxy:8888/<name>/`, forwards a worker's requests to it, and logs one line per request in the project's workspace. It does not check who calls, so any worker on the inner network can call every role service of the project. Every other project type has no proxy.

The **inner guard** is always on in a project with an inner daemon. It drops new connections from inner containers to private and tailnet addresses and to the project container itself, so a box cannot reach its project's SSH server or editor, the host, the registry, or another box's published port. It allows the internet, Gitea's HTTP port and the shared MCP gateway's port. Boxes on the same inner network can still reach each other.

At every create, start and Update, nothing in a project's inner Docker reaches anything until the project's route through the router and the inner guard are in place. A **fence** that drops all of it goes up before the inner Docker starts, because the inner Docker restarts kept containers at once, and RS removes it only after it has read the guard's rules back. A start whose protections cannot be confirmed fails, with the fence still up. See [Security](../SECURITY.md#-inner-bridge-guard-always-on).

**Dev boxes** each run on their own small network instead of the inner network. It reaches the shared MCP gateway at its fixed address on the project's network, so it can be given the servers under Services → MCP like any other box; see [MCP servers](MCP-servers.md#wiring). It reaches Gitea directly at its project-network address, and the internet through the router; see [Dev lane](Dev-lane.md).

## Reaching a project from the browser

The web interface relays every in-project web surface (the project's editor, a box's editor, an exported port) on its own **origin port**, so each gets separate browser storage; all of them require the web interface login. An exported port whose app listens only on the container's loopback address is relayed by a small forwarder. It takes the port on the container's own address only while such an app listens on it inside the container, and gives it back about a second after the app stops, so a Docker publish of a registered port in the project (`docker run -p`, `docker compose up`) works. **Pass-through ports** are raw TCP ports a project claims for applications the relay cannot front, such as ones running their own TLS; they are not behind the login, so the application's own authentication protects them. Each project's SSH port is published on the host for remote-SSH editors, by the project's SSH relay. See [Browser and broker](Browser-and-broker.md).

## What RS does not do on the host

RS changes nothing on the host outside its own containers. It never writes host firewall rules, never changes host sysctls, and never checks whether the operator hardened the host. The router's IP-forwarding setting applies only inside the router container.

It needs no host rule either. A project network has no side on the host, so a project's root cannot route past the router through the host, and a host service listening on all interfaces (SSH by default) cannot be reached from a project. The two host firewall rules earlier versions of `docs/SECURITY.md` suggested are no longer needed.

## Design decisions

**Egress is enforced outside the project, by one shared router, on a network with no host side.** The project's root can change any rule and any route inside its own container, so the policy lives in a container the project does not control, and the project network gives it no other way out: no host address, no route, and shared neighbours that forward nothing. The costs are an SSH relay container per project, because Docker publishes no port on such a network, and that a machine whose Docker cannot make a macvlan network cannot run projects.

**Private, LAN and tailnet addresses are blocked in every egress mode.** The operator's LAN and tailnet, the host and other Docker networks are never reachable through the router. As a consequence shared services have to be attached directly, and an MCP server at a private or tailnet address is reached through the shared MCP gateway.

**Shared services are attached to project networks, not routed.** The registry and Gitea work offline and stay reachable without opening private ranges in the router. The cost is that they are neighbours of every project, so each has forwarding off, and the inner guard limits what boxes and workers can reach on that network.

**MCP servers are reached through the shared gateway, never through a rule of the project's own.** The gateway checks each caller, so a server reaches only the agents, boxes and workers it is ticked for, and a project needs no opening in the router for it. A research (legacy) project keeps an MCP proxy for its role services only.

**A start that cannot confirm its protections fails.** Boxes run code nobody has checked, so they get no connection before the guard is in place, not even for the second it takes to apply it, and a guard that could not be applied is an error rather than a warning in a log. The costs are that such a project stays without inner networking until it is stopped and started again, and that a project image from before the fence is refused until Rebuild all.

**RS never touches the host.** Host firewall rules, sysctls and services belong to the operator. RS closes the re-route and host-service paths with the kind of network it makes, so it needs no host rule.

**The allowlist filter runs inside the router, one for every project.** Switching a project to the allowlist is then a rule change, as Open and Locked are, nothing starts per project, and a refusal is immediate. The filter sees each container's own address. The cost: a failure of the filter cuts every allowlist project off at once, and the router image carries nginx and CoreDNS.

**The filter reads the name the client asks for, without decrypting, and connects to that name itself.** Nothing inside the project needs a proxy setting, so every program and every container it starts is covered, and lying about the destination address only reaches the listed site. The cost: a name allows its whole site, a shared CDN can front another site under a listed name, and traffic that carries no host name cannot be allowed by name.

**One Allowlist for the installation, with editable default values, pushed at once.** Every allowlist project reaches exactly the same list, kept in the host settings outside every project, so nothing a project writes can widen it and the operator has one place to look. It starts with the hosts the agents RS installs need and the common package sources, so an allowlist project works with nothing typed; the operator can edit it freely, removing what an agent needs included. A save reaches every allowlist project at once, so what Host → Defaults shows is what every project reaches; a project that cannot take it is named and the others still get it. The costs: one router apply per allowlist project at each save, no project can reach a host the others cannot, and a pi model provider's host is not among the default values (the operator adds it).

**Pinned lines are looked up on the host at each push.** A project's resolver answers listed names only and a project must not choose its own addresses, so the name is resolved where no project can reach, when the list is saved (a refusal there changes nothing) and again at every push (a save, a switch, a create on the allowlist, `research start`) so a moved service follows. A private or tailnet answer is refused. The cost: between two pushes the addresses can go stale, and an address allows everything that answers there on that port, which is why a pinned line is labelled weaker.

**Refused names are recorded by the router, and only the operator turns one into an entry.** An allowlist is usable only if finding a missing host costs a glance, so the filter records every refused name per project and the ⚙ window lists them with Allow. A project can make a row appear, by asking for any name; the list itself changes only through the operator's save in the browser, so an agent cannot widen what it reaches. The record holds the name and never a path or anything sent, and it is recent history kept in memory, bounded per project, not state. The costs: a router restart forgets it, and Allow adds the exact name (a site that needs a whole domain is added as `*.domain` in Host → Defaults).

**The router is the only resolver for an allowlist project.** Every lookup, whichever resolver it is aimed at, is answered by the router for listed names only, which closes the lookup channel a locked project still has (data encoded in lookups of a name under a domain someone controls).

**The egress switch is live, not applied at the next start.** The mode lives on the router, so changing it needs no restart of the project; locking a project should not wait for one, which is why the switch also cuts the connections already open.

**Each in-project web surface gets its own browser origin.** Separate ports keep each editor's browser storage apart while one login covers all of them. The cost is a reserved port range on the host.
