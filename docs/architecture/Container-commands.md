---
title: Container commands
parent: Dev lane
grand_parent: Architecture
nav_order: 2
---
# Container commands

RS puts a small set of commands into its containers. Each one is aimed at a particular user: the dev agent, the maintainer collecting work, or the operator on the host. A container's search path holds only the commands meant for whoever works in that kind of container. RS's own helpers are kept in a private folder (`/usr/local/lib/rs`), and nobody runs them by name.

Most of these tasks can also be done from the webui. The Fetch tab copies ready-made `rs-fetch` and `rs-sync` commands, and the Repos tab builds images and copies the `rs-publish` command. The commands are what an agent uses, and what a person types in a terminal.

```mermaid
flowchart TD
  subgraph dev["Dev project or dev box"]
    agent["Agent"] --> wt["rs-wt<br/>worktrees"]
    agent --> land["rs-land<br/>land a PR"]
    agent --> manifest["rs-manifest<br/>landing record"]
    agent --> board["rs-board<br/>two boards"]
    agent --> docs["rs-docs<br/>docs site"]
    agent --> mode["/rs-mode<br/>working mode"]
    agent --> test["/rs-test<br/>test policy"]
    agent --> style["/rs-style<br/>writing style"]
    agent --> skills["/ootl, /paper-check, /clean-prompt<br/>skill collection"]
  end
  subgraph fetch["Project or box created with rs-fetch"]
    person["Maintainer"] --> rsfetch["rs-fetch<br/>collect work"]
    person --> rssync["rs-sync<br/>issues and PRs to GitHub"]
    person --> rspub["rs-publish<br/>image to a registry"]
  end
  subgraph host["Host terminal or Repos tab"]
    op["Operator"] --> img["research dev image<br/>build, show, discard"]
  end
  land --> gitea["Agent's fork on Gitea"]
  manifest --> gitea
  wt --> gitea
  board --> gitea
  rsfetch -->|"read-only"| gitea
  rssync -->|"read-only"| gitea
  rssync --> gh["GitHub"]
  img --> shelf["Image shelf on Gitea"]
  rspub -->|"read-only"| shelf
  rspub --> registry["Public registry"]
```

## Where each command is

| Command | Who runs it | Available in |
|---|---|---|
| `rs-wt` | Dev agent | Dev projects, dev boxes |
| `rs-land` | Dev agent | Dev projects, dev boxes |
| `rs-manifest` | Dev agent | Dev projects, dev boxes |
| `rs-board` | Dev agent | Dev projects, dev boxes |
| `rs-docs` | Dev agent | Dev projects, dev boxes (`build` needs a dev project) |
| `rs-issue-github` | Maintainer | Dev projects, dev boxes |
| `/rs-mode` | Dev agent's session (pi: `/skill:rs-mode`) | Docker sandbox projects and their boxes |
| `/rs-test` | Dev agent's session (pi: `/skill:rs-test`) | Same as `/rs-mode` |
| `/rs-style` | The agent's session (pi: `/skill:rs-style`) | Every project with its own inner Docker and its boxes, whatever the workflow |
| `/ootl` | The agent's session (pi: `/skill:ootl`) | Every project with its own inner Docker that has the skill on |
| `/paper-check` | The agent's session (pi: `/skill:paper-check`) | The same, while the project's agent is connected to Aldine; and zotero boxes |
| `/clean-prompt` | The agent's session (pi: `/skill:clean-prompt`) | Every project with its own inner Docker that has the skill on |
| `/ok` | The agent's session (pi: `/skill:ok`) | Projects with an OpenKnowledge box that has Share files on: the project's agent and every other box with Share files on |
| `/ok-ingest` | The box agent's session (pi: `/skill:ok-ingest`) | OpenKnowledge boxes with Share files on |
| `rs-role` | A Claude Code session, or pi's subagent launch | Projects where a helper role has a chosen agent: the Doer or the Checker of a dev project, the Analyst or the Surveyor of a researcher or lab project |
| `rs-fetch` | Maintainer | Projects and boxes created with the rs-fetch option |
| `rs-sync` | Maintainer | Same as rs-fetch |
| `rs-publish` | Maintainer | Same as rs-fetch |
| `research dev image` | Operator | Host terminal; the Services page's Repos tab does the same |
| `rs-web-restart` | Anyone in the box | Boxes with a web app (OpenKnowledge) |

