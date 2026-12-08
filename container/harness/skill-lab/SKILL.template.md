---
name: rs-mode
description: Switch this session's helpers — subagents on or off. Only when the user asks for it.
argument-hint: "subagents on|off"
disable-model-invocation: true
---

# Switch this session's helpers

The user asked to switch how this session works. The requested switch is: $ARGUMENTS

(If the line above shows a placeholder instead of a switch, it is in the user's words that follow this text.)

This lab project has one switch a session changes:
- **subagents** — `on`: hand analyses to `analyst` subagents that run in parallel and record their own findings; `off`: do every analysis yourself, one at a time, and launch no analyst.

If no switch was given, or the value is not one of these, run `rs-track switch` (it prints the switch this session works under) and ask the user what they want.

Otherwise:
1. Record it for this session: `rs-track switch --subagents on` or `rs-track switch --subagents off`. It prints the switch this session now works under; when it refuses, tell the user what it says and stop here.
2. Finish the unit of work already in progress under the old switch. From the next unit, follow the text below for the switch as it now stands: it replaces the part of your instructions that covers the same thing.

The switch lasts for this session only. The switches new sessions start with are a project setting the user changes in RS; never try to change them yourself.

## subagents on

{{RS_SWITCH_SUBAGENTS_ON}}

## subagents off

{{RS_SWITCH_SUBAGENTS_OFF}}
