---
title: Projects
parent: Architecture
nav_order: 1
---
# Projects

A **project** is one container on the RS host, with its own agent, workspace folder and network. The user creates projects from the browser and picks a **workflow**, which decides what the container holds. The research workflows, three built and one planned, are described in [Research](Research.md).

## What a project is

A project's files live on the host in `projects/<project>/workspace/` of RS's [data folder](../user-guide/on-disk.md#the-data-folder) (`RS_DATA` in `.env`). That folder is the container's `/workspace`, so its contents survive stops, starts and updates. Beside it RS keeps the records the project must not change: `container.json`, what its container is built from (its kind, memory and CPU limits, SSH port, egress, editor and Reader switches, web app and host folders), `folders.json`, its shared folders, and its [list of ports](Browser-and-broker.md#project-tabs). Its secrets, the SSH password and the keys of its boxes, are in a folder of their own, `project-keys/<project>/`, which the web interface's container cannot read. Host folders chosen at create ("Share folders", in the New Project window's Settings box, or later under ⚙ → Sharing & MCP) appear read-only at `/workspace/mnt/<name>/`.

A project starts without credentials. The user signs its agent in once, inside the project, and the login is kept with the project. All of a project's outbound traffic passes through the router (see [Networking and egress](Networking-and-egress.md)); its terminal and editor are described in [Browser and broker](Browser-and-broker.md).

## Kinds of project

A workflow uses one of two container kinds. An **inner-Docker** project runs its own Docker daemon, so it can hold containers of its own: boxes, test containers. A **single-container** project is one plain container with no daemon inside.

| Workflow | Container | Agent (default) | Egress (default) | Gives the user |
|---|---|---|---|---|
| researcher | inner Docker | Claude or pi | locked | One research agent with a memory, read in the always-on Reader tab, whose helpers, checks and work packages are switches; see [Researcher: memory and pages](Researcher-workflow.md) |
| companion | inner Docker | Claude or pi | locked | A researcher for one-off and mixed tasks; see [The companion](Researcher-workflow.md#the-companion) |
| lab | inner Docker | Claude or pi | locked | One research agent whose work goes into one research record, read and steered in the Research tab; its helpers, checks and work packages are switches; see [Lab workflow](Lab-workflow.md) |
| sandbox-dind | inner Docker | Claude or pi | locked | An agent with its own Docker and boxes |
| sandbox | single | none unless chosen | locked | A bare confined container |
| dev | inner Docker | Claude or pi | locked | An agent on one repository's fork; see [Dev lane](Dev-lane.md) |
| dev-local | inner Docker | Claude or pi | locked | An agent on a repository of its own that exists only on the shared Gitea; see [Local projects](Dev-lane.md#local-projects) |
| open-knowledge | single | Claude or pi | locked | An OpenKnowledge notes app in its own tab, optional history on Gitea |
| academic-research-skills | single | Claude or pi | locked | A collection of research-writing skills, loaded for the project's agents |
| scientific-agent-skills | single | Claude or pi | locked | A collection of scientific skills, loaded for the project's agents |
| social-data-pipeline | inner Docker | Claude or pi | locked | A social-data processing pipeline |

The New Project window groups them as Research (companion, researcher, lab), Development (dev, dev-local), Base (sandbox, sandbox-dind) and External (the rest; the group's value in the files is `store`). An External workflow that names a repository has no card: it is a suggestion in the window **From a Git repository**, which also takes any other address and then creates a sandbox project, or a sandbox-dind one. The repository is cloned at its branch into the workspace and the workflow's setup runs once, at create; the setup of the two skill repositories links each of their skill folders into the workspace's skill folders of Claude Code and of pi. open-knowledge clones nothing and copies in OpenKnowledge's download instead. Long-lived extra containers inside a project are [Boxes](Boxes.md).

## Agents

The browser lists providers and models from the host's pi download, without signing in. Each project or box role stores the choice as `provider/model`, including any further slashes in the model ID. The list is not a check of access: each project and box uses its own sign-in, separate from [service accounts](Accounts.md).

RS ships two agents, **Claude Code** and **pi**. Claude signs in with a Claude account; pi uses an API key from OpenRouter or another provider. The agent software is downloaded once on the host (Host → Software) and copied into each project at boot, never baked into an image. Editor extensions shipped with an agent or with the editor are installed at each start of a project or box when the shipped version is newer than the installed one; an equal or newer installed version is kept, so a start never downgrades.

The researcher, the companion, the lab and the planned collective run either agent (see [Research](Research.md)). A dev, dev-local, researcher, companion or lab project needs at least one agent; a bare sandbox has none unless one is chosen.

Each interactive agent shows RS's **status bar** under its prompt: chat name, model, cache reuse, cost and context usage. For a new unnamed chat, pi makes one extra request to the active model to suggest a title from the first message. A name you set takes precedence. If the model doesn't specify a cache lifetime, pi shows how long ago it last reused the cache instead of a countdown. When space permits, pi breaks down the cost by cache reads, writes and output. In pi, a second line shows each running helper's role and elapsed time. It is on by default and switched per container under Extensions & MCPs in the New Project window, under Extensions in the Add box window, and by its badge in the project's ⚙ window.

A Claude session signed in with the operator's Anthropic account can reach four things outside its container: claude.ai **connectors** (they appear as tools, headless sessions included), **Remote Control** (the session can be driven from claude.ai or a phone), **Claude in Chrome** (Claude can drive the operator's browser) and claude.ai **artifacts** (Claude can publish pages to the operator's account). One switch per project and one per Claude box, **Block links to the Anthropic account**, turns all four off; it is on by default. While it is on, RS also keeps Claude Code's Chrome safety check on, so the start of Claude Code in a tab shows only the line about `rm`; where the operator allowed the links, Chrome works as Claude Code's bypass mode leaves it and Claude Code also prints a line about Chrome. It is shown only where Claude is the agent: for the project, chosen in Claude's tab of New Project; for a box, in the box window; changed later in the project's ⚙ window (the project's under Agent Settings, a box's under Agents → Box agents), without a restart. Claude sessions started after a change follow it. pi has none of these links, and nothing is written for it.

RS runs Claude Code in **bypass mode**. Claude Code can offer to switch to its own **auto mode**, and accepting saves auto mode as the default of every later session, which is then no longer offered bypass. A second switch, **Block auto mode**, on by default, keeps it out: Claude Code does not offer auto mode, and a saved auto mode, or no saved mode, is set back to bypass. A mode someone saved on purpose (manual, accept edits, plan) stays. It is one switch per project and one per Claude box, in the same places as the links' switch and under it, changed without a restart; Claude sessions started after a change follow it. When auto mode is allowed, sessions still start in bypass until someone picks auto mode in Claude, and RS leaves that choice alone. pi has no such mode, and nothing is written for it.

### What a project's agent may do

A `dev`, `dev-local`, `researcher`, `companion` or `lab` project has two more tickboxes, in the New Project window (under Agent settings) and in its ⚙ window (Agent Settings):

| Tickbox | At create | While it is ticked |
|---|---|---|
| **Block the agent's own web search** | Ticked when search is switched on | The agent's own web is off, Claude Code's web search and page fetch and pi's web search alike, and the web goes through the search service ([how it works](Search.md#blocking-the-agents-own-web)) |
| **Block handmade subagents** | Not ticked | A subagent that RS did not install and that is not built into Claude Code or pi is refused, with a message that says why. That includes agent files the user wrote and, under Claude Code, a plugin's agents. RS's own subagents and the built-in ones run as before |

A change of either in ⚙ restarts nothing on a running project; a stopped one gets it at its next start. Both are saved in the project's record, and an Update applies them again.

**Limits.** Both blocks keep an agent from drifting into another way of working; they are not walls.

- The shell still reaches the web: the project's egress does not change. The agent's instructions forbid going around the block, and nothing enforces that.
- An agent is master of its own container, so it can edit its own settings.
- The block on handmade subagents does not check a slash command the user types.
- pi refuses a workflow script whose agent names RS cannot read as plain text, harmless ones included.

### The skill collection

RS ships a collection of **skills**, texts an agent loads for one kind of task. The user switches them on per project, in the browser or on the command line (see [Skills](../user-guide/skills.md)). A skill's name is its command: `/ootl` in Claude Code, `/skill:ootl` in pi.

| Skill | What it does | Needs | On in new projects |
|---|---|---|---|
| `ootl` | Explains the agent's last message to a user who has lost the thread | Nothing | dev, dev-local, lab, researcher, companion |
| `paper-check` | Checks the citations of a paper in [Aldine](Aldine.md#checking-a-papers-citations). It brings its helper role, the `source-checker` | Aldine | lab, researcher, companion |
| `clean-prompt` | Cleans up the project's instruction file or one of its area rule files | Nothing | dev, dev-local |

The user's own skills stand beside these, in the same groups, and are switched on in the same way ([below](#the-users-own-skills)).

Every inner-Docker project can have skills, whatever its workflow. A single-container project has none, since RS does not install its working-mode files there. A project created without a choice gets the defaults of its type; the user can change for which types a skill is on, and existing projects keep the skills they have.

The project's record holds the whole list of the skills that are on. Create, every Start that has a change to apply, and Update bring the agents' skill folders in line with it, in Claude Code and in pi: `~/.claude/skills/<skill>/` and `~/.local/share/pi-agent/agent/skills/<skill>/`. A change on a running project is applied at once and restarts nothing; sessions started from then on follow it. A stopped project gets it at its next Start. A project last updated before RS had the collection gets no skill at a Start, which says so; its Update brings them, and so does a change of its skills while it runs. The same holds for one skill that RS has added to the collection since; a skill of the user's comes at the next Start. Boxes get no skills of the collection.

**A skill can need an MCP server.** It is then of use only where the project's own agent is connected to that server on Services → MCP. While the agent is not, a skill that is switched on **waits**: the project keeps it on, and its agents do not have it. Connecting the server brings the skill to a running project at once, for sessions started from then on, and to a stopped one at its next start. Disconnecting the server takes the skill away again, and the project still keeps it on.

**Research projects from before the paper check was in the collection have it on.** Until then it came with the researcher, companion and lab types. Such a project reads as having `paper-check` on, whatever else its list holds, until its skills or its agents' settings are next saved; from then on its list says so itself. Connected to Aldine, nothing changes in it. Not connected, a project updated since then loses the paper check and the `source-checker` role at its next start or change of settings, and gets them back when it is connected. A project not updated since keeps the files until its Update, or until its skills or its agents' settings are changed while it runs.

RS removes only what it wrote:

- **A folder that already has a skill's name** and is not RS's is left alone. Switching the skill on in a running project then fails, with an error that names the folder, and the project keeps the skills it had. At create, Start or Update, or when the server a skill waits for is connected, it is a warning. Rename or remove the folder and switch the skill on again. The same holds for a role file named `source-checker` that is not RS's. A researcher, companion or lab project is the exception for `paper-check`: a folder or role of that name there is taken as RS's own, since RS wrote it before it kept a list of what it writes.
- **A file someone added to a skill's folder** stays when the skill is switched off. RS removes its own files and says that the folder is still there.

#### The user's own skills

A user's skill is one entry for the whole installation, kept on the host as the fields it is made of: a name, a group of the collection, a one-line description, whether only the user can start it, and the instructions. RS writes the skill's `SKILL.md` from them, the front matter from the first fields and the instructions as its body, so that both agents can load it. It has no other files and needs no MCP server. A new one is on for no project type; the user chooses its types as for RS's skills. It cannot take a name that RS ships or keeps for itself, and it cannot be removed while a project has it on.

| What happens | When a project has it |
|---|---|
| The skill is switched on or off | As for RS's skills: at once in a running project, at the next Start of a stopped one |
| Its instructions, its description or who can start it are changed | Where it is on: at the project's next Start, its next change of skills or its Update. A running project is not changed by the edit |

A Start brings a skill of the user's that is new or was changed since the project got RS's working-mode files, without an Update: the user's own texts (these and the writing styles) are the only ones a Start adds to those files. In a project not updated since RS had this, the Start says that the skill was not installed and applies everything else; the project's Update brings it, and so does a change of its skills while it runs.

A file in the host's folder that is not a usable skill is an error that names it, and until it is saved again or removed no skill can be switched in any project.

The skills that belong to a type or a setting are not in the collection and cannot be switched off: `/rs-mode`, `/rs-test` and `/rs-style` in every inner-Docker project with an agent, and `/rs-plan` and `/rs-work` in researcher and lab projects.

Each container's command search path holds only the RS commands a person types there: `rs-track` in a lab project, `rs-sandbox` where there is inner Docker, `rs-wt`, `rs-land`, `rs-manifest`, `rs-board` and `rs-docs` in a dev project or dev box, `rs-web-restart` where a web app runs, `rs-fetch` and `rs-sync` where fetch was chosen. A plain sandbox has none. RS's own helpers (the network guard, the web-app loop, the port forwarder) live in `/usr/local/lib/rs`.

RS gives each agent its instructions in one read-only file in the agent's home, `~/.claude/rules/rs-instructions.md`, which both agents load. RS rewrites it at the project's Update and when one of its Workflow switches changes, so edits to it are lost. The workspace's `.claude/` and `.pi/` folders are the user's; RS writes nothing there. Its skills (`/ok`, `/ok-ingest`), the research `/log` command and pi's MCP servers live in the agents' home folders.

The agents' session logs (every conversation, as Claude Code or pi wrote it) are in the workspace too, in `/workspace/.rs/logs/claude` and `/workspace/.rs/logs/pi`; the agents' own folders for them, `~/.claude/projects` and `~/.local/share/pi-agent/agent/sessions`, are links there. The container makes the links at every boot, before an agent can start, and moves logs it still finds in the home, once. RS also sets Claude Code's `cleanupPeriodDays` to 36500 where the settings have no value, at create and at an Update, so that Claude Code does not delete logs after its default 30 days; pi deletes none. A box with an agent does the same in its own workspace folder. See [What you get on disk](../user-guide/on-disk.md#the-agents-session-logs).

A project or box that still holds a file an older RS wrote there (`/workspace/CLAUDE.md`, a `.claude/settings.json`, a skill, `/log`, pi's `.pi/mcp.json` link) finishes its operation and then fails with an error listing the files. The user removes them from the project's terminal or editor and starts again; RS never moves them. Once a project or box is clean, files the user adds later are theirs.

## Lifecycle

Stop and Start are on each project's row in the sidebar; Update and Destroy are in its ⚙ window, under General (see [Browser and broker](Browser-and-broker.md)). Host → Projects lists every project on the host, and starts or destroys only one the sidebar cannot show: one whose container is gone (listed as orphaned) has Start and Destroy there, and one stuck in a state other than running or stopped has Destroy.

**Start gives a project back as it was left; Update is where RS's changes arrive.** Start runs the same container again. Everything in it is kept: installs outside `/workspace`, the agents and their sign-ins, and, where the project has one, the inner Docker with its images, networks and containers. The boxes that were running run again, with their tabs and MCP connections. RS puts right only what the stop ended or what changed on the host meanwhile: the route through the router, the SSH port, the [fence](Networking-and-egress.md) that holds boxes back until the guard is in place, the project's egress on the router, the Gitea, fetch and MCP wiring, and the editor and Reader as they were last switched. In a single-container project, Start also tries again a web app's setup that did not finish.

**Start also applies what was saved while the project was stopped**, in the same container and from what the project already holds, so it brings nothing newer of RS's: the agents' models, an added agent (its download on the host is copied in, the agents already there stay as they are), the working mode with its Doer and Checker, the test policy, the writing style, the skills that are on, the helper models, the two blocks, the block on account links, and the host's task limit. A change to one of the user's own styles, or to a skill of theirs that the project has on, arrives the same way. A Workflow switch is the exception: RS writes its current instructions for it. A Start with nothing saved writes none of this. A setting the project's version of RS does not know is not applied, and Start says so; an Update applies it.

**Two changes need a new container: the project's folders and the removal of an agent.** Each asks first and is then one Update, on a running and on a stopped project. The change is recorded only once the new container has passed its start checks, so a refused or failed Update leaves the old folders and agents. An Update is also refused while a shared folder cannot be mounted (a link or a file in its place); saving another set of folders is the way on. A setting saved with the value the project already has makes no new container.

Update gives the project a new container from RS's current images, with the agent and app versions downloaded on the host, RS's current instructions, the project's folders and, in an inner-Docker project, the current box and role-service images. It works on a running and on a stopped project, and the project runs afterwards. RS stops the project and keeps its previous container until the new one has passed its start checks: the route and the SSH port are up, and then, in an inner-Docker project, the inner Docker answers and the protections around its boxes are in place, or, in a single-container project, its home with the sign-ins is restored. If a check fails, the new container is removed and the project is left stopped on its previous version, with an error that names the check; Start brings that version back, unless its container was made for another data folder: then the cause has to be fixed and the Update repeated. If the sign-ins cannot be copied out of the previous container whole, the Update ends before it makes a new one, with the project stopped and unchanged. Once an Update has finished there is no undo. An Update that was cut off (the host went down, for one) is finished by pressing Update again; until then the project's Start is refused.

**An Update keeps what was installed outside `/workspace`**, unless its tickbox "Keep what was installed outside /workspace" is unticked (`--fresh` on the command line). It is the last start check, so an install that cannot be brought over fails the Update like any other check, with an error that names it. A change of the folders, the removal of an agent and the editor switch of a single-container project keep the installs too, without a tickbox.

| In the previous container | After the Update |
|---|---|
| Files added in the home, `/usr/local`, `/opt` and RS's conda | Copied, where the new container has no file of that name |
| `apt` packages that were added | Installed again by name, at the version the mirror has now; needs the network. A package from a source that RS's image does not have fails the Update |
| Packages RS's Python has itself, installed in another version | RS's version; the result names them |
| `pip` and conda packages, when RS's Python changed its version | Not copied, since they would not load; the result names them |
| Files of the image that the user changed, such as `~/.bashrc` | RS's new ones; the result names them |
| RS's own downloads and files, caches, logs | RS's new ones; caches and logs start empty |
| Files elsewhere, such as `/etc`, and a package's data in `/var` | Gone |

**An inner-Docker project holds the editor's files only when it uses them.** A project whose editor is off is created, and updated, without them. The first switch-on copies them into the project and is slower; switching off stops the editor and leaves the files, so later switch-ons start it at once. An Update made while the editor is off gives a container without the files, and the next switch-on is a first one again. A [box with an editor](Boxes.md#box-window) works in such a project too: adding it copies the files in, and so does each Update while the project has such a box.

| Action | Inner-Docker project | Single-container project |
|---|---|---|
| Stop | Stopped; everything kept | Stopped; everything kept |
| Start | The same container again, everything kept; refused for a project made by an older version of RS, and after its files moved to another data folder, until its Update, and while the project's folder or its `container.json` is missing on the host | The same container again, everything kept; refused for a project from before RS's current command layout, and after its files moved to another data folder, until its Update, and while the project's folder or its `container.json` is missing on the host |
| Start, when the project's container is gone | A new container from the project's records, on the same workspace. Its inner Docker comes back with its images and boxes if its data is still there, and starts empty if not. The agents are signed out, and what was installed or set up outside `/workspace` is gone | The same, without an inner Docker; a web app is set up again |
| Update | A new container with RS's current software and instructions, running or stopped before; workspace (the session logs in it), logins, folders, limits, inner Docker and, unless unticked, installs outside `/workspace` kept; running work interrupted | The same, with its app's downloaded version; refused, with nothing changed, while the app is not downloaded or RS's image for it is too old. Switching the editor on or off also gives it a new container, in the same way |
| Destroy | Container, workspace, inner Docker data, network and router rules deleted | The same |

Destroy asks for the project name and the master password, and cannot be undone. Files in the workspace that the operator's user cannot delete (folders without write permission, files owned by root) are first given back to that user by a short-lived container that sees only the project's folder and has no network.

A project's inner Docker keeps its data in a Docker volume, or in a folder of its own where `RS_INNER_DOCKER` in `.env` says; choose it before you create the project ([The services' data in a folder](../user-guide/on-disk.md#the-services-data-in-a-folder)). Destroy deletes that folder. If the setting names another place by then, the folder stays where it is and a warning names it.

Creating a project is refused while an earlier project of the same name has left its inner Docker's data or its folder behind; destroying that project removes both.

A project whose folder is missing on the host, for example because its disk is not mounted, is neither started nor updated: Docker would make an empty folder in its place. The error names the folder; once it is back, Start works again. A project without a `container.json` was made by an RS from before that file. It is neither started, updated nor changed in the ⚙ window, and the error says what is missing: RS does not work the record out from the old container.

**A project whose container is gone can be started again.** The container may have been removed by hand, lost with Docker's storage, or left behind when the data folder was copied to another machine. Start on the project's row under Host → Projects makes a new one, with the limits, folders, egress, SSH port and switches the project had, and says at its end what was lost.

What was only in the old container does not come back: the agents' sign-ins, a GitHub key and git name given at create, and everything installed outside `/workspace`. Sign the agents in again. The agents' models, the working mode and the other choices made in the ⚙ window are set up again, and a dev project's agent can push again without a new sign-in. The boxes are started again; when the inner Docker's data is gone too, they are made anew, with their agents signed out.

This start is refused, with the reason and before a container is made, while the project's folder, its `container.json` or its saved SSH password is missing, while another project or program uses its SSH port, while the download of one of its agents is missing on this machine (pull it under Host → Software), and while RS's images are too old. If the new container does not start, it is removed again and the workspace stays as it is. A start of all projects at once leaves such a project alone, and an Update of it is refused and points to Start.

A project whose files were moved to another data folder keeps a container that points at the old place. Its Start is refused, because Docker would make an empty folder there; its Update gives it a new container on the files where they are now.

## Design decisions

**One container per project.** Everything a project runs (boxes, test containers) lives inside it, in its own Docker daemon where it has one, so a project is isolated as a whole and destroying it removes everything it ran. The cost is an inner-Docker runtime on the host, and that a project's inner Docker keeps what it no longer uses (old images, stopped containers) until it is cleaned from inside the project or the project is destroyed.

**Start brings nothing of RS's; only an Update does.** A stop is a plain stop and a start a plain start that applies the user's own saved settings, so a project that worked yesterday works today, whatever was rebuilt on the host. Everything RS brings comes with an Update, which the user asks for, and which keeps the old container until the new one has passed its start checks. The cost is that a fix in RS reaches a project only at its Update, that a broken install outside `/workspace` survives a stop and start, and an Update too unless its tickbox is unticked, and that a finished Update has no undo.

**RS keeps everything it writes in one data folder, named by a setting.** `RS_DATA` in `.env` has no default in the code, so there is one place to back up and one line that says where it is. What RS can make again is in a cache folder inside it. The cost is that RS does not start until the setting is there, and that changing it moves nothing.

**What a container writes is in a Docker volume, or in a folder the operator names.** This is the data of Gitea, Aldine, the runner, the MCP servers RS runs and the projects' inner Docker. A volume needs no setting and no thought about whose files they are; a folder is for a larger or separate disk. The setting decides where new data is made and moves nothing: data left in a folder that the setting no longer names is an error that says where it is, not a silent fresh start. In a named folder RS deletes only the data the operator removes or replaces, never the folder itself or anything else in it. The cost is that the folder has to be chosen before the first use, and that a project's inner Docker stays where it was made ([The services' data in a folder](../user-guide/on-disk.md#the-services-data-in-a-folder)).

**A project's container is built from the record beside its workspace, which the project cannot write.** The record decides what the project may take of the machine and reach outside it: its memory, whether its inner Docker is privileged, which host folders it sees, its egress. Its agent can write everything in the workspace, so the record is outside it. Create and every change in the ⚙ window write it; Start and Update read it and never the old container. What shapes only the inside of the project (agents, models, working mode) stays in the workspace's own record. Because nothing is read from the old container, a project whose container is gone can be started again from its data folder alone, on another machine too. The cost is that a change made to the container by hand, with Docker's own commands, is lost at the next Update, and that a project from before the record cannot be started.

**An Update keeps the user's installs by default, and copies files but reinstalls packages.** An Update is how RS's changes arrive, so it should not cost the user their tools. A file goes from container to container without being unpacked on the host, since the project's agent controls everything in it. `apt` packages are spread over system folders that also hold the image's own, so they are installed again by name. RS's own files are never taken from the previous container, so an Update still brings all of RS's changes. The cost is a longer Update, one that fails when a package cannot be had again, and that an install which broke the project, or was put there by something hostile, comes along until the box is unticked.

**A project made by an older RS is refused at Start, not converted.** Its container lacks what a plain start needs, so Start says to update it, and changes nothing. Its Update brings it over, except a project without a `container.json`, which cannot be updated either. The cost is one Update per project after such a change.

**No host credentials enter a project.** A project starts empty and its agent is signed in once inside it. The cost is one sign-in per project.

**RS's files live outside the workspace, and an old file is an error.** The agent's home holds RS's instructions, skills, `/log` and pi's MCP servers; the workspace's `.claude/` and `.pi/` are the user's alone. A file left by an older RS is never moved or ignored: the operation fails and lists it. The cost is one manual removal per old project or box.

**Session logs are kept for as long as the project exists.** They are the record of what was asked and done, and a home folder is thrown away with its container, so they live in the workspace and the home only links to them. Claude Code has no setting for "never delete", so RS sets 100 years, once, and a value the user set wins. The cost is that the logs grow with the project and nothing trims them, and that they hold everything said in the sessions, in the project's own folder. A single-container project from before this keeps its logs in its container until its next Update.

**Only typed commands are on the search path, and an old container is refused.** RS's helpers sit in a private folder, so tab completion shows only what a person uses in that container. A container or image from before this layout carries no layout label; an action that would call a helper there stops before changing anything, with "stop the project and start it again" or "Rebuild all". A project's Update is refused on an image that old, before anything changes (see [Networking and egress](Networking-and-egress.md#design-decisions)). A stopped single-container project from before the layout is refused at Start until its Update; one that is running keeps running, with those actions refused. The cost is one Update per old project.

**RS writes the status bar once and owns it only by name.** RS sets an agent's status line when the project is created, when the switch changes, or at the first Update of an older project; after that the agent's own settings are the state. It adds or removes only its own line, never one the user set. The cost is that a status line removed inside the agent stays removed until the switch is used again.

**One switch blocks all four links to the Anthropic account, and it is a default, not a wall.** Connectors, Remote Control, Claude in Chrome and claude.ai artifacts all reach the operator's account from inside a project, so one switch covers them, on by default. The block lives in Claude's own settings file in the project, one entry per link (the artifact block is Claude's own setting that removes its publishing tool) plus one that keeps Claude Code's Chrome safety check on and with it drops Claude Code's Chrome startup warning, written at create, at an Update while the switch says blocked, and when the switch changes. Allowing is written once, like the status bar; after that Claude's settings are left to the operator. Claude is root in its own container and can undo it there; the switch sets what a project starts with, not a boundary. A project created before the switch is blocked from its Update, and a box from its next run. The cost is that an older project or box loses all four links until the switch is turned off in the ⚙ window.

**Auto mode is blocked by a switch of its own, and every start repairs it.** In a project where auto mode was accepted once, every later session started in it, and nothing brought bypass back. Claude Code's setting that switches auto mode off is not enough alone: a session whose saved mode is auto, or that has none, then starts in manual mode and asks. So RS writes both, the setting and bypass as the saved mode, at create, when the switch changes and at every start while it says blocked. Only auto mode or a missing mode is replaced, because any other was chosen on purpose. Allowing is written once; after that the mode is left to the operator. Like the block on the links it is a default, not a boundary: Claude can undo it in its own container until the next start. A Claude box has a switch of its own that works the same way. A project created before the switch counts as blocked and is repaired at its next start; its boxes follow after its next Update, because the tool that starts them lives inside the project. The cost is that a project or box whose operator wanted auto mode loses it there until the switch is turned off in the ⚙ window.

**What an agent may not do is the user's explicit choice.** Whether an agent may use its own web tools or make its own subagents is a tickbox per project, for the types whose work is the agent's. Nothing else turns either on or off, so a service that goes away never loosens a project. The web block is on by default when there is a search service to use instead; the block on handmade subagents is off, since it also refuses agent files the user wrote.

**A project's skills are a list the user sets, with a default per type.** A skill's description is part of every session, so a project gets only the skills that suit it, from one collection that RS keeps. The record holds the whole list, so what a project has does not change when RS's defaults or the user's do. RS keeps a note in each agent's folder of the files it wrote and touches no others, because the agents' skill folders are also the user's. The cost is that a skill new in the collection reaches an existing project only when someone switches it on there.

**A skill of the user's is kept as its form's fields, and RS writes the file.** The two agents read a skill's front matter by different rules, and a front matter written by hand can produce a skill that one of them loads wrongly or not at all. The cost is that a skill has one file and no other front matter settings.

**Context belongs to a model, not a role.** The role editor keeps a draft per model in each project or box. A default is a hint, never a saved override. RS reads pi's model catalogue and Claude Code's offline `/autocompact` report, using the downloaded agents for creation and stopped containers. In pi's agent directory RS merges `contextWindow` into the provider's `modelOverrides` in `models.json`, leaving the compaction reserve alone. In Claude Code's user settings it writes `modelSettings[modelID].autoCompactWindow`. The installed Claude Code resolves a tier such as Opus to its current version offline, since a version-specific value takes precedence. Neither setting changes the provider's capacity. The project record keeps changes for a stopped project until its next start. New sessions and helpers use the saved window of whichever model they run.

**A model picked in a session stays in that session.** Both agents give a subagent without a model the session's current one, so switching a session to a costlier model moved all the work it handed out. RS therefore writes the configured model, the Doer's or else the Agent's, into each agent's own settings as the model of every subagent that names none, in every inner-Docker project and in its boxes. It takes the value from the project's record, because `/model` overwrites the one in the agent's settings. Claude Code's Explore and Plan ignore that setting, so a hook names the model at their launch. The hook can name only a model family (Opus, Sonnet, Haiku, Fable), so with an exact version configured these two run on the family's current model. A model named in a launch or in an agent's file still wins. The cost is that RS replaces such a setting the user made by hand whenever it has a model to write.

**An app RS installs is downloaded once for the installation.** OpenKnowledge is built once on the host at its version setting, by Pull on its row under Host → Software, and again by Rebuild all when the setting has moved; Refresh moves the setting forward to npm's latest, never down, and rebuilds the download. Projects and boxes never run npm for it: their setup checks that the download they see is the version RS fills in, the downloaded one, and copies it into the home. A project records the version it copied and keeps it until its Update, which brings the downloaded one; a box copies the download its project received at its last Update. Without a download, creating an OpenKnowledge project or adding an OpenKnowledge box is refused, and an existing project starts as it is while its Update is refused. The cost is an Update per OpenKnowledge project after each change.
