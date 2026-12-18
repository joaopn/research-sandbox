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
| Report | A session's headline, context and what is not settled, and its written analysis (the body, in Markdown); its bullets are the major findings of what the session holds (the project, or its package) and the minor ones the session put in | A session |
| Note | The working record: what was done, a dead end, a surprise, a correction | Any agent |
| Reference | A source or a definition that findings rest on; a source may keep its own file (a paper, a table) | Any agent |
| File | Kept as bytes in the record: a figure, which a finding, a note, a question, a source or a report may show (several each), or a source's file (one per source) | Any agent, with its piece or added to it later |
| Tag | A word that filters every view | Any agent |

Pieces link to each other: a finding **rests on** a source or another finding, **contradicts** another finding, and any piece **led to** another (a finding that led to a decision, say). The service adds its own links: a check **checks** its finding, a report **includes** its bullets, a finding, a note, a question, a source or a report **shows** its figures, a source **keeps** its file, a piece is **tagged**. `rs-track unlink` takes off a link `rs-track link` wrote, and `rs-track untag` a tag; the removal is an event in the piece's history, and the Research page drops the link or tag at once. The service's own links change only through their own verbs: a figure is taken off with `rs-track amend --drop-figure`, a source's file is replaced with `rs-track amend --file` (the old file stays in the record), a report's bullets follow the major findings and `rs-track report --add` / `--drop`, and a check's link is the check's.

A finding has a **level**, minor or major, and a **standing**: withdrawn, not raised (minor), or, once major, the mark its checks give it. Anyone may correct any piece, and every version is kept with who changed it, when and why; history itself is never changed or deleted. `rs-track amend` corrects a text (a finding's re-run command too, minor or major, and a report's body), adds a figure to a finding, a note, a question, a source or a report or takes one off, moves a finding under another question of its own package, replaces a source's file, and corrects a decision's option or its cost. `rs-track reopen` puts back a withdrawn finding, or reopens a closed or dropped question. What keeps its own verb: making a finding major or minor (raising starts the checks), the check mark (only the checks set it) and a report's bullets. A piece never moves to another package.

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

The checks give the finding one **mark**: `objected` when a check objects (the referee found the finding overreaches or is unsupported, or the re-run ended with an error), `being checked` while a check runs, `checked` when both have a result and neither objects, otherwise `not checked`. An objection stands until the finding is amended (its text, its re-run command, its question, or a figure added or taken off) and a later check of the same kind supports it. A check that gives no result is kept and does not count. The checks get every figure the finding shows. When a finding's text, figures, question, level, withdrawal or mark changes, every report that includes it gets a dated line with its new status.

## Decisions

A session that needs the user's choice records it with `rs-track ask`: what is asked, at least two options, each with what it costs and, optionally, the pieces it would change, and the option it recommends. The user sees it under **Needs you** in the Research tab, drawn on the Graph with what led to it and its options, and answers it there with a button. An answer the user gives in the chat is recorded by the session itself.

An answer given in the browser reaches the session that asked, or the session that continues it: it shows in what others changed at its next call, and an idle session is woken by its own runtime with a line that says to run `rs-track news`. Nothing is typed into a terminal. Where waking fails nothing is sent, and the session is told at its next call. A check's outcome wakes the session that raised the finding the same way.

## Reports

A report is what the user and the next session read of a session: a headline, the context and what is not settled, with the major findings of what the session holds (the project, or its package) as its bullets, under their questions, whoever raised them. Only sessions write reports, never helpers.

