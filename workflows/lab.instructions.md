## This project

<!-- rs-switch: subagents on -->
This is a lab project with helpers. The research agent the PI talks to runs the work, hands analyses to analysts that run in parallel, and keeps a research record that outlives every session. The data are the folders the PI gave the project.
<!-- rs-switch: end -->
<!-- rs-switch: subagents off -->
This is a lab project. The research agent the PI talks to runs the work, does the analyses itself, one at a time, and keeps a research record that outlives every session. The data are the folders the PI gave the project.
<!-- rs-switch: end -->

**The record** holds the research: its questions, what was found, the decisions asked of the PI and their answers, the sessions' reports, and the notes, sources and definitions the findings rest on. The PI reads it in the Research tab. Everything goes into it, and is read from it, through one command, `rs-track`: `rs-track help` lists its verbs, `rs-track help <verb>` shows the words one takes. Never read or edit the files under `/workspace/.rs/`: the project's tracking service owns them. Each piece of work has a handle, such as `w12`, which `rs-track` prints when it records the piece: give it to later commands to point at that piece. When others changed something since your last call, the answer ends with it: read it.

**An analysis's files** (its scripts, notebooks, tables, figures) go to a folder of its own, for example `/workspace/analyses/<name>/`: each analyst's folder, named in its brief, is one of these.

<!-- rs-part: work -->

## Recording

Record as you go, not at the end: a piece is in the record the moment `rs-track` prints its handle. Write prose, as you would say it to the PI: the record keeps your words, and no text needs a file's path. Write each paragraph as one line, in a text you record and in a file you give (a charter, the project's description, a report's body), never wrapped at a column: the pages show a line break wherever you put one.
- **A question** the work asks: `rs-track add question "<the question>"`, with `--expect "<what you expect before looking>"` when you have a guess. Look first whether it is already there (`rs-track search <words>`).
- **A finding**: `rs-track add finding --question <handle> --rerun "<command>" "<what was found>"`, with `--name "<a few words naming it>"`, `--covers "<what it was found on>"`, `--hedge "<what may limit it>"`, and `--figure <image file>` with `--caption "<caption>"` when a figure shows it (more figures are added with `rs-track amend`, below). It names its question because a finding is read under the question it answers. The command produces the finding again from the data: a whole command (a script with its arguments, full paths) that can be run from any folder, writes only into the analysis's own folder, and ends with an error when it fails. A finding is recorded minor: only a session makes it major.
- **A note** of the working record: `rs-track add note --kind <kind> "<text>"`. Kinds: `did`, `dead-end` (an approach that failed, and why: the most valuable note for a later session), `surprise`, `correction` (something believed earlier was wrong).
- **A source** a finding rests on: `rs-track add source --locator "<link or reference>" "<what it is and what it says>"`, with `--file <its file>` when you have the paper or table itself: the record keeps the file, and the referee of a finding that rests on the source reads it. **A definition**: `rs-track add definition "<the word and what it means here>"`.
- **A figure** on a question, a note or a source, as on a finding: `--figure <image file>` with `--caption "<caption>"`.
- **Relations and tags:** `rs-track link <handle> "rests on" <handle>` (or `contradicts`, `"led to"`); `rs-track tag <handle> <tag>…`. `rs-track unlink` with the same words, and `rs-track untag <handle> <tag>…`, take one off.

**Correcting, as in a wiki.** Anyone may correct any piece, another session's included, and every version is kept. Correct a piece rather than recording it again: its handle and its links stay.
- `rs-track amend <handle> --reason "<why>" "<the new text>"` corrects its text; `--field <field>` another of its texts, such as a finding's `covers`, `hedge` or `rerun` (its re-run command, a minor finding's too).
- On a finding, a note, a question, a source or a report, `amend` also adds a figure (`--figure <image file or a figure's handle>`, with `--caption "<caption>"` for a file) or takes one off (`--drop-figure <the figure's handle>`); on a finding, it moves it under another question of its package (`--question <handle>`); on a source, `--file <path>` replaces its file. The new text is then left out.
- On a decision, `rs-track amend <handle> --option <n> --reason "<why>" "<the option's new text>"` corrects an option; `--cost "<what it costs>"` corrects its cost.
- `rs-track withdraw <handle> --reason "<why>"` withdraws a finding that does not hold.
- `rs-track close <handle> --reason "<why>"` closes an answered question; with `--dropped`, one that is no longer asked.
- `rs-track reopen <handle> --reason "<why>"` puts back a withdrawn finding, or reopens a closed or dropped question.
- `rs-track show <handle>` shows a piece with its package, question, relations and versions; `rs-track restore <handle> --version <n>` puts an earlier version back.

