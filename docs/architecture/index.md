---
title: Architecture
nav_order: 3
has_children: true
has_toc: false
---
# Research Sandbox

Research Sandbox (RS) runs AI agents in containers on one machine. The user works with it from a browser.

A **project** is one container with its own agent, workspace and network. A **workflow**, chosen at create, decides what the container holds.

A project can also hold **boxes**: extra long-lived containers, such as a literature tool or a second agent.

The **dev lane** gives agents a code repository to work on through a shared Gitea. The maintainer decides what reaches GitHub.

All outbound traffic from a project goes through the **router**, which applies that project's egress rules.

```mermaid
flowchart TD
  browser["Browser"] --> webui["Web interface"]
  webui -->|"create, start, stop"| broker["RS's own container, with the broker"]
  webui -->|"terminals, editor, tabs"| project
  broker --> project
  subgraph project["Project container"]
    agent["Agent"] --> boxes["Boxes"]
  end
  project --> router["Router"]
  router --> internet["Internet"]
  project --> gitea["Shared Gitea"]
  github["GitHub"] -->|"pull mirror"| gitea
```

| Page | Covers |
|---|---|
| [Projects](Projects.md) | What a project is, project types, agents, lifecycle |
| [Research](Research.md) | The research workflows compared: three built, one planned |
| ↳ [Researcher: memory and pages](Researcher-workflow.md) | Built: the researcher, one long-lived agent with a memory, the pages it writes for the user, and a logbook; the companion, the same agent for one-off and mixed tasks |
| ↳ [Researcher: helpers, checks and work packages](Researcher-with-subagents.md) | Built: the researcher's switches: by default it hands analyses to parallel helpers and has each staged finding re-run and refereed; a planner splits the work into packages |
| ↳ [Lab workflow](Lab-workflow.md) | Built: the researcher's way of working with its work in one research record, kept by a service in the project and written through one command, read and steered in the Research tab |
| ↳ [Collective workflow](Collective-workflow.md) | Planned: several researchers, a board, a meeting, budgets, on the lab type's record and Research tab |
| [Boxes](Boxes.md) | Box types; what a box can see of its project |
| [MCP servers](MCP-servers.md) | The shared gateway, its server list, wiring to agents and boxes |
| [Dev lane](Dev-lane.md) | Mirror, one fork per agent, pull requests, landing, collection |
| ↳ [GitHub mirror](GitHub-mirror.md) | rs-sync: a fork's issues and merged PRs, the wiki and boards when asked, copied to GitHub by hand, reversibly |
| ↳ [Container commands](Container-commands.md) | rs-wt, rs-land, rs-manifest, rs-board, rs-docs, /rs-mode, /rs-test, /rs-style, rs-fetch, rs-sync, rs-publish, image builds: where each is and how to use it |
| [Browser and broker](Browser-and-broker.md) | The web interface, RS's own container with the broker in it, what starts what, sign-in, bringing an RS update live |
| [Networking and egress](Networking-and-egress.md) | Isolation from the host and the LAN; open and locked egress |
| [Aldine](Aldine.md) | The shared LaTeX editor: turned on in the browser, reached by agents as the MCP server `aldine` |
| [Search service](Search.md) | The shared search service: an agent hands over a question and later collects the relevant items it found, each with a reason and, when asked for, the passage it located; reached as the MCP server `search` |
| [Accounts](Accounts.md) | What the security review and the search service sign their agents in with: entered once, where they are kept and where they go |
| [Runner](Runner.md) | The one service searches and security reviews run on: turning it on, off and restarting it, search's switch, the queue, what a job's container gets |
| [Images](Images.md) | The images RS builds: what runs from each, which step builds it, the file that lists them |

## Core design decisions

Each page ends with its full list of design decisions and their costs; these are the core ones.

### [Projects](Projects.md)

