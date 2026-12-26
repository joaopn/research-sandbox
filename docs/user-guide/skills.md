---
title: Skills
parent: User guide
nav_order: 10
---
# Skills

A skill is a text that tells a project's agent how to do one kind of task. The agent reads it when the skill is used. RS keeps a collection of skills, and you choose which ones each project has.

You start a skill by typing its command in the agent's session. Claude Code and pi write it differently:

| Skill | Claude Code | pi | What it does |
|---|---|---|---|
| `ootl` | `/ootl` | `/skill:ootl` | Explains the agent's last message again, for a reader who has lost the thread |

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

A project last updated before RS had skills gets them when you change its skills while it runs, or at its next [Update](after-updating.md).

## When a skill cannot be switched on

If the agent's skill folder already has a folder with the skill's name, one that you or an agent made, RS leaves that folder alone. The switch goes back to off and the card shows an error that names the folder. Rename or remove the folder in the project, then switch the skill on again. In a project that is created or started with the skill on, the same thing is a warning.

## Which projects cannot have skills

A project type without its own inner Docker, such as `sandbox`, cannot have skills: RS does not install its agent files there. Its ⚙ → Skills says so, Host → Skills does not list it, and its New Project window has no Skills box. [Workflows](workflows.md) shows which types have an inner Docker. A project's boxes do not get skills from the collection either.

How RS keeps the skills in step is described in [The skill collection](../architecture/Projects.md#the-skill-collection).
