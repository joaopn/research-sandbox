// The offline library page (offline.html): the offline copies kept in this
// browser, one per project, with Open, Refresh and Delete. The copies live in
// Cache Storage (the cache OFFLINE_LIBRARY_CACHE, one entry per project at
// OFFLINE_LIBRARY_PATH + the project's name); the service worker (sw.js)
// serves an entry, when opened, in a sandbox with no access to RS. The page
// works with no network: its files are in the worker's shell cache. Every
// name put on the page goes in as text, never as markup.
"use strict";

// LOCKSTEP with sw.js LIBRARY_CACHE / LIBRARY_PATH and app.js.
const OFFLINE_LIBRARY_CACHE = "rs-offline-library";
const OFFLINE_LIBRARY_PATH = "/offline-library/";
// What a copy is: a lab project's Research page, or a researcher's or a
// companion's pages (the two builders of GET /broker/offline/<project>).
const OFFLINE_KINDS = { lab: "Research page", pages: "Project pages" };
const SIZE_UNITS = ["bytes", "KB", "MB", "GB"];
const SIZE_STEP = 1024;

const TEXT = {
    empty: "No copies here yet. To keep one, open RS, then a project's ⚙ → Project → Save for offline.",
    noCaches: "This browser keeps no offline library for this address.",
    noWorker: "Opening a copy needs the library's helper, which is not running in this page yet. Reload the page.",
    offline: "No network: Refresh needs RS to answer.",
    signIn: "Not refreshed: sign in to RS first (open RS and unlock it), then press Refresh again.",
    unreachable: "Not refreshed: RS could not be reached.",
    brokerUnreachable: "Not refreshed: RS could not read this project's record right now. Try again in a moment.",
    notCopy: "Not refreshed: RS's answer was not a copy.",
    refreshing: "Asking RS for a new copy…",
    refreshed: "Refreshed.",
    confirm: "Delete this copy from the library?",
    deleteFailed: "The copy could not be deleted.",
};

// ---- the library: one helper shape shared with app.js -----------------------
// app.js's offlineLibraryPut is the same function (duplicated on purpose: the
// two pages share no script). The metadata rides on the cached answer as
// headers, read back by readLibrary.
async function offlineLibraryPut(project, kind, blob) {
    const cache = await caches.open(OFFLINE_LIBRARY_CACHE);
    const first = (await cache.keys()).length === 0;
    await cache.put(OFFLINE_LIBRARY_PATH + encodeURIComponent(project), new Response(blob, {
        headers: {
            "Content-Type": "text/html; charset=utf-8",
            "X-RS-Project": encodeURIComponent(project),
            "X-RS-Saved": new Date().toISOString(),
            "X-RS-Kind": kind,
            "X-RS-Size": String(blob.size),
        },
    }));
    // Ask once, when the library gets its first copy, that the browser keep it.
    if (first && navigator.storage && navigator.storage.persist) {
        navigator.storage.persist().catch(() => {});
    }
}

function decoded(text) {
    try { return decodeURIComponent(text || ""); } catch (e) { return ""; }
}

// The entries: [{url, project, saved (Date|null), size (number|null), kind}],
// by project name.
async function readLibrary() {
    const cache = await caches.open(OFFLINE_LIBRARY_CACHE);
    const out = [];
    for (const request of await cache.keys()) {
        const res = await cache.match(request);
        if (!res) continue;
        const h = res.headers;
        const path = new URL(request.url).pathname;
        const project = decoded(h.get("X-RS-Project"))
            || decoded(path.slice(OFFLINE_LIBRARY_PATH.length));
        const saved = new Date(h.get("X-RS-Saved") || "");
        const size = Number(h.get("X-RS-Size"));
        const kind = h.get("X-RS-Kind") === "lab" ? "lab" : "pages";
        out.push({
            url: request.url, project, kind,
            saved: isNaN(saved.getTime()) ? null : saved,
            size: Number.isFinite(size) && size >= 0 ? size : null,
        });
    }
    out.sort((a, b) => (a.project < b.project ? -1 : a.project > b.project ? 1 : 0));
    return out;
}

function sizeText(n) {
    if (n === null) return "";
    let unit = 0;
    while (n >= SIZE_STEP && unit < SIZE_UNITS.length - 1) { n /= SIZE_STEP; unit += 1; }
    return (unit ? n.toFixed(1) : String(n)) + " " + SIZE_UNITS[unit];
}

function errText(body) {
    const e = body && body.error;
    return (e && (e.message || e.kind)) || "RS refused.";
}