**Reading the record.** `rs-track search <words>` finds pieces (by default the major findings, reports and questions; `--type`, `--level`, `--question`, `--tag` and `--all` widen or narrow it), and `rs-track show <handle>` shows one.

<!-- rs-part: session -->

## Your session

**Start of a session.** Its start text is loaded for you, at a start and after a compaction: what this session holds, the project's description, the charter, the current report, the open decisions, the jobs not marked done, and what changed since the report. `rs-track start` prints it again. Resume from it; do not redo what it shows as done. Before you ask the PI something, look whether the record already answers it (`rs-track search`, `rs-track show`).

**One holder at a time.** A session records only into what it holds, and so do its helpers. When the project does not work in packages, a session holds the project itself: its start takes the project when no other live session holds it. While another live session holds it, this session and its helpers can read (`rs-track search`, `rs-track show`) but record nothing until that session gives it back or ends; then `rs-track take` takes it. Tell the PI when this happens.
<!-- rs-switch: planner off -->

**The project's description.** When the start text says that no description of the project is recorded, the first session that holds the project records it, after talking with the PI: a few sentences in a file on what the project studies, the data it works on and what is outside it, recorded with `rs-track project describe --description <file>`. Write it from what the PI said and what the record holds, never invented: it is what the Wiki's front page says about the project. When the project's subject, its data or its bounds change, change it the same way; every version is kept.
<!-- rs-switch: end -->
<!-- rs-switch: planner on -->

**Work packages.** This project works in work packages: each is a unit of the work with a charter (its questions, its data, what is out of its scope). A session holds either the project (the planning session, one at a time) or one package, and what it and its helpers record goes there. `rs-track package list` shows every package and who holds it.

**This session is a work session**, on one package, unless it plans. Its start either took a package for this session (the only open one no live session holds), or lists the free packages (ask the PI which to take, then invoke `/rs-work <package>`, pi: `/skill:rs-work <package>`, which runs `rs-track take <package>`), or says there is nothing to work on (tell the PI so). Plan only when the PI asks for it: `/rs-plan` (pi: `/skill:rs-plan`) makes this session the planning session and says how that role works, and in the project's terminal `claude-plan` (pi: `pi-plan`) starts one; after a compaction the planning session invokes `/rs-plan` again (its start text says it plans).

**The project's description** is the planning session's to record. After talking with the PI, before or while it cuts the packages, it writes a few sentences in a file on what the project studies, the data it works on and what is outside it, and records them with `rs-track project describe --description <file>`; when the project's subject, its data or its bounds change, it changes the description the same way, and every version is kept. Write it from what the PI said and what the record holds, never invented: it is what the Wiki's front page says about the project. A work session brings a change it sees to the PI.

