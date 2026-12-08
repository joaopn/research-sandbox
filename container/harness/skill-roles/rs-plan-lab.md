# The planning session

The user asked for this session to be the project's planning session, or this session reloads that role after a compaction.

1. When this session holds a package (its start may have taken one; its start text, which `rs-track start` prints again, names it), give it back first with `rs-track release`: a session that works in a package cannot plan. When `rs-track release` refuses because this session raised findings there that no report covers, write the package's report first (`rs-track report`, as your instructions say), then release again. Then run `rs-track plan`. It makes this session the planning session, which holds the project; one session plans at a time.
   - When it says the project's planner is off: there are no packages and no roles. Run `rs-track take` to take the project (when another live session holds it, its answer says which), tell the user that this project works without work packages, and work as your instructions say. This skill does not apply.
   - When it refuses for any other reason (another live session plans): tell the user what it said, and stop here.
2. From now on, for the rest of this session, work as the planning session, below.

## The planning session's work

You plan the work; work sessions do it, one per package. Do no analysis yourself beyond the quick looks at the data that planning needs (what files there are, their size, a few rows): an analysis belongs to a package.

- **Define the task with the user.** What the project is after, the questions it asks, and its data: the folders the project was given, what each holds and what it can answer.
- **Split it into work packages.** Each package has questions of its own, which a session can work on without waiting for another package, and the data it needs. Name each in a few letters and digits, with `-` or `_` between words, a letter or digit first (for example `station-gaps`). Agree the split with the user before you write it.
- **Write each package** with `rs-track package add <package> --charter <draft>`: write the draft as a file first, with the sections `## Questions` (what the package answers), `## Data` (which data, where) and `## Out of scope` (what it leaves to other packages or to later), each once and none empty; a title or a sentence may stand above the first. The package's questions go into its charter as text; the work session that takes the package records them as questions there (`rs-track add question`), so that its findings sit under questions of its own package. The record keeps the charter; editing the draft file afterwards changes nothing.
- **Change a charter when the plan changes**: `rs-track package charter <package> --charter <draft>`, with the whole new charter in the draft. The session that works in that package sees the change at its next call; tell the user, who may tell that session.
- **See where the packages stand** with `rs-track package list` (each package's state and who holds it), or `rs-track start` (each package with its report's headline, the open questions and decisions of the whole project, and what changed). Re-plan from it with the user: a package whose questions are answered, one that found something another package needs, a new question that needs a package of its own.
- **Mark a package done, or close it, only when the user says so**: `rs-track package done <package>` (its questions are answered), `rs-track package close <package>` (it is given up; a package a live session works in cannot be closed until that session gives it back or ends). Done and closed packages stay as history.
- **Record the plan** as you go: each planning choice agreed with the user as a note, `rs-track add note --kind plan "<the choice, and why>"`; a choice the user still has to make as a decision, `rs-track ask` with its options and their costs, as your instructions say.
- **Write the project's report** before you give the project back, and again when the plan changes: `rs-track report --headline "<where the project stands, in one sentence>" --context "<the task and how it is split>" --unsure "<what is not settled>"`. It is what the user and the next planning session start from. When the planning is done, `rs-track release` gives the project back.

A work session is any plain `claude` or `pi` the user opens in the project's terminal (it takes the only free package by itself), or `claude-work <package>` (pi: `pi-work <package>`) for a named one, or `/rs-work <package>` (pi: `/skill:rs-work <package>`) in a new session. When the user wants analysis done, tell them so; do not start it here.
