// rs-ask: the question picker for pi, the shape of Claude Code's AskUserQuestion.
//
// Registers the tool `ask_user_question`: 1 to 4 questions, each with 2 to 4
// options, answered in the terminal. Every question also takes free typed text
// ("Other") and a short note; a multiSelect question takes several options.
// Not named in pi's settings: rs-rules.ts, its neighbour in the pi download,
// loads it at session start, only where RS's installer asked for it and only in
// the terminal session the user talks to.
//
// Adapted from the example `questionnaire.ts` of pi
// (https://github.com/earendil-works/pi, packages/coding-agent/examples/extensions),
// which is under this licence:
//
//   MIT License
//
//   Copyright (c) 2026 Earendil Inc.
//
//   Permission is hereby granted, free of charge, to any person obtaining a copy
//   of this software and associated documentation files (the "Software"), to deal
//   in the Software without restriction, including without limitation the rights
//   to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
//   copies of the Software, and to permit persons to whom the Software is
//   furnished to do so, subject to the following conditions:
//
//   The above copyright notice and this permission notice shall be included in all
//   copies or substantial portions of the Software.
//
//   THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
//   IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
//   FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
//   AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
//   LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
//   OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
//   SOFTWARE.

import { type ExtensionAPI, getMarkdownTheme, type Theme } from "@earendil-works/pi-coding-agent";
import { Editor, type EditorTheme, Key, Markdown, matchesKey, Text, visibleWidth, wrapTextWithAnsi } from "@earendil-works/pi-tui";
import { type Static, Type } from "typebox";

// The limits of Claude Code's AskUserQuestion. A header is a tag in the tab bar:
// four of the longest one and the submit tab still fit on one line of 100 columns.
const MAX_QUESTIONS = 4;
const MIN_OPTIONS = 2;
const MAX_OPTIONS = 4;
const MAX_HEADER_CHARS = 12;

// A preview sits beside the options when both fit, else below them. The options
// get 40 columns, enough for a label on one line and a description on two or
// three; the preview needs 60, below which common code lines start to wrap.
const OPTIONS_COLUMNS = 40;
const PREVIEW_MIN_COLUMNS = 60;
const PREVIEW_RULE = " │ ";
const PREVIEW_BESIDE_MIN_WIDTH = OPTIONS_COLUMNS + PREVIEW_RULE.length + PREVIEW_MIN_COLUMNS;

// The lines pi keeps under the picker (its footer: folder, usage, extension
// status) and one spare. A preview is cut so that the picker and these fit on
// the screen; uncut, a long one would push the question and options off it.
const ROWS_BELOW_PICKER = 4;

const Params = Type.Object({
  questions: Type.Array(
    Type.Object({
      question: Type.String({ description: "The full question" }),
      header: Type.String({ maxLength: MAX_HEADER_CHARS, description: `Short tag for the tab bar, at most ${MAX_HEADER_CHARS} characters` }),
      multiSelect: Type.Optional(Type.Boolean({ description: "Let the user tick several options (default false)" })),
      options: Type.Array(
        Type.Object({
          label: Type.String({ description: "The choice, in a few words" }),
          description: Type.String({ description: "What it means or costs" }),
          preview: Type.Optional(Type.String({ description: "Text or markdown shown while the option is focused; single-select only" })),
        }),
        { minItems: MIN_OPTIONS, maxItems: MAX_OPTIONS },
      ),
    }),
    { minItems: 1, maxItems: MAX_QUESTIONS },
  ),
});

type Question = Static<typeof Params>["questions"][number];

interface Answer {
  question: string;
  header: string;
  selected: string[]; // labels of the chosen options
  other?: string; // the text typed under "Other"
  note?: string;
}

interface AskResult {
  questions: Question[];
  answers: Answer[];
  cancelled: boolean;
}

// What the user has entered for one question so far.
interface Entry {
  chosen: Set<number>;
  other: string;
  note: string;
  cursor: number;
}

const isAnswered = (e: Entry) => e.chosen.size > 0 || e.other !== "";

function toAnswer(q: Question, e: Entry): Answer {
  return {
    question: q.question,
    header: q.header,
    selected: q.options.filter((_, i) => e.chosen.has(i)).map((o) => o.label),
    ...(e.other && { other: e.other }),
    ...(e.note && { note: e.note }),
  };
}

