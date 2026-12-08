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
// - The first three moments are posted without waiting. The session's end is
//   started synchronously and detached (`setsid -f`): pi may already be dying
//   when its window closes, and a spawn from an asynchronous handler never
//   happens then (measured for RS's activity recorder, as rs-memory.ts notes).
// - A post that fails is told once, through pi's notification; it never stops
//   the agent, and nothing here ever throws into pi.
// - Helpers are not told from here: the service finds a session's helpers in
//   the session's own files. So it stands down at once inside a background
//   helper (PI_SUBAGENT_CHILD, where pi loads a discovered extension), and
//   under the marker of a check's run (RS_TRACK_CHECK), which is not a session;
//   and it posts nothing for a session whose own file is a child's.
//
// The functions above `export default` are pure and tested on their own.

import { spawn, spawnSync } from "node:child_process";

export const HOOK = "/usr/local/lib/rs/track/rs-track-hook";

// A child's own file has the shape the service reads a helper's file by:
// `<session file without its ending>/<run id>/run-<n>/session.jsonl`. pi runs
// a foreground child in the parent's process, without PI_SUBAGENT_CHILD, so
// the file is what tells such a child, should pi load the extension there.
export function standsDown(env: Record<string, string | undefined>, file: string): boolean {
	const parts = (file || "").split("/");
	const child = parts.length >= 2 && parts[parts.length - 1] === "session.jsonl"
		&& parts[parts.length - 2].startsWith("run-");
	return Boolean(env.PI_SUBAGENT_CHILD) || Boolean(env.RS_TRACK_CHECK) || child;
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

function text(f: () => unknown): string {
	try {
		const v = f();
		return typeof v === "string" ? v : "";
	} catch {
		return "";
	}
}

export default function (pi: any) {
	if (standsDown(process.env, "")) return;
	const isChild = (ctx: any) => standsDown(process.env, text(() => ctx?.sessionManager?.getSessionFile?.()));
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
	pi.on("session_start", (_e: any, ctx: any) => post("session-start", ctx));
	pi.on("agent_start", (_e: any, ctx: any) => post("turn-start", ctx));
	pi.on("agent_end", (_e: any, ctx: any) => post("turn-end", ctx));
	pi.on("session_shutdown", (_e: any, ctx: any) => {
		try {
			if (isChild(ctx)) return;
			const args = argsFor("session-end", ctx);
			if (!args) return tell(ctx, "pi gave no session id at session-end");
			const r = spawnSync("setsid", ["-f", hook, ...args], { stdio: "ignore" });
			if (r.error || r.status !== 0) tell(ctx, `${hook} could not be started at the session's end`);
		} catch { /* never into pi */ }
	});
}
