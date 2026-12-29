// rs-track for pi
//
// Tells the project's tracking service what a pi session does, as Claude Code's
// hooks do for Claude Code: the session starts (session_start), a turn starts
// (agent_start), a turn ends (agent_end), the session ends (session_shutdown).
// Each moment is handed to the poster program `rs-track-hook` as
//   rs-track-hook pi <event> --session <id> [--file <path>] --cwd <folder> --pid <pi's pid>
// with the session's id and file from pi's session manager and pi's own
// process id (the service keeps the process, to tell a session that still runs
// from one that ended without saying so).
//
// - The poster lives at /usr/local/lib/rs/track/rs-track-hook; RS_TRACK_HOOK
//   names another one (tests, runs outside a project). It honours
//   RS_TRACK_PORT itself.
// - The session's start is the one post waited for: the service answers it
//   with what the session holds and works on, and the poster prints
//   {"line": ..., "text": ...}. The line is shown to the user through pi's
//   notification; the text is handed to pi as a hidden message before the
//   agent's first run, and again after every compaction (the start is posted
//   again then, as Claude Code's start hook runs again after one), as
//   rs-memory.ts does for the memory tool: a compaction inside a run (or one
//   pi retries after) is steered in before the next model call, any other is
//   answered at the next run. The wait is bounded by the poster's own
//   deadline; when the service does not answer in time the poster fails, the
//   user is told once that this session's work is not being recorded, and
//   the session starts without the text.
// - The turns are posted without waiting. The session's end is started
//   synchronously and detached (`setsid -f`): pi may already be dying when
//   its window closes, and a spawn from an asynchronous handler never happens
//   then (measured for RS's activity recorder, as rs-memory.ts notes).
// - A post that fails is told once, through pi's notification; it never stops
//   the agent, and nothing here ever throws into pi.
// - Helpers are not told from here: the service finds a session's helpers in
//   the session's own files. So it stands down at once inside a background
//   helper (PI_SUBAGENT_CHILD, where pi loads a discovered extension), and
//   under the marker of a check's run (RS_TRACK_CHECK), which is not a session;
//   and it posts nothing for a session whose own file is a child's.
// - rs-role's own pi session (its PI_SUBAGENT_CHILD, with RS_TRACK_FOR) only
//   launches a helper for another session, and is none of the record: its end
//   alone is told, by which the service ends that helper.
// - Waking: the service writes the number of the latest event recorded for
//   the session (a check of a finding it raised ended) into the session's
//   own file `wake/pi-<session id>` under its data folder (RS_TRACK_DATA_DIR
//   names another data folder than /workspace/.rs/track), and removes it
//   once the session has seen it (its next rs-track call). The extension
//   watches the `wake/` folder for that file's name and looks at the file
//   once every WAKE_LOOK_MS as well (a folder that is not there yet cannot be
//   watched; the look still works), and once at the session's start, for
//   what was recorded while pi was closed. When the file names a number newer
//   than the last it woke for, it sends pi one message that starts a turn:
//   that something was recorded and to run `rs-track news`. Where waking
//   fails nothing is sent; the session is told at its next call.
//
// The functions above `export default` are pure and tested on their own.

