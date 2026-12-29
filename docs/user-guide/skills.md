---
title: Skills
parent: User guide
nav_order: 10
---
# Skills

A skill is a text that tells a project's agent how to do one kind of task. The agent reads it when the skill is used. RS keeps a collection of skills, you can [add your own](#your-own-skills) to it, and you choose which ones each project has.

You start a skill by typing its command in the agent's session. Claude Code and pi write it differently:

| Skill | Claude Code | pi | What it does |
|---|---|---|---|
| `ootl` | `/ootl` | `/skill:ootl` | Explains the agent's last message again, for a reader who has lost the thread |
| `paper-check` | `/paper-check <paper>` | `/skill:paper-check <paper>` | [Checks the citations](../architecture/Aldine.md#checking-a-papers-citations) of a paper in Aldine. It needs Aldine: until the project's agent is connected to it on Services → MCP, the skill waits |
| `clean-prompt` | `/clean-prompt [area]` | `/skill:clean-prompt [area]` | Cleans up the project's instruction file, or the rule file of the area you name, and asks before it changes your directives |

Some skills only you can start. Others the agent may also start by itself when a request fits the skill's description. The browser says which is which, and **Read the skill** shows a skill's full text.

## Where you switch skills on

- **A project's ⚙ → Skills.** A card per skill, with a switch. Each click is saved at once, whether the project is running or stopped. The chips above the cards show one group of skills, or only the ones that are on.
- **Host → Skills.** The whole collection as a list. Click the number of projects to see every project that can have the skill, and click a project to switch the skill on or off there. The badges beside it are the project types whose new projects start with the skill; click one to change that. Projects you already have keep their skills.
- **The New Project window's Skills box.** The same cards, set to what the chosen type starts with. What is switched on when you press **Create** is what the project gets.

The [`skill` commands](cli-reference.md#skills-rss-collection) do the same from the command line.

RS also installs some skills by itself, with a project's type: `/rs-mode`, `/rs-test` and `/rs-style`, for example, which switch a session's [working mode, test policy and writing style](working-mode.md). They are listed after the others, greyed, and cannot be switched off.

## When a change reaches the agent

- **A running project:** at once, for sessions started from then on. A session that is already running keeps the skills it started with. Nothing restarts.
- **A stopped project:** at its next start.

A project last updated before RS had skills gets them when you change its skills while it runs, or at its next [Update](after-updating.md). The same holds for a skill RS has added since.

## A skill that needs something

A skill can need an MCP server. The paper check needs Aldine, the [shared LaTeX editor](../architecture/Aldine.md). You can switch such a skill on at any time. While the project's own agent is not connected to the server, the skill waits: the project keeps it on, and the agent does not have it.

The browser shows a waiting skill in amber:

- **⚙ → Skills:** the card is amber and says what the skill waits for. A card that is off says what the skill needs.
- **Host → Skills:** in the list that the number of projects opens, a project where the skill waits is amber and says so. Rest the pointer on the number to read how many of the projects wait.
- **The New Project window:** the card is amber while the server the skill needs is not ticked under **Extensions & MCPs**.

To deliver the paper check, connect the project's agent to Aldine:

1. Turn Aldine on under Services → Aldine, if it is not on yet.
2. In the project's ⚙ → Sharing & MCP, or on Services → MCP, switch `aldine` on for the project's agent. For a new project, tick it under **Extensions & MCPs** in the New Project window.

A running project's agent then has the skill in its next session, and a stopped project's agent has it after the next start. When you disconnect Aldine, the skill is taken away and waits again.

## When a skill cannot be switched on

If the agent's skill folder already has a folder with the skill's name, one that you or an agent made, RS leaves that folder alone. The switch goes back to off and the card shows an error that names the folder. Rename or remove the folder in the project, then switch the skill on again. In a project that is created or started with the skill on, the same thing is a warning.

## Your own skills

A skill you add joins the collection beside RS's own, for the whole installation. On Host → Skills it is a row in its group, marked **yours**, with the same project and project-type badges as RS's skills, and with **Edit** and **Remove**. In every project's ⚙ → Skills and in the New Project window it is a card like the others. A new skill is on in no project and for no project type.

**Add Skill**, at the top of Host → Skills, opens a form:

| Field | What it holds |
|---|---|
| Name | Lowercase words joined by hyphens, as in `lab-notes`, at most 64 characters. The name is the command: `/lab-notes` in Claude Code, `/skill:lab-notes` in pi |
| Group | Development, Research or General: where the skill is listed |
| Description | One line that says what the skill does and when to use it. The agent reads it to decide whether a request fits the skill |
| Only when I type it | Ticked, only you can start the skill. Not ticked, the agent may also start it by itself |
| Instructions | What the agent will follow. RS writes the skill's front matter from the other fields, so begin with the instructions; a text that begins with a front matter (a line `---`) is refused |

Some names are refused: those of the skills RS ships, `harness`, `ok` and `ok-ingest`, and every name that begins with `rs-` or `earned-`. A save under the name of a skill of yours replaces that skill.

**Edit** opens the same form with everything but the name. To rename a skill, add it under the new name and remove the old one. An edit reaches a project that has the skill on at the project's next start, or at its next change of skills. A running project keeps the text it has until then.

**Remove** asks first. It is refused while a project has the skill on, and the refusal names the projects: switch the skill off there, then remove it.

If the stored file of one of your skills is damaged, Host → Skills says so at the top and names the skill. Until that is put right, none of your skills is listed, no skill can be switched on or off in any project, and no project of a type that can have skills can be created. **Remove** beside the message removes the damaged skill, unless a project has it on. Saving it again with **Add Skill** under the same name replaces it, and works in both cases.

## Which projects cannot have skills

A project type without its own inner Docker, such as `sandbox`, cannot have skills from the collection: RS does not install its agent files there. Its ⚙ → Skills says so, Host → Skills does not list it, and its New Project window has no Skills box. [Workflows](workflows.md) shows which types have an inner Docker. A project's boxes do not get skills from the collection either; a zotero box has the paper check with its type.

A project made from one of the two suggested skill repositories (New Project → **From a Git repository**) starts with that repository's skills loaded, in Claude Code and in pi. They are links in the workspace's `.claude/skills/` and `.pi/skills/`; delete a link there to drop a skill.

How RS keeps the skills in step is described in [The skill collection](../architecture/Projects.md#the-skill-collection).
