---
name: rs-style
description: Switch this session's writing style — {{RS_STYLE_PHRASE}}. Only when the user asks for it.
argument-hint: "{{RS_STYLE_HINT}}"
disable-model-invocation: true
---

# Switch the writing style

The user asked to switch this session's writing style. The requested style is: $ARGUMENTS

(If the line above shows a placeholder instead of a style, the style is in the user's words that follow this text.)

- **none** — drop the writing style: from now on write what the user reads as you would with no style set.
{{RS_STYLE_BULLETS}}
If no style was given, or it is not one of these {{RS_STYLE_COUNT}}, ask the user which one they want.

Apply the new style from your next reply. A style sets how you write what the user reads: your replies, reports, write-ups and notes. It does not constrain your reasoning, your code, or text whose shape something else prescribes, such as a commit message, an issue template or a file format. The switch lasts for this session only. The style new sessions start on is a project setting the user changes in RS; never try to change it yourself. Where the project's own instructions prescribe a way of writing, they still win.
