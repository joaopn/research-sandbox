---
title: FAQ
parent: User guide
nav_order: 22
---
# FAQ

<details markdown="1">
<summary><strong>What happens if I `/clear` mid-session?</strong></summary>

In a lab, researcher or companion project, generally safe: the agent is told again where the work stands, from the project's record or memory. But what you only agreed in the conversation (e.g. "we said we would try X next") is not on disk. Ask the agent to record it first if you don't want to lose it.

</details>

<details markdown="1">
<summary><strong>Can I use this on macOS / Windows?</strong></summary>

Untested, and on macOS refused for most accounts: RS works only for user id 1000, and a macOS account usually has another. Sysbox is Linux only, and whether DIND-under-`--privileged` works on your Docker Desktop is open. Linux is the supported path.

</details>

<details markdown="1">
<summary><strong>How do I share results with collaborators?</strong></summary>

For a lab, researcher or companion project, **Save for offline** (⚙ → Project) gives you one file with the research, which anyone can read in a browser without RS (see [Lab projects](lab.md#saving-for-offline-reading) and [Workflows](workflows.md#saving-for-offline-reading)). The data, scripts and figures are plain files in `projects/<proj>/workspace/` of the [data folder](on-disk.md#the-data-folder). Copy them, sync them, commit them — whatever your group does.

</details>

<details markdown="1">
<summary><strong>Can I run this without Sysbox?</strong></summary>

Yes — `--dind privileged` falls back to running the project's container with `--privileged`. Functional, but the project's container boundary is weaker. Sysbox is strongly preferred where available.

</details>

<details markdown="1">
<summary><strong>How do I migrate existing projects after editing RS's code?</strong></summary>

Rebuild the images, then **Update** each project (⚙ → Project, or `python research.py project update <name>`). The project gets a new container from the rebuilt image; its workspace, sign-ins, inner Docker and what was installed outside `/workspace` are kept; untick **Keep what was installed outside /workspace** (`--fresh`) for a clean container. A stop and start keeps the version the project has. See [After updating RS](after-updating.md).

</details>
