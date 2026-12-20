---
title: Networking and egress
parent: Architecture
nav_order: 7
---
# Networking and egress

Every RS project has its own network. All outbound traffic from a project goes through one shared router, which applies that project's egress rules. The shared services (the box-image registry, Gitea, the web interface) are attached to each project network directly and do not pass through the router. Inside a project, workers and boxes sit on an inner network. They reach their tools through the shared MCP gateway, or through an MCP proxy inside the project for the servers granted by host command.

```mermaid
flowchart TD
  internet["Internet"]
  subgraph shared["Shared network"]
    router["Router"]
    webui["Web interface"]
    registry["Box-image registry"]
    gitea["Shared Gitea"]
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
  webui -.-> netB
```

## Project networks and the router

Each project gets its own Docker bridge network, created with the project and removed when it is destroyed. RS points the project container's default route at the router, which is joined to every project network. Traffic between projects is blocked by Docker's isolation between bridges and by the router, which drops private destinations.

The **router** is one small container on the shared network. It filters traffic by source project network and masquerades it out. Its default policy is to drop, so a project without recorded rules has no egress. Each project's rules are stored on the router's volume and replayed when the router starts; destroying a project removes them.

Project networks are plain bridges, not Docker "internal" networks, because Docker drops published ports on internal networks and the project's SSH port would stop working. Egress control therefore rests on the injected route and the router's rules.

## Egress modes

A project is created with one of two egress modes. Private and link-local addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16) and the shared range Tailscale uses (100.64.0.0/10) are blocked in both, which covers the operator's LAN, other Docker networks and the operator's tailnet.

| Traffic | Open | Locked |
|---|---|---|
| Private, LAN and tailnet addresses | blocked | blocked |
| Web (TCP 80, 443) | allowed | allowed |
| DNS | allowed | configured resolvers only |
| Other ports and protocols | allowed | blocked |
| Ping (ICMP echo) | allowed | blocked |
| A granted external MCP (its address and port) | allowed | allowed |

Projects resolve names through the configured resolvers, by default the public Quad9 servers; RS refuses private, loopback and tailnet addresses there. A granted external MCP gets its own allow rule for that one address and port, ahead of the block on private and tailnet addresses. Removing that grant needs the router running: the router keeps a record of each rule and restores it at its next start, so with the router stopped the removal is refused and the access stays until it is removed with the router up. Destroying a project removes these MCP rules with its other rules, and creating or reviewing a project clears any MCP rules left on its network range before adding its own.

The egress mode is chosen in the create form. The research workflow defaults to the operator's configured default (open unless changed); every other shipped workflow defaults to locked.

The mode can be changed later from the project's ⚙ window, on its Project tab, whether the project runs or not. The change rewrites the router's record for the project's network range; the router is the only place the mode is stored, so every later start replays the new mode. If a stopped project's network was removed, starting the project makes it again; the mode went with the old network, so the project comes back locked and the start says so, and an MCP granted to it has to be granted again. Switching to locked also drops the connections the router is tracking for that range, because the router accepts packets of established connections before any per-project rule and would otherwise let them carry on.

## Shared services

The registry, Gitea and the web interface sit on the shared network and are also joined to every project network. A project reaches them by container name over its own bridge, without the router, which would block their private addresses. Each shared container keeps its own default route on the shared network. None of them forwards packets (only the router does), so a project that points its default route at one of them gets nowhere past the router. If one of these networks was removed while RS was stopped, `research start` detaches the shared containers from it and names it.

| Service | How projects reach it | Operator's side |
|---|---|---|
| Box-image registry | Read-only instance on each project network | Separate writable instance on a loopback port |
| Shared Gitea | Joined to each project network | Loopback port; Gitea tab in the web interface |
| Web interface | Joined to each project network, to open terminals, editors and tabs | Published on the address the operator chose |
| [Aldine](Aldine.md) (when turned on) | Not joined to project networks; only through the MCP gateway | The Aldine tab and Open, through the web interface |

Aldine is the exception to the table's first column: it sits on a network of its own shared only with the web interface and the MCP gateway, because its own login is off; its LaTeX compiler sits on an internal network with no route out.

The web interface joins project networks only to open connections into them; it refuses connections that arrive from a project's bridge. RS will not publish it on every host address (`0.0.0.0`). The dev lane's pull-request reviewer runs on a separate bridge with locked egress.

## Inside a project

A project with an inner Docker daemon runs its workers, role services, boxes and the MCP proxy on an inner network. Their traffic leaves through the project container, so it also goes through the router. Single-container projects have no inner network.