function answerForModel(a: Answer): string {
  const lines = [`Question: ${a.question}`];
  if (a.selected.length > 0) lines.push(`Selected: ${a.selected.map((l) => JSON.stringify(l)).join(", ")}`);
  if (a.other) lines.push(`Typed by the user: ${a.other}`);
  if (a.note) lines.push(`Note from the user: ${a.note}`);
  return lines.join("\n");
}

// One answer on one line, for the submit tab and the transcript.
function answerLine(a: Answer, theme: Theme): string {
  const flat = (s: string) => s.replace(/\s+/g, " ");
  const parts = a.selected.map(flat);
  if (a.other) parts.push(theme.fg("muted", "(wrote) ") + flat(a.other));
  const note = a.note ? theme.fg("muted", ` (note: ${flat(a.note)})`) : "";
  return `${theme.fg("accent", a.header)}: ${parts.join(", ")}${note}`;
}

export default function rsAsk(pi: ExtensionAPI) {
  pi.registerTool({
    name: "ask_user_question",
    label: "Ask user",
    description:
      "Ask the user 1 to 4 multiple-choice questions and wait for the answers. Use it when you are blocked on a decision that is theirs: " +
      "a requirement, a preference, a choice between approaches. Not for what you can find out yourself or settle with a sensible default. " +
      'Put a recommended option first and end its label with "(Recommended)". Use multiSelect when the choices are not exclusive, and ' +
      'previews to compare concrete things such as layouts or snippets. The user can always type another answer: never list an "Other" option.',
    parameters: Params,
    // Two calls in one reply ask one after the other, in the order written.
    executionMode: "sequential",

    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      if (ctx.mode !== "tui") {
        return {
          content: [{ type: "text", text: "Error: UI not available (running in non-interactive mode). Ask the user in prose instead." }],
          details: undefined,
        };
      }
      const { questions } = params;
      const isMulti = questions.length > 1;
      const submitTab = questions.length;

      const result = await ctx.ui.custom<AskResult>((tui, theme, _kb, done) => {
        let tab = 0;
        // What the text editor is open for, if it is.
        let typing: "other" | "note" | null = null;
        const entries: Entry[] = questions.map(() => ({ chosen: new Set(), other: "", note: "", cursor: 0 }));
        const previews = questions.map((q) =>
          q.options.map((o) => (o.preview && !q.multiSelect ? new Markdown(o.preview, 0, 0, getMarkdownTheme()) : undefined)),
        );

        const editorTheme: EditorTheme = {
          borderColor: (s) => theme.fg("accent", s),
          selectList: {
            selectedPrefix: (t) => theme.fg("accent", t),
            selectedText: (t) => theme.fg("accent", t),
            description: (t) => theme.fg("muted", t),
            scrollInfo: (t) => theme.fg("dim", t),
            noMatch: (t) => theme.fg("warning", t),
          },
        };
        const editor = new Editor(tui, editorTheme);

        const allAnswered = () => entries.every(isAnswered);

        function submit(cancelled: boolean) {
          done({ questions, answers: cancelled ? [] : questions.map((q, i) => toAnswer(q, entries[i])), cancelled });
        }

        function advance() {
          if (isMulti) tab++;
          else submit(false);
        }

        function openEditor(what: "other" | "note") {
          typing = what;
          editor.setText(entries[tab][what]);
        }

        // Empty text takes the typed answer or the note back.
        editor.onSubmit = (value) => {
          if (!typing) return;
          const what = typing;
          const entry = entries[tab];
          const text = value.trim();
          entry[what] = text;
          typing = null;
          if (what === "note" || !text) return;
          if (questions[tab].multiSelect) {
            entry.cursor++; // to the row that confirms
          } else {
            entry.chosen.clear();
            advance();
          }
        };

        function handleKey(data: string) {
          if (typing) {
            if (matchesKey(data, Key.escape)) {
              typing = null;
              editor.setText("");
            } else {
              editor.handleInput(data);
            }
            return;
          }
          if (matchesKey(data, Key.escape)) {
            submit(true);
            return;
          }
          if (isMulti) {
            const tabs = questions.length + 1; // the questions and Submit
            if (matchesKey(data, Key.tab) || matchesKey(data, Key.right)) {
              tab = (tab + 1) % tabs;
              return;
            }
            if (matchesKey(data, Key.shift("tab")) || matchesKey(data, Key.left)) {
              tab = (tab - 1 + tabs) % tabs;
              return;
            }
          }
          if (tab === submitTab) {
            if (matchesKey(data, Key.enter) && allAnswered()) submit(false);
            return;
          }

          // The rows: the options, "Other", and for multiSelect the one that confirms.
          const q = questions[tab];
          const entry = entries[tab];
          const otherRow = q.options.length;
          const lastRow = q.multiSelect ? otherRow + 1 : otherRow;
          if (matchesKey(data, Key.up)) {
            entry.cursor = Math.max(0, entry.cursor - 1);
          } else if (matchesKey(data, Key.down)) {
            entry.cursor = Math.min(lastRow, entry.cursor + 1);
          } else if (matchesKey(data, "n")) {
            openEditor("note");
          } else if (matchesKey(data, Key.enter) || (q.multiSelect && matchesKey(data, Key.space))) {
            if (entry.cursor === otherRow) {
              openEditor("other");
            } else if (entry.cursor > otherRow) {
              if (isAnswered(entry)) advance();
            } else if (q.multiSelect) {
              if (!entry.chosen.delete(entry.cursor)) entry.chosen.add(entry.cursor);
            } else {
              entry.chosen = new Set([entry.cursor]);
              entry.other = "";
              advance();
            }
          }
        }

        // Wrapped to `width`, the prefix on the first line, the rest indented to it.
        // Each line is styled by itself, so no colour runs into what stands beside it.
        function wrapped(prefix: string, text: string, width: number, style: (s: string) => string = (s) => s): string[] {
          const indent = visibleWidth(prefix);
          if (indent >= width) return wrapTextWithAnsi(text, width).map(style);
          return wrapTextWithAnsi(text, width - indent).map((line, i) => (i === 0 ? prefix : " ".repeat(indent)) + style(line));
        }

        function tabBar(width: number): string[] {
          const cell = (text: string, active: boolean, color: "success" | "muted" | "dim") =>
            active ? theme.bg("selectedBg", theme.fg("text", text)) : theme.fg(color, text);
          const cells = questions.map((q, i) => {
            const answered = isAnswered(entries[i]);
            return cell(` ${answered ? "■" : "□"} ${q.header} `, i === tab, answered ? "success" : "muted");
          });
          cells.push(cell(" ✓ Submit ", tab === submitTab, allAnswered() ? "success" : "dim"));
          return wrapped(" ", `← ${cells.join(" ")} →`, width);
        }

        function optionRows(q: Question, entry: Entry, width: number): string[] {
          const lines: string[] = [];
          const row = (i: number, text: string, description?: string) => {
            const focused = i === entry.cursor;
            const prefix = focused ? theme.fg("accent", "> ") : "  ";
            lines.push(...wrapped(prefix, text, width, (s) => theme.fg(focused ? "accent" : "text", s)));
            if (description) lines.push(...wrapped("     ", description, width, (s) => theme.fg("muted", s)));
          };
          const label = (i: number, text: string, chosen: boolean) =>
            q.multiSelect ? `${i + 1}. [${chosen ? "✓" : " "}] ${text}` : `${i + 1}. ${text}${chosen ? " ✓" : ""}`;
          q.options.forEach((o, i) => row(i, label(i, o.label, entry.chosen.has(i)), o.description));
          const otherRow = q.options.length;
          row(otherRow, label(otherRow, "Other (type your answer)", entry.other !== ""), entry.other);
          if (q.multiSelect) {
            row(otherRow + 1, `${isMulti ? "Next" : "Submit"}${isAnswered(entry) ? "" : " (choose at least one first)"}`);
          }
          return lines;
        }

        // The preview's lines, cut to `rows`.
        function previewRows(preview: Markdown, width: number, rows: number): string[] {
          const lines = preview.render(width);
          if (lines.length <= rows) return lines;
          const kept = Math.max(0, rows - 1);
          return [...lines.slice(0, kept), ...wrapped("", `… ${lines.length - kept} more lines`, width, (s) => theme.fg("dim", s))];
        }

        function questionTab(width: number, rowsTaken: number): string[] {
          const q = questions[tab];
          const entry = entries[tab];
          const head = [...wrapped(" ", q.question, width, (s) => theme.fg("text", s)), ""];
          const tail: string[] = [];
          if (entry.note && typing !== "note") {
            tail.push("", ...wrapped(theme.fg("muted", " Note: "), entry.note, width));
          }
          if (typing) {
            tail.push("", ...wrapped(" ", typing === "note" ? "Your note:" : "Your answer:", width, (s) => theme.fg("muted", s)));
            tail.push(...editor.render(Math.max(1, width - 2)).map((line) => ` ${line}`));
          }

          const preview = previews[tab][entry.cursor];
          if (!preview) return [...head, ...optionRows(q, entry, width), ...tail];
          const rowsFree = tui.terminal.rows - ROWS_BELOW_PICKER - rowsTaken - head.length - tail.length;
          if (width < PREVIEW_BESIDE_MIN_WIDTH) {
            const options = optionRows(q, entry, width);
            return [...head, ...options, "", ...previewRows(preview, width, rowsFree - options.length - 1), ...tail];
          }
          const options = optionRows(q, entry, OPTIONS_COLUMNS);
          const beside = previewRows(preview, width - OPTIONS_COLUMNS - PREVIEW_RULE.length, Math.max(rowsFree, options.length));
          const body: string[] = [];
          for (let i = 0; i < Math.max(options.length, beside.length); i++) {
            const left = options[i] ?? "";
            body.push(left + " ".repeat(OPTIONS_COLUMNS - visibleWidth(left)) + theme.fg("dim", PREVIEW_RULE) + (beside[i] ?? ""));
          }
          return [...head, ...body, ...tail];
        }

        function submitTabRows(width: number): string[] {
          const lines = [...wrapped(" ", theme.bold("Ready to submit"), width, (s) => theme.fg("accent", s)), ""];
          questions.forEach((q, i) => {
            if (isAnswered(entries[i])) lines.push(...wrapped(" ", answerLine(toAnswer(q, entries[i]), theme), width));
          });
          const missing = questions.filter((_, i) => !isAnswered(entries[i])).map((q) => q.header);
          lines.push("");
          if (missing.length === 0) lines.push(...wrapped(" ", "Press Enter to submit", width, (s) => theme.fg("success", s)));
          else lines.push(...wrapped(" ", `Unanswered: ${missing.join(", ")}`, width, (s) => theme.fg("warning", s)));
          return lines;
        }

        function help(): string {
          if (typing) return "Enter save • Shift+Enter new line • Esc back";
          const move = isMulti ? "Tab/←→ switch question • " : "";
          if (tab === submitTab) return `${move}Esc cancel`;
          return `${move}↑↓ move • ${questions[tab].multiSelect ? "Space/Enter tick" : "Enter choose"} • n note • Esc cancel`;
        }

        function render(width: number): string[] {
          const border = theme.fg("accent", "─".repeat(width));
          const top = isMulti ? [border, ...tabBar(width), ""] : [border];
          const bottom = ["", ...wrapped(" ", help(), width, (s) => theme.fg("dim", s)), border];
          const middle = tab === submitTab ? submitTabRows(width) : questionTab(width, top.length + bottom.length);
          return [...top, ...middle, ...bottom];
        }

        return {
          render,
          invalidate: () => {
            for (const preview of previews.flat()) preview?.invalidate();
          },
          handleInput: (data: string) => {
            handleKey(data);
            tui.requestRender();
          },
          // Passed on to the editor, which places the terminal's cursor for input methods.
          get focused() {
            return editor.focused;
          },
          set focused(value: boolean) {
            editor.focused = value;
          },
        };
      });

      const text = result.cancelled ? "The user declined to answer." : result.answers.map(answerForModel).join("\n\n");
      return { content: [{ type: "text", text }], details: result };
    },

    renderCall(args, theme) {
      // The arguments are incomplete while the model is still writing them.
      const headers = (Array.isArray(args?.questions) ? args.questions : []).map((q) => q?.header).filter(Boolean);
      return new Text(theme.fg("toolTitle", theme.bold("ask_user_question")) + theme.fg("dim", ` ${headers.join(", ")}`), 0, 0);
    },

    renderResult(result, _options, theme) {
      const details = result.details as AskResult | undefined;
      // No answers: the refusal above, or pi's own error for a call it did not run.
      if (!details?.answers) {
        const first = result.content[0];
        return new Text(first?.type === "text" ? first.text : "", 0, 0);
      }
      if (details.cancelled) return new Text(theme.fg("warning", "Declined to answer"), 0, 0);
      return new Text(details.answers.map((a) => theme.fg("success", "✓ ") + answerLine(a, theme)).join("\n"), 0, 0);
    },
  });
}
