// The runner's private OpenAI Codex box. No external interface: only a runner
// control socket and a separate inference socket for each job. pi owns the
// credentials in /search (a named volume); /relay is on the runner's tmpfs.
import { once } from "node:events";
import { existsSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import net from "node:net";
import { ModelRuntime } from "/opt/pi/local/share/pi-agent/pi/lib/node_modules/@earendil-works/pi-coding-agent/dist/index.js";

const provider = "openai-codex";
const dir = "/relay";
const marker = "/search/current";
const jobs = new Map();
const authPath = slot => `/search/${slot}.json`;
const runtime = slot => ModelRuntime.create({ authPath: authPath(slot), modelsPath: null, allowModelNetwork: false });
let current = existsSync(marker) ? readFileSync(marker, "utf8") : "a";
if (!["a", "b"].includes(current)) throw new Error("Invalid sign-in record");
const otherSlot = () => current === "a" ? "b" : "a";
// A runner stop may have interrupted a login before confirmation.
rmSync(authPath(otherSlot()), { force: true });
let active = await runtime(current);
let pending;

// Docker maps only the two provider hostnames to these loopback addresses.
// TLS stays end-to-end: each pipe leads only to that hostname's HTTPS port.
for (const [address, name] of [["127.0.0.2", "auth"], ["127.0.0.3", "model"]]) {
    const server = net.createServer(client => {
        const upstream = net.connect(`${dir}/${name}.sock`);
        client.on("error", () => upstream.destroy());
        upstream.on("error", () => client.destroy());
        client.pipe(upstream).pipe(client);
    });
    await once(server.listen(443, address), "listening");
}

async function login(flow) {
    try {
        flow.pi = await runtime(flow.slot);
        await flow.pi.login(provider, "oauth", {
            signal: flow.controller.signal,
            async prompt(prompt) {
                if (prompt.type === "select" && prompt.options.some(o => o.id === "device_code")) {
                    return "device_code";
                }
                throw new Error("Device sign-in unavailable");
            },
            notify(event) {
                if (event.type === "device_code" && event.verificationUri === "https://auth.openai.com/codex/device") {
                    flow.code = event.userCode;
                    flow.state = "pending";
                }
            },
        });
        flow.state = "authorized";
    } catch {
        flow.state = "failed";
    }
}

async function cancel() {
    if (!pending) return;
    pending.controller.abort();
    await pending.done;
    await pending.pi?.dispose?.();
    rmSync(authPath(pending.slot), { force: true });
    pending = undefined;
}

async function signIn({ action, attempt }) {
    if (action === "start") {
        await cancel();
        const slot = otherSlot();
        rmSync(authPath(slot), { force: true });
        pending = { attempt, slot, state: "starting", controller: new AbortController() };
        pending.done = login(pending);
    }
    if (!pending || pending.attempt !== attempt) return { state: "cancelled", attempt };
    if (action === "cancel" || pending.state === "failed") {
        await cancel();
        return { state: action === "cancel" ? "cancelled" : "failed", attempt };
    }
    // Only the matching attempt can replace the active credential. The broker
    // publishes the account after it receives confirmation of this switch.
    if (action === "commit" && pending.state === "authorized") {
        writeFileSync(`${marker}.new`, pending.slot);
        renameSync(`${marker}.new`, marker);
        const old = active;
        current = pending.slot;
        active = pending.pi;
        pending = undefined;
        await old.dispose?.();
        rmSync(authPath(otherSlot()), { force: true });
        return { state: "ready", attempt };
    }
    return { state: pending.state, attempt, code: pending.code };
}

// An SDK failure can include response bodies or request details. Only pass
// classifications to the agent, never the error, headers or diagnostics.
function failure(status, text) {
    if (status === 401) return "401 Sign in again";
    if (status === 429) return "429 Account limit reached";
    // Keep HTTP and the number together: pi retries standalone codes such as 503.
    if (status >= 200 && status < 300) return `The OpenAI Codex response stream failed (HTTP${status}).`;
    if (status !== undefined) return `The OpenAI Codex request failed (HTTP${status}).`;
    if (/\b429\b|usage limit|rate limit/i.test(text)) return "429 Account limit reached";
    if (/\b401\b|unauthorized|refresh token|oauth|invalid_grant|not authenticated|no api key|provider is not configured/i.test(text)) {
        return "401 Sign in again";
    }
    return "pi saw no HTTP response to the OpenAI Codex request.";
}

async function relay(job, req, res) {
    if (job.busy || req.method !== "POST" || req.url !== "/") return res.writeHead(400).end();
    job.busy = true;
    const controller = new AbortController();
    res.on("close", () => controller.abort());
    let model, status;
    try {
        const chunks = [];
        let size = 0;
        for await (const chunk of req) {
            size += chunk.length;
            if (size > job.maxBytes) return res.writeHead(413).end();
            chunks.push(chunk);
        }
        // Never accept request options, destinations or even a model from a job.
        const { messages, tools, systemPrompt } = JSON.parse(Buffer.concat(chunks));
        model = active.getModel(provider, job.model);
        if (!model) return res.end(JSON.stringify({ failure: "Choose a model available in pi." }));
        const stream = active.streamSimple(model, { messages, tools, systemPrompt }, {
            reasoning: job.effort === "off" ? undefined : job.effort || undefined,
            transport: "sse", signal: controller.signal,
            onResponse(response) { status = response.status; },
        });
        for await (const event of stream) {
            if (controller.signal.aborted) return;
            if (event.type === "error") return res.end(JSON.stringify({ failure: failure(status, event.error.errorMessage) }));
            const key = event.partial ? "partial" : "message";
            const message = { ...event[key], diagnostics: undefined, errorMessage: undefined };
            const line = JSON.stringify({ ...event, [key]: message });
            if (!res.write(line + "\n")) await once(res, "drain", { signal: controller.signal });
        }
        res.end();
    } catch (error) {
        res.end(JSON.stringify({ failure: model ? failure(status, error?.message) : "The pi request failed." }));
    } finally {
        job.busy = false;
    }
}

async function control(command) {
    const { action, sid } = command;
    if (action === "open") {
        const server = createServer((req, res) => relay(command, req, res));
        await once(server.listen(`${dir}/${sid}.sock`), "listening");
        jobs.set(sid, server);
    } else if (action === "close") {
        const server = jobs.get(sid);
        server?.close();
        server?.closeAllConnections();
        jobs.delete(sid);
    } else {
        return signIn(command);
    }
    return { ok: true };
}

// The runner serializes requests on this socket. No job mounts it.
createServer(async (req, res) => {
    try {
        let body = "";
        for await (const chunk of req) body += chunk;
        res.end(JSON.stringify(await control(JSON.parse(body))));
    } catch {
        res.writeHead(500).end();
    }
}).listen(`${dir}/control.sock`);
