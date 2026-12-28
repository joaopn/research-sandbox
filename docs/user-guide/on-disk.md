---
title: What you get on disk
parent: User guide
nav_order: 6
---
# What you get on disk

RS keeps everything it writes on the host in one **data folder**, which `RS_DATA` in `.env` names (`~/.research-sandbox` as shipped). `<data>` below stands for it. [The data folder](#the-data-folder) lists the rest of it.

A project's files live under `<data>/projects/<proj>/workspace/`. RS keeps its own records of the project beside that folder, where the agents cannot reach them: `container.json` (what its container is built from: its kind, memory and CPU limits, SSH port, egress, editor and Reader switches, web app, and folders mounted by their full path), `folders.json` (its shared folders), `inner-docker.json` (only when its inner Docker is kept in a folder: where that is) and `exported-ports.json` (its app tabs and pass-through ports). Change those in the project's ⚙ window, not by hand. Without `container.json` a project cannot be started or updated. The bits you'll actually open, in `workspace/`:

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

This is the folder to back up. `RS_DATA` must be an absolute path and has no default: without it RS stops with an error. The folder has to belong to the user who runs `research.py`. A file or folder you give to a command has to be in it, or in the cache or datasets folder.

| Folder | What is in it |
|---|---|
| `projects/<proj>/` | The project: `workspace/`, `container.json`, `folders.json`, `exported-ports.json` and, when its inner Docker is kept in a folder, `inner-docker.json`. The browser UI's container reads this folder, and the broker's `run/` in the cache, and nothing else here |
| `project-keys/` | Secrets of the projects: in `<proj>/`, its SSH password (`ssh-password`), the settings and API keys of its boxes (`box-env/`), the Gitea keys of its agent and boxes (`gitea/`), and which MCP servers they may call (`mcp.json`) |
| `services/gitea/`, `services/aldine/`, `services/search/`, `services/mcp/` | RS's own records and keys of each shared service: the keys of Gitea's own accounts and the reviews, the accounts of the runner, the MCP servers and their settings |
| `node/` | This machine's settings: Host → Defaults, your writing styles (`styles/`) and your own skills (`skills/`), one `<name>.json` each, the project types that start with each skill (`skill-defaults.json`, there once you have changed one), your own box types and workflows, the versions you moved with Refresh (`versions.local.env`), the version of the images RS downloaded when it was installed [without a checkout](install-without-checkout.md) (`pulled-version`), the master password's hash and the audit log |
| `backups/` | The backup of the services, and the copies a restore or an upgrade took first |
| `datasets/` | The folders you can share with projects from the browser (**Share folders**). `RS_DATASETS` names another place |
| `cache/` | What RS can make again. `RS_CACHE` names another place |

The cache folder holds `downloads/` (the agents, the editor, the reader, Node.js, OpenKnowledge), `registry/` (the box images), `gateway/` (what the MCP gateway reads), `run/` (the broker's socket and the progress of operations), `logs/` (`broker.log` and the full log of each operation) and `locks/`. A copy of the data folder can leave it out. Do not empty it while RS is running: the broker's socket and the locks of running operations are in it.

What the containers themselves write is not here but in Docker volumes: Gitea's repositories, Aldine's papers, the runner's conversations and its download of the stealth browser, the MCP servers' data and each project's inner Docker. The [backup of the services](browser-ui.md#backup) covers the services' part; the projects and `project-keys/` are not in it.

**Choose the places before you create the first project.** Changing a setting later moves nothing: RS then looks in the new place, while the services made before keep using the old one. A project made before is not started from the old place: once you have moved its two folders, `projects/<proj>/` and `project-keys/<proj>/`, it needs an **Update**, and until then its Start says so. That Update leaves empty folders at the old place, owned by root, which Docker makes while RS copies the sign-ins out of the old container; remove them by hand.

## The services' data in a folder

For Gitea, Aldine, the runner, the MCP servers RS runs and the projects' inner Docker you can have the data in a folder of your choice instead of a Docker volume, for example on a larger disk. Each has a setting in `.env`; what has none is in Docker volumes.

| Setting | What RS makes in the folder it names |
|---|---|
| `RS_GITEA_DATA` | `rs-gitea-data/`; after an upgrade also `rs-gitea-data-<version>/`, while the previous version's data is kept beside it |
| `RS_ALDINE_DATA` | `rs-aldine-data/` (the papers) and `rs-aldine-secrets/` |
| `RS_SEARCH_DATA` | `rs-search-conversations/`, `rs-search-docker/` (the runner's own Docker, with its images) and `rs-search-stealth-browser/` (the [stealth browser](../architecture/Search.md#the-browser-tiers), about 2.4 GB once it is downloaded) |
| `RS_MCP_DATA` | `rs-mcpsrv-<server>-data/` for an MCP server with a data folder, and `rs-mcpsrv-<server>-pkg-<n>/` for one installed from a package |
| `RS_INNER_DOCKER` | `rs-docker-<project>/` for each project with inner Docker: its images, its containers and its boxes |

**Choose before you first turn the service on**, add the first MCP server or create the first project. Make the folder yourself and put its absolute path in `.env` (`${HOME}` may be used). RS makes the folders inside it; a folder that is not there is an error, so a disk that is not connected is noticed. A folder outside the data folder also needs its line in `compose.override.yaml` ([Install](install.md)), and so do a cache or datasets folder there. The files belong to the users the services run as, so reading them on the host can need root. The runner's own Docker and a project's inner Docker do not work on an overlay filesystem, which matters only when this machine is itself a container.

**The folder must be yours alone.** Make it as the user who runs RS, with no access for the group and others: `mkdir -m 700 <folder>`, or `chmod 700 <folder>` for one you have. RS refuses a folder that belongs to another user, one that other users can enter (sharing it through a group counts), and a link. The error says which folder it is and what is wrong with it. RS does not change the folder's owner or mode itself.

The reason is that the containers' files are on the host there, with the owners and modes the containers give them. The services' secrets are among them, and an MCP server could leave a program there that runs as root for any user who can reach it. Docker's own volumes are in a place only root can enter. Leave the owners and modes of the folders RS makes inside as they are: the containers need them.

If the folder is opened to others later, close it again. Until then RS gives the same error when you start or update a service, an MCP server or a project that has its data there, remove or destroy one, or back up or restore the services. RS stops nothing by itself: what is running keeps running until it is next stopped, and RS then does not start it again. A service that was running when the machine went down is started again by Docker itself when the machine comes back, without RS being asked.

**Changing the setting later moves nothing.** It decides where new data is made. Data still in a Docker volume goes on being used from there. Data in a folder the setting no longer names is not used: RS stops with an error that says where it is. Data found both in a volume and in the folder is an error too. A change in `.env` takes effect at the next `python research.py start`.

For a service, an MCP server or a project the error comes when you start or update it; what is running keeps running until it is next stopped. Removing the server or destroying the project works also then: its folder stays where it is, and a warning names it.

**To move a service, back it up and restore it**, with the [host commands](cli-reference.md#backup-of-the-services):

1. Take a backup.
2. Change the setting.
3. Restore the backup. The data is made anew where the setting says; an MCP server's package is installed again.

A project's inner Docker is not in that backup and cannot be moved: a project keeps it where it was made.

Data that was in a Docker volume is removed by the restore, like all data a restore replaces. Data that was in a folder stays there, because RS deletes nothing in a folder the setting does not name; remove it yourself when you no longer need it.

A backup does not hold the runner's own Docker. A runner that has it in a volume keeps using that volume after a restore. It does not hold the stealth browser either, because RS can download it again: with its switch on, the next Update or Restart of the runner does.

**What RS deletes there.** Only the folder of data you remove: the previous Gitea's data at **Discard**, the newer release's when you go back to the previous one, a service's old data when a restore replaces it, an MCP server's data and packages when you **Remove** it, its old package when an update or a new version replaces it, an earlier or unfinished download of the stealth browser when a new one replaces it, and a project's inner Docker when you **Destroy** the project. What an install or a restore that failed had made goes too. RS never deletes the folder you named or anything else in it, and refuses when a link stands in the place of one of its folders.
