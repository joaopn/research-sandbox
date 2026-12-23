---
title: Research quick start
parent: Quick Start
grand_parent: User guide
nav_order: 1
---
# Research quick start

One research question, from an empty project to its end, in a **lab** project: an agent that plans the work with you, does it in parts, and keeps everything it finds in a record you read in the browser. The example simulates its own data, so you can follow it word for word. [Lab projects](lab.md) explains everything on this page in depth.

```mermaid
flowchart LR
  create["Create"] --> signin["Sign in"] --> plan["Plan"] --> work["Work"] --> review["Review"] --> finish["End"]
  review -->|"next package"| work
```

The steps use Claude Code. To use pi instead, tick **pi** when you create the project; what else it needs is under [Creating one](lab.md#creating-one).

## 1. Create the project

1. Click **New Project** at the bottom of the sidebar, then the **lab** card in the **Research** group.
2. Set **Planner** to **On**. Leave **Subagents** and **Checks** on **On**.
3. Type a **Project name**, for example `heavy-tails`. Under **Agents**, leave **Claude** ticked.
4. Click **Create**. A checklist shows the progress; when it has finished, click **Done**.

The project is now in the sidebar. Click its row to open it. To work on your own data instead, put its folder in RS's [datasets folder](on-disk.md#the-data-folder) and name it in the create window, under **Settings** → **Share folders**.

More: [Creating one](lab.md#creating-one), [The switches](lab.md#the-switches).

## 2. Sign in

Every project has its own sign-in. Open the project's terminal, the tab **Shell (CLI)**, and start Claude Code:

```
claude
```

Its first start asks a few questions. Pick a colour theme, choose how you sign in and follow what it shows. Then answer **Yes, I trust this folder** and **Yes, I accept**: the project is the sandbox that the second question asks for. If you end up at the prompt with "Not logged in", type `/login`. At the prompt it also says **Nothing to work on: no packages yet**. That is right, the next step makes them. Leave with `/exit`.

With pi: run `pi`, then `/login`.

## 3. Plan

In the same terminal, start the planning session:

```
claude-plan
```

The planner settles the task with you. Give it the question:

> For heavy-tailed samples, how do the errors of the mean and the median shrink as the sample grows? There is no data: simulate it. Split the work into two packages, `mean` and `median`, one per estimator.

It proposes what each package asks, which data it uses and what it leaves out. Change what you want by saying so. Once you agree, it records one **package** per part. Tell it when the plan is finished, wait until it has written its report, and leave with `/exit`.

Now open the project's **Research** tab. It opens on **Wiki**, whose main page lists both under **Packages**. Click a package to read what it asks.

With pi: `pi-plan`. More: [The Wiki's pages](lab.md#the-wikis-pages).

## 4. Work

Click **Terminal** at the right of the Research tab's bar. The project's terminal opens beside the page, so you can talk to the agent and watch the record together. Start a work session on the first package:

```
claude-work mean
```

The agent reads the package and begins, handing analyses to helpers that run in parallel. If it asks you something, answer in the terminal. `claude-work` alone lists the packages.

Click **Sessions** to follow it: the session is in the list with its state, **running** or **waiting** (for you). Click it to read everything said in it, and its helpers' work from there.

With pi: `pi-work mean`. More: [Working in it](lab.md#working-in-it), [The Research tab](lab.md#the-research-tab).

## 5. Review

The agent records each result as a **finding**, and raises the ones that matter. Every raised finding is checked without you: its command is run again, and a referee, another agent that only reads, compares it with its files. Its badge goes from **being checked** to **checked**, or to **objected** when the re-run failed or the referee found that the files do not support all that the finding says.

Click **Wiki**, then the package, then the badge of a finding: it opens the finding's page, where **How it was checked** shows what each check said.

When the work is done the session writes a report. Open it under **Session reports**, at the left of the Wiki. A few minutes later an editor, another agent, rewrites it as a page made for reading. Then act on what you read:

- **Lower**, on a major finding's page, when it does not matter after all. **Raise**, on a minor finding's page, when it does; its checks then start.
- **Choose**, when a decision waits for you: **Needs you**, at the right of the bar, counts them. Click it, open the decision, and press the **Choose** button under the option you want. The agent is told.
- Anything else, such as a correction or another analysis, you ask for in the terminal.

When the package has its answer, tell the session that the package is done, and leave with `/exit`. Then do steps 4 and 5 again with `claude-work median`.

More: [The buttons](lab.md#the-buttons), and what happens [when the referee objects](lab.md#working-in-it).

## 6. End

- **Keep a copy.** Click ⚙ on the project's row in the sidebar, then **Project**, then **Save for offline**. Your browser downloads the whole Research page as one file that opens without a network.
- **Stop.** Click the stop button on the project's row, then **Stop**. The project moves to the **Stopped** fold of the sidebar with everything in it, and starts again from there.
- **Destroy**, when you no longer need it. Click ⚙ → **Project** → **Destroy**, type the project's name and your master password. This deletes the project and its record for good; the copy you saved stays.

More: [Saving for offline reading](lab.md#saving-for-offline-reading), [Running and Stopped](lab.md#running-and-stopped).
