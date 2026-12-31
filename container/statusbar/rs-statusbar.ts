// rs-statusbar for pi
//
// RS's status bar, the pi twin of rs-statusbar.py (Claude Code's status line).
// RS writes this file into the agent folder's `extensions/` directory, where pi
// loads every extension by itself; removing the file turns the bar off. It
// replaces pi's footer with the chat and stats, running helpers (if any),
// then other extensions' statuses:
//
//   Fix the parser │ claude-opus-5.5 · high │ ● cache: 4m (94% cached) · $3.07 (R: 67%, W: 21%, O: 12%) │ ctx 161k/1M (7 compactions)
//
// - model, then its thinking level when the model reasons.
// - cache: time left on the prompt cache, counted from the last request or
//   cache refresh and the model's declared cache lifetime for the active
//   retention tier (amber in the last fifth, "cold" once expired), then the
//   share of all input tokens read from the cache. Without a declared lifetime
//   show time since the active model's last hit instead of guessing expiry.
// - $: the session's cost, main conversation, cache refreshes and subagents,
//   with the share spent on cache reads (R), cache writes and uncached input
//   (W) and output (O). The main conversation's split is pi's own per-reply
//   cost; subagents report only a total, so their share of the split is an
//   estimate from their token counts at the current model's prices.
// - ctx: current context, grey / yellow from 50% / red from 80% of the window,
//   then "(N compactions)" once the conversation has been compacted.
//
// The functions above `export default` are pure and tested on their own.

import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";

export interface Rates { input: number; output: number; cacheRead: number; cacheWrite: number }

export interface Stats {
	read: number; write: number; input: number; output: number;   // tokens
	r: number; w: number; o: number;                                // dollars split into shares
	total: number;                                                  // dollars, as pi reports them
	estimated: boolean;                                             // part of the split is an estimate
	compactions: number;
	lastCacheAt: number; lastHitAt: number;                        // active model only, ms
}

export interface Paint {
	dim(s: string): string; bold(s: string): string; accent(s: string): string;
	ok(s: string): string; warn(s: string): string; err(s: string): string;
}

const num = (v: unknown): number => (typeof v === "number" && Number.isFinite(v) ? v : 0);

export function emptyStats(): Stats {
	return { read: 0, write: 0, input: 0, output: 0, r: 0, w: 0, o: 0, total: 0,
		estimated: false, compactions: 0, lastCacheAt: 0, lastHitAt: 0 };
}

/** Add one usage record to the running stats. A record that carries its cost
 * split (pi's own replies and cache refreshes) adds that split; one that
 * carries only a total (a subagent's summed usage) is split by its token
 * counts weighted with `rates`. */
export function addUsage(s: Stats, usage: any, rates: Rates | undefined): void {
	if (!usage || typeof usage !== "object") return;
	const read = num(usage.cacheRead), write = num(usage.cacheWrite);
	const input = num(usage.input), output = num(usage.output);
	s.read += read; s.write += write; s.input += input; s.output += output;
	const c = usage.cost && typeof usage.cost === "object" ? usage.cost : {};
	const total = num(c.total);
	s.total += total;
	const cr = num(c.cacheRead), cw = num(c.cacheWrite) + num(c.input), co = num(c.output);
	if (cr + cw + co > 0) {
		s.r += cr; s.w += cw; s.o += co;
		return;
	}
	if (total <= 0 || !rates) return;
	const wr = read * num(rates.cacheRead);
	const ww = write * num(rates.cacheWrite) + input * num(rates.input);
	const wo = output * num(rates.output);
	const sum = wr + ww + wo;
	if (sum <= 0) return;
	s.r += total * wr / sum; s.w += total * ww / sum; s.o += total * wo / sum;
	s.estimated = true;
}

const stamp = (v: unknown): number => {
	if (typeof v === "number" && Number.isFinite(v)) return v;
	if (typeof v === "string") { const t = Date.parse(v); return Number.isFinite(t) ? t : 0; }
	return 0;
};

/** The session's stats from its entries (every entry, as pi's own footer
 * totals them); compactions are counted on `branch`, the current path. */