- One container per project; destroying the project removes everything it ran.
- No host credentials enter a project; each project's agent signs in once inside it.
- RS's files (instructions, skills, `/log`, pi's MCP servers) live in the agent's home, never in the workspace's `.claude/` or `.pi/`; a file left by an older RS fails the operation with an error.
- What a person supplies for an RS tool inside a container (a settings file, a token) lives under `/workspace`, the only folder that survives a recreate; RS's own staged files may stay in home because RS writes them again whenever it re-creates the container.
- Stop is a plain stop and Start a plain start: a project comes back as it was left. RS's changes arrive only with an Update, which keeps the previous container until the new one has passed its start checks; there is no undo after it.
- RS keeps everything it writes in one data folder, which a setting names.
- What a container writes is in a Docker volume by default, or in a folder the operator names; changing that setting moves nothing, and RS deletes there only the data the operator removes or replaces.
- A project's container is built from the record beside its workspace, which the project cannot write; never from the container that was there.
- A container's search path holds only the RS commands a person types there; RS's helpers live in a private folder, and a container from before that layout refuses helper actions until it is re-created.
- Claude's links to the operator's Anthropic account (claude.ai connectors, Remote Control, Claude in Chrome, claude.ai artifacts) are blocked by default in every project and Claude box, by one switch; it is a default the agent can undo inside its own container, not a wall.
- Claude Code's auto mode is blocked by default in every project and Claude box, by a switch of its own: a saved auto mode is set back to bypass at every start; a default like the one above, not a wall.
- Whether an agent may use its own web tools or make its own subagents is a tickbox per project, for dev, researcher, companion and lab projects; nothing else changes it, the search service going away included.
- The agents' session logs are kept in the workspace for as long as the project exists; nothing deletes them by age.
- A model picked in a session stays in that session; subagents run on the model configured for the project or box.
- A project's skills are a list the user sets from RS's collection, with a default per project type; RS removes from an agent's skill folders only what it wrote there.

### [Research](Research.md)

- The lab-agenda workflows are the researcher, built, and the collective, planned. The companion and the lab type stand beside them.
- The lab-agenda workflows are independent and built in order: a researcher (its memory, then its helpers, checks and work packages, as switches of one type), then a collective.
- In researcher and companion projects nothing becomes established knowledge without the user's acceptance, and agents write files the user reads; a referee advises the user and binds the agent. A lab project has no acceptance step, and its agents record through one command.
- Tools before prose, and the same behaviour under Claude and pi.

### [Researcher: memory and pages](Researcher-workflow.md)

- Memory is four things kept apart: front page, record, journal, skills.
- The record is immutable; a finding enters it only when the user accepts it.
- One command carries the memory's rules; the front page reaches both agents through their own hooks.
- Consolidation is waited for, at session end or at the next session's start, on the user's model quota; nothing runs unwatched.
- The user reads pages written from the memory (a front page, what waits, what was accepted), not the memory itself; a page never overwrites the user's own file.
- The logbook is the story and the record is the truth: where they disagree, the record's standing holds.
- The companion is its own type, not a setting on the researcher, and the same memory command in a mode, so the journal, jobs and skills are shared.

### [Researcher: helpers, checks and work packages](Researcher-with-subagents.md)

- Subagents keep nothing; knowledge stays in the researcher's one memory.
- Analysts run in parallel and in the background; each result arrives on its own.
- With the checks on, a finding is re-run and read by an independent referee before the user can accept it; the verdict goes to the researcher's record, and the user decides. With them off, a finding accepted unchecked says so.
- A verdict and a re-run are bound to the claim and evidence they judged; a change voids both.
- Subagents and checks are the project's default and switch per session; the planner is the project's alone.
- Work packages are folders of the researcher's layout; one session at a time holds each, checked by its agent's process, and the memory is chosen by what a session holds.
- Roles are skills inside the plain `claude` and `pi`; the shortcuts are new names, never a wrapper.
- With the search service wired, all web access goes through it.

### [Lab workflow](Lab-workflow.md)

- A project type of its own; researcher and companion projects are not changed or converted.
- One record, one file, written only by one service inside the project; agents record through one command, `rs-track`, that knows no verb.
- Rules are refusals of the service: a finding's question, its re-run command, a report before work is given back.
- One kind of finding, minor or major; only a session or the user raises one, and with checks on raising starts its referee and its re-run.
- No acceptance step: the user lowers what they disagree with.
- Decisions are pieces of the record, answered by button; the asking session is woken by its own runtime, and nothing is typed into a terminal.
- Edits as in a wiki, every version kept; the work never points at its workers.
- Only the Research tab's own buttons write from the browser, as the user.

The collective workflow's decisions are proposals until built; they are listed on [Collective workflow](Collective-workflow.md).

### [Boxes](Boxes.md)

- A box is its own container, not a process in the project container.
- A box sees nothing of its project unless the operator gives it.
- Box types are data over two images; new types need no image build.
- A box is rebuilt from its saved settings at its project's Update, which only its workspace survives; a stop and start of the project keeps it as it is.
- A project is created with the ordinary box image only; the browser image comes with its first browser box, added from the box window.
- A project's boxes move to the current box image at its Update; a box image that cannot be brought in stops its boxes with an error.

### [Dev lane](Dev-lane.md)

