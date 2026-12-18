// One terminal for two pages: the web UI's terminal tabs (app.js builds each
// of its panes through RSTerminal.create) and the terminal page a Research
// tab frames on its own address (terminal.html, served under rs-terminal/,
// which starts itself through RSTerminal.startPage). Both pages build the
// same xterm with the same options, addons and handlers, and get the same
// search bar, so a terminal looks and behaves the same in either place.
//
// Loaded after the xterm bundle and its four addons (the globals Terminal,
// FitAddon, WebLinksAddon, WebglAddon, SearchAddon), and before app.js on
// the web UI's page. Defines the one global RSTerminal; the terminal page's
// start-up runs only on a page whose <html> carries data-rs-terminal-page.
//
// The settings a terminal is built from are RESOLVED values, the shape the
// web UI's Settings → Terminal produces and hands to the Research page:
//   {cursorBlink: bool, cursorStyle: string, fontFamily: <font stack>,
//    fontSize: number, theme: <xterm theme object>, scrollback: number,
//    copyOnSelect: bool}
// A field left out is left to xterm's own default.
"use strict";

const RSTerminal = (() => {
    // The settings fields that are xterm constructor options (copyOnSelect is
    // the page's own: read at each selection through a hook).
    const OPTION_FIELDS = ["cursorBlink", "cursorStyle", "fontFamily", "fontSize",
                           "theme", "scrollback"];

    // Touch scrolling for a terminal. xterm has no touch path a finger can use
    // inside a full-screen app: 6.0 has no touch scrolling at all, and 5.x's only
    // moved xterm's own scrollback viewport (dead in the alternate buffer, where
    // byobu/tmux always keep us) and bailed outright while the app had mouse
    // tracking on. Everything a desktop wheel does lives in xterm's `wheel`
    // listener on term.element — the mouse report when tracking is on, the
    // wheel→arrow-key conversion when the buffer has no scrollback — so a
    // vertical finger drag is re-expressed as wheel events there: one LINE-mode
    // event per row of travel (both arms emit exactly one sequence per event, so
    // N rows = N arrows = N reports; pixel deltas would fight xterm's own
    // per-version accumulator), carrying the touch point so the report arm's
    // coordinate lookup lands inside the screen. In a plain shell (normal buffer,
    // no wheel-requesting tracking) the history is scrolled through the public scrollLines
    // instead — the 6.0 scrollable element ignores synthetic wheels. Capture
    // phase + stopPropagation keep xterm's own bubble-phase touch listeners (5.x)
    // and the document-level gesture recogniser (6.0) from acting on the same
    // drag; terminal.css's `touch-action: pinch-zoom` on the pad keeps the browser
    // from claiming the gesture as a native pan first. A sub-row jitter stays
    // uncancelled so a shaky tap keeps its click/focus. Touch-only by
    // construction (a touchscreen laptop gets it too) — deliberately NOT behind
    // mobileModeActive(); the mouse/wheel path stays byte-identical.
    function installTouchScroll(term) {
        const el = term.element;
        let lastY = null;
        let carry = 0;
        let consumed = false;   // this drag has scrolled: cancel + stop from here on
        const seed = (touch) => { lastY = touch.clientY; carry = 0; consumed = false; };
        const reset = () => { lastY = null; carry = 0; consumed = false; };
        el.addEventListener("touchstart", (ev) => {
            if (ev.touches.length !== 1) { reset(); return; }   // pinch etc. stay native
            seed(ev.touches[0]);
        }, { capture: true, passive: true });
        el.addEventListener("touchmove", (ev) => {
            if (lastY === null || ev.touches.length !== 1) return;
            // xterm sizes .xterm-screen to exactly rows × cellHeight (both the DOM
            // and the WebGL renderer), so this is the live row height with no
            // private API. A hidden pane (0) cannot be touched — no fallback.
            const screen = el.querySelector(".xterm-screen");
            const rowPx = screen && term.rows ? screen.clientHeight / term.rows : 0;
            if (!(rowPx > 0)) return;
            const t = ev.touches[0];
            carry += lastY - t.clientY;          // finger up ⇒ positive ⇒ toward newer lines
            lastY = t.clientY;
            const rows = Math.trunc(carry / rowPx);
            carry -= rows * rowPx;
            // A sub-row jitter is not a scroll: leave it uncancelled so a slightly
            // shaky tap keeps its click/focus (cancelling the first touchmove drops
            // the gesture's compat mouse events).
            if (rows === 0 && !consumed) return;
            consumed = true;
            if (rows !== 0) {
                // x10 tracking reports button presses only — no wheel — so it
                // takes the scrollLines arm outside the alternate buffer; the
                // three wheel-requesting modes are the ones xterm detaches its
                // own viewport scrolling for.
                const mode = term.modes.mouseTrackingMode;
                if (term.buffer.active.type === "alternate"
                    || mode === "vt200" || mode === "drag" || mode === "any") {
                    // A finger that wanders into the fit addon's scrollbar gutter
                    // would make xterm drop the report (no cell under it): clamp
                    // the point to the screen so no row of travel is lost.
                    const r = screen.getBoundingClientRect();
                    const cx = Math.min(Math.max(t.clientX, r.left), r.right - 1);
                    const cy = Math.min(Math.max(t.clientY, r.top), r.bottom - 1);
                    const sign = rows > 0 ? 1 : -1;
                    for (let i = 0; i < Math.abs(rows); i++) {
                        el.dispatchEvent(new WheelEvent("wheel", {
                            deltaY: sign, deltaMode: WheelEvent.DOM_DELTA_LINE,
                            clientX: cx, clientY: cy,
                            bubbles: true, cancelable: true,
                        }));
                    }
                } else {
                    term.scrollLines(rows);
                }
            }
            ev.stopPropagation();
            // Once the browser has let an uncancelled sub-row move through, the
            // rest of that gesture arrives non-cancelable (a Chrome intervention);
            // the pad's touch-action already forbids the pan, so only cancel what
            // can be cancelled rather than log a warning per move.
            if (ev.cancelable) ev.preventDefault();
        }, { capture: true, passive: false });
        // A pinch that ends with one finger still down re-seeds from that finger
        // so the drag can continue; the last finger lifting resets.
        const endOrCancel = (ev) => {
            if (ev.touches.length === 1) seed(ev.touches[0]); else reset();
        };
        el.addEventListener("touchend", endOrCancel, { capture: true });
        el.addEventListener("touchcancel", endOrCancel, { capture: true });
    }

    // Soft-keyboard typing on a phone. xterm reads a soft keyboard's input from
    // its hidden helper textarea (term.textarea) and sends what changed there,
    // but two things let that textarea fill up: its paste handler sends the
    // clipboard without cancelling the paste, so the browser then inserts the
    // same text into the textarea, and xterm empties the textarea only on
    // Enter, Ctrl+C and blur, so everything typed since the last Enter stays.
    // When the keyboard then changes that text in a way that is not an append
    // (a suggestion replacing the current word, an autocorrect), xterm finds no
    // common prefix and sends the textarea's whole content: a garbled copy of
    // everything pasted and typed since the last Enter. So: cancel the
    // browser's own paste in the capture phase (xterm's paste listeners still
    // run and still read clipboardData; no stopPropagation), and empty the
    // textarea once xterm has read it. xterm reads it in 0 ms timeouts it
    // queues in its own keydown listener (the diff against the value it saw at
    // keydown) and compositionend listener (the composed text, by
    // substring(start)); both listeners are on the textarea, registered at
    // term.open before ours, so a 0 ms timeout queued from our keydown and
    // compositionend listeners runs after xterm has read and sent. Not inside
    // onData: replies to the host and touch-scroll mouse reports also fire it,
    // and one landing between the keyboard's insert and xterm's read would
    // empty a keystroke before it is sent. A clear is skipped while a
    // composition is open, and when another keydown or compositionend came
    // since it was queued: that later event's xterm read saw the text, and its
    // own clear follows its read (emptying under it would make xterm send a
    // stray DEL). A composition that reopens before the tick after its end
    // stays "composing". Only on a device whose primary pointer is touch,
    // decided once at create time: with a mouse or trackpad nothing is
    // installed, so the desktop path is unchanged. Not mobileModeActive(): that
    // follows the window width and a Settings override, and lives in app.js,
    // which the Research page's terminal page does not load. The key bar's
    // Paste button goes through term.paste(), not a paste event.
    function installSoftKeyboardGuard(term, pad) {
        if (!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches)) return;
        const ta = term.textarea;
        pad.addEventListener("paste", (ev) => { ev.preventDefault(); }, { capture: true });
        let composing = false;
        let compositions = 0;
        let clears = 0;
        const clearSoon = () => {
            const seen = ++clears;
            setTimeout(() => { if (clears === seen && !composing) ta.value = ""; }, 0);
        };
        ta.addEventListener("keydown", clearSoon);
        ta.addEventListener("compositionstart", () => {
            compositions++;
            composing = true;
        });
        ta.addEventListener("compositionend", () => {
            const seen = compositions;
            setTimeout(() => { if (compositions === seen) composing = false; }, 0);
            clearSoon();   // queued after the line above, so it sees composing settled
        });
    }

    // How much of a pasted image one socket message carries. The server's
    // socket refuses a message over 4 MiB, and drops a browser that has not
    // answered within 15 s of the check it sends when nothing came for 30 s;
    // each message that arrives counts as an answer, so one must get through
    // well within that time on a slow connection. 256 KiB (a third more as
    // base64) does at a few hundred kbit/s.
    const IMAGE_PIECE_BYTES = 256 * 1024;
    // The V key as xterm itself reads it with Ctrl held: by keyCode, which
    // stays the same on a non-Latin layout, where `key` is another letter.
    const V_KEY_CODE = 86;
    // Ctrl+V as the program in the terminal receives it.
    const CTRL_V = "\x16";
    // On Apple's systems the browser pastes on Cmd+V, and no paste event
    // follows a Ctrl+V.
    const APPLE = /^(Mac|iP)/.test(navigator.platform);

    // Pasting an image. A terminal carries text only, so the image goes to
    // the server over the terminal's own socket, the server saves it as a
    // file in the terminal's container, and the file's path is pasted here.
    // xterm turns Ctrl+V into the control character and cancels the
    // browser's paste; pasteKey lets that paste happen instead, and the
    // paste event then decides: an image with no text beside it is sent; any
    // other paste that Ctrl+V started (text, or nothing at all: the event
    // fires with an empty clipboard too) reaches the program as the Ctrl+V it
    // always was; a paste from Cmd+V, Ctrl+Shift+V or the menu is left to
    // xterm. Capture phase, so it runs before xterm's own paste listeners.
    // The clipboard is read nowhere else. `hooks.socket()` is the terminal's
    // socket while it is open, else null; with none a key keeps xterm's path.
    // Returns {pasteKey}: asked for each key event, true when the key is to
    // be left to the browser.
    function installImagePaste(term, pad, hooks) {
        const note = document.createElement("div");
        note.className = "paste-note hidden";
        note.setAttribute("role", "status");
        pad.appendChild(note);
        const show = (text) => {
            note.textContent = text;
            note.classList.toggle("hidden", !text);
        };
        let sending = false;   // one image at a time; a paste meanwhile is dropped
        let ctrlV = false;     // the last key pressed was a Ctrl+V left to the browser

        // A failure's reason stays until the next key, or a click on it.
        const dismiss = () => { if (!sending) show(""); };
        term.onKey(dismiss);
        note.addEventListener("click", () => { dismiss(); term.focus(); });

        // Sends the image and waits for the server's one answer:
        // {path}, or {msg} with the reason it was not saved.
        async function send(image, socket) {
            let bytes;
            try {
                bytes = new Uint8Array(await image.arrayBuffer());
            } catch (_) {
                return { msg: "The browser could not read the image." };
            }
            const ended = { msg: "The connection ended before the image was saved." };
            if (socket.readyState !== WebSocket.OPEN) return ended;
            const answer = new Promise((resolve) => {
                const listening = new AbortController();   // both listeners go with the answer
                const settle = (a) => { listening.abort(); resolve(a); };
                socket.addEventListener("message", (ev) => {
                    if (typeof ev.data !== "string") return;
                    let ctrl;
                    try { ctrl = JSON.parse(ev.data); } catch (_) { return; }
                    if (ctrl && (ctrl.type === "image_saved" || ctrl.type === "image_failed")) {
                        settle(ctrl);
                    }
                }, { signal: listening.signal });
                socket.addEventListener("close", () => settle(ended),
                                        { signal: listening.signal });
            });
            socket.send(JSON.stringify({ type: "image_start", mime: image.type }));
            for (let at = 0; at < bytes.length; at += IMAGE_PIECE_BYTES) {
                let piece = "";
                for (const b of bytes.subarray(at, at + IMAGE_PIECE_BYTES)) {
                    piece += String.fromCharCode(b);
                }
                socket.send(JSON.stringify({ type: "image_data", data: btoa(piece) }));
            }
            socket.send(JSON.stringify({ type: "image_end" }));
            return answer;
        }

        async function pasteImage(image, socket) {
            sending = true;
            show("Pasting image…");
            const answer = await send(image, socket);
            sending = false;
            show(answer.path ? "" : String(answer.msg));
            // The spaces keep the path off the words around it.
            if (answer.path) term.paste(` ${answer.path} `);
        }

        pad.addEventListener("paste", (ev) => {
            const fromCtrlV = ctrlV;
            ctrlV = false;
            const data = ev.clipboardData;
            const image = data && !data.types.includes("text/plain")
                && [...data.files].find((f) => f.type.startsWith("image/"));
            const socket = hooks.socket();
            if (image && socket) {
                if (!sending) pasteImage(image, socket);
            } else if (fromCtrlV) {
                dismiss();
                term.input(CTRL_V);
            } else {
                return;
            }
            ev.preventDefault();
            ev.stopPropagation();
        }, { capture: true });

        return {
            pasteKey(ev) {
                if (ev.type !== "keydown") return false;
                ctrlV = !APPLE && ev.keyCode === V_KEY_CODE && ev.ctrlKey
                    && !ev.altKey && !ev.metaKey && !ev.shiftKey
                    && hooks.socket() !== null;
                return ctrlV;
            },
        };
    }

    // Build a terminal inside `pad` (a .terminal-pad wrapper, already in the
    // document): xterm with the settings' options, the fit, links and search
    // addons, touch scrolling, the phone keyboard guard, image pasting, the
    // WebGL renderer when the browser has one, then a first fit and the
    // focus. `hooks`:
    //   openSearch()    — Ctrl+F (the page's search bar)
    //   copyOnSelect()  — asked at each selection, so a change of the setting
    //                     reaches an open terminal with nothing to re-wire
    //   socket()        — the terminal's socket while it is open, else null
    // Returns {term, fitAddon, searchAddon}; the caller owns the connection.
    function create(pad, settings, hooks) {
        const options = {};
        for (const k of OPTION_FIELDS) {
            if (settings && settings[k] !== undefined) options[k] = settings[k];
        }
        const term = new Terminal(options);
        const fitAddon = new FitAddon.FitAddon();
        term.loadAddon(fitAddon);
        term.loadAddon(new WebLinksAddon.WebLinksAddon(
            (event, uri) => window.open(uri, "_blank", "noopener,noreferrer"),
        ));
        const searchAddon = new SearchAddon.SearchAddon();
        term.loadAddon(searchAddon);
        term.open(pad);
        installTouchScroll(term);
        installSoftKeyboardGuard(term, pad);
        const imagePaste = installImagePaste(term, pad, hooks);
        try {
            const webgl = new WebglAddon.WebglAddon();
            webgl.onContextLoss(() => webgl.dispose());
            term.loadAddon(webgl);
        } catch (_) {
            // WebGL unavailable; xterm falls back to canvas/DOM renderer.
        }
        fitAddon.fit();
        term.focus();
        term.attachCustomKeyEventHandler((ev) => {
            if (ev.type === "keydown" && ev.ctrlKey && !ev.altKey && !ev.metaKey && !ev.shiftKey
                && (ev.key === "f" || ev.key === "F")) {
                ev.preventDefault();
                hooks.openSearch();
                return false;
            }
            // No preventDefault: the browser's paste event must follow.
            if (imagePaste.pasteKey(ev)) return false;
            return true;
        });
        // Copy selected text, read at each selection; a clipboard refusal is
        // ignored.
        term.onSelectionChange(() => {
            if (!hooks.copyOnSelect()) return;
            const sel = term.getSelection();
            if (sel) navigator.clipboard.writeText(sel).catch(() => {});
        });
        // OSC 52 — tmux/byobu (with set-clipboard on) emits this after every copy,
        // which lets users copy from inside mouse mode without bypassing it.
        term.parser.registerOscHandler(52, (data) => {
            const semi = data.indexOf(";");
            if (semi < 0) return false;
            const payload = data.slice(semi + 1);
            if (payload === "?") return true; // query — silently ignored for security
            try {
                const text = atob(payload);
                if (text) navigator.clipboard.writeText(text).catch(() => {});
                return true;
            } catch (_) {
                return false;
            }
        });
        return { term, fitAddon, searchAddon };
    }

    // ---- search bar --------------------------------------------------------

    // The search bar (Ctrl+F), one per page: built at its first opening and
    // put into where.parent() each time it opens (the web UI's terminal
    // area, the terminal page's body). where.current() is the terminal it
    // searches and gives the focus back to on close — {term, searchAddon},
    // or null. Enter finds the next match, Shift+Enter the previous, Esc
    // closes. Returns {open, close}.
    function searchBar(where) {
        let bar = null;
        let input = null;

        const button = (title, text) => {
            const b = document.createElement("button");
            b.className = "search-btn";
            b.setAttribute("title", title);
            b.appendChild(document.createTextNode(text));
            return b;
        };

        function ensure() {
            if (bar) return bar;
            input = document.createElement("input");
            input.setAttribute("type", "text");
            input.setAttribute("placeholder", "Search…");
            input.setAttribute("spellcheck", "false");
            const prev = button("Previous (Shift+Enter)", "↑");
            const next = button("Next (Enter)", "↓");
            const closeBtn = button("Close (Esc)", "×");

            bar = document.createElement("div");
            bar.className = "search-bar hidden";
            for (const c of [input, prev, next, closeBtn]) bar.appendChild(c);

            const find = (forward) => {
                const t = where.current();
                if (!t || !t.searchAddon || !input.value) return;
                const opts = { regex: false, wholeWord: false, caseSensitive: false };
                if (forward) t.searchAddon.findNext(input.value, opts);
                else t.searchAddon.findPrevious(input.value, opts);
            };
            input.oninput = () => find(true);
            input.onkeydown = (e) => {
                if (e.key === "Enter") { find(!e.shiftKey); e.preventDefault(); }
                else if (e.key === "Escape") { close(); e.preventDefault(); }
            };
            next.onclick = () => find(true);
            prev.onclick = () => find(false);
            closeBtn.onclick = close;
            return bar;
        }

        function open() {
            ensure();
            const parent = where.parent();
            if (parent && bar.parentElement !== parent) parent.appendChild(bar);
            bar.classList.remove("hidden");
            input.focus();
            input.select();
        }

        function close() {
            if (bar) bar.classList.add("hidden");
            const t = where.current();
            if (t && t.term) t.term.focus();
        }

        return { open, close };
    }

    // ---- the terminal page (terminal.html, a Research tab's rs-terminal/) --

    // The page's settings: written by the Research page on the same address
    // (from what the web UI sends it), read here at start and at each change.
    const PAGE_SETTINGS_KEY = "rs-terminal-settings";
    // The terminal's socket on this address; the server holds the project's
    // sign-in, so the page sends only the terminal's size.
    const PAGE_SOCKET_PATH = "/rs-terminal/socket";
    // Each settings field and the type it must have to be used; a field of
    // another type is left to xterm's own default.
    const PAGE_SETTING_TYPES = {
        cursorBlink: "boolean", cursorStyle: "string", fontFamily: "string",
        fontSize: "number", theme: "object", scrollback: "number",
        copyOnSelect: "boolean",
    };
    // Options that change cell metrics: written to a live terminal only while
    // its pad has a size (an option set while hidden leaves stale cell
    // metrics that every later fit feeds to the pty), else at the next resize.
    const PAGE_METRIC_FIELDS = ["fontSize", "fontFamily"];
    // Options that leave the cell metrics alone: written at once.
    const PAGE_LIVE_FIELDS = ["theme", "cursorStyle", "cursorBlink", "scrollback"];

    // The stored text as settings, or null when it is absent or not a JSON
    // object. Only the fields of the right type are kept.
    function parsePageSettings(raw) {
        if (typeof raw !== "string" || !raw) return null;
        let v;
        try { v = JSON.parse(raw); } catch (_) { return null; }
        if (!v || typeof v !== "object" || Array.isArray(v)) return null;
        const out = {};
        for (const [k, type] of Object.entries(PAGE_SETTING_TYPES)) {
            const x = v[k];
            if (typeof x !== type || x === null) continue;
            if (type === "number" && !Number.isFinite(x)) continue;
            if (type === "object" && Array.isArray(x)) continue;
            out[k] = x;
        }
        return out;
    }

    function readPageSettings() {
        let raw = null;
        try { raw = localStorage.getItem(PAGE_SETTINGS_KEY); } catch (_) { raw = null; }
        return parsePageSettings(raw) || {};
    }

    // The page's background is the terminal palette's (terminal.css paints
    // the body with --xterm-bg), so the pad's inset and the row-rounding
    // strip match the terminal, as the web UI's pane frame does.
    function paintPageBackground(settings) {
        const bg = settings.theme && settings.theme.background;
        if (typeof bg === "string") {
            document.documentElement.style.setProperty("--xterm-bg", bg);
        } else {
            document.documentElement.style.removeProperty("--xterm-bg");
        }
    }

    // One grey line, the web UI terminals' notice look.
    function noticeLine(text) {
        return `\r\n\x1b[90m${text}\x1b[0m`;
    }

    // The terminal page: one terminal filling the window, joined to the
    // project's terminal session over this address's socket. A connection
    // that ends says so, and the next key pressed connects again (into the
    // same terminal; that key is not sent).
    function startPage() {
        const pad = document.querySelector(".terminal-pad");
        if (!pad) return;
        let settings = readPageSettings();
        paintPageBackground(settings);

        let entry = null;
        let socket = null;
        const openSocket = () =>
            (socket && socket.readyState === WebSocket.OPEN ? socket : null);
        const search = searchBar({
            parent: () => document.body,
            current: () => entry,
        });
        entry = create(pad, settings, {
            openSearch: search.open,
            copyOnSelect: () => settings.copyOnSelect === true,
            socket: openSocket,
        });
        const { term, fitAddon } = entry;

        const padShown = () => pad.clientWidth > 0 && pad.clientHeight > 0;
        // The sole live writer of the metric options on this page: only
        // while the pad has a size, and always before a fit, so the fit
        // consumes the fresh measure.
        const syncMetrics = () => {
            if (!padShown()) return;
            for (const k of PAGE_METRIC_FIELDS) {
                if (settings[k] !== undefined && term.options[k] !== settings[k]) {
                    term.options[k] = settings[k];
                }
            }
        };
        const refit = () => {
            if (!padShown()) return;
            syncMetrics();
            try { fitAddon.fit(); } catch (_) {}
        };
        new ResizeObserver(refit).observe(pad);

        // A change written by the Research page. Removed or unreadable: the
        // open terminal keeps what it has.
        window.addEventListener("storage", (ev) => {
            if (ev.key !== PAGE_SETTINGS_KEY) return;
            const next = parsePageSettings(ev.newValue);
            if (!next) return;
            settings = next;
            paintPageBackground(settings);
            for (const k of PAGE_LIVE_FIELDS) {
                if (settings[k] === undefined) continue;
                try { term.options[k] = settings[k]; } catch (_) {}
            }
            refit();
        });

        // The Research page frames this one: a click anywhere in the frame
        // should land in the terminal, unless the search bar has the focus.
        window.addEventListener("focus", () => {
            const a = document.activeElement;
            if (a && a.closest && a.closest(".search-bar")) return;
            term.focus();
        });

        let ended = false;   // the connection ended: the next key connects again
        const encoder = new TextEncoder();

        const control = (ctrl) => {
            if (!ctrl || typeof ctrl !== "object") return;
            if (ctrl.type === "error") {
                term.writeln(noticeLine(String(ctrl.msg)));
            } else if (ctrl.type === "auth_failed") {
                term.writeln(noticeLine(
                    "[the project's sign-in was refused — open the Research tab "
                    + "again from the web UI]"));
            } else if (ctrl.type === "fingerprint_mismatch") {
                term.writeln(noticeLine(
                    "[the project's key changed — open the Research tab again "
                    + "from the web UI]"));
            }
        };

        const connect = () => {
            const ws = new WebSocket(`wss://${location.host}${PAGE_SOCKET_PATH}`);
            ws.binaryType = "arraybuffer";
            socket = ws;
            ws.onopen = () => {
                refit();
                ws.send(JSON.stringify({ type: "connect", rows: term.rows, cols: term.cols }));
            };
            ws.onmessage = (ev) => {
                if (typeof ev.data === "string") {
                    let ctrl;
                    try { ctrl = JSON.parse(ev.data); } catch (_) { return; }
                    control(ctrl);
                } else {
                    term.write(new Uint8Array(ev.data));
                }
            };
            ws.onclose = () => {
                if (socket !== ws) return;
                socket = null;
                ended = true;
                term.writeln(noticeLine("[disconnected — press any key to reconnect]"));
            };
        };

        // A key after the end connects again; the new socket is not open
        // yet, so that key's data goes nowhere.
        term.onKey(() => {
            if (!ended) return;
            ended = false;
            connect();
        });
        term.onData((d) => {
            if (socket && socket.readyState === WebSocket.OPEN) {
                socket.send(encoder.encode(d));
            }
        });
        term.onResize(({ rows, cols }) => {
            if (socket && socket.readyState === WebSocket.OPEN) {
                socket.send(JSON.stringify({ type: "resize", rows, cols }));
            }
        });

        connect();
    }

    return { create, searchBar, startPage };
})();

if (document.documentElement.hasAttribute("data-rs-terminal-page")) {
    RSTerminal.startPage();
}
