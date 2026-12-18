---
title: What you get on disk
parent: User guide
nav_order: 6
---
# What you get on disk

Everything lives under `container_volumes/<proj>/workspace/`. The bits you'll actually open:

- **`results/<worker>/<NNN>_<slug>/`** — every accepted cycle, numbered. Notebook(s), data, figures, + a snapshot of the plan that produced it.
- **`logbook/pi/<date>-<slug>.md`** — executive summaries for you, one per topic per session, with `**Source:**` links down to the supervisor's log.
- **`logbook/supervisor/<date>-<HHMM>.md`** — the supervisor's chronological notes (drill-down).
- **`workers/<worker>/work/`** — each worker's full sandbox: notebooks (clean + scratch), `research_log.md`, every cycle.
- **`plan/<worker>.md`** — the canonical plan bound to each worker; **`staging/<worker>`** — present only when a cycle awaits your accept.

- **`.rs/logs/claude/`** and **`.rs/logs/pi/`** — in every project, the agents' own session logs: each conversation you had with Claude Code or pi, as the agent wrote it.

The research logs are append-only; the supervisor never edits worker outputs by hand; plans go through an approve gate.

## The agents' session logs

Claude Code and pi write every session to a file of their own; resuming an earlier session reads it. Those files are kept in the project's folder, in `/workspace/.rs/logs/claude/` and `/workspace/.rs/logs/pi/`, for as long as the project exists: stops, starts and updates leave them alone, and they go when you destroy the project. The agents still find them at their usual places, `~/.claude/projects` and `~/.local/share/pi-agent/agent/sessions`, which are links to these folders.

- **Nothing is deleted by age.** Left to itself, Claude Code deletes sessions older than 30 days. RS sets `cleanupPeriodDays` in Claude Code's settings (`~/.claude/settings.json`) to 36500 days, which is 100 years, where it has no value. If you set a value yourself, yours stays, and Claude Code deletes by it. pi deletes nothing by itself.
- **A box keeps its own.** The logs of a box with an agent are in the box's folder, `/workspace/boxes/<box>/.rs/logs/` seen from the project. They survive a re-run of the box and go when the box is removed together with its folder.
- **Projects from before this.** Their logs are moved at the next start on RS's updated images. A project that is one plain container (such as `sandbox`) keeps its container across a stop and start, so its logs move when the container is next re-created, for example when you switch the editor on or off; until then they stay in the container, and Claude Code stops deleting old ones from the next start. Logs lost before the move cannot be brought back.
- **Boxes from before this.** A box keeps its logs from its first re-run on the updated images on. That re-run still starts from an empty home, as every re-run does, so what the box wrote before it is lost unless you copy it first, in the box's own terminal: `mkdir -p /workspace/.rs/logs/claude && cp -a ~/.claude/projects/. /workspace/.rs/logs/claude/` (for pi, `~/.local/share/pi-agent/agent/sessions/.` into `/workspace/.rs/logs/pi/`).

The logs hold everything that was said in the sessions, so treat the folder like the conversations themselves when you copy or share it.
