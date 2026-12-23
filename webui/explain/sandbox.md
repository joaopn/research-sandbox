# Sandbox workflow

A single confined container — ssh + an optional editor and an optional agent, **no
inner Docker**. The lean "just give me a box" workflow.

## What it is

A `docker` substrate project: one plain runc container (`rs-minimal`), not a
docker-in-docker host. You get a shell
(and, unless you turn it off, the code-server editor) behind the project's egress
filter. By default it boots **un-authed**, with Claude and the editor on; turn both
off in the New Project window for a genuinely minimal box.

## When to use

- You want a disposable, network-confined scratch box — run a script, try a
  package, poke at data — without inner Docker.
- You want an agent in a plain container, or no agent at all.

Reach for **sandbox-dind** if you want to spin *several* isolated boxes yourself.

## How it works

Creating the project launches one runc container with its default route
injected through `rs-router`, defaulting to **locked** egress (80/443, DNS to the configured resolvers only, no ICMP,
RFC1918 blocked) — enough for pip/apt/an LLM API, but not arbitrary ports or the
host LAN. There is no inner Docker daemon and no agent baked in. The New
Project window's agent badges turn Claude and pi on or off (each is deployed from
the host-cached dist at boot), and the editor is a card in its Extensions & MCPs
section.

## Orchestration

RSORCHESTRATIONSVG

## Components

- **The box** — one `rs-minimal` runc container: ssh + byobu, optional editor,
  optional agent CLI(s). No inner Docker, so it cannot spawn containers.
- **rs-router** — the project's egress filter; the real confinement (locked by
  default). **Open**, in the New Project window's Security box, allows the whole
  internet but never the local network.

## Lifecycle

New Project → **sandbox** → open the Shell (or Editor) tab → work → Destroy
(⚙ → Project → Destroy).
It's just the box.
