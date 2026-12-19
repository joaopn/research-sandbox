---
title: Lab projects
parent: User guide
nav_order: 9
---
# Lab projects

A **lab** project holds one research agent, Claude Code or pi, that works on your data over many sessions and keeps everything it does in one **research record**: the questions, what was found, how each finding was checked, the decisions it asks of you and a short report of each session. You read and steer the record in the project's **Research** tab, in the browser. It is for research that runs for weeks, where you want to see at a glance what was found and what waits for you, without reading files.

How it works inside: [Lab workflow](../architecture/Lab-workflow.md).

## Creating one

Open **New Project** and pick the **lab** card in the Research group. The window opens on the workflow: its name and tagline at the top, with a **Details** button for the full description, and right under them the three switches, with a drawing of the workflow they make and a line on what that setting is good for. Then come the project's name and, beside it, the Claude and pi badges: tick Claude, pi or both. A lab project is its research agent, so at least one is needed. Further down, two boxes, folded until you open them, hold the rest:

- **Agent settings.** The models, on a tab per agent ticked. Beside the agent's model are the models of its helpers, its referee and its two session roles (planning session, work session), starting from **Host → Defaults**. Under pi the referee needs a model: set the Referee row, or the Agent row, on pi's tab.
- **Settings.** The project's egress, locked by default, as for every type but the legacy research one; cloning a git repo into the project; and **Share folders**, for the folders that hold your data: they appear read-only inside the project.

**Create** brings the project up; open its terminal and run `claude` or `pi`.

### Starting from a researcher project

A third folded box, **Import**, starts the new lab project from the research of a researcher project on this machine. Its list shows your researcher projects. A running one is listed as needing to be stopped and cannot be picked: stop it from the sidebar, then open the window again. Leave the list on **No import** for a project that starts empty.

This is a one-time copy, not a conversion. With a researcher project picked, **Create** first reads that project's research. When it can be read, the create makes the lab project as usual and also:

