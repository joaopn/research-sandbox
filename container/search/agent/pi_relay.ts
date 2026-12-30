// Loaded explicitly for a login job. pi still runs its own agent loop, tools,
// hooks and session handling. Only the provider stream goes over the job socket.
import { request } from "node:http";
import { createInterface } from "node:readline";
import { createAssistantMessageEventStream } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default function (pi: ExtensionAPI) {
    pi.registerProvider("openai-codex", {
        api: "openai-codex-responses",
        apiKey: "rs-login",
        baseUrl: "http://localhost",
        streamSimple(model, context, options) {
            const stream = createAssistantMessageEventStream();
            function fail(message: string) {
                stream.push({ type: "error", reason: "error", error: {
                    role: "assistant", content: [], api: model.api, provider: model.provider,
                    model: model.id, stopReason: "error", errorMessage: message, timestamp: Date.now(),
                    usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
                        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
                }});
                stream.end();
            }
            const disconnected = () => fail("The runner lost the connection to pi.");
            const req = request({ socketPath: "/run/pi.sock", method: "POST", signal: options?.signal }, async res => {
                try {
                    for await (const line of createInterface({ input: res })) {
                        const event = JSON.parse(line);
                        if (event.failure) return fail(event.failure);
                        stream.push(event);
                        if (event.type === "done") return stream.end();
                    }
                } catch { /* incomplete stream */ }
                disconnected();
            });
            req.on("error", disconnected);
            req.end(JSON.stringify(context));
            return stream;
        },
    });
}
