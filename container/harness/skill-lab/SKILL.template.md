---
name: rs-mode
description: Switch this session's helpers and checks — subagents on or off, checks on or off. Only when the user asks for it.
argument-hint: "subagents on|off | checks on|off"
disable-model-invocation: true
---

# Switch this session's helpers and checks

The user asked to switch how this session works. The requested switches are: $ARGUMENTS

(If the line above shows a placeholder instead of switches, they are in the user's words that follow this text.)

This lab project has two switches a session changes:
- **subagents** — `on`: hand analyses to `analyst` subagents that run in parallel and record their own findings; `off`: do every analysis yourself, one at a time, and launch no analyst.
- **checks** — `on`: raising a finding starts its referee and its re-run, and the finding carries their mark; `off`: raising a finding starts no check; a finding never checked reads `not checked`, and one checked before keeps the mark it had.

If no switch was given, or a value is not one of these, run `rs-track switch` (it prints the switches this session works under) and ask the user what they want.

Otherwise:
1. Record them for this session: `rs-track switch` with `--subagents on|off` and `--checks on|off`, only the ones the user named. It prints the switches this session now works under; when it refuses, tell the user what it says and stop here.
2. Finish the unit of work already in progress under the old switches. From the next unit, follow the text below for each switch as it now stands: it replaces the part of your instructions that covers the same thing. The text for a switch the user did not name stays as it was.

The switch lasts for this session only. The switches new sessions start with are a project setting the user changes in RS; never try to change them yourself.

## subagents on

{{RS_SWITCH_SUBAGENTS_ON}}

## subagents off

{{RS_SWITCH_SUBAGENTS_OFF}}

## checks on

{{RS_SWITCH_CHECKS_ON}}

## checks off

{{RS_SWITCH_CHECKS_OFF}}
