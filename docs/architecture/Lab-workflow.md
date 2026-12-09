---
title: Lab workflow
parent: Research
grand_parent: Architecture
nav_order: 4
---
# Lab workflow

**Built.** See [Research](Research.md) for the other workflows, and [Lab projects](../user-guide/lab.md) in the user guide for how to work in one.

A `lab` project holds one research agent, under Claude Code or pi, that works as a researcher does: a session the user talks to, by default with short-lived helpers, with independent checks of what it finds and, when the planner is on, work packages. What differs is where the work goes. Everything the agents find, ask and report goes into one **research record**, and the user reads and steers it in the project's **Research** tab instead of in files.

It is for research that runs over many sessions, where the user wants to see at a glance what was asked, what was found, how each finding was checked and what waits for them.

## The record and the one command

The record is one SQLite file, `/workspace/.rs/track/track.sqlite`, owned by the project's **tracking service**: one process inside the project, started by the container and started again when it ends. It is the only program that writes the file, and it holds the file open so that any other program that opens it is refused.

Agents record through one command, `rs-track <verb> …`. The command knows no verb: it sends its words, who is calling and the folder it runs in to the service, prints the answer and returns its exit code. `rs-track help` lists the verbs. The service fills in who did it, when, in which package and in which session; every answer ends with what others changed since the caller's last call, the user's button presses included.

```mermaid
flowchart TD
  agent["A session or a helper<br/>(Claude Code or pi)"] -->|"rs-track and its words"| cmd["rs-track"]
  cmd -->|"words, caller, folder"| svc["Tracking service<br/>inside the project"]
  svc -->|"the only writer"| rec[("The record<br/>one SQLite file")]
  rec -->|"read through the service"| tab["Research tab<br/>Graph, Wiki, Sessions, Timeline, Table"]
  tab -->|"the user's buttons"| svc
  svc -.->|"wakes an idle session"| agent
```

## What is recorded

| Piece | What it is | Who makes it |
|---|---|---|
| Package | A unit of the work with a charter; the project itself is the top one | The planning session |
| Question | A research question, with what was expected before the look | Any agent |
| Finding | Something found, under its package and its question, with the command that re-runs it; minor or major | Any agent, helpers included; only a session or the user makes it major |
| Check | What a referee reading or a re-run concluded about a major finding | The service, when a finding is raised |
| Decision | A choice the user is asked to make, with at least two options, what each costs and, where the session names them, the pieces each would change | A session |
| Report | A session's headline, context and what is not settled; its bullets are the major findings of what the session holds (the project, or its package) | A session |
| Note | The working record: what was done, a dead end, a surprise, a correction | Any agent |
| Reference | A source or a definition that findings rest on | Any agent |
| File | A figure, kept as bytes in the record | Any agent, with a finding |
| Tag | A word that filters every view | Any agent |

Pieces link to each other: a finding **rests on** a source or another finding, **contradicts** another finding, and any piece **led to** another (a finding that led to a decision, say). The service adds its own links: a check **checks** its finding, a report **includes** its bullets, a finding **shows** its figure, a piece is **tagged**.

A finding has a **level**, minor or major, and a **standing**: withdrawn, not raised (minor), or, once major, the mark its checks give it. Anyone may correct the text of any piece, and every version is kept with who changed it, when and why; history itself is never changed or deleted.

The service refuses, with a sentence that says what was wrong and what to type instead: a finding without its question; a helper raising a finding, asking a decision or writing a report; raising a finding without the command that re-runs it; giving a package back while the session has raised findings and no report, or a report older than its latest raised finding.

## Sessions, helpers and the planner

The record keeps every session and helper beside the work. The runtime's own hooks (Claude Code's settings, pi's extension) tell the service when a session or a helper starts and ends and when a turn starts and ends. When a session or helper ends, its whole chat file is saved into the record, without the runtime's request copies, image bytes and repeated instruction files.

At its start, and again after a compaction, a session is told what it holds, the charter, the current report, the open decisions, the jobs not marked done and what changed since the report. A session records only into what it holds, one holder at a time; with the planner off a session holds the project itself, and a second session opened meanwhile reads but records nothing until the first gives it back or ends.