export function collect(entries: readonly any[], branch: readonly any[], model: ExtensionContext["model"]): Stats {
	const s = emptyStats();
	const rates = model?.cost;
	function recordCache(reply: any, at: number) {
		if (!model || reply.provider !== model.provider || reply.model !== model.id) return;
		const u = reply.usage;
		if (num(u.cacheRead) > 0) s.lastHitAt = Math.max(s.lastHitAt, at);
		if (num(u.input) + num(u.cacheRead) + num(u.cacheWrite) > 0)
			s.lastCacheAt = Math.max(s.lastCacheAt, at);
	}
	for (const e of entries) {
		if (!e || typeof e !== "object") continue;
		const m = e.message;
		if (e.type === "message" && m && m.role === "assistant" && m.usage) {
			addUsage(s, m.usage, rates);
			recordCache(m, stamp(m.timestamp) || stamp(e.timestamp));
		} else if (e.type === "message" && m && m.role === "toolResult" && m.usage) {
			addUsage(s, m.usage, rates);
		} else if (e.type === "usage" && e.usage) {
			addUsage(s, e.usage, rates);
			if (e.kind === "cache_warm") recordCache(e, stamp(e.timestamp));
		} else if ((e.type === "compaction" || e.type === "branch_summary") && e.usage) {
			addUsage(s, e.usage, rates);
		}
	}
	for (const e of branch) if (e && e.type === "compaction") s.compactions += 1;
	return s;
}

export function human(n: number): string {
	if (n >= 1e6) return `${(n / 1e6).toFixed(1).replace(/\.0$/, "")}M`;
	if (n >= 1e3) return `${Math.floor(n / 1e3)}k`;
	return `${Math.floor(n)}`;
}

export function money(x: number): string {
	return x >= 100 ? `$${Math.round(x).toLocaleString("en-US")}` : `$${x.toFixed(2)}`;
}

export function timeLeft(sec: number): string {
	if (sec >= 3600) return `${Math.floor(sec / 3600)}h${Math.floor((sec % 3600) / 60)}m`;
	if (sec >= 60) return `${Math.floor(sec / 60)}m`;
	return `${Math.floor(sec)}s`;
}

export interface BarInput {
	model?: { id?: string; name?: string; reasoning?: boolean } | undefined;
	thinking?: string | undefined;
	lifetime?: number | undefined;     // seconds the cache lives for the active tier, if declared
	now: number;                        // ms
	stats: Stats;
	ctx?: { tokens: number | null; contextWindow: number; percent: number | null } | undefined;
}

/** The bar's one line, segments joined like the Claude script's. */
export function bar(b: BarInput, p: Paint, split = true): string {
	const out: string[] = [];
	const s = b.stats;
	let seg = p.bold(p.accent(b.model?.id || b.model?.name || "no model"));
	if (b.model?.reasoning) seg += p.dim(` · ${b.thinking || "off"}`);
	out.push(seg);
	const mid: string[] = [];
	const inTotal = s.read + s.write + s.input;
	let cache = "";
	if (b.lifetime && b.lifetime > 0) {
		const left = s.lastCacheAt ? Math.floor((s.lastCacheAt + b.lifetime * 1000 - b.now) / 1000) : 0;
		if (left > 0) {
			const paint = left < b.lifetime / 5 ? p.warn : p.ok;
			cache = paint(`● cache: ${timeLeft(left)}`);
		} else {
			cache = p.err("○ cache: cold");
		}
	} else if (s.lastHitAt) {
		cache = p.dim(`cache hit ${timeLeft(Math.max(0, b.now - s.lastHitAt) / 1000)} ago`);
	}
	if (inTotal > 0) {
		const pct = `${Math.round(s.read * 100 / inTotal)}% cached`;
		cache += cache ? ` ${p.dim(`(${pct})`)}` : p.dim(pct);
	}
	if (cache) mid.push(cache);
	if (s.total > 0 || s.read + s.write + s.input + s.output > 0) {
		let c = p.dim(money(s.total));
		const tot = s.r + s.w + s.o;
		if (split && tot > 0) {
			const pct = (v: number) => Math.round(v * 100 / tot);
			c += " " + p.dim(`(R: ${pct(s.r)}%, W: ${pct(s.w)}%, O: ${pct(s.o)}%)`);
		}
		mid.push(c);
	}
	if (mid.length) out.push(mid.join(` ${p.dim("·")} `));
	if (b.ctx && b.ctx.contextWindow > 0) {
		const pct = b.ctx.percent;
		const paint = pct === null ? p.dim : pct >= 80 ? p.err : pct >= 50 ? p.warn : p.dim;
		const used = b.ctx.tokens === null ? "?" : human(b.ctx.tokens);
		seg = paint(`ctx ${used}/${human(b.ctx.contextWindow)}`);
		if (s.compactions) seg += " " + p.dim(`(${s.compactions} compaction${s.compactions === 1 ? "" : "s"})`);
		out.push(seg);
	}
	return out.join(` ${p.dim("│")} `);
}

