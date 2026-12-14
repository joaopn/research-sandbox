// RS's service worker: what lets RS be installed as an app and keeps the
// offline library readable with no network. Served from the root (/sw.js) so
// its scope is the whole site, but it answers only three kinds of request,
// all same-origin GETs:
//   - the library page's own files (SHELL_FILES): from the network first, so
//     a running RS always serves its current files; from the shell cache when
//     the network fails;
//   - a library entry (/offline-library/<project>): from the library cache
//     only, with headers that open the copy in a sandbox (LIBRARY_HEADERS);
//   - a navigation to "/" that fails on the network: the library page.
// Every other request (the web UI's page, /static/*, /broker/*, /ws/*,
// /session/*, /projects/*, /services/*, anything not a GET, anything on
// another origin) is never answered here: the browser does what it would do
// with no worker, so nothing live is ever kept or served stale.

// The shell cache's name carries this version; a new version's activate
// deletes the older shell caches. Raise it when the library page's files change.
const SHELL_VERSION = "1";
const SHELL_CACHE_PREFIX = "rs-app-shell-";
const SHELL_CACHE = SHELL_CACHE_PREFIX + SHELL_VERSION;
// The offline library: the copies the user saved. Never deleted here.
// LOCKSTEP with offline.js and app.js OFFLINE_LIBRARY_CACHE / _PATH.
const LIBRARY_CACHE = "rs-offline-library";
const LIBRARY_PATH = "/offline-library/";
const LIBRARY_PAGE = "/offline.html";
const SHELL_FILES = [
    LIBRARY_PAGE, "/offline.js", "/offline.css",
    "/manifest.webmanifest", "/icons/rs-192.png", "/icons/rs-512.png",
];
// A copy holds text a project's agent wrote, and a lab copy runs its own
// scripts: `sandbox` without allow-same-origin gives it an opaque origin, so
// nothing in it can read RS's cookies or storage or send RS a signed-in
// request; the rest repeats the copy's own policy (it reaches nothing).
const LIBRARY_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; "
        + "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        + "img-src data:; form-action 'none'; base-uri 'none'",
};

self.addEventListener("install", (event) => {
    event.waitUntil(caches.open(SHELL_CACHE)
        .then((cache) => cache.addAll(SHELL_FILES))
        .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
    event.waitUntil(caches.keys()
        .then((names) => Promise.all(names
            .filter((n) => n.startsWith(SHELL_CACHE_PREFIX) && n !== SHELL_CACHE)
            .map((n) => caches.delete(n))))
        .then(() => self.clients.claim()));
});

// The shell: the network's answer (kept for later when it is a 200), else
// the cached copy, else the network's own failure.
async function shellAnswer(request) {
    try {
        const res = await fetch(request);
        if (res.ok) {
            const copy = res.clone();
            caches.open(SHELL_CACHE).then((c) => c.put(request, copy)).catch(() => {});
        }
        return res;
    } catch (e) {
        const kept = await caches.match(request, { cacheName: SHELL_CACHE });
        if (kept) return kept;
        throw e;
    }
}

// A library entry, from the library cache only, in its sandbox.
async function libraryAnswer(request) {
    const cache = await caches.open(LIBRARY_CACHE);
    const kept = await cache.match(request);
    if (!kept) {
        return new Response("This copy is not in the offline library.", {
            status: 404, headers: { "Content-Type": "text/plain; charset=utf-8" },
        });
    }
    return new Response(await kept.blob(), { status: 200, headers: LIBRARY_HEADERS });
}

// "/" when the network fails: the library page.
async function startAnswer(request) {
    try {
        return await fetch(request);
    } catch (e) {
        const kept = await caches.match(LIBRARY_PAGE, { cacheName: SHELL_CACHE });
        if (kept) return kept;
        throw e;
    }
}

// Which answer a request gets, or null: not answered by the worker.
function route(request) {
    if (request.method !== "GET") return null;
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return null;
    if (url.pathname.startsWith(LIBRARY_PATH)) return libraryAnswer;
    if (SHELL_FILES.includes(url.pathname)) return shellAnswer;
    if (url.pathname === "/" && request.mode === "navigate") return startAnswer;
    return null;
}

self.addEventListener("fetch", (event) => {
    const answer = route(event.request);
    if (answer) event.respondWith(answer(event.request));
});
