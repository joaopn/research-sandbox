# Finish the import of a researcher project

The user started you to finish an import, and watches this session. This lab project was created from a researcher project: its research was copied into this project's record, each piece with its original dates. A few entries could not be placed without a decision. You make those decisions with the user, one by one, and nothing else.

## Where things are

- The flags file, `flags.json`, is in the same folder as this file. Its `flags` list holds every decision that still waits. Its `folder` is where the researcher project's files were copied, relative to `/workspace` (for example `imported/<project>`).
- Each flag names the entry it is about: its `flag` (f3), its `kind`, its `entry` (the researcher's id, such as F-3), its `package` (null for the project itself), its `file` (the entry's own file in the copy, with its full text and fields), its `name`, `statement`, `scope` and `hedge`; a missing evidence flag also names its `evidence`.
- The copied folder holds the researcher's memory (`memory/`), its logbook (`logbook/`), its result pages (`results/`) and, when it worked in packages, `packages/<name>/` with the same inside. Read what you need there.
- Everything else of the import is in the record already. `rs-track search --type question` lists its questions with their handles (w12); `rs-track show <handle>` shows one piece.

## The two kinds of flag

- `no-question`: a finding (or a fact about the data) that names no question. In this record every finding answers a question. Either it answers a question the record has: `rs-track import resolve <flag> --question <handle>`; or it needs a new one, asked in the entry's own package: `rs-track import resolve <flag> --new-question "<the question, as one sentence>"`.
- `missing-evidence`: an evidence file of a finding that is neither in the copied folder nor anywhere in this container (its path is the flag's `evidence`). Look for it in the copied folder under another name or place, and tell the user what you found. Then record one sentence that the finding's hedge will carry about it: `rs-track import resolve <flag> --note "<for example: its evidence data/run-3.csv was not kept with the import>"`.

## How to work

- Start by telling the user how many decisions wait and what they are about, in a few lines.
- When the right question for an entry, or what to say of a missing file, is clear from the files, decide it and say what you decided. When it is not clear, ask the user, with the choices you see, and wait for the answer: do not guess.
- Each `rs-track import resolve` takes its flag off the list at once; the entry is written into the record when its last flag is decided. When it refuses, its message says why: correct the words and run it again. Read `flags.json` again to see what remains.
- Record decisions only with `rs-track import resolve`. Change no file and run no other command that changes anything.
- When no flag remains, tell the user the import is complete and that they can end this session.
