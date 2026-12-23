---
title: What you get on disk
parent: User guide
nav_order: 6
---
# What you get on disk

RS keeps everything it writes on the host in one **data folder**, which `RS_DATA` in `.env` names (`~/.research-sandbox` as shipped). `<data>` below stands for it. [The data folder](#the-data-folder) lists the rest of it.

A project's files live under `<data>/projects/<proj>/workspace/`. RS keeps its own records of the project beside that folder, where the agents cannot reach them: `container.json` (what its container is built from: its kind, memory and CPU limits, SSH port, egress, editor and Reader switches, web app, and folders mounted by their full path), `folders.json` (its shared folders) and `exported-ports.json` (its app tabs and pass-through ports). Change those in the project's ⚙ window, not by hand. Without `container.json` a project cannot be started or updated. The bits you'll actually open, in `workspace/`:

- **What the agent writes**: in a `researcher` or `companion` project, the pages and folders listed under [Working with a researcher](workflows.md#working-with-a-researcher). A `lab` project keeps its research in one record, `.rs/track/track.sqlite`: read it in the Research tab, never open the file ([the record and its backups](lab.md#the-record-and-its-backups)).
- **`.rs/logs/claude/`** and **`.rs/logs/pi/`** — in every project, the agents' own session logs: each conversation you had with Claude Code or pi, as the agent wrote it.
- **`.rs/usage.json`** — the tokens and dollars the project's agents used, per model ([below](#what-the-agents-used)).

## The agents' session logs

Claude Code and pi write every session to a file of their own; resuming an earlier session reads it. Those files are kept in the project's folder, in `/workspace/.rs/logs/claude/` and `/workspace/.rs/logs/pi/`, for as long as the project exists: stops, starts and updates leave them alone, and they go when you destroy the project. The agents still find them at their usual places, `~/.claude/projects` and `~/.local/share/pi-agent/agent/sessions`, which are links to these folders.

- **Nothing is deleted by age.** Left to itself, Claude Code deletes sessions older than 30 days. RS sets `cleanupPeriodDays` in Claude Code's settings (`~/.claude/settings.json`) to 36500 days, which is 100 years, where it has no value. If you set a value yourself, yours stays, and Claude Code deletes by it. pi deletes nothing by itself.
- **A box keeps its own.** The logs of a box with an agent are in the box's folder, `/workspace/boxes/<box>/.rs/logs/` seen from the project. They survive a re-run of the box and go when the box is removed together with its folder.
- **Projects from before this.** Their logs are moved at the project's Update on RS's updated images. Until then they stay in the container, and Claude Code may delete those older than 30 days. Logs lost before the move cannot be brought back.
- **Boxes from before this.** A box keeps its logs from its first re-run on the updated images on. That re-run still starts from an empty home, as every re-run does, so what the box wrote before it is lost unless you copy it first, in the box's own terminal: `mkdir -p /workspace/.rs/logs/claude && cp -a ~/.claude/projects/. /workspace/.rs/logs/claude/` (for pi, `~/.local/share/pi-agent/agent/sessions/.` into `/workspace/.rs/logs/pi/`).

The logs hold everything that was said in the sessions, so treat the folder like the conversations themselves when you copy or share it.

## What the agents used

The numbers of [Host → Usage](browser-ui.md#usage) are added up from the session logs, inside each project, and kept in its folder:

- **`.rs/usage.json`**: the sums per agent and model, in total and for each of the last 30 days. A box with an agent has its own, `/workspace/boxes/<box>/.rs/usage.json` seen from the project.
- **`.rs/usage.sqlite`**: every call already counted. Deleting a session log therefore does not lower the numbers. Leave this file where it is: without it, only the logs still on disk can be counted again.
- **`.rs/usage-removed.json`**: the sums of the boxes you removed together with their folder, so their use stays in the project's numbers. It exists once you have removed such a box.

Destroying a project deletes its folder, so its usage goes with it.

## The data folder

This is the folder to back up. `RS_DATA` must be an absolute path and has no default: without it RS stops with an error.

| Folder | What is in it |
|---|---|
| `projects/<proj>/` | The project: `workspace/`, `container.json`, `folders.json` and `exported-ports.json`. The browser UI's container reads this folder, and the broker's `run/` in the cache, and nothing else here |
| `project-keys/` | Secrets of the projects: in `<proj>/`, its SSH password (`ssh-password`), the settings and API keys of its boxes (`box-env/`), the Gitea keys of its agent and boxes (`gitea/`), and which MCP servers they may call (`mcp.json`) |
| `services/gitea/`, `services/aldine/`, `services/search/`, `services/mcp/` | RS's own records and keys of each shared service: the keys of Gitea's own accounts and the reviews, the accounts of the runner, the MCP servers and their settings |
| `node/` | This machine's settings: Host → Defaults, your writing styles, your own box types and workflows, the versions you moved with Refresh (`versions.local.env`), the master password's hash and the audit log |
| `backups/` | The backup of the services, and the copies a restore or an upgrade took first |
| `datasets/` | The folders you can share with projects from the browser (**Share folders**). `RS_DATASETS` names another place |
| `cache/` | What RS can make again. `RS_CACHE` names another place |

The cache folder holds `downloads/` (the agents, the editor, the reader, Node.js, OpenKnowledge), `registry/` (the box images), `gateway/` (what the MCP gateway reads), `run/` (the broker's socket and the progress of operations), `logs/` (`broker.log` and the full log of each operation) and `locks/`. A copy of the data folder can leave it out. Do not empty it while RS is running: the broker's socket and the locks of running operations are in it.

What the containers themselves write is not here but in Docker volumes: Gitea's repositories, Aldine's papers, the runner's conversations, the MCP servers' data and each project's inner Docker. The [backup of the services](browser-ui.md#backup) covers the services' part; the projects and `project-keys/` are not in it.

**Choose the places before you create the first project.** Changing a setting later moves nothing: RS then looks in the new place, while the services made before keep using the old one. A project made before is not started from the old place: once you have moved its two folders, `projects/<proj>/` and `project-keys/<proj>/`, it needs an **Update**, and until then its Start says so. That Update leaves empty folders at the old place, owned by root, which Docker makes while RS copies the sign-ins out of the old container; remove them by hand.
