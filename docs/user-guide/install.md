---
title: Install
parent: User guide
nav_order: 4
---
# Install

RS runs in containers. `research.py` starts them; the rest of the work is in the browser.

This page installs RS from a checkout of the repository. The second way is one compose file and RS's published images: [Install without a checkout](install-without-checkout.md).

**Before the first start: where RS keeps its files.** Three settings in `.env` decide it. The first `start` makes `.env` from `.env.example`, which puts everything in `~/.research-sandbox`; to use another disk, copy the file yourself first (`cp .env.example .env`) and edit it.

| Setting | What it names | When it is not set |
|---|---|---|
| `RS_DATA` | The data folder: the projects, their keys, the services' records, this machine's settings and the backups | RS stops with an error; it has no default |
| `RS_CACHE` | What RS can make again: the downloads, the box images, the logs | `cache/` in the data folder |
| `RS_DATASETS` | The folders that projects created in the browser may share | `datasets/` in the data folder |

Five more settings put what the containers write in folders of your choice; without them it is in Docker volumes. `RS_GITEA_DATA`, `RS_ALDINE_DATA` and `RS_SEARCH_DATA` are for the data of Gitea, Aldine and the runner, `RS_MCP_DATA` for the MCP servers RS runs, and `RS_INNER_DOCKER` for the projects' inner Docker. Make the folder with no access for anyone but you (`mkdir -m 700 <folder>`; RS refuses one that other users can enter), and set it before you first turn the service on, add the first MCP server or create the first project ([The services' data in a folder](on-disk.md#the-services-data-in-a-folder)).

Each is an absolute path; `${HOME}` may be used in it. A data folder that exists already has to belong to the user who runs `research.py`. Choose them before you create the first project: changing one later does not move what is already there. [What you get on disk](on-disk.md) lists what is in each folder.

A folder outside the data folder, named by any of these settings, also needs a line in a file `compose.override.yaml` that you make beside `compose.yaml`, with the same path on both sides:

```yaml
services:
  broker:
    volumes:
      - /mnt/disk/rs-cache:/mnt/disk/rs-cache
```

**1. Start RS** (builds the images the first time):

```bash
python research.py start
```

Builds all container images, starts RS's own container (**`rs-broker`**), which brings up the router, the browser UI and the shared services, and auto-caches the agent + editor dists if absent. RS comes back by itself after a reboot. Idempotent — re-run anytime, and after every change in `.env`, which takes effect only then; add `--rebuild` after a `git pull` or an edit of RS's code; it also pulls again each download that is stale. The image tree is layered so a rebuild only cascades where it must (a no-DIND base → the sysbox-DIND base → flavor leaves). Pins live in `versions.env`; `research images versions` prints them, with the versions `refresh` changed on this installation.

**2. Agent + editor dists** (auto on `start`):

The two agents — Claude Code and pi — and the code-server editor are **not baked into images**: they're built once into RS's cache folder and `cp`-deployed into every container at boot. `start` pulls Claude Code and the editor if missing; pull pi before you give a project pi, and touch the rest only to upgrade (the same downloads are on Host → Software):

```bash
python research.py agent show | pull | refresh [--agent claude|pi]   # the agent dists (default claude)
python research.py editor show | pull | refresh                      # the code-server editor dist
```

A DIND project requires a pulled agent dist; `start` guarantees Claude Code's. Upgrades are deliberate: `refresh` writes the newer version to `node/versions.local.env` in the data folder, which wins over the pin in `versions.env`, and a running project picks it up via **Update agents** in its ⚙ window's Agents section, or `project update-agent`, which deploys the cached agents into the project's own terminal and every running box live (no recreate; Claude Code's editor extension is reinstalled too), on every project type.

**3. Browser UI**. Choose the master password, once:

```bash
python research.py broker passwd
```

Open `https://localhost:7777`, accept the self-signed certificate, and set the same master password in the browser. To reach it from another machine, set `WEBUI_BIND` in `.env` to one address of this machine and run `start` again. To use RS from the command line only, set `WEBUI=off` in `.env` and run `start` again. See [The browser UI](browser-ui.md).