The rs-fetch option is a checkbox in the New Project window (any workflow except dev) and in the box window (any box except a dev box). It needs the shared Gitea to be enabled. A dev box cannot fetch, because it works only on its own fork.

## For the dev agent

These commands follow the work cycle on the [Dev lane](Dev-lane.md) page. The agent's instructions tell it when to run each one, so a maintainer rarely types them. They are listed here so the maintainer can read the agent's session.

### rs-wt — one worktree per piece of work

| Command | Effect |
|---|---|
| `rs-wt new <name>` | Creates the branch `agent/<name>` from the fork's base branch, with a worktree at `/workspace/wt/<name>` |
| `rs-wt new <name> --base origin/<branch>` | The same, branching from another branch |
| `rs-wt list` | Every worktree (branch, last commit, uncommitted changes) and the branches whose worktree was removed |
| `rs-wt done <name>` | Removes the worktree; the branch is always kept |
| `rs-wt reopen <name>` | Puts a worktree back on an existing `agent/<name>` branch |

The main clone stays on the base branch. rs-wt refuses to start new work while the main clone is on any other branch. Several sessions can work on one repository in the same container without touching each other's files.

### rs-land — land an approved pull request

`rs-land <pr>` lands a pull request on the agent's own fork. It tags the work as `<pr>-<name>`, which is the record of what landed. Then it merges fast-forward only and deletes the branch. The agent runs it only after the maintainer approves the pull request in the session.

rs-land refuses instead of fixing things. A typical case is a base branch that has moved since the branch was made: the agent rebases, force-pushes the branch, and runs rs-land again.

### rs-manifest — the landing record

After a landing the agent moves the plans and tests the pull request shipped into the project memory's shipped-plans folder, `/workspace/PLAN/DONE/`. Then it runs rs-manifest, which adds one row to that folder's record, `MANIFEST.md`. The row holds the pull request's number, landing date and commit subjects, read from Gitea, the files moved in, and a short summary the agent writes of what the pull request was about and why.

| Command | Effect |
|---|---|
| `rs-manifest add <pr> <name> …` | Checks that the pull request landed and the named files are in the folder, then appends the row. The summary comes on standard input and is required for a pull request's first row |
| `rs-manifest add <pr>` | With nothing on standard input, once the row exists: writes nothing, and posts the comment below if it is missing |
| `rs-manifest check` | Lists every landed pull request and every file in the folder that no row names |

After a pull request's first row, rs-manifest posts the summary as a comment on the pull request, under the line "What this pull request was about, and why". The comment can reach GitHub, so the command refuses a summary that names the plans folder or one of the files given. A further row for the same pull request names more files and takes no summary.

### rs-board — the two boards

The maintainer orders work on two Gitea boards, each with the columns Now, Next, Decide and Backlog. The agent moves cards only through rs-board.

| Board | One card per | What it holds |
|---|---|---|
| **Improvements** | Line of work | An issue labelled `line`: one sentence for the goal, then a checklist of issues and steps. A box is ticked when its issue closes |
| **Bugs** | Bug | Each open issue labelled `severity:high` or `severity:medium`, also when a line lists it |

Low and cosmetic bugs, and improvements that belong to no line, stay in the issue list. Pull requests never have a card.

At the start of a session the agent runs `reconcile`, which brings the boards level with the issues. Then it takes work with `next`, and tells the board what it does as it goes. A command names the issue being worked on; its own card and the card of its line both move.