/** The active retention tier's cache lifetime the model declares, in seconds. */
export function cacheLifetime(model: any, env: Record<string, string | undefined>): number | undefined {
	const tier = env.PI_CACHE_RETENTION === "long" ? "long" : "short";
	const v = model && model.promptCache ? model.promptCache[tier] : undefined;
	return typeof v === "number" && v > 0 ? v : undefined;
}

const plain = (s: string) => s.replace(/[\p{Cc}\s]+/gu, " ").trim();

async function nameChat(pi: ExtensionAPI, ctx: ExtensionContext, prompt: string, signal: AbortSignal) {
	const { model, sessionManager } = ctx;
	if (!model || sessionManager.getSessionName()) return;
	const id = sessionManager.getSessionId();
	const reply = await ctx.modelRegistry.complete(model, {
		systemPrompt: "Give this chat a short title in the user's language. Return only the title, without quotes. Do not answer the message.",
		messages: [{ role: "user", content: prompt, timestamp: Date.now() }],
	}, { signal, cacheRetention: "none", maxRetries: 0 });
	if (signal.aborted || reply.stopReason !== "stop" || sessionManager.getSessionId() !== id || pi.getSessionName()) return;
	const title = plain(reply.content.map(c => c.type === "text" ? c.text : "").join(" "));
	if (title) pi.setSessionName(title);
}

const sanitize = (t: string) => t.replace(/[\r\n\t]/g, " ").replace(/ +/g, " ").trim();

// How often the bar redraws on its own, so the cache countdown moves while the
// agent is idle: the countdown shows whole minutes above a minute, so a redraw
// every 15 s keeps it at most a quarter of its last digit behind.
const REDRAW_MS = 15_000;

