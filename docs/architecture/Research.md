---
title: Research
parent: Architecture
nav_order: 2
has_children: true
has_toc: false
---
# Research

RS has four research workflows today and one more planned. Each built one is a project type chosen in the Research group of the New Project window: **researcher**, **companion**, **lab** and **research (legacy)**. They are independent: none needs another to be used, and the existing one is not changed by the others.

On these pages **the user** is the person working with RS, and a **researcher** is the agent of a lab-agenda workflow.

The newer workflows form the **lab agenda**. They are built in order, because each is made of the one before: the researcher is built (its memory first, then its helpers, checks and work packages, which are switches of the same type), the collective is planned. The existing workflow, `research`, shown as research (legacy), is the benchmark they are measured against, kept until the collective takes its parts. The agenda's name does not refer to the `lab` project type.

| Workflow | Status | Agents | Who analyses | What remembers | Independent check | Page |
|---|---|---|---|---|---|---|
| `research` (legacy) | built | a supervisor and worker containers; Claude only | workers, never the supervisor | session logs, written at session end | the supervisor, against its own plan | [Research workflow](Research-workflow.md) |
| `researcher` | built, phases 1 and 2 | one long-lived agent and, by default, its short-lived subagents; Claude or pi | subagents, with context the researcher selects, or the agent itself with subagents off | the agent's own memory, written as it works | by default a re-run and a referee, on every finding; the user accepts | [Researcher: memory and pages](Researcher-workflow.md), [helpers, checks and work packages](Researcher-with-subagents.md) |
| `companion` | built | one long-lived agent for one-off and mixed tasks; Claude or pi | the agent itself, one folder per task | the researcher's memory, with the user's standing preferences in place of a line of inquiry | none; claims only when the user asks, and the user accepts | [The companion](Researcher-workflow.md#the-companion) |
| `lab` | built | sessions and, by default, their short-lived helpers; Claude or pi | helpers, which record their own findings, or the session itself with helpers off | one research record, kept by a service in the project and written through one command | by default a re-run and a referee, on every finding a session raises; no acceptance step | [Lab workflow](Lab-workflow.md) |
| `collective` | planned, phase 3 | several researchers, staff, a manager | each member, on its own line of inquiry | each member's memory, plus a shared record | a referee, on every claim | [Collective workflow](Collective-workflow.md) |

The `companion` stands beside the lab agenda rather than in it: a researcher kept for one-off and mixed tasks instead of one line of inquiry, described on the [Researcher: memory and pages](Researcher-workflow.md#the-companion) page. The `lab` type also stands beside the agenda: the researcher's way of working (its sessions, helpers, checks and packages, with the same switches), with the work kept in one record that the user reads and steers in a Research tab instead of in files.

```mermaid
flowchart TD
  bench["research (legacy) (built)<br/>untouched, the benchmark"]
  r["researcher (built)<br/>one agent, one line of inquiry;<br/>delegates analyses, findings refereed (switches)"]
  lab["lab (built)<br/>the researcher's way of working,<br/>its work in one record, read in a Research tab"]
  coll["collective (planned)<br/>several researchers, a board, a meeting"]
  r --> coll
  r -.->|"the same sessions, helpers and switches"| lab
  lab -.->|"its record, command and Research tab"| coll
  bench -.->|"compared on the same question"| r
```

## How they differ

| | `research` (legacy) | `researcher` | `lab` | `collective` |
|---|---|---|---|---|
| The user talks to | the supervisor only | the researcher | the session, and answers its decisions in the Research tab | the manager, or any member |
| Long-lived agents | supervisor, workers | one | one research agent, in sessions the record outlives | every member |
| Containers | supervisor, workers, role services | one | one | one per member (to be decided) |
| Knowledge lives in | session and topic logs | a record of findings with evidence | one research record, owned by a service in the project | each member, and a shared record |
| Parallel work | parallel workers | parallel subagents, or none with subagents off | parallel helpers, and a work session per package with the planner on | parallel lines of inquiry |
| Rules enforced by | the worker tool and a Claude hook | a memory command | the tracking service, behind one command | the memory command and a collective program |
| Cost when idle | none | none | none | none, by design |

## The Research tab

A lab project shows its record in a **Research** tab with five views (Graph, Wiki, Sessions, Timeline, Table), where the user also answers decisions, raises and lowers findings and closes questions; see [Lab workflow](Lab-workflow.md#the-research-tab). Researcher and companion projects keep their pages in files, read in the Reader and editor tabs.

The planned collective would use the same tab and add what is its own: each member's line of inquiry, the board and the meeting minutes, and the user's approval of assignments and budgets there instead of in the chat.

## Design decisions

**The existing research workflow is the benchmark and is not changed.** The planned workflows are added beside it and compared with it on the same multi-session question. The cost is more workflows to explain than one.

**Independent workflows, built in order.** A member of the collective is a researcher, and a researcher's helpers and checks are switches of the one researcher type. Each can be used alone, so a small question never pays for a collective.

**Tools before prose.** A rule that matters is a command that refuses and names the next step. An agent's standing instructions hold its role and judgment; mechanics live in commands.

**The same under Claude and pi.** Nothing in the lab-agenda workflows may depend on a feature only one agent has. The existing workflow runs Claude only, because its supervision check is a Claude hook.

**In the researcher types, the user is the only oracle.** In a researcher or companion project nothing becomes established knowledge without the user's acceptance. A referee advises the user and binds the agent.

**In the researcher types, the files are the interface.** In a researcher or companion project agents write files in known places and know nothing about the page that shows them.

A lab project has neither: it has no acceptance step, and its agents record through one command rather than files. Its own decisions are on [Lab workflow](Lab-workflow.md#design-decisions).
