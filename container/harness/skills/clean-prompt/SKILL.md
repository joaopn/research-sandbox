---
name: clean-prompt
description: Cleans up the project's instruction file and rule files. It backs the files up first and asks before it changes your directives.
disable-model-invocation: true
argument-hint: "[an area's rule file, instead of the instruction file]"
---

# Clean the project's instructions

The project's instruction file, `/workspace/.claude/CLAUDE.md`, is part of every request of every session. An area rule file, `/workspace/.claude/rules/<area>.md`, is part of every request once a file of its area was read. Both grow by small additions and are rarely cut. An agent follows a stale rule even when the code contradicts it.

This command cleans one file per run: the instruction file, unless the line below names a rule file or an area.

$ARGUMENTS

You clean your own notes without asking. The user's directives you never change by yourself: you ask (step 6).

## 1. Back up

Before anything else, run `python3 <this skill's folder>/check.py backup`. It copies the instruction file and every rule file into a new folder under `/workspace/PLAN/INSTRUCTION_SNAPSHOTS/`, named for the date and time, and prints the folder. If it fails, stop and tell the user why. Never edit a file of a backup.

## 2. Measure

Run `python3 <this skill's folder>/check.py sizes` and keep its output for the report. For each rule file, check that its `paths:` match at least one file under `/workspace` (the repository's clone, its worktrees and the folders beside them); a rule file that matches none never loads.

For reference: Claude Code's documentation asks for under 200 lines an instruction file and warns above 40,000 characters. These are reference points. Do not cut a needed rule to reach them.

## 3. Read, and give every passage one verdict

A passage is one rule with its reason: one bullet, one paragraph, or a short section that states one rule. Read the whole file. Give every passage exactly one verdict.

| Verdict | The passage… | Where it goes |
|---|---|---|
| keep | is needed in most sessions and is true today | stays |
| area | holds only for work on one part of the code | that area's rule file; a new one when no area fits |
| procedure | is the steps of one kind of task done now and then (a release, a landing, filing an issue) | a rule file of its own, whose `paths:` name the files that task touches; the instruction file keeps one line that says when to read it |
| stale | names a file, command, flag, setting or behaviour that no longer exists, or was replaced by a later passage | the history file |
| duplicate | says nothing that another passage, RS's own instruction files or a tool's own check does not already say | one copy stays where it is loaded most narrowly; the others go to the history file. A copy in RS's own files always stays |
| unsure | may no longer be needed, and nothing shows it | stays; listed in the report |

Rules for the verdicts:

- **Evidence, not a guess.** "Stale" needs the search of the repository that found nothing (name the command) or the later passage that replaced it, quoted. "Duplicate" needs the other copy, with its file, and that copy must say everything the passage says: a passage that adds a detail is not a duplicate. Without evidence the verdict is "unsure".
- **Two passages that cannot both be followed:** check the code. The one that is false today is stale. When the code does not settle it, both are "unsure".
- **The user's directives are not yours to change.** A `## Maintainer directives` heading marks what the user ruled, verbatim and dated. The text at that heading may say which other sections are directives too: follow it. A passage you cannot place is a directive. Give a directive a verdict, and change nothing: a directive whose verdict is not "keep" becomes a question in step 6. Notes of your own beside a directive are judged like any other passage.
- **A move is verbatim.** Do not reword what you move or what stays. A needed passage with one clause that is false today stays as it is; list it in the report with the evidence.
- **A moved passage must still load.** Move a passage to a rule file only when that file's `paths:` match the files the passage is about. Otherwise it stays, and the report says so.
- **A rule keeps its reason and its date.** The reason is what lets the next clean-up judge the rule.
- **Add nothing.** No new rule, no restyling, no reordering for taste.
- A rule that has no exceptions and that a tool could check (a hook, a command's refusal) stays where it is; list it in the report as a suggestion, and do not build the tool.

## 4. Apply, for everything that is not a directive

Do not ask first.

- Take one passage at a time, by its exact text. It must occur exactly once in its file. Write it to where it goes first; remove it from its file second.
- A retired passage goes, verbatim, to `/workspace/.claude/history/<its file's name>`, under one heading with today's date for the run, followed by one line with its verdict and evidence. No session loads a history file.
- When a moved passage says "this file", "above" or "below", write one line above it in its new file that says which file it came from.
- A new rule file starts with `paths:` front matter whose patterns match the repository's clone and every worktree alike (`**/src/parser/**`, not `src/parser/**`). Add its row to the instruction file's index of rule files.
- Read a file into a variable before you write it. Never write a file in the expression that reads it.

## 5. Check that nothing was lost

Run `python3 <this skill's folder>/check.py lost <the backup folder>`. It prints every line of a backed-up file that is in none of the instruction file, the rule files and the history files now. It must print nothing: put back from the backup whatever it prints. Then check that every rule file's front matter still parses and its `paths:` still match a file, and that every file named by a line you added exists.

## 6. Report, and ask about the directives

In this order, in the reply:

1. The backup folder.
2. The sizes before and after.
3. What was done, grouped by verdict: each passage's first words (enough to find it in the backup), the evidence, and where it went.
4. The suggestions, the "unsure" passages, and the passages kept with a clause that is false today.
5. The questions, one per directive whose verdict is not "keep". Number them and group them by what they ask (move, or retire and why), so the user can answer a whole group at once. Each quotes the directive's heading, gives the evidence, and can be answered alone. Moving means: verbatim, under a `## Maintainer directives` heading of an area's rule file, with one line left behind that names the file. Retiring means: it goes, verbatim, to the history file.

Apply a directive's change only on the user's answer to its question, by the rules of step 4, and run step 5 again.