export default function (pi: ExtensionAPI) {
	let interactive = false;
	let opening = false;
	let redraw = () => {};
	const title = new AbortController();
	pi.on("session_shutdown", () => { interactive = false; title.abort(); });
	pi.on("session_info_changed", () => { title.abort(); redraw(); });
	pi.on("before_agent_start", (event, ctx) => {
		if (!opening || event.messageType !== "user") return;
		opening = false;
		if (!title.signal.aborted) void nameChat(pi, ctx, event.prompt, title.signal).catch(() => {});
	});
	type Helper = { role: string; start: number; runId?: string };
	const foreground = new Map<string, Helper[]>();
	let background: Helper[] = [];
	pi.on("tool_execution_start", (e, ctx) => {
		if (ctx.mode !== "tui" || e.toolName !== "subagent") return;
		const args = e.args ?? {};
		if (args.action !== undefined || args.async || !args.agent) return;
		foreground.set(e.toolCallId, [{ role: plain(args.agent), start: Date.now() }]);
		redraw();
	});
	// Workflow updates are snapshots, including completed and not-yet-launched
	// children. Don't count a task just because it was in the launch request.
	pi.on("tool_execution_update", (e, ctx) => {
		if (ctx.mode !== "tui" || e.toolName !== "subagent") return;
		const d = e.partialResult?.details;
		const children = d?.workflowChildren?.children ?? d?.progress;
		if (!Array.isArray(children) || d.background || d.asyncId) return;
		const old = foreground.get(e.toolCallId);
		const running = children.filter(h => h.agent && (h.state ?? h.status) === "running");
		if (running.length) foreground.set(e.toolCallId, running.map(h => ({
			role: plain(h.agent), runId: h.runId,
			start: old?.find(prev => h.runId && prev.runId === h.runId)?.start
				?? Date.now() - num(h.activity?.durationMs ?? h.durationMs),
		})));
		else foreground.delete(e.toolCallId);
		redraw();
	});
	pi.on("tool_execution_end", e => {
		if (e.toolName === "subagent" && foreground.delete(e.toolCallId)) redraw();
	});

	// pi-subagents reports normal step transitions via jobs-changed, not
	// child-status (stopped is for cancellations). Its session snapshot folds
	// individually announced background children into their workflow steps.
	let pending = false;
	let unsubscribe: (() => void) | undefined;
	function refresh() {
		if (!interactive || pending) return;
		pending = true;
		setImmediate(() => {
			pending = false;
			if (!interactive) return;
			// A delayed reply must not put a finished helper back on screen.
			unsubscribe?.();
			const requestId = crypto.randomUUID();
			unsubscribe = pi.events.on(`subagents:rpc:v1:reply:${requestId}`, (reply: any) => {
				unsubscribe?.();
				unsubscribe = undefined;
				const runs = reply.data?.asyncSnapshot?.runs ?? [];
				background = runs.flatMap((run: any) => run.state !== "running" ? [] :
					(run.children ?? []).filter((h: any) => h.state === "running" && h.agent)
						.map((h: any) => ({ role: plain(h.agent), runId: run.id, start: h.startedAt ?? run.startedAt })));
				redraw();
			});
			pi.events.emit("subagents:rpc:v1:request", { version: 1, method: "status", requestId });
		});
	}
	for (const event of ["subagents:rpc:v1:ready", "subagent:jobs-changed", "subagent:child-status",
		"subagent:async-started", "subagent:async-complete", "subagent:process-terminal"]) pi.events.on(event, refresh);
	pi.on("session_start", (_event, ctx: ExtensionContext) => {
		if (ctx.mode !== "tui") return;
		interactive = true;
		refresh();
		opening = !ctx.sessionManager.getEntries().some(e => e.type === "message" && e.message.role === "user");
		ctx.ui.setFooter((tui, theme, footerData) => {
			const paint: Paint = {
				dim: (s) => theme.fg("dim", s), bold: (s) => theme.bold(s),
				accent: (s) => theme.fg("accent", s), ok: (s) => theme.fg("success", s),
				warn: (s) => theme.fg("warning", s), err: (s) => theme.fg("error", s),
			};
			let cacheKey = "";
			let cached: Stats = emptyStats();
			const stats = (): Stats => {
				const sm = ctx.sessionManager;
				const key = `${sm.getSessionId()}:${sm.getLeafId()}:${ctx.model?.provider}/${ctx.model?.id}`;
				if (key !== cacheKey) {
					cached = collect(sm.getEntries(), sm.getBranch(), ctx.model);
					cacheKey = key;
				}
				return cached;
			};
			let timer: ReturnType<typeof setTimeout>;
			redraw = () => {
				tui.requestRender();
				clearTimeout(timer);
				// Helpers show elapsed seconds even between turns.
				timer = setTimeout(redraw, foreground.size || background.length ? 1000 : REDRAW_MS);
				timer.unref();
			};
			redraw();
			return {
				dispose() { clearTimeout(timer); redraw = () => {}; },
				invalidate() {},
				render(width: number): string[] {
					const name = plain(ctx.sessionManager.getSessionName() ?? "");
					const input: BarInput = {
						model: ctx.model, thinking: ctx.thinkingLevel,
						lifetime: cacheLifetime(ctx.model, process.env), now: Date.now(),
						stats: stats(), ctx: ctx.getContextUsage(),
					};
					const sep = name ? ` ${paint.dim("│")} ` : "";
					let line = bar(input, paint);
					if (visibleWidth(name + sep + line) > width) line = bar(input, paint, false);
					const space = width - visibleWidth(sep + line);
					// If even the stats need truncation, give the title at most one
					// of the four fields (title, model, cache/cost, context).
					const label = truncateToWidth(name, space > 0 ? space : Math.floor(width / 4), "…");
					const lines = [truncateToWidth(paint.bold(label) + sep + line, width, paint.dim("..."))];
					if (foreground.size || background.length) {
						// A blocking workflow can wait for individually launched async runs.
						const active = [...foreground.values()].flat();
						const helpers = active.concat(background.filter(b => !active.some(h => h.runId === b.runId)));
						const row = helpers.map(h => `${h.role} ${timeLeft((input.now - h.start) / 1000)}`);
						lines.push(truncateToWidth(row.join(" · "), width));
					}
					const st = footerData.getExtensionStatuses();
					if (st.size > 0) {
						const text = [...st.entries()].sort(([a], [b]) => a.localeCompare(b))
							.map(([, t]) => sanitize(t)).join(" ");
						lines.push(truncateToWidth(text, width, theme.fg("dim", "...")));
					}
					return lines;
				},
			};
		});
	});
}
