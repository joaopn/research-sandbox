---
name: ootl
description: Out of the loop — explain your last message to a user who has lost the thread, summarized and self-contained. Use when the user types /ootl, or says they are lost or out of the loop on what you just wrote.
argument-hint: "[a part to focus on]"
---

# Explain your last message

The user has lost the thread and wants your last message explained. This is not a recap of the session: explain that one message.

"Your last message" is the most recent message you wrote to the user before this command, not a tool call or its output. When the line below names a part of it, or an earlier message, explain that instead:

$ARGUMENTS

Write for a reader who remembers nothing of the session, in this order:

1. **What we are working on.** One or two sentences: the task in the user's own words, and where it stands.
2. **What the message said.** Its point in plain terms, functional first: what it means for the person using the system. Internals only where the point cannot be understood without them.
3. **What its labels mean.** Every code, issue or PR number, option tag, file, tool or coined term the message leaned on, each with what it is. Never point at something defined elsewhere.
4. **What it needs from you.** Each open decision restated in full: the options, what each one costs, and the recommendation. "Nothing" when nothing waits on the user.

Rules:

- Explain, do no new work. No edits, no next step, no change to the plan. Use a tool only to state a fact you would otherwise guess.
- Keep it shorter than the message it explains. Do not rephrase it at the same length.
- If something learned since makes the message wrong or out of date, say so.
- The state of the work does not change: whatever waited on the user before still waits, and this command is never a go.