import { spawn, spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

export const HOOK = "/usr/local/lib/rs/track/rs-track-hook";
export const MESSAGE_TYPE = "rs-track";

// These mirror the service's own (store.py: DATA_DIR; service.py: WAKE_DIR,
// WAKE_ID_CHARS, wake_name) and rs-track-wake's text for Claude Code.
export const DATA_DIR = "/workspace/.rs/track";
export const WAKE_DIR = "wake";
export const WAKE_MESSAGE_TYPE = "rs-track-wake";
export const WAKE_TEXT =
	"Something was recorded for this session in the research record: run rs-track news to read it.";
// How often the session's wake file is looked at besides the folder's watch.
// The watch alone misses a file while the folder does not exist yet (the
// service makes it at its first wake) and can drop events; the look is the
// floor of how late a wake starts its turn. One second was what the
// measurement used, a turn starting within a second of the write: at half
// the value nothing a person waits on gets faster, at ten times a wake can
// lag ten seconds behind the outcome. A look is one small file read.
export const WAKE_LOOK_MS = 1000;

export function wakeFile(env: Record<string, string | undefined>, session: string): string | undefined {
	if (!session || !/^[A-Za-z0-9._-]+$/.test(session)) return undefined;
	return path.join(env.RS_TRACK_DATA_DIR || DATA_DIR, WAKE_DIR, `pi-${session}`);
}

// The wake logic: given what the session's wake file holds now (undefined when
// there is none) and the last number this session woke for, the number to wake
// for, or undefined: never inside a helper or a check, never twice for one
// number, never for an older one.
export function nextWake(env: Record<string, string | undefined>, last: number, held: string | undefined): number | undefined {
	if (standsDown(env) || held === undefined) return undefined;
	const t = held.trim();
	if (!/^[0-9]+$/.test(t)) return undefined;
	const n = Number(t);
	return n > last ? n : undefined;
}

// A child's own file has the shape the service reads a helper's file by:
// `<session file without its ending>/<run id>/run-<n>/session.jsonl`. pi runs
// a foreground child in the parent's process, without PI_SUBAGENT_CHILD, so
// the file is what tells such a child, should pi load the extension there.
export function standsDown(env: Record<string, string | undefined>, file: string = ""): boolean {
	const parts = (file || "").split("/");
	const child = parts.length >= 2 && parts[parts.length - 1] === "session.jsonl"
		&& parts[parts.length - 2].startsWith("run-");
	return Boolean(env.PI_SUBAGENT_CHILD) || Boolean(env.RS_TRACK_CHECK) || child;
}

export function onlyLaunches(env: Record<string, string | undefined>): boolean {
	return env.PI_SUBAGENT_CHILD === "rs-role" && Boolean(env.RS_TRACK_FOR);
}

export function hookPath(env: Record<string, string | undefined>): string {
	return env.RS_TRACK_HOOK || HOOK;
}

export function hookArgs(event: string, session: string, file: string, cwd: string, pid: number): string[] {
	const args = ["pi", event, "--session", session];
	if (file) args.push("--file", file);
	if (cwd) args.push("--cwd", cwd);
	args.push("--pid", String(pid));
	return args;
}

// The poster's output at a session's start: the line for the user and the
// text for the model; undefined when it is not the poster's JSON object.
export function startParts(output: string): { line: string; text: string } | undefined {
	try {
		const o = JSON.parse(output);
		if (o && typeof o === "object" && !Array.isArray(o) && typeof o.text === "string") {
			return { line: typeof o.line === "string" ? o.line : "", text: o.text };
		}
	} catch { /* not the poster's answer */ }
	return undefined;
}

// The hidden message a run starts with, or undefined when there is no text.
export function startMessage(text: string): { customType: string; content: string; display: boolean } | undefined {
	const t = text.trim();
	return t ? { customType: MESSAGE_TYPE, content: t, display: false } : undefined;
}

function text(f: () => unknown): string {
	try {
		const v = f();
		return typeof v === "string" ? v : "";
	} catch {
		return "";
	}
}

export default function (pi: any) {
	const launches = onlyLaunches(process.env);
	if (standsDown(process.env, "") && !launches) return;
	const isChild = (ctx: any) => !launches && standsDown(process.env, text(() => ctx?.sessionManager?.getSessionFile?.()));
	const hook = hookPath(process.env);
	let told = false;
	const tell = (ctx: any, why: string) => {
		if (told) return;
		told = true;
		try {
			ctx?.ui?.notify?.(`rs-track: this session's work is not being recorded (${why.trim()}).`, "warning");
		} catch { /* never into pi */ }
	};
	const argsFor = (event: string, ctx: any): string[] | undefined => {
		const session = text(() => ctx?.sessionManager?.getSessionId?.());
		if (!session) return undefined;
		const file = text(() => ctx?.sessionManager?.getSessionFile?.());
		const cwd = text(() => ctx?.cwd) || text(() => process.cwd());
		return hookArgs(event, session, file, cwd, process.pid);
	};
	const post = (event: string, ctx: any) => {
		try {
			if (isChild(ctx)) return;
			const args = argsFor(event, ctx);
			if (!args) return tell(ctx, `pi gave no session id at ${event}`);
			const child = spawn(hook, args, { stdio: ["ignore", "ignore", "pipe"] });
			let err = "";
			child.stderr?.on("data", (d: Buffer) => { err += d.toString(); });
			child.on("error", (e: Error) => tell(ctx, `${hook} could not be started: ${e.message}`));
			child.on("close", (code: number | null) => {
				if (code !== 0) tell(ctx, err || `${hook} ended with ${code}`);
			});
		} catch (e: any) {
			tell(ctx, String(e?.message ?? e));
		}
	};
	const ended = (ctx: any) => {
		try {
			if (isChild(ctx)) return;
			const args = argsFor("session-end", ctx);
			if (!args) return tell(ctx, "pi gave no session id at session-end");
			const r = spawnSync("setsid", ["-f", hook, ...args], { stdio: "ignore" });
			if (r.error || r.status !== 0) tell(ctx, `${hook} could not be started at the session's end`);
		} catch { /* never into pi */ }
	};
	if (launches) {
		pi.on("session_shutdown", (_e: any, ctx: any) => ended(ctx));
		return;
	}
	// The start, waited for: its text, or undefined when the post failed (told).
	const started = (ctx: any): string | undefined => {
		try {
			if (isChild(ctx)) return undefined;	// a child's start is not a session's: nothing is posted, no text
			const args = argsFor("session-start", ctx);
			if (!args) { tell(ctx, "pi gave no session id at session-start"); return undefined; }
			const r = spawnSync(hook, args, { encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] });
			if (r.error) { tell(ctx, `${hook} could not be started: ${r.error.message}`); return undefined; }
			if (r.status !== 0) { tell(ctx, r.stderr || `${hook} ended with ${r.status}`); return undefined; }
			const parts = startParts(r.stdout ?? "");
			if (!parts) { tell(ctx, `${hook} gave no start text`); return undefined; }
			if (parts.line) ctx?.ui?.notify?.(parts.line, "info");
			return parts.text;
		} catch (e: any) {
			tell(ctx, String(e?.message ?? e));
			return undefined;
		}
	};
	let startText: string | undefined = undefined;
	let pending = false;
	let inRun = false;
	pi.on("session_start", (_e: any, ctx: any) => {
		startText = started(ctx);
		pending = startText !== undefined;
		wakeBegin(ctx);
	});
	pi.on("session_compact", (e: any, ctx: any) => {
		startText = undefined;
		if (!inRun && e?.willRetry !== true) { pending = true; return; }
		pending = false;
		try {
			const t = started(ctx);
			const message = t === undefined ? undefined : startMessage(t);
			if (message) pi.sendMessage(message, { deliverAs: "steer" });
		} catch { /* never into pi */ }
	});
	pi.on("before_agent_start", (_e: any, ctx: any) => {
		if (!pending) return undefined;
		pending = false;
		try {
			const t = startText !== undefined ? startText : started(ctx);
			startText = undefined;
			const message = t === undefined ? undefined : startMessage(t);
			return message ? { message } : undefined;
		} catch {
			return undefined;
		}
	});
	pi.on("agent_start", (_e: any, ctx: any) => { inRun = true; post("turn-start", ctx); });
	pi.on("agent_end", (_e: any, ctx: any) => { inRun = false; post("turn-end", ctx); });
	// Waking: the session's own file, watched through its folder and looked at.
	let wakeLast = 0;
	let wakePath: string | undefined = undefined;
	let wakeWatch: fs.FSWatcher | undefined = undefined;
	let wakeTimer: ReturnType<typeof setInterval> | undefined = undefined;
	const wakeLook = () => {
		try {
			if (!wakePath) return;
			let held: string | undefined = undefined;
			try { held = fs.readFileSync(wakePath, "utf8"); } catch { held = undefined; }
			const n = nextWake(process.env, wakeLast, held);
			if (n === undefined) return;
			wakeLast = n;
			pi.sendMessage({ customType: WAKE_MESSAGE_TYPE, content: WAKE_TEXT, display: true },
				{ triggerTurn: true, deliverAs: "followUp" });
		} catch { /* never into pi: the session is told at its next call */ }
	};
	const wakeStop = () => {
		try { wakeWatch?.close(); } catch { /* never into pi */ }
		if (wakeTimer) clearInterval(wakeTimer);
		wakeWatch = undefined;
		wakeTimer = undefined;
	};
	const wakeBegin = (ctx: any) => {
		try {
			wakeStop();
			if (isChild(ctx)) return;      // a helper told by its own file: no watch, no timer
			const p = wakeFile(process.env, text(() => ctx?.sessionManager?.getSessionId?.()));
			if (p !== wakePath) wakeLast = 0;       // another session: its own numbers
			wakePath = p;
			if (!wakePath) return;
			const name = path.basename(wakePath);
			try {
				wakeWatch = fs.watch(path.dirname(wakePath), (_ev, f) => { if (f === name) wakeLook(); });
				wakeWatch.on("error", () => { /* the look goes on */ });
				wakeWatch.unref?.();
			} catch { wakeWatch = undefined; /* no folder yet: the look goes on */ }
			wakeTimer = setInterval(wakeLook, WAKE_LOOK_MS);
			wakeTimer.unref?.();        // neither keeps pi from ending
			wakeLook();
		} catch { /* never into pi */ }
	};
	pi.on("session_shutdown", (_e: any, ctx: any) => {
		wakeStop();
		ended(ctx);
	});
}
