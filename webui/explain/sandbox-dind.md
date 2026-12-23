# Sandbox-dind workflow

A docker-in-docker project with an **agent you pick** (Claude is on by default): a
shell from which *you* spin up isolated boxes via `rs-sandbox`.

## What it is

A `dind-sysbox` project using the `rs-sandbox-dind` overlay: an isolated
DIND substrate with the **agents you pick** in the New Project window: Claude (on by
default), pi, both or none. Its top-level container gives you a shell whose
job is to launch and tear down isolated boxes inside its inner Docker daemon.

## When to use

- You want to run several independent, isolated boxes and drive them yourself.
- You want DIND isolation + per-box containment with or without an agent in the loop.

Reach for **sandbox** if a single confined box is all you need.

## How it works

The project's container (`rs-sandbox-dind`) boots the inner Docker daemon and the
`rs-inner` bridge itself, then you use the
in-container `rs-sandbox` CLI to create blank isolated boxes (`rs-box-<name>`).
Boxes draw from the PI IP range, sit behind the project's (locked-by-default)
router egress, and boot un-authed — containment is router + no-creds + container
isolation. Agents and the editor are delivered per-box from the host-cached dists.

## Orchestration

RSORCHESTRATIONSVG

## Components

- **Project container** — `rs-sandbox-dind`, with the agents you picked; runs the
  inner Docker daemon and `rs-inner` bridge; you drive it via its shell + `rs-sandbox`.
- **Isolated boxes** — `rs-box-<name>` containers you create/destroy on demand;
  isolated from each other and the host.
- **rs-router** — the project's egress filter (locked by default) for every box.

## Lifecycle

New Project → **sandbox-dind** → open the Shell tab → `rs-sandbox` create
boxes as needed → work in them → tear boxes down → Destroy the project
(⚙ → Project → Destroy).
