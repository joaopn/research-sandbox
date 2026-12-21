// RS's hooks around the tool calls of a search that runs on pi, for what a
// search on Claude Code has without them:
//
//   - the Agent KB's hook, as Claude Code's PreToolUse hook
//     (rs-kb-hook.json), with the same script deciding (kb_hook.py, given the
//     call as JSON on stdin). A deny stops the call, its reason the call's
//     result; notes that come with a go-ahead are added to that call's result;
//   - long results whole: pi cuts the middle out of a tool server's text past
//     20 KB and saves the full text to a file, which the searcher has no tool
//     to read. The full text is put back, up to RESULT_MAX_CHARS.
//
// A failure here never stops a call or changes its result (pi blocks a call
// whose handler throws, so nothing here throws).
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";

// The tools the hook is called for (rs-kb-hook.json's matcher — MIRROR).
const OPENS_A_PAGE =
	/^mcp__(plain|browser|stealth)(_[1-9][0-9]*)?__(fetch_page|browser_navigate|browser_tabs)$/;

// The longest result given whole, in characters: what Claude Code gives its
// searcher, 25,000 tokens (MAX_MCP_OUTPUT_TOKENS, its default), at the 3
// characters a token of dense text (tools.py REPLY_MAX_CHARS), which most long
// results are (page snapshots, JSON records). A longer one stays as pi cut
// it, its start and its end. At half, a long page's snapshot loses its middle
// again; at ten times, one result can fill a model's whole context.
const RESULT_MAX_CHARS = 75_000;

// A result's content with the full text in place of the text pi cut. pi names
// the file in the result's details (never read from the text, which a page can
// write); the file holds every text block of the result, joined, and pi put
// one text block in their place, so that one goes and the other blocks stay.
function whole(event: any): any[] {
	const path = event.details?.fullOutputPath;
	if (typeof path !== "string") return event.content;
	try {
		const text = readFileSync(path, "utf8");
		if (text.length > RESULT_MAX_CHARS) return event.content;
		return [{ type: "text", text }, ...event.content.filter((b: any) => b.type !== "text")];
	} catch {
		return event.content; // as pi cut it
	}
}

export default function (pi: any) {
	const notes = new Map<string, string>();
	pi.on("tool_call", (event: any) => {
		if (!OPENS_A_PAGE.test(event.toolName)) return;
		try {
			const r = spawnSync("/usr/local/bin/python3", ["-I", "/opt/rs-search-agent/kb_hook.py"], {
				input: JSON.stringify({ tool_name: event.toolName, tool_input: event.input }),
				encoding: "utf8",
			});
			if (r.status !== 0 || !r.stdout) return;
			const answer = JSON.parse(r.stdout).hookSpecificOutput;
			if (answer.permissionDecision === "deny") {
				return { block: true, reason: answer.permissionDecisionReason };
			}
			if (answer.additionalContext) notes.set(event.toolCallId, answer.additionalContext);
		} catch {
			// the call goes ahead with nothing added
		}
	});
	pi.on("tool_result", (event: any) => {
		const content = whole(event);
		const text = notes.get(event.toolCallId);
		notes.delete(event.toolCallId);
		if (text !== undefined) return { content: [...content, { type: "text", text }] };
		if (content !== event.content) return { content };
	});
}
