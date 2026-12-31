---
title: "Workflows"
parent: User guide
nav_order: 2
---
# Workflows

Creating a project (a card in the New Project window, or `project create`) selects a **workflow**. The workflow decides what the project's container holds. There is no default: on the command line name it with `--workflow`; a create without it is refused.

A workflow runs in one of two container kinds. An **inner-Docker** project has its own Docker daemon, so it can hold containers of its own ([boxes](capabilities.md#boxes), test containers). A **single** project is one plain container with no daemon inside.

| Workflow | Container | Agent (default) | Egress (default) | What you get |
|---|---|---|---|---|
| **`researcher`** | inner Docker | Claude or pi | locked | One research agent with a memory; by default it hands analyses to helpers running in parallel, and a finding is re-run and read by an independent referee before you accept it; both are switches, and a planner splits the work into packages when you turn it on. The Reader tab is always on, because the agent's pages are read there ([how it works](../architecture/Researcher-with-subagents.md)) |
| **`companion`** | inner Docker | Claude or pi | locked | A researcher for one-off and mixed tasks (a draft review, a literature check, a quick analysis): one folder per task, your standing preferences remembered, and claims only when you ask ([how it works](../architecture/Researcher-workflow.md#the-companion)) |
| **`lab`** | inner Docker | Claude or pi | locked | One research agent whose questions, findings, your decisions and each session's report go into one research record, which you read and steer in the project's **Research** tab; helpers, checks and work packages are switches ([how to use it](lab.md)) |
| **`sandbox-dind`** | inner Docker | Claude or pi | locked | An agent with its own Docker and boxes (`rs-sandbox` in its terminal) |
| **`sandbox`** | single | none unless chosen | locked | A bare confined container: ssh, byobu, editor. Add agents with `--agent claude` and/or `--agent pi` |
| **`dev`** | inner Docker | Claude or pi | locked | An agent on one repository's fork in the shared Gitea, delivering through pull requests |
| **`dev-local`** | inner Docker | Claude or pi | locked | The same work without GitHub: RS makes a new repository on the shared Gitea, named after the project, and the agent delivers through pull requests there ([how it works](../architecture/Dev-lane.md#local-projects)) |
| **External** workflows | either | Claude or pi | locked | OpenKnowledge and the suggested repositories, set up at create (table below) |

In a `researcher` or `lab` project, choose a pi provider and model for each role under **Agent settings** at creation or **⚙ → Agents** later. An empty provider on a helper uses pi's Agent model. A Referee or Editor running on pi needs a model of its own or an Agent model.

Under Claude, the Analyst and Surveyor run the model and effort set in ⚙ → Agents, starting from the defaults under **Host → Defaults → Analyst** and **→ Surveyor**. In a project with both agents, **Runs on** ([Working mode](working-mode.md)), under the helper there or in the New Project window's Agent settings, chooses which one runs them. **Switched** runs the Analyst, Referee or lab Editor on the other agent: pi for a Claude Code session, Claude Code for a pi session. Only Claude Code has a Surveyor. When an analyst cannot run, the session asks you before retrying on the other agent. The project's planning session and work sessions (with the planner on) start from **Host → Defaults → Planning session** and **→ Work session**, Opus at high effort; under pi they run the pi model set for that role, or pi's Agent model. A `lab` project's editor, which writes the pages you read from each session's report, starts the same way from **Host → Defaults → Editor**, Sonnet at high effort, and is changed under ⚙ → Agents → Editor; under pi it runs the Editor's pi model, or pi's Agent model.

The New Project window groups the cards as **Research** (companion, researcher, [lab](lab.md)), **Development** (dev, dev-local), **Base** (sandbox, sandbox-dind) and **External** (OpenKnowledge, your custom workflows without a repository, **From a Git repository** and **Connect over SSH**). The researcher, companion and lab cards show a one-line tagline, and each card's **Details** button opens the full description, or the workflow's explainer where it has one.

**From a Git repository** makes a project from a repository: pick one under **Suggested**, or type an address and a branch. The repository is cloned into the workspace and the **Setup** command (under Settings, where you can edit it) runs once, at create. A typed address makes a `sandbox` project, or a `sandbox-dind` one with **With its own Docker** on, and its `README.md` becomes the workspace's; a private repository needs a token or key under Settings → authentication. A suggestion makes a project of its own workflow. A custom External workflow that names a repository is listed under Suggested too.

**Connect over SSH** adds a box you run elsewhere to the sidebar, by its SSH coordinates.

The shipped External workflows:

| Workflow | What it sets up | Container |
|---|---|---|
| `open-knowledge` | copies in OpenKnowledge (downloaded under Host → Software), a markdown knowledge base kept in `notes/` and edited in its own tab; its notes' history can be kept on Gitea | single |
| `scientific-agent-skills` | clones k-dense-ai/scientific-agent-skills and loads its skills for Claude Code and pi | single |
| `academic-research-skills` | clones Imbad0202/academic-research-skills and loads its skills for Claude Code and pi | single |
| `social-data-pipeline` | clones joaopn/social-data-pipeline | inner Docker |

A skill that is added to one of the two skill repositories later is not loaded by itself; `git pull` in the clone updates the ones already there.

```bash
python research.py project create pilot --workflow lab --mount ~/.research-sandbox/datasets/pilot
python research.py project create study --workflow researcher --agent claude
python research.py project create memo --workflow researcher --agent pi --subagents off --checks off
python research.py project create helper --workflow companion --agent claude
python research.py project create pipeline --workflow social-data-pipeline
python research.py workflow list                 # the full catalog
```

Every shipped workflow defaults to **`--egress locked`** (80/443, and DNS to the configured resolvers only, no ICMP) — containment first. In every mode the router drops private (LAN) addresses; see [Security model](security-model.md) for what closes the paths around it. Override the mode with `--egress`, or in the create form.

## Working with a researcher

In a `researcher` or `companion` project you talk with one research agent in its terminal, and read what it has for you in the **Reader** tab. The workspace looks like this:

| Path | What it is |
|---|---|
| `README.md` | The front page, for you: what waits for your decision, what is running, where things stand, what is known; in a companion also the task folders, and what waits and what is known only when there is something in them |
| `staging/<id>.md` | One page per claim waiting for you, with its statement, scope, hedge, evidence, checks, and the words to accept or strike it; in a companion, only once you asked for a claim |
| `results/index.md` | Everything you accepted, by topic, each with how it stands now (current, superseded, withdrawn, contested); in a companion it reads "Nothing has been accepted yet" until you accept a claim |
| `results/<id>/` | One page per accepted entry, and `evidence/`: a read-only copy of its evidence files, kept when you accepted it |
| `logbook/<date>-<topic>.md` | The logbook, the story of the work: one entry per topic, with the question, the results, what is open and where to pick up; written when you ask for it and never changed afterwards |
| `analyses/<name>/` | The files of each analysis; in a companion, one folder per task, each with a `README.md` the agent keeps (the task's status, the decisions taken, where things are) |
| `memory/` | The agent's own memory: its journal, its record, its own front page, its skills |

- **What you read.** Start at `README.md`. The pages are written by the agent's memory command from its memory and rewritten at every change, so do not edit them: an edit is lost at the next change. If you keep a file of your own at one of their names (your own `README.md`, say), it is never overwritten; the agent tells you, and the page appears once you move or rename your file.
- **What you decide.** The agent proposes results as claims, each with a short title and an id: findings (`F-3`), facts about the data (`D-1`, such as an inventory line, a gap or a count), open questions and retractions. Each one waits on the front page with the words to decide it. Accept them in the chat ("accept F-3", "accept D-1 D-2"), or reject one and say why ("strike D-1, it double counts"). Only what you accept enters the record. In a `researcher` project, with its checks on, a finding is first re-run and read by an independent referee, and its page shows what both found; facts need neither.
- **The logbook.** Type `/log` in the agent's session (Claude Code or pi) when you want the story written up: the agent writes one entry per topic it worked on since the last entry, links the results it names, and tells you which entries it wrote and what is still running. The front page lists the latest entries and how many journal entries came after the last one. An entry is never edited after it is written; a correction goes into a later one. The logbook tells the story, the results pages the truth: when a result was later superseded or withdrawn, its page says so, while the entry keeps what was said at the time.
- **Subagents and checks** (`researcher`). Two switches decide how the agent works: **subagents** on (analyses go to helpers running in parallel) or off (the agent does each analysis itself), and **checks** staged (a finding the agent stages is re-run and refereed before you can accept it), all (every result the agent reports is staged and checked) or off (a finding can be accepted unchecked, and its pages say "not checked"). The project's switches are what each new session starts with, subagents on and checks staged unless set otherwise (`--subagents` and `--checks` when the project is created, or with `project update`). To switch one running session only, type `/rs-mode checks all` or `/rs-mode subagents off` in it (under pi `/skill:rs-mode …`); other sessions keep theirs. The agent's opening text says which switches its session works under.
- **Work packages** (`researcher`). With the planner on (`--planner on` when the project is created, or with `project update`), the work is split into packages, each a folder under `packages/` with its own pages, memory and charter. `claude` and `pi` open a work session: before you type anything, a line says which package the session took (when only one is free), lists the free ones (the agent then asks which to take), or says there is nothing to work on and how to plan more. Each work session holds one package and works only inside its charter. Planning is always on purpose: `claude-plan` (pi: `pi-plan`) in the project's terminal, or `/rs-plan` (pi: `/skill:rs-plan`) in a running session. `claude-work <package>` (pi: `pi-work <package>`) starts a work session on a named package, and `/rs-work <package>` (pi: `/skill:rs-work <package>`) takes one in a running session; the shortcuts start on the role's model, and `claude-work` alone lists the packages. The project's front page lists every package. After a compaction a planning session takes its role's skill again by itself. The planner can be turned off again once every package is done or closed ([how it works](../architecture/Researcher-with-subagents.md#work-packages)).
- **The workflow box** (`researcher`). The box sits at the top of the New Project window, under the workflow's name, and in the project's ⚙ → Workflow; it holds the three settings: **Planner** Off or On, **Subagents** Off or On, **Checks** Off, Staged or All. Beside them the box draws the workflow they make (you, the session or the planning session and its work sessions, the analysts, the re-run and referee step) and says under the drawing what that setting is good for, with the planner's lines and, with the planner on, how sessions start. A create sends only the settings changed from the defaults (planner off, subagents on, checks staged), so a project left on them is recorded as one made before the box. In ⚙, **Apply** changes only the settings you moved; nothing restarts, RS writes the agent's instructions again, and sessions already running keep their own setting until switched with `/rs-mode` (pi: `/skill:rs-mode`). With the planner on, ⚙ reads the project's work packages when it opens: while one is open, **Off** is disabled and the reason names each open package; finish or close them first. A package opened after the window opened still refuses the save, and the op dialog shows why.
- **The web through the search service** (`researcher`, `companion`, `lab`, `dev` and `dev-local`). Turn the runner on (Services → Runner) and switch search on there. A new project then starts with **Block the agent's own web search** ticked and its agent connected to the service; an older one is connected on Services → MCP, and blocked in its ⚙ window, under Agent Settings. While the block is on, every web and literature question, the agent's and each analyst's alike, goes to the service, which returns the relevant items with why each fits and the passages it located; the agent cites those sources and passages, and downloads a file only when it asked for one, such as a paper's PDF. The agent's own web search and page fetch are off in the project and a researcher or lab project has no surveyor, so a quick lookup becomes a search too; the paper check judges its sources from the passages the service locates. Untick the block and the agent looks things up itself again; a researcher or lab agent sends surveys to the surveyor (under Claude; under pi when Claude Code is chosen to run it). Switching search off does not lift the block: the agent then has no web, says so, and goes on with the rest. A change reaches the next session started, with no restart ([how it works](../architecture/Search.md#blocking-the-agents-own-web)).
- **The helpers' work** (`researcher`). Each analyst writes its results and its full write-up, `writeup.md`, into its own folder under `analyses/`, and the agent journals the dead ends and surprises it reports.
- **Long runs.** A run left going for hours is registered by the agent and listed at every session start as running, ended (with its log's last line) or gone.
- **A companion** is a researcher for many unrelated tasks rather than one line of inquiry for weeks. It keeps what a researcher keeps (its journal with the corrections and dead ends, what is in flight, the long runs, and its own front page read at every session start) and differs in five ways:
  - **One folder per task.** Each task gets its own folder under `analyses/`, with a `README.md` the agent keeps up to date: where the task stands, the decisions taken, where things are. The front page lists the task folders under **Tasks**, each linked to its `README.md`.
  - **Your standing preferences.** When you say how you want things done (wording, sources, where answers go), the agent notes it in your words, and it becomes one of the standing preferences that every new session reads first; your front page lists them under where things stand. To drop or change one, say so.
  - **No line of inquiry, no beliefs.** The agent's own front page holds only your standing preferences, what is in flight and the open threads.
  - **Claims only when you ask.** Claims, accept, strike and amend work as in a researcher, but the agent stages a claim only when you ask for one; it may offer to when a result looks like something you will cite. The front page shows "Waiting for you" only while a claim waits for you, and "What is known" only once you accepted one.
  - **The logbook per task.** `/log` writes one entry per task, under the task folder's name.

### Saving for offline reading

A researcher's or a companion's pages can be saved as one file that you read without the sandbox, on a computer or a phone. In the project's ⚙ window, in its **General** section, press **Save for offline**; it is there for a running project and for one in the "Stopped" fold. Your browser downloads `<project>-<date>-<time>.html` (saved at that date and time, in UTC).

The file holds the pages as they were when you saved it: a contents list, then the front page, the results (the index and each accepted entry), the claims waiting for you, the logbook (newest first) and every page under `analyses/`, each with its path above it and its pictures drawn in. A link from one page to another jumps inside the file. A link to any other file (data, a notebook, a script) shows the file's name and size, and says it is not in the copy. Hidden files and anything outside the project's folder are never included.

The copy only reads: it runs no script, loads nothing over the network, and never changes. Save again for a newer one. Anyone who has the file can read every page in it.

How the memory works: [Researcher: memory and pages](../architecture/Researcher-workflow.md). The helpers and the checks: [Researcher: helpers, checks and work packages](../architecture/Researcher-with-subagents.md). What differs in a companion: [The companion](../architecture/Researcher-workflow.md#the-companion).