The three switches are the researcher's, set when the project is created and later in its ⚙ panel:

| Switch | Values | What it changes |
|---|---|---|
| Subagents | on (default), off | On: the session hands analyses to analysts that run in parallel and record their own findings; the session reads them and raises what matters. Off: it does each analysis itself |
| Checks | on (default), off | On: raising a finding starts its checks. Off: raising starts none, and a finding never checked reads "not checked" |
| Planner | off (default), on | On: a planning session splits the work into packages, and each work session holds one |

Subagents and checks are what a new session starts with; `/rs-mode` (pi: `/skill:rs-mode`) switches them for one running session. The planner is the project's alone. With it on, `claude-plan` and `claude-work <package>` (pi: `pi-plan`, `pi-work <package>`) start the two roles. Long runs are registered as jobs and listed at every session start; a procedure that worked becomes an earned skill both agents load, as in a researcher project.

## Checks and the mark

Raising a finding makes it major and, with checks on, starts two checks at once, which run while the session goes on. A **referee**, another agent that only reads, reads the finding and its evidence; a **re-run** runs the finding's command again in a fresh shell. Each check's outcome is recorded as a check piece linked to the finding.

The checks give the finding one **mark**: `objected` when a check objects (the referee found the finding overreaches or is unsupported, or the re-run ended with an error), `being checked` while a check runs, `checked` when both have a result and neither objects, otherwise `not checked`. An objection stands until the finding is amended and a later check of the same kind supports it. A check that gives no result is kept and does not count. When a finding's text, level, withdrawal or mark changes, every report that includes it gets a dated line with its new status.

## Decisions

A session that needs the user's choice records it with `rs-track ask`: what is asked, at least two options, each with what it costs and, optionally, the pieces it would change, and the option it recommends. The user sees it under **Needs you** in the Research tab, drawn on the Graph with what led to it and its options, and answers it there with a button. An answer the user gives in the chat is recorded by the session itself.

An answer given in the browser reaches the session that asked, or the session that continues it: it shows in what others changed at its next call, and an idle session is woken by its own runtime with a line that says to run `rs-track news`. Nothing is typed into a terminal. Where waking fails nothing is sent, and the session is told at its next call. A check's outcome wakes the session that raised the finding the same way.

## Reports

A report is what the user and the next session read of a session: a headline, the context and what is not settled, with the major findings of what the session holds (the project, or its package) as its bullets, under their questions, whoever raised them. Only sessions write reports, never helpers. The rule is enforced where a package is given back: `rs-track release` refuses while the session has raised findings without a current report. The current report of a package (or of the project) is the one reported last there; the Research tab can save a session's report as one page.

## The Research tab

The service also serves the Research tab's page, which the web interface shows as a tab of a lab project while the service answers. The page reads the whole record once, then only what changed, and works out each view in the browser.

| View | What it shows |
|---|---|
| Graph | The project as a tree at three levels: Agents (sessions, their helpers and what each found), Ontology (packages, questions, findings with their checks and what they rest on) and Workflow; a pane beside it reads what is selected, by default the current report |
| Wiki | Every piece of the record as a page with its facts and sections, its Discussion, its History and What links here, an address per page; a main page, recent changes, categories and search. It only reads |
| Timeline | Every action, newest first, under a header per day, with a chart of how much happened when |
| Table | The pieces of one type at a time, in sortable columns |
| Sessions | Every session, newest first; a click opens its whole chat, and a helper's; a button copies the command that resumes it, and Open session shows it in the project's terminal |

At the right of the bar, **Needs you** counts the open decisions and **Waiting** the sessions that wait for the user in their terminal; each opens its list in the Graph's pane.

