---
title: What you get on disk
parent: User guide
nav_order: 6
---
# What you get on disk

The project's files live under `container_volumes/<proj>/workspace/`. RS keeps its own records of the project beside that folder, where the agents cannot reach them: `exported-ports.json` (its app tabs and pass-through ports) and, once you change its shared folders, `folders.json`. Change those in the project's ⚙ window, not by hand. The bits you'll actually open, in `workspace/`:

- **`results/<worker>/<NNN>_<slug>/`** — every accepted cycle, numbered. Notebook(s), data, figures, + a snapshot of the plan that produced it.
- **`logbook/pi/<date>-<slug>.md`** — executive summaries for you, one per topic per session, with `**Source:**` links down to the supervisor's log.
- **`logbook/supervisor/<date>-<HHMM>.md`** — the supervisor's chronological notes (drill-down).
- **`workers/<worker>/work/`** — each worker's full sandbox: notebooks (clean + scratch), `research_log.md`, every cycle.
- **`plan/<worker>.md`** — the canonical plan bound to each worker; **`staging/<worker>`** — present only when a cycle awaits your accept.

- **`.rs/logs/claude/`** and **`.rs/logs/pi/`** — in every project, the agents' own session logs: each conversation you had with Claude Code or pi, as the agent wrote it.
- **`.rs/usage.json`** — the tokens and dollars the project's agents used, per model ([below](#what-the-agents-used)).

The research logs are append-only; the supervisor never edits worker outputs by hand; plans go through an approve gate.

## The agents' session logs

Claude Code and pi write every session to a file of their own; resuming an earlier session reads it. Those files are kept in the project's folder, in `/workspace/.rs/logs/claude/` and `/workspace/.rs/logs/pi/`, for as long as the project exists: stops, starts and updates leave them alone, and they go when you destroy the project. The agents still find them at their usual places, `~/.claude/projects` and `~/.local/share/pi-agent/agent/sessions`, which are links to these folders.

- **Nothing is deleted by age.** Left to itself, Claude Code deletes sessions older than 30 days. RS sets `cleanupPeriodDays` in Claude Code's settings (`~/.claude/settings.json`) to 36500 days, which is 100 years, where it has no value. If you set a value yourself, yours stays, and Claude Code deletes by it. pi deletes nothing by itself.
- **A box keeps its own.** The logs of a box with an agent are in the box's folder, `/workspace/boxes/<box>/.rs/logs/` seen from the project. They survive a re-run of the box and go when the box is removed together with its folder.
- **Projects from before this.** Their logs are moved at the project's Update on RS's updated images. A project that is one plain container (such as `sandbox`) keeps its container across a stop and start, so its logs move when the container is next re-created, for example when you switch the editor on or off; until then they stay in the container, and Claude Code stops deleting old ones from the next start. Logs lost before the move cannot be brought back.
- **Boxes from before this.** A box keeps its logs from its first re-run on the updated images on. That re-run still starts from an empty home, as every re-run does, so what the box wrote before it is lost unless you copy it first, in the box's own terminal: `mkdir -p /workspace/.rs/logs/claude && cp -a ~/.claude/projects/. /workspace/.rs/logs/claude/` (for pi, `~/.local/share/pi-agent/agent/sessions/.` into `/workspace/.rs/logs/pi/`).

The logs hold everything that was said in the sessions, so treat the folder like the conversations themselves when you copy or share it.

## What the agents used

The numbers of [Host → Usage](browser-ui.md#usage) are added up from the session logs, inside each project, and kept in its folder:

- **`.rs/usage.json`**: the sums per agent and model, in total and for each of the last 30 days. A box with an agent has its own, `/workspace/boxes/<box>/.rs/usage.json` seen from the project.
- **`.rs/usage.sqlite`**: every call already counted. Deleting a session log therefore does not lower the numbers. Leave this file where it is: without it, only the logs still on disk can be counted again.
- **`.rs/usage-removed.json`**: the sums of the boxes you removed together with their folder, so their use stays in the project's numbers. It exists once you have removed such a box.

Destroying a project deletes its folder, so its usage goes with it.