A session's written analysis goes into its report's **body**, a Markdown file given with `rs-track report --body <file>`, not into a file of its own: the body is kept with the report and versioned like its other fields (corrected with `rs-track amend`, put back with `rs-track restore`), and the Research page draws it under the headline, tables included. It places a figure of the report's findings by its handle, `![caption](w12)`. Unlike the headline, the context and what is not settled, a body is never carried over from an earlier report. The session chooses the minor bullets: `--add <finding>` puts a minor finding of what it holds in, and `--drop <finding>` takes a bullet off, kept in the report's history. A major finding cannot be dropped (it is lowered first), so a report always lists every major finding. A report may show a figure of its own (`--figure`). The rule is enforced where a package is given back: `rs-track release` refuses while the session has raised findings without a current report. The current report of a package (or of the project) is the one reported last there; the Research tab can save a session's report as one page.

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
| The terminal (`rs-terminal/`) | The web interface itself: its own terminal page, and that page's websocket, which it connects to the project over SSH | The terminal says it is disconnected, or has no sign-in for the project |
| Every other path (the page's files) | The viewer | The usual error |

Nothing on the Research tab's path reads a project's files: whether the project runs is a connection that fails. The viewer and a reader get the request without the browser's cookies, which neither needs; the project's tracking service gets it without the web interface's sign-in cookies and the shared Gitea's, like every page inside a project. The web interface opens a reader's socket without following a link (a reader writes its own folder of the volume, so a link planted there leads nowhere), and nothing on the tab's path asks the broker.

**The terminal.** The page's Terminal button opens the web interface's own terminal page, which the web interface serves on the tab's own address under `rs-terminal/`: the same terminal code as its terminal tabs, with the settings the web interface sends the page. Its websocket is admitted only with the project's tab sign-in and only from a page of that exact address: the sign-in cookie is the same on every port of the host, so a page on another port would otherwise be able to open a shell. The terminal then connects over SSH exactly as the terminal tab does, into the project's byobu session. The web interface sends the page only its terminal settings (and, in Services → Research, the list of lab projects); the page asks nothing of it for its terminal.

A page on the tab's address cannot reach the passwords saved in the web interface's page, so the web interface keeps each lab project's SSH sign-in in its memory. It takes it when a tab session is signed in with it, or asks the broker for it when Services → Research opens a running project, and drops it when the project is destroyed or the web interface restarts; an open terminal then says it has no sign-in until the tab is opened again from the web interface. The cost: a project's tab sign-in (eight hours) also opens that project's shell through its Research tab, as it already did through its editor when the editor is on.

**Services → Research** shows the Research view of one lab project at a time (the lab projects are the broker's project list, kept to the projects whose record marker says `tracking: true`: one small read of each project's marker, the same read the sidebar's badges make), read on opening and every few seconds while it is shown. It opens on the project picked last while it is listed, else the first running lab project by name, else the first by name. The web interface sends the view the list, each project with Running or Stopped, and the view draws it as a dropdown first in the right group of its own top bar; choosing another project there tells the web interface, which shows that project's view. The web interface acts on that choice only while the Research page is shown, only from that page's own frame at the frame's address, only while the frame has the focus, and only for a project of the list it last sent. A view is shown at the project's own tab address: its session is minted from the Management session, so a stopped and a running view share the page's state. Showing a stopped project, and every look at the list that finds the shown project stopped, asks the broker for its reader, so a project stopped while its view is open is read from its reader at the view's next look; that ask reads the project's marker on the host and, when no reader runs yet, opens the record's two files to copy them into one. When the broker cannot start the reader, the page stops asking for it and says so, until Refresh, another pick or a change of the project's state: the broker answers one call at a time, so a failing start repeated every few seconds would hold up every page. The page draws its own small bar only when no view can be shown: **Refresh** when the list cannot be read, the dropdown and **Refresh** when a project's record or view cannot be opened. The view has the Terminal button too, and its terminal is the shown project's, served at that project's tab address like the tab's.

```mermaid
flowchart LR
  B[Browser: Research tab or Services → Research] --> W[Web interface, the project's tab address]
  W -- "page files" --> V[Viewer]
  W -- "api/…, call" --> S[Project's tracking service]
  W -- "rs-terminal/, over SSH" --> T[Project's terminal session]
  W -. "connection cannot be made" .-> R[Reader of the stopped record]
```

## Offline copies

A lab project's Research page can be saved as one HTML file that is read with no network and no RS at all: ⚙ → Project → **Save for offline**, for a running project and a stopped one. The browser asks the web interface for `GET /broker/offline/<project>`, a request of the Management session like the web interface's other `/broker/` reads; for a stopped project it first asks for the project's reader, as Services → Research does. The web interface checks that the project is a lab project (its record marker says `tracking: true`) and builds the copy itself:

| Part of the copy | Read from |
|---|---|
| The page (`index.html`), its style sheets, its scripts, its icon, and each view's own style sheet | The viewer, without the browser's cookies |
| The record (`api/record`) and every figure the page draws (`api/figure/<sha256>`: each file of the record kept as bytes whose media type is an image or not said, once) | The project's tracking service, the connection given a few seconds; only when no connection can be made, the reader of its stopped record through its socket. One copy reads all of it from the one that answered first. No cookie goes with these requests |

Each style sheet and script is put inline in the page, so that none of them can end its element early, the icon becomes a data address, and the record and figures go into one element, `<script type="application/json" id="rs-offline">`, as `{project, saved_at, record, figures}`, each figure a `data:` address, with `<`, `>`, `&` and every non-ASCII character escaped. The first element of the head is a content security policy: `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'`, so the file loads nothing from anywhere and sends nothing anywhere. The answer is that HTML as an attachment named `<project>-<UTC date and time>.html`, never cached. A record or figure that cannot be read, or a page whose files are not in the shape the web interface knows, is refused with a sentence and no file.

The page finds that element and becomes the copy: it loads the record from it and never asks the service anything (no look for changes, no terminal, no button's call), its record counts as not live, so every button that acts is left out as for a stopped project and the Terminal button is never offered, its bar says "Offline copy" and when it was saved, every figure is drawn from the copy (one helper draws all four places a figure shows), and where a session's chat would be read a line says the chat is not in the copy. **Save as a page** still works, from the copy's figures. Online, the page draws exactly what it drew before.

## Both agents

Claude Code and pi get the same: the same command and service, the same instructions, the session hooks (Claude Code's settings, pi's extension), the analyst, the referee, the waking of an idle session and the saved chats. The one difference is a researcher's: under Claude Code a survey of the web goes to a surveyor helper, and under pi there is none yet.

## What does not change

Researcher and companion projects are untouched: they keep their memory command, their pages in files read in the Reader tab and their acceptance of findings. A project never changes its type. A new lab project can be started from a stopped researcher project's research (below), but that is a one-time copy: the researcher project is only read, and afterwards the two go their own ways.

## Starting from a researcher project

The New Project window's lab card has a folded **Import** box listing the researcher projects (the command line has the same option, see the [CLI reference](../user-guide/cli-reference.md)). A create with an import does two things on top of a plain create: it copies the researcher project's workspace into the new one, every file at the place it had there, and fills the new record from the copy and from the chats of the old sessions, which it reads out of the stopped researcher project's container. What the copy cannot place by itself waits for the user, who finishes it from the project's terminal after signing in. No sign-in is copied: the new project starts signed out, like every project. Because the copy takes as long as the data, the broker runs such a create in a detached child that the browser tails, holding the machine-wide lock of project actions like any create.

```mermaid
sequenceDiagram
  participant H as RS (host)
  participant S as Researcher project (stopped)
  participant T as Throwaway containers
  participant L as New lab project
  participant U as User, in the project's terminal
  H->>S: stopped? a current researcher project?
  H->>T: dry run of the import over the source, read-only, no network
  T-->>H: imports, or the list of errors (nothing made)
  S->>T: each runtime's chat folder, streamed out of the stopped container
  T-->>H: the chats read, none there, or the chat files that cannot be read (nothing made)
  H->>T: copy the workspace into the new one, every file at its old place
  S->>T: the chat folders again, written as archives into the new import folder
  H->>L: the import request, the brief and the script, before the container starts
  H->>L: start
  L->>L: tracking service imports in one transaction (the chats as past sessions), removes the archives, puts finish-import.sh in the workspace, then serves
  H->>L: rs-track import status, a failure is the create's error
  U->>L: signs in, runs bash finish-import.sh
  L->>L: the agent decides the flags, then writes the past sessions' reports, with the user
  L->>L: nothing waits: the import folder and the script are removed
```

**The strict check.** Before anything exists, RS checks that the source is a current researcher project (not a companion, not the retired plain researcher type) and stopped, and that nothing an earlier project of the new name left is in the way: a name at the new workspace's top that the copy would write into (one the source has at its top too), an earlier research record, an unfinished import. Then the lab image's own tracking service reads the source's workspace in a throwaway container (no network, no capabilities, a read-only root, the source mounted read-only) exactly as the import will. Any file it cannot read the way the researcher's memory tool writes it is an error naming that file, and the create is refused with every such line: a missing memory folder, a link or a non-regular file anywhere it reads, an entry that does not follow the grammar, an unknown kind, field or relation, a relation to an id that does not exist, two entries with one id, a malformed check, package or skill file. An image whose tracking kit is older than the host's is refused too. Nothing is skipped and nothing is guessed.

The old sessions' chats are checked the same way. A stopped project's container still holds its agents' home folders, so for each runtime RS streams the one folder that holds its chats out of the stopped container (Claude Code's `~/.claude/projects`, pi's `~/.local/share/pi-agent/agent/sessions`) straight into another throwaway container of the lab image, with the same limits, whose tracking service reads the stream as the import will; nothing of it is written on the machine running RS. In a project that has started since RS keeps the session logs in the workspace, that folder is a link to `/workspace/.rs/logs/claude` or `/workspace/.rs/logs/pi`, and RS follows it there; in an older one the chats are in the container's home itself. A folder that is not there means no chats of that runtime. A chat file that holds lines and yet no dated entry, or a pi chat with no header naming its session, refuses the create with a line naming the file by its place in the researcher project's agent home, and one more line saying what the user can do: start the researcher project, move that file out of its folder in its terminal, stop it again and create again; the session it held is then rebuilt from the journal alone. Any other failure to read the folder out refuses the create too. Only these two folders are ever read out of the source: never the rest of an agent's home, never a sign-in file.

**The copy.** A second throwaway container, with the same limits, copies the source's tree into the new workspace itself, every file at the place it had in the source. Everything in a researcher project names its files by their full place under `/workspace` (the re-run commands in the record, the charters, Python environments, the user's scripts), so a copy one folder down would leave none of them working. The names RS itself writes into a project's workspace are left out at the top: RS's settings and records (`.orchestrator`, `.rs`), every sign-in stash a restart can leave, the role services', boxes' and workers' folders, the mount points of shared folders, the editor's own folder (`.local`, its settings and extensions). What the new project has of those is its own, and every name the create has put into the new workspace before the copy is one of them. The same names deeper down are copied. The user's own instruction files at the top (`CLAUDE.md`, `AGENTS.md`, `.claude/`, `.pi/`) are copied: RS keeps its instructions, skills, hooks and helper agents in the agents' home folders, which the copy never reaches, and writes nothing into a project's `.claude/` or `.pi/`, and the new project's settings record says, from its create on, that such files are the user's. The copy never replaces a file already in the new workspace: a folder on both sides merges and keeps the new side's owner and mode (the workspace's own folder included), and a file already there fails the copy and the create. Whatever the copy makes is owned like the agent's own files. Then, for each runtime whose chats the check read, RS streams that folder out of the stopped source again into a throwaway container that writes it, as one archive (`chats-claude.tar`, `chats-pi.tar`), into the new workspace's import folder (below), as the agents' user, as a new file: it never replaces a file and never writes through a link, and a failure ends the create like a failed copy. The create's progress list shows this as a step of its own. Afterwards RS checks that the source is still stopped (a start from the command line takes no lock); if it was started, the create fails.

**The deterministic stage.** RS writes the import's request, the agent's brief and the finishing script into the new workspace (`/workspace/.rs/track/import/`, folders the copy's container made as the agents' user) before the container starts; the brief and the script are RS's own text, never baked into the image. The tracking service, at its start and before it serves, reads the copy and the chats' archives with the same parsers as the dry runs and writes everything it can place in one transaction, each piece and each change with the date the researcher's files give it, and each by the past session it is credited to, or by the user for the user's own acts (below); the import's own row, "import from <project>", writes the links between entries and only what falls before the first session of its memory. The import lands whole or not at all: on a failure the request stays with its reason, the Research tab says it, and the next start tries again. Once the import is kept, the service removes the chats' archives by name: every chat is in the record. The create waits for the service with no deadline, since the service imports before it listens, then reads `rs-track import status`: an import that failed is the create's error at its end, and decisions or reports that wait are a note in its progress.

| Researcher | Lab record |
|---|---|
| The project's memory | the project scope |
| A work package, its charter and state | a package scope with that charter and state, its memory in it |
| Line of inquiry items, open threads | notes of kind `line of inquiry`, `open thread` |
| Beliefs, in-flight items | notes of kind `belief`, `in flight` |
| A question, open or answered | an open question; a closed one, led to from the entry that answers it |
| A finding accepted (current or contested) / staged, waiting for the user's accept or strike | a finding, major / minor (the lab has no accept step: a session raises a finding with its re-run command) |
| An accepted finding with no re-run command | a major finding, "not checked", its reason as a note of kind `no re-run`; `rs-track raise <handle> --rerun "<command>"` gives it its command and starts its checks |
| A finding struck, withdrawn by a retraction, superseded | a finding withdrawn, with the strike's reason, the retraction's statement, or "superseded by …", at that date |
| A fact about the data | a finding tagged `fact about the data` |
| Title, statement, scope, hedge, topic | name, statement, covers, hedge, a tag per topic |
| `answers`, `contradicts`, `depends-on` | the finding's question, `contradicts`, `rests on` |
| Earlier versions | the finding's earlier versions, replayed oldest first with their dates |
| A re-run or a referee reading in the finding's checks | a check piece of the lab's own kind with its outcome and dates; the mark follows by the lab's rule |
| An evidence file | a file piece the finding shows: an image kept as bytes, any other file by its path in the copy |
| Journal notes (did, dead-end, decision, surprise, correction) | notes of those kinds |
| A logbook entry | a note of kind `logbook entry`, its four sections under their headings, led to from each finding or fact it links to (accepted or staged) |
| Earned skills | the lab's skills folder, with their log |

What holds no research of its own (system journal entries, jobs, the sessions' own switch files, old front pages, the generated pages) is not imported; it stays readable where it was, among the copied files. The researcher's memory keeps no sources, so none are imported; a session records the sources its findings rest on with `rs-track add source`. Each imported piece's history names the file it came from (`memory/record/F-7.md`, `packages/stations/memory/record/F-3.md`), and `rs-track search` matches it, so `rs-track search F-7`, or `rs-track search stations F-3` for a package's entry, finds the entry by its old label. The Table's level filter lists the imported minor findings.

**The past sessions.** Each chat the researcher project kept, Claude Code's and pi's, comes back as one finished session of the lab project, with the chat's session id, its real start and end (its earliest and latest dated entry), its first request as its name and its last answer; its helpers hang under it with their type, their task and their answer. Each chat is kept in the record as a live session's is when it ends, so the Sessions tab opens it and its helpers' chats; it can be read, not resumed, and its Open session says so. An entry is credited to the chat whose memory command wrote it. For Claude Code, whose memory labels say only "claude", that is the chat with the one `rs-memory` call whose time, from the call to its result, holds the entry's time and whose result names the entry's id (a helper's call counts as its session's); a check, the chat whose call that started it names its finding. For pi, an entry carries its session's id, which names its chat (a helper's id, its session's chat). A chat that asked something or wrote an entry is a session; one with neither, such as a sign-in, is not.

What no chat covers is rebuilt from the journal, as below, and each such session is named by its kind and its dates and says it was rebuilt ("work session of 2026-11-29 06:16 to 2026-11-29 13:57 UTC, imported from <project>"; the page adds "rebuilt from the journal"). That happens when the researcher project no longer kept a session's chat, when the user moved a chat file out before the import, and for every session of a researcher project whose agents kept no chats. Within a memory, the time between a chat's first and last entry there is that chat's, and only the rest is cut into rebuilt sessions. Only the entries a memory's own session writes open or extend a session: its notes (did, dead-end, decision, surprise, correction), checkpoints, accepts, strikes, skills, and its claims as they were staged. A "session ended" entry, written at the end of every session that changed the memory, closes the open session; a change of the session label on the own entries closes it too. The memory's housekeeping opens, extends and closes nothing: a consolidation (a run started at a close or at the next session's start), and the charter and package entries the planning session writes into a package's journal. A logbook entry never opens a session; one written after a session's end mark, before the next own entry, moves that session's end to its time. A memory with no own entry, such as a package that was chartered and never worked, gives no session. The project's memory gives planning sessions when the new lab project works in packages, and work sessions when it does not. A package's memory gives work sessions that took that package, and a package hangs under the planning session that created it.

Each dated write no chat's command wrote is credited by one rule: to the session of the entry's memory whose span holds its date; when none does, to the latest session of that memory that ended before it; when there is none, to the import's own row. That holds for findings, questions, notes (the logbook's entries among them), tags, evidence files, and for the past checks: a re-run or referee reading was started by the session, which waited for it, so its check piece is recorded by that session and its run hangs under it; the run's own row writes its result, as a lab check's run does, and the finding's mark follows by the lab's rule. The user's acts are the user's: the researcher's agent accepted or struck an entry only on the user's word, so a finding raised by an accept, a finding withdrawn (struck, withdrawn by an accepted retraction, superseded by an accepted entry), and a question closed or dropped by those same acts are recorded by the user's row, at their dates. The import's own row keeps the links between entries. A rebuilt session has no chat to read, and its Open session says its chat was not copied.

**The logbook.** A researcher's logbook entry is the write-up of one question (the question, the results, the open threads, where to pick up), and several are often written together at a session's close, so it is not a session's report: one session would have had seven reports and most none, and the project's current report would have been whichever entry was written last. Each entry is therefore a note of kind `logbook entry`, named by its title and dated and credited like any other write, and every finding or fact it links to has a `led to` link to it, so the Wiki's "What links here" of the note lists them. The past sessions get their reports of their own at the finish (below).

**Flags, reports and the finishing script.** Two kinds of entry have no single right place: a finding or fact with no question (every lab finding answers one), and an evidence file found nowhere in the new project. The deterministic stage flags and holds them, unwritten, each with the rows that are to write it by the rule above. And every past session that recorded something has no report: it waits for one. The service puts the script `finish-import.sh` at the workspace's top while decisions or reports wait, so an import with past sessions always has it, held entries or not; the reads' `meta.import` says how many of each (`left`, `reports`), and the Research tab's status line says both and names the script. The user signs in to Claude Code or pi as usual and runs `bash finish-import.sh` in the project's terminal. The script asks the service whether anything still waits; if so it starts the project's agent there, interactively (Claude Code when it is installed, else pi; an argument picks the other), with one first message: run `rs-track import brief` and follow what it prints. The brief names nothing in the import's folder: the agent lists what waits with `rs-track import flags` (each flag with its entry's file in the copy and its topics) and reads the researcher's files where they were.

For the entries with no question, the agent drafts one mapping onto new questions (a package's from the numbered questions of its charter, the project's from what its entries are about, each entry under the question its topic points at), writes it as a JSON file at the workspace's top, shows the user the whole of it as one table and asks once; on the user's OK it applies it with `rs-track import resolve --map <file>`. A mapping file the user prepared beforehand is applied the same way. The service checks the whole mapping before it writes anything (the source, each question's text and package, each file a waiting entry of the same package, no file twice) and refuses with a sentence per problem; a good one is applied in one transaction: each question made, then each entry decided as a single decision would decide it, placed when that was its last flag. Single flags are still decided with `rs-track import resolve <flag>` (an existing question, a new question, a sentence for the finding's hedge). `import resolve`, `import flags` and `import brief` are the verbs of a session or the user, and every decision goes through the service's own checks, so the result fits the schema whatever is decided. A question made while finishing is dated, never stamped with the day of the finish: a package's at the date its package was recorded, by the row that recorded it; the project's at the earliest first date among the entries placed under it, by the row that writes that entry. The decision itself is an event of the caller, now. A held entry is written when its last flag is decided, with its original dates and by its saved rows. Once no flag waits, the agent writes the past sessions' reports. `rs-track import sessions` lists every imported session, numbered s1, s2, … in the order they started: its kind, package and dates, its chat or that it was rebuilt, what it was first asked and last answered, its helpers' tasks and answers, the journal folder of each memory it wrote in with the first and last date of what it wrote there, what it recorded, whether it needs a report and its report. The agent drafts each report from that session's material alone (its line in the listing, the journal entries between its dates, the pieces it recorded), one helper per session when the agent has helpers (a general one, not the analyst), writes all the drafts into one JSON file at the workspace's top, shows the user every draft together and asks once; on the user's OK it records them with one `rs-track import report --file <file>`, a session's or the user's verb. The service refuses the call while a flag waits (the bullets depend on the held findings being placed), and checks the whole file before it writes anything (the source, each session one that needs a report, none twice, every one that needs a report present, a headline and a context for each), with a sentence per problem. Then, in one transaction and in the order the sessions ended, it records each report in the session's project or package, as written by that session and dated at its end, its history saying it was written at the import from the session's journal, entries and chat; its bullets are the findings there that were major and not withdrawn at the session's end, by the dates of their raise and withdrawal; then its `reported` event at the same date, and an event of the caller, now, saying it was decided at the import. Since the current report of a project or package is the one reported last, the newest session's report is the current one, as if each session had written its report when it ended.

When the agent ends, the script asks again: with decisions or reports left it says how many and stays, to be run again; with none it removes itself. The run is an ordinary session of the user's, recorded like any other. Claude Code and pi get the same script and brief.

**The traces.**

| What | Where, while pending | How it goes |
|---|---|---|
| The request, the brief, the flags, the held entries, the script's source, the failure reason | the import folder in the tracking service's data folder | each removed by name once the last flag is decided and the last report written; then the folder |
| The archives of the old sessions' chats (`chats-claude.tar`, `chats-pi.tar`) | the import folder, only until the import is kept | removed by name by the service once the import is kept (every chat is in the record then); a failed import keeps them for the next start's try |
| `finish-import.sh` | the workspace's top, only while flags or reports wait | removes itself when nothing is left; the service removes it too when it is still the file it put there, byte for byte |
| Hooks, instructions, skills, commands for the import | none | — |
| The status line | read from the import folder | goes with the folder |
| Which project was imported | not stored in the new project's settings | — |
| The dry-run and copy containers, the chats' checks and copies included | throwaway | removed when they exit |
| Chats or sign-in files in the new project's agent home | none: the chats are in the record only, and no sign-in file is read out of the source | — |

What stays by design: the imported pieces and their history (each says it came from the import), the old sessions with their chats and their helpers' chats, in the record, the copied files (the data, the evidence, the user's own instruction files), the copied earned skills, the session in which the user ran the script, an ordinary session of theirs, and the mapping file and the reports file its agent wrote at the workspace's top, which are the user's.

## Design decisions

**A type of its own.** The record and its tab come as a new project type, and no project ever changes its type. The types that work today stay as they are, and the two research types can be compared side by side. A lab project can start from a researcher project's research, as a copy (below).

**An import is a one-time copy, and the source is never touched.** The new lab project gets its own copy of the researcher project's files and research, and the researcher project can keep working. RS reads the source only inside throwaway containers, which mount its workspace read-only or receive its chat folders as a stream; it must be stopped, so that what is copied is one consistent state. A conversion in place would have had to rewrite or guess at a live project's files; a copy costs disk space and the time of the copy.

**The deterministic stage errors and never guesses.** Every researcher file is read strictly, and anything that cannot be read the way the memory tool writes it refuses the create before anything is made, naming the file. Only the two cases a careful reading still cannot place (a finding with no question, an evidence file that is gone) are held, as flags decided later through the service's own checks. A skipped file would be research silently lost; an error names it, and the user can fix it and try again.

**Past sessions come from their chats, and the journal fills the gaps.** The researcher memory does not record which Claude Code session made an entry (its label says only "claude"; pi entries carry the session's id), but the chats do: each memory command a chat ran and its answer, which names the entry it wrote. So each chat the researcher project kept becomes a session with its real dates, its request, its helpers and its words, and an entry goes to the chat whose command wrote it. Where no chat is left, the sessions are cut where the memory tool marked a session's end, from the entries a session writes itself, leaving the memory's housekeeping out, so a consolidation run or a planning session's charter entry never shows as a session of its own; such a session says it was rebuilt from the journal, and one that ended without its mark (killed, or crashed) shows merged with the next one. A project imported flat, with every entry under one row, would hide how the research was done. The costs: a longer create and a larger record, and the chats carry everything said in them, the e-mail address of the account that was signed in to the researcher project included. A chat file that cannot be read refuses the create, before anything is made, rather than being skipped; the user moves it out of the researcher project and the session it held is rebuilt from the journal.

**The chats come into the record only, and no sign-in file leaves the source.** RS reads exactly two folders out of the stopped researcher project's container, the ones that hold Claude Code's and pi's chats, and streams them from container to container, never onto the machine running RS; the tracking service reads them into the record and removes them once the import is kept. Nothing is put into the new project's agent home: its agents start with no sessions of their own to resume, and an old session is read in the Sessions tab, never resumed, since resuming it would need the old project's agent state. The rest of the agents' home, the sign-in files among it, is never read, so each project keeps its own sign-in.

**Each write keeps its author.** A write is credited to the session that made it, or to the latest one before it in the same memory; the checks to the session that started them; accepts and strikes to the user, whose word they were. Entries held for a decision keep the same authors when they are placed, and questions made while finishing take the dates of the research they organise. The import's own row keeps only what no one wrote: the links between entries. A record that showed the import as the author of half the research, or questions asked after the findings that answer them, would misstate how the research was done.

**The decisions are made interactively, in the user's own session, after their own sign-in.** The held entries are decided by the project's agent started from the user's terminal, not by a run in the background. The agent can ask the user when an entry is unclear, instead of guessing. The entries with no question are shown to the user as one mapping and applied whole on one answer, rather than asked about one at a time: the user reviews the structure of the questions at once, and a mapping that is wrong anywhere writes nothing. Because the run needs the project to be signed in, nothing of the researcher project's sign-in is copied, and each project keeps its own sign-in, as every project does. The cost: the held entries are not in the record until the user has signed in and run the script.

**The past sessions' reports are written at the import, in one call.** A report is what the user and the next session read of a session, and the researcher's memory has none per session. They are drafted at the finish from each session's own material, shown to the user together, and recorded in one call, each as written by its session at its end with its bullets as they stood then, so the record reads as if each session had reported when it ended and the newest one's report is the current one of its project or package. One call, in the order the sessions ended, because the current report is the one reported last: reports recorded one at a time, in whatever order they were agreed, would leave an older session's report as the current one. The call waits for the held entries to be placed, since a report's bullets are its session's findings. The cost: every past session that recorded something waits for its report, so an import with nothing held still needs the user's signed-in session to finish.

**The files land where they were.** The copy puts every file of the researcher project at the place it had there, with no folder of its own for the import. Everything in a researcher project names its files by their full place (re-run commands, charters, Python environments, the user's scripts), and a copy one folder down would have broken all of them, or needed rewriting the user's files.

**The user's instruction files come along; the harness's are the lab's.** `CLAUDE.md`, `AGENTS.md`, `.claude/` and `.pi/` at the workspace's top are the user's own: RS writes its instructions, skills, hooks and helper agents into the agents' home folders and nothing into those, so the copy brings the user's rules and helper agents and nothing of RS's researcher harness. Whatever RS writes into a project's workspace is left out of the copy, so the lab project's is its own. The import does not edit the user's files: a rule that names the researcher's memory commands is one the lab agent cannot follow, and the user changes it.

**Nothing of the import is written where an agent picks it up by itself.** The import's brief, flags and held entries live in a folder of the tracking service's data, which the agents' instructions never point at; the only thing the import puts in the workspace is the script, which does nothing until the user runs it, and whose first message to the agent is the only way to the brief (`rs-track import brief`, which refuses once nothing waits). No instruction file, skill, command or hook is added for the import, and its files and the script are removed when it ends. Every lab project, imported or not, then carries exactly the same instructions from RS, and no future session can mistake the import's brief for its own task. The user's own instruction files, which come along with the copy (above), are the user's, not the import's.

**One file, one owner.** The record is one file written only by one service inside the project, which refuses any other program that opens it. Every rule is enforced in one place, and two writers can never disagree.

**A command, not an MCP server.** Agents record through `rs-track`, which knows no verb and needs no knowledge of the tables. The same command works under Claude Code and pi, and a verb is changed in the service alone.

**Rules are refusals.** What matters (a finding's question, its re-run command, a report before a package is given back) is a refusal of the service with the next step in it. An instruction can be missed; a refusal cannot.

**One kind of finding, two levels.** Anything found is recorded as a minor finding, helpers' included, and only a session or the user raises one to major. Recording is free and the user's attention is not: the report carries only what a session judged to matter.

**No acceptance step.** Nothing waits for the user to accept it; the user lowers what they disagree with, or has it withdrawn. The user's attention goes to what was raised and checked, not to one decision per finding.

**Checks on major findings only, started at once.** Raising a finding starts its referee and its re-run in the service, with no step by the agent. A check costs a run, so it is spent where the user reads.

**Decisions are recorded, and answered by button.** A choice the agent needs is a piece of the record with its options and their costs, never only a sentence in the chat. The choice and what it cost are kept, and the user answers it without talking to an agent.

**An idle session is woken by its own runtime.** An answer or a check's outcome wakes the session that waits for it; nothing is typed into its terminal. Where waking fails nothing is sent, and the session hears of it at its next call.

**Reports are enforced where work is given back.** A session cannot give back its package with raised findings and no current report, and there is no way to force a release. The report is what the user and the next session start from.

**The words reach every record at the service's start.** The types, kinds and relations a record starts with are rows of the record itself, seeded from the service's schema when the record is made. When the service opens a record for writing, it brings those seeded rows to the schema it carries, in one transaction: a missing word is added, one that differs is changed, and nothing is deleted, so a kind a project added stays and a record made before a new word or field gains it at its next start. The tables do not change, so the layout version stays and a stopped project's reader, which never writes, reads the record as it is.

**A source's file and the figures are kept as bytes.** A source's own file (a paper, a table) is kept in the record beside its locator, as figures are, so it outlives the folder it came from and the checks of a finding that rests on the source get it beside the finding.

**Edits as in a wiki.** Anyone may correct any piece, and every version is kept with who, when and why. A correction keeps the piece's links, and nothing said is lost: a link, a tag or a figure taken off stays in the history, and a withdrawn finding or a closed question can be put back.

**The work apart from the workers.** The tables of the work never point at a session or a helper, and every id is unique across projects. The work can later be copied into another project as it is.

**A session's chat is the runtime's own file.** It is saved into the record when the session ends, without the runtime's copies of requests, image bytes and repeated instructions, and the Sessions view hides tool output, thinking and the runtime's entries until asked. The record keeps what was said, at a fraction of the size.

**Only the user's buttons write from the browser.** The page sends a button's verb as the user, and the service serves nothing else to a browser. The sign-in is the web interface's, which a browser also sends for a page on another port of the same host; the service's own check keeps such a page from writing.

**The page is served apart from the project.** The Research page's files come from the shared viewer, built with RS's images, not from inside each project. A new version of the page then goes live for every lab project with a Rebuild all, without stopping a project and ending its sessions; the service inside the project, which the agents depend on, still changes only with the project's image.

**A stopped project's record is read by a reader of its own, with no network.** Each reader holds one project's record and can reach nothing, so a record crafted to attack its reader cannot reach another project's record, the network or the host. It costs a container's start the first time a stopped project's record is opened.

**Whether a project runs is learned from a connection, never from its files.** The tab's reads go to the project first and to its reader only when the project cannot be connected to; nothing on the tab's path reads a project's files, and a running project's record is never read from outside it. Services → Research reads only each project's marker (whether it is a lab project) at its looks, and the broker opens a stopped project's record only to start its reader.

**An offline copy is the page itself, with the record inside it.** The copy is the same Research page, its files and the record put into one file, rather than a second, simpler export: every view reads as in the tab, and it changes with the page. It is read-only by construction (its record is not live, and nothing in it can reach a service) and a policy in the file forbids any request at all, so a copy opened anywhere stays a closed file. It holds the reports, not the sessions' chats, which would make it far larger and carry everything said in them. The costs: the copy is a snapshot that never updates, and it holds the record in the clear, so anyone with the file can read the research.

**Backups are made by hand.** Take a backup writes a copy beside the record. The user decides when one is worth keeping.

**Open session acts on the terminal, never on the record.** Its verb is the user's alone (an agent never moves the user's terminal) and changes nothing in the record; it brings the session's window forward, or resumes an ended session in a new window. A session running outside the project's terminal is refused with the reason, not guessed at.

**The Research terminal is the web interface's own, served on the Research tab's own address.** The page opens its terminal itself, so one terminal goes with the page everywhere it opens, a browser tab of its own included, and it is the same code, with the same settings, as the terminal tab. The cost: the web interface keeps lab projects' SSH sign-ins in its memory, and a project's tab sign-in also opens its shell.