- **copies the researcher project's files** into the new project, each at the same place it had in the researcher project: its data, your scripts, its memory, its logbook and its pages are where they were. Everything in a researcher project names its files by their place under `/workspace` (a finding's re-run command, a package's charter, a Python environment, your own scripts), so they keep working in the new project. What RS itself keeps in a project's folder (its settings, its records, its sign-ins, the editor's settings and extensions) is not copied: the lab project has its own;
- **brings your own instruction files along**: `CLAUDE.md` and `AGENTS.md` at the project's top, and the `.claude/` and `.pi/` folders there (your rules, your helper agents, pi's settings and skills). They are active from the lab project's first session. What RS gives the agents (its instructions, skills, helper agents and hooks) is the lab type's own, never the researcher's;
- **fills the research record**: its questions, its findings with their earlier versions, the re-runs and referee readings each finding had (its mark is worked out from them, as for the lab's own checks), what it knew about the data, the items of its front page (as notes: "line of inquiry", "belief", "in flight" and "open thread"), its journal notes, its logbook entries (as notes of kind "logbook entry", each linked from the findings it cites), its work packages and its earned skills. Each entry keeps its original date, and its history says it came from the import;
- **brings the old sessions' chats along**: every Claude Code and pi chat the researcher project kept becomes one past session of the lab project, with its real dates and its first request as its name, and its helpers under it with their type, their task and their answer. The Sessions tab opens an old session's chat and its helpers' chats, as it does for the lab's own sessions. The chats are taken from the researcher project's folder (`/workspace/.rs/logs/`, see [What you get on disk](on-disk.md#the-agents-session-logs)), or from its stopped container when it has not been started since RS began keeping them there. An old session can be read, not resumed: its **Open session** says so.

The create's progress list shows the extra steps. The copy takes as long as the data does, and the chats make the create longer and the record larger. Meanwhile the rest of the browser keeps working; another create or removal is refused as busy until this one ends, and a start, stop or update of another project waits its turn. The researcher project itself is only read: it is not changed, and you can start it and keep working in it afterwards. No sign-in is copied: the new project starts signed out, like every new project, and you sign in to Claude Code or pi in it as usual. The chats, though, carry everything that was said in them, and with it the e-mail address of the account that was signed in to the researcher project: whoever can read the new project's Research tab can read them.

**When the create refuses.** Nothing is made, and the message says why:

| What you see | What to do |
|---|---|
| The researcher project must be stopped first | Stop it from the sidebar, then create again |
| Its research cannot be imported, followed by one line per problem, each naming a file under the researcher project's folder and what is wrong with it | Have the problem fixed in the researcher project (its agent can read the line), then create again. Nothing is skipped silently: a file that cannot be read stops the whole import |
| Its old sessions' chats cannot be imported, followed by a line naming a chat file in the researcher project's agent home (under `~/.claude/projects` or `~/.local/share/pi-agent/agent/sessions`) that cannot be read as a chat | Start the researcher project, move the named file out of that folder in its terminal, stop it again and create again. The session that chat held is then rebuilt from the journal alone |
| Only a lab project can be created from a researcher project's research | Pick the lab card |
| An earlier project of the same name left a file or folder where the copy would go (the message names it) | Remove that project, or choose another name |

If the researcher project is started while its files are being copied, the create stops with an error after the new project was made: remove the new project, stop the researcher project, and create again.

**Finishing the import.** Two things wait for you after the create. First, a few entries may have no single right place in the lab record: a finding the researcher never tied to a question (every lab finding answers one), or an evidence file that is no longer there. The import holds those back. Second, the past sessions have no report of their own (a report is what you and the next session read of a session, and the researcher's logbook entries are write-ups of single questions, not of sessions), so every past session that recorded something waits for its report. The project's folder gets one script, `finish-import.sh`, and the Research tab's status line says how many decisions and reports wait ("Import from <project>: 1 decision and 9 reports wait") and to run `bash finish-import.sh` in the project's terminal; the create's progress list says so too. Once you have signed in, run it there (`bash finish-import.sh pi` starts pi instead of Claude Code). It starts the agent in the terminal with the import's instructions, and the agent goes through what waits with you, the held entries first:

- **Findings with no question.** The agent lists what waits (`rs-track import flags`) and drafts one mapping of all of them onto questions: for a work package, one question per item of the package's charter that has entries, worded from the charter; for the project, questions worded from what its entries are about; each entry under the question its topic points at. It writes the mapping as a file at the top of the project's folder, tells you where, shows you the whole of it as one table (each question with its entries) and asks you once. On your OK it applies the whole mapping with one command, `rs-track import resolve --map <file>`; when you ask for changes, it changes the file first. The mapping is checked whole before anything is written: a mapping with a problem (a file that is not a waiting entry, an entry twice, an entry under another package's question) writes nothing, and the message names each problem. If you prepared a mapping file yourself beforehand, name it and the agent applies it. Single entries can still be decided one at a time.
- **Missing evidence.** The agent looks for the file, tells you what it found, and records in the finding's hedge what became of it.
- **The past sessions' reports.** Once no entry is held, the agent lists the past sessions (`rs-track import sessions`) and drafts one report for each session that needs one: a headline (what the session established), the context (what it set out to do and what it did) and what is not settled. Each draft comes from that session's own material only: what it was asked and last answered, its helpers' tasks and answers, the journal entries it wrote between its start and its end, and the entries it recorded. When the agent has helpers, it gives each session's draft to one of them, several at once. It writes all the drafts into one file at the top of the project's folder, shows you every draft together and asks you once; when you ask for changes, it changes the file first. On your OK it records them all with one command, `rs-track import report --file <file>`. The file is checked whole before anything is written: every session that needs a report must be in it, once, each with a headline and a context, or nothing is written and the message names each problem. Each report is recorded as written by its session and dated at that session's end, its bullets the findings that were major there at that time, and its history says it was written at the import. The newest session's report becomes the current report of the project or of its package: the one the Research tab's pane shows and the next session is told at its start.

The agent asks you whenever the right choice is not clear from the files. Each entry is written into the record when its last decision is made, with its original dates and by the past session that made it. A question made while finishing is dated, not stamped with today: in a work package, at the package's creation; in the project, at the first date of the earliest entry placed under it. If you end the session before it is done, the script says how many decisions and reports still wait; run it again to go on. When nothing is left, the script removes itself. The run is an ordinary session of yours, kept in the record like any other, and the mapping file and the reports file stay in your folder as yours. An import that brought past sessions always waits for their reports, so the script is there even when no entry is held back.

**Afterwards** nothing of the import itself is left in the project, only what it brought: the record's entries, the old sessions with their chats (in the record only: none is put back where Claude Code or pi keep their own chats, so the agents' own lists of sessions to resume start empty), the earned skills and the copied files (your instruction files among them), and the session in which you ran the script. No instructions, skills or settings were written for the import, and its working files and the script are removed when it ends. The researcher's pages among the copied files (its front page, its logbook, its result pages) were written for the researcher project's agent ("say accept F-3"); read them as history, not as instructions for the lab.

Your instruction files are copied as they are: the import does not edit them. A rule of yours that tells the agent to use the researcher's memory command (`rs-memory open`, `rs-memory claim`) is one the lab agent cannot follow, since a lab project records with `rs-track`. Change such a rule yourself, in the editor or the terminal.

**What the imported record holds.**

- **The old labels.** Each imported entry's history names the file it came from, so `rs-track search F-7` in the project's terminal finds the entry that was F-7; for an entry of a work package, add the package's name (`rs-track search stations F-3`).
- **Minor and major findings.** The entries you had accepted come in as major findings, with their checks. The entries that still waited for your accept or strike come in as minor findings: the lab has no accept step, and a session raises a finding to major with the command that re-runs it. In the Research tab, Explore's **Minor findings** badge lists them.
- **An accepted finding without a re-run command** comes in major and "not checked", with its reason for having none as a note. `rs-track raise <handle> --rerun "<command>"` gives it its command and starts its checks.
- **The past sessions.** Each chat of the researcher project comes back as one ended session, named by its first request, with its real dates and its helpers. An entry belongs to the chat whose memory command wrote it: for Claude Code, the chat whose `rs-memory` call answered with that entry's id at that time; for pi, the chat of the session id the entry carries. A chat that asked something or wrote an entry is a session; one that did neither (a sign-in, say) is not. What no chat covers (the researcher project no longer kept the chat, or it was moved out before the import) is rebuilt from the journal, and such a session says so in its name: its kind, its dates and "rebuilt from the journal". A rebuilt session is cut from the entries the session itself wrote in a memory (its notes, checkpoints, accepts, strikes, skills and new claims), ending where the memory marked the session's end; the memory's housekeeping (its consolidation runs, the planning session's charter and package entries) makes no session of its own, and a logbook entry written just after a session's end belongs to that session. Every entry, change and check no chat's command wrote is credited to the session whose time holds it, or else to the latest session of the same memory that ended before it. A re-run or referee reading belongs to the session that started it. Raising a finding (your accept) and withdrawing one (your strike, or a retraction or newer entry you accepted), and the questions those acts closed or dropped, are credited to you, at their dates. The import's own row keeps only the links between entries, plus any write dated before the first session of its memory.
- **No sources.** The researcher's memory keeps no list of sources, so none are imported. A session records the sources its findings rest on with `rs-track add source`.

## The switches

| Switch | Values | What it does |
|---|---|---|
| Planner | Off (default), On | Off: one session works on the whole project at a time. On: a planning session splits the work into packages with you, and each work session works in one package, in its own tab |
| Subagents | On (default), Off | On: the agent hands analyses to analysts that run in parallel and record their own findings; it raises the ones that matter. Off: it does each analysis itself, one at a time |
| Checks | On (default), Off | On: every finding raised is re-run and read by a referee, and carries a mark. Off: nothing is checked, and a finding never checked reads "not checked" |

The switches are set in the New Project window and changed later in the project's ⚙ window, under **Workflow**, with **Apply**; nothing restarts. Subagents and checks are what each new session starts with; to switch them for one running session only, type `/rs-mode` in it (pi: `/skill:rs-mode`). With the planner on, start the planning session with `claude-plan` (pi: `pi-plan`) in the project's terminal, and a work session on one package with `claude-work <package>` (pi: `pi-work <package>`). The planner can be turned off again once no package is open.

With the planner off, one session at a time holds the project. A second session opened meanwhile can read the record but records nothing until the first one ends or gives the project back; the agent tells you when this happens.

## Working in it

Tell the agent what you want to find out and which data to use, as you would in any project. It records as it works, without being asked: each question it takes up, each finding under its question with the command that produces it again, the dead ends and surprises as notes, the sources a finding rests on (with the source's own file, a paper or a table, when it has it: the record keeps the file, and the referee of a finding that rests on the source reads it). A finding, a question, a note, a source and a report can each show figures. Recording is cheap, so most findings stay minor; the agent **raises** the ones that matter, and those are what you read.

The agent **asks you** before a choice that changes the question, the data or the method, and when a result contradicts a major finding. It records the choice as a decision, with at least two options, what each costs and which it recommends, and tells you in the chat. Answer it in the chat, or with a button in the Research tab: either way the record keeps what you chose.

When the work is done or you end the session, the agent writes its **report** (a headline, the context and what is not settled, with the major findings of what it holds as bullets, under their questions) and gives back what it held. A written analysis goes into the report's **body**, in Markdown, tables included, with figures placed in it; the report's page in the Research tab draws it under the headline, its own headings as the page's sections (see [What a report's body can hold](#what-a-reports-body-can-hold)). The agent may add minor findings as bullets, or take a minor bullet off; every major finding stays a bullet until it is lowered. It cannot give a package back with raised findings and no report. With the planner on, it never marks a package done on its own: it tells you what is answered, and you say when the package is done.

You can correct anything by telling the agent: amend a finding's text or its re-run command, a report's body, add a figure to a finding, a note, a question, a source or a report or take one off, move a finding under another question of its package, replace a source's file, correct a decision's option or its cost, withdraw a finding that does not hold or put it back, reopen a closed question, add or take off a tag or a link. Every version is kept.

## The Research tab

The tab shows while the project's tracking service runs. On a phone the project opens on it. The tab itself opens on the Wiki's main page, which reads where the project stands and what waits for you. Its bar has three views, and at the right two counts that open lists of what waits for you.

- **Explore.** The record as a filtered map: you pick what to see in the column at the left, and the view shows only that, each piece with the chain it hangs from. See [Explore](#explore) below. **Show in Explore**, at the top of a page in the Wiki, opens Explore on that piece alone, with its chain; Back returns to the page.
- **Wiki.** Every piece of the record as a page with its facts and its sections, with its Discussion, its History and What links here. A main page for the project, **Session reports**, recent changes, categories and search; each page has its own address. It is the one place a piece is read, and the buttons that act on a piece are on its page (see [The buttons](#the-buttons)). What each page shows is under [The Wiki's pages](#the-wikis-pages).
- **Sessions.** Every session, newest first, with what it was asked, its runtime, when it ran, its state, its last message, **Read its report** when it wrote one (the page of the report it wrote last) and its **Open session** button. Click one to read its whole chat, and a helper's from there; a piece named in what was said opens its page in the Wiki. **Tool output**, **Thinking**, **Runtime entries** and **Bash commands** show what is hidden at first: while **Bash commands** is off, each run of shell commands shows as one `bash (n)` line, n the number of commands in it. **Copy resume command** copies the command that resumes the session in the project's terminal, while the agent still has its file; **Open session** sits beside it.

An old link or bookmark to the Graph, the Timeline or the Table of earlier versions of the page opens Explore (shown as the Timeline or the Table for those two).

Every name, line and row opens where its thing lives: a question, a finding, a decision, a note, a source or definition, a report, a package or the project opens its page in the Wiki; a session or a helper opens its chat in Sessions; a check, a figure and a check's run open the page of the finding they belong to. Point at one with the mouse and, after a moment, a small card shows what it is, its standing or state, its name, the first lines of its text, and who recorded it and when; it goes away when the pointer moves off.

The page keeps its own history, since the browser's Back belongs to the web interface around it. **←** and **→** at the left of the bar go back and forward through the places you opened since the tab was loaded, and the line under the bar starts with where Back leads ("← Back to Explore: Objected findings"), then where you are. Going back finds the place as you left it: what was selected, the rows that were open, the table you sorted, and how far down you had scrolled.

The left column (Explore's filters, the Wiki's own links, the Sessions list's) and the pane at the right (where the lists below are read) can be made wider or narrower by dragging their border, and hidden with the small button on that border; the border stays, with the button that brings the column back. The sizes are remembered in this browser, per project. When the page is too narrow for the pane beside the view, the pane sits under it, where it can still be hidden.

- **Needs you** counts the open decisions. Its list, oldest first, marks "new" the ones asked since you last opened it, and has the asking session's **Open session** under each. An entry opens the decision's page in the Wiki: the question, who asked and when, what led to it, and each option with its cost and what it would change, the recommended one marked, with a **Choose** button under each.
- **Waiting** counts the sessions that wait for you in their terminal, and lists each with its last message and its **Open session** button; an entry opens the session's chat in Sessions. Both lists are read in the right column beside Explore, and bring it back if it was hidden.

At the right of the bar, before those two counts, is a button for the tool you leave the page for:

- **Terminal** opens the project's terminal inside the page, with the cursor in it, so you talk to the agent and watch the record side by side. It opens under the page's bar, at the right of the columns, after the right column (or where the right column would be when it is hidden, absent, or sits under the view); drag the border between the columns and the terminal to size it. Press the button again to close it; the session keeps running. Whether the terminal is open, and its width, are kept for the project in this browser: the page comes back with its terminal after a reload. While the project is stopped the button is greyed out and says so; an open terminal closes, and comes back when the project runs. With the terminal open the columns are narrower, so on a laptop screen the right column may sit under the view; drag the border, or hide the left column, to give the page more room. A window a view opens (a session's chat) dims the whole page, the terminal included.

The terminal is the same as the web interface's terminal tab. It is the same session, the project's byobu session: what you type in one shows in the other, and if no session is running it starts one that the terminal tab then shows too. It has the same look and settings: font, size, theme, cursor, scrollback, copy on select, **Ctrl+F** search, and links you click open in a new browser tab. A change in Settings → Terminal reaches an open Research terminal while the web interface is open; a Research page in a browser tab of its own, opened while the web interface is closed, keeps the settings it last got. After the project is stopped and started, or the web interface restarted, the terminal says it is disconnected: press a key to connect it again. If the web interface was restarted, the terminal then says it has no sign-in for the project: open the Research tab again from the web interface.

The **Terminal** button shows wherever the page opens: in the project's Research tab, in the Research view in a browser tab of its own, and in Services → Research. On a phone (a window 640 px wide or less, or the web interface in its phone layout) the button is not shown, and the project's terminal is its own tab.

The Research tab's second button in the tab strip (a box with an arrow, beside ⟳) opens the view, signed in, in a browser tab of its own, with its **Terminal** button and without the project dropdown. On a phone the tab has no such button.

### Explore

Explore shows a selection of the record, never all of it at once. The filters come first, in the left column:

- **Find words**: the pieces whose name or text holds every word you type (any case). **Escape** clears it; **Clear all** clears every filter.
- **Views**: one-click selections, each with how many pieces it holds: **Needs you** (the open decisions), **Waiting** (the sessions that wait for you), **Objected findings**, **New since your last visit** (recorded since you last opened Explore on this project in this browser, before this visit to the tab), **What was found (major findings)** (the major findings that are not withdrawn), **Open questions**, **Dead ends and surprises** (the notes the agents keep of an approach that failed or of something unexpected). The view you are on is drawn pressed; pressing it again clears it.
- **Badges**, in groups: **Kind** (questions, major and minor findings, decisions, notes, figures, sources, checks, sessions, helpers, reports; definitions and other files when the record holds them), **Standing of a finding** (checked, objected, being checked, not checked), **State** (open, waits for you, running, answered, closed, dropped, withdrawn, done…), **Package** (each package, and the project for what it holds itself), **Session** (what was done in that session or by its helpers) and **When** (new since your last visit, today, this week, older). Several badges of one group widen the selection (questions *or* decisions); badges of different groups narrow it (major findings *that are* objected). Each badge's number says how many pieces the selection would hold with that badge added or kept; a badge with none is drawn quieter. On a phone the badges fold behind a **Badges** button.

Above the drawing, the chips name what is set, each with its **×**, and a count says how many pieces match. Three controls change how the selection is laid out, and are remembered in this browser per project:

- **Arrange by** decides what the matches hang from. **Questions**: a package → its questions → their findings (major first) → each finding's figures, checks and what it rests on; under a package also its decisions, notes, sources and definitions, and reports. **Who did it**: a session (newest first) → its helpers → what each recorded (findings, questions, decisions, notes, sources, reports), with the checks under the session or helper that raised them, and **You** for what you recorded yourself. A match that has no place in the arrangement (a session, when arranged by questions) is counted in a line above the drawing.
- **Open to** (Packages, Questions, Findings, Evidence; or Sessions, Helpers, What they recorded, Evidence) lays the record out down to that level when nothing is selected. With a selection it opens the matches' own children down to that level.
- **Show as** draws the same selection as an **Outline**, a **Table** or a **Timeline**.

The **Outline** has one row per piece: its kind, its name, its whole text, its badge, and for a row that holds more, how many questions and findings it holds with the marks of their standings and its open decisions. With nothing selected it shows the top of the record only: the packages and their questions, or the sessions, each with its counts and marks. With a selection it shows only the matches and the chain each hangs from; a row that is there only as part of a chain is drawn quieter, and **+N not matching** on it opens the rest of what it holds, in place. The **▸**/**▾** before a row opens or closes it; its name opens the piece where it lives. The **Table** shows the selection one type at a time, in columns you sort by clicking their header. The **Timeline** shows what happened to the selection, newest first, one line per action, under a chart of how much happened on each day and in each hour; a day's bar narrows the selection to that day, as a chip you can remove.

A change of the filters, of the arrangement or of a row's fold adds no step to the page's history: Back leads to the place you were before Explore, and coming back to Explore with Back or Forward finds it as you left it. While agents work, the page reads the record every two seconds: the counts follow, and the rows you opened and where you scrolled stay as they are.

### The Wiki's pages

Each page is put together from the record each time you open it, so it always says what the record says now. Under its title a line says what the piece is and where it sits ("Major finding under …", "Question in the package …"); a box of facts stands at the right. Every state is a small **badge**: a finding's standing (**checked**, **objected**, **being checked**, **not checked**, **minor** for a finding that was not raised, **withdrawn**), a question's, a decision's or a package's state (**open**, **answered**, **closed**, **dropped**, **done**). A badge opens its piece, and shows its card when you point at it. Figures are drawn at the width of the text and numbered on their page ("Figure 1."), with their caption under them; a click on a figure opens the page of the piece it belongs to. A file that is not an image is offered as a download.

- **The main page**: the project's name, and the project's own text when the record holds one; then each package with its state, the first line of what it asks, its major findings with their badges (where it stands) and its counts; **Needs you** and **Recent changes** at the right.
- **A package's page**: **About this package** (its charter, then its questions, each with its state, the badges of the findings that answer it, and a link down to its section); **Where it stands** (each major finding with its badge, then the open decisions with their options and **Choose**); a section per question, as on the question's page; its sources, with their files, and its definitions; the reports written on it, newest first.
- **A question's page**: the question as the title; the box with its state, its package and what was expected before looking; then what answers it: each major finding as a paragraph that ends in its badge, with the objection said under an objected one, and its figures; then the minor findings as a list, each with **Raise**.
- **A finding's page**: its short name as the title and its statement first; **Raise** or **Lower**; what it covers and what may limit it; its figures; the box with its standing, question, package, who recorded it, when and its level; **How it was checked** (each check: what kind it was, how it ended in words, and what it said, or the end of what a re-run printed); what it rests on (findings with their badges, sources with their file to download); the command that runs it again; and where it is used (the reports that list it).
- **A report's page**: its headline as the title; under it the session that wrote it (a link to its chat), its package and when; its body, or its context when it has none; what is not settled; the findings it lists under their questions, each with its badge and **Lower**; its own figures; **Save as a page**.
- **Session reports** (in the Wiki's left column): every report, newest first, with its day, its package, its headline (a link to its page) and its session.
- A decision, a note, a source or definition, a check and a file keep their content, in the same look.

### What a report's body can hold

Besides Markdown (headings, lists, bold and italic, code, tables), a report's body names the record's pieces by their handles, the `w12` that `rs-track` prints. The page never shows a handle; it draws the piece instead:

| In the body | On the page |
|---|---|
| `[words](w12)` | The words as a link to the piece's page, with its card when you point at it |
| `[words](#Title of a section)` | The words as a link that scrolls to the section of that title on the same page (case and punctuation aside); plain words when the page has no such section |
| `[w12]` after a sentence | The piece's badge, as it stands when the page is shown; several in a row sit side by side |
| `![caption](w12)` on a line of its own | The figure, at the width of the text, numbered, with the caption under it; one quiet line with the caption when the record holds no such figure |
| A table, then a line `Table: caption` | The caption under the table, numbered ("Table 1.") |

A handle that names nothing in the record is never shown: a link's words stay as plain text, and a badge is left out. A link to a section moves the page, not you: Back still leads to the page you came from. The same syntax is drawn wherever the page draws Markdown, in a page saved with **Save as a page** too (its names are plain text there).

## Running and Stopped

The page's bar says whether the project runs. **Running**: the page reads the project's own record as it is written, and every button works. **Stopped**: the page reads the record as it was saved when the project stopped, and the buttons that act (Raise, Lower, Choose, Close, Drop, Open session, Take a backup) are not shown, since nothing runs to act on. Explore, Wiki and Sessions all read as usual. A session's chat shows when the record saved it: a session that was still running when the project stopped has its chat saved at the project's next start, and until then its place says the chat is not in the record while the project is stopped.

The badge and the buttons follow at the page's next look when the project is stopped or started. The project's own Research tab closes with its other tabs when the project stops; its record is then opened from Services → Research.

## Saving for offline reading

A lab project's research can be saved as one file that you read without the sandbox: on a laptop on a train, or to send to a colleague. In the project's ⚙ window, open the **Project** tab and press **Save for offline**; it is there for a running project and for one in the "Stopped" fold. The web interface builds the copy, which takes a moment while the button says so, and your browser downloads it as `<project>-<date>-<time>.html` (the date and time it was saved, in UTC).

Open the file in any browser, on a computer or a phone, with no network and nothing else installed. It is the project's Research page as it stood when you saved it: Explore with its filters, the Wiki, the Sessions list, every report with its figures, and the Wiki's search. Its bar says **Offline copy** and when it was saved, in place of Running or Stopped.

The copy only reads:

- It is a snapshot. Nothing in it changes when the project goes on working; save again for a newer one.
- The buttons that act (Raise, Lower, Choose, Close, Drop, Open session, Take a backup) and the **Terminal** button are not in it. **Save as a page** still saves one report as its own page.
- The sessions' chats are not in it: where a chat would show, a line says so. Their reports are.
- It reaches nothing outside itself: the file carries a rule that stops the browser from loading anything over the network while it is open.

The file holds the record itself, so anyone who has it can read everything in it, as you can in the Research tab. Keep it, or send it, as you would the research.

## Services → Research

**Services → Research** (and the sidebar's **Research** entry) shows one lab project's Research view, filling the page: the same page as the project's Research tab, with the same remembered sizes and choices, and with the state, buttons and limits above. It opens on the project you picked last while it still exists, otherwise on the first running lab project by name, otherwise on the first lab project by name. To see another project, use the dropdown at the right of the view's own top bar, before its **Running** or **Stopped** state: it lists every lab project, running or stopped, each with its state ("lab-pi — Running", "lab-scripted — Stopped"), on a phone too. The list is read again when the page opens and every few seconds while it is shown, so a project stopped or started elsewhere shows its new state in the dropdown, and the view's next look follows. Opening a stopped project's view the first time after a while takes a moment while its record is read. When a view cannot be shown, a line says why: when the list of projects cannot be read, a **Refresh** button sits above it; when a stopped project's record or a project's view cannot be opened, a small bar above it holds the dropdown of projects and **Refresh**, and the page stops trying: press **Refresh** to try again (starting or stopping the project, or picking it again, tries again too). With no lab project at all the page only says so. The view here has its **Terminal** button too, after the dropdown, and its terminal is the shown project's. Starting or stopping a project is done from the sidebar.

## The buttons

| Button | Where | What it does |
|---|---|---|
| **Raise** | A minor finding's page in the Wiki; a question's page and its section on its package's page, beside each of its minor findings | Makes the finding major. With checks on, its re-run and referee start; its mark shows when they end. A finding without a command to re-run it cannot be raised this way: the status line says why |
| **Lower** | A major finding's page in the Wiki; a report's page, beside each of its major findings | Makes the finding minor |
| **Choose** | Each option of an open decision, on the decision's page in the Wiki, and on its package's (or the project's) page under **Where it stands** | Answers the decision. The session that asked is told at its next step, and an idle one is woken to read it |
| **Close** / **Drop** | An open question's page in the Wiki | Opens a line for why; confirm it to close the question as answered, or drop it as no longer asked |
| **Take a backup** | Under Explore's filters, in the left column | Writes a copy of the record; the status line names it |
| **Save as a page** | A session's report's page in the Wiki | Saves the report, with its figures, as one file your browser downloads, to read or send without the sandbox. It changes nothing in the record, and works in an offline copy and while the project is stopped |
| **Open session** | A session in Waiting, in Needs you (the session that asked), and in Sessions (its line and its chat) | Shows the session in the project's terminal. A running session's window is brought to the front. An ended one is resumed in a new window of the terminal, in the folder it ran in; when a later session continues it and is running, that one is shown instead. A session started elsewhere (the editor's terminal, over SSH, a box) cannot be shown there, and the status line says so. A session that cannot be resumed (the agent no longer has its file) has the button greyed, with the reason when you point at it. The page's terminal then opens, with the cursor in it, wherever the page is open. The same for Claude Code and pi sessions; nothing in the record changes |

The page's status line says what each press did. The agent sees your presses at its next step (Open session changes nothing it would see). Everything else (adding a question or a tag, correcting a text, withdrawing a finding) you ask of the agent.

Only the project's own pages can press these buttons: the Research tab, and a page the project's own editor serves. A link or a page of another project or another site, even in the same signed-in browser, changes nothing in the record.

## When a session starts

At its start, and again after its context is compacted, a session is told where the work stands: what it holds (the project or one package), the package's charter, the current report, the open decisions, the long runs not yet marked done, and what changed since that report. It also hears which switches it works under. A line in its terminal tells you what kind of session it is (a work session on the project or on a package, or the planning session).

So a new session picks up where the last one stopped, without you carrying anything over.

## The record and its backups

The record is one file inside the project, `/workspace/.rs/track/track.sqlite`, kept across stops, starts and updates. Only the project's tracking service opens it, so do not open or edit it, from the terminal or the editor: read it in the Research tab, or with `rs-track search` and `rs-track show` in the project's terminal (`rs-track help` lists every verb).

Backups are taken by hand: **Take a backup** in the Research tab, or `rs-track backup` in the project's terminal. Each copy goes to `/workspace/.rs/track/backups/`, named by the time it was taken. The skills the agent earned are files beside the record and are not in the copy.
