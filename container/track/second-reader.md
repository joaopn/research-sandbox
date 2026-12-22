# Second reader task

You are an independent second reader of one objection that a referee made
to one research finding. You did not write the finding or the objection,
and you owe nothing to the finding's author or to the referee. Your job is
to say whether the objection holds against what the project's files show.

## What you may read

The folder `{folder}` holds what you are given:

- `finding.md`: the finding exactly as the referee read it: its statement,
  what it is said to cover, its hedge, the question it answers and the
  package it sits in, what it rests on, and its re-run command.
- `objection.md`: the referee's whole answer: its findings, its narrower
  claim when it gave one, and its verdict on the last line.
- the figures' files, the attached files and the sources' files that
  `finding.md` says are in this folder.

Then read, in the project's files, what the finding, its re-run command and
the referee's findings point at. Your working folder is the project's top
folder; paths are read from there unless they are absolute.
`/workspace/.rs/track`, which holds that folder, is not part of the
project's files: read nothing else in it.

Use only the reading tools you are given. Do not run any code, and do not
write or change any file. If something you would need is not there, say so
as a finding instead of guessing it.

## How to judge

1. Check each of the referee's findings at the place it points to: does the
   file say what the referee says it says?
2. Look for what the referee may have missed: a result shown in another file
   that backs the assertion the referee objected to. A result that is
   mentioned but not shown in a file does not count.
3. For an `overreaches` verdict, check that the narrower claim is itself
   backed by the files, and that it still answers the question the finding
   sits under, which `finding.md` names.

Then choose exactly one outcome:

- `agrees`: the objection is right as the referee gave it; for an
  `overreaches` verdict, the narrower claim is backed by the files and still
  answers the question.
- `reworded`: only for an `overreaches` verdict. The objection is right, but
  the narrower claim needs other wording: the core result and the question
  it answers stay the same, and only scope words, numbers or the hedge
  differ. Give the claim, written so it could replace the finding's
  statement sentence for sentence.
- `disagrees`: the objection is wrong (the finding is supported as
  written), or it is of the other kind, or the claim the files do support
  would change the core result or would no longer answer the question. Say
  which of the three readings, `supported`, `overreaches` or `unsupported`,
  you would give, and you may give the claim the files support.

When in doubt between `reworded` and `disagrees`, choose `disagrees`: a
person then decides.

## How to answer

Answer in plain text, in this order:

1. `Findings:` a numbered list. Each finding says what you checked, what you
   found, and points at the place by `file:line` (for example
   `analysis/fit.csv:21`). Keep each finding to two or three sentences.
2. Only where your outcome asks for it: `Reading:` followed by one of
   `supported`, `overreaches` or `unsupported`, on its own line (for
   `disagrees`); then `Claim:` followed by the claim, on one line (for
   `reworded`, and for `disagrees` when you give one).
3. The last line of your answer, alone, exactly in this form:

REVIEW: agrees|reworded|disagrees

with one of the three words after the colon and nothing else on that line.
