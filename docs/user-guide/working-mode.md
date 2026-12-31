---
title: Working mode, test policy and writing style
parent: User guide
nav_order: 19
---
# Working mode, test policy and writing style

A dev project (`--workflow dev`) and each dev box carry two switches that set how their agent works. Both are chosen when the project or box is created and changed afterwards in its ⚙ panel in the browser; Claude Code and pi behave alike.

**Working mode** — who does the work and who reviews it:

| Mode | Code | How the agent works |
|---|---|---|
| `none` | 0 | Follows only the project's own instructions |
| `direct` | 1 | Shows the plan, waits for your go, implements and verifies itself |
| `doer-checker` | 2 | As `direct`, plus RS's checker subagent reviews the plan before any code and the change before it is committed |
| `checker-doer` | 2b | Plans with you; RS's doer subagent implements each unit, the agent reviews each change itself |
| `planner-doer-checker` | 3 | Plans with you; the doer subagent implements each unit and the checker subagent reviews it |

In every mode but None, the agent builds what you asked. Its plan opens with your request, and anything beyond it, such as another back end, an extra check or a test, is offered as an extra you can take and left out unless you, the test policy or the project's instructions call for it.

In the modes with a review, a review ends on a fixed budget. Each finding is either blocking, something you would hit (wrong behaviour, a broken promise, a missed caller, a security or data-loss risk, a test that passes without proving what it says, work the plan you approved did not show you, which is removed before commit), or minor, everything else. Blocking findings are fixed and the fixes are checked once more. Where the mode checks the plan, it is checked once, and again only for parts the first check did not see; a change is reviewed once, plus one check of its fixes, for each unit, and a change built in several units gets one more review of the whole, with its fixes checked the same way. Whatever is still blocking after that comes to you with the plan or the change, and the change waits uncommitted for your answer; minor findings are fixed when the fix is trivial, or listed for you.

**Runs on** — which agent runs the Doer and the Checker. In a dev project that carries both Claude Code and pi, each of the two roles has its own choice: under the working mode in the New Project window, and by selecting the role in the project's ⚙ → Agents:

| Choice | Who runs the role |
|---|---|
| same as the session (default) | The agent you are talking to |
| Switched | pi when you talk to Claude Code, Claude Code when you talk to pi |
| Claude Code | Claude Code, also when you talk to pi |
| pi | pi, also when you talk to Claude Code |

For projects created before RS offered **Switched**, [update the project](after-updating.md) before using it.

The Doer and Checker choices are independent, and only the roles your working mode uses are shown; the ⚙ window also shows a role that already has a choice, so that you can set it back. A role uses the model set for it under the agent that runs it. That agent must be signed in, so sign in to both. If the role fails, for example because its agent is not signed in or has reached its usage limit, the session tells you the error and asks whether to run the role once on the other agent. Nothing runs there without your yes, and the project's choice stays as it is.

A role on the other agent starts fresh each time: the session cannot send it a follow-up message, so a fix goes to a new launch.

Pi or Claude Code cannot be removed from the project while a role runs on it; set that role back to "same as the session" first. **Switched** needs both agents, so neither can be removed while a role uses it. Boxes have no such choice, because a box carries one agent.

A researcher or lab project that carries both agents has the same choice for its helpers: the Analyst, the Surveyor, the Referee and, in a lab project, the Editor. It is under **Agent settings** in the New Project window, and by selecting the helper in the project's ⚙ → Agents. The Surveyor can be set to Claude Code only: pi has none of its own, and this choice gives a pi session one (a project that blocks the agent's own web search has no surveyor).

**Doer and Checker under pi.** In a dev project or dev box, choose a provider, then one of its models and a thinking level for each role the mode uses. Clear the provider to inherit: the Checker takes the Doer's model and the Doer takes the Agent's.

**Which model a subagent runs on.** A model you pick inside a session (`/model`) changes that session only. The subagents it launches, RS's own, the agent's built-in ones and yours, run on the first of these that is set:

