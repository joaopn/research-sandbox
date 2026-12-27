---
title: After updating RS
parent: User guide
nav_order: 20
---
# After updating RS

An update to RS's own code (a `git pull`) reaches the running system in parts. Each part is brought live by one step:

| Part of RS | Brought live by |
|---|---|
| Host commands (`research.py …`) | Nothing; each command runs the current code |
| The broker | `python research.py broker stop`, then `python research.py broker start`; it loads the code once, when it starts |
| The browser UI | `python research.py webui start --rebuild`; its pages are built into its image |
| What a project gets from RS: its instructions, the working-mode and test-policy files, the box tool | **Update** the project (⚙ → Project), running or stopped |
| Container images, and the downloads RS copies into projects: Claude Code, pi (with RS's rules extension for it), the editor, the Reader, Node and OpenKnowledge | `python research.py start --rebuild` (or **Rebuild all** in the browser, Host → Software), then **Update** each project. The rebuild builds the images, then pulls again each download that reads "stale — re-pull" |
| The runner, which searches and security reviews run on | **Restart** under Services → Runner, or `python research.py start`; Rebuild all does not build its images. Projects stay connected |
| One download alone, without a rebuild | **Pull** on its row under Host → Software, or a command such as `python research.py agent pull --agent pi`; then **Update** each project that uses it. For an agent, Update in the project's ⚙ → Agents is enough, which deploys it without a new container |

When it is unclear which parts an update touched, do all of them. The cost is the rebuild time and one Update per project, which interrupts the work running in it.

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

## Once: the update that makes four images smaller

An MCP server that RS runs from a package is not started after this update; its row under Services → MCP says so. Press **Update** on that row once: it installs the package again.

## Once: the update that takes the stealth browser out of the images

The search service's [stealth browser](../architecture/Search.md#the-browser-tiers) is no longer part of RS's images. It is a download of about 1.3 GB, made when you ask for it, and kept when the runner is restarted, updated or turned off.

Restart the broker, rebuild the browser UI and restart the runner (**Restart** under Services → Runner), as in the table above. The runner's container is made anew once: running and waiting searches and reviews end, and projects stay connected. What you see then depends on what was saved under Services → Search → Settings:

| Before the update | After it |
|---|---|
| You had saved the searcher's settings with **Stealth browser** on | It is still on. **Restart** downloads the browser as its last step and says so first. Until that has finished, searches run without it. `python research.py start` brings the runner to the new version too, but downloads nothing: press **Restart** afterwards, or **Save** in the searcher's settings |
| You had never saved the searcher's settings, or not since the two browser switches exist | **Stealth browser** was on and now reads as off. To use it, switch it on and press **Save**, which asks before it downloads the browser |
| You had switched it off | Nothing changes |

## Once: the update that gives the router's image a fixed name

The router's image is now named `rs-router`, like RS's other images. The first `python research.py start` after this update makes a new router container from it, which cuts the open connections of running projects once; RS then points each running project at the new router. The image under its earlier name, which came from the name of the checkout's folder, stays on the machine unused.

## Once: the update that lets RS run under any user id

The user inside every project and box now gets the user and group ids of the user RS runs as. Before, that user always had id 1000, and RS worked only for an operator with the same id. RS still does not run as root.

1. **Rebuild all** in the browser (Host → Software), or `python research.py start --rebuild`. Until then, creating and updating a project is refused with a message that names Rebuild all, and nothing about the project is changed. Adding a box to a project that does not hold a box image yet is refused the same way.
2. Restart the broker and rebuild the browser UI, as in the table above.
3. **Update** each project. A project you have not updated keeps working, and its Start and Stop work as before.

In an updated project, a `docker exec` that names no user runs as root; [Debugging](debugging.md#a-command-in-a-project-or-box-from-the-host) shows how to name the user.

## Once: the update that checks Sysbox

RS now needs Sysbox 0.7.2 or newer where it uses Sysbox. Version 0.7.1 is no longer enough, because it has published security holes that let root in a project take over the host. With a version older than 0.7.2, creating, starting and updating a project with its own inner Docker is refused. Turning on or restarting the runner and building an image from a repository are refused too. The message names the version it found. Projects that are running keep running, and so does the runner. Update Sysbox on the machine as [Updating Sysbox](#updating-sysbox) describes, because the update can remove the projects' containers; then press **Start** again. A machine without Sysbox is not affected.

## Once: the update that makes Start a plain start

Start used to give a project with an inner Docker (DIND) a new container every time. It now runs the same container again, in seconds, with everything in it kept: installs outside `/workspace`, the inner Docker and the boxes that were running. RS's own changes arrive with the project's **Update** instead.

A single-container project (such as `sandbox`) follows the same rule: it used to take RS's instructions at every start, and a new container when its app's version or its folders had changed. All of that now comes with its Update, which it had no button for before.

These projects need one Update each before they can start again: every DIND project made before this, and a single-container project made before RS moved its helper commands (November 2026) that was not started since. Other single-container projects start without one.

1. **Rebuild all** in the browser (Host → Software), or `python research.py start --rebuild`.
2. Restart the broker and rebuild the browser UI, as in the table above.
3. For each of these projects, open ⚙ → Project and press **Update**. It works on a stopped project, and the project runs afterwards. On a host with Sysbox, a DIND project's first Update copies its images into its inner Docker once more, which takes a few minutes.

Until its Update, such a project's Start is refused with "This project was made by an older version of RS. Update it to bring it to the current version.", and nothing about it is changed. Projects that are running keep running.

## Once: the update that blocks links to the Anthropic account

Each project and each Claude box now has a switch, **Block links to the Anthropic account**, on by default. A project created before this update is blocked from its next Update, and a box from its next run: Claude there loses your claude.ai connectors, Remote Control, Claude in Chrome and claude.ai artifacts. To keep them, open the project's ⚙ window, Agents section, and choose **Allow** on the project's row or the box's row. Claude sessions started afterwards have them again. A project that already exists gets the block on claude.ai artifacts at its next Update, while the block is on.

## Once: the update that blocks auto mode

Each project and each Claude box now has a switch, **Block auto mode**, on by default. Claude Code can offer to switch to its auto mode; accepting made auto mode the default of every later session, and bypass was no longer offered. While the switch is on, Claude Code does not offer auto mode, and a saved auto mode is set back to bypass.

Restart the broker once and rebuild the browser UI, as in the table above. A project created before this update follows at its next **Start**; it needs no Update for it. Its boxes follow only after the project's next **Update**, because the tool that starts boxes lives inside the project; until then a box has no row for auto mode in the ⚙ window, and adding a box with auto mode allowed is refused with a request to update the project. The change reaches Claude sessions started afterwards: close a session that is in auto mode and resume it. To use auto mode, open the project's ⚙ window, Agents section, and choose **Allow** on the row **Auto mode**, or on the box's row.

## Once: the update that makes the web block a choice

Dev, researcher, companion and lab projects now have two tickboxes in their ⚙ window, under Agents: **Block the agent's own web search** and **Block handmade subagents**. At its next Update, a researcher or lab project whose agent is connected to `search` keeps its own web blocked, as it was; every other project starts with both unticked. The block no longer ends when search is switched off or disconnected. To give such an agent its own web back, untick the box.

## Once: the update that lets searches run on pi

Restart the broker once, rebuild the browser UI, and restart the runner once (**Restart** under Services → Runner), as in the table above. Then **Searcher** under Services → Search → Settings can use Claude Code or pi. Your saved settings stay and mean Claude Code. Until the runner is restarted, saving pi is refused with a message that says to restart it.

## Once: the update that brings accounts

The security review and the search service sign in with accounts, which you add under Services → Accounts. The tokens and API keys you stored for them before are not read, so reviews and searches refuse until their account is added:

1. Restart the broker once, rebuild the browser UI, and restart the runner once (**Restart** under Services → Runner), as in the table above.
2. Under Services → Accounts, add the Claude token (run `claude setup-token` in a project's terminal tab), or the API key of each provider you use with pi.
3. Press **Delete these files** there. It removes the files with the older tokens and keys.

The agent and model you chose for searches and for reviews stay.

How many searches run at once is set on the account now, 2 for a new one. The number you had under Services → Search → Settings is not carried over: set **runs at once** on the account's row.

Three host commands are gone: `research dev reviewer-token`, `research search token` and `research search token-clear`. `research accounts` replaces them.

## Once: the update that runs security reviews on the runner

A security review now runs on the same service as searches, the runner, so the runner has to be on. Restart the broker once, rebuild the browser UI, and restart the runner once (**Restart** under Services → Runner), as in the table above. If the runner is off, turn it on there instead. Until the runner is restarted, a review fails with a message that says to restart it.

Reviews now count toward the account's **runs at once**, together with searches. Raise that number under Services → Accounts to run more of them at a time.

The network reviews used before, `rs-reviewer`, is removed at the next `python research.py start`.

## Once: the update that gives the runner its own page

The service that searches and reviews run on is now called the runner. It is turned on, off, updated and restarted under Services → Runner, no longer under Services → Search → Settings. Restart the broker and rebuild the browser UI, as in the table above; an installation where search was on needs nothing more and stays connected. After you turn the runner off and on, switch search on again, on the same page, and tick it again for each project and box under Services → MCP.

`research search on | off` now only switches search; `research runner on | off` turns the runner on and off.

## Once: the update that holds boxes back at start

A project with an inner Docker now keeps everything in that Docker offline at each start until its route through the router and its inner guard are in place. The project image has to carry this, so after the update, rebuild the images once: **Rebuild all** in the browser (Host → Software), or `python research.py start --rebuild`. Until then, creating or starting such a project is refused with a message that names Rebuild all, and nothing about the project is changed. An image build on images from before 2026-12-19 is refused until then as well, saying that the builder's inner firewall is not in place. Projects that are running keep running. Single-container projects are not affected.

## Once: the update that stops tracking `.env`

`.env` used to be part of the repository. It is now ignored, so your settings stay on your machine. Pulling that update deletes an unchanged `.env`, and the next `python research.py start` writes a fresh one from `.env.example`. A `.env` you edited stops the pull with an error about local changes. In every case, keep a copy and put it back after the pull, in the folder you cloned RS into:

```sh
cp .env .env.keep
git checkout -- .env
git pull
mv .env.keep .env
```

A clone made after this update never needs this.