The page's buttons are the user's only way to change the record from the browser: Raise and Lower a finding, Choose an option of an open decision, Close or Drop an open question with a line of why, and Take a backup. One more button, Open session, sends a verb that changes nothing in the record and acts only on the project's terminal: it brings a running session's window to the front, or resumes an ended one in a new window there (starting the terminal's session the way the terminal tab does when it is absent), and refuses a session running outside that terminal with a sentence that says so. Each sends the words of the same `rs-track` verb the user could type in the project's terminal, as the user. Only those verbs, in their buttons' forms, are served to a browser, and only when the browser says the request comes from the page's own address (the Research tab's, or the project's editor's): a page of another project or site, even in the same signed-in browser, can change nothing. A request that carries a browser's marks is treated as a browser's wherever it arrives from, so one that the project's editor relays to the service from inside the container gets the same rule; a page the project's own editor serves may therefore press the buttons, and nothing else.

## The viewer and the readers

Two more pieces serve the Research tab from outside the projects. Both run the tracking service's own code from one image, `rs-research-viewer`, built with the rest of RS's images (Rebuild all builds it again).

| | What it is for | Where it runs | What it can reach |
|---|---|---|---|
| **The viewer** | Holds the Research page's files (its views, buttons and drawing) for every lab project, and nothing else: no record, no reads, no buttons | One shared container, `rs-research-viewer`, beside the web interface; it comes up and goes down with it | Only the web interface, on a network the two share and nothing else joins, with no way out |
| **A reader** | Answers the reads of a **stopped** lab project's record, so its Graph, Wiki, Sessions, Timeline and Table can stay readable; every button is answered "This project is stopped" | One container per stopped project, `rs-track-reader-<project>`, started when its record is asked for and ended when the project is created over, started, updated or destroyed | Nothing: it has no network at all. It answers through a socket file in its own folder of a volume, `rs-track-readers`, which only the web interface mounts whole |

A reader gets its record from the host, never from the project's folder: RS walks to the record without following a link anywhere on the way, refuses anything but the record's two plain files under a size limit, and streams them into the reader's memory, where they are opened read-only with SQLite's settings for a file that cannot be trusted and read only if they are a record of the layout the reader knows. Nothing of the project's folder is bound into the reader, and no file of the project is written. A chat that was still running when the project stopped is not in the record, so a reader says so instead of showing it.

## How the web interface routes the Research tab

The Research tab keeps the project's own tab address (its own origin port), so its sign-in and its remembered sizes and choices stay the project's. The web interface splits each of the tab's requests by its path:

| Request | Goes to | When that fails |
|---|---|---|
| The page's reads (`api/…`) and its buttons' `call` | The project's tracking service, the connection given a few seconds | Only when the connection cannot be made at all (nothing of the request was sent): the project's reader, through its socket. When that fails too, the browser gets the usual error |
| Every other path (the page's files) | The viewer | The usual error |

Nothing on the Research tab's path reads a project's files: whether the project runs is a connection that fails. The viewer and a reader get the request without the browser's cookies, which neither needs. The web interface opens a reader's socket without following a link (a reader writes its own folder of the volume, so a link planted there leads nowhere), and nothing on the tab's path asks the broker.

**Services → Research** has a dropdown of every lab project (the broker's project list, kept to the projects whose record marker says `tracking: true`: one small read of each project's marker, the same read the sidebar's badges make) with Running or Stopped, read on opening, on Refresh and every few seconds while it is shown. Picking a project in the dropdown shows its Research view under it, at the project's own tab address: its session is minted from the Management session, so a stopped and a running view share the page's state. Picking a stopped project, and every look at the list that finds the picked project stopped, asks the broker for its reader, so a project stopped while its view is open is read from its reader at the view's next look; that ask reads the project's marker on the host and, when no reader runs yet, opens the record's two files to copy them into one. When the broker cannot start the reader, the page stops asking for it and says so, until Refresh, another pick or a change of the project's state: the broker answers one call at a time, so a failing start repeated every few seconds would hold up every page. The web interface makes this view no offer, so it has no Terminal or Editor button and opens no terminal.

```mermaid
flowchart LR
  B[Browser: Research tab or Services → Research] --> W[Web interface, the project's tab address]
  W -- "page files" --> V[Viewer]
  W -- "api/…, call" --> S[Project's tracking service]
  W -. "connection cannot be made" .-> R[Reader of the stopped record]
```

## Both agents

Claude Code and pi get the same: the same command and service, the same instructions, the session hooks (Claude Code's settings, pi's extension), the analyst, the referee, the waking of an idle session and the saved chats. The one difference is a researcher's: under Claude Code a survey of the web goes to a surveyor helper, and under pi there is none yet.

## What does not change

Researcher and companion projects are untouched: they keep their memory command, their pages in files read in the Reader tab and their acceptance of findings. No project is converted from one type to another.

## Design decisions

**A type of its own.** The record and its tab come as a new project type, and no researcher or companion project is converted. The types that work today stay as they are, and the two research types can be compared side by side.

**One file, one owner.** The record is one file written only by one service inside the project, which refuses any other program that opens it. Every rule is enforced in one place, and two writers can never disagree.

**A command, not an MCP server.** Agents record through `rs-track`, which knows no verb and needs no knowledge of the tables. The same command works under Claude Code and pi, and a verb is changed in the service alone.

**Rules are refusals.** What matters (a finding's question, its re-run command, a report before a package is given back) is a refusal of the service with the next step in it. An instruction can be missed; a refusal cannot.

**One kind of finding, two levels.** Anything found is recorded as a minor finding, helpers' included, and only a session or the user raises one to major. Recording is free and the user's attention is not: the report carries only what a session judged to matter.

**No acceptance step.** Nothing waits for the user to accept it; the user lowers what they disagree with, or has it withdrawn. The user's attention goes to what was raised and checked, not to one decision per finding.

**Checks on major findings only, started at once.** Raising a finding starts its referee and its re-run in the service, with no step by the agent. A check costs a run, so it is spent where the user reads.

**Decisions are recorded, and answered by button.** A choice the agent needs is a piece of the record with its options and their costs, never only a sentence in the chat. The choice and what it cost are kept, and the user answers it without talking to an agent.

**An idle session is woken by its own runtime.** An answer or a check's outcome wakes the session that waits for it; nothing is typed into its terminal. Where waking fails nothing is sent, and the session hears of it at its next call.

**Reports are enforced where work is given back.** A session cannot give back its package with raised findings and no current report, and there is no way to force a release. The report is what the user and the next session start from.

**Edits as in a wiki.** Anyone may correct any piece, and every version is kept with who, when and why. A correction keeps the piece's links, and nothing said is lost.

**The work apart from the workers.** The tables of the work never point at a session or a helper, and every id is unique across projects. The work can later be copied into another project as it is.

**A session's chat is the runtime's own file.** It is saved into the record when the session ends, without the runtime's copies of requests, image bytes and repeated instructions, and the Sessions view hides tool output, thinking and the runtime's entries until asked. The record keeps what was said, at a fraction of the size.

**Only the user's buttons write from the browser.** The page sends a button's verb as the user, and the service serves nothing else to a browser. The sign-in is the web interface's, which a browser also sends for a page on another port of the same host; the service's own check keeps such a page from writing.

**The page is served apart from the project.** The Research page's files come from the shared viewer, built with RS's images, not from inside each project. A new version of the page then goes live for every lab project with a Rebuild all, without stopping a project and ending its sessions; the service inside the project, which the agents depend on, still changes only with the project's image.

**A stopped project's record is read by a reader of its own, with no network.** Each reader holds one project's record and can reach nothing, so a record crafted to attack its reader cannot reach another project's record, the network or the host. It costs a container's start the first time a stopped project's record is opened.

**Whether a project runs is learned from a connection, never from its files.** The tab's reads go to the project first and to its reader only when the project cannot be connected to; nothing on the tab's path reads a project's files, and a running project's record is never read from outside it. Services → Research reads only each project's marker (whether it is a lab project) at its looks, and the broker opens a stopped project's record only to start its reader.

**Backups are made by hand.** Take a backup writes a copy beside the record. The user decides when one is worth keeping.

**Open session acts on the terminal, never on the record.** Its verb is the user's alone (an agent never moves the user's terminal) and changes nothing in the record; it brings the session's window forward, or resumes an ended session in a new window. A session running outside the project's terminal is refused with the reason, not guessed at.