| Command | Effect |
|---|---|
| `rs-board reconcile` | Creates missing boards and labels, adds and removes cards, ticks and unticks boxes. Puts on top of Next a Now card whose branch is gone (in Decide while a blocking question is open), and a Decide card whose question is answered. Reports what a person has to settle |
| `rs-board next [--board improvements\|bugs]` | What to plan next: a card in Now that nobody works on, otherwise the top of Next. For a line, also the first step that can start |
| `rs-board start N --branch agent/<name>` | Moves the cards to Now and comments the branch on the issue |
| `rs-board ask N` | Marks the issue as waiting for an answer and moves the cards to Decide. A line with a running branch stays in Now |
| `rs-board answered N` / `stop N --reason …` | Moves the cards to Now while a branch is still running, to Decide while a blocking question is open, otherwise to the top of Next |
| `rs-board done N --pr M` | Closes the issue, naming the PR, removes the bug's card and ticks the box in the line. A line nothing else runs for leaves Now in the same way |
| `rs-board line "<title>" --goal "<sentence>"` | Creates a line, with its card in Backlog |
| `rs-board add <line> N …` / `add <line> --step "<text>"` | Adds issues, or a step without an issue, to a line |
| `rs-board place N --column C [--top]` | Moves a card when the maintainer asks |
| `rs-board --dry-run <verb>` | Prints the writes without making them (the flag goes before the verb) |

A repository that still has one board per `area:*` label is moved over by its first `reconcile`: the bugs keep their column when it was Next, Decide or Backlog, or Now with a branch still running, and the old boards are closed, not deleted.

### rs-docs — a repository's docs site

| Command | Effect |
|---|---|
| `rs-docs init --dry-run` | Reads only. Prints what `init` would write, every file under `docs/` that would be published, template code in the pages, pages with no place in the sidebar, and each reason `init` would refuse |
| `rs-docs init` | In a worktree: writes the site's look, the GitHub workflow and sidebar metadata on the pages in `docs/`. Writes no prose. Refuses and changes nothing when a file is in the way |
| `rs-docs check` | Names page problems from the files alone: no title, no place in the sidebar, a dead link, template code |
| `rs-docs build` | Builds the site with GitHub's own Pages image and checks every link. A dev box has no Docker and is told so |

[Dev lane](Dev-lane.md) says when a repository has a docs site.

### /rs-mode — the working mode

`/rs-mode <mode>` changes how the current session works (plan checks, doers, reviews). The project's setting picks the mode a new session starts in. The modes are listed on the [Dev lane](Dev-lane.md) page.

### rs-role — a role on the chosen agent

