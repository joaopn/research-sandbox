---
title: Research
parent: Architecture
nav_order: 2
has_children: true
has_toc: false
---
# Research

RS has three research workflows today and one more planned. Each built one is a project type chosen in the Research group of the New Project window: **researcher**, **companion** and **lab**. They are independent: none needs another to be used.

On these pages **the user** is the person working with RS, and a **researcher** is the agent of a lab-agenda workflow.

The researcher and the collective form the **lab agenda**. They are built in order, because the second is made of the first: the researcher is built (its memory first, then its helpers, checks and work packages, which are switches of the same type), the collective is planned. The agenda's name does not refer to the `lab` project type.

| Workflow | Status | Agents | Who analyses | What remembers | Independent check | Page |
|---|---|---|---|---|---|---|
| `researcher` | built, phases 1 and 2 | one long-lived agent and, by default, its short-lived subagents; Claude or pi | subagents, with context the researcher selects, or the agent itself with subagents off | the agent's own memory, written as it works | by default a re-run and a referee, on every finding; the user accepts | [Researcher: memory and pages](Researcher-workflow.md), [helpers, checks and work packages](Researcher-with-subagents.md) |
| `companion` | built | one long-lived agent for one-off and mixed tasks; Claude or pi | the agent itself, one folder per task | the researcher's memory, with the user's standing preferences in place of a line of inquiry | none; claims only when the user asks, and the user accepts | [The companion](Researcher-workflow.md#the-companion) |
| `lab` | built | sessions and, by default, their short-lived helpers; Claude or pi | helpers, which record their own findings, or the session itself with helpers off | one research record, kept by a service in the project and written through one command | by default a re-run and a referee, on every finding a session raises; no acceptance step | [Lab workflow](Lab-workflow.md) |
| `collective` | planned, phase 3 | several researchers, staff, a manager | each member, on its own line of inquiry | each member's memory, plus a shared record | a referee, on every claim | [Collective workflow](Collective-workflow.md) |

The `companion` stands beside the lab agenda rather than in it: a researcher kept for one-off and mixed tasks instead of one line of inquiry, described on the [Researcher: memory and pages](Researcher-workflow.md#the-companion) page. The `lab` type also stands beside the agenda: the researcher's way of working (its sessions, helpers, checks and packages, with the same switches), with the work kept in one record that the user reads and steers in a Research tab instead of in files.

```mermaid
flowchart TD
  r["researcher (built)<br/>one agent, one line of inquiry;<br/>delegates analyses, findings refereed (switches)"]
  lab["lab (built)<br/>the researcher's way of working,<br/>its work in one record, read in a Research tab"]
  coll["collective (planned)<br/>several researchers, a board, a meeting"]
  r --> coll
  r -.->|"the same sessions, helpers and switches"| lab
  lab -.->|"its record, command and Research tab"| coll
```

## How they differ

| | `researcher` | `lab` | `collective` |
|---|---|---|---|
| The user talks to | the researcher | the session, and answers its decisions in the Research tab | the manager, or any member |
| Long-lived agents | one | one research agent, in sessions the record outlives | every member |
| Containers | one | one | one per member (to be decided) |
| Knowledge lives in | a record of findings with evidence | one research record, owned by a service in the project | each member, and a shared record |
| Parallel work | parallel subagents, or none with subagents off | parallel helpers, and a work session per package with the planner on | parallel lines of inquiry |
| Rules enforced by | a memory command | the tracking service, behind one command | the memory command and a collective program |
| Cost when idle | none | none | none, by design |

## The Research tab

A lab project shows its record in a **Research** tab with three views (Explore, Wiki, Sessions), where the user also answers decisions, raises and lowers findings and closes questions; see [Lab workflow](Lab-workflow.md#the-research-tab). Researcher and companion projects keep their pages in files, read in the Reader and editor tabs.

The planned collective would use the same tab and add what is its own: each member's line of inquiry, the board and the meeting minutes, and the user's approval of assignments and budgets there instead of in the chat.

## Design decisions

**Independent workflows, built in order.** A member of the collective is a researcher, and a researcher's helpers and checks are switches of the one researcher type. Each can be used alone, so a small question never pays for a collective.

**Tools before prose.** A rule that matters is a command that refuses and names the next step. An agent's standing instructions hold its role and judgment; mechanics live in commands.

**The same under Claude and pi.** Nothing in the lab-agenda workflows may depend on a feature only one agent has.

**In the researcher types, the user is the only oracle.** In a researcher or companion project nothing becomes established knowledge without the user's acceptance. A referee advises the user and binds the agent.

**In the researcher types, the files are the interface.** In a researcher or companion project agents write files in known places and know nothing about the page that shows them.

A lab project has neither: it has no acceptance step, and its agents record through one command rather than files. Its own decisions are on [Lab workflow](Lab-workflow.md#design-decisions).