- One fork per agent; agents never share a fork, a token or a history.
- The maintainer carries the work to GitHub; RS holds no GitHub write credentials.
- A review follows a commit to GitHub only when every file it touches is identical there.
- Rebase, never merge: the fork's base is a straight line on top of the mirror.
- Working modes are catalog entries built from shared rules; a new mode touches no code.
- The test policy is its own switch beside the working mode: Light by default, Full on a flip for a mature project.
- A subagent's instructions are handed to it at launch, cut from one marked text; it is never told to fetch them.
- An image build is a backend job: a throwaway container on its own locked network, never a project; it reaches only the web.
- A conflict between the project's rules and RS's that decides something goes to the user as a question; child agents stay out of it.
- No agent puts secrets or personal details where GitHub can see them; an issue that needs one carries `sync-skip`.
- A repository's docs site replaces its wiki and is written for the software's users; RS ships how to add one, not how to migrate.

### [GitHub mirror](GitHub-mirror.md)

- GitHub holds the record (hidden markers), nothing is kept locally; the remove needs only GitHub.
- GitHub numbers are never assumed to match Gitea's; every reference is mapped.
- Run by hand with the maintainer's own token; every refusal comes before the first write.
- A request GitHub does not answer is tried again only when sending it twice is harmless; rate limits and listing lag are waited out.
- GitHub's hourly write allowance is counted across every run in the container.
- Settings live in `/workspace/.rs-sync.env`, kept across recreates; the webui container can read the token.
- `sync-skip` keeps an issue or merged PR off GitHub for good; a copy already there is deleted first.
- A label already on GitHub is used as it is, never changed or deleted.
- The wiki and the board go over only with `--wiki` / `--board`, for a sync and a remove alike.

### [Container commands](Container-commands.md)

- Each command goes only into the containers whose user needs it; helpers stay off the search path.
- Tools refuse rather than repair; anything that writes outside RS runs by hand, as a dry run first.
- RS builds images; the maintainer's fetch container publishes them with its own token, so RS holds no registry credential.

### [Browser and broker](Browser-and-broker.md)

- The browser is the main way to operate RS; the command line is the complete fallback.
- The broker is the only path to the host, over a closed list of checked verbs.
- RS's control code runs in one container, built from the checkout or published, which makes every other one; it alone holds the machine's Docker socket.
- Stopping that container stops the web interface with it; the router and the projects keep running.
- One master password, never sent: the vault key and the login proof are derived separately.
- Agent activity is counted inside each container and only read by the webui; alerts are per browser and opt-in.
- The tokens and dollars of a project's agents are added up inside the project while they work; the browser only reads the sums.

### [MCP servers](MCP-servers.md)

- One list of MCP servers (Services → MCP); a server reaches only what it is ticked for, and nothing is granted to a project unseen.
- MCP servers sit behind one shared gateway, not one proxy per project.
- A server's secrets stay on the host: never in a project, never shown again.
- The gateway forwards a call only for a wired consumer, from its own project network.
- RS adds to an agent's own server list and never touches entries it did not add.

### [Networking and egress](Networking-and-egress.md)

- Egress is enforced outside the project, by one shared router.
- Private, LAN and tailnet addresses are blocked in every egress mode.
- MCP servers are reached through the shared gateway, never through a rule of the project's own.
- RS never touches the host; host hardening is documented for the operator to apply.

### [Aldine](Aldine.md)

- One shared Aldine for the installation, not one per project; every wired agent sees every paper.
- Aldine's own login is off, so only the web interface and the MCP gateway can reach it, on its own networks.
- Pinned by version and image digest; the papers are kept across updates and Turn off.
- The paper check is one skill and one helper role: a skill of the collection that needs Aldine, on in new researcher, companion and lab projects, and in zotero boxes; no project type or box type of its own.

### [Search service](Search.md)

- A search framework RS builds and maintains, escalating inside the search from the cheapest way (scholarly APIs, a page fetch, SearXNG) upwards.
- Each search gets its own network, container and volume, removed when it is collected.
- The gateway tells RS's own service who called, and no other server; a project sees only its own searches.
- An agent gets the passages a search located, and a file only when the report names it and the operator allows its kind (PDF by default); the other pages a search read stay in that search.
- The searcher runs on Claude Code or pi, by the [account](Accounts.md) the operator chooses; no other account takes over when it fails.

### [Accounts](Accounts.md)

- One list of accounts for the security review and the search service; each credential is entered once.
- Searches and reviews wait per account, in one queue; a provider's limit or a refused credential stops that account only.
- One Claude account, and one API account per provider for pi.
- A missing account refuses the run; no other account takes its place.
- A run's container gets the credential of its own account only.
- Credentials are stored unencrypted on the host, readable by the operator only.

### [Runner](Runner.md)

- One runner, with its own inner Docker, for searches and security reviews; each job is one throwaway container on one account.
- Search's switch is its place on the MCP gateway's list and nothing else; reviews and Quick Search do not depend on it.
- A restart or an update of the runner never disconnects a project from search; calls fail while it is down.
- Reviews wait on the runner; their results stay on the host.
