---
title: Development quick start
parent: Quick Start
grand_parent: User guide
nav_order: 2
---
# Development quick start

One small change to a GitHub repository of yours, from an issue to a commit on GitHub, in a **dev** project: an agent that works on its own private copy of the repository and never gets your access to GitHub. You read its work and carry it to GitHub yourself. A good first change is a line added to the README. [Dev lane](../architecture/Dev-lane.md) explains everything on this page in depth.

```mermaid
flowchart LR
  issue["Issue"] --> work["Work"] --> commit["Commit"] --> review["Review"] --> land["Land"] --> fetch["Fetch and push"]
  review -->|"changes"| work
```

The steps use Claude Code. To use pi instead, tick **pi** when you create the project, then run `pi` where this page says `claude`.

## 1. Turn on Gitea

RS keeps the agent's copy of your repository on Gitea, a small Git server of its own with issues and pull requests. You turn it on once per installation.

1. Click **Services** at the bottom of the sidebar, then the **Gitea** tab.
2. Click **Enable Gitea**, then **Enable**. The first time it downloads Gitea. When it has finished, click **Done**.
3. Click **Set Gitea password**. Type a **New Gitea password** twice, then your master password, and click **Set password**.
4. Sign in to Gitea in the same tab, as `sandbox-admin` with the password you just set.

More: [Parts](../architecture/Dev-lane.md#parts).

## 2. Create the project

1. Click **New Project** at the bottom of the sidebar, then the **dev** card in the **Development** group.
2. Under **GitHub repo (https)**, paste the repository's address, for example `https://github.com/<you>/<repo>`.
3. Under **Branch**, type the branch the agent starts from, for example `main`. It must exist on GitHub.
4. Leave **GitHub PAT (secret)** empty for a public repository. A private one needs a GitHub token that can read it.
5. Type a **Project name**, for example `hello`. Under **Agents**, leave **Claude** ticked.
6. Click **Create**, and **Done** when it has finished.

Click the project's row in the sidebar to open it. Its tabs include **Shell (CLI)**, the terminal; **hello (GIT)**, the agent's copy of the repository, called its **fork**; and a **(FETCH)** tab with the repository's name.

More: [Lifecycle](../architecture/Dev-lane.md#lifecycle).

## 3. Sign in

Open **Shell (CLI)** and start Claude Code:

```
claude
```

Answer its first questions as in the [research quick start](quick-start-research.md#2-sign-in). If it says "Not logged in", type `/login`. Stay at its prompt: this is where you talk to the agent.

## 4. File an issue

1. Open the **hello (GIT)** tab. If Gitea asks, sign in as `sandbox-admin`.
2. Click **Issues**, then **New Issue**. Give it a title, for example "Say in the README what this repository is for", and click **Create Issue**.
3. Gitea does not tell the agent about it. Go back to **Shell (CLI)** and name the issue by its number:

> Work on issue #1.

The issue exists only on the fork; nobody sees it on GitHub.

## 5. Work and commit

The agent reads the issue and the code, answers with a plan, and waits. Say what you want changed, or start it:

> go

It now works on a branch of its own, commits, and opens a **pull request** on the fork. It tells you the pull request's number, which is not the issue's: Gitea numbers issues and pull requests in one sequence.

More: [The work cycle](../architecture/Dev-lane.md#the-work-cycle), [the commands you see the agent run](../architecture/Container-commands.md#for-the-dev-agent).

## 6. Review

In **hello (GIT)**, click **Pull Requests**, then the pull request. **Files Changed** shows every changed line. Tell the agent in the terminal what to change:

> In pull request #2, make the new line shorter.

It commits the change to the same pull request; reload the page to read it. A comment you write on Gitea is not picked up by itself, so tell the agent to read it.

- For a second agent's [security review](../architecture/Dev-lane.md#reviews), click **Review** on the pull request's row in the **(FETCH)** tab; it needs an [account](../architecture/Accounts.md#the-accounts-page) and the [runner](../architecture/Runner.md#on-off-restart-update) turned on.
- For an agent that has its own work checked before you see it, there are [working modes](working-mode.md).

## 7. Land

When you are content, say so:

> Land pull request #2.

The agent adds its commits to your branch on the fork, and Gitea shows the pull request as merged. GitHub has not changed yet.

More: [rs-land](../architecture/Container-commands.md#rs-land--land-an-approved-pull-request).

## 8. Fetch and push to GitHub

The last step is yours, in a second project that holds your own clone of the repository and your access to GitHub. You create it once, after the dev project: it learns which repositories it can fetch from when it starts. After you add another dev project later, stop and start it once.

1. Click **New Project**, then the **sandbox** card in the **Base** group. Type a **Project name**, for example `hello-push`.
2. Under **Agents**, click **Claude** so that it is no longer ticked. You type the commands here yourself, and an agent in this project could read your GitHub token or key.
3. Open **Extensions & MCPs** and click **rs-fetch**.
4. Open **Settings** and tick **Clone a git repo**. Fill in **Repo (https)** and, under **Ref**, the same branch as in step 2.
5. Tick **authentication**. Give a **GitHub PAT (secret)** that can write to the repository, or an SSH key, and your **Git user.name** and **Git user.email**: the commits carry them.
6. Click **Create**, and **Done** when it has finished.

From now on, each time work has landed:

1. Open the project's **Fetch** tab. It has a card for your repository. Click 📋 on the row of your branch: it copies the command that fetches what has landed.
2. Open **Shell (CLI)**, go to your clone, bring it up to date, and paste the command:

   ```
   cd /workspace/<repo>
   git pull
   rs-fetch <repo> --branch main
   ```

3. Look at the change, which is staged and not yet committed, with `git diff --staged`.
4. Commit it with `git commit`. An editor opens with the agent's message: change it if you like, save with Ctrl+O and Enter, and leave with Ctrl+X.
5. Send it to GitHub with `git push`.

The change is on GitHub, under your name. The agent brings its fork level with GitHub before its next piece of work.

The card lists open pull requests only, so one that has landed has no row. To fetch a pull request by its number, before or after it has landed, copy the command at the end of the agent's comment on it. All the work arrives as one change; tick **auto-commit** on the card before you copy to get the agent's commits one by one, already committed, so that only `git push` is left.

More: [rs-fetch](../architecture/Container-commands.md#rs-fetch--collect-an-agents-work), [the Services page](browser-ui.md).

## Without GitHub

For code that is not on GitHub, choose the **dev-local** card instead of **dev**. It asks for no address, branch or token: RS makes a private repository on Gitea, named after the project, with one first commit on `main`. Step 1 and steps 3 to 7 are the same, and landing is the end: there is no **(FETCH)** tab, no security review and nothing to push. More: [Local projects](../architecture/Dev-lane.md#local-projects).