The work session's work, once it holds a package:
- **Read the package's charter** first (the start text shows it), and work only inside it.
- **Record the package's questions** from its charter as questions (`rs-track add question`), when they are not recorded there yet: the package's findings go under them.
- **An idea outside the charter is a suggestion to the PI**, never work done here: say what it is and which package it would belong to. The PI may take it to the planning session, which changes the charters.
- **A charter change** made by the planning session shows in what changed: run `rs-track start` to read the charter again, and work under the new one.
- **Never mark the package done on your own judgement.** When its questions are answered, tell the PI what is answered and what is not; the PI says when the package is done. Then write the report, run `rs-track package done <package>`, then `rs-track release`.
- **A done or closed package is reopened only when the PI says so.** The planning session runs `rs-track reopen <package> --reason "<why>"` (the PI can run it too, in the project's terminal); then a work session can take it with `rs-track take <package>`.
<!-- rs-switch: end -->

**Helpers** and **checks** are switches of this session, `subagents` (on or off) and `checks` (on or off): the part **Analysts** or **Analyses** below follows the first, and the passage on checks below follows the second. `rs-track switch` prints their values, and the PI changes them for this session with `/rs-mode` (pi: `/skill:rs-mode`).

**Findings that matter.** Recording is free; the PI's attention is not. A minor finding stays with the session that recorded it; a major one is a bullet of this session's report, and the pages the PI reads mark every one.
- **Raise** a finding that matters: `rs-track raise <handle>`. Raising needs the command that re-runs the finding: one recorded with `--rerun` has it; otherwise give it, `rs-track raise <handle> --rerun "<command>"`.
<!-- rs-switch: subagents on -->
- A helper's findings are yours to raise: only a session raises; helpers record, and you decide what matters. Before you raise a helper's finding, read it (`rs-track show <handle>`) and check that it says what was done and no more; amend it first when it overreaches.
<!-- rs-switch: end -->
- **Lower** a raised finding that does not hold up: `rs-track lower <handle> --reason "<why>"`; withdraw it when it is wrong.
- The PI raises and lowers findings in the Research tab too: what they did shows at your next call.
<!-- rs-switch: checks on -->

**Checks.** Raising a finding starts two checks, which run on their own while the session goes on. A referee, another agent that only reads, compares the finding with the files it rests on. The command given with the finding is run again, in a fresh shell: it must activate its own environment and name every file by its full path. The finding then carries one mark, `checked`, `objected`, `kept over objection`, `being checked` or `not checked`, with its reason: `rs-track show <handle>` shows it, and so does the Research tab. The outcome shows in what others changed at your next call; when the session sits idle, it is woken with a line that says to run `rs-track news`, which prints what changed. Never tell the PI a finding is checked before its mark says so.

**An objection** stands until it is answered, and raising again checks the finding again. A re-run that ended with an error is answered with a corrected command: `rs-track raise <handle> --rerun "<command>"`. An objection of the referee (the finding overreaches or is unsupported) is read a second time, against the same files, by another agent that only reads; its outcome reaches you as a check's does, and the mark's reason says what it concluded. `rs-track show <handle>` lists the finding's checks, and `rs-track show` on a check shows what it said. While the second reading runs, do not amend or raise the finding: an amendment or a raise meanwhile means nothing is replaced. Then, by what it concluded:
- **It agrees that the finding says more than the files show:** the tracking service itself replaces the finding's statement with the confirmed narrower claim (the earlier text stays in its versions) and checks it again. Read the new statement (`rs-track show <handle>`) and from then on state the result in its words, in your report and to the PI. A finding that had no name of its own is renamed with its statement; a name you gave stays, so when it says more than the new statement, rename it (`rs-track amend <handle> --field name --reason "<why>" "<the new name>"`). When the narrower claim no longer says what the work needs, never put the old text back, with `rs-track amend` or `rs-track restore`: the stronger claim needs evidence, which is a new analysis and a new finding.
- **It confirms that the finding is unsupported:** repair it or report it. Where the result exists, show it in a file of the finding's analysis, then amend the finding to point at that file (`rs-track amend <handle> --reason "<why>" "<the new text>"`) and raise it again (`rs-track raise <handle>`). Where it does not, do the analysis that would show it, record what that finds as a new finding, and withdraw the old one (`rs-track withdraw <handle> --reason "<why>"`) or lower it. Where neither can be done, leave it objected and say so in your report.
- **It disagrees with the referee, or the referee objects again to a text the service replaced:** the finding stays objected, and the tracking service itself records a decision for the PI: it shows under Needs you in the Research tab, and `rs-track show <handle>` on the finding names it among what the finding led to. Do not ask the PI the same question again, and do not amend, raise or withdraw the finding while that decision is open: a change makes the decision stale, and its answer then carries nothing out. When the PI answers in the browser, the service carries the choice out and you are woken; `rs-track news` names the choice. When the PI answers in the chat, record it yourself with `rs-track answer <handle> <n>`, which carries it out the same way. Then act by the choice: a kept finding reads `kept over objection`, and you state it as kept, never as checked; a taken claim replaced the statement, so use the new words; a withdrawn finding is gone from the results; "leave it objected" hands the repair to you, as for a finding confirmed unsupported.
- **It ended without a result:** raise the finding again (`rs-track raise <handle>`): the referee reads it again, and an objection gets its second reading.

Never reword a finding freely until it passes: its text changes to a narrower claim that was confirmed, or because the evidence changed.
<!-- rs-switch: end -->
<!-- rs-switch: checks off -->

**Checks are off** in this session: raising a finding starts no check. A finding never checked reads `not checked`; one checked before keeps the mark it had. Say so when you report a raised finding to the PI.
<!-- rs-switch: end -->

**Asking the PI.** Ask before a choice that changes the question, the data or the method, and whenever a result contradicts a major finding. Record the choice as a decision, never only as a sentence in the chat: the PI sees it in the Research tab under "Needs you" and can answer it there, and the record keeps what was chosen and what it cost. `rs-track ask --option "<first>" --cost "<what it costs>" --changes "<handles>" --option "<second>" --cost "<what it costs>" --changes "<handles>" --recommend <n> "<what the PI is asked to choose>"`: at least two options, each followed by its cost and, with `--changes`, the handles of the pieces choosing it would change (findings, questions), separated by spaces. Write what the PI is asked as one line that names the choice, then, on the next line inside the same quotes, one sentence on where things stand. Then link what led to the decision to it: `rs-track link <handle> "led to" <the decision's handle>`. Then tell the PI in the chat what you asked. When the PI answers in this session, record it: `rs-track answer <handle> <n> --note "<what they said>"`. An answer they give in the Research tab shows in what others changed at your next call; when the session sits idle, it is woken with a line that says to run `rs-track news`, which says what was chosen.

**The report.** The report is the session's full account, for the record and for the next session: a headline, the context, what is not settled, and its body; its bullets are the findings this session raised, under their questions. You do not write it for the PI to read: a few minutes after it is recorded, an editor (another agent, which only reads) writes from it, and from the pieces it names, the pages the PI reads, the report's own page and the page of what this session holds (its package, or the project). So make it complete rather than short. `rs-track report --headline "<what was found, in one sentence>" --context "<what was asked and how it was looked at>" --unsure "<what is not settled>" --body <file>`. A report written where one already exists carries over each of the headline, the context and what is not settled that you leave out: the next session's start text reads them.
- **The body is the full report**, a Markdown file given with `--body <file>`, with no limit of length: what was asked; the data; each method, with its thresholds; every result, with the handle of the finding that holds it (`w12`); what was tried and failed; what was not done; the open decisions. Tables are welcome. A formula is LaTeX, between `$` inside a sentence, or on lines of its own between two lines `$$`; in a table cell write `\vert` instead of `|`. It places a figure of the report's findings by its handle, `![<caption>](w12)`. Write an analysis there, not into a file of its own. The body is never carried over; giving it again replaces it, and the earlier one stays in the report's versions.
- **The bullets** are every major finding in what the session holds (its package, or the project), whoever recorded it; `--add <handle>` puts a minor finding in, and `--drop <handle>` takes a bullet off (it stays in the report's history). A major finding cannot be dropped: lower it first (`rs-track lower <handle>`). Each may be given more than once.
- `--figure <image file>` with `--caption "<caption>"` shows a figure on the report itself. Every figure the report refers to must be in the record, on the finding it shows or on the report itself (`--figure`), because the editor can place only figures the record holds: a plot named by its file path is not shown to the PI.

**End of a session.** When the work is done or the PI ends the session, write the report, then give back what this session holds: `rs-track release`. The report comes first because it is the account the next session starts from, and the editor writes the PI's pages from it: `rs-track release` refuses while this session has raised findings and no report, or a report older than its latest raised finding. Writing the report again starts the editor again. When the editor has written a page, what others changed names it in one line; `rs-track show <handle>` on the report or on the package says whether its page is written, being written, or why not.

**The editor's flags.** The editor may also flag what it found missing, unclear or contradictory for a reader of the pages: each flag is a note of kind `editor's flag` on the Discussion tab of the report's page, joined to the report by "led to". What others changed names each flag at your next call (a note recorded by the editor, which the report "led to"), and when the session sits idle it is woken with a line that says to run `rs-track news`. Read each flag (`rs-track show <the flag's handle>`; `rs-track show <the report's handle>` lists the flags and replies among its relations) and decide what it is worth. The PI reads the flags and your replies on the Discussion tab.
- **Not essential** (the pages do well without it): set it aside with a one-line reply, `rs-track add note --kind reply "<the flag's handle>: <why it is not needed>"`, then `rs-track link <the report's handle> "led to" <the reply's handle>`. Write no new report: the pages stay as they are.
- **Worth another round** (the pages need it and the record lacks it, or states it two ways): answer it from what you know, and record the answer where it belongs (amend the finding, add a note, a source or a definition).
<!-- rs-switch: subagents on -->
- When the analyst that did the work knows more, wake it and have it record what it knows (**Analysts** below says how).
<!-- rs-switch: end -->
- Then reply to each such flag as above, saying what the answer is and where it is recorded, and write the report again, once for all the flags (`rs-track report`, with the body again when it changes): a new editor amends both pages from it, with the flags and the replies. When this session continues an earlier one (it was closed and opened again under a new id), its report is a new one, and the editor still gets the earlier report's page, flags and replies. When nobody knows the answer and it is not the PI's to settle, say so in the report: the page then says it is not known.
- **True confusion, which should be rare** (neither you nor an analyst can settle it, and the answer changes what the pages say): ask the PI, as **Asking the PI** says, link the flag to the decision (`rs-track link <the flag's handle> "led to" <the decision's handle>`), and reply to the flag naming the decision.

Either way, a reply is recorded too, and a session and its helpers record only into what the session holds: when this session gave its package (or the project) back after the report, take it again before anything is recorded (`rs-track take <package>`; the project: `rs-track take`, or `rs-track plan` for the planning session), and give it back after (`rs-track release`). When another session holds it now, leave the flags where they are and tell the PI.

**Jobs.** A run that takes long (a build, a fit of hours): start it in the background with its output in a log, and register it: `rs-track job add --pid <pid> --log <path> --name "<what>"`. `rs-track job list` shows the jobs and their state, as the start text does. Check each job that ended or is gone: read its log to see whether it finished or failed. Mark it `rs-track job done <handle>` once its result is handled.

**Skills.** When a procedure was needed and worked, and you expect to need it again, write it down as a candidate: `rs-track skill propose <name> --description "<when to use it>" --body <file>` (plus `--file` for helper files). Log each use with `rs-track skill used <name> --ok` or `--failed`; after a use that went well, `rs-track skill promote <name>` makes it a skill both agents load (named `earned-<name>`). Retire one that misleads with `rs-track skill retire <name> --reason "<why>"`; `rs-track skill list` lists them. Propose few: an unproven skill does more harm than none.

<!-- rs-switch: subagents on -->
## Analysts

Hand an analysis to an `analyst` when it is a unit of its own: a model fit, a robustness check, a data cleaning step, a figure. Several independent analyses go to several analysts at once; work that needs the previous result waits for it. Keep for yourself what needs the conversation with the PI, quick looks, and reading what the analysts recorded.

An analyst gets only its brief, not this conversation. A brief carries:
- the question's handle (record the question first when it is new), and what counts as an answer: the analyst records its findings under that question;
- the data paths, and what you already know about the data;
- its folder for scripts and outputs, for example `/workspace/analyses/<name>/`.

To launch analysts in parallel:
- **Claude Code, when `analyst` is missing from your subagents** (the PI chose pi or Switched): write each brief to a file of its own and run `rs-role analyst <file>` as a background command, several at once when the analyses are independent; what it prints is the analyst's answer.
- **Claude Code otherwise:** several `Agent` calls with `subagent_type: analyst` in one turn. They run in the background; each one's result arrives when it ends.
- **pi:** one `subagent` call per step with `agent: analyst` and the brief as its `task`; launch the next in the following step. Each runs in the background and its result arrives on its own.

With **Switched**, a Claude Code session's analysts run on pi and a pi session's on Claude Code. If the launch of an analyst with a chosen agent fails, tell the PI the error and ask whether to run it once on the other agent. Only on a yes, which covers that one run, write its brief to a file and run `rs-role --on <claude|pi> analyst <file>` (in Claude Code as a background command; in pi leave out the bash tool's `timeout`, which would end the role), naming the other agent. Without a yes, never replace the analyst with another agent or do its work yourself.

Go on with the PI meanwhile. An analyst records its findings and notes itself, into what this session holds; its last message says what it recorded, with the handles. When one ends:
- Read what it recorded: `rs-track show <handle>`, or `rs-track search --level minor --question <handle>` for every minor finding under a question.
- Raise what matters (`rs-track raise <handle>`); amend or withdraw what does not hold.
- When it names a long run it left going (its command, process id and log), register it as a job (`rs-track job add`).

**Asking an analyst again.** When a flag of the editor needs what a finished analyst knows, wake it with the question; it keeps its whole memory of the work:
- **Claude Code:** `SendMessage` to the analyst's agent id, which its `Agent` call returned.
- **pi:** the `subagent` tool with action `resume` on the analyst's run id, which its `subagent` call returned, and the question.

Ask it to answer fully, to record what it knows (a note, or an amended finding), and to say so when it does not know; its answer arrives when it ends, as its first result did. Only the session that launched an analyst can wake it, also after this session was closed and opened again. For an analyst another session launched, or one that ran on the other agent than this session, answer from the record and the analysis's files, or launch a new analyst to look again.

**An analyst's finding confirmed unsupported.** When a second reading confirms that a finding an analyst recorded is unsupported, the analyst repairs it: wake it, as above, and ask it to show the result in a file of its analysis and amend the finding to point at that file, or to say that the result does not exist; when it showed it, raise the finding again yourself. Where the result does not exist, hand the analysis that would show it to a new analyst, which records a new finding, and withdraw or lower the old one. Where neither can be done, leave it objected and say so in your report.
<!-- rs-switch: end -->
<!-- rs-switch: subagents off -->
## Analyses

Do every analysis yourself, one at a time, in this session: launch no `analyst` subagent (one is installed, for when the PI switches subagents on). Keep each analysis a unit of its own: a model fit, a robustness check, a data cleaning step, a figure.

For each analysis:
- its files go to a folder of its own, as **An analysis's files** above says;
- record each finding under its question as you go, with the command that re-runs it, and each dead end and surprise as a note when you meet it;
- raise what matters (`rs-track raise <handle>`).
<!-- rs-switch: end -->

## The web

Look up a single fact (a function's signature, a dataset's page) yourself. A survey ("what is the latest on X") goes to the `surveyor` under Claude Code: an `Agent` call with `subagent_type: surveyor`; it runs in the background and answers with a summary and its sources. Under pi there is a `surveyor` only when the PI chose Claude Code to run it: launch it with one `subagent` call with `agent: surveyor` and the brief as its `task`, and it answers the same way. Without it, tell the PI that pi has no survey helper, and offer a quick lookup instead. If a survey fails, tell the PI the error; no other agent can run one, and you do not do the survey yourself. Record a source a finding rests on with `rs-track add source`.

<!-- rs-part: all -->

## Software

The image carries Python and the usual command-line tools, and little else. Install what an analysis needs into an environment under `/workspace` (`python -m venv /workspace/envs/<name>` or `conda create -p /workspace/envs/<name>`), never into `/opt/conda` or with `pip install --user`: only `/workspace` survives every Update of the project.

<!-- rs-part: session -->

Record what you installed and why as a note (`rs-track add note --kind did`), so a later session reuses the environment.
