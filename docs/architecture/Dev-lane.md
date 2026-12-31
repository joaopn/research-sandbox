---
title: Dev lane
parent: Architecture
nav_order: 5
has_children: true
has_toc: false
---
# Dev lane

The dev lane lets an agent work on a GitHub repository without holding any GitHub credentials. RS keeps a private copy of the repository in a shared Gitea. Each agent works on its own fork of that copy. The maintainer reviews the agent's work and carries it to GitHub.

## Parts

The **shared Gitea** is one Gitea server for the whole machine. It is switched on once, from the bar at the top of the Gitea tab on the Services page, and the maintainer reads it in that same tab; the bar also upgrades it and sets its admin password. The [backup of the services](Browser-and-broker.md#backup-of-the-services) covers it. When its container and data were deleted, the bar offers to [remove the keys that are left](../user-guide/browser-ui.md#when-giteas-data-is-gone) before a new one can be enabled.

Its data is in a Docker volume, or in a folder that `RS_GITEA_DATA` in `.env` names; choose it before you switch Gitea on. An upgrade runs the new version on a copy and keeps the previous data beside it: Discard deletes the previous data, going back deletes the copy. Changing the setting later moves nothing: a backup and a restore move the data ([The services' data in a folder](../user-guide/on-disk.md#the-services-data-in-a-folder)).

The **mirror** is a private, read-only copy of the GitHub repository, refreshed every 10 minutes and on demand. It carries code only: no issues, no pull requests, no wiki. A private GitHub repository needs a GitHub token when it is added; Gitea keeps that token with the mirror, and RS stores none.

A mirror is named after the repository alone, without its GitHub owner. Adding a repository whose name another owner's mirror already holds is refused with an error naming both; the existing mirror has to be removed on the Services page first.

A repository whose first copy does not finish within two minutes, typically a much-forked one (a mirror also downloads every pull request ever opened on it), cannot be added: the add fails with the reason and leaves nothing in Gitea.

A **fork** is one agent's working copy of the mirror. Every agent gets its own Gitea account and its own private fork: a dev project's agent is `agent-<project>`, and each dev box is `agent-<project>.<box>`. The fork holds the agent's branches and pull requests, plus its issues, board and wiki.

The account's **key** is what the agent pushes with. RS keeps it on the host among the project's own keys, not with Gitea's records, and puts a copy into the project. Removing a box deletes its key; destroying a project deletes them all.

A container works exactly one repository. A dev project's agent and its dev boxes each have their own fork, even when they work the same repository.

## The work cycle

```mermaid
sequenceDiagram
  participant GH as GitHub
  participant M as Mirror
  participant F as Agent's fork
  participant A as Agent
  participant P as Maintainer
  GH->>M: pull mirror
  M->>F: base sync (rebase onto the mirror)
  A->>F: branch, commits, pull request
  P->>A: approves in the session
  A->>F: rs-land: fast-forward onto dev, tag
  P->>F: rs-fetch into own clone
  P->>GH: push
```

The agent works on `agent/…` branches in separate worktrees and opens a pull request against its fork's `dev`. After the maintainer approves in the agent's session, the agent lands it with `rs-land`: a fast-forward merge, a `<pr>-<name>` tag as the record of what landed, and the branch deleted.

The maintainer collects landed work with `rs-fetch` in their own clone. The work arrives staged, with the agent's commit message prefilled and no agent authorship; with `--auto-commit` each agent commit becomes one commit. The maintainer then pushes to GitHub as usual.

The agent's next base sync rebases its fork's `dev` onto the mirror. Collected commits come back from GitHub under new ids, so the agent's own copies drop out. The base stays a straight line on top of the mirror, with no merge commits.

## Who can read what

| Account | Mirror | Its own fork | Other agents' forks |
|---|---|---|---|
| An agent | read | read and write | none |
| A fetch consumer (any project or box created with "rs-fetch") | none | — | read (code; issues, boards and wiki through the issue-reading token rs-sync uses) |
| The maintainer (`sandbox-admin`) | owner | admin | admin |

## Local projects

A **`dev-local`** project is a dev project whose repository exists only on the shared Gitea. RS makes the repository when the project is created: private, named after the project, owned by the project's agent account, with one first commit on `main`. There is no GitHub repository, no mirror and no fork, so the clone has one remote.

The agent works in it as it would in a fork: worktrees, pull requests against `main`, landing with `rs-land` after the maintainer approves in the session, issues, boards and wiki. Its instructions are the dev text with the passages about GitHub, the mirror and collection replaced or removed.

| | A `dev` project | A `dev-local` project |
|---|---|---|
| Asked at create | GitHub address, branch, optional token | Nothing about a repository |
| Repository | A fork of the mirror | The agent's own |
| Read in | The Gitea tab of the Services page and the project's own `(GIT)` tab | The same two |
| Fetch tab, `rs-fetch` | Yes | No |
| Listed on Services → Repos, Fetch and Security review | Yes | No, so its commits get no security review and it has no built image |

Destroying the project archives the repository: it is kept, read-only. The name stays taken until the agent's account is deleted under Site Administration in the Gitea tab, with the purge option ticked, which deletes the repository too. The Services page offers no Purge there, because it lists only forks of mirrors.

- **Names.** `mnt`, `shared`, `wt`, `boxes` and `PLAN` are refused as the name of a local project: the repository is cloned into the workspace under the project's name, and those folders are already in use there.
- **Dev boxes.** A dev box still takes a GitHub address, in a local project too. It cannot work on a local repository.
- **Moving to GitHub.** This is done by hand: push the repository to GitHub, then create a `dev` project from it.

## Lifecycle

| Action | Where | What happens to the fork |
|---|---|---|
| Create a dev project | New Project window, dev card (GitHub URL); under Agent settings, [what its agent may do](Projects.md#what-a-projects-agent-may-do) | Mirror added if needed; the project's agent gets a fork |
| Create a local dev project | New Project window, dev-local card | No fork: the agent gets [its own repository](#local-projects), archived when the project is destroyed |
| Add a dev box | Box window, dev preset (GitHub URL); a Claude dev box has the same switches for links to the Anthropic account and for auto mode as any Claude box | Mirror added if needed; the box gets its own fork |
| Destroy a project, remove a box | Project or box controls | Fork archived: kept, read-only |
| Remove the repository | Services page | Mirror and every fork deleted; refused while any fork is still live |
| Purge an identity | Services page, archived forks | The Gitea account and its archived fork deleted; the name can be reused |

## Reviews

An optional reviewer reads the diff of a pull request or a commit in a locked-down container with no Gitea access. The [runner](Runner.md) starts that container. The host fetches the diff, builds the prompt and reads the verdict. The verdict is stored on the host and never written to Gitea; the runner keeps nothing of a review. The verdict shows next to the pull request or commit on the Services page's Fetch tab, and on Security review. In that container, Claude Code sends Anthropic no telemetry or error reports; beside the model's requests it only asks Anthropic for the account's policy limits and the organization's settings.

**Security review**, a Services tab that can also have its own sidebar entry, has a card for each live fork with every commit on any of its branches, newest first. Each row shows the commit's id on GitHub and its review. A review started there reads that project's own fork; one started on the Fetch tab reads the repository's active fork, the one its card there shows. Every recorded review, pull requests included, stays under Past reviews after its row or its fork is gone.

Reviews run on one [account](Accounts.md), with a model and an effort or thinking level: one choice for the whole machine, made at the top of Security review. The account decides whether the reviewer is Claude Code or pi. Claude Code is the default. Both get the same criteria and answer in the same form, and each review records the agent and model that gave it.

| | Claude Code | pi |
|---|---|---|
| Model | Picked from RS's list, with an effort | Picked from the account provider's models in pi, with a thinking level |
| Signs in with | The account `claude code (OAUTH)` | The model provider's `pi/<provider> (API)` account or `pi/openai-codex (LOGIN)` |
| Reads the diff | With its file-reading tools | In its message, whole. It has no tools |

The review's container is made as a search agent's is:

| | The review's container |
|---|---|
| Rights | An ordinary user, no capabilities, no way to gain privileges |
| Network | None for a Codex sign-in. Otherwise one of its own. Its only way out is the router, under a locked project's rules; it has no route to Gitea |
| Holds | The prompt and the diff, read-only, and its account's token or key, or a socket for Codex model calls. Never a Gitea token |
| Tools | Claude Code's tools that execute, write or use the network are denied; pi has none |
| At the end | The container, its network and its volume are removed |

Reviews and searches on one account share its queue and its number of runs at once ([the queue](Accounts.md#the-queue-and-the-state-of-an-account)). Any number of reviews can be started; each waits its turn, in the order asked. A review may run for 15 minutes, counted from its start and not from when it was asked. While it waits or runs, it shows under Services → Search → Activity, with its work so far and **Stop**.

Before a review starts, RS checks that the chosen account is there, its agent is downloaded and the runner is on. If something is missing, the review is refused with the reason. The runner is turned on under Services → Runner; search does not have to be switched on.

A review that fails says why. The common reasons:

| Reason | What happened |
|---|---|
| The provider's limit | The account's limit was reached during the review. Reviews that still wait on the account wait for the limit to end |
| A refused credential | The provider did not accept the account's token, key or sign-in |
| Stopped by the operator | Stop was pressed in Activity |
| Cut off | The runner went away: Restart and Turn off end waiting and running reviews |

No review starts while a backup, a restore or an upgrade holds Gitea. In turn, a waiting or running review holds those back when they are asked for in the browser.

A commit gets a new id when the maintainer collects it. RS looks for its copy in the mirror and compares the two: they are the same commit when both touch the same files and each file has the same mode and content before and after. The row then shows GitHub's id and keeps the review made under the old id. A commit without such a copy shows "not on GitHub yet".

```mermaid
flowchart TD
    A[A commit in a fork] --> B{Same id in the mirror?}
    B -->|yes| G[Shows its GitHub id]
    B -->|no| C{A copy there with identical files before and after?}
    C -->|yes| G
    C -->|no| N[Not on GitHub yet]
```

A match that is missed costs a new review; a review is never carried to different content. These cases are missed:

| Case | Result |
|---|---|
| Several commits collected as one squashed commit | None of them matches |
| A file of the commit also changed on GitHub in between | No match |
| A merge commit | Matches by id only |
| Collected since the mirror's last sync (every 10 minutes) | "Not on GitHub yet" until the next sync |

Two projects on one repository share its history. A shared commit shows in the card of each.

## Working modes

A dev project's agent and each dev box agent start in a working mode, chosen at create and changed in the ⚙ window under Agents. Inside a session, `/rs-mode <mode>` (pi: `/skill:rs-mode <mode>`) switches it for that session only; the mode's short code works too (`/rs-mode 2`, `/rs-mode 2b`). The project's own instructions win over any mode. When the two disagree on something in the work at hand, and the project records no ruling on that conflict, the session asks the user; until then it does what does not depend on the answer and holds the rest. Child agents do not carry this rule.

| Mode | Short code | How the agent works | RS subagents |
|---|---|---|---|
| None | 0 | Follows only the project's own instructions | — |
| Direct | 1 | Shows the plan, waits for the user's go, implements and verifies itself | — |
| Doer-checker | 2 | As Direct, plus a checker reviews the plan before any code and the change before it is committed | checker |
| Checker-doer | 2b | Plans with the user; doers implement each unit, the agent reviews each change itself and the whole change before committing | doer |
| Planner-doer-checker | 3 | Plans with the user; doers implement each unit, a checker reviews each one | doer, checker |

Each mode is an entry in one catalog, built from shared rules: build what was asked, plan review, the go, measuring before building, review limits, findings, questions and the report. The webui, the installer, the switch and the checks all read that catalog.

RS's dev instructions leave the timing of commits to the mode. In Doer-checker, Checker-doer and Planner-doer-checker the agent commits, and so pushes, only after the review. In Direct and None it commits as it goes. A child agent doing work commits only when its brief says to.

RS's `doer` and `checker` do not start with the session's instruction files. Each is launched with its own part of RS's instructions, the project's instruction file and the workspace's `CLAUDE.md`, in Claude Code and pi alike. The working mode is never part of it. RS's instruction text marks which sections go to every agent, to agents doing work, or to the session only; an unmarked text goes whole to both roles.

| Reader | Sections of the dev instructions | Size |
|---|---|---|
| Session | All | 41 KB |
| Doer | Git remotes and workflow, worktrees, verification, working style, the shell notes, access notes | 18 KB |
| Checker | Access notes | 1.6 KB |

The go, project memory, the wiki, the Gitea API, delivery and the boards stay with the session. A doer's role text says it works under the go its parent quotes. Other box types' texts are unmarked. This needs Claude Code 2.1.322 or RS's pi rules 0.8.0; with an older agent the roles start as before and the project shows a warning.

### The agent that runs a role

In a dev project with both Claude Code and pi, the doer and the checker each run on the session's own agent by default. The project can instead name one agent for a role or choose **Switched** at create or in the ⚙ panel. Each launch then uses the other agent, even when Claude Code and pi sessions run side by side. A change reaches new sessions without a restart.

```mermaid
flowchart LR
  session["session<br/>(Claude Code or pi)"] -->|"same agent"| own["its own subagent"]
  session -->|"other agent"| cmd["rs-role"] --> other["a subagent of<br/>the chosen agent"]
```

A role on the session's own agent is launched as always. For a role on the other agent, the session runs the command `rs-role` in the project's container with the brief; the command starts the chosen agent, has it launch the role as its subagent, and returns the role's report. In pi the command sits behind the usual subagent launch. In Claude Code the role is missing from the subagents, and the working mode tells the session to run the command in the background. Either way the role gets its usual text, tools and instructions, and the model set for it on that agent's tab. Each launch starts fresh and takes no follow-up message.

When the launch of a role with a chosen agent fails, for example at a usage limit or a refused sign-in, the session tells the user the error and asks whether to run the role once on the other agent. On a yes it runs `rs-role --on <agent>`, which gives the role that agent's own definition of it for this one run. The next launch goes to the chosen agent again.

## Test policy

A second switch, beside the working mode, sets how much testing RS asks of a dev agent. It is chosen at create and changed in the ⚙ window, per project under Agent Settings and per dev box under Agents → Box agents. Inside a session, `/rs-test <policy>` (pi: `/skill:rs-test <policy>`) switches it for that session only.

| Policy | What the agent does | Meant for |
|---|---|---|
| Light (default) | Verifies each change by running it, runs the tests and linters the project already has, adds tests only where the user, the approved plan or its brief asks | A young project |
| Full | Every feature ships its tests, every bug fix a reproduction, and a new or changed test counts only once it was seen failing without the change | A mature project |

The policy is independent of the working mode and holds in every mode, None included. The project's own instructions win over it, as they do over a mode. A doer or checker never reads the policy: when the session works under Full, its brief carries the test rules.

A project's policy change reaches new sessions without a restart. A dev box restarts when its policy changes, and its settings say so before the save.

The switch reaches an existing project at its first Update after the RS update that brought it (see [After updating RS](Browser-and-broker.md)). Until then the project has no `/rs-test`, and a dev box in it is refused Full with a message.

## Built images

The shared Gitea's container registry holds at most one built image per repository, under a private organisation (`rs-images`) that no agent account can read or write. `research dev image show <repo>` reports it and `research dev image discard <repo>` removes it. Removing a repository's mirror removes its image first.

`research dev image build <repo> [--ref <branch or tag>] [--dockerfile <path>]` builds the image. The build runs in a throwaway container with its own Docker, which holds no agent and no credential and is not a project: nothing of it appears in the sidebar, Host → Projects or the project list. The image replaces the repository's previous one. Nothing is loaded into the machine's own docker.

```mermaid
flowchart TD
    A[Refresh the mirror from GitHub] --> B[Ask GitHub for the ref and its git tags]
    B -->|match| C[Start the builder container on its own locked network]
    B -->|differ or unreachable| X[Refused, nothing built]
    C --> D[Put the commit's files in and run docker build]
    D --> E[Store the image on the shelf, drop the old one]
    E --> F[Remove the builder and its network]
    D -->|build fails| F
```

The stored image carries its commit, the git tags on that commit, the branch or tag it was built from and the repository's address as labels. The broker runs the same build as a background job, which is what the webui's build page will call. Several repositories build at once; one repository builds one image at a time. Cancel stops a running build: the job removes its own builder and the image already stored stays. A build and a discard wait while Gitea is upgraded or restored. A builder left behind by a build that died hard is removed by the next build of any repository.

The Services page's Repos tab is the normal way to use this. Its Image column shows each mirrored repository's built image (git tags, commit, build time, size) or "none". Under a built image a third line says what GitHub has now: the commit of the branch the image was built from (the default branch for an image built from a tag), how many commits newer that is, and the highest version tag, for example `GitHub now: main at 3f2a9c1e0b4d · 7 commits newer · latest tag v1.4.2`. GitHub is asked when the tab is drawn; nothing is fetched or refreshed. When GitHub or Gitea cannot be asked, the line says why. Build opens a dialog for an optional branch or tag and Dockerfile path, then a log box with a Cancel button. The log box can be sent to the background: the row then shows "building…" and settles by itself with a notice. Discard removes the stored image. The terminal commands above do the same.

A build started from the terminal is not shown as building on the tab. Publishing the image to a registry is `rs-publish`, typed in a fetch-enabled project or box: see [Container commands](Container-commands.md). When a repository has a built image, its row on the Repos tab and its card on the Fetch tab each have a 📋 rs-publish button that copies the command.

## Docs site

A repository can publish its `docs/` folder as a documentation site for the people who use the software. The site uses just-the-docs and is built by a GitHub workflow that runs GitHub's own Pages build each time `docs/` changes on the default branch. The workflow checks every link before it publishes; a failed run leaves the published site as it was.

The maintainer asks a repository's agent to set the site up. The agent shows what `rs-docs init --dry-run` would write and publish. After the go it opens one pull request with the look, the workflow and sidebar metadata for the pages already in `docs/`. On GitHub the maintainer then sets Settings → Pages → Source to GitHub Actions.

A repository that has `docs/_config.yml` has a docs site. There the agent keeps the site's pages instead of the wiki, through pull requests, and runs `rs-docs check` before pushing. Project memory, plans and ledgers never go on the site. A repository without a site keeps its wiki.

```mermaid
flowchart TD
    A[Agent changes pages in a pull request] --> B[rs-docs check]
    B --> C[Maintainer approves, agent lands]
    C --> D[Maintainer collects and pushes to GitHub]
    D --> E[Workflow builds the site and checks links]
    E -->|green| F[Site published]
    E -->|red| G[Published site unchanged]
```

The commands are on [Container commands](Container-commands.md).

## Design decisions

**One fork per agent.** Agents never share a fork, a token or a history, so parallel agents cannot overwrite each other's branches. The cost is several forks of one repository when several agents work it.

**A local repository is the agent's own, not a fork of a shared copy.** With no GitHub behind it, nothing would ever move a shared copy forward: it would stay at its first commit and serve no reader. The cost is that a second agent cannot work the same local repository, and that the Services pages, which list mirrors and their forks, do not show it.

**The maintainer carries the work to GitHub.** RS holds no GitHub write credentials, and nothing reaches GitHub without the maintainer pushing it. Collection erases agent authorship and neutralises issue references, so a fork's `#12` cannot close the real repository's issue 12. The fork's issues, merged PRs, wiki and boards reach GitHub only through [rs-sync](GitHub-mirror.md), run by hand with the maintainer's own token.

**A review follows a commit to GitHub only on identical files.** The code comes from an untrusted agent, so a review must never land on content the reviewer did not read. Comparing only the changes can be fooled: the same lines added in another place of a file make the same change and can do something else. RS therefore compares every touched file whole, before and after. The cost is a second review whenever a file also changed on GitHub in between, or several commits were squashed into one.

**pi's reviewer has no tools and gets the whole diff in its message.** A diff is untrusted text and can carry instructions. A reviewer that can read files could be talked into copying its own key into the verdict; without tools, pi has nothing to read it with. The cost is that the diff must fit the model's context: a model with a small context fails on a large diff, and the review says that it failed.

**A review uses its own account only.** pi's accounts are one per provider and method, and the model must be one of the account's provider, so no provider is ever sent another one's key. The cost is one account to add for each provider used. The rest is on [Accounts](Accounts.md#design-decisions).

**Reviews run on the runner.** Why they share it with searches, and what that costs, is on [Runner](Runner.md#design-decisions).

**A review never falls back to another account.** When the chosen one cannot review, the review fails with the reason. A silent replacement would hide who gave the verdict, and with pi it decides which company sees the code.

**Rebase, never merge.** Merging the mirror into the fork's `dev` would leave merge commits that break per-commit collection. Rebasing keeps the fork a straight line on the mirror; the agent may rewrite its own fork history, never the mirror.

**Working modes are data built from shared rules.** A mode is a catalog entry listing its rules and subagents; adding one touches no code, and each shared rule is worded to hold in every mode that uses it. Only the host checks a mode against the catalog, so a broken catalog shows an error where a mode is used and never resets a mode a project already has.

**Every mode sizes the work to the request.** Rules about rigour alone made agents build more than was asked: extra layers, commands and tests nobody requested. So every mode but None tells the agent to build what was asked and offer the rest as extras, and a review treats work the approved plan did not show the user as blocking. The cost is that a useful extra waits for the user to take it.

**A mode's short code is a shorthand for the switch only.** It is mostly the number of agents the mode uses, with one optional letter to tell a second mode of the same size apart (`2b`); the catalog gives it per mode, optionally. Settings, the CLI and the webui take the mode's name, so a recorded mode is always a name.

**A box is refused a mode its project cannot give it.** A box installs the working-mode files its project got at its last Update. A box asked for a mode those files lack, or one RS no longer offers, is refused at add or settings change with the reason, instead of starting with no mode. The same holds for a box asked for the Full test policy.

**The test policy is its own switch, and Light is the unset state.** How much testing a project has earned depends on its age, not on who does the work and who reviews it, so the policy is not tied to the working mode. Light records nothing and installs no rule; Full adds one rule file. Projects that existed before the switch are therefore on Light from their next Update, and the maintainer turns Full on for the mature ones.

**A subagent's instructions are handed to it at launch, never fetched by it.** The runtime starts each role with the texts it needs; no role is told in prose to go and read a file, which it could skip. RS's instructions stay one text with marked sections, so the session and its roles cannot drift apart.

**A role on the other agent is a real subagent of that agent.** The role gets the same definition, tools and instructions as when a session of that agent launches it, so a doer or checker behaves the same whoever asked for it. The cost is a small extra session of the chosen agent around each launch.

**Retrying on the other agent needs the user's yes.** When the chosen agent cannot run the role, the launch fails with the reason, and the session asks the user, each time, whether to run that one launch on the other agent. A silent replacement would hide that the review did not come from the agent the user chose. The cost is that work which needs the role waits until the user answers. For the same reason an agent cannot be removed from a project while a role runs on it.

**The choice is a project's, not a box's.** A box carries one agent, so there is nothing to choose there.

**The dev instructions defer to the working mode.** They serve every mode, so they state no timing of their own for steps a mode decides, such as when to commit. Otherwise the two texts would contradict each other in the reviewing modes.

**A conflict between the project's rules and RS's goes to the user.** Precedence still says the project wins, but a conflict that decides something in the work at hand becomes a question, case by case. Places where RS's text leaves a choice to the project, such as which agent to launch, are not conflicts. Child agents are only doers, so the rule stays with the session.

**Nothing secret or personal goes where GitHub can see it.** Every agent, child agents included, keeps secrets and personal details out of issues, PR bodies, commits, code, tests and the wiki, using a table of what to write instead. An issue that cannot be written without one carries `sync-skip`, which keeps it off the GitHub mirror. Issues follow four prose templates: bug, improvement, plan and question.

**An agent's key belongs to its project, not to Gitea.** Gitea makes the key, but only the project uses it, so it is kept with the project's other secrets and is not in the backup of the services. The cost shows after a restore: a project or dev box made after the backup was taken has a key the restored Gitea does not know, and its agent cannot push until it gets a new one: a project by attaching it again on the host, a dev box by removing and adding it ([Restoring](../user-guide/browser-ui.md#restoring)).

**Built images are not backed up.** A backup of the services leaves out Gitea's package store and a restore clears it. That covers every package stored in the shared Gitea, built images included. An image is rebuilt from its commit.

**A build is checked against GitHub, not against the mirror's sync time.** Gitea moves a mirror's last-synced time when a sync fails too. The build therefore asks GitHub for the branch or tag and its git tags, and refuses when they differ from the refreshed copy.

**An image's age is read from GitHub, not from the mirror.** The mirror can lag GitHub, and its last-synced time moves when a sync fails, so a comparison against it could say "up to date" while GitHub has moved on. The Repos tab asks GitHub directly when it draws, bounded like every other inline upstream read. The cost is one GitHub round trip per repository with an image while the broker serves nothing else. The gap is counted on the mirror, so it shows as uncounted until the mirror holds GitHub's newest commit.

**The builder is a backend job, not a project.** Like a review, it is one throwaway container from an image, on a network of its own with locked egress: a build step reaches the web on 80/443 and nothing inside the machine, the shared Gitea included. It is removed with its network however the build ends; RS removes only builders and networks carrying its build label, and refuses a same-named one it did not make.

**Cancel tells the build to stop; the build cleans up after itself.** The broker records the cancel and signals the job, and the job removes its builder the way it does after any failure. The broker never destroys a builder under a running job. A build that is already storing its image finishes.

**Only the build's own messages reach the log the webui reads.** A failure underneath a build (docker creating the builder, Gitea starting) can carry a folder on the machine or a password, so it shows a fixed sentence there and its detail stays in the log only the broker serves.


**The Fetch tab learns which repositories have an image from one listing.** Each Fetch read lists the image shelf once and marks every repository card from it, instead of asking per repository; per-repository reads would queue several registry requests each on the broker on every render. If the listing fails, no card shows the button and the rest of the page is unchanged.

**A docs site replaces the wiki, and RS does not migrate.** In a repository with a site the agent stops keeping the wiki and writes for the software's users. RS ships how a site is added and kept; taking a project off its wiki is work the maintainer gives that project's agent. The cost is that pages change only through reviewed pull requests and appear as a site only after the push to GitHub.

**The site is built by GitHub's own Pages engine, from a workflow.** `rs-docs build` runs the same image locally, so a local build and the published one agree. The cost is Jekyll 3.10 with GitHub's fixed plugin list.