`rs-role <role> <brief file>` runs one of RS's helper roles on the agent chosen for it in the project's settings and prints its report. With **Switched**, it uses the agent opposite the launching session and refuses to guess when it cannot identify that session. The roles are `doer` and `checker`, and in a researcher or lab project also `analyst` and `surveyor` (no surveyor while the project blocks its agent's own web). When the role cannot run, it prints the reason and exits with an error; when the chosen agent is at fault and the other one can run the role, a last line tells the session to ask you whether to run it there once. `rs-role --on <claude|pi> <role> <brief file>` runs the role once on the named agent instead; the session uses it only after you said yes to that. pi has no surveyor. You type neither command: the session runs them. How it works is on the [Dev lane](Dev-lane.md) page.

### /rs-test — the test policy

`/rs-test light` or `/rs-test full` changes how much testing RS asks of the current session. The project's setting picks the policy a new session starts on. The two policies are described on the [Dev lane](Dev-lane.md) page.

### /rs-style — the writing style

`/rs-style <style>` changes how the current session writes what the user reads: `none`, `academic`, `direct`, `terse`, `stop-slop` or `humanizer`. The project's setting picks the style a new session starts on. It is not a dev command only: the writing style is a setting of every project with its own inner Docker, whatever the workflow, and of its boxes. The styles are described on the [Working mode, test policy and writing style](../user-guide/working-mode.md) page.

### /ootl — what your last message meant

`/ootl` ("out of the loop") has the agent explain its last message to a reader who has lost the thread: what the work is, what the message said, what its labels mean and what it needs from the user. `/ootl <part>` explains that part. It does no new work. It is a skill of RS's collection, so it is there only where the project has it on: see [The skill collection](Projects.md#the-skill-collection).

### /paper-check — a paper's citations

`/paper-check <paper>` has the agent check the citations of a paper in Aldine and leave a review comment for each problem: see [Checking a paper's citations](Aldine.md#checking-a-papers-citations). It is a skill of RS's collection that needs Aldine.

### /clean-prompt — the project's instruction files

`/clean-prompt` has the agent clean up the project's instruction file; `/clean-prompt <area>` cleans that area's rule file instead. It first copies the instruction file and every rule file to a new dated folder under `/workspace/PLAN/INSTRUCTION_SNAPSHOTS/`. The agent moves, merges and retires its own notes by itself, and keeps what it retires in `/workspace/.claude/history/`; for each of the user's directives it would move or retire, it asks first. It is a skill of RS's collection that only the user can start, on in new `dev` and `dev-local` projects.

## For the maintainer

### rs-issue-github — triage a GitHub issue without letting it act

```bash
rs-issue-github 123                              # analyse issue #123 of the repository this dev repo mirrors
rs-issue-github 123 --prompt "Is this a duplicate of #98?"
rs-issue-github 123 --save triage-123.md         # also write the output to a new file
```

Typed in a dev project's or dev box's terminal tab. It finds the GitHub repository the dev repo is mirrored from and reads the issue and its comments from GitHub without credentials. It cleans the text down to plain text: invisible characters and HTML comments are removed, code blocks, images and links are replaced by a short marker naming only the language or the link's domain. Then a disposable agent reads the codebase (and `/workspace/PLAN`, when it exists) and writes an analysis: a summary, whether the code confirms it, related plans, feasibility, red flags and a next step. `--prompt` replaces that task with your own.

The output is a header the command writes itself (the issue, its author, what the cleaning removed, which agent ran), then the agent's text with every terminal control sequence stripped. Claude Code runs when it is signed in, with the model and effort from its settings; otherwise pi runs with its default model.

What it cannot do:

- The agent cannot write files, run commands or use the network. Claude Code is confined to the codebase and the plans folder; pi's reads are not confined to them.
- Nothing goes back to GitHub or Gitea, and nothing enters any agent session.
- `--save` is written by the command, not the agent, after the agent succeeds, and only into a file that does not exist yet.
- It reads public repositories only. A private repository answers like a missing issue, and the number must be an issue, not a pull request.
- GitHub allows a limited number of requests without credentials per hour; when they are spent, the command says when the limit resets.

### rs-fetch — collect an agent's work

```bash
rs-fetch <repo>                        # list the fork's open pull requests
rs-fetch <repo> --pr 42                # stage PR 42 in the clone in this folder
rs-fetch <repo> --pr 42 --auto-commit  # commit each agent commit
```

rs-fetch stages the work in a local git clone, with the agent's commit message prefilled. It does not commit unless asked to. `--auto-commit` commits each agent commit separately, with your identity and the agent's original dates. `--branch` stages a branch instead of a pull request. `--commit` stages one commit of it at a time. A second argument names the clone, if it is not the current folder.

The Fetch tab's 📋 button copies the exact command for each pull request. The maintainer then pushes to GitHub as usual.

### rs-sync — issues and merged PRs to GitHub

```bash
rs-sync <fork owner>/<repo> <github owner>/<repo>           # dry run
rs-sync <fork owner>/<repo> <github owner>/<repo> --apply   # write
```

rs-sync copies a fork's issues and merged pull requests to the GitHub repository; `--wiki` adds the wiki and `--board` the boards. Without `--apply` it only reports what it would do. Settings live in `/workspace/.rs-sync.env`: a classic GitHub token with `repo` (and `project` for `--board`), and the labels whose open issues stay private. The first full run takes hours. Flags, what is copied, and how to remove it again: [GitHub mirror](GitHub-mirror.md).

### rs-publish — a built image to a registry

```bash
rs-publish <repo>                          # dry run: what would be uploaded
rs-publish <repo> --apply                  # upload under each git tag of the commit, move :latest
rs-publish <repo> --no-latest --apply      # upload, leave :latest where it is
rs-publish <repo> --latest <tag> --apply   # move :latest to a tag already published; no upload
```

rs-publish reads the repository's built image from the shelf on Gitea, with a read-only token RS stages beside it, and uploads it byte for byte over HTTPS, without docker. Each git tag on the image's commit becomes a version tag; a commit without tags is published under its full commit id. A version tag that already holds different content is refused before anything is uploaded, and a re-run skips tags that already hold the same image.

Settings live in `/workspace/.rs-publish.env`: the registry (`ghcr.io/<owner>`), the user and the token (for GitHub a classic token with `write:packages`). An agent working in the same project can read the file, as with rs-sync's.

During an upload, rs-publish shows its progress. In a terminal, one line is redrawn in place with the current layer, the total, the speed and the time left, and it says when a sent layer is waiting for the registry's check. When the output goes to a pipe or a log, it prints one line per uploaded layer as it goes. If whatever reads the output goes away (`| head`, a full disk), the run stops with one error and tags nothing more.

GitHub keeps a newly published package private. rs-publish says so after a publish; making it public is a one-time change in the package's settings on GitHub. The Repos tab's 📋 rs-publish button copies the command for a repository with a built image.

## For the operator on the host

### research dev image — build a repository's image

```bash
python research.py dev image build <repo> [--ref <branch or tag>] [--dockerfile <path>]
python research.py dev image show <repo>
python research.py dev image discard <repo>
```

`build` builds the image from what GitHub has now. It runs in a throwaway project with no agent and no credentials. The new image replaces the repository's previous one on the shelf. The Repos tab on the Services page does the same, with a log and a Cancel button. Details: [Dev lane](Dev-lane.md), "Built images".

## Design decisions

**Only typed commands are on the search path.** RS's helpers live in `/usr/local/lib/rs`, so the search path shows only what a person or an agent is meant to type. A container from before this layout refuses helper actions until its project's Update.

**Each command goes only where its user works.** Dev tools are linked into dev containers, fetch tools into containers created with rs-fetch, and `rs-web-restart` into boxes with a web app. A dev box cannot fetch, because its token reaches only its own fork.

**Board moves go through one tool.** Every session makes the same moves the same way. A card that comes back from Now or Decide goes on top of Next; apart from that, no command changes the maintainer's order unless the maintainer asks. `--dry-run` shows the writes first.

**Improvements are ordered by line, not by area of the code.** The maintainer thinks in lines of work, each with a goal, and a board per area with every issue on it was not looked at. A line can hold a single improvement, but it needs an agenda. The maintainer names the lines; the agent proposes them.

**A bug's severity alone decides whether it has a card.** High and medium bugs need the maintainer's attention whether or not they fit a line, so they keep a card of their own. Every bug carries exactly one severity label.

**The landing record is written by a command, append-only.** rs-manifest only ever adds to the end of the record, in its own section, so it cannot empty the file or change an earlier row. It refuses a record it does not recognise: a missing or empty record in a folder that already holds shipped files, or a line below its section that it did not write.

**Tools refuse rather than repair.** rs-land and rs-board stop with an error naming the cause instead of rebasing, merging or guessing. The agent fixes the cause and runs the command again.

**Anything that writes outside RS runs by hand, as a dry run first.** rs-sync and rs-publish use the maintainer's own token and write nothing without `--apply`. RS holds no GitHub write credential, and nothing runs on a schedule.

**A tool's settings live in `/workspace`.** Inside a container only `/workspace` survives a recreate, so `.rs-sync.env` and `.rs-publish.env` only have to be written once.

**RS builds, the fetch container publishes.** RS has docker but no registry credential. The fetch container has the credential but no docker and no control over RS. The image waits on the shelf between the two.