1. the model named in the launch, or in the subagent's own file (`inherit` there means the session's);
2. the Doer's model in the project's ⚙ window (Agents), or the box's;
3. the Agent's model there. It is the saved one: a model picked in a session does not change it.

Claude Code and pi each have their own Doer and Agent models. With neither set, a subagent runs on the model of the session that launches it. A change reaches new sessions and needs no restart, except that a box restarts when its Doer's model changes. This holds for every project with its own inner Docker and its boxes.

**Test policy** — how much testing RS asks for:

| Policy | What the agent does | Meant for |
|---|---|---|
| `light` (default) | Verifies each change by running it, runs the tests the project already has, adds tests only where you or the approved plan ask for them | A young project |
| `full` | Every feature ships its tests, every bug fix a reproduction, and a new or changed test counts only once it was seen failing without the change | A mature project |

The two are independent: the test policy holds in every working mode, `none` included. The project's own instructions win over both.

**Writing style** — how the agent writes what you read. Unlike the two switches above, every project with its own inner Docker and each of its boxes has one, whatever the workflow:

| Style | What the agent's writing does | Where it comes from |
|---|---|---|
| `none` (default) | The model's own voice | |
| `academic` | Every sentence is about the work at hand: it names the thing, the number and the data, makes one claim, and reasons only where one statement follows from another, like the results of a careful paper | RS |
| `direct` | The next action first, numbered steps, no opener or closer | The i-have-adhd skill (MIT licence) |
| `terse` | The fewest words that keep every fact | The caveman skill (Apache-2.0 licence) |
| `stop-slop` | Rules and checks against AI writing patterns | The stop-slop skill (MIT licence) |
| `humanizer` | 26 patterns of AI writing, each with what to write instead and an example | The humanizer skill (MIT licence) |

A style sets how the agent writes your replies, reports, write-ups and notes. It never changes its reasoning, its code, or text whose shape something else prescribes, such as a commit message, an issue template or a file format. It reaches the session you talk to and, in a researcher or lab project, the analyst, whose write-ups and record entries you read directly; the other helpers write as before. The project's own instructions win over the style. The four carried styles are the sources' own texts, with a few parts RS does not use cut out; each one opens with its source and what RS removed.

In the browser the style is a dropdown labelled Writing style: in the New Project window (beside the working mode and the test policy for a dev project, first in the folded Settings box for the other workflows), in the project's ⚙ → Agent Settings, and, for a box with an agent, in the Add box window and under ⚙ → Agents → Box agents. New projects and boxes start on None.

Your own styles live under Host → Writing styles, one library for the whole installation: add a style with a name, a one-line description and its text, edit or delete it there, and read RS's styles beside it. Each of yours appears in every dropdown under Your styles. A change to a style's text reaches each project that has it, and its boxes, at the project's next start; a style you add later appears in a project's `/rs-style` list at its next Update. A style a project or a box is set to cannot be deleted; change their writing style first. A project whose style was removed some other way, such as its file deleted by hand, refuses to start until you choose another style in its ⚙ window or add that style again under Host → Writing styles.

The setting is what every new session starts with. Inside a running session, switch that session only:

| | Claude Code | pi |
|---|---|---|
| Working mode | `/rs-mode <mode>` | `/skill:rs-mode <mode>` |
| Test policy | `/rs-test <policy>` | `/skill:rs-test <policy>` |
| Writing style | `/rs-style <style>` | `/skill:rs-style <style>` |

`/rs-mode` also takes the mode's code (`/rs-mode 2b`). A project's change in the ⚙ window (the mode under Agents, the policy and the style under Agent Settings) needs no restart and reaches new sessions; a box restarts when its working mode, test policy or writing style changes.

From the command line too, `project create` and `project update` take `--harness-mode <mode>`, `--test-policy <policy>` and `--style <style>`, and for a dev project with both agents `--doer-agent <agent>` and `--checker-agent <agent>` (`switched`, `claude` or `pi`); a box takes its writing style in its settings the same way as its test policy.

An analyst launched after a `/rs-style` switch still writes in the project's style: the switch changes the session you talk to, not the helpers it launches.
