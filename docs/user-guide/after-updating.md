---
title: After updating RS
parent: User guide
nav_order: 20
---
# After updating RS

**0.11 is a breaking release.** An installation or a project made by an earlier version is not carried over: set it up anew ([Install](install.md)).

An update to RS's own code (a `git pull`) takes effect in two steps, in this order:

| Part of RS | Brought live by |
|---|---|
| RS itself: its commands, the browser UI, the runner, the container images, and the downloads RS copies into projects (Claude Code, pi with RS's rules extension for it, the editor, the Reader, Node and OpenKnowledge) | `python research.py start --rebuild`. It builds the images, then pulls again each download that reads "stale — re-pull" |
| What a project gets from RS: its container's image, its instructions, the working-mode and test-policy files, the box tool, the downloads | **Update** the project (⚙ → General), running or stopped |
| One download alone, without a rebuild | **Pull** on its row under Host → Software, or a command such as `python research.py agent pull --agent pi`; then **Update** each project that uses it. For an agent, **Update agents** in the project's ⚙ → Agents is enough, which deploys it without a new container |

**Installed [without a checkout](install-without-checkout.md)?** The first step is then to change the version in the compose file and deploy it again, which downloads the images of that version, and then to press **Pull** on each row under Host → Software that reads "stale — re-pull". The second is the same.

The cost is the rebuild time and one Update per project, which interrupts the work running in it. During the rebuild the browser UI goes away for a moment, and open terminals and editor tabs are cut; the projects keep running. Searches that run or wait end when the runner changed. While RS works on something, such as a create or a review, the rebuild is refused and names it: run it again afterwards.

**Rebuild all** in the browser (Host → Software) does not bring an update: it builds the images of the version RS already runs.

A download is stale when a version in it is not the one RS is set to, or when RS's own files inside it (the agents, the editor and the Reader carry some) have changed. Its row under Host → Software names what differs. A download you never pulled stays absent. If one cannot be renewed, for example without a network, its old copy stays, the rest goes on, and the rebuild ends with an error that names it. A rebuild and a Pull use the versions RS is set to; only **Refresh** looks for newer releases.

A stop and start brings none of this: Start runs the project's own container again, as it was left. A project that was not updated keeps working as before. An action that needs the new version there is refused with a message.

**What an Update does.** The project gets a new container. Its `/workspace`, its sign-ins, its folders and, where it has one, its inner Docker are kept, and so is what was installed outside `/workspace`; running work is interrupted. Its boxes run again on the current image, except those stopped with `rs-sandbox stop`, which stay stopped. RS keeps the previous container until the new one has passed its start checks. If a check fails, the Update says which, and the project is left stopped on its previous version: press **Start** to go on with that version. If the project's container was made for another data folder, Start is not possible: fix the cause, then press **Update** again. After an Update that finished there is no way back to the previous version. An Update that was cut off, for example because the machine went down, is finished by pressing **Update** again; until then the project cannot be started.

**What was installed outside `/workspace`.** The Update window has a tickbox, **Keep what was installed outside /workspace**, on by default. With it on, the tools that you, an agent or the setup script installed (with `pip`, `npm`, `apt` or by hand, in the home, `/usr/local` or `/opt`) are there after the Update. Files you changed that also come with RS, such as `~/.bashrc`, are RS's new ones, and the result names them. When RS's Python changed its version, its `pip` packages have to be installed again; the result names those too. Changes under `/etc` are not kept. The project also has new [SSH host keys](security-model.md), so an SSH client that connects to it directly reports a changed key. If something cannot be brought over, for example an `apt` package while the network is down, the Update fails and names it, and the project is left stopped on its previous version. Untick the box for a clean container: when that happens, or when an install is what broke the project. On the command line that is `python research.py project update <name> --fresh`.

A Workflow switch (Planner, Subagents, Checks) changed on a project that was not updated yet writes RS's current instructions into it, at Start or at once on a running project, while its tools stay on its older version.

A `researcher` or `companion` project needs its image to carry the memory command its instructions describe. On an older image its Update ends with an error that names **Rebuild all**, and its memory is not set up until the rebuild and another Update.

## Updating Sysbox

**An update of Sysbox can remove the container of every project that runs under it.** Sysbox's [own guide](https://github.com/nestybox/sysbox/blob/master/docs/user-guide/install-package.md#upgrading-sysbox-or-sysbox-enterprise) updates it by uninstalling the old version first, and asks you to remove the containers that run under it before that. RS makes a project's container anew when you start the project, but not everything comes back:

| Kept | Lost with the container |
|---|---|
| `/workspace`, with the session logs in it | The agents' sign-ins |
| The project's limits, folders, egress, SSH port and ⚙ settings | A GitHub key and git name given at create |
| The inner Docker's images and boxes | What was installed or set up outside `/workspace` |

1. Note what you installed outside `/workspace` in each project, and copy what you need from there into `/workspace`.
2. Stop every project with an inner Docker. A project that runs `--privileged` is not affected.
3. Update Sysbox as its guide says. Only the containers that run under Sysbox have to go: those of the projects with an inner Docker, and the runner's (`rs-search`). The guide's install steps also suggest a command that removes every container on the machine: it would take RS's shared services and your single-container projects too.
4. Run `python research.py start`. It brings the runner back, if it was on.
5. In the browser, open Host → Projects. A project whose container is gone is listed as **orphaned**: press **Start** on its row, for each one. **Do not press Destroy**, which deletes its workspace. A project that still has its container starts from the sidebar as usual.
6. Sign the agents in again in each project that got a new container.

A start of all projects at once (`python research.py project start --all`) leaves out those whose container is gone. [Projects](../architecture/Projects.md) says when such a start is refused.

## MCP servers run from a package

After an update that changed RS's image for them, an MCP server that RS runs from a package does not start again once it has stopped, for example after a reboot. Press **Update** on its row under Services → MCP, which installs the package again.