// ---- Refresh: a new copy from RS, replacing the entry ------------------------
// A lab project's record is read by its tracking service while it runs, or by
// its reader once stopped: the reader is asked for first, the way ⚙ → Project
// → Save for offline asks (POST /broker/research/reader). For a RUNNING
// project the broker refuses that request (an {ok:false} answer: the record is
// read from the project's own service), and that refusal means go on; any
// other refusal also goes on, so that the copy's own request says why it
// cannot be made. A reader whose record was refused stops here with its
// sentence. Returns the line to show and whether it is an error.
async function refreshEntry(entry) {
    if (entry.kind === "lab") {
        let res;
        try {
            res = await fetch("/broker/research/reader", {
                method: "POST", cache: "no-store",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ project: entry.project }),
            });
        } catch (e) { return { text: TEXT.unreachable, error: true }; }
        if (res.status === 401) return { text: TEXT.signIn, error: true };
        if (res.status !== 200) return { text: TEXT.brokerUnreachable, error: true };
        let body = null;
        try { body = await res.json(); } catch (e) { body = null; }
        const r = body && body.ok ? body.result : null;
        if (r && r.state === "refused") {
            return { text: "Not refreshed: " + String(r.sentence || "the project's record cannot be read."), error: true };
        }
    }
    let res;
    try {
        res = await fetch(`/broker/offline/${encodeURIComponent(entry.project)}`, { cache: "no-store" });
    } catch (e) { return { text: TEXT.unreachable, error: true }; }
    if (res.status === 401) return { text: TEXT.signIn, error: true };
    const type = res.headers.get("Content-Type") || "";
    if (res.status === 200 && type.startsWith("text/html")) {
        const blob = await res.blob();
        try {
            await offlineLibraryPut(entry.project, entry.kind, blob);
        } catch (e) {
            return { text: "Not refreshed: the browser would not keep the new copy (" + String(e && e.name || e) + ").", error: true };
        }
        return { text: TEXT.refreshed, error: false };
    }
    let body = null;
    try { body = await res.json(); } catch (e) { body = null; }
    return { text: body && body.ok === false ? "Not refreshed: " + errText(body) : TEXT.notCopy, error: true };
}

// ---- the page -----------------------------------------------------------------
function make(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
}

function button(text, onclick, cls) {
    const b = make("button", cls, text);
    b.type = "button";
    b.onclick = onclick;
    return b;
}

// Lines kept per entry across redraws (a Refresh's outcome), by URL.
const said = new Map();

function entryCard(entry, redraw) {
    const card = make("section", "entry");
    card.appendChild(make("div", "name", entry.project));
    const meta = [OFFLINE_KINDS[entry.kind]];
    if (entry.saved) meta.push("saved " + entry.saved.toLocaleString());
    if (entry.size !== null) meta.push(sizeText(entry.size));
    card.appendChild(make("div", "meta", meta.join(" · ")));
    const actions = make("div", "actions");
    const line = make("div", "said");
    const say = (text, error) => {
        line.textContent = text || "";
        line.hidden = !text;
        line.classList.toggle("error", !!error);
    };
    const kept = said.get(entry.url);
    say(kept ? kept.text : "", kept && kept.error);

    const controlled = !!(navigator.serviceWorker && navigator.serviceWorker.controller);
    const open = button("Open", () => { location.assign(entry.url); });
    open.disabled = !controlled;
    if (!controlled) open.title = TEXT.noWorker;

    const refresh = button("Refresh", async () => {
        said.delete(entry.url);
        refresh.disabled = true;
        say(TEXT.refreshing, false);
        const outcome = await refreshEntry(entry);
        said.set(entry.url, outcome);
        await redraw();
    });
    const online = navigator.onLine !== false;
    refresh.disabled = !online;
    if (!online) refresh.title = TEXT.offline;

    const remove = button("Delete", () => {
        // One step to confirm, in place of the buttons.
        const yes = button("Delete", async () => {
            yes.disabled = true;
            let gone = false;
            try {
                gone = await (await caches.open(OFFLINE_LIBRARY_CACHE)).delete(entry.url);
            } catch (e) { gone = false; }
            if (gone) said.delete(entry.url);
            else said.set(entry.url, { text: TEXT.deleteFailed, error: true });
            await redraw();
        }, "danger");
        const no = button("Keep", () => {
            actions.replaceChildren(open, refresh, remove);
            say(kept ? kept.text : "", kept && kept.error);
        });
        actions.replaceChildren(yes, no);
        say(TEXT.confirm, false);
    }, "danger");

    actions.append(open, refresh, remove);
    card.append(actions, line);
    if (!online && !kept) say(TEXT.offline, false);
    else if (!controlled && !kept) say(TEXT.noWorker, false);
    return card;
}

async function drawLibrary(main, state) {
    if (!window.caches) {
        state.textContent = TEXT.noCaches;
        state.hidden = false;
        main.replaceChildren();
        return;
    }
    let entries;
    try {
        entries = await readLibrary();
    } catch (e) {
        state.textContent = TEXT.noCaches;
        state.hidden = false;
        main.replaceChildren();
        return;
    }
    state.hidden = true;
    const redraw = () => drawLibrary(main, state);
    if (!entries.length) {
        main.replaceChildren(make("p", "empty", TEXT.empty));
        return;
    }
    main.replaceChildren(...entries.map((e) => entryCard(e, redraw)));
}

function startLibrary() {
    const main = document.getElementById("library");
    const state = document.getElementById("state");
    const redraw = () => drawLibrary(main, state);
    window.addEventListener("online", redraw);
    window.addEventListener("offline", redraw);
    if (navigator.serviceWorker) navigator.serviceWorker.addEventListener("controllerchange", redraw);
    redraw();
}

if (typeof document !== "undefined" && document.getElementById) startLibrary();