```mermaid
flowchart TD
  subgraph proj["Project container"]
    agent["Project agent"]
    guard["Inner guard"]
    subgraph inner["Inner network"]
      proxy["MCP proxy"]
      workers["Workers"]
      roles["Role services"]
      boxes["Boxes"]
    end
    devbox["Dev box (own network)"]
  end
  workers -->|"tools"| proxy
  roles -->|"tools"| proxy
  boxes -->|"tools"| proxy
  agent -->|"starts"| workers
  inner --> guard
  devbox --> guard
  guard -->|"internet, MCP upstreams"| router["Router"]
  guard -->|"Gitea, MCP gateway"| shared["Shared services on the project's network"]
  proxy -.->|"MCP servers"| upstream["Granted MCP servers"]
```

The **MCP proxy** is the route from workers and boxes to tools, and the only one to a granted server at a private or tailnet address. A granted server at a public address can also be reached directly, and the proxy does not log such a connection. The proxy gives every granted MCP one address, `mcp-proxy:8888/<name>/`, forwards requests to the real server, and logs one line per request in the project's workspace.

The grant is per project. A worker is told only of the servers named at its spawn, but the proxy does not check who calls, so any worker or box on the inner network can call every granted server. The router blocks a server that was not granted only at a private or tailnet address; one at a public address is reachable as far as the egress mode allows.

The **inner guard** is always on in a project with an inner daemon. It drops new connections from inner containers to private and tailnet addresses and to the project container itself, so a box cannot reach its project's SSH server or editor, the host, the registry, or another box's published port. It allows the internet, Gitea's HTTP port, the shared MCP gateway's port and the proxy's granted upstreams. Boxes on the same inner network can still reach each other.

**Dev boxes** each run on their own small network instead of the inner network. A dev box has no route to the project's MCP proxy. It reaches the shared MCP gateway at its fixed address on the project's network, so it can be given the servers under Services → MCP like any other box; see [MCP servers](MCP-servers.md#wiring). It reaches Gitea directly at its project-network address, and the internet through the router; see [Dev lane](Dev-lane.md).

## Reaching a project from the browser

The web interface relays every in-project web surface (the project's editor, a box's editor, an exported port) on its own **origin port**, so each gets separate browser storage; all of them require the web interface login. An exported port whose app listens only on the container's loopback address is relayed by a small forwarder. It takes the port on the container's own address only while such an app listens on it inside the container, and gives it back about a second after the app stops, so a Docker publish of a registered port in the project (`docker run -p`, `docker compose up`) works. **Pass-through ports** are raw TCP ports a project claims for applications the relay cannot front, such as ones running their own TLS; they are not behind the login, so the application's own authentication protects them. Each project's SSH port is published on the host for remote-SSH editors. See [Browser and broker](Browser-and-broker.md).

## What RS does not do on the host

RS changes nothing on the host outside its own containers. It never writes host firewall rules, never changes host sysctls, and never checks whether the operator hardened the host. The router's IP-forwarding setting applies only inside the router container.

Two paths stay open until the operator closes them. A project's root can replace the injected route and send traffic past the router, and a host service listening on all interfaces (SSH by default) can be reached from a project at its bridge gateway. Every project bridge has a host interface name starting with `rsn`, so two generic host rules close both paths; they are listed as operator-applied suggestions in `docs/SECURITY.md`.

## Design decisions

**Egress is enforced outside the project, by one shared router.** The project's root can change any rule inside its own container, so the policy lives in a container the project does not control. The cost is that a project root can still route around the router until the operator applies the host rule.

**Private, LAN and tailnet addresses are blocked in every egress mode.** The operator's LAN and tailnet, the host and other Docker networks are never reachable through the router. As a consequence shared services have to be attached directly, and an MCP at a private or tailnet address needs its own allow rule.

**Shared services are attached to project networks, not routed.** The registry and Gitea work offline and stay reachable without opening private ranges in the router. The cost is that they are neighbours of every project, so the inner guard limits what boxes and workers can reach on that bridge.

**Tools granted by host command are reached through one proxy per project.** Workers and boxes get one stable address per MCP. The grant is per project, so every worker and box on the inner network can call every granted server. A server only one worker may use belongs in a project of its own, or on the list under Services → MCP, where the shared gateway checks each caller. Dev boxes, on their own networks, reach the gateway and not the proxy.

**RS never touches the host.** Host firewall rules, sysctls and services belong to the operator; RS documents the two rules it needs and keeps working when they are applied. Until then, the re-route and host-service paths stay open.

**The egress switch is live, not applied at the next start.** Like an MCP grant, the mode lives on the router, so changing it needs no restart of the project; locking a project should not wait for one, which is why the switch also cuts the connections already open.

**Each in-project web surface gets its own browser origin.** Separate ports keep each editor's browser storage apart while one login covers all of them. The cost is a reserved port range on the host.
