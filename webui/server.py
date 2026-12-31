"""Research Sandbox webui — service-aware browser front for project containers.

Two service kinds: `ssh` (WS-wrapped, browser xterm.js terminal) and `http`
(reverse-proxied with a per-project session cookie issued by /session/<proj>).
The project container's DNS name (`rs-project-<proj>`) is the only handle
the webui has on each project — no docker socket, no host mounts; connectivity
is via `docker network connect` of this container to every `rs-net-<project>`.
"""
import asyncio
import base64
import contextlib
import errno
import hashlib
import html
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import signal
import socket
import ssl
import stat
import struct
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

import asyncssh
import markdown
from aiohttp import web, ClientSession, ClientTimeout, TraceConfig, UnixConnector, WSMsgType
from multidict import CIMultiDict
from yarl import URL
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

import services


logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("webui")

STATIC_DIR = Path(__file__).parent / "static"
TLS_DIR = Path(os.environ.get("WEBUI_TLS_DIR", "/app/tls"))
# Listen address: NOT a module setting. main() derives it from the router
# network's subnet (WEBUI_LISTEN_SUBNET, passed by `research webui start`) via
# services.listen_address, so every listener binds the webui's rs-sandbox
# address and nothing else — a connection from a project network is refused at
# the socket (B156). There is deliberately no wildcard default. A project that
# routes to that address anyway is refused by _from_project (B281).
# Listen port is fixed to match the Dockerfile's EXPOSE; the host-side
# WEBUI_PORT changes the host:container mapping in docker-compose, never the
# in-container listen port.
LISTEN_PORT = 7777
# The HOST port the operator's browser reaches the UI on (WEBUI_PORT, passed in
# by compose) — distinct from LISTEN_PORT. Used ONLY to namespace the cookie
# names (services.broker_cookie_name / session_cookie_name, B73): cookies are
# host-keyed and port-blind, so two webuis at one hostname are told apart by
# this port alone. The default is a lockstep with compose's ${WEBUI_PORT:-7777};
# int() makes a malformed value fail loudly at start, like ORIGIN_PORT_LO.
PUBLISHED_PORT = int(os.environ.get("WEBUI_PORT", "7777"))
LOOPBACK_HOST = "127.0.0.1"
HOST_BIND = os.environ.get("WEBUI_BIND", "127.0.0.1")

# Container DNS prefix — the webui reaches each project's container at
# `rs-project-<name>` over the per-project bridge it's been network-connected
# to. Mirrors `container_name_for(project)` in research.py.
PROJECT_CONTAINER_PREFIX = "rs-project-"

# Session TTL for the /session/<proj>-issued cookie (and the Gitea, Aldine and
# Research view mints). Eight hours = one full work day. Every mint answers
# `expires_in`, and the page repeats the mint while a framed tab that uses the
# session is open (app.js, tabSessionMinted), so an open tab never reaches it;
# no re-prompt for the master password (the SPA still has the SSH credential
# in the vault; under unified login the same password also yields the broker
# login proof).
SESSION_TTL_SECONDS = 8 * 60 * 60

# How long a TCP probe waits before declaring a per-project service down.
# Used both by the legacy /probe endpoint and by project_services_handler's
# enumeration. 3s is the number /probe shipped with in W1; kept consistent.
TCP_PROBE_TIMEOUT_SECONDS = 3.0

# A terminal websocket (/ws and a Research tab's rs-terminal/socket): how long
# the server waits for the browser's first `connect` message, and the
# websocket heartbeat. Both are the values /ws has always used: the browser
# sends `connect` as soon as the socket opens, so 10 s only ever runs out for
# a client that will never send one; the 30 s ping keeps an idle terminal's
# socket alive through proxies and notices a vanished browser.
TERMINAL_CONNECT_WAIT_SECONDS = 10
TERMINAL_WS_HEARTBEAT_SECONDS = 30

# An image pasted into a terminal is saved in that terminal's container as
# /tmp/pasted-image-<random>.<ext>. 8 random bytes: short enough to read in a
# prompt, and a name that is already taken is refused, never overwritten.
PASTED_IMAGE_PATH = "/tmp/pasted-image-{}.{}"
PASTED_IMAGE_NAME_BYTES = 8
# Why a pasted image was not saved: what the failed command printed, and the
# sentence the browser shows for it (the last one when nothing matches).
PASTED_IMAGE_FAILURES = (
    ("No space left on device", "The image was not saved: the disk is full."),
    ("is not running", "The image was not saved: the box is not running."),
    ("No such container", "The image was not saved: the box is not running."),
    ("", "The image could not be saved in this container."),
)

# The web check of a detected app (STAGE_AUTO_PORTS) waits this long for the
# first reply bytes after sending `HEAD /` (the connect itself keeps the probe
# timeout above). Measured dev servers answer in milliseconds (busybox httpd and
# vite under 10 ms, 2026-10-25); the wait matters only for servers that build a
# page before answering it. A timeout is cached as "not a web app" until the
# socket is re-created, so take most of the 15 s tab-strip refresh window. A
# refresh that runs long only delays that project's next one (the browser keeps
# one detection per project in flight), so the bound is about how late a tab
# may appear, not about overlap.
HTTP_CHECK_REPLY_TIMEOUT_S = 10.0

# How many web checks run at once across the whole webui, and how many one
# detection starts. Each check holds a socket, and the webui runs with the
# container's default soft limit of 1024 descriptors (measured: `docker exec
# rs-webui` reports 1024/524288) shared with every browser connection, SSH
# session and broker call. A real project has a handful of web ports, so 32
# checks in flight use about 3% of the limit while never slowing a normal
# refresh; a container that opens thousands of listeners has the rest checked
# 32 at a time on later refreshes — ports not yet tried with their current
# sockets first, then re-checks in the order they were last tried, so no port
# waits forever behind others — and costs the webui at most 32 sockets.
HTTP_CHECK_CONCURRENCY = 32

# Read-side mount of the host projects folder. The per-project markers (the
# rail badge), the services/ports registries and the
# user-triggered disk sizing all read from this tree. Compose mounts it `:ro`;
# the server further enforces project names match a strict regex and resolve
# inside this root.
PROJECTS_ROOT = Path(os.environ.get("RS_PROJECTS_ROOT", "/projects"))

# Project-name regex mirrors the host-side validator's character class.
# Passed straight from a query string, so the regex is the only barrier
# between client input and a Path join.
PROJECT_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]+$")

# HTTP hop-by-hop headers that must NOT be forwarded across a proxy boundary
# per RFC 7230 §6.1. Stripped both inbound (request → upstream) and outbound
# (upstream → response). aiohttp ClientSession adds its own connection
# management; copying these would confuse it.
HOP_BY_HOP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host",
    "content-length",
})

# Response-direction drop set: hop-by-hop PLUS X-Frame-Options. Apps like Gitea
# send `X-Frame-Options: SAMEORIGIN`; under the retired path proxy the iframe
# was same-origin with the SPA so it passed, but a per-editor origin port is
# cross-origin to the SPA and the browser refuses to frame the response
# ("<host> refused to connect"). The proxied content is session-gated and
# framed only by our own SPA, so the clickjacking protection XFO provided has
# no meaning inside that boundary — strip it. Request direction keeps the
# plain hop-by-hop set.
# Clear-Site-Data is dropped too: a project's page would otherwise make the
# browser wipe every cookie of this host, signing the operator out of
# Management, every project and Gitea.
RESPONSE_DROP_HEADERS = HOP_BY_HOP_HEADERS | frozenset({"x-frame-options",
                                                        "clear-site-data"})

# Tab session map: SHA-256 of the cookie token (hex) → {"project": str,
# "expires": float}; "project" is a project name or the Gitea/Aldine sentinel.
# Single-process webui; no cross-process sharing needed. Saved to SESSIONS_FILE
# at every mint and read at start, so a webui restart keeps every tab's session;
# only the hash is kept, so the file holds nothing usable as a cookie. Stale
# entries are dropped lazily on lookup and at every save.
SESSIONS: dict[str, dict] = {}

# In-memory SSH sign-in per project: project → {"host", "port", "username",
# "password"}. Set where a project's tab session is minted with a working
# sign-in (/session/<project> after its SSH check; the Research page's
# /broker/research/session from the broker's `attach` answer), dropped when
# the project is destroyed. It is what the terminal on a Research tab's own
# address (rs-terminal/socket) signs in with, since the browser holds no
# credentials on that address. Memory only: never written to disk, never
# logged; a webui restart empties it (SESSIONS survive one).
PROJECT_SSH: dict[str, dict] = {}

# ---- per-editor browser-origin ports (origin isolation) -----------------
#
# Each in-project HTTP surface (the project's editor, box editor, exported-port
# app) is served on its OWN published webui port, giving it an isolated
# browser-storage origin (an origin is scheme+host+port; code-server keeps
# layout/Ports-view/recents in origin-scoped storage). Cookies are host-keyed
# and port-blind, so the root origin's session cookie for a project
# (services.session_cookie_name) reaches these ports with no extra handshake —
# cookies shared, storage isolated.
#
# The LO/HI defaults mirror .env.example / docker-compose.yml / cli/rscore.py
# (a 4-file lockstep); docker publishes exactly this range at container start,
# so a drifted value here would listen on unpublished ports. 100 ports bounds
# concurrent editor origins far above realistic single-operator use; the
# 101xx block dodges common dev-tool squatters. Exhaustion is loud (the
# service omits origin_url and logs), never a silent mis-assignment.
ORIGIN_PORT_LO = int(os.environ.get("WEBUI_ORIGIN_PORT_LO", "10100"))
ORIGIN_PORT_HI = int(os.environ.get("WEBUI_ORIGIN_PORT_HI", "10199"))

# Pass-through block (STAGE_PASSTHROUGH_PORTS): host ports forwarded as RAW TCP
# (no TLS termination, numbers preserved) into whichever project claimed them —
# see passthrough_conn_handler. Defaults are a 4-file lockstep with
# .env.example / docker-compose.yml / cli/rscore.py (this image cannot import
# rscore), pinned by the stage pytest as a source-text check.
PASSTHROUGH_PORT_LO = int(os.environ.get("WEBUI_PASSTHROUGH_PORT_LO", "10200"))
PASSTHROUGH_PORT_HI = int(os.environ.get("WEBUI_PASSTHROUGH_PORT_HI", "10299"))

# Webui-writable state (the rs-webui-state named volume; the TLS volume stays
# cert-only). Holds the persisted origin-port map.
STATE_DIR = Path(os.environ.get("WEBUI_STATE_DIR", "/app/state"))
ORIGIN_PORTS_FILE = STATE_DIR / "origin-ports.json"
# The saved SESSIONS map (hashes only, mode 0600).
SESSIONS_FILE = STATE_DIR / "sessions.json"

# One backup of the services on its way to or from the browser (the
# rs-services-transfer volume). The name is a LOCKSTEP with
# cli/service_backup.py TRANSFER_NAME, whose helper reads and writes it there.
TRANSFER_FILE = Path(os.environ.get("WEBUI_TRANSFER_DIR", "/app/transfer")) / "services.gpg"
# What one step of a transfer holds in memory. Half of it doubles the trips to a
# worker thread for the same file; ten times it holds 10 MiB for nothing, since
# the network takes less at a time.
TRANSFER_CHUNK_BYTES = 1024 * 1024

# The shared-gitea origin admission (STAGE_DEV_GITEA S3). The Services
# page's Gitea tab renders gitea on its OWN origin port like any http tab, but
# gitea is a NON-project upstream: the admission entry uses this sentinel as
# its "project". A leading '-' is unreachable under the project-name regex
# (alnum first char), so the sentinel can never collide with a real project —
# and the cookie-gate code works verbatim (the cookie name derives from
# entry["project"] → services.session_cookie_name(PUBLISHED_PORT, "-gitea-")).
# Minted by /broker/dev/gitea-session,
# which is Management-session-anchored (the broker cookie is Path=/broker — the
# reason the mint route lives under /broker/ — and never reaches port-root
# origins, which is why the mint sets a dedicated Path=/ cookie).
GITEA_ORIGIN_KEY = "-gitea-"
GITEA_ORIGIN_SERVICE = "gitea"
# Lockstep with cli/gitea.py GITEA_CONTAINER / GITEA_INNER_PORT (the webui
# cannot import cli/gitea.py — it would drag host-only deps into this image).
# Reachability is the compose bridge both containers share.
GITEA_UPSTREAM_HOST = "rs-gitea"
GITEA_UPSTREAM_PORT = 3000

# The shared Aldine origin: the same shape as the Gitea one above — a sentinel
# "project" (leading '-', unreachable under the project-name regex), a FIXED
# upstream no client value can pick, a session minted from the Management
# session by /broker/aldine/session. Lockstep with cli/aldine.py
# APP_CONTAINER / APP_PORT (the webui cannot import cli/). Reachability: RS
# connects this container to Aldine's own front network (rs-aldine-front),
# whose only other members are Aldine's app and the MCP gateway; Aldine runs
# with its own login off, which is why nothing else may reach it.
ALDINE_ORIGIN_KEY = "-aldine-"
ALDINE_ORIGIN_SERVICE = "aldine"
ALDINE_UPSTREAM_HOST = "rs-aldine"
ALDINE_UPSTREAM_PORT = 3000
# The non-project origin sentinels: the startup sweep keeps their entries (no
# project folder ever exists for them) and no forwarding header is added for
# them.
SHARED_ORIGIN_KEYS = (GITEA_ORIGIN_KEY, ALDINE_ORIGIN_KEY)

# The Research tab (`research`, a lab project's record page) stays on the
# project's own origin port, and each request is split by its path
# (_proxy_research): the reads (`api/…`) and the buttons' `call` go to the
# project's tracking service, or to the reader of its stopped record when that
# service cannot be connected to; every other path (the page's files) goes to
# the shared Research viewer. LOCKSTEP with cli/rscore.py
# RESEARCH_VIEWER_CONTAINER (the viewer's name on rs-research-front, the
# network the two share) and the viewer's port, which is the service's own
# (container/track/service.py PORT, services.py's `research` entry).
RESEARCH_SERVICE_ID = "research"
RESEARCH_VIEWER_HOST = "rs-research-viewer"
RESEARCH_DATA_PREFIX = "api/"
RESEARCH_CALL_PATH = "call"
# The readers' volume (rscore.TRACK_READERS_VOLUME), mounted read-only here by
# docker-compose.yml (LOCKSTEP): one folder per project, each holding the
# socket file its reader listens on (rscore.TRACK_READER_SOCKET's name).
TRACK_READERS_DIR = "/run/rs-track-readers"
TRACK_READER_SOCKET_NAME = "track.sock"
# Requests to the viewer and to a reader go without the browser's cookies:
# neither reads them, and the session cookies of every project on this host
# would otherwise reach them.
RESEARCH_DROP_HEADERS = HOP_BY_HOP_HEADERS | frozenset({"cookie"})

# The terminal on a Research tab's own address: everything under this one
# path prefix is answered by the webui itself, never by the viewer (whose
# page files have nothing under it). The page and its scripts come from the
# webui's own static folder through a FIXED table (a request path is never
# joined to a folder); `socket` is the terminal's websocket.
RS_TERMINAL_PREFIX = "rs-terminal"
RS_TERMINAL_SOCKET = "socket"
RS_TERMINAL_FILES = {
    "": ("terminal.html", "text/html; charset=utf-8"),
    "terminal.js": ("terminal.js", "application/javascript; charset=utf-8"),
    "terminal.css": ("terminal.css", "text/css; charset=utf-8"),
    "vendor/xterm.js": ("vendor/xterm.js", "application/javascript; charset=utf-8"),
    "vendor/xterm.css": ("vendor/xterm.css", "text/css; charset=utf-8"),
    "vendor/addon-fit.js": ("vendor/addon-fit.js", "application/javascript; charset=utf-8"),
    "vendor/addon-web-links.js": ("vendor/addon-web-links.js",
                                  "application/javascript; charset=utf-8"),
    "vendor/addon-webgl.js": ("vendor/addon-webgl.js", "application/javascript; charset=utf-8"),
    "vendor/addon-search.js": ("vendor/addon-search.js", "application/javascript; charset=utf-8"),
}
# What the Research tab's terminal says when the webui holds no sign-in for
# the project (none minted since the webui started, or the project was
# stopped when the Research page opened it). Reaches the browser verbatim.
RS_TERMINAL_NO_SIGN_IN = (
    "This terminal has no sign-in for the project yet. If the project is "
    "stopped, start it; then open its Research tab again from the web UI.")

# In-memory mirror of ORIGIN_PORTS_FILE: port(int) → {"project", "service"}.
# Loaded once at startup; every mutation persists synchronously. The table
# stores only the IDENTITY key — the upstream port is re-derived per request
# from the live registries (services / extensions.json / exported-ports.json),
# never from here, so a removed box or exported port stops proxying at once.
ORIGIN_PORTS: dict[int, dict] = {}

# The ports whose last (project, service) is gone, the one freed longest ago
# first; kept in ORIGIN_PORTS_FILE under "freed". A browser keeps what a page
# saved under its address, so a freed port is the last choice for a new tab
# (_origin_port_for). A file without the key has no history: its free ports
# count as never used.
ORIGIN_PORTS_FREED: list[int] = []

# The assignments found OUTSIDE the configured range at THIS start
# ({"port", "project", "service"}, sorted by port): their tabs get a new
# address with fresh browser-side state, and Host → Projects names them
# instead of the range change dropping them in silence. Memory only, never
# persisted, and never used to pick an upstream — nothing but the notice
# route reads it, so the identity-only table discipline above is untouched.
ORIGIN_PORTS_DROPPED: list[dict] = []


def _origin_table_load() -> None:
    """Populate ORIGIN_PORTS and ORIGIN_PORTS_FREED from disk (tolerant: a
    missing/invalid file or a malformed entry → skipped). Entries outside the
    configured range are kept OUT of the live table but recorded in
    ORIGIN_PORTS_DROPPED for the Host → Projects notice. Called once at
    startup; never rewrites the file."""
    ORIGIN_PORTS.clear()
    ORIGIN_PORTS_FREED.clear()
    ORIGIN_PORTS_DROPPED.clear()
    try:
        data = json.loads(ORIGIN_PORTS_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return
    kept, dropped = services.partition_origin_table(
        data, ORIGIN_PORT_LO, ORIGIN_PORT_HI)
    ORIGIN_PORTS.update(kept)
    ORIGIN_PORTS_DROPPED[:] = dropped
    freed = data.get("freed") if isinstance(data, dict) else None
    if isinstance(freed, list):
        ORIGIN_PORTS_FREED[:] = [p for p in freed if isinstance(p, int)]


def _origin_table_save() -> None:
    """Persist ORIGIN_PORTS and ORIGIN_PORTS_FREED atomically (tmp + replace;
    named volume, so no single-file-bind-mount inode concern). A write failure
    logs loudly — allocation still works in memory, but origins would
    reshuffle on the next restart, which the operator should know about."""
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = ORIGIN_PORTS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(
            {**{str(p): e for p, e in sorted(ORIGIN_PORTS.items())},
             "freed": ORIGIN_PORTS_FREED}, indent=2))
        tmp.replace(ORIGIN_PORTS_FILE)
    except OSError as e:
        log.error(f"origin-port map persist failed: {e} — "
                  "origins will reshuffle on webui restart")


def _origin_port_for(project: str, service_id: str) -> int | None:
    """Return the stable origin port for (project, service_id), allocating one
    on first sight: the lowest port never used before, else the one freed
    longest ago (ORIGIN_PORTS_FREED). MUST stay synchronous end-to-end (no
    awaits): project_services_handler has await-gather boundaries between its
    admission sections, and a read-modify-write spanning one would
    double-allocate under concurrent loads. None on pool exhaustion (caller
    omits origin_url; the tab shows nothing rather than a wrong origin).

    NOTE this is reachable from the unauthenticated GET /services/<project>
    (lazy allocation at tab synthesis) — bounded and accepted: only
    regex-validated, on-disk projects with actually-listening services get
    here, and the pool is finite + loud on exhaustion."""
    for port, entry in ORIGIN_PORTS.items():
        if entry["project"] == project and entry["service"] == service_id:
            return port
    free = [p for p in range(ORIGIN_PORT_LO, ORIGIN_PORT_HI + 1)
            if p not in ORIGIN_PORTS]
    if free:
        port = min(free, key=lambda p: (ORIGIN_PORTS_FREED.index(p)
                                        if p in ORIGIN_PORTS_FREED else -1))
        if port in ORIGIN_PORTS_FREED:
            ORIGIN_PORTS_FREED.remove(port)
        ORIGIN_PORTS[port] = {"project": project, "service": service_id}
        _origin_table_save()
        return port
    log.error(f"origin-port pool {ORIGIN_PORT_LO}-{ORIGIN_PORT_HI} exhausted "
              f"({project}/{service_id} gets no origin)")
    return None


def _origin_port_lookup(project: str, service_id: str) -> int | None:
    """The origin port ALREADY allocated to (project, service_id), or None.
    Never allocates: a box's web-app address is the origin its tab was opened
    at, which the services listing allocated before the tab could open."""
    for port, entry in ORIGIN_PORTS.items():
        if entry["project"] == project and entry["service"] == service_id:
            return port
    return None


def _origin_ports_free(project: str) -> None:
    """Release every port allocated to `project` (called on destroy). A freed
    port later reassigned inherits what the old tab saved in the browser under
    that address (an editor's recent files, an app's own data), which is why
    _origin_port_for hands freed ports out last."""
    stale = [p for p, e in ORIGIN_PORTS.items() if e["project"] == project]
    for p in stale:
        del ORIGIN_PORTS[p]
        ORIGIN_PORTS_FREED.append(p)
    if stale:
        _origin_table_save()
    # A destroyed project's moved-address notice is moot.
    ORIGIN_PORTS_DROPPED[:] = [e for e in ORIGIN_PORTS_DROPPED
                               if e["project"] != project]


def _origin_port_free_one(project: str, service_id: str) -> None:
    """Release the SINGLE origin slot for (project, service_id), if one is
    allocated — the per-service sibling of `_origin_ports_free`. Called when an
    exported port is unregistered (`port_remove`): the broker verb only edits the
    on-disk `exported-ports.json`, so the in-webui ORIGIN_PORTS table is ours to
    maintain. Without this, a registered exported port that ever allocated a slot
    (which is now EVERY registered port, since the tab is no longer probe-gated)
    leaks that slot until the project is destroyed. A removed box's editor gives
    its slot back the same way (`_run_op`)."""
    for p, e in list(ORIGIN_PORTS.items()):
        if e["project"] == project and e["service"] == service_id:
            del ORIGIN_PORTS[p]
            ORIGIN_PORTS_FREED.append(p)
            _origin_table_save()
            return


def _box_editor_gone(entry: dict) -> bool:
    """Whether an origin entry is the editor of a box its project no longer
    records. False whenever the project's extensions.json could not be read and
    parsed: that says nothing about its boxes, so their addresses stay."""
    if not entry["service"].startswith(services.BOX_EDITOR_ID_PREFIX):
        return False
    how, raw = _read_project_bounded(
        [entry["project"], "workspace", ".orchestrator", "extensions.json"],
        ACTIVITY_ORCH_MAX_BYTES)
    boxes = _parse_bounded_json(raw) if how == "ok" else None
    return (isinstance(boxes, dict)
            and entry["service"][len(services.BOX_EDITOR_ID_PREFIX):] not in boxes)


def _origin_table_sweep() -> None:
    """Startup GC: drop entries whose project no longer exists on disk
    (covers CLI-side destroys while the webui was down), and the editor
    entries of boxes a living project no longer has. Skipped entirely
    when PROJECTS_ROOT is missing/unreadable — a misconfigured mount must
    not wipe the table and reshuffle every origin."""
    try:
        if not PROJECTS_ROOT.is_dir():
            return
    except OSError:
        return
    stale = [p for p, e in ORIGIN_PORTS.items()
             if e["project"] not in SHARED_ORIGIN_KEYS
             and (_project_workspace(e["project"]) is None
                  or _box_editor_gone(e))]
    for p in stale:
        del ORIGIN_PORTS[p]
        ORIGIN_PORTS_FREED.append(p)
    if stale:
        _origin_table_save()
    # A project destroyed while the webui was down is not reported as moved
    # (same predicate, same readability gate: an unreadable mount reports
    # every dropped entry rather than none).
    ORIGIN_PORTS_DROPPED[:] = [
        e for e in ORIGIN_PORTS_DROPPED
        if e["project"] in SHARED_ORIGIN_KEYS
        or _project_workspace(e["project"]) is not None]


def _origin_dropped_log() -> None:
    """One startup warning naming every out-of-range assignment that survived
    the sweep — called AFTER `_origin_table_sweep`, so the log names exactly
    what the Host → Projects notice lists."""
    if not ORIGIN_PORTS_DROPPED:
        return
    names = ", ".join(f"{e['project']}/{e['service']}@{e['port']}"
                      for e in ORIGIN_PORTS_DROPPED)
    log.warning(f"origin ports outside the range {ORIGIN_PORT_LO}-"
                f"{ORIGIN_PORT_HI}: {names} — these tabs get a new address, "
                "where their browser-side state starts fresh")


def origin_ok(request: web.Request) -> bool:
    """Reject WS handshakes whose Origin isn't this server's own."""
    origin = request.headers.get("Origin", "")
    if not origin:
        return False
    parsed = urlparse(origin)
    return parsed.netloc == request.host


def from_own_page(request: web.Request) -> bool:
    """Whether a page on this very address sent the request. Either signal is
    enough: not every browser sends Sec-Fetch-Site on a websocket, and a form
    on a page that hides its referrer sends `Origin: null`."""
    return (request.headers.get("Sec-Fetch-Site") == "same-origin"
            or origin_ok(request))


# ===========================================================================
# Broker relay — management lifecycle via the host-side broker daemon.
#
# The webui holds NO docker socket and NO standing authority: it relays the
# operator's login PROOF (the browser's client-side derivation — the raw
# master password never reaches the webui) to the broker (which
# authenticates), then holds the broker-issued session token in *process
# memory*, keyed by an opaque webui cookie the browser gets. Every relay
# (reads included) requires that session, so a logged-out / network-reached
# webui can't enumerate or mutate anything.
#
# Wire protocol mirrors cli/broker.py::client_call (length-prefixed JSON over
# the broker's AF_UNIX socket) — cli/broker.py is the authoritative spec, and
# the bash acceptance test (this client → real broker) is the conformance check
# that catches drift between the two implementations.
# ===========================================================================

# The broker's run folder on the host is bind-mounted into the webui; this is the
# socket inside it. Parent-dir mount (not the socket file):
# the daemon recreates the socket on restart, and a single-file bind-mount pins
# the original inode.
RS_BROKER_SOCKET = os.environ.get("RS_BROKER_SOCKET", "/run/rs-broker/broker.sock")

# The shared Aldine's tab record: written by RS on the host (atomically, never
# by a project) into the broker's run folder, the one folder of host state
# this container mounts (read-only). MIRROR of paths.aldine_tab_record_file /
# aldine.TAB_RECORD_VERSION; shape {"version": 1, "on": bool, "projects": [names]}.
ALDINE_TAB_RECORD = Path(RS_BROKER_SOCKET).parent / "aldine.json"
ALDINE_TAB_RECORD_VERSION = 1
# The record is read on every tab-set request (GET /services/<p>), so a read
# is bounded. It holds one sorted project name per project wired to Aldine:
# a typical name is tens of bytes, so 1 MiB is room for over ten thousand
# wired projects — far past one installation — while reading and parsing that
# much costs milliseconds of the event loop. Half of it would still be ample;
# ten times it would let a damaged or replaced file stall every tab request
# for tens of milliseconds. A record past it gives no Aldine tab.
ALDINE_TAB_RECORD_MAX_BYTES = 1024 * 1024

_BROKER_LEN = struct.Struct(">I")
# A read verb is instant, and every slow verb (builds, reviews, dev provisions,
# project start/stop/update, create/destroy) answers at once because the broker
# runs it in a detached child. 30s covers the slowest verb the webui still
# relays inline (box add/remove and the dev ops run as background ops on
# BROKER_OP_TIMEOUT_S, below) while still failing fast on a hung daemon.
BROKER_CALL_TIMEOUT_S = 30

# Read-timeout for a webui-fired BACKGROUND op: box add and remove and the dev
# ops (Gitea start and discarding its previous copy, repo removal, consumer
# purge, password, the discard of a kept backup).
# They run inline on the broker's single serial accept thread; start/stop/update
# and create/destroy run in the broker's detached lanes instead. The destroy
# follow below also borrows this bound.
# Unlike the synchronous relays, the HTTP response already returned the op_id, so
# this timeout no longer bounds a request — its ONLY job is to terminalize an op
# whose daemon accepted the connection but never replied (a wedged daemon). A
# genuinely *down* broker still fails instantly at connect (FileNotFoundError /
# ConnectionRefused), independent of this value, so a large bound never delays
# real failure detection — it only stops cutting off a legitimately slow op.
# It must exceed the longest legitimate inline op on its own: enabling Gitea,
# which can pull its image and then waits up to about four minutes for it to
# answer. It does NOT cover an op queued behind another one on the serial broker
# (the queued wait counts against it): such an op can be reported as failed
# while the daemon still runs it, and shows its real state on the next refresh.
# Half (300s) would leave that image pull a minute; six times (3600s) would
# delay wedged-daemon detection to an hour.
BROKER_OP_TIMEOUT_S = 600

# Management sessions: opaque webui cookie → {cookie, broker_token, expires};
# `cookie` is the entry's own key, so a handler can end the session it used.
# Distinct from the per-project SSH SESSIONS map. Process-memory only; a webui
# restart drops them (re-login), mirroring the broker's own in-daemon token store.
BROKER_SESSIONS: dict[str, dict] = {}
# Namespaced by the published UI port (B73): a second webui at the same
# hostname must not overwrite this one's Management login.
BROKER_COOKIE = services.broker_cookie_name(PUBLISHED_PORT)

# Whether the last broker reply said the daemon runs older code than is on the
# host ("stale": true in the envelope). One webui, one operator: the last reply
# wins, and the first reply from a restarted broker clears it.
_BROKER_CODE = {"stale": False}

# Per-operation progress (WEBUI_OPLOG). The broker writes a per-op view log
# under run/oplogs/; run/ is RO-mounted at the socket's parent dir, so the
# webui reads the view file directly — out-of-band from the one-shot socket, so
# it can poll while the op is still in flight.
RS_BROKER_OPLOG_DIR = str(Path(RS_BROKER_SOCKET).parent / "oplogs")

# A destroy runs in the broker's detached child, so this webui learns it
# finished only from the op's view log: a background task follows that log to
# its terminal and, on done, forgets what the webui holds for the project (its
# origin ports, SSH sign-in, detection state). It polls at the browser's own
# op-log tail cadence (app.js OP_POLL_INTERVAL_MS, 600 ms), so the cleanup lands
# about when the page sees the destroy finish. Half of it only doubles reads of
# a small local file; ten times it would leave a re-created same-name project
# seconds in which it inherits the old one's addresses.
DESTROY_FOLLOW_POLL_S = 0.6
# The follow gives up after the webui's wait for a broker op (BROKER_OP_TIMEOUT_S)
# rather than a bound of its own: a destroy in the broker's detached child has
# no bound to mirror, and a child killed before its terminal never writes one.
# The startup sweep stays the backstop for what this misses.
DESTROY_FOLLOW_LIMIT_S = BROKER_OP_TIMEOUT_S
# One poll reads at most this much of the view log; the byte cursor advances, so
# a larger log is read over more polls, never lost. Mirrors the broker's own
# OP_TAIL_MAX_BYTES (64 KiB, one reply frame), far past a destroy's milestones.
DESTROY_FOLLOW_READ_MAX_BYTES = 64 * 1024


# In-process op handles: op_id → {"state","result","task","broker_token"}.
# state ∈ {"running","ok","failed"}. The browser gets the op_id immediately and
# polls the log file (durable) + this status (the structured verb result on
# completion). Add-only for now (mirrors the broker's add-only file retention);
# a webui restart drops it, after which the browser falls back to the log's
# terminal milestone. NOTE for the deferred retention work: a completed `create`
# result carries the project ssh_password, so it lingers here keyed by op_id for
# the webui's lifetime — when retention lands, evict OP_RUNS entries (and
# consider dropping entry["result"] once the browser has fetched it).
OP_RUNS: dict[str, dict] = {}

# op_id names a file on both sides; validate it as a safe basename before it
# does. Mirror of cli/broker.py::_OP_ID_RE — first char alnum, rest
# alnum/dot/dash/underscore: no separator, no leading dot, so traversal is out.
_OP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Global login rate-limit. NOT per-IP: behind tailscale / a reverse proxy the
# source IP collapses to one address (per-IP would lock everyone out) or is
# spoofable; a global cap is unspoofable and simple. The broker's scrypt verify
# (~tens of ms each) is the real brute-force throttle — this is a bounded
# backstop. 10 failures within 60s trips a 60s auto-clearing lockout: a human
# fat-fingering never trips it; a script is throttled to ~10 tries/min atop
# scrypt's cost. Half (5) risks false-tripping a fumbling human; 10x (100) is
# too loose to matter.
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 60
LOGIN_LOCKOUT_SECONDS = 60


class LoginLimiter:
    """Global failed-login limiter with a bounded, auto-clearing lockout. `now`
    is injectable so the cooldown is testable without sleeping."""

    def __init__(self, max_failures=LOGIN_MAX_FAILURES,
                 window_s=LOGIN_WINDOW_SECONDS, lockout_s=LOGIN_LOCKOUT_SECONDS,
                 now=time.time):
        self._max = max_failures
        self._window = window_s
        self._lockout = lockout_s
        self._now = now
        self._failures: list[float] = []
        self._locked_until = 0.0

    def retry_after(self) -> int:
        """Seconds remaining on the lockout, or 0 if not currently locked."""
        return max(0, int(self._locked_until - self._now()))

    def record_failure(self) -> None:
        now = self._now()
        self._failures = [t for t in self._failures if now - t < self._window]
        self._failures.append(now)
        if len(self._failures) >= self._max:
            self._locked_until = now + self._lockout
            self._failures.clear()

    def record_success(self) -> None:
        self._failures.clear()
        self._locked_until = 0.0


LOGIN_LIMITER = LoginLimiter()


class BrokerUnavailable(Exception):
    """Broker socket missing / unreachable / mid-frame close."""


class BrokerForbidden(Exception):
    """Broker peer-uid reject — the webui's uid != the broker's (the
    uid-equality contract). Distinct from unreachable so the SPA can show the
    'uid match?' message rather than a generic outage."""


async def broker_call(verb: str, args: dict | None = None, *,
                      token: str | None = None, op_id: str | None = None,
                      timeout: float = BROKER_CALL_TIMEOUT_S) -> dict:
    """Send one framed request to the broker and return the parsed reply.
    Async mirror of cli/broker.py::client_call. Raises BrokerUnavailable /
    BrokerForbidden; otherwise returns the reply dict (which may itself be an
    {ok:false,...} application error such as unauthorized/validation/failed).
    `op_id`, optional + backward-compatible like `token`, keys the broker's
    per-op progress log for a write verb."""
    payload = {"verb": verb, "args": args or {}}
    if token is not None:
        payload["token"] = token
    if op_id is not None:
        payload["op_id"] = op_id
    data = json.dumps(payload).encode()
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_unix_connection(RS_BROKER_SOCKET), timeout=timeout)
    except (FileNotFoundError, ConnectionRefusedError, OSError) as e:
        raise BrokerUnavailable(str(e))
    try:
        writer.write(_BROKER_LEN.pack(len(data)) + data)
        await writer.drain()
        hdr = await asyncio.wait_for(
            reader.readexactly(_BROKER_LEN.size), timeout=timeout)
        (n,) = _BROKER_LEN.unpack(hdr)
        body = await asyncio.wait_for(reader.readexactly(n), timeout=timeout)
    except (asyncio.IncompleteReadError, asyncio.TimeoutError, OSError) as e:
        raise BrokerUnavailable(str(e))
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
    reply = json.loads(body)
    _BROKER_CODE["stale"] = reply.get("stale") is True
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "forbidden"):
        raise BrokerForbidden(reply["error"].get("message", "forbidden"))
    return reply


def _broker_session(request: web.Request) -> dict | None:
    """The live management session for this request (the first one, when the
    cookie comes more than once), or None. GC's an expired entry on lookup."""
    for tok in services.cookie_values(request.headers.getall("Cookie", []),
                                      BROKER_COOKIE):
        s = BROKER_SESSIONS.get(tok)
        if not s:
            continue
        if time.time() > s["expires"]:
            BROKER_SESSIONS.pop(tok, None)
            continue
        return s
    return None


async def _relay(request: web.Request, verb: str,
                 args: dict | None = None, *,
                 timeout: float = BROKER_CALL_TIMEOUT_S) -> tuple[int, dict]:
    """Gated relay: require a management session, call the broker with its
    token, map every failure to an (http_status, body) pair."""
    s = _broker_session(request)
    if s is None:
        return 401, {"ok": False, "error": {"kind": "unauthorized"}}
    try:
        reply = await broker_call(verb, args, token=s["broker_token"], timeout=timeout)
    except BrokerUnavailable:
        return 503, {"ok": False, "error": {"kind": "broker_unavailable"}}
    except BrokerForbidden:
        return 403, {"ok": False, "error": {"kind": "forbidden"}}
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        # Broker token expired/invalid → drop the webui session too.
        BROKER_SESSIONS.pop(s["cookie"], None)
        return 401, {"ok": False, "error": {"kind": "unauthorized"}}
    return 200, reply


async def broker_login_handler(request: web.Request) -> web.Response:
    """POST /broker/login {proof} — relay to the broker; on success mint a
    management session cookie holding the broker token server-side. `proof` is
    the browser's client-side login derivation (PBKDF2 over a public
    domain-separation salt) — the raw master password never reaches the webui,
    so neither the webui nor the broker can derive the vault key from it."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    wait = LOGIN_LIMITER.retry_after()
    if wait > 0:
        return web.json_response(
            {"ok": False, "error": {"kind": "rate_limited", "retry_after": wait}},
            status=429, headers={"Retry-After": str(wait)})
    try:
        body = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    proof = body.get("proof")
    if not isinstance(proof, str):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    try:
        reply = await broker_call("login", {"proof": proof})
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if not reply.get("ok"):
        LOGIN_LIMITER.record_failure()
        return web.json_response(
            {"ok": False, "error": {"kind": "auth"}}, status=401)
    LOGIN_LIMITER.record_success()
    result = reply["result"]
    cookie = secrets.token_urlsafe(32)
    expires_at = float(result.get("expires_at", time.time()))
    BROKER_SESSIONS[cookie] = {
        "cookie": cookie,
        "broker_token": result["token"],
        "expires": expires_at,
    }
    max_age = max(0, int(expires_at - time.time()))
    response = web.json_response({"ok": True})
    response.set_cookie(
        BROKER_COOKIE, cookie, path="/broker",
        httponly=True, secure=True, samesite="Strict", max_age=max_age)
    return response


async def broker_logout_handler(request: web.Request) -> web.Response:
    """POST /broker/logout — revoke the broker token, drop the session, clear
    the cookie. Always 200 (idempotent)."""
    s = _broker_session(request)
    if s is not None:
        try:
            await broker_call("logout", token=s["broker_token"])
        except (BrokerUnavailable, BrokerForbidden):
            pass
        BROKER_SESSIONS.pop(s["cookie"], None)
    response = web.json_response({"ok": True})
    response.del_cookie(BROKER_COOKIE, path="/broker")
    return response


async def broker_projects_handler(request: web.Request) -> web.Response:
    """GET /broker/projects — the host's authoritative project list (gated).
    The SameSite=Strict session cookie is the CSRF defense for this read."""
    status, body = await _relay(request, "list")
    return web.json_response(body, status=status)


async def broker_working_modes_handler(request: web.Request) -> web.Response:
    """GET /broker/working-modes — RS's working modes (id, label, description,
    subagents) for the mode cards and the Doer/Checker rows (gated). The
    catalog sits outside the webui image, so this relay is the browser's only
    source; it is apart from /broker/models so either catalog can fail alone.
    SameSite=Strict cookie is the CSRF defense for this read, mirroring
    /broker/workflows."""
    status, body = await _relay(request, "working_modes")
    return web.json_response(body, status=status)


async def broker_test_policies_handler(request: web.Request) -> web.Response:
    """GET /broker/test-policies — RS's test policies (id, label, description)
    for the Test policy cards (gated). The catalog sits outside the webui image,
    so this relay is the browser's only source; it is apart from
    /broker/working-modes so either catalog can fail alone. SameSite=Strict
    cookie is the CSRF defense for this read, mirroring /broker/working-modes."""
    status, body = await _relay(request, "test_policies")
    return web.json_response(body, status=status)


async def broker_workflows_handler(request: web.Request) -> web.Response:
    """GET /broker/workflows — the store catalog (built-ins + BYO), the agent
    enum, and the default workflow, for the create form's pickers (gated). The
    webui image has no `cli/`, so this relay to the broker's in-process
    `workflow.load_catalog()` is the only way the browser learns the catalog.
    SameSite=Strict cookie is the CSRF defense for this read, mirroring
    /broker/projects."""
    status, body = await _relay(request, "workflows")
    return web.json_response(body, status=status)


async def broker_models_handler(request: web.Request) -> web.Response:
    """GET /broker/models — the agent model catalog + the merged per-container-type
    defaults, for every model picker (create dialog, the per-project config box,
    the box window, the dev card).

    The webui image cannot read `models/` itself: the directory sits at the repo
    root, OUTSIDE the scoped ./webui build context, so it is not in the image at
    all. This relay to the broker's in-process `model_catalog.payload()` is the
    browser's only source — and because every control pre-selects from the same
    `defaults` the verbs fall back to, the browser and the CLI cannot diverge.
    SameSite=Strict cookie is the CSRF defense for this read (mirrors
    /broker/workflows)."""
    status, body = await _relay(request, "models", {"contexts": request.query.get("contexts") == "1"})
    return web.json_response(body, status=status)


async def broker_models_default_handler(request: web.Request) -> web.Response:
    """POST /broker/models/default {type, model, effort} | {type, clear:true} —
    set or clear one container type's default pair in the operator's untracked
    override file (the rows of Host → Defaults; the
    broker verb accepts any catalog type). Origin-checked because it POSTs and
    writes host state. Args are HAND-PICKED — this handler is the fourth leg of
    the request-field ↔ MODEL_DEFAULT_WEBUI_FIELDS ↔ app.js payload lockstep,
    so a new field must be added here too or it is dropped silently before the
    broker ever sees it. Values pass through raw; the broker-side request
    refuses bad shapes (e.g. a non-bool clear) with a clean envelope."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"type": body.get("type"),
            "model": body.get("model", ""),
            "effort": body.get("effort", ""),
            "clear": body.get("clear", False)}
    status, reply = await _relay(request, "model_default_set", args)
    return web.json_response(reply, status=status)


async def broker_settings_handler(request: web.Request) -> web.Response:
    """GET /broker/settings — the host settings (the Host → Defaults
    → Settings section: the project task cap, its default and bounds, and the
    problem text when the settings file is damaged). SameSite=Strict cookie is
    the CSRF defense for this read (mirrors /broker/models)."""
    status, body = await _relay(request, "host_settings")
    return web.json_response(body, status=status)


async def broker_settings_set_handler(request: web.Request) -> web.Response:
    """POST /broker/settings {pids_limit} | {reset:true} |
    {release_min_age_days} | {reset_release_min_age:true} — save the project
    task cap or the hold on new releases, or put one of them back to its
    default (the hold's default is off). Origin-checked because it POSTs and
    writes host state. Args are HAND-PICKED — this handler is the fourth leg of
    the request-field ↔ HOST_SETTINGS_SET_WEBUI_FIELDS ↔ app.js payload
    lockstep. An absent key is sent as absent (never a default), so the
    broker-side request sees exactly what the browser sent and refuses bad
    shapes with a clean envelope."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {k: body[k] for k in ("pids_limit", "reset", "release_min_age_days",
                                 "reset_release_min_age", "allowlist",
                                 "reset_allowlist") if k in body}
    status, reply = await _relay(request, "host_settings_set", args)
    return web.json_response(reply, status=status)


async def broker_pin_reset_handler(request: web.Request) -> web.Response:
    """POST /broker/software/pin-reset {key} — put one version pin back to the
    value this installation ships, by removing its key from the untracked
    versions.local.env override (the Host → Software tab's "Use repo version"
    button). Origin-checked because it POSTs and writes host state. Args are
    HAND-PICKED — this handler is the fourth leg of the request-field ↔
    PIN_RESET_WEBUI_FIELDS ↔ app.js payload lockstep. The value passes through
    raw; the broker-side request refuses anything that is not a resettable pin
    with a clean envelope."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"key": body.get("key")}
    status, reply = await _relay(request, "pin_reset", args)
    return web.json_response(reply, status=status)


async def broker_software_handler(request: web.Request) -> web.Response:
    """GET /broker/software — read-only status of the host's agent/editor/reader
    dists, the built image fleet, and the effective version pins (gated). Mirrors
    /broker/workflows: a no-args broker read; the SameSite=Strict cookie is the
    CSRF defense. The per-dist refresh preview + apply are separate endpoints
    (/broker/software/refresh-check and /broker/software/build)."""
    status, body = await _relay(request, "software_status")
    return web.json_response(body, status=status)


# --- Services → MCP: the gateway's server list ------------------------------
# MIRROR of cli/broker.py MAX_REQUEST_BYTES (the webui cannot import the
# broker; a pytest pins the two equal). The broker refuses a larger frame
# without reading it, which a large enough body turns into a broken pipe —
# read here as "broker unreachable". An entry with secret headers is the one
# request whose size the operator controls, so its size is refused here first.
BROKER_MAX_REQUEST_BYTES = 64 * 1024


def _broker_frame_len(verb: str, args: dict, token: str,
                      op_id: str | None = None) -> int:
    """The length of the frame broker_call would send (same encoding)."""
    payload = {"verb": verb, "args": args, "token": token}
    if op_id is not None:
        payload["op_id"] = op_id
    return len(json.dumps(payload).encode())


async def broker_mcp_servers_handler(request: web.Request) -> web.Response:
    """GET /broker/mcp/servers — the gateway's servers (secret headers by NAME
    only), the gateway's state and the list's state. Session-gated read."""
    status, body = await _relay(request, "mcp_server_list")
    return web.json_response(body, status=status)


# verb per action, and the body keys each may carry — the hand-picked leg of
# the request-field ↔ MCP_SERVER_*_WEBUI_FIELDS ↔ app.js payload lockstep.
_MCP_SERVER_ACTIONS = {
    "add": ("mcp_server_add", ("name", "url", "description", "headers")),
    # A pasted configuration → drafts of the Add form; saves nothing.
    "draft": ("mcp_server_draft", ("text",)),
    "edit": ("mcp_server_edit", ("name", "url", "description",
                                 "headers_set", "headers_remove")),
    # The tick for new projects.
    "default": ("mcp_server_default", ("name", "default")),
    "remove": ("mcp_server_remove", ("name",)),
    "test": ("mcp_server_test", ("name",)),
    "reset": ("mcp_server_list_reset", ()),
    # A server RS runs: Stop and Logs answer at once (inline broker verbs).
    "stop": ("mcp_server_stop", ("name",)),
    "logs": ("mcp_server_logs", ("name",)),
}
# A server RS runs: the changes that pull an image or (re)create its container
# are build-lane verbs (POST /broker/mcp/run/<action>, answered with an op_id
# at once). The hand-picked leg of the request-field ↔ MCP_RUN_*_WEBUI_FIELDS ↔
# app.js payload lockstep; setting and header VALUES only pass through.
_MCP_RUN_ACTIONS = {
    "add": ("mcp_run_add", ("name", "image", "args", "port", "path", "data",
                            "settings", "headers", "destinations", "description",
                            "registry", "package", "version", "command")),
    "edit": ("mcp_run_edit", ("name", "description", "args", "port", "path", "data",
                              "settings_set", "settings_remove", "headers_set",
                              "headers_remove", "destinations", "version", "command")),
    "start": ("mcp_server_start", ("name",)),
    "restart": ("mcp_server_restart", ("name",)),
    "update": ("mcp_run_update", ("name",)),
}
# The wiring actions (POST /broker/mcp/<action>): same handler factory.
_MCP_WIRING_ACTIONS = {
    "wire": ("mcp_wire", ("project", "box", "servers")),
    "wiring-reset": ("mcp_grants_reset", ()),
}


async def broker_mcp_wiring_handler(request: web.Request) -> web.Response:
    """GET /broker/mcp/wiring — who is wired to which server and what each
    project last reported applying (host file reads only). Session-gated."""
    status, body = await _relay(request, "mcp_wiring")
    return web.json_response(body, status=status)


# --- Host → Writing styles: the library of writing styles -------------------

async def broker_styles_handler(request: web.Request) -> web.Response:
    """GET /broker/styles — every writing style, RS's own and the user's, with
    its text, for the dropdowns and Host → Writing styles. Session-gated read."""
    status, body = await _relay(request, "style_list")
    return web.json_response(body, status=status)


# verb per action, and the body keys each may carry — the hand-picked leg of
# the request-field ↔ STYLE_*_WEBUI_FIELDS ↔ app.js payload lockstep.
_STYLE_ACTIONS = {
    "save": ("style_set", ("name", "description", "text")),
    "remove": ("style_remove", ("name",)),
}


def _style_action_handler(action: str):
    verb, fields = _STYLE_ACTIONS[action]

    async def handler(request: web.Request) -> web.Response:
        """POST /broker/styles/<action> — origin-checked, session-gated, only
        the verb's own fields cross. A style whose frame the broker would
        refuse unread (a broken pipe, read as "broker unreachable") is refused
        here first with a sentence; the text is the part the user controls."""
        if not origin_ok(request):
            return web.Response(status=403, text="origin rejected")
        s = _broker_session(request)
        if s is None:
            return web.json_response(
                {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        args = {k: body[k] for k in fields if k in body}
        if _broker_frame_len(verb, args, s["broker_token"]) > BROKER_MAX_REQUEST_BYTES:
            return web.json_response(
                {"ok": False, "error": {"kind": "validation", "message":
                 "this style's text is too long to save from the browser"}},
                status=200)
        status, reply = await _relay(request, verb, args)
        return web.json_response(reply, status=status)
    return handler


# --- the skill collection (Host → Skills, ⚙ → Skills, New Project) ------------

async def broker_skills_handler(request: web.Request) -> web.Response:
    """GET /broker/skills[?project=<name>] — the skill collection, the project
    types that start with each skill and the projects that have it on; with a
    project also what that project has on. Session-gated read."""
    project = request.query.get("project")
    status, body = await _relay(request, "skill_list",
                                {} if project is None else {"project": project})
    return web.json_response(body, status=status)


# verb per action, and the body keys each may carry — the hand-picked leg of
# the request-field ↔ SKILL_*_WEBUI_FIELDS ↔ app.js payload lockstep.
_SKILL_ACTIONS = {
    "set": ("skill_set", ("project", "skills")),
    "default": ("skill_default", ("name", "types")),
    # One of the user's own skills: add it, or replace it whole.
    "save": ("skill_save", ("name", "group", "description", "user_only", "text")),
    "remove": ("skill_remove", ("name",)),
}


# --- the shared Aldine editor (Services → Aldine) ----------------------------
# Turn on and Restart are the build-lane verbs `aldine_on` and `aldine_restart`
# (POST /broker/software/build, in _BUILD_VERBS); the status and Turn off are
# inline relays. None takes a field.

async def broker_aldine_status_handler(request: web.Request) -> web.Response:
    """GET /broker/aldine — on/off, each container's state, the pinned and
    running version, whether it answers, the gateway entry. Session-gated."""
    status, body = await _relay(request, "aldine_status")
    return web.json_response(body, status=status)


async def broker_aldine_off_handler(request: web.Request) -> web.Response:
    """POST /broker/aldine/off — turn the shared Aldine off (the papers are
    kept). Origin-checked, session-gated; no field crosses."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    status, body = await _relay(request, "aldine_off")
    return web.json_response(body, status=status)


async def broker_aldine_session_handler(request: web.Request) -> web.Response:
    """POST /broker/aldine/session — mint the shared-Aldine origin session: the
    dev_gitea_session_handler shape exactly (MANAGEMENT-SESSION-ANCHORED, so it
    lives under /broker/ where that cookie reaches; sets a dedicated Path=/
    cookie under the sentinel name, validated per request by
    origin_proxy_handler). Allocates the Aldine origin port on first use and
    returns the origin URL. Whether Aldine runs is not checked here: a stopped
    one answers 502 in the frame, as a stopped Gitea does."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    port = _origin_port_for(ALDINE_ORIGIN_KEY, ALDINE_ORIGIN_SERVICE)
    if port is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "exhausted",
             "message": "origin-port pool exhausted"}}, status=503)
    token = _session_mint(ALDINE_ORIGIN_KEY)
    response = web.json_response(
        {"ok": True, "url": f"https://{_request_host(request)}:{port}/",
         "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(
        services.session_cookie_name(PUBLISHED_PORT, ALDINE_ORIGIN_KEY), token,
        path="/",
        httponly=True, secure=True, samesite="Strict",
        max_age=SESSION_TTL_SECONDS,
    )
    return response


# --- the Research page (Services → Research) ---------------------------------
# Every lab project's Research view, running or stopped. The view is the
# project's own Research tab address (its origin port), so a stopped and a
# running view share the page's state; its session is minted here from the
# Management session, and a stopped project's reader is asked for here. The
# tab's own requests (_proxy_research) never reach the broker.

async def _research_project(request: web.Request) -> tuple[str | None, web.Response | None]:
    """The `project` of a Research page POST: origin-checked, Management-
    session-gated, the body's one field picked by hand. (name, None), or
    (None, the refusal to answer with)."""
    if not origin_ok(request):
        return None, web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return None, web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = None
    project = body.get("project") if isinstance(body, dict) else None
    if not isinstance(project, str) or not PROJECT_NAME_RE.match(project):
        return None, web.json_response(
            {"ok": False, "error": {"kind": "bad_request",
             "message": "a project name is required"}}, status=400)
    return project, None


async def broker_research_session_handler(request: web.Request) -> web.Response:
    """POST /broker/research/session {project} — the session of a lab
    project's Research view: the Aldine mint's shape (Management-session-
    anchored, so under /broker/), but for the project itself. The project
    must have a workspace and be a lab project (its record marker says
    `tracking: true`, the Research tab's own listing rule); the project's
    `research` origin port is allocated or reused, and the project's tab
    cookie set, so the view and the project's own Research tab are one
    origin with one page state. Whether the project runs is not checked:
    the tab's requests find that out."""
    project, refusal = await _research_project(request)
    if refusal is not None:
        return refusal
    if _project_workspace(project) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "not_found",
             "message": f"There is no project named {project}."}}, status=200)
    if _read_project_marker(project).get("tracking") is not True:
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": f"Project {project} keeps no research record "
                        "(it is not a lab project)."}}, status=200)
    port = _origin_port_for(project, RESEARCH_SERVICE_ID)
    if port is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "exhausted",
             "message": POOL_FULL_TEXT}}, status=200)
    # The Research tab's terminal needs the project's SSH sign-in, which this
    # mint has no browser credentials for: ask the broker's keyring (`attach`,
    # what the sidebar's attach asks). A refusal (a stopped project, any
    # failure) leaves the stored sign-in as it is, and the mint goes on as
    # before.
    status, reply = await _relay(request, "attach", {"name": project})
    info = reply.get("result") if status == 200 and reply.get("ok") else None
    if (isinstance(info, dict) and isinstance(info.get("host"), str)
            and isinstance(info.get("port"), int)
            and isinstance(info.get("username"), str)
            and isinstance(info.get("password"), str) and info["password"]):
        PROJECT_SSH[project] = {
            "host": info["host"], "port": info["port"],
            "username": info["username"], "password": info["password"],
        }
    token = _session_mint(project)
    response = web.json_response(
        {"ok": True, "url": f"https://{_request_host(request)}:{port}/",
         "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(
        services.session_cookie_name(PUBLISHED_PORT, project), token,
        path="/",
        httponly=True, secure=True, samesite="Strict",
        max_age=SESSION_TTL_SECONDS,
    )
    return response


async def broker_research_reader_handler(request: web.Request) -> web.Response:
    """POST /broker/research/reader {project} — ask the broker for the reader
    of a stopped lab project's record (verb `track_reader`, the project field
    hand-picked): its answer {project, reader, state, sentence}, a refusal
    as the verb's envelope, or the relay's 401/403/503."""
    project, refusal = await _research_project(request)
    if refusal is not None:
        return refusal
    status, body = await _relay(request, "track_reader", {"project": project})
    return web.json_response(body, status=status)


# --- offline copies (⚙ → Project → Save for offline) --------------------------
# One self-contained HTML file holding a lab project's Research page as it
# stands: the page's own files from the shared viewer, inlined; the record
# (`api/record`) and every figure it draws (`api/figure/<sha256>`) read the way
# the Research tab's requests reach them (_track_reads); a policy that lets the
# file reach nothing outside itself. The page reads its data from the element
# OFFLINE_DATA_ID and is then an offline copy (container/track/web/shell.js:
# no read, no button that acts, no terminal). Lab projects (the record
# marker's `tracking: true`) get this builder; a researcher's and a
# companion's pages have their own (_offline_pages, below), and
# broker_offline_handler chooses by the project's type.

# The copy's data element. LOCKSTEP with shell.js OFFLINE_ID.
OFFLINE_DATA_ID = "rs-offline"
# The copy reaches nothing: no request of any kind (its scripts and styles are
# inline, its images data addresses), no form, no base address.
OFFLINE_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
               "img-src data:; form-action 'none'; base-uri 'none'")
# The page the copy is built from, on the viewer, and the shapes of its
# references the copy inlines (container/track/web/index.html): the icon, each
# style sheet and each script. A name is one file of the viewer's folder.
OFFLINE_INDEX = "index.html"
OFFLINE_FILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]*\.(?:html|css|js|svg)")
OFFLINE_ICON = re.compile(r'<link rel="icon" href="([^"]+)">')
OFFLINE_STYLE = re.compile(r'<link rel="stylesheet" href="([^"]+)">')
OFFLINE_SCRIPT = re.compile(r'<script src="([^"]+)"></script>')
# A reference the copy would still make after inlining (a link that is not
# the icon's data address, a script with a source): the page has a shape this
# builder does not know, and no copy is made.
OFFLINE_LEFT_REFERENCE = re.compile(r'<link\b(?![^>]*\bhref="data:)|<script\b[^>]*\bsrc\s*=', re.I)
# A view's own style sheet, named in its script (`SHELL.view({style: 'x.css'})`,
# which adds its link at run time and adds none in a copy). LOCKSTEP with
# shell.js view(). Matched outside the scripts' block comments, in script
# order: the order the live page adds them.
OFFLINE_VIEW_STYLE = re.compile(r"\bstyle: '([a-z0-9][a-z0-9_-]*\.css)'")
OFFLINE_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# What could end an inlined element early, or change how its text is parsed:
# a closing tag of either kind, and in a script the opening of an HTML comment.
OFFLINE_CLOSER = re.compile(r"</(script|style)", re.I)
OFFLINE_COMMENT_OPEN = "<!--"
# The figures the page draws (container/track/web: content.js, pane.js,
# wikipages.js): a file of the record kept as bytes, its media type an image
# or not said. LOCKSTEP with service.py FIGURE_HASH and the page's IMAGE; a
# media type is sent in a data address only in service.py's MEDIA_TYPE shape.
OFFLINE_FIGURE_HASH = re.compile(r"[0-9a-f]{64}")
OFFLINE_IMAGE_MEDIA = re.compile(r"image/[!#$%&'*+.^_`|~0-9A-Za-z-]+")
OFFLINE_MEDIA = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+/[!#$%&'*+.^_`|~0-9A-Za-z-]+")
OFFLINE_RECORD_UNREAD = ("The project's record could not be read, so no copy was made. "
                         "Open its Research tab once and try again.")
OFFLINE_FIGURE_UNREAD = ("A figure of the project's record could not be read, so no copy "
                         "was made. Try again in a moment.")
OFFLINE_PAGE_UNREAD = ("The Research page's own files could not be read, so no copy was "
                       "made. Try again in a moment.")
OFFLINE_PAGE_SHAPE = ("The Research page's files are not in a shape the web UI can save "
                      "for offline reading, so no copy was made.")


class _OfflineRefused(Exception):
    """An offline copy refused: its kind and its sentence (no host path, no
    command), answered as the neighbours' {ok:false, error:{kind,message}}."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


@contextlib.asynccontextmanager
async def _track_reads(project: str):
    """Reads of `project`'s record for the web UI itself, reached as
    _proxy_research reaches them: the project's tracking service, the
    connection bounded by TCP_PROBE_TIMEOUT_SECONDS; only when no connection
    to it could be made, the reader of its stopped record through its socket
    (the descriptor closed at the end). Yields get(tail) -> (status, media
    type, body). The first get settles which of the two answers, and every
    later one asks the same: one copy reads one record. A request that fails
    once a connection was made raises; a stopped project whose reader is not
    there is refused. No request carries a cookie or any browser header."""
    port = int(services.SERVICES[RESEARCH_SERVICE_ID]["default_port"])
    made: list[bool] = []

    async def _connected(_session, _ctx, _params) -> None:
        made.append(True)

    trace = TraceConfig()
    trace.on_connection_create_end.append(_connected)
    service = ClientSession(
        timeout=ClientTimeout(total=None, sock_read=None, connect=TCP_PROBE_TIMEOUT_SECONDS),
        trace_configs=[trace])
    lane: dict = {"to": None, "reader": None, "fd": None}

    async def ask(sess: ClientSession, url: str) -> tuple[int, str, bytes]:
        async with sess.get(url, allow_redirects=False) as r:
            return r.status, r.headers.get("Content-Type", ""), await r.read()

    async def get(tail: str) -> tuple[int, str, bytes]:
        if lane["to"] == "reader":
            return await ask(lane["reader"], f"http://localhost/{tail}")
        try:
            got = await ask(service, f"http://{PROJECT_CONTAINER_PREFIX}{project}:{port}/{tail}")
        except Exception:
            if lane["to"] == "service" or made:
                raise
            fd = _reader_socket_fd(project)
            if fd is None:
                raise _OfflineRefused("unreadable", OFFLINE_RECORD_UNREAD) from None
            lane["fd"] = fd
            lane["reader"] = ClientSession(
                timeout=ClientTimeout(total=None, sock_read=None),
                connector=UnixConnector(path=f"/proc/self/fd/{fd}"))
            lane["to"] = "reader"
            return await ask(lane["reader"], f"http://localhost/{tail}")
        lane["to"] = "service"
        return got

    try:
        yield get
    finally:
        await service.close()
        if lane["reader"] is not None:
            await lane["reader"].close()
        if lane["fd"] is not None:
            os.close(lane["fd"])


def _offline_figure_hashes(record: dict) -> list[str]:
    """The figures the page draws from `record` (an `api/record` answer), each
    once, in the record's order: every file of `work` kept as bytes whose
    media type is an image or not said (a file the record says is no image is
    named in words by the page, never drawn)."""
    out: list[str] = []
    seen: set[str] = set()
    for row in record.get("work") or []:
        if not isinstance(row, dict) or row.get("type") != "file":
            continue
        digest = row.get("blob_hash")
        if not isinstance(digest, str) or not OFFLINE_FIGURE_HASH.fullmatch(digest) or digest in seen:
            continue
        data = row.get("data") if isinstance(row.get("data"), dict) else {}
        media = data.get("media_type")
        if isinstance(media, str) and media and not OFFLINE_IMAGE_MEDIA.fullmatch(media):
            continue
        seen.add(digest)
        out.append(digest)
    return out


def _offline_data_address(media: str, content: bytes) -> str:
    """`content` as a data address; a media type not in the service's shape is
    sent as application/octet-stream, as the service itself does."""
    media = media.split(";", 1)[0].strip()
    if not OFFLINE_MEDIA.fullmatch(media):
        media = "application/octet-stream"
    return f"data:{media};base64,{base64.b64encode(content).decode('ascii')}"


def _offline_inline(text: str, script: bool) -> str:
    """A file's text made safe inside an inlined <script> or <style> element:
    no closing tag of either kind can end it early (`</` becomes `<\\/`, the
    same text in a script's string, a style's string or a comment), and in a
    script no `<!--` can change how the rest is parsed (`\\x3C!--`, the same
    text in a string)."""
    text = OFFLINE_CLOSER.sub(lambda m: "<\\/" + m.group(1), text)
    return text.replace(OFFLINE_COMMENT_OPEN, "\\x3C!--") if script else text


def _offline_json(data: dict) -> str:
    """`data` as JSON safe inside a <script type="application/json"> element:
    every non-ASCII character escaped (U+2028 and U+2029 among them) and `<`,
    `>`, `&` written as their \\u escapes, so the text holds no tag, no comment
    opening and no character reference."""
    text = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _offline_assemble(index: str, files: dict, view_styles: list[str], data: dict) -> str:
    """The copy's HTML from the page's `index` and its `files` ({name: (media
    type, bytes)}): the policy first in the head, the icon a data address,
    each style sheet and script inlined, the views' own style sheets after the
    page's, the data element last in the head (before every script runs).
    Raises _OfflineRefused when the page has a shape this does not know."""
    def text(name: str) -> str:
        try:
            return files[name][1].decode("utf-8")
        except (KeyError, UnicodeDecodeError):
            raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE) from None

    if index.count("<head>") != 1 or index.count("</head>") != 1:
        raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE)
    out = index.replace("<head>", '<head>\n<meta http-equiv="Content-Security-Policy" content="'
                        + OFFLINE_CSP + '">', 1)
    out = OFFLINE_ICON.sub(lambda m: '<link rel="icon" href="'
                           + _offline_data_address(*files[m.group(1)]) + '">', out)
    out = OFFLINE_STYLE.sub(lambda m: "<style>" + _offline_inline(text(m.group(1)), False)
                            + "</style>", out)
    out = OFFLINE_SCRIPT.sub(lambda m: "<script>" + _offline_inline(text(m.group(1)), True)
                             + "</script>", out)
    if OFFLINE_LEFT_REFERENCE.search(out):
        raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE)
    tail = "".join("<style>" + _offline_inline(text(n), False) + "</style>\n" for n in view_styles)
    tail += ('<script type="application/json" id="' + OFFLINE_DATA_ID + '">'
             + _offline_json(data) + "</script>\n")
    return out.replace("</head>", tail + "</head>", 1)


async def _offline_page_files() -> tuple[str, dict, list[str]]:
    """The page's files from the shared viewer (its address as
    _proxy_research derives it, no cookie): index.html, then every file it
    names and every view's style sheet its scripts name, each once. (index
    text, {name: (media type, bytes)}, the views' style sheets in order)."""
    port = int(services.SERVICES[RESEARCH_SERVICE_ID]["default_port"])
    files: dict = {}
    try:
        async with ClientSession(timeout=ClientTimeout(
                total=None, sock_read=None, connect=TCP_PROBE_TIMEOUT_SECONDS)) as sess:
            async def fetch(name: str) -> None:
                if name in files:
                    return
                if not OFFLINE_FILE_NAME.fullmatch(name):
                    raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE)
                async with sess.get(f"http://{RESEARCH_VIEWER_HOST}:{port}/{name}",
                                    allow_redirects=False) as r:
                    if r.status != 200:
                        raise _OfflineRefused("unreadable", OFFLINE_PAGE_UNREAD)
                    files[name] = (r.headers.get("Content-Type", ""), await r.read())

            await fetch(OFFLINE_INDEX)
            try:
                index = files[OFFLINE_INDEX][1].decode("utf-8")
            except UnicodeDecodeError:
                raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE) from None
            scripts = OFFLINE_SCRIPT.findall(index)
            for name in OFFLINE_ICON.findall(index) + OFFLINE_STYLE.findall(index) + scripts:
                await fetch(name)
            view_styles: list[str] = []
            for name in scripts:
                try:
                    code = OFFLINE_BLOCK_COMMENT.sub("", files[name][1].decode("utf-8"))
                except UnicodeDecodeError:
                    raise _OfflineRefused("unsupported", OFFLINE_PAGE_SHAPE) from None
                for style in OFFLINE_VIEW_STYLE.findall(code):
                    if style not in view_styles:
                        view_styles.append(style)
            for name in view_styles:
                await fetch(name)
    except _OfflineRefused:
        raise
    except Exception:
        log.exception("offline copy: the Research viewer's files could not be read")
        raise _OfflineRefused("unreadable", OFFLINE_PAGE_UNREAD) from None
    return index, files, view_styles


async def _offline_lab(project: str, saved: datetime) -> str:
    """A lab project's offline copy: its record and figures as they stand,
    in the Research page's files."""
    index, files, view_styles = await _offline_page_files()
    figures: dict[str, str] = {}
    try:
        async with _track_reads(project) as get:
            status, _media, body = await get("api/record")
            record = None
            if status == 200:
                try:
                    record = json.loads(body)
                except ValueError:
                    record = None
            if (not isinstance(record, dict) or not isinstance(record.get("meta"), dict)
                    or not isinstance(record.get("work"), list)):
                raise _OfflineRefused("unreadable", OFFLINE_RECORD_UNREAD)
            for digest in _offline_figure_hashes(record):
                status, media, content = await get(f"api/figure/{digest}")
                if status != 200:
                    raise _OfflineRefused("unreadable", OFFLINE_FIGURE_UNREAD)
                figures[digest] = _offline_data_address(media, content)
    except _OfflineRefused:
        raise
    except Exception:
        log.exception(f"offline copy of {project}: its record could not be read")
        raise _OfflineRefused("unreadable", OFFLINE_RECORD_UNREAD) from None
    data = {"project": project, "saved_at": saved.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "record": record, "figures": figures}
    return _offline_assemble(index, files, view_styles, data)


# --- offline copies of a researcher's or a companion's pages -------------------
# One self-contained HTML file holding the pages a `researcher` or `companion`
# project writes for its user (docs/architecture/Researcher-workflow.md, "The
# pages the user reads"), each rendered from its markdown, with the pictures
# they show inlined and the links between them pointing inside the file. It is
# built here from the project's folder on the read-only projects mount, so a
# stopped project works and no reader is needed; nothing in it runs a script.
#
# The folder belongs to the project's agent, root in its container and in
# control of every byte, and this web UI mounts EVERY project: so every open is
# made relative to a directory descriptor opened without following a link,
# every file is checked to be a regular file before it is read (a planted FIFO
# would block, a planted link could pull another project's files in), and no
# hidden name, no __pycache__ or node_modules (the Reader's deny rule,
# container/project/reader-server.py), and nothing outside the workspace is
# ever read.

OFFLINE_PAGE_WORKFLOWS = ("researcher", "companion")
# The copy runs nothing and loads nothing: its one style sheet is inline, its
# pictures are data addresses, and there is no script at all.
OFFLINE_PAGES_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                     "form-action 'none'; base-uri 'none'")
# Names never read, at any depth. LOCKSTEP with reader-server.py's _DENY_DIRS
# (the dot rule is the other half of the Reader's deny rule).
OFFLINE_DENY_NAMES = frozenset({"__pycache__", "node_modules"})
# A picture is drawn when its link names a regular file with one of these
# extensions; an SVG is drawn in an <img>, where its scripts never run.
OFFLINE_PICTURE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                         "gif": "image/gif", "webp": "image/webp", "svg": "image/svg+xml"}
# The copy's groups of pages, in its order, each with the heading its
# contents list shows.
OFFLINE_PAGE_GROUPS = (("front", "Front page"), ("results", "Results"),
                       ("staging", "Waiting for your decision"), ("logbook", "Logbook"),
                       ("analyses", "Analyses"))
OFFLINE_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
OFFLINE_FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NOCTTY
# The markers python-markdown puts in a tree's text (a backslash escape, a
# stashed piece of HTML): unescaped in a link's address, dropped from a title.
OFFLINE_MD_ESCAPE = re.compile("\x02(\\d+)\x03")
OFFLINE_MD_MARKER = re.compile("\x02[^\x03]*\x03")
OFFLINE_COMMENT_LINE = re.compile(r" {0,3}<!--(?:(?!-->).)*-->\s*")
OFFLINE_URL_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*):")
OFFLINE_KEPT_SCHEMES = frozenset({"http", "https", "mailto"})
OFFLINE_FOLDER_UNREAD = ("The project's folder could not be read, so no copy was made. "
                         "Try again in a moment.")
OFFLINE_PAGES_FAILED = ("The project's pages could not be put into one file, so no copy "
                        "was made.")
OFFLINE_PAGES_STYLE = """
:root{color-scheme:light dark;--fg:#1f2328;--bg:#fff;--muted:#626a73;--rule:#d8dce1;--code:#f3f4f6;--link:#1d5fbf}
@media (prefers-color-scheme:dark){:root{--fg:#e2e4e8;--bg:#15171a;--muted:#9aa2ad;--rule:#33383f;--code:#202328;--link:#7cb0ff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;overflow-wrap:break-word}
.wrap{max-width:46rem;margin:0 auto;padding:0 1rem 3rem}
header.copy{border-bottom:1px solid var(--rule);padding:1rem 0 .75rem;margin-bottom:1rem}
header.copy h1{font-size:1.4rem;margin:0}
header.copy p{margin:.25rem 0 0;color:var(--muted);font-size:.9rem}
nav.contents h2{font-size:1.1rem}
nav.contents h3{font-size:.95rem;margin:1rem 0 .25rem;color:var(--muted)}
nav.contents ul{margin:0;padding-left:1.25rem}
nav.contents .path,.page-path{color:var(--muted);font-size:.8rem;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
section.page{border-top:2px solid var(--rule);margin-top:2.5rem;padding-top:.5rem}
.page-path{margin:0 0 .5rem;font-weight:normal}
.page-path a{margin-left:.5rem}
a{color:var(--link)}
img{max-width:100%;height:auto}
pre{overflow-x:auto;background:var(--code);padding:.75rem;border-radius:4px}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.9em}
:not(pre)>code{background:var(--code);padding:0 .2em;border-radius:3px}
table{display:block;overflow-x:auto;border-collapse:collapse;max-width:100%}
th,td{border:1px solid var(--rule);padding:.3rem .6rem;text-align:left;vertical-align:top}
blockquote{margin:0;padding-left:1rem;border-left:3px solid var(--rule);color:var(--muted)}
.not-in-copy{color:var(--muted)}
"""


def _offline_page_id(rel: str) -> str:
    """The element id of the page at `rel` (a workspace path): `p-` and the
    path, every byte outside [A-Za-z0-9/._-] written as `~` and two hex
    digits — one id per path, the same at every save, and an address
    fragment as it stands."""
    out = []
    for b in rel.encode("utf-8"):
        c = chr(b)
        out.append(c if (c.isascii() and (c.isalnum() or c in "/._-")) else f"~{b:02X}")
    return "p-" + "".join(out)


def _offline_size_text(n: int) -> str:
    """A file's size for a reader: bytes, then KB, MB, GB and TB (of 1024)."""
    if n < 1024:
        return f"{n} byte" + ("" if n == 1 else "s")
    size = float(n)
    for unit in ("KB", "MB", "GB", "TB"):
        size /= 1024
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}"
    return f"{n} bytes"


def _offline_name_ok(name: str) -> bool:
    """A name the copy may read: not hidden, not denied, nothing the kernel
    or the path rules would read otherwise (a slash, a NUL, `.`, `..`)."""
    return (bool(name) and not name.startswith(".") and name not in OFFLINE_DENY_NAMES
            and "/" not in name and "\0" not in name)


class _OfflineFolder:
    """The project's workspace, read without ever following a link: `fd` is
    the workspace opened O_DIRECTORY|O_NOFOLLOW, and every path below it is a
    tuple of names, each folder opened relative to the one above it. Every
    method raises OSError for a failure that is not "not there"."""

    def __init__(self, fd: int):
        self.fd = fd

    def _open_dir(self, names: tuple) -> int:
        """A new descriptor for the folder at `names` (the caller closes it)."""
        fd = os.dup(self.fd)
        try:
            for name in names:
                nxt = os.open(name, OFFLINE_DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = nxt
        except BaseException:
            os.close(fd)
            raise
        return fd

    def kind(self, names: tuple):
        """("file", size) for a regular file, ("dir", 0) for a folder, None for
        anything else or nothing there: a link (at any step), a FIFO, a
        missing name."""
        if not names or not all(_offline_name_ok(n) for n in names):
            return None
        try:
            fd = self._open_dir(names[:-1])
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            if e.errno == errno.ELOOP:
                return None
            raise
        try:
            st = os.stat(names[-1], dir_fd=fd, follow_symlinks=False)
        except (FileNotFoundError, NotADirectoryError):
            return None
        finally:
            os.close(fd)
        if stat.S_ISREG(st.st_mode):
            return ("file", st.st_size)
        if stat.S_ISDIR(st.st_mode):
            return ("dir", 0)
        return None

    def read(self, names: tuple):
        """The bytes of the regular file at `names`, or None when it is not
        one (a link, a FIFO, a folder, nothing there)."""
        if not names or not all(_offline_name_ok(n) for n in names):
            return None
        try:
            dfd = self._open_dir(names[:-1])
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            if e.errno == errno.ELOOP:
                return None
            raise
        try:
            try:
                st = os.stat(names[-1], dir_fd=dfd, follow_symlinks=False)
            except (FileNotFoundError, NotADirectoryError):
                return None
            if not stat.S_ISREG(st.st_mode):
                return None
            try:
                fd = os.open(names[-1], OFFLINE_FILE_FLAGS, dir_fd=dfd)
            except FileNotFoundError:
                return None
            except OSError as e:
                if e.errno == errno.ELOOP:
                    return None
                raise
        finally:
            os.close(dfd)
        with os.fdopen(fd, "rb") as f:   # closes fd
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            return f.read()

    def listing(self, names: tuple):
        """The folder at `names`: ([(name, is folder)] of its readable
        entries, sorted by name), each a regular file or a folder seen
        without following a link; [] when it is not there or not a folder."""
        try:
            fd = self._open_dir(names)
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as e:
            if e.errno == errno.ELOOP:
                return []
            raise
        try:
            out = []
            with os.scandir(fd) as it:
                for entry in it:
                    if not _offline_name_ok(entry.name):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        out.append((entry.name, True))
                    elif entry.is_file(follow_symlinks=False):
                        out.append((entry.name, False))
            return sorted(out)
        finally:
            os.close(fd)


def _offline_md_pages(folder: "_OfflineFolder") -> list:
    """The pages the copy holds, in its order, as (group, path names):
    README.md; results/index.md and results/<id>/*.md; staging/*.md; the
    logbook's entries, newest first by name; every *.md under analyses/, by
    path. Only regular files whose every step is a folder (no link)."""
    def md_files(names: tuple) -> list:
        return [names + (n,) for n, is_dir in folder.listing(names)
                if not is_dir and n.endswith(".md")]

    pages = []
    if (folder.kind(("README.md",)) or ("",))[0] == "file":
        pages.append(("front", ("README.md",)))
    results = [("results", p) for p in md_files(("results",)) if p == ("results", "index.md")]
    for name, is_dir in folder.listing(("results",)):
        if is_dir:
            results += [("results", p) for p in md_files(("results", name))]
    pages += results
    pages += [("staging", p) for p in md_files(("staging",))]
    pages += [("logbook", p) for p in reversed(md_files(("logbook",)))]

    def walk(names: tuple) -> list:
        out = []
        for name, is_dir in folder.listing(names):
            out += walk(names + (name,)) if is_dir else (
                [names + (name,)] if name.endswith(".md") else [])
        return out

    pages += [("analyses", p) for p in sorted(walk(("analyses",)), key="/".join)]
    return pages


def _offline_target(base: tuple, ref: str):
    """The workspace path (a tuple of names) a relative address `ref` (no
    fragment, no query) names from a page in folder `base`, or None when it
    leaves the workspace, is absolute, or has a hidden or denied step."""
    if ref.startswith("/"):
        return None
    out = list(base)
    for part in unquote(ref, errors="replace").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not out:
                return None
            out.pop()
            continue
        if not _offline_name_ok(part):
            return None
        out.append(part)
    return tuple(out) if out else None


def _offline_render_page(folder: "_OfflineFolder", names: tuple, text: str,
                         pages: dict) -> tuple:
    """One page's markdown as HTML (tables, fenced code; any HTML in it shown
    as text, never passed through), its links and pictures made to work
    inside the copy (_OfflineLinks). (html, the first heading's text or "")."""
    links = _OfflineLinks(folder, names, pages)
    md = markdown.Markdown(extensions=["tables", "fenced_code"], output_format="html")
    # Raw HTML in a page is escaped: no block of it is kept aside, no inline
    # tag is passed through.
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    # A line that is one HTML comment alone (the memory command's marker
    # line opens every page) is dropped, as a reader of the rendered page
    # never sees it; after fenced code (25) has set its blocks aside.
    md.preprocessors.register(_OfflineDropComments(md), "rs_offline_comments", 20)
    # After the inline patterns (20), which make the links and pictures.
    md.treeprocessors.register(links, "rs_offline_links", 15)
    body = md.convert(text)
    return body, links.title


class _OfflineDropComments(markdown.preprocessors.Preprocessor):
    """Drops each line that is a single HTML comment and nothing else (at
    most three spaces before it, as a markdown block): it would show as
    text, since the copy shows a page's HTML as text."""

    def run(self, lines):
        return [line for line in lines if not OFFLINE_COMMENT_LINE.fullmatch(line)]


class _OfflineLinks(markdown.treeprocessors.Treeprocessor):
    """Rewrites one page's links and pictures for the copy:
    - a link to a page in the copy: to that page's section (a fragment never
      maps, since the copy's headings carry no ids, so to its top);
    - a link to another regular file in the workspace: its text, and the
      file's name and size, "not in the offline copy";
    - a link to http, https or mailto: kept; any other scheme, and a target
      that is missing, unsafe or outside the workspace: its text alone;
    - a picture of a known type that is a regular file: drawn from a data
      address; any other picture: its alt text, or its file name.
    Also remembers the page's first heading, for the contents list."""

    def __init__(self, folder, page: tuple, pages: dict):
        super().__init__()
        self.folder, self.page, self.base, self.pages = folder, page, page[:-1], pages
        self.title = ""

    @staticmethod
    def _address(raw: str) -> str:
        """An address as written, python-markdown's markers undone (a
        backslash escape, the entity-coded e-mail address of an autolink)."""
        raw = OFFLINE_MD_ESCAPE.sub(lambda m: chr(int(m.group(1))), raw)
        return html.unescape(raw.replace(markdown.util.AMP_SUBSTITUTE, "&"))

    @staticmethod
    def _scheme(address: str):
        """The address's scheme in lower case as a browser reads it (ASCII
        spaces and controls ignored), or None for a relative address."""
        cleaned = "".join(c for c in address if not (ord(c) <= 0x20 or ord(c) == 0x7f))
        m = OFFLINE_URL_SCHEME.match(cleaned)
        return m.group(1).lower() if m else None

    @staticmethod
    def _plain(elem, note: str = "") -> None:
        """`elem` (a link) becomes its own text, with `note` after it."""
        elem.tag = "span"
        elem.attrib.clear()
        if note:
            elem.set("class", "not-in-copy")
            note = note.replace("\x02", "").replace("\x03", "")
            if len(elem):
                elem[-1].tail = (elem[-1].tail or "") + note
            else:
                elem.text = (elem.text or "") + note

    def _link(self, a) -> None:
        address = self._address(a.get("href", ""))
        scheme = self._scheme(address)
        if scheme is not None:
            if scheme in OFFLINE_KEPT_SCHEMES:
                a.set("href", address)
            else:
                self._plain(a)
            return
        ref = address.split("#", 1)[0].split("?", 1)[0]
        target = self.page if not ref else _offline_target(self.base, ref)
        if target is None:
            return self._plain(a)
        if target in self.pages:
            a.attrib.pop("title", None)
            a.set("href", "#" + self.pages[target])
            return
        found = self.folder.kind(target)
        if not found or found[0] != "file":
            return self._plain(a)
        name, size = target[-1], _offline_size_text(found[1])
        text = "".join(a.itertext()).strip()
        if text in (name, "/".join(target), ref):
            self._plain(a, f" ({size}, not in the offline copy)")
        else:
            self._plain(a, f" ({name}, {size}, not in the offline copy)")

    def _picture(self, img) -> None:
        address = self._address(img.get("src", ""))
        ref = address.split("#", 1)[0].split("?", 1)[0]
        target = None
        if ref and self._scheme(address) is None:
            target = _offline_target(self.base, ref)
        kind = target[-1].rsplit(".", 1)[-1].lower() if target and "." in target[-1] else ""
        content = (self.folder.read(target)
                   if target and kind in OFFLINE_PICTURE_TYPES else None)
        if content is not None:
            img.set("src", f"data:{OFFLINE_PICTURE_TYPES[kind]};base64,"
                    + base64.b64encode(content).decode("ascii"))
            return
        alt = img.get("alt") or (target[-1] if target else "") or "picture"
        img.tag = "span"
        img.attrib.clear()
        img.set("class", "not-in-copy")
        img.text = ("[" + alt + "]").replace("\x02", "").replace("\x03", "")

    def run(self, root):
        for elem in root.iter():
            if elem.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
                self.title = OFFLINE_MD_MARKER.sub("", "".join(elem.itertext())).strip()
                break
        for img in list(root.iter("img")):
            self._picture(img)
        for a in list(root.iter("a")):
            self._link(a)
        return None


def _offline_pages_copy(project: str, workspace: str, saved: datetime) -> str:
    """A researcher's or a companion's offline copy, built from its folder
    `workspace` (synchronous: run it off the event loop). Raises
    _OfflineRefused, with a sentence and no path."""
    try:
        root = os.open(workspace, OFFLINE_DIR_FLAGS)
    except OSError:
        raise _OfflineRefused("unreadable", OFFLINE_FOLDER_UNREAD) from None
    folder = _OfflineFolder(root)
    try:
        found = _offline_md_pages(folder)
        pages = {names: _offline_page_id("/".join(names)) for _group, names in found}
        sections, contents = [], {}
        for group, names in found:
            content = folder.read(names)
            if content is None:   # gone, or swapped for a link, since it was listed
                continue
            body, title = _offline_render_page(
                folder, names, content.decode("utf-8", errors="replace"), pages)
            path, pid = "/".join(names), pages[names]
            contents.setdefault(group, []).append((pid, path, title))
            sections.append(
                f'<section class="page" id="{pid}">\n'
                f'<h2 class="page-path">{html.escape(path)}'
                f'<a href="#contents">contents</a></h2>\n{body}\n</section>')
    except OSError:
        log.exception(f"offline copy of {project}: its folder could not be read")
        raise _OfflineRefused("unreadable", OFFLINE_FOLDER_UNREAD) from None
    except Exception:
        log.exception(f"offline copy of {project}: its pages could not be rendered")
        raise _OfflineRefused("unreadable", OFFLINE_PAGES_FAILED) from None
    finally:
        os.close(root)
    nav = []
    for group, heading in OFFLINE_PAGE_GROUPS:
        if group not in contents:
            continue
        nav.append(f"<h3>{html.escape(heading)}</h3>\n<ul>")
        for pid, path, title in contents[group]:
            shown = html.escape(title or path)
            nav.append(f'<li><a href="#{pid}">{shown}</a>'
                       + (f' <span class="path">{html.escape(path)}</span>' if title else "")
                       + "</li>")
        nav.append("</ul>")
    if not nav:
        nav.append("<p>This project has no pages yet.</p>")
    name = html.escape(project)
    when = saved.strftime("%Y-%m-%d %H:%M")
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n"
            f'<meta http-equiv="Content-Security-Policy" content="{OFFLINE_PAGES_CSP}">\n'
            '<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f"<title>{name} \u2014 offline copy</title>\n"
            f"<style>{OFFLINE_PAGES_STYLE}</style>\n</head>\n<body>\n<div class=\"wrap\">\n"
            f'<header class="copy"><h1>{name}</h1>'
            f"<p>Offline copy, saved {when} UTC</p></header>\n"
            '<nav class="contents" id="contents"><h2>Contents</h2>\n'
            + "\n".join(nav) + "\n</nav>\n"
            + "\n".join(sections)
            + "\n</div>\n</body>\n</html>\n")


async def _offline_pages(project: str, saved: datetime) -> str:
    """A researcher's or a companion's offline copy, built off the event
    loop from its folder on the read-only projects mount (so a stopped
    project works and no reader is asked)."""
    def build() -> str:
        workspace = _project_workspace(project)
        if workspace is None:
            raise _OfflineRefused("unreadable", OFFLINE_FOLDER_UNREAD)
        return _offline_pages_copy(project, str(workspace), saved)
    return await asyncio.to_thread(build)


async def broker_offline_handler(request: web.Request) -> web.Response:
    """GET /broker/offline/{project} — a project's research saved for
    offline reading, running or stopped: one HTML file, sent as an
    attachment named <project>-<UTC yyyy-mm-dd-HHMM>.html. Management-
    session-gated (the cookie lives under /broker); a refusal is the
    neighbours' {ok:false, error:{kind,message}}. The project's type picks
    the builder: a lab project (its record marker says `tracking: true`, the
    Research tab's listing rule) gets its Research page (a stopped one's
    reader is asked for first, POST /broker/research/reader); a researcher
    or a companion (the marker's `workflow`) gets its pages, read from its
    folder."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    project = request.match_info.get("project", "")
    if not PROJECT_NAME_RE.match(project) or _project_workspace(project) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "not_found",
             "message": f"There is no project named {project}."}}, status=200)
    marker = _read_project_marker(project)
    if marker.get("tracking") is True:
        build = _offline_lab
    elif marker.get("workflow") in OFFLINE_PAGE_WORKFLOWS:
        build = _offline_pages
    else:
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": f"Project {project} cannot be saved for offline reading: "
                        "only a lab, researcher or companion project's research can be "
                        "saved this way."}},
            status=200)
    saved = datetime.now(timezone.utc)
    try:
        page = await build(project, saved)
    except _OfflineRefused as e:
        return web.json_response(
            {"ok": False, "error": {"kind": e.kind, "message": e.message}}, status=200)
    name = f"{project}-{saved.strftime('%Y-%m-%d-%H%M')}.html"
    return web.Response(body=page.encode("utf-8"), headers={
        "Content-Type": "text/html; charset=utf-8",
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    })


# --- the search service: the runner (Services → Runner) and Search -----------
# The runner's Turn on and Restart and the stealth browser's download are the
# build-lane verbs `runner_on`, `runner_restart` and `stealth_browser_pull` (POST
# /broker/software/build, in _BUILD_VERBS); everything
# else is an inline relay. Reads are session-gated; writes are origin-checked
# too, and their fields are HAND-PICKED here — the fourth leg of the
# request-field ↔ SEARCH_*_WEBUI_FIELDS ↔ app.js payload lockstep.
_SEARCH_SETTINGS_FIELDS = ("name", "account", "model", "effort",
                           "tiers", "contact", "recent", "sidebar", "vpn",
                           "tries_per_exit", "file_kinds")
# The operator's own ask (Services → Search → Quick Search): the question, the
# conversation it belongs to (null = a new one), whether the conversation's
# earlier questions and answers go with it, and whether it is searched through
# the VPN (the search-vpn server's path).
_SEARCH_ASK_FIELDS = ("question", "conversation", "include", "vpn")
# A VPN exit (Search → Settings → VPN): its name, and the pasted WireGuard file's
# text OR the fields typed by hand. Both carry the private key, so the body is a
# secret: relayed to the broker and nowhere else (no log line;
# the broker's status reply never carries a key).
_SEARCH_VPN_FIELDS = ("name", "config", "manual")
# Removing an exit names it; reordering names every stored exit, in the new order.
_SEARCH_VPN_CLEAR_FIELDS = ("name",)
_SEARCH_VPN_ORDER_FIELDS = ("names",)
# One provider's API key (Search → Settings → Provider API keys): the
# provider's id and the key, a secret (relayed to the broker
# and nowhere else; no reply carries it); its removal names the provider.
_SEARCH_KEY_FIELDS = ("provider", "key")
_SEARCH_KEY_CLEAR_FIELDS = ("provider",)
# The Agent KB (Search → Agent KB): a suggestion is approved or rejected by its
# id, an approval may carry the operator's edit (exactly these four fields of
# it are relayed); an approved rule is edited or removed by its id; a site's
# learned start is forgotten by site and kind ("normal" or "vpn").
_SEARCH_KB_APPROVE_FIELDS = ("id", "edit")
_SEARCH_KB_EDIT_FIELDS = ("site", "situation", "action", "note")
_SEARCH_KB_ID_FIELDS = ("id",)
_SEARCH_KB_RULE_EDIT_FIELDS = ("id", "situation", "action", "note")
_SEARCH_KB_FORGET_FIELDS = ("site", "kind")


async def _search_body(request: web.Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    return body if isinstance(body, dict) else {}


async def broker_search_status_handler(request: web.Request) -> web.Response:
    """GET /broker/search — the runner on/off, its container's state, the gateway
    entries (`search` listed is Search's switch on),
    the searcher's account and what is wrong with it, each provider with whether
    its API key is stored (never the key), the searches by state."""
    status, body = await _relay(request, "search_status")
    return web.json_response(body, status=status)


async def broker_search_settings_handler(request: web.Request) -> web.Response:
    """GET /broker/search/settings — the searcher (or the defaults), the model
    choices and the bounds the page offers."""
    status, body = await _relay(request, "search_settings")
    return web.json_response(body, status=status)


async def broker_search_settings_set_handler(request: web.Request) -> web.Response:
    """POST /broker/search/settings {name, account, model, effort,
    tiers, contact, recent, sidebar, vpn,
    tries_per_exit, file_kinds} — save the searcher (its account, model, effort and
    browser tiers), the contact address, how many ended searches the page
    lists, whether the sidebar shows Search, whether the VPN version (the
    search-vpn server) is on, how often a VPN search tries one site through each
    exit and which kinds of file are handed to agents (all eleven; saving replaces the
    file). An absent key is sent as absent, so
    the broker refuses it cleanly."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {k: body[k] for k in _SEARCH_SETTINGS_FIELDS if k in body}
    status, reply = await _relay(request, "search_settings_set", args)
    return web.json_response(reply, status=status)


async def broker_search_vpn_handler(request: web.Request) -> web.Response:
    """GET /broker/search/vpn — the VPN exits in list order, each with its name,
    endpoint, address and DNS and its tunnel's state (never a key)."""
    status, body = await _relay(request, "search_vpn")
    return web.json_response(body, status=status)


async def broker_search_vpn_set_handler(request: web.Request) -> web.Response:
    """POST /broker/search/vpn {name, config | manual} — store a VPN exit (a new
    name goes at the end of the list, an existing one is replaced in place),
    from the pasted WireGuard file or the fields typed by hand. The body holds
    the private key: it is relayed and never logged; the answer is the status,
    which carries no key. An absent field is sent as absent, so the broker
    refuses it cleanly."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {k: body[k] for k in _SEARCH_VPN_FIELDS if k in body}
    status, reply = await _relay(request, "search_vpn_set", args)
    return web.json_response(reply, status=status)


def _search_plain_post(verb: str):
    """A POST that carries no field (off, clear, the conversations' clear, the
    Agent KB's clear, deleting the accounts' earlier files)."""
    async def handler(request: web.Request) -> web.Response:
        if not origin_ok(request):
            return web.Response(status=403, text="origin rejected")
        status, reply = await _relay(request, verb)
        return web.json_response(reply, status=status)
    return handler


def _search_fields_post(verb: str, fields: tuple[str, ...]):
    """A POST whose fields are hand-picked (a provider API key {provider, key} —
    a secret, relayed and never logged — and its removal {provider}, a VPN
    exit's removal {name}, the exits' order {names}, the Agent KB's reject,
    rule-edit, rule-remove and forget; the security review's reviewer; the
    accounts, whose credential is a secret too). An absent field is sent as
    absent, so the broker refuses it cleanly."""
    async def handler(request: web.Request) -> web.Response:
        if not origin_ok(request):
            return web.Response(status=403, text="origin rejected")
        body = await _search_body(request)
        args = {k: body[k] for k in fields if k in body}
        status, reply = await _relay(request, verb, args)
        return web.json_response(reply, status=status)
    return handler


async def broker_search_list_handler(request: web.Request) -> web.Response:
    """GET /broker/search/list — the waiting and running searches, each with
    its asker, shortened question, searcher, state, times and tokens."""
    status, body = await _relay(request, "search_list")
    return web.json_response(body, status=status)


async def broker_search_running_handler(request: web.Request) -> web.Response:
    """GET /broker/search/running — how many searches are at work now, for the
    number beside Search and Activity ({running}: null when it is not known)."""
    status, body = await _relay(request, "search_running")
    return web.json_response(body, status=status)


async def broker_search_view_handler(request: web.Request) -> web.Response:
    """GET /broker/search/view?id=<id> — one search's full question, state,
    counts and work so far (read-only). The broker validates the id; an absent
    one is sent as absent, so the broker refuses it cleanly."""
    sid = request.query.get("id")
    args = {"id": sid} if sid is not None else {}
    status, body = await _relay(request, "search_view", args)
    return web.json_response(body, status=status)


async def broker_search_report_handler(request: web.Request) -> web.Response:
    """GET /broker/search/report?id=<id> — the report of one search that ended
    with one: its summary, sources and tiers, as text (read-only). The broker
    validates the id; an absent one is sent as absent."""
    sid = request.query.get("id")
    args = {"id": sid} if sid is not None else {}
    status, body = await _relay(request, "search_report", args)
    return web.json_response(body, status=status)


async def broker_search_stop_handler(request: web.Request) -> web.Response:
    """POST /broker/search/stop {id} — stop a waiting or running search."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {"id": body["id"]} if "id" in body else {}
    status, reply = await _relay(request, "search_stop", args)
    return web.json_response(reply, status=status)


async def broker_search_ask_handler(request: web.Request) -> web.Response:
    """POST /broker/search/ask {question, conversation, include, vpn} — the
    operator's own question to the searcher, through the VPN or not, queued
    like an agent's. The answer names the conversation and the ask; an absent
    field is sent as absent, so the broker refuses it cleanly."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {k: body[k] for k in _SEARCH_ASK_FIELDS if k in body}
    status, reply = await _relay(request, "search_ask", args)
    return web.json_response(reply, status=status)


async def broker_search_conversations_handler(request: web.Request) -> web.Response:
    """GET /broker/search/conversations — the operator's kept conversations,
    newest first (title, last change, asks, the last ask's state)."""
    status, body = await _relay(request, "search_conversations")
    return web.json_response(body, status=status)


async def broker_search_conversation_handler(request: web.Request) -> web.Response:
    """GET /broker/search/conversation?id=<id> — one conversation's asks,
    oldest first, each with its state, counts and, once ended, its answer
    (read-only). The broker validates the id; an absent one is sent as absent."""
    cid = request.query.get("id")
    args = {"id": cid} if cid is not None else {}
    status, body = await _relay(request, "search_conversation", args)
    return web.json_response(body, status=status)


async def broker_search_conversation_delete_handler(request: web.Request) -> web.Response:
    """POST /broker/search/conversation/delete {id} — delete one kept
    conversation. The broker validates the id; an absent one is sent as
    absent, so the broker refuses it cleanly."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {"id": body["id"]} if "id" in body else {}
    status, reply = await _relay(request, "search_conversation_delete", args)
    return web.json_response(reply, status=status)


async def broker_search_kb_handler(request: web.Request) -> web.Response:
    """GET /broker/search/kb — the Agent KB: the rule inbox (newest first),
    every site searches met with its rule count and learned starts, and the
    store's problem when it cannot be used (read-only)."""
    status, body = await _relay(request, "search_kb")
    return web.json_response(body, status=status)


async def broker_search_kb_site_handler(request: web.Request) -> web.Response:
    """GET /broker/search/kb/site?site=<site> — one site's approved rules, how
    many of its suggestions wait in the inbox and its two learned starts
    (read-only). The broker validates the site; an absent one is sent as
    absent, so the broker refuses it cleanly."""
    site = request.query.get("site")
    args = {"site": site} if site is not None else {}
    status, body = await _relay(request, "search_kb_site", args)
    return web.json_response(body, status=status)


async def broker_search_kb_approve_handler(request: web.Request) -> web.Response:
    """POST /broker/search/kb/approve {id, edit?} — approve a suggestion as it
    is, or with the operator's edit {site, situation, action, note} (only those
    four of it are relayed; an edit that is not an object is relayed as it
    came, so the broker refuses it cleanly). An absent field is sent as
    absent."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    args = {k: body[k] for k in _SEARCH_KB_APPROVE_FIELDS if k in body}
    if isinstance(args.get("edit"), dict):
        args["edit"] = {k: args["edit"][k] for k in _SEARCH_KB_EDIT_FIELDS
                        if k in args["edit"]}
    status, reply = await _relay(request, "search_kb_approve", args)
    return web.json_response(reply, status=status)


def _aldine_tab_listed(project: str, path: Path | None = None) -> bool:
    """Whether `project` gets the Aldine tab by the host-written tab record:
    the record says Aldine is on AND lists the project. Anything else — no
    record, not a regular file (a FIFO would block the open: O_NONBLOCK; a
    link is not followed), larger than ALDINE_TAB_RECORD_MAX_BYTES, not UTF-8
    JSON, not the documented shape or version — is no tab. Never raises."""
    path = ALDINE_TAB_RECORD if path is None else path
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return False
            raw = fh.read(ALDINE_TAB_RECORD_MAX_BYTES + 1)
        if len(raw) > ALDINE_TAB_RECORD_MAX_BYTES:
            return False
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    projects = data.get("projects")
    version = data.get("version")
    # `True == 1` in Python: a bool is never a version number.
    return (isinstance(version, int) and not isinstance(version, bool)
            and version == ALDINE_TAB_RECORD_VERSION
            and data.get("on") is True
            and isinstance(projects, list)
            and project in [p for p in projects if isinstance(p, str)])


def _mcp_server_action_handler(action: str, table: dict | None = None,
                               too_large: str = "the entry is too large; shorten the "
                                                "description or the secret headers"):
    verb, fields = (table or _MCP_SERVER_ACTIONS)[action]

    async def handler(request: web.Request) -> web.Response:
        """POST /broker/mcp/servers/<action> — origin-checked; an absent key is
        sent as absent so the broker-side request refuses bad shapes itself. A
        frame the broker would refuse unread is answered with `too_large`."""
        if not origin_ok(request):
            return web.Response(status=403, text="origin rejected")
        s = _broker_session(request)
        if s is None:
            return web.json_response(
                {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        args = {k: body[k] for k in fields if k in body}
        if _broker_frame_len(verb, args, s["broker_token"]) > BROKER_MAX_REQUEST_BYTES:
            return web.json_response(
                {"ok": False, "error": {"kind": "validation", "message": too_large}},
                status=200)
        status, reply = await _relay(request, verb, args)
        return web.json_response(reply, status=status)
    return handler


def _mcp_run_action_handler(action: str):
    verb, fields = _MCP_RUN_ACTIONS[action]

    async def handler(request: web.Request) -> web.Response:
        """POST /broker/mcp/run/<action> — a build-lane change of a server RS
        runs: origin-checked, session-gated, only the verb's own fields cross,
        an over-size frame is refused here before the relay. Relayed
        synchronously (the broker spawns and answers at once) and answered
        with {op_id} for the log tail, as broker_build_handler does."""
        if not origin_ok(request):
            return web.Response(status=403, text="origin rejected")
        s = _broker_session(request)
        if s is None:
            return web.json_response(
                {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        args = {k: body[k] for k in fields if k in body}
        op_id = _mint_op_id("mcp", action)
        if _broker_frame_len(verb, args, s["broker_token"], op_id) > BROKER_MAX_REQUEST_BYTES:
            return web.json_response(
                {"ok": False, "error": {"kind": "validation", "message":
                 "the entry is too large; shorten the description, the "
                 "settings or the secret headers"}}, status=200)
        try:
            reply = await broker_call(verb, args, token=s["broker_token"],
                                      op_id=op_id, timeout=BROKER_CALL_TIMEOUT_S)
        except BrokerUnavailable:
            return web.json_response(
                {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
        except BrokerForbidden:
            return web.json_response(
                {"ok": False, "error": {"kind": "forbidden"}}, status=403)
        if (not reply.get("ok")
                and reply.get("error", {}).get("kind") == "unauthorized"):
            BROKER_SESSIONS.pop(s["cookie"], None)
            return web.json_response(
                {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
        if not reply.get("ok"):
            return web.json_response(reply, status=200)   # busy / validation → app error
        return web.json_response({"ok": True, "op_id": op_id})
    return handler


# The fixed set of build verbs the browser may request (the input boundary — the
# broker re-validates the agent enum pre-spawn). editor_*/rebuild take no args;
# agent_pull/agent_refresh carry the agent enum; app_pull/app_refresh carry the
# app pin's key (the broker refuses an unknown one). agent_refresh/editor_refresh
# /app_refresh bump the untracked override pin + rebuild (they re-resolve the
# upstream version child-side — no client-supplied version crosses).
_BUILD_VERBS = frozenset({"agent_pull", "editor_pull", "reader_pull", "node_pull",
                          "agent_refresh", "editor_refresh", "reader_refresh",
                          "app_pull", "app_refresh",
                          "rebuild", "mcp_gateway_start", "aldine_on",
                          "aldine_restart", "runner_on", "runner_restart",
                          "stealth_browser_pull"})


async def broker_build_handler(request: web.Request) -> web.Response:
    """POST /broker/software/build {verb, agent?} — kick a build-lane op (agent
    pull / editor pull / fleet rebuild) on the broker's DETACHED child, gated +
    origin-checked. Returns {op_id} at once: the broker spawns and returns fast,
    so this is a SYNCHRONOUS relay-with-op_id, NOT a background _start_op (whose
    OP_RUNS would flip 'done' the moment the spawn returns). The browser then
    streams the raw build log from /broker/op/<id>/fulllog (authenticated) and the
    coarse phases + terminal from /broker/op/<id>/log. Only `verb` (a fixed
    allowlist), `agent` (for the agent verbs) and `key` (for the app verbs)
    cross from the browser."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    verb = body.get("verb")
    if verb not in _BUILD_VERBS:
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": "unknown build verb"}}, status=200)
    if verb in ("agent_pull", "agent_refresh"):
        args = {"agent": body.get("agent", "claude")}
    elif verb in ("app_pull", "app_refresh"):
        args = {"key": body.get("key")}
    else:
        args = {}
    op_id = _mint_op_id("software", verb)
    try:
        reply = await broker_call(verb, args, token=s["broker_token"],
                                  op_id=op_id, timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # busy / validation → app error
    return web.json_response({"ok": True, "op_id": op_id})


# The fixed set of dist-refresh PREVIEW verbs the browser may request. Reads that
# resolve a dist's upstream `latest`; the APPLY (bump+rebuild) is a _BUILD_VERBS
# op which re-resolves child-side, so this preview value never feeds the apply.
_REFRESH_CHECK_VERBS = frozenset({"agent_refresh_check", "editor_refresh_check",
                                  "reader_refresh_check", "app_refresh_check"})


async def broker_refresh_check_handler(request: web.Request) -> web.Response:
    """POST /broker/software/refresh-check {verb, agent?} — resolve a dist's
    upstream `latest` so the Host → Software tab can preview current→latest before the
    operator confirms a bump+rebuild. A gated read, origin-checked because it POSTs
    and triggers an in-container resolve (bounded broker-side by
    _UPSTREAM_RESOLVE_MAX_TIME_S). Returns the broker verb's {current, latest} or
    its error envelope. Only `verb` (a fixed allowlist), `agent` (for the agent
    variant) and `key` (for the app variant) cross from the browser."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    verb = body.get("verb")
    if verb not in _REFRESH_CHECK_VERBS:
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": "unknown refresh-check verb"}}, status=200)
    if verb == "agent_refresh_check":
        args = {"agent": body.get("agent", "claude")}
    elif verb == "app_refresh_check":
        args = {"key": body.get("key")}
    else:
        args = {}
    status, reply = await _relay(request, verb, args)
    return web.json_response(reply, status=status)


def _mint_op_id(name: str, action: str) -> str:
    """A safe-basename op_id embedding project/action/ts for a browsable handle,
    plus a random suffix for uniqueness. The broker re-validates it against the
    same charset before it names a file; a project name with valid chars (the
    broker's name regex is a subset of the op_id charset) always yields a valid
    op_id. `time.time()` is fine here — the webui is not a resumable workflow."""
    return f"{name}-{action}-{int(time.time())}-{secrets.token_hex(4)}"


async def _run_op(op_id: str, verb: str, args: dict,
                  broker_token: str, timeout: float) -> None:
    """Background task: drive one write verb at the (serial) broker, keyed by
    op_id so the broker writes its progress log. The HTTP handler already
    returned the op_id; the browser tails the log + polls status. While the
    serial daemon is busy with an earlier op this call blocks at the socket —
    no view file yet — which the browser renders as "doing" until milestones
    start landing."""
    entry = OP_RUNS[op_id]
    try:
        reply = await broker_call(verb, args, token=broker_token,
                                  op_id=op_id, timeout=timeout)
    except BrokerUnavailable:
        entry.update(state="failed",
                     result={"ok": False, "error": {"kind": "broker_unavailable"}})
        return
    except BrokerForbidden:
        entry.update(state="failed",
                     result={"ok": False, "error": {"kind": "forbidden"}})
        return
    except Exception:
        # Catch-all: an unexpected error must move the op to a TERMINAL state, or
        # the background task dies with the entry stuck "running" forever and the
        # browser polls /status with no terminal milestone in the log either.
        entry.update(state="failed",
                     result={"ok": False, "error": {"kind": "internal"}})
        return
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        # Broker token expired mid-op → drop the webui session too (mirrors
        # _relay), so the next browser action re-logins instead of silently 401'ing.
        for cookie, sess in list(BROKER_SESSIONS.items()):
            if sess.get("broker_token") == broker_token:
                BROKER_SESSIONS.pop(cookie, None)
    if verb == "destroy" and reply.get("ok"):
        _project_destroyed_cleanup(str(args.get("name", "")))
    if verb == "box_remove" and reply.get("ok"):
        # The box's editor tab is gone with it, so its address is free again.
        _origin_port_free_one(
            str(args.get("project", "")),
            f"{services.BOX_EDITOR_ID_PREFIX}{args.get('name', '')}")
    entry["result"] = reply
    entry["state"] = "ok" if reply.get("ok") else "failed"


def _project_destroyed_cleanup(name: str) -> None:
    """Forget what this webui holds for a project the broker destroyed."""
    # Release the project's per-editor origin ports (the startup sweep
    # backstops CLI-side destroys that happen while the webui is down).
    _origin_ports_free(name)
    # Its stored SSH sign-in goes with it.
    PROJECT_SSH.pop(name, None)
    # A recreated same-name project starts with detection on and nothing
    # remembered (STAGE_AUTO_PORTS).
    _detection_forget(name, release=False)
    if name in DETECTION_OFF:
        DETECTION_OFF.discard(name)
        _detection_off_save()


def _view_log_terminal(path: Path, frm: int) -> tuple[str | None, int]:
    """Read an op's view log from byte `frm`, at most
    DESTROY_FOLLOW_READ_MAX_BYTES and whole lines only (a partial last line is
    read again at the next poll): (the terminal status "done"/"failed" or None,
    the next cursor). A file not there yet is (None, frm); any other OSError
    propagates."""
    try:
        with open(path, "rb") as f:
            f.seek(frm)
            chunk = f.read(DESTROY_FOLLOW_READ_MAX_BYTES)
    except FileNotFoundError:
        return None, frm
    end = chunk.rfind(b"\n") + 1
    for line in chunk[:end].splitlines():
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict) and rec.get("status") in ("done", "failed"):
            return rec["status"], frm + end
    return None, frm + end


# The running follows, kept referenced so a task is not collected mid-follow.
_DESTROY_FOLLOWS: set = set()


async def _follow_destroy(op_id: str, name: str) -> None:
    """Background task: follow a lane destroy's view log to its terminal and,
    on done, run the destroy cleanup (a failed destroy leaves the project, so
    nothing is forgotten). Gives up quietly, with a log line, when the log
    cannot be read or no terminal comes within DESTROY_FOLLOW_LIMIT_S."""
    path = Path(RS_BROKER_OPLOG_DIR) / f"{op_id}.view.log"
    frm = 0
    deadline = time.monotonic() + DESTROY_FOLLOW_LIMIT_S
    while time.monotonic() < deadline:
        try:
            status, frm = _view_log_terminal(path, frm)
        except OSError as e:
            log.warning(f"destroy {op_id}: cannot read its op log "
                        f"({e.strerror or 'I/O error'}); not following it")
            return
        if status == "done":
            _project_destroyed_cleanup(name)
            return
        if status == "failed":
            return
        await asyncio.sleep(DESTROY_FOLLOW_POLL_S)
    log.warning(f"destroy {op_id}: no end in its op log after "
                f"{DESTROY_FOLLOW_LIMIT_S}s; not following it")


def _start_destroy_follow(op_id: str, name: str) -> None:
    task = asyncio.create_task(_follow_destroy(op_id, name))
    _DESTROY_FOLLOWS.add(task)
    task.add_done_callback(_DESTROY_FOLLOWS.discard)


async def _start_op(request: web.Request, verb: str, args: dict,
                    timeout: float, *, op_seed: str | None = None) -> web.Response:
    """Gated + already origin-checked by the caller: mint an op_id, kick the
    broker verb as a background task, and return the op_id immediately so the
    browser can start tailing the log before the op completes. `op_seed` is the
    string the op_id is built from — defaults to args["name"] (the project, for
    project verbs); the box verbs pass the PROJECT explicitly because their
    args["name"] is the BOX name (or None for an auto-named add), which would
    yield an unscoped "None-…" op_id."""
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    seed = op_seed if op_seed is not None else str(args.get("name", "op"))
    op_id = _mint_op_id(seed, verb)
    # An invalid project name yields an op_id the GET endpoints (and the broker)
    # would reject as a non-basename, leaving the browser with an unpollable
    # handle. Reject it up front as a normal validation error — a valid name (the
    # broker's name regex ⊂ the op_id charset) always mints a valid op_id.
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": "project name has characters not allowed in a project name"}},
            status=200)
    OP_RUNS[op_id] = {"state": "running", "result": None,
                      "broker_token": s["broker_token"]}
    task = asyncio.create_task(
        _run_op(op_id, verb, args, s["broker_token"], timeout))
    OP_RUNS[op_id]["task"] = task
    return web.json_response({"ok": True, "op_id": op_id})


async def broker_create_handler(request: web.Request) -> web.Response:
    """POST /broker/project {name,type,egress,enable[],disable[],memory,cpus} —
    create a project (gated, origin-checked). The broker runs every create in
    its detached child: one synchronous relay that answers at once with the
    op_id or the refusal, then the browser tails the op's logs terminal-first
    (no OP_RUNS entry). The broker's CREATE_WEBUI_FIELDS allow-list is the
    real input boundary (it drops `ssh_port`/any other path-shaped field;
    `mount` is honoured only through the broker's host-declared root gate),
    so the body is forwarded as-is."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    if not isinstance(body, dict):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    name = body.get("name")
    return await _lane_relay(request, "create", body,
                             name if isinstance(name, str) and name else "op")


async def broker_attach_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/attach — JIT keyring: return the project's
    SSH coordinates incl. password (gated, origin-checked). POST + origin-check
    because it returns a credential, not a cacheable read. The browser holds the
    result transiently in memory and never persists it to the vault."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    name = request.match_info.get("name", "")
    status, reply = await _relay(request, "attach", {"name": name})
    return web.json_response(reply, status=status)


async def broker_project_action_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/{action} — start|stop|update|agents_update|destroy
    (gated, origin-checked). Returns {op_id} immediately; the browser tails the op log.
    start/stop/update/agents_update run on the broker's LIFECYCLE LANE: the broker validates,
    spawns a detached child and answers at once, so this is a SYNCHRONOUS
    relay-with-op_id (the broker_build_handler shape) — a background _start_op
    would mark the op finished the moment the spawn returned. A refusal (busy,
    validation) comes back in this response, before any op exists. `destroy`
    takes the broker's create lane the same way; it carries a step-up `proof`
    (the client-side login derivation of the re-typed password) in the body
    that the broker verifies before it spawns anything. Once a destroy is
    accepted, a background follow of its op log runs the webui's own cleanup
    when it ends done."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    name = request.match_info.get("name", "")
    action = request.match_info.get("action", "")
    if action not in ("start", "stop", "update", "agents_update", "destroy"):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    args = {"name": name}
    if action == "destroy":
        try:
            req_body = await request.json()
        except Exception:
            req_body = {}
        proof = req_body.get("proof") if isinstance(req_body, dict) else None
        if isinstance(proof, str):
            args["proof"] = proof
    elif action == "update":
        # The editor extension toggles code-server via `update` enable/disable
        # (STAGE_BOX_EXT_UX C); the Models section changes the per-container-type
        # agent model/effort (STAGE_MODEL_SELECT). The broker's UPDATE_WEBUI_FIELDS
        # is the real boundary — only those reach the verb; nothing host-shaped.
        # ⚠ This forward list is a SECOND filter, in front of the broker's: a field
        # missing HERE is dropped before the broker ever sees it, with no error
        # anywhere. Keep it in lockstep with UPDATE_WEBUI_FIELDS (the webui image
        # carries no `cli/`, so nothing enforces that at import time).
        # Forward for `update` only (start/stop ignore the body).
        try:
            req_body = await request.json()
        except Exception:
            req_body = {}
        if isinstance(req_body, dict):
            for k in ("enable", "disable",
                      "user_model", "user_effort",
                      # the ⚙ Agents box's Referee rows (researcher),
                      # Claude's and pi's
                      "referee_model", "referee_effort",
                      "pi_referee_model", "pi_referee_thinking",
                      # the Editor rows (lab), Claude's and pi's
                      "editor_model", "editor_effort",
                      "pi_editor_model", "pi_editor_thinking",
                      # its Analyst and Surveyor rows, and pi's Analyst row
                      "analyst_model", "analyst_effort",
                      "surveyor_model", "surveyor_effort",
                      "pi_analyst_model", "pi_analyst_thinking",
                      # its Planning session and Work session rows, Claude's and pi's
                      "planner_model", "planner_effort", "work_model", "work_effort",
                      "pi_planner_model", "pi_planner_thinking",
                      "pi_work_model", "pi_work_thinking",
                      # its subagents and checks switches
                      "subagents_switch", "checks_switch", "planner_switch",
                      "agents", "pi_model", "pi_thinking", "contexts", "reset",
                      "harness_mode", "doer_model", "checker_model",
                      "pi_doer_model", "pi_doer_thinking",
                      "pi_checker_model", "pi_checker_thinking", "test_policy",
                      "style",
                      # the agent each helper role runs on
                      "doer_agent", "checker_agent",
                      "analyst_agent", "surveyor_agent",
                      "referee_agent", "editor_agent",
                      # the ⚙ Extensions status-bar switch (#524)
                      "status_bar",
                      # the ⚙ Agents switch for Claude's links to the
                      # Anthropic account
                      "block_account_links",
                      # the ⚙ Agents switch for Claude Code's auto mode
                      "block_auto_mode",
                      # its two blocks of a dev, researcher, companion or
                      # lab project
                      "block_own_web", "block_handmade_subagents",
                      # the ⚙ Project tab's Egress switch ("open"/"locked"/
                      # "allowlist")
                      "egress",
                      # the ⚙ Sharing box's project folders (relative to RS's
                      # datasets folder)
                      "folders",
                      # the Update window's tickbox
                      "keep_installs"):
                if req_body.get(k) is not None:
                    args[k] = req_body[k]
    if action == "destroy":
        return await _lane_relay(request, action, args, name,
                                 on_started=lambda op_id: _start_destroy_follow(op_id, name))
    return await _lane_relay(request, action, args, name)


async def _lane_relay(request: web.Request, verb: str, args: dict,
                      seed: str, *, on_started=None) -> web.Response:
    """Kick a broker lane verb that spawns a detached child and answers at once:
    mint an op_id, one synchronous broker call carrying it, return {ok, op_id}
    or the broker's refusal. The op then lives only in the broker's view log —
    no OP_RUNS entry, so GET /broker/op/<id> reads "unknown" by design and the
    browser tails terminal-first (the view log + /alive). `on_started(op_id)`,
    if given, runs once the broker accepted the op."""
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    op_id = _mint_op_id(seed, verb)
    # Same guard as _start_op: a name the op_id charset rejects would hand the
    # browser an unpollable handle — answer it as a normal validation error.
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
             "message": "project name has characters not allowed in a project name"}},
            status=200)
    # The broker answers a lane verb at once — unless it is still busy with a
    # slow INLINE verb from another tab (a box add/remove, the dev-lane
    # writes). The short bound is deliberate: a longer one would
    # hold the browser's confirm dialog for that verb's whole run. Known
    # residual until those join a lane: past the bound this answers 503 — the
    # Management dialog shows the broker as unreachable, a config-box dialog
    # closes — while the queued request still reaches the broker and the action
    # runs; the next Management render picks it up (seeding).
    try:
        reply = await broker_call(verb, args, token=s["broker_token"],
                                  op_id=op_id, timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # busy / validation → app error
    if on_started is not None:
        on_started(op_id)
    return web.json_response({"ok": True, "op_id": op_id})


async def broker_lifecycle_handler(request: web.Request) -> web.Response:
    """GET /broker/lifecycle — every project start/stop/update in flight on the
    broker's lifecycle lane, and every create/destroy on its create lane,
    {ops:[{op_id, project, verb, state}]} (gated).
    The browser seeds its "starting…" labels and background watchers from this
    after a reload, so the in-flight view does not depend on a page's memory.
    SameSite=Strict cookie is the CSRF defense for this read."""
    status, body = await _relay(request, "lifecycle_active")
    return web.json_response(body, status=status)


async def broker_software_active_handler(request: web.Request) -> web.Response:
    """GET /broker/software/active — every software build in flight on the
    broker's build lane, {ops:[{op_id, verb, target, agent?, state}]} (gated).
    The Host → Software tab seeds its "pulling…" / "queued…" labels and background
    watchers from this after a reload, so the in-flight view does not depend on
    a page's memory. SameSite=Strict cookie is the CSRF defense for this read."""
    status, body = await _relay(request, "build_active")
    return web.json_response(body, status=status)


async def broker_box_add_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/box {name?,preset?,agent?,editor?,fetch?,
    mcps?,repo?,ref?,setup?} — add a box to a running dind project (gated,
    origin-checked).
    Returns {op_id} immediately and tails like create/destroy. The broker's
    BOX_ADD_WEBUI_FIELDS allow-list is the real input boundary; the body is
    forwarded as box fields under the project name from the URL. `browser` is a
    tri-state image toggle (absent/None ⇒ preset default); `agent` defaults to
    None so the box's preset default applies (BoxAddRequest.from_kwargs)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    # ⚠ This dict is a SECOND filter in front of the broker's BOX_ADD_WEBUI_FIELDS:
    # a field missing here never reaches the broker, with no error anywhere. Keep
    # the two in lockstep (the webui image carries no `cli/`, so nothing enforces
    # it at import time). `model`/`effort` = this box's own agent pair.
    args = {"project": project, "name": body.get("name"),
            "preset": body.get("preset"), "agent": body.get("agent"),
            "editor": bool(body.get("editor")),
            # RAW, deliberately NOT bool() like its neighbours: browser is
            # TRI-STATE — absent/None means "the preset's image default", and
            # bool() would collapse None→false, silently forcing base on
            # browser-default presets. The broker request re-validates the type.
            "browser": body.get("browser"),
            # A trusted browser instead of the restricted default — RAW: the
            # broker request refuses anything but a bool (absent = restricted).
            "trusted_browser": body.get("trusted_browser", False),
            # Preset input-field values ({NAME: value}) — raw passthrough; the
            # broker request validates shape + names and never echoes a value.
            "field_values": body.get("field_values"),
            "fetch": bool(body.get("fetch")), "mcps": body.get("mcps"),
            "repo": body.get("repo"), "ref": body.get("ref"),
            "setup": body.get("setup"), "branch": body.get("branch"),
            "model": body.get("model"), "effort": body.get("effort"),
            "pi_model": body.get("pi_model"), "pi_thinking": body.get("pi_thinking"),
            "contexts": body.get("contexts"),
            # The box's working mode and doer/checker models (lockstep with
            # BOX_ADD_WEBUI_FIELDS; dev boxes only, gated in box_add), and its
            # writing style (any box with an agent, gated in box_add too).
            **{f: body.get(f) for f in ("harness_mode", "doer_model", "checker_model",
                                       "pi_doer_model", "pi_doer_thinking",
                                       "pi_checker_model", "pi_checker_thinking",
                                       "test_policy", "style")},
            # Read-only folders (a list of workspace-relative paths) — raw; the
            # broker request validates the shape, box_add the folders.
            "folders": body.get("folders"),
            # Share files with the project — RAW and TRI-STATE like `browser`
            # (absent ⇒ the box type's default; bool() would force it off).
            "share": body.get("share"),
            # RS's status bar in the box's agents (#524) — RAW: absent means
            # the default (on); the broker request refuses a non-bool.
            "status_bar": body.get("status_bar"),
            # The block on a Claude box's links to the Anthropic account — RAW:
            # absent means the default (blocked); the broker request refuses a
            # non-bool.
            "block_account_links": body.get("block_account_links"),
            # The block on Claude Code's auto mode in a Claude box — likewise.
            "block_auto_mode": body.get("block_auto_mode"),
            # Keep the notes' history on Gitea — RAW like `browser`: the broker
            # request refuses anything but a bool.
            "history": body.get("history")}
    return await _start_op(request, "box_add", args, BROKER_OP_TIMEOUT_S,
                           op_seed=project)


async def broker_box_remove_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/box/{box}/remove {proof} — discard a
    sandbox box (gated, origin-checked, STEP-UP). The step-up `proof` (the
    client-side login derivation of the re-typed password) rides the background
    request and the broker re-verifies it; rscore never sees it."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    box = request.match_info.get("box", "")
    args = {"project": project, "name": box}
    try:
        req_body = await request.json()
    except Exception:
        req_body = {}
    proof = req_body.get("proof") if isinstance(req_body, dict) else None
    if isinstance(proof, str):
        args["proof"] = proof
    if isinstance(req_body, dict):
        args["keep_workspace"] = bool(req_body.get("keep_workspace"))
    return await _start_op(request, "box_remove", args, BROKER_OP_TIMEOUT_S,
                           op_seed=project)


async def broker_box_folders_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/box-folders {name, folders} — replace a box's
    read-only folders (gated, origin-checked). Synchronous relay like a box port
    add: the broker re-runs the one box and answers once it runs again. The
    broker's BOX_FOLDERS_WEBUI_FIELDS is the input boundary; this dict is the
    hand-picked second filter in front of it (keep the two in lockstep)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"project": project, "name": body.get("name"),
            "folders": body.get("folders")}
    status, reply = await _relay(request, "box_folders", args)
    return web.json_response(reply, status=status)


async def broker_box_settings_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/box-settings — change a box's agent settings
    (the ⚙ Box agents section; gated, origin-checked). Synchronous relay like a
    box folders change (a working-mode change re-runs the one box). The broker's
    BOX_SETTINGS_WEBUI_FIELDS is the input boundary; this dict is the
    hand-picked second filter in front of it (keep the two in lockstep)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"project": project}
    for k in ("name", "model", "effort", "pi_model", "pi_thinking", "contexts", "reset", "harness_mode", "doer_model",
              "checker_model", "pi_doer_model", "pi_doer_thinking",
              "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
              "status_bar",
              # the box's switch for Claude's links to the Anthropic account
              "block_account_links",
              # the box's switch for Claude Code's auto mode
              "block_auto_mode"):
        if body.get(k) is not None:
            args[k] = body[k]
    status, reply = await _relay(request, "box_settings", args)
    return web.json_response(reply, status=status)


async def broker_project_folders_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/folders — the ⚙ Sharing box's read (gated).
    POST {folders} — record the project's folders, paths relative to RS's
    datasets folder, for its next Update (gated, origin-checked). Both relay
    synchronously; the broker's PROJECT_FOLDERS*_WEBUI_FIELDS are the input
    boundary and these dicts the hand-picked second filter in front of them
    (keep the two in lockstep)."""
    project = request.match_info.get("name", "")
    if request.method == "GET":
        status, reply = await _relay(request, "project_folders", {"project": project})
        return web.json_response(reply, status=status)
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"project": project, "folders": body.get("folders")}
    status, reply = await _relay(request, "project_folders_set", args)
    return web.json_response(reply, status=status)


async def broker_project_agents_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/agents — the ⚙ Agents box's read (gated,
    read-only): the project's agents and what each one runs, read from the
    agents' own settings files. Synchronous relay; the broker's
    PROJECT_AGENTS_WEBUI_FIELDS is the input boundary."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "project_agents", {"project": project})
    return web.json_response(reply, status=status)


async def broker_allowlist_handler(request: web.Request) -> web.Response:
    """GET /broker/allowlist — the Allowlist as the ⚙ Project tab and the New
    Project window show it (gated, read-only): its lines, whether it is saved
    or the default values, and each pinned line's last resolution.
    Synchronous relay with no argument (ALLOWLIST_WEBUI_FIELDS is empty)."""
    status, reply = await _relay(request, "allowlist", {})
    return web.json_response(reply, status=status)


async def broker_allowlist_blocked_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/blocked — the names RS's router refused an
    allowlist project, recently, for the ⚙ Project tab's "Blocked recently"
    (gated, read-only). Synchronous relay; the broker's
    ALLOWLIST_BLOCKED_WEBUI_FIELDS is the input boundary."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "allowlist_blocked", {"project": project})
    return web.json_response(reply, status=status)


async def broker_project_packages_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/packages — a researcher project's
    work packages, for the planner lock in its ⚙ Workflow section (gated,
    read-only, running or stopped). Synchronous relay; the broker's
    PROJECT_PACKAGES_WEBUI_FIELDS is the input boundary."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "project_packages", {"project": project})
    return web.json_response(reply, status=status)


async def broker_boxes_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/boxes — the project's sandbox boxes with live
    container state (gated). A fast read (no op log); relayed synchronously."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "box_list", {"project": project})
    return web.json_response(reply, status=status)


async def broker_box_presets_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/box-presets — the box-preset catalog (built-ins
    + the operator box-registry) + the MCP servers a box is offered (gated). Fast read;
    relayed synchronously. Drives the box window's preset cards + MCP picker.
    die()s (→ non-ok) for a non-dind / stopped project, so the box window's
    fetch-then-open path surfaces the error instead of opening."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "box_presets", {"project": project})
    return web.json_response(reply, status=status)


async def broker_port_add_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/port {port,label,box?} — register an exported
    port (gated, origin-checked). Synchronous relay (an instant file write, not a
    background op). The broker's PORT_ADD_WEBUI_FIELDS allow-list is the input
    boundary; port/label/box come from the body, project from the URL. `box` (F3
    Slice 2b) names an inner box whose 127.0.0.1:<port> is exposed; "" / absent =
    the top-level project container."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"project": project, "port": body.get("port"),
            "label": body.get("label"), "box": body.get("box", ""),
            # Pass-through trio (STAGE_PASSTHROUGH_PORTS). The SPA OMITS
            # host_port on identity claims (absent ⇒ defaults to port) and
            # count when 1; an explicit null refuses loudly by design — never
            # send null/0 placeholders.
            "passthrough": body.get("passthrough", False),
            "host_port": body.get("host_port"),
            "count": body.get("count", 1)}
    status, reply = await _relay(request, "port_add", args)
    return web.json_response(reply, status=status)


async def broker_port_remove_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/port-remove {port} — unregister an exported port
    (gated, origin-checked). No step-up: a tab carries no data."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"project": project, "port": body.get("port"),
            "passthrough": body.get("passthrough", False)}
    status, reply = await _relay(request, "port_remove", args)
    # Free the origin slot for this port on a SUCCESSFUL removal (_relay returns
    # 200 + {ok:true} for a verb success; 401/403/503 + verb-errors are peeled off
    # to non-200 / {ok:false}). The broker verb only edits the on-disk registry, so
    # without this the slot leaks until destroy (DEFECT: pre-existing, but the
    # unconditional-tab change makes it a routine leak — every registered port now
    # holds a slot). A non-int port just means there's nothing to free.
    # Guarded on NOT passthrough: a claim never held an origin slot, and its
    # host_port may numerically equal a page tab's port in another project —
    # freeing port-<n> here would evict that page tab's slot.
    if (status == 200 and isinstance(reply, dict) and reply.get("ok")
            and not body.get("passthrough")):
        try:
            port_n = int(body.get("port"))
        except (TypeError, ValueError):
            port_n = None
        if port_n is not None:
            _origin_port_free_one(
                project, f"{services.EXPORTED_PORT_ID_PREFIX}{port_n}")
    return web.json_response(reply, status=status)


async def broker_web_address_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/web-address {service} — a web-app
    tab is being opened: tell the box the address the tab is opened at and
    relay whether the app answers there ({changed, ready}). The address is
    derived HERE from the request (the browser's host + the tab's allocated
    origin port, no trailing slash) — the client names the tab, never an
    address. Origin-checked; gated by the Management session via _relay."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    service = body.get("service")
    prefix = services.EXPORTED_PORT_ID_PREFIX
    raw = service[len(prefix):] if (isinstance(service, str)
                                    and service.startswith(prefix)) else ""
    if not raw.isdigit():
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
                                    "message": "not a web-app tab"}})
    origin_port = _origin_port_lookup(project, service)
    if origin_port is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "validation",
                                    "message": "this tab has no address yet; "
                                               "reload the page"}})
    address = f"https://{_request_host(request)}:{origin_port}"
    status, reply = await _relay(request, "box_web_address",
                                 {"project": project, "port": int(raw),
                                  "address": address})
    return web.json_response(reply, status=status)


async def broker_ports_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/ports — the project's registered exported ports
    (gated). Fast read; relayed synchronously. Drives the config box's Ports list."""
    project = request.match_info.get("name", "")
    status, reply = await _relay(request, "port_list", {"project": project})
    return web.json_response(reply, status=status)


async def broker_passthrough_handler(request: web.Request) -> web.Response:
    """GET /broker/passthrough — the pass-through block + every claim on the
    host. Webui-LOCAL (read off the /projects:ro mount like /broker/op/*/log —
    no broker round-trip), gated by the management session cookie; under
    /broker/ ON PURPOSE (the session cookie is Path=/broker). Drives the Ports
    dialog's block hint AND the Host → Ports tab."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    claims = _passthrough_claims()
    rows = []
    for p in sorted(claims):
        c = claims[p]
        # One row per CLAIM (its base member), not per span member; an
        # ambiguous base is reported via `ambiguous` below instead.
        if c is None or p != c["host_port"]:
            continue
        rows.append({"project": c["project"], "host_port": c["host_port"],
                     "count": c["count"], "port": c["port"],
                     "label": c["label"]})
    ambiguous = sorted(p for p, c in claims.items() if c is None)
    return web.json_response({"ok": True, "result": {
        "lo": PASSTHROUGH_PORT_LO, "hi": PASSTHROUGH_PORT_HI,
        "claimed": rows, "ambiguous": ambiguous}})


async def broker_origin_dropped_handler(request: web.Request) -> web.Response:
    """GET /broker/origin-ports/dropped — the tabs whose address fell outside
    the origin-port range at this webui's start, in the operator's words, for
    the Host → Projects notice. Webui-LOCAL (no broker call), gated by the
    management session cookie; under /broker/ ON PURPOSE (that cookie is
    Path=/broker). Raw project/service ids are not returned."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    rows = []
    for e in ORIGIN_PORTS_DROPPED:
        d = services.describe_origin_entry(e["project"], e["service"],
                                           GITEA_ORIGIN_KEY, ALDINE_ORIGIN_KEY)
        rows.append({"port": e["port"], "where": d["where"],
                     "what": d["what"]})
    return web.json_response({"ok": True, "result": {
        "lo": ORIGIN_PORT_LO, "hi": ORIGIN_PORT_HI, "dropped": rows}})


async def broker_origin_dropped_dismiss_handler(
        request: web.Request) -> web.Response:
    """POST /broker/origin-ports/dropped/dismiss — clear the moved-address
    notice (origin-checked, session-gated). Lasts for this webui process
    only: the list is never persisted."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    ORIGIN_PORTS_DROPPED.clear()
    return web.json_response({"ok": True})


async def broker_dev_handler(request: web.Request) -> web.Response:
    """GET /broker/dev — the Services-page read (gitea state + per-repo
    mirror/PR/branch status + attachments), relayed to the token-gated
    dev_status verb. A READ: the broker never starts gitea for it (a stopped
    gitea reports running:false; the Services → Gitea Enable button is the
    explicit path). Also feeds the Services page's Gitea bar."""
    status, reply = await _relay(request, "dev_status", {})
    return web.json_response(reply, status=status)


async def broker_dev_sync_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/sync {repo} — trigger a mirror sync (gated,
    origin-checked). One bounded gitea call broker-side — synchronous relay."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    status, reply = await _relay(request, "dev_sync", {"repo": body.get("repo")})
    return web.json_response(reply, status=status)


async def broker_dev_commits_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/commits?repo=<r>&(pr=<n>|branch=<name>)[&page=<n>] — one
    PAGE of the Fetch tab's lazy per-row commit list, relayed to the
    token-gated dev_commits verb. A READ (no origin check — GETs mutate
    nothing; the session gate is _relay's). ALL FOUR keys are forwarded when
    present — the hand-picked args here are the fourth link of the field
    lockstep (request field ↔ DEV_COMMITS_WEBUI_FIELDS ↔ this dict ↔ the app.js
    query); a key missing HERE is dropped silently with no error at any layer,
    which for `page` would silently pin every "show more" click to page 1.
    Absent params stay absent (from_kwargs also treats "" as unset, belt and
    braces)."""
    args: dict = {"repo": request.query.get("repo")}
    pr = request.query.get("pr")
    if pr:
        args["pr"] = pr
    branch = request.query.get("branch")
    if branch:
        args["branch"] = branch
    page = request.query.get("page")
    if page:
        args["page"] = page
    status, reply = await _relay(request, "dev_commits", args)
    return web.json_response(reply, status=status)


async def broker_dev_review_commits_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/review-commits[?repo=<r>&user=<u>[&page=<n>]] — the
    projects, or one page of every commit of one of them, relayed to the
    token-gated dev_review_commits verb. A READ (no origin check; the session gate is
    _relay's). The keys here are a link of the field lockstep
    (DEV_REVIEW_COMMITS_WEBUI_FIELDS): one missing here is dropped silently."""
    args = {k: request.query[k] for k in ("repo", "user", "page")
            if request.query.get(k)}
    status, reply = await _relay(request, "dev_review_commits", args)
    return web.json_response(reply, status=status)


async def broker_dev_repo_status_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/repo-status?repo=<name> — ONE repo's Development status
    for the per-project Fetch tab, relayed to the token-gated dev_repo_status
    verb (the repo-scoped sibling of /broker/dev). A READ (no origin check —
    GETs mutate nothing; the session gate is _relay's). The single `repo` key
    is the fourth link of the field lockstep (request field ↔
    DEV_TARGET_WEBUI_FIELDS ↔ this dict ↔ the app.js query)."""
    status, reply = await _relay(request, "dev_repo_status",
                                 {"repo": request.query.get("repo")})
    return web.json_response(reply, status=status)


async def broker_dev_reviews_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/reviews — every review verdict recorded on the host,
    newest first, relayed to the token-gated dev_reviews verb. A READ (no
    origin check — GETs mutate nothing; the session gate is _relay's) and a
    field-less one, so there is no lockstep to keep: nothing from the query
    reaches the verb. Unlike /broker/dev it answers with gitea stopped, which
    is what lets the Security review page outlive the rows its verdicts were run
    against."""
    status, reply = await _relay(request, "dev_reviews", {})
    return web.json_response(reply, status=status)


async def broker_dev_review_active_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/review-active — the reviews waiting or running, each with
    what it is about, relayed to the token-gated review_active verb. A READ and
    a field-less one: nothing from the query reaches the verb."""
    status, reply = await _relay(request, "review_active", {})
    return web.json_response(reply, status=status)


# The security review's reviewer (Security review, at the top): the choice. In
# lockstep with REVIEWER_SET_WEBUI_FIELDS.
_REVIEWER_FIELDS = ("account", "model", "effort")

# The accounts the search service and the security review sign in with
# (Services → Accounts). The credential is a secret: relayed to the broker and
# nowhere else; no reply carries it. The links of the ACCOUNT_*_WEBUI_FIELDS
# lockstep.
_ACCOUNT_SET_FIELDS = ("harness", "provider", "credential")
_ACCOUNT_AT_ONCE_FIELDS = ("id", "at_once")
_ACCOUNT_REMOVE_FIELDS = ("id",)
_ACCOUNT_RESUME_FIELDS = ("id",)
_ACCOUNT_TEST_FIELDS = ("id", "model")


async def broker_accounts_handler(request: web.Request) -> web.Response:
    """GET /broker/accounts — the accounts (never a credential), each with its
    label, number at once and state, and the earlier credential files still on
    the host."""
    status, body = await _relay(request, "account_list")
    return web.json_response(body, status=status)


async def broker_account_providers_handler(request: web.Request) -> web.Response:
    """GET /broker/accounts/providers — pi's providers and their sign-in methods."""
    status, body = await _relay(request, "account_providers")
    return web.json_response(body, status=status)


async def broker_account_login_handler(request: web.Request) -> web.Response:
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    body = await _search_body(request)
    action = body.get("action")
    if body.get("provider") != "openai-codex" or action not in ("start", "status", "cancel"):
        return web.Response(status=400)
    args = {"provider": body["provider"], "action": action}
    if action != "start":
        args["attempt"] = body.get("attempt")
    status, reply = await _relay(request, "account_login", args)
    return web.json_response(reply, status=status, headers={"Cache-Control": "no-store"})


async def broker_dev_reviewer_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/reviewer — the account that reviews, its model and
    effort, what keeps a review from starting, and the models Claude Code offers."""
    status, body = await _relay(request, "reviewer_settings")
    return web.json_response(body, status=status)


async def broker_dev_active_fork_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/active-fork {repo, user} — set the repo's GLOBAL
    active fork (gated, origin-checked; the Services page's fork dropdown,
    shown only at ≥2 live forks). Synchronous relay — bounded gitea reads."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    status, reply = await _relay(request, "dev_set_active_fork",
                                 {"repo": body.get("repo"),
                                  "user": body.get("user")})
    return web.json_response(reply, status=status)


async def broker_dev_fetch_enabled_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/fetch-enabled {repo, enabled} — show or hide one repo on
    the rs-fetch lists (gated, origin-checked; the Services page's Repos tab).
    Synchronous relay — the verb is one host-file write and makes no gitea call.

    BOTH keys are named below on purpose. The broker filters a relayed request
    down to its field allowlist and DROPS an unknown field with no error, so a
    key missing from this dict fails silently at every layer; `enabled` losing
    its way would read as "disable" forever. The verb's validator refuses a
    missing one rather than coercing it, which turns that hop failure loud."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    status, reply = await _relay(request, "dev_set_fetch_enabled",
                                 {"repo": body.get("repo"),
                                  "enabled": body.get("enabled")})
    return web.json_response(reply, status=status)


async def broker_dev_gitea_start_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-start — DELIBERATELY enable/provision gitea (gated,
    origin-checked; the Services → Gitea "Enable Gitea" button + the
    Services-page stopped branch). A TAILED op (dev_gitea_start ∈
    PROGRESS_VERBS): returns {op_id} immediately and runs as a background task so
    the one-time image pull streams milestones, instead of a bare inline relay
    that would freeze the browser on the ~30-60s pull. `op_seed` is fixed (no
    project) → a "dev-gitea-…" op_id."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    return await _start_op(request, "dev_gitea_start", {}, BROKER_OP_TIMEOUT_S,
                           op_seed="dev-gitea")


async def broker_dev_repo_remove_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/repo-remove {repo, proof} — delete a finished repo's
    mirror + its retired forks + the retired identities (gitea users) that own
    them (gated, origin-checked, STEP-UP). The step-up
    `proof` (client-side derivation of the retyped master password — the raw
    password never transits) rides the args and is consumed by the broker's
    dispatch gate, exactly as box_remove does.

    A tailed op (dev_repo_remove ∈ PROGRESS_VERBS): the delete makes N bounded
    gitea calls (enumerate the forks, delete each retired one, delete the
    mirror), which on a repo with several retired consumers could brush the 30s
    relay window and report a false "unreachable" while the broker completes.
    The broker's own gate is the authority — it refuses on a LIVE fork and
    fails closed if it cannot enumerate."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"repo": body.get("repo")}
    proof = body.get("proof")
    if isinstance(proof, str):
        args["proof"] = proof
    return await _start_op(request, "dev_repo_remove", args,
                           BROKER_OP_TIMEOUT_S, op_seed="dev-repo")


async def broker_dev_purge_consumer_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/purge-consumer {user, proof} — delete a RETIRED dev
    identity: its gitea user and every fork it owns, freeing the name for a
    same-named project or box (gated, origin-checked, STEP-UP). The step-up
    `proof` rides the args and is consumed by the broker's dispatch gate.

    A tailed op, for the dev_repo_remove reasons: the purge makes several
    bounded gitea calls (existence, the owned-repo enumeration, then a
    delete_user that cascades N repo deletions server-side), and a wrong step-up
    proof should surface as a FAILED op in phase 2 rather than an inline error.
    `op_seed` is EXPLICIT: _start_op defaults it to args["name"], which this
    verb does not carry, so the id would otherwise be unscoped.

    The broker's gates are the authority — it refuses when the attachment ledger
    still names the identity, and when any of its forks is still live."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"user": body.get("user")}
    proof = body.get("proof")
    if isinstance(proof, str):
        args["proof"] = proof
    return await _start_op(request, "dev_purge_consumer", args,
                           BROKER_OP_TIMEOUT_S, op_seed="dev-purge")


async def broker_dev_passwd_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/passwd {password, proof} — set the sandbox-admin gitea
    password (gated, origin-checked, STEP-UP). The step-up `proof` (client-side
    derivation of the retyped master password — the raw master password never
    transits) rides the args and is consumed by the broker's dispatch gate; the
    new gitea password is the single allow-listed verb field. A tailed op
    (dev_passwd ∈ PROGRESS_VERBS); args live only in the task closure —
    OP_RUNS never stores them."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"password": body.get("password"), "proof": body.get("proof")}
    return await _start_op(request, "dev_passwd", args, BROKER_OP_TIMEOUT_S,
                           op_seed="dev-gitea")


async def broker_services_backup_status_handler(request: web.Request) -> web.Response:
    """GET /broker/services/backup — where the kept backup is, how big, how old,
    the same for a backup of Gitea alone, and whether the machine has service data.

    Relayed rather than read off the filesystem: the files deliberately live
    OUTSIDE anything this container has mounted (the encrypted file gets here
    only as the copy of a download), and the HOST path is not derivable from in
    here. A READ, so no origin check; the session gate is _relay's.
    """
    status, reply = await _relay(request, "services_backup_status", {})
    return web.json_response(reply, status=status)


async def broker_services_backup_handler(request: web.Request) -> web.Response:
    """POST /broker/services/backup {passphrase, proof} — take an encrypted
    backup of every shared service (gated, origin-checked, STEP-UP). Minutes of
    work on the broker's detached build lane, relayed like the Gitea upgrade:
    the passphrase rides this body and the broker envelope only."""
    return await _relay_dev_gitea_lane(request, "services_backup", "backup",
                                       ("passphrase", "proof"), seed="services")


async def broker_backup_discard_handler(request: web.Request) -> web.Response:
    """POST /broker/services/backup-discard {proof, name?} — remove the kept
    backup, or with `name` one copy a restore kept —
    and POST /broker/dev/board-discard {proof} — remove a kept backup of Gitea
    alone (gated, origin-checked, STEP-UP).

    Step-up gated by maintainer ruling: either file can be the only copy of a
    board an agent already destroyed, so a live session alone must not delete it.

    Mints an op rather than relaying synchronously, even though the verb is two
    unlinks: the browser reaches it through the shared confirm-and-tail dialog,
    whose ONLY success path requires an `op_id`. A synchronous `_relay` here
    returns {ok, result} with no op_id, so the dialog reports "Failed" on a
    discard that actually succeeded, never re-renders the panel, and leaves
    Discard offered on a file that is gone.
    """
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    # `proof` forwarded EXPLICITLY. This handler hand-picks body keys into args
    # (the documented fourth-link trap), and a forgotten proof does not fail
    # loudly — the step-up gate simply refuses, which reads to the operator as a
    # wrong password rather than as a bug here.
    args = {"proof": body.get("proof")}
    verb = ("dev_board_discard" if request.path == "/broker/dev/board-discard"
            else "services_backup_discard")
    # `name`, forwarded the same way: one copy a restore kept, by file name
    # (the broker's service_backup checks it); absent = the kept backup.
    if verb == "services_backup_discard" and "name" in body:
        args["name"] = body.get("name")
    return await _start_op(request, verb, args, BROKER_OP_TIMEOUT_S, op_seed="services")


# --- a backup of the services to and from the browser --------------------------
# At most one transfer at a time, and TRANSFER_FILE is its file: the copy the
# broker's child made for a download, or an upload the child restores.
# `_transfer` is it, or None:
#   kind      "download" | "upload"
#   session   the Management session that asked for it; no other may go on with it
#   state     copying → ready → sending                           (a download)
#             checking → expected → receiving → received → restoring  (an upload)
#   op_id     the broker's operation, while it copies or restores
# The waiting states (ready, expected, received) give way to the next transfer;
# the others refuse it. A transfer that ends, in whatever way, removes the file.
_transfer: dict | None = None
_TRANSFER_WAITING = ("ready", "expected", "received")
# The running watches, kept referenced so a task is not collected.
_TRANSFER_WATCHES: set = set()


class _TransferRefused(Exception):
    """A refusal whose text is shown on the page."""


def _transfer_error(kind: str, message: str) -> web.Response:
    return web.json_response({"ok": False, "error": {"kind": kind, "message": message}})


def _transfer_unlink() -> None:
    """Remove the file, by its name. Only a plain file is removed: anything else
    was not put there by RS, and is refused here and by the host's helper."""
    try:
        if stat.S_ISREG(os.lstat(TRANSFER_FILE).st_mode):
            os.unlink(TRANSFER_FILE)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.warning(f"the transferred backup could not be removed ({e.strerror})")


def _transfer_end(t: dict) -> None:
    global _transfer
    if _transfer is t:
        _transfer = None
        _transfer_unlink()


def _transfer_look(t: dict) -> None:
    """Follow the broker's operation in its view log: a finished copy is ready
    to send; a failed copy and a finished restore end the transfer."""
    if t["state"] not in ("copying", "restoring") or t["op_id"] is None:
        return
    path = Path(RS_BROKER_OPLOG_DIR) / f"{t['op_id']}.view.log"
    try:
        status, t["log_from"] = _view_log_terminal(path, t["log_from"])
    except OSError:
        return
    if status == "done" and t["state"] == "copying":
        t["state"] = "ready"
    elif status:
        _transfer_end(t)


async def _transfer_watch(t: dict) -> None:
    """End a transfer nobody goes on with: its file goes when the operation
    failed, or when the session that could have used it is over."""
    while _transfer is t:
        _transfer_look(t)
        s = BROKER_SESSIONS.get(t["session"])
        if t["state"] in _TRANSFER_WAITING and (s is None or time.time() > s["expires"]):
            _transfer_end(t)
        await asyncio.sleep(DESTROY_FOLLOW_POLL_S)


async def _transfer_claim(request: web.Request, kind: str, state: str) -> dict:
    """Make this session's transfer the one transfer, or refuse while another
    one runs. What an earlier one left is removed."""
    global _transfer
    old = _transfer
    if old is not None:
        _transfer_look(old)
    if old is not None and _transfer is old and old["state"] not in _TRANSFER_WAITING:
        # A copy or restore whose process was killed wrote no end to its log.
        ended = False
        if old["state"] in ("copying", "restoring") and old["op_id"] is not None:
            _, reply = await _relay(request, "build_alive", {"op_id": old["op_id"]})
            ended = reply.get("ok") is True and reply["result"].get("alive") is False
        if not ended or _transfer is not old:
            raise _TransferRefused("another download or upload of a backup is running; try "
                                   "again when it has finished")
    _transfer_unlink()
    if os.path.lexists(TRANSFER_FILE):
        raise _TransferRefused("something that is not a plain file is at the place of the file "
                               "in the web UI's storage (the volume rs-services-transfer); RS "
                               "never puts it there, and it has to be removed on the host first")
    s = _broker_session(request)
    t = _transfer = {"kind": kind, "session": s["cookie"] if s else None,
                     "state": state, "op_id": None, "log_from": 0}
    task = asyncio.create_task(_transfer_watch(t))
    _TRANSFER_WATCHES.add(task)
    task.add_done_callback(_TRANSFER_WATCHES.discard)
    return t


def _transfer_of(request: web.Request, kind: str, state: str) -> dict | None:
    """The transfer, when it is of this kind, in this state and this session's."""
    t, s = _transfer, _broker_session(request)
    return t if t is not None and t["kind"] == kind and t["state"] == state \
        and s is not None and t["session"] == s["cookie"] else None


async def broker_services_download_start_handler(request: web.Request) -> web.Response:
    """POST /broker/services/backup-download {proof} — have the broker copy the
    kept backup to where this container can read it (gated, origin-checked,
    STEP-UP; on the build lane, since a large file takes a while). The page
    tails the op and then fetches the link below."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        t = await _transfer_claim(request, "download", "copying")
    except _TransferRefused as e:
        return _transfer_error("busy", str(e))
    return await _transfer_lane(request, t, "services_backup_copy", "download", ("proof",))


async def _transfer_lane(request: web.Request, t: dict, verb: str, kind: str,
                         fields: tuple) -> web.Response:
    """Start the transfer's broker operation; one that did not start ends it."""
    try:
        return await _relay_dev_gitea_lane(request, verb, kind, fields, seed="services",
                                           on_started=lambda op_id: t.update(op_id=op_id))
    finally:
        if t["op_id"] is None:
            _transfer_end(t)


async def broker_services_download_handler(request: web.Request) -> web.StreamResponse:
    """GET /broker/services/backup-download/{op_id} — the copy, streamed to the
    browser as a file. Works once, and only in the session that asked for the
    copy; the copy is removed when the sending ends, however it ends."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if _transfer is not None:
        _transfer_look(_transfer)               # the page can see the end first
    t = _transfer_of(request, "download", "ready")
    if t is None or t["op_id"] != request.match_info["op_id"]:
        return web.Response(status=404, text="This download was used already, has ended, or "
                                             "was asked for in another session. Start it again "
                                             "from the Backup dialog.")
    t["state"] = "sending"
    fd = response = None
    try:
        fd = os.open(TRANSFER_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(errno.EINVAL, "not a plain file")
        day = datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d")
        response = web.StreamResponse(headers={
            "Content-Type": "application/octet-stream",
            "Content-Length": str(st.st_size),
            "Content-Disposition": f'attachment; filename="rs-services-{day}.gpg"',
            "Cache-Control": "no-store"})
        await response.prepare(request)
        while chunk := await asyncio.to_thread(os.read, fd, TRANSFER_CHUNK_BYTES):
            await response.write(chunk)
        await response.write_eof()
        return response
    except ConnectionError:
        log.info("the download of a backup was cancelled")
        return response
    except OSError as e:
        log.error(f"the copy of a backup could not be read ({e.strerror})")
        if response is not None and response.prepared:
            request.transport.abort()           # the browser sees a broken download
            return response
        return web.Response(status=500, text="The copy of the backup could not be read.")
    finally:
        if fd is not None:
            os.close(fd)
        _transfer_end(t)


async def broker_services_restore_check_handler(request: web.Request) -> web.Response:
    """POST /broker/services/restore-check {proof, size} — may a file of this
    size be uploaded and restored here? (gated, origin-checked, STEP-UP.) The
    broker refuses on a machine with service data; a yes is good for one upload
    in this session."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    size = body.get("size")
    if type(size) is not int or size < 0:
        return _transfer_error("validation", "choose a backup file")
    try:
        t = await _transfer_claim(request, "upload", "checking")
    except _TransferRefused as e:
        return _transfer_error("busy", str(e))
    try:
        status, reply = await _relay(request, "services_restore_check",
                                     {"proof": body.get("proof")})
        if status != 200 or not reply.get("ok"):
            return web.json_response(reply, status=status)
        room = os.statvfs(TRANSFER_FILE.parent)
        if room.f_bavail * room.f_frsize < size:
            return _transfer_error("validation", "there is not enough free disk space for the "
                                                 "file; nothing was uploaded")
        t["state"] = "expected"
        return web.json_response({"ok": True})
    finally:
        if t["state"] != "expected":
            _transfer_end(t)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


async def broker_services_upload_handler(request: web.Request) -> web.Response:
    """POST /broker/services/restore-upload — the backup file, as the request's
    body, written to the transfer volume as it arrives (gated, origin-checked,
    and only after the check above said yes to this session). A part that did
    not arrive whole is removed."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    t = _transfer_of(request, "upload", "expected")
    if t is None:
        return _transfer_error("validation", "this upload was not announced, or another one "
                                             "took its place; start the restore again")
    t["state"] = "receiving"
    fd, got = None, 0
    try:
        try:
            fd = os.open(TRANSFER_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                         | os.O_CLOEXEC, 0o600)
        except OSError as e:
            return _transfer_error("failed", "the uploaded file could not be stored "
                                             f"({e.strerror})")
        async for chunk in request.content.iter_chunked(TRANSFER_CHUNK_BYTES):
            try:
                await asyncio.to_thread(_write_all, fd, chunk)
            except OSError as e:
                return _transfer_error("failed", "the upload was stopped and the part that had "
                                                 "arrived was removed: " + (
                    "the disk is full" if e.errno == errno.ENOSPC else
                    f"it could not be stored ({e.strerror})"))
            got += len(chunk)
        if request.content_length not in (None, got):
            return _transfer_error("failed", "the file did not arrive whole; the part that had "
                                             "arrived was removed")
        t["state"] = "received"
        return web.json_response({"ok": True})
    except ConnectionError:
        log.info("the upload of a backup broke off")
        return web.Response(status=400)                 # nobody is there to read it
    finally:
        if fd is not None:
            os.close(fd)
        if t["state"] != "received":
            _transfer_end(t)


async def broker_services_restore_handler(request: web.Request) -> web.Response:
    """POST /broker/services/restore {passphrase, proof} — restore the file this
    session uploaded (gated, origin-checked, STEP-UP; on the build lane). The
    passphrase rides this body and the broker envelope only. The file is
    removed when the restore has ended or was refused."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    t = _transfer_of(request, "upload", "received")
    if t is None:
        return _transfer_error("validation", "there is no uploaded file to restore; start the "
                                             "restore again")
    t["state"] = "restoring"
    return await _transfer_lane(request, t, "services_restore", "restore",
                                ("passphrase", "proof"))


async def broker_dev_review_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/review {repo, pr} | {repo, commit}, each with an
    optional `user` (the fork to read; default the active one) — kick one review
    (a whole PR, or a single commit by full sha) on the broker's PARALLEL
    detached review lane (gated, origin-checked). The broker_build_handler
    shape: mint an op_id, synchronous relay-with-op_id (the broker spawns the
    child and returns fast — no lock, any number may be in flight), return {op_id};
    the browser then tails /broker/op/<id>/log (+ build_alive covers review
    ops). Only the locator fields cross from the browser; the broker re-filters
    against REVIEW_WEBUI_FIELDS and shape-validates pre-spawn (exactly one of
    pr/commit)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    # Build args from the body's locator keys only (the hand-picked-args
    # fourth link of the field lockstep): absent keys stay absent so
    # from_kwargs' exactly-one-of gate sees the true shape.
    args = {k: body.get(k) for k in ("repo", "pr", "commit", "user")
            if body.get(k) is not None}
    op_id = _mint_op_id("dev-review", "commit" if body.get("commit") else "pr")
    try:
        reply = await broker_call("review_pr", args, token=s["broker_token"],
                                  op_id=op_id, timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # validation → app error
    return web.json_response({"ok": True, "op_id": op_id})


async def broker_dev_image_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/image?repo=<name> — one repo's built image (commit, git
    tags, size), relayed to the token-gated dev_image_show verb. A READ (no
    origin check; the session gate is _relay's). The single `repo` key is the
    hand-picked link of the field lockstep (DEV_TARGET_WEBUI_FIELDS)."""
    status, reply = await _relay(request, "dev_image_show",
                                 {"repo": request.query.get("repo")})
    return web.json_response(reply, status=status)


async def broker_dev_image_active_handler(request: web.Request) -> web.Response:
    """GET /broker/dev/image-active — the image builds running right now
    ([{op_id, repo}]), relayed to the token-gated dev_image_active verb. A
    field-less READ: the Repos tab re-learns running builds after a reload."""
    status, reply = await _relay(request, "dev_image_active", {})
    return web.json_response(reply, status=status)


async def broker_dev_image_build_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/image-build {repo, ref?, dockerfile?} — build a repo's
    image (gated, origin-checked). Minutes of work, so it runs on the broker's
    detached dev lane: an op_id minted here, a synchronous relay (the broker
    spawns and answers at once), {op_id} back for the log tail. An absent or
    empty `ref` / `dockerfile` means the default branch and the remembered
    path (the verb's request reads both the same way)."""
    return await _relay_dev_gitea_lane(request, "dev_image_build", "image",
                                       ("repo", "ref", "dockerfile"))


async def broker_dev_image_cancel_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/image-cancel {op_id} — stop a running image build
    (gated, origin-checked). Synchronous relay: the verb records the cancel
    and signals the job; it destroys nothing itself."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    status, reply = await _relay(request, "dev_image_cancel",
                                 {"op_id": body.get("op_id")})
    return web.json_response(reply, status=status)


async def broker_dev_image_discard_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/image-discard {repo} — remove a repo's built image
    (gated, origin-checked; no step-up: the image is rebuilt from its commit).
    Synchronous relay — a few bounded Gitea calls."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    status, reply = await _relay(request, "dev_image_discard",
                                 {"repo": body.get("repo")})
    return web.json_response(reply, status=status)


async def broker_dev_gitea_upgrade_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-upgrade {passphrase, proof} — upgrade the shared
    Gitea to the shipped release (gated, origin-checked, STEP-UP). Minutes of
    work, so it runs on the broker's detached dev lane: the broker_dev_box_handler
    shape — mint an op_id, relay synchronously (the broker spawns and returns at
    once), hand back {op_id} for the terminal-first log tail. The passphrase is a
    SECRET: it rides this body and the broker envelope only (no _start_op, so no
    OP_RUNS copy, never a log). `proof` is forwarded explicitly — this handler
    hand-picks its args, and a dropped proof reads as a wrong password."""
    return await _relay_dev_gitea_lane(request, "dev_gitea_upgrade", "upgrade",
                                       ("passphrase", "proof"))


async def broker_dev_gitea_rollback_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-rollback {proof} — go back from a successful
    upgrade to the release kept beside it (gated, origin-checked, STEP-UP). On
    the broker's detached dev lane like the upgrade; the proof is its only
    field."""
    return await _relay_dev_gitea_lane(request, "dev_gitea_rollback", "rollback",
                                       ("proof",))


async def _relay_dev_gitea_lane(request: web.Request, verb: str, kind: str,
                                fields: tuple, seed: str = "dev-gitea",
                                on_started=None) -> web.Response:
    """The detached-lane relay the Gitea moves, an image build and the services'
    backup, download and restore share: the hand-picked ``fields`` from the
    body, an op_id minted here, a synchronous relay (the broker spawns and
    answers at once; ``on_started`` then gets the op_id), and {op_id} back for
    the log tail."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {k: body.get(k) for k in fields}
    op_id = _mint_op_id(seed, kind)
    try:
        reply = await broker_call(verb, args,
                                  token=s["broker_token"], op_id=op_id,
                                  timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # refusal → app error
    if on_started is not None:
        on_started(op_id)
    return web.json_response({"ok": True, "op_id": op_id})


async def broker_dev_gitea_discard_previous_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-discard-previous {proof} — delete the Gitea release
    kept after an upgrade, with its data and pre-upgrade backup (gated,
    origin-checked, STEP-UP). Mints an op for the confirm-and-tail dialog, whose
    only success path needs an op_id (the board-discard precedent)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"proof": body.get("proof")}
    return await _start_op(request, "dev_gitea_discard_previous", args,
                           BROKER_OP_TIMEOUT_S, op_seed="dev-gitea")


async def broker_dev_gitea_remove_keys_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-remove-keys {proof} — remove the keys left of a
    Gitea that is gone with its data (gated, origin-checked, STEP-UP). Mints an op,
    like the discard above."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    args = {"proof": body.get("proof")}
    return await _start_op(request, "dev_gitea_remove_keys", args,
                           BROKER_OP_TIMEOUT_S, op_seed="dev-gitea")


async def broker_dev_box_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/dev-box {url, pat?, name?, agent?, editor?} —
    provision a dev box from a GitHub URL (mirror+fork+attach+create as ONE
    action) on the broker's detached dev-box lane (gated, origin-checked). The
    broker_dev_review_handler shape: mint an op_id, synchronous
    relay-with-op_id (the broker spawns the detached child and returns fast —
    the ~120s migrate never rides this call), return {op_id}; the browser
    tails the view log terminal-first (build_alive covers dev-box ops via the
    per-op lock). The optional `pat` is a per-repo SECRET: it rides this POST
    body + the broker envelope only — never OP_RUNS (this path doesn't use
    _start_op), never a log; the broker re-filters against
    DEV_BOX_WEBUI_FIELDS and shape-validates pre-spawn."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    project = request.match_info.get("name", "")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    # Lockstep with DEV_BOX_WEBUI_FIELDS — a field missing here is dropped before
    # the broker sees it. The dev box is the one where the model choice matters
    # most, so it must be threaded on THIS route too (it does not go through
    # box_add's route).
    args = {"project": project, "url": body.get("url"), "pat": body.get("pat"),
            "name": body.get("name"), "agent": body.get("agent"),
            "editor": bool(body.get("editor")), "branch": body.get("branch"),
            "model": body.get("model"), "effort": body.get("effort"),
            "pi_model": body.get("pi_model"), "pi_thinking": body.get("pi_thinking"),
            "contexts": body.get("contexts"),
            # The box's working mode and doer/checker models (lockstep with
            # DEV_BOX_WEBUI_FIELDS).
            **{f: body.get(f) for f in ("harness_mode", "doer_model", "checker_model",
                                       "pi_doer_model", "pi_doer_thinking",
                                       "pi_checker_model", "pi_checker_thinking",
                                       "test_policy", "style")},
            # Share files — RAW like the plain box route's (tri-state; the
            # broker request refuses anything but a bool or absent).
            "share": body.get("share"),
            # The box's MCP servers (a list of names) — raw; the broker
            # request validates the shape, box_add the names.
            "mcps": body.get("mcps"),
            # RS's status bar (#524) — RAW, absent ⇒ on.
            "status_bar": body.get("status_bar"),
            # The block on Claude's links to the Anthropic account — RAW,
            # absent ⇒ blocked.
            "block_account_links": body.get("block_account_links"),
            # The block on Claude Code's auto mode — RAW, absent ⇒ blocked.
            "block_auto_mode": body.get("block_auto_mode")}
    op_id = _mint_op_id(project, "dev-box")
    try:
        reply = await broker_call("dev_box_provision", args,
                                  token=s["broker_token"], op_id=op_id,
                                  timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # validation → app error
    return web.json_response({"ok": True, "op_id": op_id})


async def broker_dev_project_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/project {name, workflow?, url?, pat?, branch?, egress?,
    enable?, disable?, user_model?, user_effort?, agents?} —
    provision a dev PROJECT from a GitHub URL (mirror + project-create as ONE
    action) on the broker's detached dev lane (gated,
    origin-checked). The broker_dev_box_handler shape: mint an op_id,
    synchronous relay-with-op_id (the broker spawns the detached child and
    returns fast — the ~120s migrate never rides this call), return {op_id};
    the browser tails the view log terminal-first (build_alive covers dev-lane
    ops via the per-op lock). `workflow` threads the manifest the dialog was
    opened from (BYO dev-flagged workflows create what their manifest says;
    the broker fails a non-dev workflow closed). A local workflow takes no
    `url`, `pat` or `branch`: absent keys relay as None, and whether one is
    needed or refused is the broker's to say. The optional `pat` is a
    per-repo SECRET: it rides this POST body + the broker envelope only —
    never OP_RUNS (this path doesn't use _start_op), never a log; the broker
    re-filters against DEV_PROJECT_WEBUI_FIELDS and shape-validates
    pre-spawn. The op_id mint seeds a fallback name so an empty `name` still
    reaches from_kwargs for the real validation error instead of dying on the
    op_id charset."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    s = _broker_session(request)
    if s is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    name = body.get("name")
    # Lockstep with DEV_PROJECT_WEBUI_FIELDS.
    args = {"name": name, "workflow": body.get("workflow"),
            "url": body.get("url"), "pat": body.get("pat"),
            "branch": body.get("branch"),
            "egress": body.get("egress"), "enable": body.get("enable"),
            "disable": body.get("disable"),
            "user_model": body.get("user_model"),
            "user_effort": body.get("user_effort"),
            # pi's starting model + thinking level (the dialog's pi tab).
            "pi_model": body.get("pi_model"),
            "pi_thinking": body.get("pi_thinking"), "contexts": body.get("contexts"),
            # The working mode and the doer/checker models (lockstep with
            # DEV_PROJECT_WEBUI_FIELDS; this handler forwards by name).
            **{f: body.get(f) for f in ("harness_mode", "doer_model", "checker_model",
                                       "pi_doer_model", "pi_doer_thinking",
                                       "pi_checker_model", "pi_checker_thinking",
                                       "test_policy", "style",
                                       "doer_agent", "checker_agent")},
            # The agent set; an absent key relays as None ⇒ the workflow preset.
            "agents": body.get("agents"),
            # Read-only folders, relative to RS's datasets folder (the broker gates).
            "mount": body.get("mount"),
            # RS's status bar (#524) — RAW, absent ⇒ on.
            "status_bar": body.get("status_bar"),
            # The block on Claude's links to the Anthropic account — RAW,
            # absent ⇒ blocked.
            "block_account_links": body.get("block_account_links"),
            # The block on Claude Code's auto mode — RAW, absent ⇒ blocked.
            "block_auto_mode": body.get("block_auto_mode"),
            # The project's two blocks — RAW, absent ⇒ the broker's defaults —
            # and the MCP servers of its agent (a list of names).
            "block_own_web": body.get("block_own_web"),
            "block_handmade_subagents": body.get("block_handmade_subagents"),
            "mcp_servers": body.get("mcp_servers"),
            # The skills that are on (a list of ids) — RAW, absent ⇒ the
            # type's defaults.
            "skills": body.get("skills")}
    op_id = _mint_op_id(name if isinstance(name, str) and name else "dev",
                        "dev-project")
    try:
        reply = await broker_call("dev_project_provision", args,
                                  token=s["broker_token"], op_id=op_id,
                                  timeout=BROKER_CALL_TIMEOUT_S)
    except BrokerUnavailable:
        return web.json_response(
            {"ok": False, "error": {"kind": "broker_unavailable"}}, status=503)
    except BrokerForbidden:
        return web.json_response(
            {"ok": False, "error": {"kind": "forbidden"}}, status=403)
    if (not reply.get("ok")
            and reply.get("error", {}).get("kind") == "unauthorized"):
        BROKER_SESSIONS.pop(s["cookie"], None)
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    if not reply.get("ok"):
        return web.json_response(reply, status=200)   # validation → app error
    return web.json_response({"ok": True, "op_id": op_id})


async def dev_gitea_session_handler(request: web.Request) -> web.Response:
    """POST /broker/dev/gitea-session — mint the shared-gitea origin session
    (STAGE_DEV_GITEA S3). MANAGEMENT-SESSION-ANCHORED: the trust anchor is the
    broker login (the SPA's Management session cookie). That cookie is
    Path=/broker, so this route MUST live under /broker/ or the browser never
    sends it (a /dev/... mint would 401 while logged in — caught live by the
    acceptance harness). It never reaches port-root origin requests either,
    which is why the mint sets a dedicated Path=/ cookie (the /session/<proj>
    pattern) under the sentinel name, validated per-request by
    origin_proxy_handler against the same SESSIONS map. Allocates the gitea
    origin port on first use and returns the origin URL for the iframe."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    port = _origin_port_for(GITEA_ORIGIN_KEY, GITEA_ORIGIN_SERVICE)
    if port is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "exhausted",
             "message": "origin-port pool exhausted"}}, status=503)
    token = _session_mint(GITEA_ORIGIN_KEY)
    response = web.json_response(
        {"ok": True, "url": f"https://{_request_host(request)}:{port}/",
         "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(
        services.session_cookie_name(PUBLISHED_PORT, GITEA_ORIGIN_KEY), token,
        path="/",
        httponly=True, secure=True, samesite="Strict",
        max_age=SESSION_TTL_SECONDS,
    )
    return response


def _read_host_stats() -> dict:
    """Host-wide CPU counters + memory, from this container's /proc. rs-webui
    runs under the docker daemon's default runtime with no lxcfs — runc in the
    shipped setup — so /proc/stat and /proc/meminfo are the HOST kernel's, not
    a cgroup slice. Raw counters only — the browser turns its own samples of
    the last minute into a CPU percentage, so every viewer's figure covers its
    own window and nothing is kept here.

    cpu: the first eight fields of the aggregate `cpu` line (user nice system
    idle iowait irq softirq steal, in jiffies; guest/guest_nice are already
    counted inside user/nice). busy = total - idle - iowait.
    mem: MemTotal and MemAvailable in bytes (used = total - available, what
    `free` calls used; reclaimable page cache counts as available)."""
    with open("/proc/stat") as f:
        fields = [int(x) for x in f.readline().split()[1:9]]
    total = sum(fields)
    idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                mem[key] = int(rest.split()[0]) * 1024
    return {
        "cpu": {"busy": total - idle, "total": total},
        "mem": {"total": mem["MemTotal"], "available": mem["MemAvailable"]},
    }


# ---- /broker/activity — the sidebar's activity boxes (#560) ---------------
# Each container's activity recorder writes `.rs/activity.json` in its own
# workspace: the project's agent at `<root>/<p>/workspace/.rs/activity.json`,
# a box at `<root>/<p>/workspace/boxes/<b>/.rs/activity.json`. Every byte there
# (and the box list beside it) is written by the project's agents, and this
# read runs on the sidebar's 15 s poll for every shown project, on the one
# event loop every terminal shares: so each path is walked by descriptor from
# the projects root refusing a link at every step, the file must be a regular
# file opened non-blocking (a planted FIFO never stalls the loop), and every
# read is bounded. A project's failure is reported for that project only.
#
# The summary's fixed shape ({v, run, working, waiting, subagents, handbacks},
# run = 36-char boot id + ":" + a tick count) is under 200 bytes; 1 KiB leaves
# room for any whitespace a writer adds and still rejects anything else at
# once.
ACTIVITY_SUMMARY_MAX_BYTES = 1024
ACTIVITY_SUMMARY_VERSION = 1           # rs-activity.py SUMMARY_VERSION (pinned)
ACTIVITY_RUN_MAX_CHARS = 80
# The project record and the box list: a legitimate box entry is a few hundred
# bytes plus its folder and port lists (each name or number tens of bytes);
# twelve boxes with a hundred folders and ports each come to about 60 KB.
# 256 KiB keeps four times that, and parsing a hostile file of that size costs
# the shared loop a few milliseconds per poll, not a stall. The same cap bounds
# the reads behind the tab strip, the box editor's routing and the sidebar's
# badges (_read_project_extensions, _read_project_marker, _read_dev_gitea),
# which run on the same shared loop.
ACTIVITY_ORCH_MAX_BYTES = 256 * 1024
# A project holds at most one box per box address (rs_sandbox BOX_IP_LO..HI =
# 14..25), so a longer box list is not one RS wrote.
ACTIVITY_MAX_BOXES = 12
# rscore._BOX_NAME_RE (pinned): checked before any path is built from a name.
ACTIVITY_BOX_NAME_RE = re.compile(r"\A[a-z][a-z0-9-]*\Z")
# The workflow whose projects show no activity boxes (maintainer, 2026-11-15).
ACTIVITY_SKIP_WORKFLOWS = ("open-knowledge",)


def _read_project_bounded(parts: "list[str]", cap: int) -> "tuple[str, bytes | None]":
    """Read `<root>/<parts...>` without following a link at any step:
    ("ok", bytes) | ("absent", None) | ("bad", None). A regular file only,
    opened non-blocking, at most `cap` bytes ("bad" when larger)."""
    fds: list[int] = []
    try:
        fd = os.open(PROJECTS_ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        fds.append(fd)
        for comp in parts[:-1]:
            fd = os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                         | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
            fds.append(fd)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                     | os.O_CLOEXEC, dir_fd=fd)
        fds.append(fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "bad", None
        data = os.read(fd, cap + 1)
        return ("bad", None) if len(data) > cap else ("ok", data)
    except FileNotFoundError:
        return "absent", None
    except OSError:
        return "bad", None
    finally:
        for f in reversed(fds):
            try:
                os.close(f)
            except OSError:
                pass


def _parse_bounded_json(data: bytes) -> object:
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        return None


def _activity_count(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _read_activity_summary(parts: "list[str]") -> "tuple[str, dict | None]":
    """One container's summary: ("ok", {...}) | ("absent", None) | ("bad", None)."""
    how, data = _read_project_bounded(parts, ACTIVITY_SUMMARY_MAX_BYTES)
    if how != "ok":
        return how, None
    d = _parse_bounded_json(data)
    keys = ("working", "waiting", "subagents", "handbacks")
    if (not isinstance(d, dict) or d.get("v") != ACTIVITY_SUMMARY_VERSION
            or not isinstance(d.get("run"), str)
            or len(d["run"]) > ACTIVITY_RUN_MAX_CHARS
            or not all(_activity_count(d.get(k)) for k in keys)):
        return "bad", None
    return "ok", {"run": d["run"], **{k: d[k] for k in keys}}


def _project_activity(name: str) -> dict:
    """{containers: [{who, run, working, waiting, subagents, handbacks}],
    errors: [{who, what}]} for one project; {skip: true} for a project that
    shows no activity; {error: "not_found"} for a bad or missing project."""
    if not PROJECT_NAME_RE.match(name):
        return {"error": "not_found"}
    ws = [name, "workspace"]
    how, raw = _read_project_bounded([*ws, ".orchestrator", "project.json"],
                                     ACTIVITY_ORCH_MAX_BYTES)
    if how == "ok":
        marker = _parse_bounded_json(raw)
        if (isinstance(marker, dict)
                and marker.get("workflow") in ACTIVITY_SKIP_WORKFLOWS):
            return {"skip": True}
    containers: list[dict] = []
    errors: list[dict] = []
    how, summ = _read_activity_summary([*ws, ".rs", "activity.json"])
    if how == "ok":
        containers.append({"who": "agent", **summ})
    elif how == "bad":
        errors.append({"who": "agent", "what": "activity"})
    how, raw = _read_project_bounded([*ws, ".orchestrator", "extensions.json"],
                                     ACTIVITY_ORCH_MAX_BYTES)
    boxes: list[str] = []
    if how == "ok":
        reg = _parse_bounded_json(raw)
        if not isinstance(reg, dict) or len(reg) > ACTIVITY_MAX_BOXES:
            errors.append({"who": "", "what": "boxes"})
        else:
            boxes = sorted(n for n, e in reg.items()
                           if isinstance(e, dict) and isinstance(n, str)
                           and ACTIVITY_BOX_NAME_RE.match(n))
    elif how == "bad":
        errors.append({"who": "", "what": "boxes"})
    for b in boxes:
        how, summ = _read_activity_summary([*ws, "boxes", b, ".rs", "activity.json"])
        if how == "ok":
            containers.append({"who": b, **summ})
        elif how == "bad":
            errors.append({"who": b, "what": "activity"})
    return {"containers": containers, "errors": errors}


async def broker_activity_handler(request: web.Request) -> web.Response:
    """GET /broker/activity?names=a,b — the sidebar's activity boxes, batched
    for the shown projects (#560). Gated on the management session (every
    project can reach this server); a 401 shows no boxes and starts no login.
    Local reads only, every one bounded (above)."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    raw = request.query.get("names", "")
    names = list(dict.fromkeys(n.strip() for n in raw.split(",") if n.strip()))
    return web.json_response({"ok": True,
                              "result": {n: _project_activity(n) for n in names}})


# ---- /broker/usage — Host → Usage ------------------------------------------
# The tokens and dollars of each project's agents. They are added up inside each
# container (rs-usage.py, when an agent's turn or session ends); this only
# reads the files: the project's own, one per box folder (a kept folder of a
# removed box included) and the sums of the boxes removed with their folder.
# Every byte is written by a project's agents, so each file is read like the
# activity summaries above and checked field by field; a file that fails is
# left out whole and the project is marked `unreadable`.
#
# A model takes about 4 KB in a file (30 days of sums), so 1 MiB holds some 250
# models; a larger file is not one RS wrote.
USAGE_MAX_BYTES = 1024 * 1024
# What is read for one project in all: 200 boxes of five models each come to
# 4 MiB. It bounds the memory and the reply a hostile project can cost.
USAGE_PROJECT_MAX_BYTES = 4 * 1024 * 1024
# The entries looked at in `boxes/`. A project runs at most twelve boxes at a
# time (ACTIVITY_MAX_BOXES); kept folders of removed ones add up, and 256 is
# twenty full sets of them.
USAGE_MAX_BOX_FOLDERS = 256
USAGE_VERSION = 1                      # rs-usage.py SUMMARY_VERSION
USAGE_AGENTS = ("claude", "pi")
USAGE_COUNTS = ("input", "output", "cache_write", "cache_read", "unpriced")
USAGE_MAX_NUMBER = 2 ** 53             # rs-usage.py MAX_COUNT: exact in the browser
USAGE_DAYS = 30                        # the page's window, today included
USAGE_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _usage_day(v: object) -> str:
    if not isinstance(v, str) or not USAGE_DAY_RE.fullmatch(v):
        raise ValueError("not a day")
    datetime.strptime(v, "%Y-%m-%d")
    return v


def _usage_add(to: dict, c: object) -> None:
    """Add one set of sums from a file to `to`, every number checked first (a
    NaN fails the range test)."""
    if not isinstance(c, dict):
        raise ValueError("not sums")
    for k in (*USAGE_COUNTS, "usd"):
        v = c.get(k)
        if not (type(v) is int or (k == "usd" and type(v) is float)) \
                or not 0 <= v <= USAGE_MAX_NUMBER:
            raise ValueError("not a sum")
        to[k] += v


def _usage_zero() -> dict:
    return {**dict.fromkeys(USAGE_COUNTS, 0), "usd": 0.0}


def _parse_usage(data: bytes, first: str, last: str) -> dict:
    """One file: {"since": day | None, "agents": {agent: {model: {"total":
    sums, "recent": the sums of the days first..last}}}}. ValueError when any
    field is not what rs-usage.py writes."""
    d = _parse_bounded_json(data)
    if not isinstance(d, dict) or type(d.get("version")) is not int \
            or d["version"] != USAGE_VERSION or not isinstance(d.get("agents"), dict):
        raise ValueError("not a usage file")
    since = d.get("since")
    out: dict = {"since": None if since is None else _usage_day(since), "agents": {}}
    for agent in USAGE_AGENTS:
        models = d["agents"].get(agent, {})
        if not isinstance(models, dict):
            raise ValueError("not models")
        out["agents"][agent] = {}
        for model, m in models.items():
            if not model or not model.isprintable() or not isinstance(m, dict) \
                    or not isinstance(m.get("days"), dict):
                raise ValueError("not a model")
            sums = {"total": _usage_zero(), "recent": _usage_zero()}
            _usage_add(sums["total"], m.get("total"))
            for day, c in m["days"].items():
                _usage_add(sums["recent"] if first <= _usage_day(day) <= last
                           else _usage_zero(), c)
            out["agents"][agent][model] = sums
    return out


def _usage_box_folders(name: str) -> "tuple[list[str], bool]":
    """The names in `<project>/workspace/boxes/` that can be a box's, no link
    followed at any step, and whether all of it could be listed. A link named
    like a box is returned: reading through it then fails."""
    fds: list[int] = []
    names: list[str] = []
    try:
        fds.append(os.open(PROJECTS_ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        for comp in (name, "workspace", "boxes"):
            fds.append(os.open(comp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                               | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fds[-1]))
        with os.scandir(fds[-1]) as entries:     # the agent's folder: any number of entries
            for i, e in enumerate(entries):
                if i == USAGE_MAX_BOX_FOLDERS:
                    return sorted(names), False
                if ACTIVITY_BOX_NAME_RE.match(e.name) and not e.is_file(follow_symlinks=False):
                    names.append(e.name)
        return sorted(names), True
    except FileNotFoundError:
        return [], True
    except OSError:
        return sorted(names), False
    finally:
        for fd in reversed(fds):
            os.close(fd)


def _project_usage(name: str, first: str, last: str) -> dict:
    """One project's row: {name, since, unreadable, agents} (_parse_usage)."""
    boxes, complete = _usage_box_folders(name)
    row: dict = {"name": name, "since": None, "unreadable": not complete,
                 "agents": {a: {} for a in USAGE_AGENTS}}
    left = USAGE_PROJECT_MAX_BYTES
    for parts in ([".rs", "usage.json"], [".rs", "usage-removed.json"],
                  *(["boxes", b, ".rs", "usage.json"] for b in boxes)):
        how, data = _read_project_bounded([name, "workspace", *parts],
                                          min(USAGE_MAX_BYTES, left))
        if how == "absent":
            continue
        try:
            if how != "ok":
                raise ValueError("not readable")
            left -= len(data)
            got = _parse_usage(data, first, last)
        except ValueError:
            row["unreadable"] = True
            continue
        row["since"] = min(filter(None, (row["since"], got["since"])), default=None)
        for agent, models in got["agents"].items():
            for model, sums in models.items():
                to = row["agents"][agent].setdefault(
                    model, {"total": _usage_zero(), "recent": _usage_zero()})
                for span, c in sums.items():
                    for k, v in c.items():
                        to[span][k] += v
    return row


def _projects_usage() -> "list[dict]":
    """Every project with a workspace folder, stopped ones included. OSError
    when the projects folder itself cannot be listed."""
    today = datetime.now(timezone.utc).date()
    first = (today - timedelta(days=USAGE_DAYS - 1)).isoformat()
    names = sorted(
        d.name for d in PROJECTS_ROOT.iterdir()
        if PROJECT_NAME_RE.match(d.name) and not d.is_symlink()
        and os.path.isdir(d / "workspace"))   # never raises: one folder fails alone
    return [_project_usage(n, first, today.isoformat()) for n in names]


async def broker_usage_handler(request: web.Request) -> web.Response:
    """GET /broker/usage — Host → Usage: what each project's agents used. Gated
    on the management session like the activity read. It opens every project's
    folder, so the page asks only when its tab opens and on Refresh, never on a
    timer, and the work runs in a thread, off the loop every terminal shares."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        projects = await asyncio.to_thread(_projects_usage)
    except OSError:
        return web.json_response(
            {"ok": False, "error": {"kind": "io_error",
                                    "message": "the projects folder could not be read"}},
            status=500)
    return web.json_response({"ok": True, "result": {"projects": projects}})


async def broker_host_stats_handler(request: web.Request) -> web.Response:
    """GET /broker/host-stats — the rail's CPU/RAM bars. Gated on the
    management session like the op-log reads (no broker round-trip: the
    numbers are read here, not relayed). It lives under /broker/ because that
    is the session cookie's Path; the gate matters because every project can
    reach this server over its network. Two small /proc reads, inline — it
    opens no project tree, so it is safe on the rail's timer."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    try:
        stats = _read_host_stats()
    except (OSError, ValueError, KeyError, IndexError):
        return web.json_response(
            {"ok": False, "error": {"kind": "unavailable"}}, status=503)
    # The broker's code-drift flag rides along: read from the last relayed
    # reply, never a broker round trip of its own.
    return web.json_response({"ok": True, "result": stats,
                              "broker_stale": _BROKER_CODE["stale"]})


async def broker_op_log_handler(request: web.Request) -> web.Response:
    """GET /broker/op/{op_id}/log?from=<n> — the view-log byte-slice since `n`
    plus the new EOF. Reads the RO-mounted view file directly (out-of-band from
    the one-shot socket), gated by the management session cookie — no broker
    token round-trip, like /broker/projects. The SameSite=Strict cookie is the
    CSRF defense for this read; origin-check belongs on the firing POST, not
    here. A not-yet-created file is "0 bytes, not started" (the op is queued at
    the serial daemon) — never a 404."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    op_id = request.match_info.get("op_id", "")
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    try:
        frm = max(0, int(request.query.get("from", "0")))
    except ValueError:
        frm = 0
    path = Path(RS_BROKER_OPLOG_DIR) / f"{op_id}.view.log"
    if not path.exists():
        # Op not started yet (queued behind another op on the serial broker), or
        # never existed. Either way: no bytes, not an error — the browser shows
        # "doing" and keeps polling from 0.
        return web.json_response(
            {"ok": True, "from": frm, "next": 0, "data": "", "started": False})
    try:
        with open(path, "rb") as f:
            f.seek(frm)
            chunk = f.read()
            nxt = f.tell()
    except OSError as e:
        return web.json_response(
            {"ok": False, "error": {"kind": "io_error", "message": str(e)}},
            status=500)
    # View log is JSONL flushed per whole milestone line, so every EOF is a line
    # boundary → slicing at a prior `next` never splits a record.
    return web.json_response({
        "ok": True, "from": frm, "next": nxt,
        "data": chunk.decode("utf-8", "replace"), "started": True})


async def broker_op_status_handler(request: web.Request) -> web.Response:
    """GET /broker/op/{op_id} — {state: running|ok|failed, result?}. The
    in-process handle for an op this webui started; the browser calls it once
    the log shows a terminal milestone, to render the structured verb result.
    Unknown op_id (e.g. after a webui restart that dropped OP_RUNS) → state
    'unknown'; the browser falls back to the log's terminal milestone."""
    if _broker_session(request) is None:
        return web.json_response(
            {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
    op_id = request.match_info.get("op_id", "")
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    entry = OP_RUNS.get(op_id)
    if entry is None:
        return web.json_response({"ok": True, "state": "unknown", "result": None})
    return web.json_response(
        {"ok": True, "state": entry["state"], "result": entry["result"]})


async def broker_op_full_log_handler(request: web.Request) -> web.Response:
    """GET /broker/op/{op_id}/fulllog?from=<n> — the AUTHENTICATED stream of a
    build op's RAW log. Unlike /log (which reads the RO-mounted view-log file
    directly), the full log is HOST-ONLY and never mounted — so this RELAYS
    through the broker's token-gated op_full_tail, keeping the raw firehose (host
    paths, every build step) off any mount a compromised webui could read without
    a session. Returns {data, next, exists}; a not-yet-created log → exists:false."""
    op_id = request.match_info.get("op_id", "")
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    try:
        frm = max(0, int(request.query.get("from", "0")))
    except ValueError:
        frm = 0
    status, body = await _relay(request, "op_full_tail",
                                {"op_id": op_id, "from": frm})
    if status != 200 or not body.get("ok"):
        return web.json_response(body, status=status)
    r = body.get("result", {})
    return web.json_response({
        "ok": True, "from": r.get("from", frm), "next": r.get("next", frm),
        "data": r.get("data", ""), "exists": bool(r.get("exists", False))})


async def broker_op_alive_handler(request: web.Request) -> web.Response:
    """GET /broker/op/{op_id}/alive — {alive} for a build op (relays build_alive).
    The build tail is terminal-first (no OP_RUNS entry, GET /broker/op/<id> is
    'unknown' for a build), so it has no liveness signal on its own; this lets it
    escape a wedged modal when a child is hard-killed without writing a terminal."""
    op_id = request.match_info.get("op_id", "")
    if not _OP_ID_RE.match(op_id):
        return web.json_response(
            {"ok": False, "error": {"kind": "bad_request"}}, status=400)
    status, body = await _relay(request, "build_alive", {"op_id": op_id})
    if status != 200 or not body.get("ok"):
        return web.json_response(body, status=status)
    return web.json_response(
        {"ok": True, "alive": bool(body.get("result", {}).get("alive", False))})


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    """SSH-kind service WS handler. Path: /ws/<project>/<service>.

    The browser supplies host/port/credentials in the first JSON frame
    (vault-decrypted); the registry supplies the post-login command and the
    default port if the browser didn't set one. Project name is taken from
    the URL but isn't used for routing here — the browser already has the
    SSH endpoint in its vault."""
    if not origin_ok(request):
        return web.Response(status=403, text="Origin rejected")

    service_id = request.match_info.get("service", "")
    # resolve() (not get()) so per-project box terminal tabs (`box-term-<name>`,
    # not in the static registry) resolve to a synthesized spec. The
    # synthesizer validates the name before building the docker-exec command,
    # so a malformed id returns None → 404 rather than executing.
    svc = services.resolve(service_id)
    if svc is None or svc.get("kind") != "ssh":
        return web.Response(status=404, text=f"unknown ssh service {service_id!r}")

    ws = web.WebSocketResponse(heartbeat=TERMINAL_WS_HEARTBEAT_SECONDS)
    await ws.prepare(request)

    try:
        first = await asyncio.wait_for(ws.receive(),
                                       timeout=TERMINAL_CONNECT_WAIT_SECONDS)
    except asyncio.TimeoutError:
        await ws.close()
        return ws

    if first.type != WSMsgType.TEXT:
        await ws.send_json({"type": "error", "msg": "expected JSON connect message"})
        await ws.close()
        return ws

    try:
        connect = json.loads(first.data)
    except json.JSONDecodeError:
        await ws.send_json({"type": "error", "msg": "invalid JSON"})
        await ws.close()
        return ws

    if connect.get("type") != "connect":
        await ws.send_json({"type": "error", "msg": "first message must be type=connect"})
        await ws.close()
        return ws

    host = connect.get("host")
    port = int(connect.get("port", svc.get("default_port", 22)))
    username = connect.get("username") or "research"
    password = connect.get("password")
    rows = int(connect.get("rows", 24))
    cols = int(connect.get("cols", 80))

    if not host or not password:
        await ws.send_json({"type": "error", "msg": "host and password required"})
        await ws.close()
        return ws

    await _ssh_bridge(ws, host=host, port=port, username=username,
                      password=password, command=svc["command"],
                      image_command=services.save_image_command(service_id),
                      rows=rows, cols=cols)
    return ws


async def _ssh_bridge(ws: web.WebSocketResponse, *, host: str, port: int,
                      username: str, password: str, command: str,
                      image_command: str, rows: int, cols: int) -> None:
    """Run one terminal over an already-open browser websocket: SSH to
    host:port with the password, accepting the host key the server shows,
    then run `command` in a pty of rows x cols and pump bytes both ways until
    either side ends. The browser is told the outcome first, as one JSON
    message: `connected`, `auth_failed`, or `error` (with `msg`). After
    `connected`, binary frames carry the terminal both ways and a text
    `{"type":"resize",rows,cols}` from the browser resizes it. A pasted image
    comes as text messages too:
    `{"type":"image_start",mime}`, its bytes in order as `{"type":
    "image_data",data:<base64>}`, then `{"type":"image_end"}`. It is saved by
    `image_command` (services.save_image_command) on the same SSH connection,
    beside the terminal, and answered once, with `{"type":"image_saved",path}`
    or `{"type":"image_failed",msg}`. The socket is closed on return."""
    try:
        conn = await asyncssh.connect(
            host=host, port=port,
            username=username, password=password,
            known_hosts=None,   # any host key is accepted
            client_keys=None,
            connect_timeout=10,
        )
    except asyncssh.PermissionDenied:
        await ws.send_json({"type": "auth_failed"})
        await ws.close()
        return
    except Exception as e:
        log.warning(f"SSH connect to {host}:{port} failed: {e}")
        await ws.send_json({"type": "error", "msg": f"connect failed: {e}"})
        await ws.close()
        return

    await ws.send_json({"type": "connected"})

    try:
        async with conn:
            proc = await conn.create_process(
                term_type="xterm-256color",
                term_size=(cols, rows),
                command=command,
                encoding=None,
            )
            # One message at a time to the browser: the socket compresses, and
            # a large message is compressed outside the event loop, so a
            # second sender in between would garble both.
            sending = asyncio.Lock()

            async def send_json(reply: dict) -> None:
                async with sending:
                    with contextlib.suppress(ConnectionResetError):
                        await ws.send_json(reply)

            async def save_image(mime, messages: asyncio.Queue) -> None:
                ext = (services.PASTED_IMAGE_EXTENSIONS.get(mime)
                       if isinstance(mime, str) else None)
                if ext is None:
                    await send_json({"type": "image_failed", "msg":
                                     "Only PNG, JPEG, GIF and WebP images can be pasted."})
                    return
                path = PASTED_IMAGE_PATH.format(
                    secrets.token_hex(PASTED_IMAGE_NAME_BYTES), ext)
                try:
                    async with await conn.create_process(
                            f"{image_command} {path}", encoding=None) as saver:
                        try:
                            while (m := await messages.get())["type"] == "image_data":
                                saver.stdin.write(
                                    base64.b64decode(m.get("data"), validate=True))
                                await saver.stdin.drain()
                            saver.stdin.write_eof()
                        except OSError:
                            pass    # it ended early; its exit status says why
                        done = await saver.wait()
                except (OSError, asyncssh.Error, TypeError, ValueError) as e:
                    log.warning(f"saving a pasted image failed: {e}")
                    await send_json({"type": "image_failed",
                                     "msg": PASTED_IMAGE_FAILURES[-1][1]})
                    return
                if done.exit_status == 0:
                    await send_json({"type": "image_saved", "path": path})
                    return
                stderr = bytes(done.stderr or b"").decode(errors="replace")
                log.warning(f"saving a pasted image failed: exit "
                            f"{done.exit_status}: {stderr.strip()}")
                await send_json({"type": "image_failed", "msg": next(
                    msg for sign, msg in PASTED_IMAGE_FAILURES if sign in stderr)})

            image_tasks: set[asyncio.Task] = set()
            # The image being received: its saver's task and the queue that
            # feeds it. Its messages are only queued here, so a key typed
            # behind them never waits for the file. One out of order is
            # ignored, except that a new image replaces an unfinished one.
            receiving: tuple[asyncio.Task, asyncio.Queue] | None = None

            def image_message(ctrl: dict) -> None:
                nonlocal receiving
                if ctrl["type"] == "image_start":
                    if receiving:
                        receiving[0].cancel()
                    messages: asyncio.Queue = asyncio.Queue()
                    task = asyncio.create_task(
                        save_image(ctrl.get("mime"), messages))
                    image_tasks.add(task)
                    task.add_done_callback(image_tasks.discard)
                    receiving = (task, messages)
                elif receiving:
                    if not receiving[0].done():     # else it already answered
                        receiving[1].put_nowait(ctrl)
                    if ctrl["type"] == "image_end":
                        receiving = None

            async def from_browser():
                async for msg in ws:
                    if msg.type == WSMsgType.BINARY:
                        proc.stdin.write(msg.data)
                    elif msg.type == WSMsgType.TEXT:
                        try:
                            ctrl = json.loads(msg.data)
                        except json.JSONDecodeError:
                            continue
                        if ctrl.get("type") == "resize":
                            proc.change_terminal_size(
                                width=int(ctrl.get("cols", cols)),
                                height=int(ctrl.get("rows", rows)),
                            )
                        elif ctrl.get("type") in ("image_start", "image_data",
                                                  "image_end"):
                            image_message(ctrl)

            async def to_browser():
                while True:
                    chunk = await proc.stdout.read(65536)
                    if not chunk:
                        break
                    if isinstance(chunk, str):
                        chunk = chunk.encode()
                    async with sending:
                        await ws.send_bytes(chunk)

            done, pending = await asyncio.wait(
                [asyncio.create_task(from_browser()),
                 asyncio.create_task(to_browser())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending | image_tasks:
                t.cancel()
            try:
                proc.terminate()
            except OSError:
                pass
    finally:
        if not ws.closed:
            await ws.close()


async def tcp_probe(host: str, port: int,
                    timeout: float = TCP_PROBE_TIMEOUT_SECONDS) -> bool:
    """Single TCP-connect probe: True iff the kernel completed handshake."""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return True
    except (OSError, asyncio.TimeoutError):
        return False


async def probe_handler(request: web.Request) -> web.Response:
    """TCP-connect probe used to color tabs as up/down."""
    host = request.query.get("host", "")
    try:
        port = int(request.query.get("port", "0"))
    except ValueError:
        return web.json_response({"up": False, "error": "invalid port"})
    if not host or port < 1 or port > 65535:
        return web.json_response({"up": False, "error": "host/port required"})
    return web.json_response({"up": await tcp_probe(host, port)})


async def services_handler(request: web.Request) -> web.Response:
    """Static service registry. SPA intersects this with the per-project
    enabled-set to build the tab strip."""
    return web.json_response(services.SERVICES)


def _request_host(request: web.Request) -> str:
    """The hostname the browser used (Host header sans port), bracketed for
    IPv6 literals so it can be re-embedded in a URL. Echoing the request's own
    host back is what makes origin_url correct on every deployment (localhost /
    LAN IP / Tailscale FQDN) with no hostname config — the browser reached us
    at a name it can resolve and whose cert it accepted.

    Parse request.host (the raw Host header) by hand — do NOT use
    request.url.host: building request.url raises ValueError under yarl's
    strict host validation when the Host header carries an explicit port
    (aiohttp 3.9.5 + newer transitive yarl; every request has one whenever
    WEBUI_PORT isn't the scheme default), 500ing the handler."""
    host = request.host or "localhost"
    if host.startswith("["):
        # IPv6 literal is always bracketed in a Host header: [::1] / [::1]:7778
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0] if ":" in host else host


def _origin_url(request: web.Request, project: str, service_id: str,
                allocate: bool = True) -> str | None:
    """Absolute per-container origin for an http service, or None on pool
    exhaustion. Only ever called for kind=http admissions — allocating for an
    ssh-kind tab would burn a pool port on a surface that never uses it.
    `allocate=False` only looks up an address already held (the Ports
    section's listing must never allocate)."""
    port = (_origin_port_for(project, service_id) if allocate
            else _origin_port_lookup(project, service_id))
    if port is None:
        return None
    return f"https://{_request_host(request)}:{port}/"


async def project_services_handler(request: web.Request) -> web.Response:
    """Per-project enabled-set. always_on services are always included;
    INFERRED kind=http services (editors, boxes) are included iff their default
    port is currently listening on `rs-project-<proj>`. Probe-driven rather than
    label-driven: this avoids granting the webui a docker socket while preserving
    the property that disabled services don't surface a tab. A crashed
    (enabled-but-not-listening) inferred service also drops off, which is the
    correct UX for a surface the operator never asked for by port — a tab that
    502s on click is worse than no tab.

    EXCEPTION — operator-registered exported ports are NOT probe-gated: a
    registered port is an explicit "wire this port" instruction, so it is shown
    unconditionally (a not-yet-serving port renders a tab whose iframe surfaces the
    connection error on click). That is the deliberate opposite of the inferred-
    service rule above, because the operator asked for it by hand.

    One tab is synthesized per box (kind="sandbox" in the project's
    per-project extensions.json), read directly off the existing
    `/projects:ro` bind-mount — same data plane that powers the rail's
    workflow badge; no cache, no SSH, no docker socket. Box lifecycle
    changes (add / remove a box) reflect on the next page load. RO mount
    surface is wider than this filter (covers `.creds/` etc.), so adding
    new file reads here doesn't expand the webui's trust posture."""
    project = request.match_info.get("project", "")
    return web.json_response(await _assemble_services(
        request, project, _read_exported_ports(project)))


async def _assemble_services(request: web.Request, project: str,
                             registry: list[dict], allocate: bool = True) -> dict:
    """The tab set of `project` — the body of GET /services/<project>, shared
    with the session-gated GET /broker/project/<name>/services (which adds the
    detected tabs). `registry` is the project's exported-ports list, read ONCE
    by the caller. `allocate=False` resolves every address without allocating."""
    upstream = f"{PROJECT_CONTAINER_PREFIX}{project}"
    # The project's record, read once here for the Research tab below and the
    # notes' history tab further down ({} when it cannot be read).
    marker = _read_project_marker(project)

    # Probe every kind=http service in parallel up-front, then iterate
    # SERVICES once in insertion order to assemble the response. The
    # insertion order is the SPA's tab order — Editor (code-server) must
    # land before the project's terminal, and the prior "always_on first, http after
    # probes" pass inverted that. The Research tab (`research`) is probed,
    # and so listed, only for a project whose record says `tracking: true`
    # (a lab project): anything else listening on its port in another
    # project gives no tab, and every other project pays no extra probe.
    probe_jobs: list[tuple[str, dict]] = [
        (sid, svc) for sid, svc in services.SERVICES.items()
        if svc.get("kind") == "http" and not svc.get("always_on")
        and (sid != "research" or marker.get("tracking") is True)
    ]
    probe_up: dict[str, bool] = {}
    if probe_jobs:
        results = await asyncio.gather(*[
            tcp_probe(upstream, int(svc.get("default_port", 0)))
            for _, svc in probe_jobs
        ])
        probe_up = {sid: up for (sid, _), up in zip(probe_jobs, results)}

    # Read off the project marker; the substrate stays hidden from the user.
    is_docker = _read_project_substrate(project) == "docker"

    out: dict[str, dict] = {}
    for sid, svc in services.SERVICES.items():
        # Every project shows the terminal tab.
        # The Editor (code-server) tab is port-probed below; sandbox-dind
        # defaults the editor OFF (lean), so its probe fails and the Editor tab
        # auto-omits unless --enable code-server.
        if sid == "supervisor":
            # Box harness is a standing dind utility (STAGE_DIND_UNIFY): ANY non-docker
            # project can spawn rs-sandbox boxes, so stamp box_harness so the SPA
            # shows the box "+" control. Copy the spec — never mutate the shared
            # SERVICES dict.
            out[sid] = {**svc, "box_harness": not is_docker}
            continue
        if svc.get("always_on"):
            out[sid] = svc
        elif svc.get("kind") == "http":
            if probe_up.get(sid):
                # Copied spec (never mutate the shared SERVICES dict) with the
                # per-container browser origin the iframe should load. Only
                # http-kind admissions allocate — see _origin_url.
                url = _origin_url(request, project, sid, allocate)
                out[sid] = {**svc, **({"origin_url": url} if url else {})}

    # Synthesized per-box tabs: boxes (kind="sandbox", STAGE_SANDBOX_PROJECT.md)
    # ride the rs-box-<name> container/tab conventions. Same data-plane
    # discipline — read off the /projects:ro bind-mount, no SSH/docker socket,
    # lifecycle reflects on next page load. A box that opted into the editor ALSO
    # gets an http editor tab — its code-server stub is published onto the
    # project container's netns at editor_port, so it's probed like any http tab (a stopped
    # box → port unbound → probe fails → no dead-iframe tab).
    sandbox_map = _read_project_extensions(project)
    box_editor_jobs = [
        (name, int(e["editor_port"]))
        for name, e in sorted(sandbox_map.items())
        if e.get("kind") == "sandbox" and e.get("editor") and e.get("editor_port")
    ]
    box_editor_up: dict[str, bool] = {}
    if box_editor_jobs:
        results = await asyncio.gather(*[
            tcp_probe(upstream, port) for _, port in box_editor_jobs])
        box_editor_up = {name: up for (name, _), up in zip(box_editor_jobs, results)}

    for name, entry in sorted(sandbox_map.items()):
        if entry.get("kind") != "sandbox":
            continue
        spec = services.box_term_service(name)
        if spec is not None:
            # Stamp box_kind so the SPA shows the per-tab box "✕" (terminal tab only).
            out[f"{services.BOX_TERM_ID_PREFIX}{name}"] = {**spec, "box_kind": "sandbox"}
        if box_editor_up.get(name):
            espec = services.box_editor_service(name, int(entry["editor_port"]))
            if espec is not None:
                esid = f"{services.BOX_EDITOR_ID_PREFIX}{name}"
                url = _origin_url(request, project, esid, allocate)
                out[esid] = {**espec, **({"origin_url": url} if url else {})}

    # One tab per dev CONSUMER that got a fork at spawn — the dev-workflow
    # project's own agent, and each dev box — linking to that fork's home page on
    # the shared gitea. Both sources are already on the RO mount: the project's
    # dev-gitea.json rows (agent_user = its OWN fork owner) and each dev box's
    # extensions.json entry (gitea_user + repo). Lifecycle is free — remove the
    # box or detach the repo and the row is gone, so the tab is gone next load.
    #
    # Id = git-<consumer>:<repo>, and both separators are load-bearing. The `.` in
    # a box's consumer (<project>.<box>) is legal in gitea usernames but ILLEGAL
    # in project and box names, so a box named after its project cannot collide
    # with the project's own tab. The `:` is illegal in project, box AND gitea
    # repo names, so a project working two repos (rows are repo-level while
    # agent_user is ONE identity across them) gets two distinct ids instead of one
    # silently overwriting the other. Nothing parses the id back — it is a dict
    # key and a quoted `data-service` attribute.
    fork_tabs: list[tuple[str, str, str, str]] = []   # (consumer, label, user, repo)
    # The repos of those consumers that get a Fetch tab too: every one but a
    # local project's own (its record says `local`), which has no mirror and
    # nothing to fetch. Its dev boxes work mirrors, so theirs stay.
    fetch_repos: list[str] = []
    is_local = marker.get("local") is True
    dev_rows = _read_dev_gitea(project)
    for row in dev_rows:
        # Single repo (the normal case) keeps the plain label; a multi-repo
        # project disambiguates rather than dropping a fork.
        label = (f"{project} (GIT)" if len(dev_rows) == 1
                 else f"{project} (GIT: {row['repo']})")
        fork_tabs.append((project, label, row["agent_user"], row["repo"]))
        if not is_local:
            fetch_repos.append(row["repo"])
    for name, entry in sorted(sandbox_map.items()):
        if (entry.get("kind") == "sandbox" and entry.get("dev")
                and entry.get("gitea_user") and entry.get("repo")):
            # A dev box is repo-specific by construction — always exactly one.
            fork_tabs.append((f"{project}.{name}", f"{name} (GIT)",
                              entry["gitea_user"], entry["repo"]))
            fetch_repos.append(entry["repo"])
    # Gitea-history boxes: their notes repo, in their OWN list — never the
    # fork list above, every entry of which also gets a Fetch tab (a notes
    # repo must not). The path is the organisation's repo, not the account's.
    history_tabs: list[tuple[str, str, str]] = []     # (consumer, label, repo)
    for name, entry in sorted(sandbox_map.items()):
        hist = entry.get("history")
        if (entry.get("kind") == "sandbox" and not entry.get("dev")
                and isinstance(hist, dict) and isinstance(hist.get("repo"), str)):
            history_tabs.append((f"{project}.{name}", f"{name} (GIT)",
                                 hist["repo"]))
    # A docker project keeping its own notes' history: the marker's flag is the
    # ONLY thing read (`is True`); the repo name is derived from the project
    # name this request already authenticated, never read from a file the
    # container can write — a tampered name could otherwise point the tab at
    # another project's notes under the operator's Gitea session.
    if marker.get("history") is True:
        history_tabs.append((project, f"{project} (GIT)", project))
    # Probe only when there is something to gate (the sibling blocks guard the
    # same way): gitea unreachable ⇒ no fork tabs at all, never a tab that 502s.
    if fork_tabs and await tcp_probe(GITEA_UPSTREAM_HOST, GITEA_UPSTREAM_PORT):
        for consumer, label, user, repo in fork_tabs:
            spec = services.dev_fork_service(label, user, repo)
            if spec is not None:
                # Skip-on-None matters: the charset guard is what keeps a `/` or
                # `:` out of a value baked into BOTH the iframe path and the id.
                out[f"{services.DEV_FORK_ID_PREFIX}{consumer}:{repo}"] = spec
        # One Fetch tab per DISTINCT repo in fetch_repos —
        # repo-keyed BY DESIGN: the pane is repo-scoped (active-fork steered),
        # so a project whose agent AND dev box work the same repo gets ONE tab,
        # not two identical ones. Same probe gating as the fork tabs above.
        for repo in dict.fromkeys(fetch_repos):
            spec = services.dev_fetch_service(f"{repo} (FETCH)", repo)
            if spec is not None:
                out[f"{services.DEV_FETCH_ID_PREFIX}{repo}"] = spec

    if history_tabs and await tcp_probe(GITEA_UPSTREAM_HOST, GITEA_UPSTREAM_PORT):
        for consumer, label, repo in history_tabs:
            spec = services.dev_fork_service(label, services.HISTORY_ORG, repo)
            if spec is not None:
                out[f"{services.DEV_FORK_ID_PREFIX}{consumer}:{repo}"] = spec

    # The shared Aldine tab: when the host's tab record says Aldine is on and
    # this project has a consumer wired to it, and Aldine answers (the Gitea
    # tabs' probe gate: Aldine unreachable ⇒ no tab, never one that 502s).
    # The record read comes first, so a project not wired pays no probe.
    if (_aldine_tab_listed(project)
            and await tcp_probe(ALDINE_UPSTREAM_HOST, ALDINE_UPSTREAM_PORT)):
        out[services.ALDINE_TAB_ID] = services.aldine_service()

    # The PROJECT-WIDE Fetch tab: shown whenever THIS project carries an opt-in
    # rs-fetch surface, INDEPENDENT of the dev-consumer tabs above (a project can
    # legitimately have both; their ids cannot collide — see PROJECT_FETCH_ID).
    # Deliberately outside the tcp_probe block and NOT probe-gated: enabling
    # rs-fetch is an explicit operator instruction, so this follows the
    # exported-port rule below, not the inferred-service rule. A stopped gitea or
    # an unenabled dev lane renders as the pane's OWN empty state (which links to
    # Services) rather than a tab that silently vanishes.
    if _project_has_fetch(project):
        out[services.PROJECT_FETCH_ID] = services.project_fetch_service("Fetch")

    # Operator-registered exported ports (STAGE_EXPORTED_PORTS): one http tab per
    # registered port, NOT probe-gated (PI directive). Registering a port is an
    # explicit "wire this port to the webui" instruction — so honor it and show the
    # tab unconditionally; if nothing is listening yet, the iframe surfaces that on
    # click, which the operator can act on. (The editor/box surfaces stay probe-gated
    # because the OPERATOR never asked for them by port — they're inferred; an
    # exported port is asked for by hand.) The SSRF posture is unchanged: the origin
    # proxy still re-derives + membership-checks the upstream per request in
    # _resolve_origin_upstream_port, so a port that isn't registered never proxies.
    for e in registry:
        if e.get("passthrough"):
            # Claims get a pass- LAUNCHER tab below, NEVER a page tab or an
            # origin slot — a wide span could exhaust the origin pool on its
            # own.
            continue
        spec = services.exported_port_service(
            int(e["port"]), e["label"], follow_address=e.get("web") is True)
        if spec is not None:
            psid = f"{services.EXPORTED_PORT_ID_PREFIX}{int(e['port'])}"
            url = _origin_url(request, project, psid, allocate)
            out[psid] = {**spec, **({"origin_url": url} if url else {})}

    # Pass-through claims (STAGE_PASSTHROUGH_PORTS): one launcher tab per
    # claim, keyed on its host_port — no origin allocation, no session mint;
    # the SPA opens https://<this host>:<host_port> in a NEW browser tab.
    for e in registry:
        if not e.get("passthrough") or e.get("box"):
            continue
        spec = services.passthrough_service(int(e["host_port"]), e["label"],
                                            int(e.get("count", 1)))
        if spec is not None:
            ptid = f"{services.PASSTHROUGH_ID_PREFIX}{int(e['host_port'])}"
            out[ptid] = {**spec, "passthrough_host": _request_host(request),
                         "passthrough_port": int(e["host_port"])}
    return out


# ---------------------------------------------------------------------------
# Detected web apps (STAGE_AUTO_PORTS)
#
# The SPA's tab-strip refresh of the active project asks the broker (through
# the session-gated route below) which ports listen in the project's own
# container; each that answers one `HEAD /` with HTTP/ gets a `port-<n>` tab
# marked detected. Nothing here runs unless a browser with a Management
# session asks, and the detected tabs never reach the unauthenticated
# GET /services/<project> (that route is reachable from every project
# network, and would publish the agent's container names).
# ---------------------------------------------------------------------------

# Projects whose operator switched detection OFF (persisted beside the origin
# table; absent = on, so a recreated project starts with detection on once
# destroy or the startup sweep has removed its name).
DETECTION_OFF_FILE = STATE_DIR / "detection-off.json"
DETECTION_OFF: set[str] = set()
# project → {"seq": int, "rows": {port: {"label": str, "passed": bool}}}: the
# last SUCCESSFUL detection. In memory only — a view of what is running, not
# state; a webui restart starts empty.
DETECT_SNAPSHOTS: dict[str, dict] = {}
# (project, port) → (check key, outcome) for outcomes that stand until the
# port's sockets change (services.detected_outcome_cacheable).
DETECT_CHECKS: dict[tuple[str, int], tuple[tuple, str]] = {}
# (project, port) → (check key, monotonic time) of the last check STARTED, for
# the batch order: untried keys first, then the longest-waiting re-check.
DETECT_TRIED: dict[tuple[str, int], tuple[tuple, float]] = {}
# project → the one detection in flight. It runs as its OWN task, so a browser
# that disconnects cannot cancel it for the others that joined.
DETECT_INFLIGHT: dict[str, asyncio.Task] = {}
# webui session cookie → (project, seq) of the last detection it ran or joined
# (the detect=0 rule: serve a snapshot only to a session that just saw it).
DETECT_CREDIT: dict[str, tuple[str, int]] = {}
_DETECT_SEQ = [0]
# Created on first use (the event loop must exist): HTTP_CHECK_CONCURRENCY.
_CHECK_SLOTS: list[asyncio.Semaphore] = []

POOL_FULL_TEXT = ("No tab address is free. Free one under Opened apps, or "
                  "remove a port, in a project's Ports section.")
NOT_DETECTED_TEXT = "This app is not detected as a web app right now."
REGISTERED_PORT_TEXT = ("This port was added by hand; remove it from its own "
                        "row in the Ports section.")
UNREADABLE_PORTS_TEXT = ("The project's port list can't be read right now, so "
                         "nothing was removed.")


def _detection_off_load() -> None:
    DETECTION_OFF.clear()
    try:
        data = json.loads(DETECTION_OFF_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(data, list):
        DETECTION_OFF.update(n for n in data
                             if isinstance(n, str) and PROJECT_NAME_RE.match(n))


def _detection_off_save() -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = DETECTION_OFF_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(DETECTION_OFF)))
        tmp.replace(DETECTION_OFF_FILE)
    except OSError as e:
        log.error(f"detection switch persist failed: {e}")


def _detection_sweep() -> None:
    """Startup GC beside _origin_table_sweep: forget switch settings of
    projects gone from disk (same unreadable-root guard)."""
    try:
        if not PROJECTS_ROOT.is_dir():
            return
    except OSError:
        return
    gone = {n for n in DETECTION_OFF if _project_workspace(n) is None}
    if gone:
        DETECTION_OFF.difference_update(gone)
        _detection_off_save()


def _page_ports_and_spans(registry: list[dict]) -> tuple[set[int], list[tuple[int, int]]]:
    """Hand-added page ports, and each pass-through claim's project-side span as
    (first port, count) — kept as ranges, never expanded."""
    page = {int(e["port"]) for e in registry if not e.get("passthrough")}
    spans = [(int(e["port"]), int(e.get("count", 1)))
             for e in registry if e.get("passthrough")]
    return page, spans


def _in_spans(port: int, spans: list[tuple[int, int]]) -> bool:
    return services.span_membership(spans)(port)


def _opened_detected(project: str, registry: list[dict]) -> list[int]:
    page, _ = _page_ports_and_spans(registry)
    return services.opened_detected_ports(list(ORIGIN_PORTS.values()), project, page)


# Size cap of the port registry; the reasoning lives beside rscore's
# EXPORTED_PORTS_MAX_BYTES, which this must equal (this image cannot import it).
EXPORTED_PORTS_MAX_BYTES = 1 << 20

# The reserved project-side ports (the project's ssh, the editor's front door,
# the editor without its password, the reader, a lab project's tracking
# service). A registry entry on one, or a
# pass-through claim whose span crosses one, is never forwarded. MIRROR of
# rscore._EXPORT_RESERVED_PORTS (this image cannot import it; set-equality is
# pytest-pinned, like cli/workflow.py's WEB_RESERVED_PORTS).
_EXPORT_RESERVED_PORTS = frozenset({22, 8443, 8444, 8445, 8446})


def _load_port_registry(f):
    """The JSON list in the port registry file `f`; [] when `f` is absent;
    None when it is there but unusable: not a regular file (a FIFO, a
    directory, a symlink), larger than EXPORTED_PORTS_MAX_BYTES, not UTF-8,
    not JSON, or not a list. The open never blocks, never follows a link, and
    reads at most one byte past the cap. MIRRORED in cli/rscore.py — keep the
    two identical except the `dir_fd` rscore's copy takes (the host also reads
    the lists an earlier RS kept in the workspaces, once)."""
    try:
        fd = os.open(f, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None
            raw = fh.read(EXPORTED_PORTS_MAX_BYTES + 1)
        if len(raw) > EXPORTED_PORTS_MAX_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, list) else None


def _exported_ports_file(workspace: Path) -> Path:
    """The project's port registry: beside its workspace, which is all of the
    project's folder its container sees, so nothing in there can write it.
    MIRROR of rscore.exported_ports_path."""
    return workspace.parent / "exported-ports.json"


def _registry_readable(project: str) -> bool:
    """False when the project's port registry exists but cannot be parsed. The
    tolerant reader then returns [], indistinguishable from "no ports".
    Listing opened apps,
    Remove and switch-off all decide "hand-added or not" from it, so they
    refuse (or skip) instead of freeing a hand-added port's address. It
    applies the same bounded, non-blocking load as _read_exported_ports, so
    the two always agree on what the registry holds."""
    workspace = _project_workspace(project)
    if workspace is None:
        return False
    return _load_port_registry(_exported_ports_file(workspace)) is not None


def _detection_forget(project: str, release: bool = True) -> None:
    """Drop a project's snapshot and cached checks; with `release`, also free
    the addresses its opened detected apps hold (switch-off). Destroy frees
    every address of the project itself."""
    DETECT_SNAPSHOTS.pop(project, None)
    for table in (DETECT_CHECKS, DETECT_TRIED):
        for k in [k for k in table if k[0] == project]:
            del table[k]
    if release and _registry_readable(project):
        for n in _opened_detected(project, _read_exported_ports(project)):
            _origin_port_free_one(project, f"{services.EXPORTED_PORT_ID_PREFIX}{n}")


async def _http_check(project: str, address: str, port: int) -> str:
    """One `HEAD / HTTP/1.0` to the project's container at `address`:`port`
    (the address is resolved once per detection, not per check), holding one
    of the webui-wide check slots for its whole length."""
    if not _CHECK_SLOTS:
        _CHECK_SLOTS.append(asyncio.Semaphore(HTTP_CHECK_CONCURRENCY))
    async with _CHECK_SLOTS[0]:
        return await _http_check_once(project, address, port)


async def _http_check_once(project: str, address: str, port: int) -> str:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(address, port), timeout=TCP_PROBE_TIMEOUT_SECONDS)
    except (OSError, ValueError, asyncio.TimeoutError):
        outcome = services.classify_http_reply(False, None)
    else:
        data = b""
        try:
            writer.write(b"HEAD / HTTP/1.0\r\n\r\n")
            await writer.drain()
            data = await asyncio.wait_for(reader.readexactly(5),
                                          timeout=HTTP_CHECK_REPLY_TIMEOUT_S)
        except asyncio.IncompleteReadError as e:
            data = e.partial
        except (OSError, ValueError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        outcome = services.classify_http_reply(True, data)
    log.info(f"auto-ports: check {project}:{port} -> {outcome}")
    return outcome


async def _resolve_project(project: str) -> str | None:
    """The project container's address, resolved once per detection. None when
    it does not resolve (gone, or a name no resolver accepts)."""
    try:
        infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
            f"{PROJECT_CONTAINER_PREFIX}{project}", None, type=socket.SOCK_STREAM),
            timeout=TCP_PROBE_TIMEOUT_SECONDS)
    except (OSError, ValueError, asyncio.TimeoutError):
        return None
    return infos[0][4][0] if infos else None


async def _run_detection(project: str, token: str) -> tuple[str, int]:
    """One detection: the broker read, the web checks, a stored snapshot.
    Returns (marker, snapshot seq). Any failure inside reads as "unavailable"
    through _detect_shared."""
    try:
        reply = await broker_call(
            "port_detect", {"project": project,
                            "deadline": time.time() + BROKER_CALL_TIMEOUT_S},
            token=token, timeout=BROKER_CALL_TIMEOUT_S)
    except (BrokerUnavailable, BrokerForbidden):
        return "unavailable", 0
    except Exception:
        log.exception("auto-ports: detection failed")
        return "unavailable", 0
    if not reply.get("ok"):
        kind = (reply.get("error") or {}).get("kind")
        return ("unauthorized" if kind == "unauthorized"
                else "busy" if kind == "busy" else "unavailable"), 0
    res = reply.get("result") or {}
    if res.get("partial"):
        return "unavailable", 0
    rows = res.get("ports") if res.get("running") else []
    if not isinstance(rows, list):
        return "unavailable", 0
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("port"), int)
            and not isinstance(r.get("port"), bool) and 1 <= r["port"] <= 65535]
    outcomes: dict[int, str | None] = {}
    candidates: list[tuple[tuple, dict, tuple]] = []
    for r in rows:
        key = services.detected_check_key(r)
        if not services.detected_needs_check(r):
            outcomes[r["port"]] = None
            continue
        cached = DETECT_CHECKS.get((project, r["port"]))
        if cached and cached[0] == key:
            outcomes[r["port"]] = cached[1]
            continue
        order = services.detected_check_order(key, DETECT_TRIED.get((project, r["port"])))
        candidates.append((order, r, key))
    # A batch of at most HTTP_CHECK_CONCURRENCY; the rest wait their turn with
    # no outcome (so no tab yet) and nothing cached.
    candidates.sort(key=lambda c: (c[0], c[1]["port"]))
    pending = [(r, key) for _, r, key in candidates[:HTTP_CHECK_CONCURRENCY]]
    now = time.monotonic()
    for r, key in pending:
        DETECT_TRIED[(project, r["port"])] = (key, now)
    address = await _resolve_project(project) if pending else None
    if pending and address is None:
        results = [services.CHECK_REFUSED] * len(pending)
    else:
        results = await asyncio.gather(*[_http_check(project, address, r["port"])
                                         for r, _ in pending])
    if project in DETECTION_OFF:
        return "off", 0                 # switched off while this ran
    if _project_workspace(project) is None:
        return "unavailable", 0         # destroyed while this ran: store nothing
    publish_unknown = bool(res.get("lookup_failed"))
    for (r, key), outcome in zip(pending, results):
        outcomes[r["port"]] = outcome
        if services.detected_outcome_cacheable(outcome, r, publish_unknown):
            DETECT_CHECKS[(project, r["port"])] = (key, outcome)
        else:
            DETECT_CHECKS.pop((project, r["port"]), None)
    live = {r["port"] for r in rows}
    for table in (DETECT_CHECKS, DETECT_TRIED):
        for k in [k for k in table if k[0] == project and k[1] not in live]:
            del table[k]
    _DETECT_SEQ[0] += 1
    DETECT_SNAPSHOTS[project] = {"seq": _DETECT_SEQ[0], "rows": {
        r["port"]: {"label": str(r.get("label") or r["port"]),
                    "passed": outcomes.get(r["port"]) == services.CHECK_PASS}
        for r in rows}}
    return "ok", _DETECT_SEQ[0]


async def _detect_shared(project: str, token: str, cookie: str) -> str:
    """Join the project's detection in flight, or start it. Only the session
    whose token made a call can be told it is unauthorized; a joiner hears
    "unavailable" and tries with its own token next time."""
    task = DETECT_INFLIGHT.get(project)
    initiator = task is None
    if initiator:
        task = asyncio.ensure_future(_run_detection(project, token))
        DETECT_INFLIGHT[project] = task

        def _done(t, p=project):
            if DETECT_INFLIGHT.get(p) is t:
                DETECT_INFLIGHT.pop(p, None)
        task.add_done_callback(_done)
    try:
        marker, seq = await asyncio.shield(task)
    except Exception:
        marker, seq = "unavailable", 0
    if marker == "unauthorized" and not initiator:
        marker = "unavailable"
    if marker == "ok" and cookie:
        for c in [c for c in DETECT_CREDIT if c not in BROKER_SESSIONS]:
            del DETECT_CREDIT[c]
        DETECT_CREDIT[cookie] = (project, seq)
    return marker


def _detected_admits(project: str, port: int) -> bool:
    """The origin router's second admission rule: a detected app the operator
    opened (it holds an address) that last passed its web check, and is not
    inside a pass-through span."""
    if project in DETECTION_OFF:
        return False
    row = (DETECT_SNAPSHOTS.get(project) or {}).get("rows", {}).get(port)
    if not row or not row.get("passed"):
        return False
    if _origin_port_lookup(project, f"{services.EXPORTED_PORT_ID_PREFIX}{port}") is None:
        return False
    _, spans = _page_ports_and_spans(_read_exported_ports(project))
    return not _in_spans(port, spans)


async def broker_project_services_handler(request: web.Request) -> web.Response:
    """GET /broker/project/{name}/services?detect=0|1&alloc=0|1 — the project's
    tabs as GET /services/<project> has them, plus its detected tabs, its
    opened apps and the detection switch (session-gated). detect=1 (the
    periodic refresh) runs a detection; detect=0 never calls the broker.
    alloc=0 allocates no address (the Ports section's listing)."""
    s = _broker_session(request)
    if s is None:
        return web.json_response({"ok": False, "error": {"kind": "unauthorized"}},
                                 status=401)
    project = request.match_info.get("name", "")
    if _project_workspace(project) is None:
        return web.json_response({"ok": False, "error": {"kind": "not_found"}},
                                 status=404)
    detect = request.query.get("detect") == "1"
    allocate = request.query.get("alloc", "1") != "0"
    cookie = s["cookie"]
    if project in DETECTION_OFF:
        marker = "off"
    elif detect:
        marker = await _detect_shared(project, s["broker_token"], cookie)
        if marker == "unauthorized":
            # Answer 401 WITHOUT dropping the webui session: the SPA pauses
            # detection on it, and the rest of the session (host stats, say)
            # survives a broker restart until a Management action meets it.
            return web.json_response(
                {"ok": False, "error": {"kind": "unauthorized"}}, status=401)
        if marker == "ok":
            marker = ""
    else:
        snap = DETECT_SNAPSHOTS.get(project)
        credit = DETECT_CREDIT.get(cookie)
        marker = "" if (snap and credit == (project, snap["seq"])) else "withheld"
    registry = _read_exported_ports(project)
    out = await _assemble_services(request, project, registry, allocate)
    enabled = project not in DETECTION_OFF       # read after the last await
    page, spans = _page_ports_and_spans(registry)
    in_span = services.span_membership(spans)
    snap = DETECT_SNAPSHOTS.get(project) or {}
    if marker == "":
        for n, row in sorted(snap.get("rows", {}).items()):
            psid = f"{services.EXPORTED_PORT_ID_PREFIX}{n}"
            if not row.get("passed") or n in page or in_span(n) or psid in out:
                continue
            spec = services.exported_port_service(n, row["label"])
            if spec is None:
                continue
            port = _origin_port_lookup(project, psid)
            out[psid] = {**spec, "detected": True,
                         **({"origin_url": f"https://{_request_host(request)}:{port}/"}
                            if port is not None else {})}
    opened = []
    for n in (_opened_detected(project, registry) if _registry_readable(project) else []):
        port = _origin_port_lookup(project, f"{services.EXPORTED_PORT_ID_PREFIX}{n}")
        if port is None:
            continue
        row = snap.get("rows", {}).get(n) or {}
        opened.append({"port": n, "label": row.get("label") or str(n),
                       "origin_url": f"https://{_request_host(request)}:{port}/"})
    return web.json_response({"ok": True, "services": out, "detection": marker,
                              "detection_enabled": enabled, "opened": opened})


async def broker_detected_origin_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/ports/{port}/origin — reserve a tab address
    for a detected app the operator is opening; DELETE — free it (Remove under
    Opened apps). Session-gated and origin-checked."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response({"ok": False, "error": {"kind": "unauthorized"}},
                                 status=401)
    project = request.match_info.get("name", "")
    raw = request.match_info.get("port", "")
    if _project_workspace(project) is None or not raw.isdigit():
        return web.json_response({"ok": False, "error": {"kind": "not_found"}},
                                 status=404)
    n = int(raw)
    psid = f"{services.EXPORTED_PORT_ID_PREFIX}{n}"
    page, spans = _page_ports_and_spans(_read_exported_ports(project))
    if request.method == "DELETE":
        if not _registry_readable(project):
            return web.json_response({"ok": False, "error": {
                "kind": "validation", "message": UNREADABLE_PORTS_TEXT}})
        if n in page:
            return web.json_response({"ok": False, "error": {
                "kind": "validation", "message": REGISTERED_PORT_TEXT}})
        _origin_port_free_one(project, psid)
        return web.json_response({"ok": True})
    row = (DETECT_SNAPSHOTS.get(project) or {}).get("rows", {}).get(n)
    if (project in DETECTION_OFF or not row or not row.get("passed")
            or n in page or _in_spans(n, spans)):
        return web.json_response({"ok": False, "error": {
            "kind": "validation", "message": NOT_DETECTED_TEXT}})
    port = _origin_port_for(project, psid)
    if port is None:
        return web.json_response({"ok": False, "error": {
            "kind": "pool_full", "message": POOL_FULL_TEXT}})
    return web.json_response({"ok": True, "origin_url":
                              f"https://{_request_host(request)}:{port}/"})


async def broker_detection_switch_handler(request: web.Request) -> web.Response:
    """POST /broker/project/{name}/ports/detection {enabled} — the per-project
    detection switch, for every browser. Turning it off drops the snapshot and
    frees the addresses of the project's opened detected apps."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")
    if _broker_session(request) is None:
        return web.json_response({"ok": False, "error": {"kind": "unauthorized"}},
                                 status=401)
    project = request.match_info.get("name", "")
    if _project_workspace(project) is None:
        return web.json_response({"ok": False, "error": {"kind": "not_found"}},
                                 status=404)
    try:
        body = await request.json()
    except Exception:
        body = {}
    enabled = body.get("enabled") if isinstance(body, dict) else None
    if not isinstance(enabled, bool):
        return web.json_response({"ok": False, "error": {
            "kind": "validation", "message": "enabled must be true or false"}})
    if enabled:
        DETECTION_OFF.discard(project)
    else:
        DETECTION_OFF.add(project)
        _detection_forget(project)
    _detection_off_save()
    return web.json_response({"ok": True, "detection_enabled": enabled})


def _read_project_extensions(project: str) -> dict[str, dict]:
    """Return ``{name: entry}`` for the boxes recorded for ``project``, read from
    its `.orchestrator/extensions.json` off the `/projects:ro` bind-mount (each
    entry carries `kind` ("sandbox" for a box), and for an editor box `editor` +
    `editor_port`). Tolerates: missing workspace, missing extensions.json (no
    boxes), invalid JSON — all return an empty dict so the tab strip silently omits
    the box tabs. The project's container can write this file, so it is read
    without following a link and capped (ACTIVITY_ORCH_MAX_BYTES); a link, a
    non-file, an oversized or undecodable file also returns an empty dict. No
    cache: the capped read is cheap and lifecycle changes propagate on next
    load."""
    if not PROJECT_NAME_RE.match(project):
        return {}
    how, raw = _read_project_bounded(
        [project, "workspace", ".orchestrator", "extensions.json"],
        ACTIVITY_ORCH_MAX_BYTES)
    if how != "ok":
        return {}
    data = _parse_bounded_json(raw)
    if not isinstance(data, dict):
        return {}
    return {n: e for n, e in data.items() if isinstance(e, dict)}


def _read_dev_gitea(project: str) -> list[dict]:
    """Return the dev-lane repo rows for ``project`` — ``[{repo, agent_user}]`` —
    read from its `.orchestrator/dev-gitea.json` off the `/projects:ro`
    bind-mount. Bounded and tolerant like _read_project_extensions; no cache.

    Names ONLY: the file is non-secret by construction (its writer can emit
    nothing but ip/name fields), and this reader takes just the two it needs.
    ``agent_user`` is the PROJECT consumer's own fork owner, and is empty exactly
    when the project's own agent doesn't work that repo — NOT ``user``, which is
    the ACTIVE fork and may belong to a BOX (that is the read-steering surface,
    deliberately not what a project's own fork tab opens)."""
    if not PROJECT_NAME_RE.match(project):
        return []
    how, raw = _read_project_bounded(
        [project, "workspace", ".orchestrator", "dev-gitea.json"],
        ACTIVITY_ORCH_MAX_BYTES)
    if how != "ok":
        return []
    data = _parse_bounded_json(raw)
    if not isinstance(data, dict):
        return []
    out: list[dict] = []
    for row in data.get("repos") or []:
        if not isinstance(row, dict):
            continue
        repo, user = row.get("repo") or "", row.get("agent_user") or ""
        if repo and user:
            out.append({"repo": repo, "agent_user": user})
    return out


def _read_exported_ports(project: str) -> list[dict]:
    """Return ``[{port:int, label:str}]`` for the ports the operator registered for
    ``project``, read from the `exported-ports.json` beside its workspace off the
    `/projects:ro` bind-mount (STAGE_EXPORTED_PORTS). Tolerant like
    _read_project_extensions; no cache — `project_services_handler` probes each on
    every load, and `origin_proxy_handler` re-reads per request so a removed port stops
    proxying immediately (no stale-allow window).

    MIRROR of rscore.read_exported_ports' acceptance rule (this image can't
    import rscore — keep the two acceptance blocks byte-identical): a
    pass-through claim carries {passthrough:true, host_port:int non-bool,
    count:int non-bool >=1 (key absent == 1)}, and both of its spans
    (host_port..host_port+count-1 and port..port+count-1) must be TCP ports
    (1-65535); any malformed member or out-of-range span DEGRADES the entry to
    a plain {port,label} — never dropped, never trusted. The relay does
    arithmetic over these spans, so a damaged count must never reach it
    unbounded; the bound is the
    protocol's, not the configured block's, so no claim the port verb wrote
    ever degrades here. {web:true} survives on a valid
    box entry, and on a top-level entry whose raw keys carry none of
    box/passthrough/host_port (a docker project's own web app). An entry on a
    reserved project-side port (_EXPORT_RESERVED_PORTS), or an accepted claim
    whose span crosses one, is SKIPPED — box entry or not — so no tab, page
    relay or pass-through relay ever forwards it (the skip lines are
    byte-identical with rscore's too). Oversize,
    non-regular and symlinked files read as missing (_load_port_registry)."""
    workspace = _project_workspace(project)
    if workspace is None:
        return []
    data = _load_port_registry(_exported_ports_file(workspace))
    if not data:
        return []
    out: list[dict] = []
    for e in data:
        if not isinstance(e, dict):
            continue
        port, label = e.get("port"), e.get("label")
        if isinstance(port, int) and not isinstance(port, bool) and isinstance(label, str):
            entry = {"port": port, "label": label}
            # F3 Slice 2b: surface the inner-box coupling for display. NOT gating —
            # a box entry already tabs + proxies via port(=pub_super)/label alone,
            # the resolver dials `port` unchanged.
            box, app_port = e.get("box"), e.get("app_port")
            if isinstance(box, str) and box and isinstance(app_port, int) \
                    and not isinstance(app_port, bool):
                entry["box"], entry["app_port"] = box, app_port
                if e.get("web") is True:
                    entry["web"] = True
            elif e.get("web") is True and not any(
                    k in e for k in ("box", "passthrough", "host_port")):
                entry["web"] = True
            pt, hp, cnt = e.get("passthrough"), e.get("host_port"), e.get("count", 1)
            if (pt is True and isinstance(hp, int) and not isinstance(hp, bool)
                    and isinstance(cnt, int) and not isinstance(cnt, bool)
                    and cnt >= 1 and 1 <= hp and hp + cnt - 1 <= 65535
                    and 1 <= port and port + cnt - 1 <= 65535):
                entry["passthrough"], entry["host_port"] = True, hp
                if cnt > 1:
                    entry["count"] = cnt
            span = entry.get("count", 1)
            if port in _EXPORT_RESERVED_PORTS or (span > 1 and any(
                    port <= r < port + span for r in _EXPORT_RESERVED_PORTS)):
                continue
            out.append(entry)
    return out


def _read_project_marker(project: str) -> dict:
    """Parse a project's `.orchestrator/project.json` off the `/projects:ro`
    bind-mount, or {} when missing/unreadable (legacy projects, bad JSON). The
    single read behind _read_project_substrate and the
    rail's workflow label — same no-cache, no-socket discipline as
    _read_project_extensions. The marker carries {type, substrate, workflow, agent}.
    The project's container can write this file, so it is read without
    following a link and capped (ACTIVITY_ORCH_MAX_BYTES). A link, a non-file,
    an unreadable, oversized or undecodable file reads as {} and never raises:
    an error here would fail /projects/status for EVERY name in the batch."""
    if not PROJECT_NAME_RE.match(project):
        return {}
    how, raw = _read_project_bounded(
        [project, "workspace", ".orchestrator", "project.json"],
        ACTIVITY_ORCH_MAX_BYTES)
    if how != "ok":
        return {}
    data = _parse_bounded_json(raw)
    return data if isinstance(data, dict) else {}


def _agents_local_from_marker(marker: object) -> list[str]:
    """Which agents are in the project container's OWN ~/.local (its terminal
    and editor), from the marker alone. TOLERANT MIRROR of
    rscore._marker_local_agents (the webui image carries no cli/; a pytest
    extracts this function and pins the pair equal over a marker table).
    Docker substrate: exactly the record. Any other project: exactly the
    record on one marked `agents_exact: true`; on an older one, claude plus
    the record when it records any agent; else nothing.
    Always a subset of _agents_staged."""
    data = marker if isinstance(marker, dict) else {}
    raw = data.get("agents")
    recorded = (list(dict.fromkeys(a for a in raw if isinstance(a, str)))
                if isinstance(raw, list) else [])
    if data.get("substrate") == "docker":
        return recorded
    if data.get("agents_exact") is True:
        return recorded
    return list(dict.fromkeys(["claude", *recorded])) if recorded else []


def _agents_staged(project: str) -> list[str]:
    marker = _read_project_marker(project)
    raw = marker.get("agents")   # a non-list reads as none, as on the host
    agents = [a for a in raw if isinstance(a, str)] if isinstance(raw, list) else []
    if marker.get("substrate") == "docker":
        return agents
    return list(dict.fromkeys(["claude", *agents]))


def _project_has_fetch(project: str) -> bool:
    """True when `project` carries an opt-in rs-fetch surface: the marker's
    `fetch` key (a project-level --fetch), or any rs-fetch-enabled box entry.
    Drives the project-wide Fetch tab.

    TOLERANT MIRROR of rscore._project_has_fetch_consumers — the webui image
    carries no `cli/` (rscore drags in docker/yaml), so NOTHING enforces the pair
    at import time; review and the bash harness are the only enforcement. Both
    arms mirror it exactly: the marker test is `is True` (a `"fetch": "yes"`
    marker must not enable the tab — the host would not stage the surface for
    it), and the entries test is plain truthiness with NO `kind` filter.

    Tolerance comes for free from the two readers above, which return {}
    for a missing workspace, a missing file, bad JSON, or a non-dict payload —
    so an unflagged project can never grow the tab from a corrupt file."""
    if _read_project_marker(project).get("fetch") is True:
        return True
    return any(isinstance(e, dict) and e.get("fetch")
               for e in _read_project_extensions(project).values())


def _read_project_substrate(project: str) -> str:
    """Containment substrate ("docker" | "dind-sysbox"), defaulting to
    "dind-sysbox" for legacy markers that predate the docker substrate. Used to
    render a bare docker box's tabs correctly (no box "+")."""
    return ("docker" if _read_project_marker(project).get("substrate") == "docker"
            else "dind-sysbox")


# ---- /projects/status + /projects/disk — marker data, on-demand disk size

def _project_workspace(name: str) -> Path | None:
    """Resolve a vault-supplied project name to its `<root>/<name>/workspace`
    path, returning None if the name fails validation, escapes the root,
    or doesn't exist on disk."""
    if not PROJECT_NAME_RE.match(name):
        return None
    try:
        root_real = PROJECTS_ROOT.resolve()
    except OSError:
        return None
    candidate = (PROJECTS_ROOT / name).resolve()
    try:
        candidate.relative_to(root_real)
    except ValueError:
        return None
    workspace = candidate / "workspace"
    if not workspace.is_dir():
        return None
    return workspace



def _project_summary(name: str) -> dict:
    """The rail badge / config-box data for one project, read from the
    project marker ONLY — {workflow, agents…}, or {error: not_found} when the
    name fails validation or has no workspace on disk. Deliberately walk-free:
    this is what the rail paints on every render and what each config box
    reads, so it must cost one small file read per project, never a tree
    walk. `workflow` is what the user picked (the rail badge); null, so no
    badge, for a marker that names none."""
    if _project_workspace(name) is None:
        return {"error": "not_found"}
    marker = _read_project_marker(name)
    # Only a string leaves the record: a non-list `agents` would raise, and a
    # NaN `workflow` (json.loads accepts it) would make the reply unparseable
    # in the browser — either blanks every badge of the batch (B225).
    wf = marker.get("workflow")
    raw = marker.get("agents")
    return {
        "workflow": wf if isinstance(wf, str) and wf else None,
        # The project's deployed agent set (marker `agents`; [] on
        # legacy markers) — the Agents row + the box window's agent choices read
        # it (a box can only deploy what THIS project staged). Marker reads,
        # so the summary stays walk-free.
        "agents": [a for a in raw if isinstance(a, str)] if isinstance(raw, list) else [],
        # What a box in this project can deploy — the STAGED set: on a dind
        # project claude is always staged as the box copy-source and the marker
        # adds the rest (TOLERANT MIRROR of rscore._dind_stage_set — the webui
        # image carries no cli/, so review + the harness enforce the pair); on
        # the docker substrate exactly the marker's set.
        "agents_staged": _agents_staged(name),
        # What the project container ITSELF runs (its terminal and editor) — on
        # a dind project fewer than the staged set when the operator did not
        # tick claude. Config → Models and the Agents Update dialog read it.
        "agents_local": _agents_local_from_marker(marker),
        # A lab project (its record says `tracking: true`, the Research tab's
        # listing rule): Services → Research lists exactly these.
        "tracking": marker.get("tracking") is True,
    }


def _project_disk_bytes(name: str) -> dict:
    """Sum st_size over every entry under a project's workspace, counting
    each file ONCE however many hard links point at it (a conda package
    cache hard-links into every env, so per-link counting multiplied the
    figure) — {disk_bytes: N}, or {error: not_found}. The figure is apparent
    bytes (st_size, not allocated blocks); a symlink counts its own size and
    is never followed. A file whose other link lies outside the workspace
    still counts once here: its bytes are reachable from this workspace.
    The inode set is per call, so a link shared between two projects counts
    once in each project's figure. This is the ONE tree walk the
    webui performs, and it runs only when Host → Projects' "Measure
    sizes" button asks for it: on a host with a 110k-file dev workspace it
    costs seconds and more than a core, which is why it is no longer on any
    periodic path. Uncached on purpose — a user-triggered measurement should
    report the tree as it is now."""
    workspace = _project_workspace(name)
    if workspace is None:
        return {"error": "not_found"}
    disk_bytes = 0
    # (st_dev, st_ino) of every multi-link inode already counted; single-link
    # files never enter it, so it holds only the hard-linked inodes.
    seen: set[tuple[int, int]] = set()
    for dirpath, _dirnames, filenames in os.walk(workspace, followlinks=False):
        for fname in filenames:
            try:
                st = os.stat(os.path.join(dirpath, fname), follow_symlinks=False)
            except OSError:
                continue
            if st.st_nlink > 1:
                key = (st.st_dev, st.st_ino)
                if key in seen:
                    continue
                seen.add(key)
            disk_bytes += st.st_size
    return {"disk_bytes": disk_bytes}


async def projects_status_handler(request: web.Request) -> web.Response:
    """GET /projects/status?names=foo,bar — batched per-project marker
    lookup: {name: {workflow, agents…, tracking} | {error: not_found}}.

    Names are client-supplied (the SPA's vault drives the rail) and
    validated against PROJECT_NAME_RE before any filesystem access. Each
    answer is one marker read on the /projects bind-mount, computed inline:
    there is no walk here by design (the walk lives behind /projects/disk),
    so nothing is worth a worker thread."""
    raw = request.query.get("names", "")
    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names:
        return web.json_response({})
    return web.json_response({n: _project_summary(n) for n in names})


async def projects_disk_handler(request: web.Request) -> web.Response:
    """GET /projects/disk?names=foo,bar — batched per-project disk usage:
    {name: {disk_bytes} | {error: not_found}}. USER-TRIGGERED ONLY (the
    Host → Projects "Measure sizes" button); no timer in the SPA calls it.
    Same name validation as /projects/status. Each walk runs in a worker
    thread so a deep tree on one project can't stall the event loop for the
    others — or for the terminals, which share that loop."""
    raw = request.query.get("names", "")
    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names:
        return web.json_response({})
    results = await asyncio.gather(*[
        asyncio.to_thread(_project_disk_bytes, n) for n in names
    ])
    return web.json_response(dict(zip(names, results)))


# ---- /session/<project> — issue a per-project session cookie -----------

def _session_key(token: str) -> str:
    """The SESSIONS key of a cookie token: its SHA-256, hex. The map and its
    file hold only this, so neither yields a working cookie. A header byte
    that is not UTF-8 arrives as a surrogate, which encodes back to itself."""
    return hashlib.sha256(token.encode(errors="surrogateescape")).hexdigest()


def _sessions_load() -> None:
    """Populate SESSIONS from SESSIONS_FILE at start (tolerant: a missing or
    unreadable file, or a malformed or expired entry, is skipped). An expiry
    must be a finite number: json reads NaN, which no comparison would ever
    call expired. Never rewrites the file; the next mint does."""
    SESSIONS.clear()
    try:
        data = json.loads(SESSIONS_FILE.read_text())
    except (OSError, ValueError, RecursionError):
        return
    if not isinstance(data, dict):
        return
    now = time.time()
    for key, entry in data.items():
        if not isinstance(entry, dict):
            continue
        project, expires = entry.get("project"), entry.get("expires")
        if (not isinstance(project, str) or isinstance(expires, bool)
                or not isinstance(expires, (int, float))
                or not math.isfinite(expires) or now > expires):
            continue
        SESSIONS[key] = {"project": project, "expires": float(expires)}


def _sessions_save() -> None:
    """Drop expired entries, then persist SESSIONS (temp file + replace, the
    origin-port map's pattern; mode 0600 from creation). A write failure logs
    loudly: sessions still work in memory, but a webui restart would end them."""
    now = time.time()
    for key in [k for k, s in SESSIONS.items() if now > s["expires"]]:
        del SESSIONS[key]
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SESSIONS_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), 0o600)   # a leftover temp file keeps its mode
            json.dump(SESSIONS, f)
        tmp.replace(SESSIONS_FILE)
    except OSError as e:
        log.error(f"tab session persist failed: {e} — "
                  "open tabs will need a refresh after a webui restart")


def _session_mint(project: str) -> str:
    """Mint a tab session for `project` (a project name or a sentinel key):
    a fresh token, kept as its hash with the expiry, saved at once. Returns
    the token for the cookie. Synchronous, so no other mint interleaves."""
    token = secrets.token_urlsafe(32)
    SESSIONS[_session_key(token)] = {
        "project": project,
        "expires": time.time() + SESSION_TTL_SECONDS,
    }
    _sessions_save()
    return token


def _session_valid(token: str, project: str) -> bool:
    """Look up `token` (by its hash) in SESSIONS, validate project + TTL.
    Garbage-collects expired entries on lookup."""
    key = _session_key(token)
    s = SESSIONS.get(key)
    if not s:
        return False
    if s["project"] != project:
        return False
    if time.time() > s["expires"]:
        SESSIONS.pop(key, None)
        return False
    return True


def _project_session(request: web.Request, project: str) -> bool:
    """Whether this request carries a live tab session for `project`."""
    return any(_session_valid(token, project) for token in services.cookie_values(
        request.headers.getall("Cookie", []),
        services.session_cookie_name(PUBLISHED_PORT, project)))


async def session_handler(request: web.Request) -> web.Response:
    """POST /session/<project> — validate the project's SSH credentials
    by attempting an SSH connect, then issue an HttpOnly session cookie.
    The connect goes to the named project's own container, so a session of a
    project is given only for a sign-in to that project.
    The credential is the same one the vault holds for the xterm tab; this
    hands it through to gate the iframe-rendered http-kind services without
    inventing a second auth.

    The cookie is host-only with Path=/ : cookies are keyed by host and
    IGNORE the port (RFC 6265), so this one mint — set by the root origin —
    is automatically sent to every per-editor origin port on the same host
    (same-site, so SameSite=Strict flows into the iframes). Per-port
    validation happens in origin_proxy_handler against the same SESSIONS map.

    Body: JSON `{username?, password}`; the `host` and `port` the page sends
    along are not used. On success the response
    sets `Set-Cookie: rs_session_<webui port>_<proj>=<token>;
    Path=/; Secure; HttpOnly; SameSite=Strict` — the name carries this webui's
    published port (services.session_cookie_name) so a second webui at the
    same hostname keeps its own cookie (B73)."""
    if not origin_ok(request):
        return web.Response(status=403, text="origin rejected")

    project = request.match_info.get("project", "")
    if not project:
        return web.Response(status=400, text="project required")
    if _project_workspace(project) is None:
        return web.Response(status=404, text="no such project")

    try:
        body = await request.json()
    except Exception:
        return web.Response(status=400, text="invalid JSON")

    host = PROJECT_CONTAINER_PREFIX + project
    port = services.SERVICES["supervisor"]["default_port"]
    username = body.get("username") or "research"
    password = body.get("password")

    if not password:
        return web.Response(status=400, text="password required")

    try:
        conn = await asyncssh.connect(
            host=host, port=port,
            username=username, password=password,
            known_hosts=None,   # any host key is accepted
            client_keys=None,
            connect_timeout=10,
        )
        conn.close()
    except asyncssh.PermissionDenied:
        return web.json_response({"type": "auth_failed"}, status=401)
    except Exception as e:
        log.warning(f"/session/{project}: SSH connect failed: {e}")
        return web.json_response({"type": "error", "msg": str(e)}, status=502)

    # The sign-in that just worked is what this project's Research tab
    # terminal uses (rs-terminal/socket).
    PROJECT_SSH[project] = {
        "host": host, "port": port, "username": username,
        "password": password,
    }
    token = _session_mint(project)
    response = web.json_response(
        {"ok": True, "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(
        services.session_cookie_name(PUBLISHED_PORT, project), token,
        path="/",
        httponly=True, secure=True, samesite="Strict",
        max_age=SESSION_TTL_SECONDS,
    )
    return response


# ---- per-editor origin ports — kind=http reverse proxy ------------------

def _filter_headers(headers, drop: frozenset[str]) -> "CIMultiDict[str]":
    # Preserve DUPLICATE headers (a plain dict collapses them): an upstream can send
    # multiple Set-Cookie in one response (Gitea's login emits the session cookie AND
    # _csrf) — a dict keeps only the last, silently dropping the session cookie so the
    # login 303-succeeds but never persists. .items() yields each duplicate pair; add()
    # keeps them all. Both call sites take a CIMultiDict (web.StreamResponse headers,
    # ClientSession.request headers).
    out: "CIMultiDict[str]" = CIMultiDict()
    for k, v in headers.items():
        if k.lower() not in drop:
            out.add(k, v)
    return out


def _upstream_url(request: web.Request, scheme: str, host: str,
                  port: int | None = None) -> URL:
    """The address an origin request goes to: `host` and `port` from the
    caller, the path and query exactly as the browser sent them. A quoted `#`,
    `?` or `%` keeps its quoting, and `encoded=True` keeps the HTTP client from
    rewriting the rest."""
    return URL.build(scheme=scheme, host=host, port=port,
                     path=request.rel_url.raw_path,
                     query_string=request.rel_url.raw_query_string, encoded=True)


async def _proxy_ws(request: web.Request, upstream_url: URL,
                    forward: dict[str, str] | None = None) -> web.StreamResponse:
    """WS pass-through. Opens upstream first so a failure returns a clean
    502 to the browser instead of a bare close frame after handshake.
    `forward` (exported-port tabs only — see origin_proxy_handler) is sent
    as upstream headers; None leaves the call exactly as it always was."""
    client_subprotocols: list[str] = []
    sec_proto = request.headers.get("Sec-WebSocket-Protocol")
    if sec_proto:
        client_subprotocols = [
            p.strip() for p in sec_proto.split(",") if p.strip()
        ]

    timeout = ClientTimeout(total=None, sock_read=None)
    sess = ClientSession(timeout=timeout)
    try:
        try:
            # The browser's headers, its cookies among them, are deliberately
            # not copied upstream: only `forward` goes.
            upstream_ws = await sess.ws_connect(
                upstream_url,
                protocols=client_subprotocols,
                heartbeat=30,
                max_msg_size=0,
                **({"headers": forward} if forward else {}),
            )
        except Exception as e:
            await sess.close()
            log.info(f"WS upstream connect failed: {e}")
            return web.Response(status=502, text=f"upstream WS failed: {e}")

        chosen = upstream_ws.protocol
        client_ws = web.WebSocketResponse(
            protocols=[chosen] if chosen else (),
            heartbeat=30,
            max_msg_size=0,
        )
        await client_ws.prepare(request)

        async def c2u():
            async for msg in client_ws:
                if msg.type == WSMsgType.TEXT:
                    await upstream_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await upstream_ws.send_bytes(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING,
                                  WSMsgType.CLOSED, WSMsgType.ERROR):
                    break

        async def u2c():
            async for msg in upstream_ws:
                if msg.type == WSMsgType.TEXT:
                    await client_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await client_ws.send_bytes(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING,
                                  WSMsgType.CLOSED, WSMsgType.ERROR):
                    break

        try:
            _, pending = await asyncio.wait(
                [asyncio.create_task(c2u()), asyncio.create_task(u2c())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in pending:
                t.cancel()
        finally:
            if not upstream_ws.closed:
                await upstream_ws.close()
            if not client_ws.closed:
                await client_ws.close()
        return client_ws
    finally:
        await sess.close()


def _aldine_frame_ancestors(project: str, headers, frame_origin: str):
    """The response headers of an origin request, with Aldine framable by the
    webui ONLY. Aldine's pages send `frame-ancestors 'none'` (its OAuth consent
    page grants access on one click — its login is off here), which would keep
    the project's Aldine tab blank. For the `-aldine-` sentinel origin alone,
    the frame-ancestors directive of every Content-Security-Policy header is
    replaced by `frame_origin` (the webui page that frames the tab), every other
    directive kept byte for byte and in order; a policy without the directive
    gets none (a header can carry several comma-separated policies, each
    handled). Any other origin's headers come back as they are."""
    if project != ALDINE_ORIGIN_KEY:
        return headers

    def directive(d: str) -> str:
        words = d.split()
        if not words or words[0].lower() != "frame-ancestors":
            return d
        lead = d[:len(d) - len(d.lstrip())]
        return f"{lead}frame-ancestors {frame_origin}"

    out = CIMultiDict()
    for k, v in headers.items():
        if k.lower() == "content-security-policy":
            v = ",".join(";".join(directive(d) for d in policy.split(";"))
                         for policy in v.split(","))
        out.add(k, v)
    return out


async def _proxy_http(request: web.Request, upstream_url: URL,
                      forward: dict[str, str] | None = None, *,
                      project: str = "",
                      frame_origin: str = "",
                      drop: frozenset[str] = HOP_BY_HOP_HEADERS,
                      connector=None,
                      connect_timeout: float | None = None,
                      unreachable=None) -> web.StreamResponse:
    """HTTP pass-through. Streams body both directions; preserves status and
    headers, minus hop-by-hop ones. The browser's Cookie goes upstream with
    `project`'s owner-tagged cookies under their original names and every
    other owner's dropped (services.owner_cookie_header), then without the
    webui's sign-in cookies and the shared Gitea's (kept on the Gitea origin
    only, services.strip_cookie_header); a Set-Cookie for one of those names,
    one that sets any tagged name, and any Clear-Site-Data are dropped from the
    response, an HttpOnly Set-Cookie (or one of a name the request carried
    under `project`'s tag) gets `project`'s tag (services.owner_set_cookie), every
    other Set-Cookie passes. A lane with no `project` (the Research tab's)
    tags nothing and passes no tagged cookie.
    `forward` (exported-port tabs only — see origin_proxy_handler) REPLACES
    those request headers upstream; None replaces none.
    `project`/`frame_origin`: the origin's sentinel or project and the webui
    page's origin — only the shared-Aldine origin's CSP is rewritten
    (_aldine_frame_ancestors); every other origin's headers pass as before.
    The Research tab's lanes (_proxy_research) also pass: `drop`, the request
    headers left out (the cookie-less set for the viewer and a reader);
    `connector`, a reader's socket; `connect_timeout`, the bound on making the
    connection; and `unreachable`, an async callable answering instead of the
    502 when the connection could not be made at all — never once it was made,
    so no byte of the request ever went anywhere before it is called."""
    headers_in = _filter_headers(request.headers, drop)
    # Built from what the lane kept (the viewer and reader lanes drop every
    # cookie, and must not get one back).
    keep_gitea = project == GITEA_ORIGIN_KEY
    cookies = headers_in.popall("Cookie", [])
    own_names: frozenset[str] = frozenset()
    if cookies:
        mine, own_names = services.owner_cookie_header(
            "; ".join(cookies), PUBLISHED_PORT, project)
        kept = (services.strip_cookie_header(mine, keep_gitea)
                if mine is not None else None)
        if kept is not None:
            headers_in["Cookie"] = kept
    for k, v in (forward or {}).items():
        headers_in[k] = v

    # Stream the body upstream rather than buffering — code-server's
    # editor saves (an .ipynb, a large prose file) need to flow through
    # without an intermediate read into memory. A request the browser sent
    # without a body (GET/HEAD, a bare DELETE) goes upstream without one:
    # passing the empty stream would make aiohttp send an empty chunked body
    # typed application/octet-stream, which some apps refuse (Aldine: 415).
    data = request.content if request.body_exists else None

    # No request timeout — code-server's WS workbench traffic and long polls
    # need to live as long as the user holds the tab. Connection close is
    # the source of truth for "done", not a wall clock.
    timeout = ClientTimeout(total=None, sock_read=None, connect=connect_timeout)
    # Whether the connection to the upstream was made: aiohttp sends nothing
    # of the request before it is, so `unreachable` is taken only while this
    # stays empty. A fresh session per request makes a fresh connection.
    made: list[bool] = []

    async def _connected(_session, _ctx, _params) -> None:
        made.append(True)

    trace = TraceConfig()
    trace.on_connection_create_end.append(_connected)
    async with ClientSession(timeout=timeout, auto_decompress=False,
                             connector=connector, trace_configs=[trace]) as sess:
        # A down/unreachable upstream (e.g. the gitea iframe when gitea isn't
        # enabled) raises ClientError out of `sess.request` — return a clean 502
        # instead of aiohttp's generic 500 ("Server got itself in trouble"), the
        # exact shape _proxy_ws already uses. The Gitea sub-tab gates on
        # gitea.running before it ever loads the iframe, so this is the backstop.
        try:
            req_ctx = sess.request(
                request.method,
                upstream_url,
                headers=headers_in,
                data=data,
                allow_redirects=False,
            )
            upstream_resp = await req_ctx.__aenter__()
        except Exception as e:                       # mirror _proxy_ws's connect guard
            if unreachable is None or made:
                return web.Response(status=502, text=f"upstream unreachable: {e}")
            req_ctx = None
        if req_ctx is not None:
            try:
                passed = _filter_headers(upstream_resp.headers, RESPONSE_DROP_HEADERS)
                # Rebuilt pair by pair: several allowed Set-Cookie all survive.
                # The sign-in block runs first, on the untagged name; then the
                # owner's tag (services.owner_set_cookie, None = dropped).
                rebuilt = []
                for k, v in passed.items():
                    if k.lower() == "set-cookie":
                        if services.set_cookie_blocked(v, keep_gitea):
                            continue
                        v = services.owner_set_cookie(v, PUBLISHED_PORT,
                                                      project, own_names)
                        if v is None:
                            continue
                    rebuilt.append((k, v))
                passed = CIMultiDict(rebuilt)
                headers_out = _aldine_frame_ancestors(project, passed, frame_origin)
                response = web.StreamResponse(
                    status=upstream_resp.status,
                    reason=upstream_resp.reason,
                    headers=headers_out,
                )
                await response.prepare(request)
                async for chunk in upstream_resp.content.iter_any():
                    if not chunk:
                        break
                    await response.write(chunk)
                await response.write_eof()
                return response
            finally:
                await req_ctx.__aexit__(None, None, None)
    # The connection was never made: the caller's other lane answers.
    return await unreachable()


def _reader_socket_fd(project: str) -> int | None:
    """An O_PATH descriptor of `project`'s reader socket in the readers'
    volume, or None when there is none to connect to. A reader writes its own
    folder of the volume, so nothing there is followed: the project's folder
    and the socket are each opened O_NOFOLLOW from the level above (a link in
    either place is opened as the link itself, or refused), and what was
    opened must be a socket. The caller connects through /proc/self/fd/<n>,
    which names exactly this file, and closes the descriptor."""
    if not PROJECT_NAME_RE.match(project):
        return None
    flags = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        top = os.open(TRACK_READERS_DIR, os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        folder = os.open(project, flags | os.O_DIRECTORY, dir_fd=top)
    except OSError:
        return None
    finally:
        os.close(top)
    try:
        fd = os.open(TRACK_READER_SOCKET_NAME, flags, dir_fd=folder)
    except OSError:
        return None
    finally:
        os.close(folder)
    try:
        is_socket = stat.S_ISSOCK(os.fstat(fd).st_mode)
    except OSError:
        is_socket = False
    if not is_socket:
        os.close(fd)
        return None
    return fd


async def _proxy_research(request: web.Request, project: str,
                          tail: str) -> web.StreamResponse:
    """The Research tab of `project`, split by path. The page's reads
    (`api/…`) and its buttons' `call` go to the project's tracking service,
    the connection bounded by TCP_PROBE_TIMEOUT_SECONDS; only when that
    connection cannot be made do they go to the reader of its stopped record,
    through the reader's socket; when that fails too, the browser gets the
    proxy's 502. Every other path is the page's files, from the shared
    viewer. Whether the project runs is never read from its files: the failed
    connection is the signal. The viewer and the reader get no cookie."""
    is_ws = request.headers.get("Upgrade", "").lower() == "websocket"
    port = int(services.SERVICES[RESEARCH_SERVICE_ID]["default_port"])
    if is_ws or not (tail.startswith(RESEARCH_DATA_PREFIX) or tail == RESEARCH_CALL_PATH):
        scheme = "ws" if is_ws else "http"
        viewer_url = _upstream_url(request, scheme, RESEARCH_VIEWER_HOST, port)
        if is_ws:
            return await _proxy_ws(request, viewer_url)
        return await _proxy_http(request, viewer_url, drop=RESEARCH_DROP_HEADERS)

    async def to_reader() -> web.StreamResponse:
        fd = _reader_socket_fd(project)
        if fd is None:
            return web.Response(status=502, text="upstream unreachable: "
                                "the project's service and its record's reader")
        try:
            return await _proxy_http(
                request, _upstream_url(request, "http", "localhost"),
                drop=RESEARCH_DROP_HEADERS,
                connector=UnixConnector(path=f"/proc/self/fd/{fd}"))
        finally:
            os.close(fd)

    return await _proxy_http(
        request,
        _upstream_url(request, "http", f"{PROJECT_CONTAINER_PREFIX}{project}", port),
        connect_timeout=TCP_PROBE_TIMEOUT_SECONDS, unreachable=to_reader)


def _resolve_origin_upstream_port(project: str, service_id: str) -> int | None:
    """Re-derive the UPSTREAM port for an origin request from the live
    registries — never from the ORIGIN_PORTS table, which stores only the
    identity key. Per-request and uncached (the SSRF membership discipline
    carried over from the retired path proxy): a removed box or exported
    port stops proxying on the very next request, and no client-supplied or
    persisted value ever picks the upstream."""
    svc = services.get(service_id)
    if svc is not None:
        return int(svc.get("default_port", 0)) or None
    if service_id.startswith(services.BOX_EDITOR_ID_PREFIX):
        # Box editor: the box must still exist with the editor enabled; its
        # editor_port is published onto the project container's netns (rs_sandbox.py).
        name = service_id[len(services.BOX_EDITOR_ID_PREFIX):]
        entry = _read_project_extensions(project).get(name)
        if (entry and entry.get("kind") == "sandbox"
                and entry.get("editor") and entry.get("editor_port")):
            return int(entry["editor_port"])
        return None
    if service_id.startswith(services.EXPORTED_PORT_ID_PREFIX):
        # Exported-port tab: membership gate against the project's registry,
        # re-read per request. Parse defensively — non-digit/unregistered
        # falls through to None, never an exception.
        raw = service_id[len(services.EXPORTED_PORT_ID_PREFIX):]
        # Pass-through claims are NOT page tabs: excluding them keeps a stale
        # ORIGIN_PORTS slot from ever resolving a claim's project-side port as
        # an embedded page (the claims' own lane is the raw relay below).
        registered = {int(e["port"]) for e in _read_exported_ports(project)
                      if not e.get("passthrough")}
        if raw.isdigit() and int(raw) in registered:
            return int(raw)
        # A detected app (STAGE_AUTO_PORTS) the operator opened.
        if raw.isdigit() and _detected_admits(project, int(raw)):
            return int(raw)
        return None
    return None


def _passthrough_rows() -> list[tuple[str, dict]]:
    """(project, entry) for every pass-through claim on disk, in project-name
    order. Scans EVERY project registry per call, uncached (the SSRF membership
    discipline: a removed claim stops relaying on the very next connection, and
    no client byte ever picks the destination — the arrival port is the only
    routing key). Box-bearing rows are never claims: the verb refuses the
    combination, and a hand-crafted row is skipped here exactly like the
    reconcile skips it. Costs one pass over the rows; nothing here expands a
    claim's count."""
    rows: list[tuple[str, dict]] = []
    try:
        names = sorted(d.name for d in PROJECTS_ROOT.iterdir() if d.is_dir())
    except OSError:
        return []
    for name in names:
        if _project_workspace(name) is None:
            continue
        for e in _read_exported_ports(name):
            if not e.get("passthrough") or e.get("box"):
                continue
            rows.append((name, e))
    return rows


def _passthrough_member(name: str, e: dict, host_port: int) -> dict:
    """The claim record for one host port of a claim's span."""
    return {"project": name, "port": e["port"] + (host_port - e["host_port"]),
            "label": e["label"], "host_port": e["host_port"],
            "count": e.get("count", 1)}


def _passthrough_claim_for(arrival: int) -> dict | None:
    """The claim covering host port ``arrival``, or None when no claim covers
    it or two do (ambiguous ⇒ the relay refuses — fail closed). The relay's
    per-connection lookup: ONE arithmetic pass over the rows, so its cost never
    grows with a claim's count, however the file was written."""
    found: dict | None = None
    for name, e in _passthrough_rows():
        hp = e["host_port"]
        if hp <= arrival <= hp + e.get("count", 1) - 1:
            if found is not None:
                return None                    # duplicate ⇒ ambiguous ⇒ refuse
            found = _passthrough_member(name, e, arrival)
    return found


def _passthrough_claims() -> dict[int, dict | None]:
    """host_port → claim {project, port, label, host_port, count} for every
    host port a pass-through claim on disk covers, or None where two claims
    cover the same host port (ambiguous). The Management listing's map (the
    relay itself resolves one port with _passthrough_claim_for). Built by a
    boundary sweep, never by expanding each claim: every claim adds
    (+1 coverage, +its index) at its first host port and takes them back one
    past its last, so a segment covered once maps to the one claim whose index
    the running sum holds, and a segment covered twice or more maps to None.
    Cost: one sort of the boundaries plus one entry per covered host port,
    which the readers' 1-65535 span bound caps."""
    rows = _passthrough_rows()
    edges: dict[int, list[int]] = {}
    for idx, (_name, e) in enumerate(rows):
        lo, hi = e["host_port"], e["host_port"] + e.get("count", 1)
        edges.setdefault(lo, [0, 0])
        edges.setdefault(hi, [0, 0])
        edges[lo][0] += 1
        edges[lo][1] += idx
        edges[hi][0] -= 1
        edges[hi][1] -= idx
    claims: dict[int, dict | None] = {}
    cover = idx_sum = 0
    keys = sorted(edges)
    for k, nxt in zip(keys, keys[1:]):
        cover += edges[k][0]
        idx_sum += edges[k][1]
        if cover == 1:
            name, e = rows[idx_sum]
            for hp in range(k, nxt):
                claims[hp] = _passthrough_member(name, e, hp)
        elif cover > 1:
            for hp in range(k, nxt):
                claims[hp] = None
    return claims


async def _pt_pump(reader: asyncio.StreamReader,
                   writer: asyncio.StreamWriter) -> None:
    """One-direction byte pump for the pass-through relay (the webui image
    cannot import cli/rs_loopback_fwd.py — this is its small twin). 64 KiB is
    read granularity, not a cap — the OS enforces its own socket bounds."""
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except OSError:
            pass


# Callers from inside a project are refused on every port (B281). The webui is
# attached to every project network (it reaches the project containers there) but
# listens only on its router-network address and loopback; a project whose
# root can add a route still reaches that address through its own network,
# because Linux accepts a packet for any of its addresses on any interface.
# The browser's cookies leak to a pass-through program, so such a caller could
# replay the operator's sign-ins. The operator's traffic always arrives over
# the router network (from docker's proxy, or with its real address), so the
# kernel answers it from the listen address; a project's traffic is answered
# from the webui's address on that project's network. The text reaches a
# browser only from inside a project; it names no command.
PROJECT_CALLER_REFUSED_TEXT = "Not available from inside a project."


def _from_project(peer: str | None, listen_host: str) -> bool:
    """True when the connection from `peer` must be refused: the kernel would
    answer it from an address that is neither the listen address nor loopback,
    i.e. the peer sits on another network the webui is attached to (a project
    network, the Research viewer's). A failed lookup (no route, no peer) and
    any non-IPv4 peer (the webui has no IPv6 listener) count as refused."""
    try:
        if ipaddress.ip_address(peer).version != 4:
            return True
        # A UDP connect sends nothing: it only picks the route and the source
        # address, the lookup services.listen_address makes too.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((peer, services.LISTEN_PROBE_PORT))
            src = s.getsockname()[0]
    except (OSError, ValueError):
        return True
    return not (src == listen_host or ipaddress.ip_address(src).is_loopback)


def _project_caller_guard(listen_host: str):
    """The middleware of the main app and of the origin app: a request from
    inside a project gets a 403 before any handler, websockets included."""
    @web.middleware
    async def guard(request: web.Request, handler):
        peer = request.transport.get_extra_info("peername") if request.transport else None
        if _from_project(peer[0] if peer else None, listen_host):
            return web.Response(status=403, text=PROJECT_CALLER_REFUSED_TEXT)
        return await handler(request)
    return guard


async def passthrough_conn_handler(reader: asyncio.StreamReader,
                                   writer: asyncio.StreamWriter,
                                   listen_host: str) -> None:
    """Raw-TCP pass-through (STAGE_PASSTHROUGH_PORTS): forward the connection
    UNTOUCHED to the claiming project's container at the mapped project-side
    port. Deliberately NO cookie/session gate (raw TLS cannot carry one — the
    claim dialog warns that the app's own auth is the only lock), no origin
    check (this is not HTTP), and no payload logging. The arrival port is the
    ONLY routing key; the claim table is re-read per connection (uncached), and
    an unclaimed or ambiguous port, or a caller from inside a project (B281),
    closes with ZERO bytes written."""
    peer = writer.get_extra_info("peername")
    if _from_project(peer[0] if peer else None, listen_host):
        writer.close()
        return
    sock = writer.get_extra_info("sockname")
    arrival = int(sock[1]) if sock else 0
    claim = _passthrough_claim_for(arrival)
    if not claim:
        writer.close()
        return
    try:
        up_reader, up_writer = await asyncio.wait_for(
            asyncio.open_connection(
                f"{PROJECT_CONTAINER_PREFIX}{claim['project']}", claim["port"]),
            TCP_PROBE_TIMEOUT_SECONDS)
    except (OSError, asyncio.TimeoutError):
        writer.close()
        return
    await asyncio.gather(_pt_pump(reader, up_writer),
                         _pt_pump(up_reader, writer))


async def _research_terminal(request: web.Request, project: str,
                             tail: str) -> web.StreamResponse:
    """`rs-terminal…` on a Research tab's address (the cookie gate already
    ran): the terminal page and its files from the webui's static folder,
    looked up in the fixed RS_TERMINAL_FILES table, or the terminal's
    websocket at `rs-terminal/socket`. Anything else under the prefix is a
    404; it never reaches the viewer."""
    if tail == RS_TERMINAL_PREFIX:
        return web.Response(status=302,
                            headers={"Location": f"/{RS_TERMINAL_PREFIX}/"})
    rest = tail[len(RS_TERMINAL_PREFIX) + 1:]
    if rest == RS_TERMINAL_SOCKET:
        if request.headers.get("Upgrade", "").lower() != "websocket":
            return web.Response(status=400, text="websocket required")
        return await _research_terminal_socket(request, project)
    entry = RS_TERMINAL_FILES.get(rest)
    if entry is None:
        return web.Response(status=404, text="not found")
    if request.method != "GET":
        return web.Response(status=405, text="method not allowed",
                            headers={"Allow": "GET"})
    name, content_type = entry
    path = STATIC_DIR / name
    # FileResponse 500s on a missing file (aiohttp 3.9.5 lets the stat error
    # out of prepare), so look first: a file not in this image is a 404.
    try:
        st = path.stat()
    except OSError:
        return web.Response(status=404, text="not found")
    if not stat.S_ISREG(st.st_mode):
        return web.Response(status=404, text="not found")
    return web.FileResponse(path, headers={"Content-Type": content_type,
                                           "Cache-Control": "no-cache"})


async def _research_terminal_socket(request: web.Request,
                                    project: str) -> web.StreamResponse:
    """The Research tab's terminal: the Terminal tab's own session (the
    project terminal's command, which joins the project's byobu session) over the
    SSH sign-in the webui stored for the project (PROJECT_SSH); the browser
    on this address sends no credentials.

    Admitted only from a page on this very address (Origin is exactly
    https://<the Host header>): the session cookie is host-keyed and
    port-blind, so a page on any other port of this host would send it too,
    and a websocket has no CORS to stop it.

    Protocol: the browser's first message is `{"type":"connect","rows":N,
    "cols":N}`. With no stored sign-in the answer is `{"type":"error","msg":
    RS_TERMINAL_NO_SIGN_IN}` and the socket closes; otherwise the rest is
    /ws's (_ssh_bridge)."""
    if request.headers.get("Origin", "") != "https://" + request.host:
        return web.Response(status=403, text="Origin rejected")

    ws = web.WebSocketResponse(heartbeat=TERMINAL_WS_HEARTBEAT_SECONDS)
    await ws.prepare(request)

    try:
        first = await asyncio.wait_for(ws.receive(),
                                       timeout=TERMINAL_CONNECT_WAIT_SECONDS)
    except asyncio.TimeoutError:
        await ws.close()
        return ws

    if first.type != WSMsgType.TEXT:
        await ws.send_json({"type": "error", "msg": "expected JSON connect message"})
        await ws.close()
        return ws

    try:
        connect = json.loads(first.data)
    except json.JSONDecodeError:
        await ws.send_json({"type": "error", "msg": "invalid JSON"})
        await ws.close()
        return ws

    if not isinstance(connect, dict) or connect.get("type") != "connect":
        await ws.send_json({"type": "error", "msg": "first message must be type=connect"})
        await ws.close()
        return ws

    try:
        rows = int(connect.get("rows", 24))
        cols = int(connect.get("cols", 80))
    except (TypeError, ValueError):
        await ws.send_json({"type": "error", "msg": "rows and cols must be numbers"})
        await ws.close()
        return ws

    creds = PROJECT_SSH.get(project)
    if creds is None:
        await ws.send_json({"type": "error", "msg": RS_TERMINAL_NO_SIGN_IN})
        await ws.close()
        return ws

    await _ssh_bridge(ws, host=creds["host"], port=creds["port"],
                      username=creds["username"], password=creds["password"],
                      command=services.SERVICES["supervisor"]["command"],
                      image_command=services.save_image_command("supervisor"),
                      rows=rows, cols=cols)
    return ws


async def origin_proxy_handler(request: web.Request) -> web.StreamResponse:
    """Catch-all for the per-editor origin ports (ORIGIN_PORT_LO..HI): resolve
    WHICH container this port serves from the allocation table, gate on the
    project's session cookie (host-keyed and port-blind, so the /session mint
    on the root origin reaches us for free; its name carries this webui's
    published port, so another webui's cookie for the same project is never
    read here — B73), pass a change or a websocket on only from the tab's own
    page (from_own_page; the cookie does not say which page sent it),
    re-derive the upstream from the live registries, and reverse-proxy at
    PORT-ROOT — no path prefix, no strip, which is code-server's native
    deployment shape."""
    sock = request.transport.get_extra_info("sockname") if request.transport else None
    arrival_port = int(sock[1]) if sock else 0
    entry = ORIGIN_PORTS.get(arrival_port)
    if entry is None:
        return web.Response(status=404, text="no editor assigned to this port")
    project, service_id = entry["project"], entry["service"]

    if not _project_session(request, project):
        return web.Response(status=401, text="session required")

    is_ws = (request.headers.get("Upgrade", "").lower() == "websocket")
    if ((is_ws or request.method not in ("GET", "HEAD", "OPTIONS"))
            and not from_own_page(request)):
        return web.Response(
            status=403, text="This request came from another page, so it was "
                             "not passed on to this tab.")

    if project == GITEA_ORIGIN_KEY:
        # The shared-gitea admission (STAGE_DEV_GITEA S3): a FIXED non-project
        # upstream — constants only, no client value can ever pick it (the
        # _resolve_origin_upstream_port discipline, by construction). The
        # cookie gate above already ran against the sentinel-named cookie
        # minted by the Management-anchored /broker/dev/gitea-session.
        upstream_host: str = GITEA_UPSTREAM_HOST
        upstream_port: int | None = GITEA_UPSTREAM_PORT
    elif project == ALDINE_ORIGIN_KEY:
        # The shared-Aldine admission: the same fixed-upstream discipline,
        # behind the sentinel cookie /broker/aldine/session mints. Aldine
        # builds its live-editing socket URL from the browser's own address
        # (wss://<location.host>/collab), so it needs no forwarded Host/Proto.
        upstream_host = ALDINE_UPSTREAM_HOST
        upstream_port = ALDINE_UPSTREAM_PORT
    elif service_id == RESEARCH_SERVICE_ID:
        # A project's Research tab: its page's files from the shared viewer,
        # its reads and calls from the project, or from its stopped record's
        # reader (_proxy_research). Nothing here asks the broker. The one
        # path prefix the webui answers itself is the tab's own terminal.
        tail = request.match_info.get("tail", "")
        if tail == RS_TERMINAL_PREFIX or tail.startswith(RS_TERMINAL_PREFIX + "/"):
            return await _research_terminal(request, project, tail)
        return await _proxy_research(request, project, tail)
    else:
        upstream_port = _resolve_origin_upstream_port(project, service_id)
        if upstream_port is None:
            return web.Response(
                status=404, text=f"unknown http service {service_id!r}")
        upstream_host = f"{PROJECT_CONTAINER_PREFIX}{project}"

    upstream_url = _upstream_url(request, "ws" if is_ws else "http",
                                 upstream_host, upstream_port)

    # An exported-port tab is the operator's own app, so it sees the address
    # the browser actually used, the way a standard reverse proxy presents it:
    # Host = <webui host>:<origin port>, and X-Forwarded-Proto = https (the
    # origin ports only ever serve TLS). Apps that admit only their declared
    # public URL (OpenKnowledge's --external-url) match on the Host, and build
    # their own links and websocket URLs (wss://, not a mixed-content ws://)
    # from the scheme. Every other lane (the gitea sentinel, code-server, the
    # reader, box editors) keeps the URL-derived internal Host and has no
    # forwarding header added — untouched.
    browser_host = request.headers.get("Host")
    forward = ({"Host": browser_host, "X-Forwarded-Proto": "https"}
               if browser_host and project not in SHARED_ORIGIN_KEYS
               and service_id.startswith(services.EXPORTED_PORT_ID_PREFIX)
               else None)

    if is_ws:
        return await _proxy_ws(request, upstream_url, forward)
    # The page that frames every tab: this webui, at the host the browser used
    # and the port it publishes (the Aldine origin's CSP names it).
    frame_origin = f"https://{_request_host(request)}:{PUBLISHED_PORT}"
    return await _proxy_http(request, upstream_url, forward,
                             project=project, frame_origin=frame_origin)


async def index_handler(request: web.Request) -> web.Response:
    # CSP as a computed response header (replaces the old index.html meta):
    # the frame-src must name the host the browser used — a meta tag can't
    # vary per request, and header+meta would INTERSECT (most-restrictive
    # wins), so the meta is gone. `https://<host>:*` (port wildcard, valid
    # CSP) admits the per-editor origin ports; 'self' compensates for
    # frame-src no longer falling back to default-src.
    csp = (
        "default-src 'self'; "
        "connect-src 'self' ws: wss:; "
        "style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; "
        "object-src 'none'; "
        "base-uri 'self'; "
        f"frame-src 'self' https://{_request_host(request)}:*"
    )
    return web.FileResponse(
        STATIC_DIR / "index.html",
        headers={"Content-Security-Policy": csp, "Cache-Control": "no-cache"},
    )


async def static_no_cache(request: web.Request, response: web.StreamResponse) -> None:
    """on_response_prepare hook of the root app: the browser asks again for a
    /static/ file before it uses its copy (304 when unchanged), so an updated
    web UI shows at the next load. The origin ports' app does not carry it:
    what a project serves keeps its own headers."""
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"


# --- the installable app and its offline library -----------------------------
# Static product files served at the root, not under /static: the manifest
# (the browser fetches it without cookies), the service worker (its address
# sets its scope, so /sw.js covers the whole site), and the offline library's
# page with its script and style (an installed app opens on it with no
# network). None is session-gated: they hold no state, only the product's own
# files. index_handler's `default-src 'self'` already admits the manifest and
# the worker (manifest-src and worker-src fall back to it).
# Path → (file under STATIC_DIR, Content-Type).
APP_FILES = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/offline.html": ("offline.html", "text/html; charset=utf-8"),
    "/offline.js": ("offline.js", "text/javascript; charset=utf-8"),
    "/offline.css": ("offline.css", "text/css; charset=utf-8"),
}
# The app's icons (STATIC_DIR/icons), by name; no other name is served.
APP_ICONS = frozenset({"rs-192.png", "rs-512.png"})
# The library page loads only its own files and talks only to this web UI.
OFFLINE_LIBRARY_CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; "
                       "img-src 'self'; connect-src 'self'; object-src 'none'; "
                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


async def app_file_handler(request: web.Request) -> web.Response:
    """GET one of APP_FILES, by the request's path. The worker is always
    revalidated (`no-cache`), so a new RS's worker replaces the old one; the
    library page carries its own policy."""
    name, ctype = APP_FILES[request.path]
    headers = {"Content-Type": ctype, "X-Content-Type-Options": "nosniff"}
    if name == "sw.js":
        headers["Cache-Control"] = "no-cache"
    if name == "offline.html":
        headers["Content-Security-Policy"] = OFFLINE_LIBRARY_CSP
    return web.Response(body=(STATIC_DIR / name).read_bytes(), headers=headers)


async def app_icon_handler(request: web.Request) -> web.Response:
    """GET /icons/{name} — one of APP_ICONS, else 404."""
    name = request.match_info.get("name", "")
    if name not in APP_ICONS:
        raise web.HTTPNotFound()
    return web.Response(body=(STATIC_DIR / "icons" / name).read_bytes(), headers={
        "Content-Type": "image/png", "X-Content-Type-Options": "nosniff"})


def cert_covers_bind(cert_path: Path, bind: str) -> bool:
    """Check whether the existing cert's SAN already includes `bind`."""
    if not cert_path.exists():
        return False
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value
    except Exception:
        return False
    try:
        bind_ip = ipaddress.ip_address(bind)
        return any(
            isinstance(e, x509.IPAddress) and e.value == bind_ip for e in san
        )
    except ValueError:
        return any(isinstance(e, x509.DNSName) and e.value == bind for e in san)


def cert_not_after(cert_path: Path) -> datetime | None:
    """The certificate's notAfter (aware UTC), or None when it cannot be read."""
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    except Exception:
        return None
    after = getattr(cert, "not_valid_after_utc", None)
    if after is None:
        after = cert.not_valid_after   # older cryptography: naive UTC
    return after


def generate_self_signed(cert_path: Path, key_path: Path, bind: str) -> None:
    """Write a fresh self-signed cert+key covering localhost and `bind`."""
    log.info(f"Generating self-signed TLS cert at {cert_path} (bind={bind})")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "rs-webui")])

    san_entries = [
        x509.DNSName("localhost"),
        x509.DNSName("rs-webui"),
        x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
        x509.IPAddress(ipaddress.IPv6Address("::1")),
    ]
    try:
        bind_ip = ipaddress.ip_address(bind)
        if not any(isinstance(e, x509.IPAddress) and e.value == bind_ip
                   for e in san_entries):
            san_entries.append(x509.IPAddress(bind_ip))
    except ValueError:
        if bind not in ("localhost", "rs-webui"):
            san_entries.append(x509.DNSName(bind))

    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(private_key=key, algorithm=hashes.SHA256()))

    cert_path.parent.mkdir(parents=True, exist_ok=True)
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    cert_path.chmod(0o644)
    key_path.chmod(0o600)


def ensure_tls(cert_path: Path, key_path: Path, bind: str) -> ssl.SSLContext:
    # `.custom` marker — written by `research webui cert-tailscale` (and any
    # future cert helpers) — opts out of the auto-regenerate path. The
    # user-provided cert's SAN may not cover `bind` (e.g. cert covers an FQDN,
    # WEBUI_BIND is the IP the FQDN resolves to), and that's a valid
    # configuration: the browser sees the trusted cert when accessing via
    # the FQDN, which is the URL the user actually navigates to.
    # A custom cert is never replaced here, even when it has expired: falling
    # back to self-signed would swap a trusted-but-expired cert for an
    # untrusted one and destroy the operator's marker. Renewal is the machine's
    # job, where Tailscale runs (`research.py start` and `research.py webui
    # cert-tailscale` hand over a newer cert); this log says when it is overdue.
    present = cert_path.exists() and key_path.exists()
    expiry = services.cert_expiry_state(
        cert_not_after(cert_path) if present else None, datetime.now(timezone.utc))
    custom = cert_path.parent / ".custom"
    if custom.exists():
        provider = custom.read_text().strip() or "user-supplied"
        log.info(f"using {provider} cert (skipping self-signed regen)")
        if not present:
            log.error(
                f".custom marker present but cert/key missing at "
                f"{cert_path.parent} — falling back to self-signed")
            generate_self_signed(cert_path, key_path, bind)
        elif expiry in ("expired", "renew-due"):
            after = cert_not_after(cert_path)
            when = after.strftime("%Y-%m-%d %H:%M UTC") if after else "unknown"
            remedy = ("run `python3 research.py webui cert-tailscale` in RS's "
                      "checkout on the machine"
                      if provider.startswith("tailscale:")
                      else "replace the certificate in the webui's TLS volume")
            if expiry == "expired":
                log.error(f"the {provider} certificate EXPIRED on {when}; "
                          f"browsers refuse it — {remedy}")
            else:
                log.warning(f"the {provider} certificate expires on {when}, "
                            f"within {services.CERT_RENEW_BEFORE.days} days — {remedy}")
    else:
        reason = services.self_signed_regen_reason(
            present, present and cert_covers_bind(cert_path, bind), expiry)
        if reason:
            log.info(f"regenerating the self-signed certificate: {reason}")
            generate_self_signed(cert_path, key_path, bind)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


def refresh_tls(ctx: ssl.SSLContext, served: bytes, cert_path: Path,
                key_path: Path, bind: str) -> bytes:
    """Load the certificate files into the live `ctx` when they are not the
    `served` certificate any more, after ensure_tls has regenerated a
    self-signed one that is due. New connections get the new certificate, open
    ones stay. Returns the certificate served from now on: the old one when the
    new files cannot be used."""
    try:
        if (cert_path.parent / ".custom").exists():
            # Missing files are an error here, never ensure_tls's fallback to
            # self-signed: the supplied certificate is still being served. The
            # read also names the file, which load_cert_chain's error does not.
            cert_path.read_bytes()
            key_path.read_bytes()
        # Loads the files into a context of its own first: a load that fails
        # half-way leaves its context without a usable key.
        ensure_tls(cert_path, key_path, bind)
        pem = cert_path.read_bytes()
        if pem != served:
            ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
            log.info("the new TLS certificate is in use")
        return pem
    except (OSError, ValueError) as e:      # ssl.SSLError is an OSError
        log.error(f"the new TLS certificate could not be loaded, the previous "
                  f"one stays in use: {e}")
        return served


def main() -> None:
    try:
        listen_host = services.listen_address(os.environ.get("WEBUI_LISTEN_SUBNET", ""))
    except ValueError as e:
        # Bootstrap tier: the webui cannot start, so no browser surface exists
        # to show this; the container restart-loops with the remedy in its log.
        log.error(f"cannot choose the listen address: {e}; restart the webui "
                  f"with `research webui start`, which passes the router "
                  f"network's subnet")
        raise SystemExit(1)
    cert_path = TLS_DIR / "cert.pem"
    key_path = TLS_DIR / "key.pem"

    # client_max_size=0 disables aiohttp's default 1 MiB request-body cap.
    # The default would silently reject realistic uploads (saving an .ipynb,
    # writing a large file from code-server's editor). This webui is single-
    # user behind self-signed TLS on a user-chosen bind, so the DoS posture
    # the cap was protecting against doesn't apply. Upstream services
    # (code-server, future jupyter) impose their own bounds.
    # Every listener refuses a caller from inside a project (B281).
    app = web.Application(client_max_size=0,
                          middlewares=[_project_caller_guard(listen_host)])
    app.router.add_get("/", index_handler)
    for path in APP_FILES:
        app.router.add_get(path, app_file_handler)
    app.router.add_get("/icons/{name}", app_icon_handler)
    app.router.add_get("/probe", probe_handler)
    app.router.add_get("/services", services_handler)
    app.router.add_get("/services/{project}", project_services_handler)
    app.router.add_get("/projects/status", projects_status_handler)
    app.router.add_get("/projects/disk", projects_disk_handler)
    app.router.add_post("/session/{project}", session_handler)
    # Broker relay (management lifecycle) — login-gated; no docker socket.
    app.router.add_post("/broker/login", broker_login_handler)
    app.router.add_post("/broker/logout", broker_logout_handler)
    app.router.add_get("/broker/projects", broker_projects_handler)
    app.router.add_get("/broker/host-stats", broker_host_stats_handler)
    app.router.add_get("/broker/activity", broker_activity_handler)
    app.router.add_get("/broker/usage", broker_usage_handler)
    app.router.add_get("/broker/lifecycle", broker_lifecycle_handler)
    app.router.add_get("/broker/software/active", broker_software_active_handler)
    app.router.add_get("/broker/workflows", broker_workflows_handler)
    app.router.add_get("/broker/models", broker_models_handler)
    app.router.add_get("/broker/working-modes", broker_working_modes_handler)
    app.router.add_get("/broker/test-policies", broker_test_policies_handler)
    app.router.add_post("/broker/models/default", broker_models_default_handler)
    app.router.add_get("/broker/settings", broker_settings_handler)
    app.router.add_post("/broker/settings", broker_settings_set_handler)
    app.router.add_get("/broker/mcp/servers", broker_mcp_servers_handler)
    for _action in _MCP_SERVER_ACTIONS:
        app.router.add_post(f"/broker/mcp/servers/{_action}",
                            _mcp_server_action_handler(_action))
    for _action in _MCP_RUN_ACTIONS:
        app.router.add_post(f"/broker/mcp/run/{_action}",
                            _mcp_run_action_handler(_action))
    app.router.add_get("/broker/styles", broker_styles_handler)
    for _action in _STYLE_ACTIONS:
        app.router.add_post(f"/broker/styles/{_action}", _style_action_handler(_action))
    app.router.add_get("/broker/skills", broker_skills_handler)
    for _action in _SKILL_ACTIONS:
        app.router.add_post(f"/broker/skills/{_action}",
                            _mcp_server_action_handler(
                                _action, _SKILL_ACTIONS,
                                "this skill is too long to save from the browser"))
    app.router.add_get("/broker/mcp/wiring", broker_mcp_wiring_handler)
    for _action in _MCP_WIRING_ACTIONS:
        app.router.add_post(f"/broker/mcp/{_action}",
                            _mcp_server_action_handler(_action, _MCP_WIRING_ACTIONS))
    app.router.add_get("/broker/aldine", broker_aldine_status_handler)
    app.router.add_post("/broker/aldine/off", broker_aldine_off_handler)
    app.router.add_post("/broker/aldine/session", broker_aldine_session_handler)
    app.router.add_post("/broker/research/session", broker_research_session_handler)
    app.router.add_post("/broker/research/reader", broker_research_reader_handler)
    app.router.add_get("/broker/offline/{project}", broker_offline_handler)
    app.router.add_get("/broker/accounts", broker_accounts_handler)
    app.router.add_get("/broker/accounts/providers", broker_account_providers_handler)
    app.router.add_post("/broker/accounts/login", broker_account_login_handler)
    app.router.add_post("/broker/accounts/set",
                        _search_fields_post("account_set", _ACCOUNT_SET_FIELDS))
    app.router.add_post("/broker/accounts/at-once",
                        _search_fields_post("account_at_once", _ACCOUNT_AT_ONCE_FIELDS))
    app.router.add_post("/broker/accounts/remove",
                        _search_fields_post("account_remove", _ACCOUNT_REMOVE_FIELDS))
    app.router.add_post("/broker/accounts/resume",
                        _search_fields_post("account_resume", _ACCOUNT_RESUME_FIELDS))
    app.router.add_post("/broker/accounts/test",
                        _search_fields_post("account_test", _ACCOUNT_TEST_FIELDS))
    app.router.add_post("/broker/accounts/earlier-delete",
                        _search_plain_post("account_earlier_delete"))
    app.router.add_get("/broker/search", broker_search_status_handler)
    app.router.add_get("/broker/search/settings", broker_search_settings_handler)
    app.router.add_post("/broker/search/settings", broker_search_settings_set_handler)
    app.router.add_post("/broker/search/key",
                        _search_fields_post("search_key_set", _SEARCH_KEY_FIELDS))
    app.router.add_post("/broker/search/key-clear",
                        _search_fields_post("search_key_clear", _SEARCH_KEY_CLEAR_FIELDS))
    app.router.add_get("/broker/search/vpn", broker_search_vpn_handler)
    app.router.add_post("/broker/search/vpn", broker_search_vpn_set_handler)
    app.router.add_post("/broker/search/vpn-clear",
                        _search_fields_post("search_vpn_clear", _SEARCH_VPN_CLEAR_FIELDS))
    app.router.add_post("/broker/search/vpn-order",
                        _search_fields_post("search_vpn_order", _SEARCH_VPN_ORDER_FIELDS))
    app.router.add_post("/broker/runner/off", _search_plain_post("runner_off"))
    app.router.add_post("/broker/search/on", _search_plain_post("search_on"))
    app.router.add_post("/broker/search/off", _search_plain_post("search_off"))
    app.router.add_post("/broker/search/clear", _search_plain_post("search_clear"))
    app.router.add_get("/broker/search/list", broker_search_list_handler)
    app.router.add_get("/broker/search/running", broker_search_running_handler)
    app.router.add_get("/broker/search/view", broker_search_view_handler)
    app.router.add_get("/broker/search/report", broker_search_report_handler)
    app.router.add_post("/broker/search/stop", broker_search_stop_handler)
    app.router.add_post("/broker/search/ask", broker_search_ask_handler)
    app.router.add_get("/broker/search/conversations", broker_search_conversations_handler)
    app.router.add_get("/broker/search/conversation", broker_search_conversation_handler)
    app.router.add_post("/broker/search/conversation/delete",
                        broker_search_conversation_delete_handler)
    app.router.add_post("/broker/search/conversations/clear",
                        _search_plain_post("search_conversations_clear"))
    app.router.add_get("/broker/search/kb", broker_search_kb_handler)
    app.router.add_get("/broker/search/kb/site", broker_search_kb_site_handler)
    app.router.add_post("/broker/search/kb/approve", broker_search_kb_approve_handler)
    app.router.add_post("/broker/search/kb/reject",
                        _search_fields_post("search_kb_reject", _SEARCH_KB_ID_FIELDS))
    app.router.add_post("/broker/search/kb/rule-edit",
                        _search_fields_post("search_kb_rule_edit", _SEARCH_KB_RULE_EDIT_FIELDS))
    app.router.add_post("/broker/search/kb/rule-remove",
                        _search_fields_post("search_kb_rule_remove", _SEARCH_KB_ID_FIELDS))
    app.router.add_post("/broker/search/kb/forget",
                        _search_fields_post("search_kb_forget", _SEARCH_KB_FORGET_FIELDS))
    app.router.add_post("/broker/search/kb/clear", _search_plain_post("search_kb_clear"))
    app.router.add_get("/broker/software", broker_software_handler)
    app.router.add_post("/broker/software/build", broker_build_handler)
    app.router.add_post("/broker/software/refresh-check", broker_refresh_check_handler)
    app.router.add_post("/broker/software/pin-reset", broker_pin_reset_handler)
    app.router.add_post("/broker/project", broker_create_handler)
    # attach is a fixed segment registered before the {action} variable so it
    # routes to the keyring handler, not the start|stop|update|destroy dispatcher
    # (which also rejects "attach" defensively).
    app.router.add_post(
        "/broker/project/{name}/attach", broker_attach_handler)
    # Sandbox-box add/list — the POST .../box fixed segment MUST precede the
    # {action} variable (same shadowing reason as attach: {action} would match
    # the literal "box" first and 400 it). The 6-segment remove + the boxes GET
    # don't collide, but stay grouped here.
    app.router.add_post("/broker/project/{name}/box", broker_box_add_handler)
    app.router.add_post(
        "/broker/project/{name}/box/{box}/remove", broker_box_remove_handler)
    app.router.add_get("/broker/project/{name}/boxes", broker_boxes_handler)
    app.router.add_get(
        "/broker/project/{name}/box-presets", broker_box_presets_handler)
    # Box folders change — a fixed segment, so it too precedes {action}.
    app.router.add_post(
        "/broker/project/{name}/box-folders", broker_box_folders_handler)
    # A box's agent settings (the ⚙ Box agents section) — a fixed segment, so
    # it precedes {action}.
    app.router.add_post(
        "/broker/project/{name}/box-settings", broker_box_settings_handler)
    # The ⚙ Sharing box's project folders — the POST is a fixed segment, so it
    # too precedes {action}.
    app.router.add_get(
        "/broker/project/{name}/folders", broker_project_folders_handler)
    app.router.add_post(
        "/broker/project/{name}/folders", broker_project_folders_handler)
    # The ⚙ Agents box's read (I33 slice 3).
    app.router.add_get(
        "/broker/project/{name}/agents", broker_project_agents_handler)
    app.router.add_get("/broker/allowlist", broker_allowlist_handler)
    app.router.add_get("/broker/project/{name}/blocked", broker_allowlist_blocked_handler)
    # The ⚙ Workflow section's read of the work packages (the planner lock).
    app.router.add_get(
        "/broker/project/{name}/packages", broker_project_packages_handler)
    # Dev-box provision (webui-first B) — a fixed segment that MUST precede the
    # {action} catch-all below (first-match-wins, else "dev-box" is swallowed
    # as an action).
    app.router.add_post(
        "/broker/project/{name}/dev-box", broker_dev_box_handler)
    # Exported ports (STAGE_EXPORTED_PORTS). The specific POSTs MUST precede the
    # `{action}` catch-all below (first-match wins, else `port`/`port-remove` are
    # swallowed as actions).
    app.router.add_get("/broker/project/{name}/ports", broker_ports_handler)
    app.router.add_get("/broker/passthrough", broker_passthrough_handler)
    # The moved-address notice (webui-local; under /broker/ for the cookie path).
    app.router.add_get("/broker/origin-ports/dropped",
                       broker_origin_dropped_handler)
    app.router.add_post("/broker/origin-ports/dropped/dismiss",
                        broker_origin_dropped_dismiss_handler)
    app.router.add_get("/broker/dev", broker_dev_handler)
    app.router.add_get("/broker/dev/commits", broker_dev_commits_handler)
    app.router.add_get("/broker/dev/review-commits",
                       broker_dev_review_commits_handler)
    app.router.add_get("/broker/dev/repo-status", broker_dev_repo_status_handler)
    app.router.add_get("/broker/dev/reviews", broker_dev_reviews_handler)
    app.router.add_get("/broker/dev/review-active", broker_dev_review_active_handler)
    app.router.add_get("/broker/dev/reviewer", broker_dev_reviewer_handler)
    app.router.add_post("/broker/dev/reviewer",
                        _search_fields_post("reviewer_set", _REVIEWER_FIELDS))
    app.router.add_post("/broker/dev/sync", broker_dev_sync_handler)
    app.router.add_post("/broker/dev/active-fork", broker_dev_active_fork_handler)
    app.router.add_post("/broker/dev/fetch-enabled",
                        broker_dev_fetch_enabled_handler)
    app.router.add_post("/broker/dev/gitea-start", broker_dev_gitea_start_handler)
    app.router.add_get("/broker/dev/image", broker_dev_image_handler)
    app.router.add_get("/broker/dev/image-active",
                       broker_dev_image_active_handler)
    app.router.add_post("/broker/dev/image-build",
                        broker_dev_image_build_handler)
    app.router.add_post("/broker/dev/image-cancel",
                        broker_dev_image_cancel_handler)
    app.router.add_post("/broker/dev/image-discard",
                        broker_dev_image_discard_handler)
    app.router.add_post("/broker/dev/gitea-upgrade",
                        broker_dev_gitea_upgrade_handler)
    app.router.add_post("/broker/dev/gitea-rollback",
                        broker_dev_gitea_rollback_handler)
    app.router.add_post("/broker/dev/gitea-discard-previous",
                        broker_dev_gitea_discard_previous_handler)
    app.router.add_post("/broker/dev/gitea-remove-keys",
                        broker_dev_gitea_remove_keys_handler)
    app.router.add_post("/broker/dev/passwd", broker_dev_passwd_handler)
    app.router.add_get("/broker/services/backup",
                       broker_services_backup_status_handler)
    app.router.add_post("/broker/services/backup", broker_services_backup_handler)
    app.router.add_post("/broker/services/backup-discard", broker_backup_discard_handler)
    app.router.add_post("/broker/services/backup-download",
                        broker_services_download_start_handler)
    app.router.add_get("/broker/services/backup-download/{op_id}",
                       broker_services_download_handler)
    app.router.add_post("/broker/services/restore-check",
                        broker_services_restore_check_handler)
    app.router.add_post("/broker/services/restore-upload", broker_services_upload_handler)
    app.router.add_post("/broker/services/restore", broker_services_restore_handler)
    app.router.add_post("/broker/dev/board-discard", broker_backup_discard_handler)
    app.router.add_post("/broker/dev/repo-remove", broker_dev_repo_remove_handler)
    app.router.add_post("/broker/dev/purge-consumer",
                        broker_dev_purge_consumer_handler)
    app.router.add_post("/broker/dev/review", broker_dev_review_handler)
    app.router.add_post("/broker/dev/project", broker_dev_project_handler)
    # Under /broker/ ON PURPOSE: the Management session cookie is Path=/broker
    # and a browser won't send it to any other path prefix.
    app.router.add_post("/broker/dev/gitea-session", dev_gitea_session_handler)
    app.router.add_post("/broker/project/{name}/port", broker_port_add_handler)
    # Detected web apps (STAGE_AUTO_PORTS): multi-segment, so the {action}
    # catch-all cannot shadow them; registered before it all the same.
    app.router.add_get("/broker/project/{name}/services",
                       broker_project_services_handler)
    app.router.add_post("/broker/project/{name}/ports/detection",
                        broker_detection_switch_handler)
    app.router.add_post("/broker/project/{name}/ports/{port}/origin",
                        broker_detected_origin_handler)
    app.router.add_delete("/broker/project/{name}/ports/{port}/origin",
                          broker_detected_origin_handler)
    app.router.add_post(
        "/broker/project/{name}/port-remove", broker_port_remove_handler)
    app.router.add_post(
        "/broker/project/{name}/web-address", broker_web_address_handler)
    app.router.add_post(
        "/broker/project/{name}/{action}", broker_project_action_handler)
    # op-log tail + status (GETs, session-gated; the more specific /log first).
    app.router.add_get("/broker/op/{op_id}/log", broker_op_log_handler)
    app.router.add_get("/broker/op/{op_id}/fulllog", broker_op_full_log_handler)
    app.router.add_get("/broker/op/{op_id}/alive", broker_op_alive_handler)
    app.router.add_get("/broker/op/{op_id}", broker_op_status_handler)
    app.router.add_get("/ws/{project}/{service}", ws_handler)
    app.router.add_static("/static", STATIC_DIR)
    app.on_response_prepare.append(static_no_cache)

    # Second application for the per-editor origin ports: one catch-all
    # route, dispatched by ARRIVAL PORT inside origin_proxy_handler. Must
    # ALSO be built with client_max_size=0 — the editor-save traffic the
    # root app's cap-disable exists for is exactly what moves here; a
    # default-constructed app would 413 any save over 1 MiB.
    origin_app = web.Application(client_max_size=0,
                                 middlewares=[_project_caller_guard(listen_host)])
    origin_app.router.add_route("*", "/{tail:.*}", origin_proxy_handler)

    _origin_table_load()
    _sessions_load()
    _origin_table_sweep()
    _origin_dropped_log()
    _detection_off_load()
    _detection_sweep()

    # Pass-through block sanity — IN-container netns (the fixed 7777 + the
    # origin range as THIS container binds them). research.py's webui-start
    # check is the HOST-netns twin against the host WEBUI_PORT — different
    # netns, both correct, do not "harmonize" them. A misconfigured overlap
    # dies loudly here (container restart-loop, visible in docker logs) rather
    # than binding one port as two different things.
    if (PASSTHROUGH_PORT_LO <= LISTEN_PORT <= PASSTHROUGH_PORT_HI
            or not (PASSTHROUGH_PORT_HI < ORIGIN_PORT_LO
                    or ORIGIN_PORT_HI < PASSTHROUGH_PORT_LO)):
        log.error(
            f"pass-through block {PASSTHROUGH_PORT_LO}-{PASSTHROUGH_PORT_HI} "
            f"overlaps the UI port {LISTEN_PORT} or the origin range "
            f"{ORIGIN_PORT_LO}-{ORIGIN_PORT_HI}; fix the WEBUI_PASSTHROUGH_* "
            "environment")
        raise SystemExit(1)

    async def _serve() -> None:
        loop = asyncio.get_running_loop()

        def refresh() -> None:
            nonlocal served
            served = refresh_tls(ssl_ctx, served, cert_path, key_path, HOST_BIND)

        async def refresh_daily() -> None:
            while True:
                await asyncio.sleep(services.CERT_CHECK_INTERVAL.total_seconds())
                refresh()

        # RS sends SIGHUP after it staged a renewed certificate. The handler is
        # set before the files are first read, so a renewal during the start is
        # not missed: files staged before that are the ones read here.
        loop.add_signal_handler(signal.SIGHUP, refresh)
        ssl_ctx = ensure_tls(cert_path, key_path, HOST_BIND)
        served = cert_path.read_bytes()
        daily = asyncio.create_task(refresh_daily())

        # Explicit runners (web.run_app can't serve two Applications): the
        # root app on 7777 plus one TCPSite per origin port, all sharing the
        # one ssl_ctx. access_log is threaded explicitly — run_app passed it
        # implicitly, and losing it would silently drop request logging.
        root_runner = web.AppRunner(app, access_log=log)
        await root_runner.setup()
        await web.TCPSite(root_runner, listen_host, LISTEN_PORT,
                          ssl_context=ssl_ctx).start()
        # Loopback reaches only this container (tests and diagnostics run
        # inside it); the root app only — every listener a browser or a
        # project could reach stays on the rs-sandbox address.
        await web.TCPSite(root_runner, LOOPBACK_HOST, LISTEN_PORT,
                          ssl_context=ssl_ctx).start()
        origin_runner = web.AppRunner(origin_app, access_log=log)
        await origin_runner.setup()
        # Bind ALL range ports at startup: docker squats the host side of the
        # whole range regardless, and in-container binds are free. A bind
        # failure here propagates loudly (container restart-loop, visible in
        # docker logs) — it cannot happen under docker's own port mapping.
        for p in range(ORIGIN_PORT_LO, ORIGIN_PORT_HI + 1):
            await web.TCPSite(origin_runner, listen_host, p,
                              ssl_context=ssl_ctx).start()
        # Pass-through block: PLAIN TCP servers — no ssl_ctx, deliberately.
        # The traffic is forwarded untouched; TLS, if any, is the claimed
        # app's own, end-to-end between the browser and the app.
        pt_servers = []
        for p in range(PASSTHROUGH_PORT_LO, PASSTHROUGH_PORT_HI + 1):
            pt_servers.append(await asyncio.start_server(
                lambda r, w: passthrough_conn_handler(r, w, listen_host),
                listen_host, p))
        log.info(
            f"Research Sandbox webui listening on "
            f"https://{listen_host}:{LISTEN_PORT} (and loopback) "
            f"(+ origin ports {ORIGIN_PORT_LO}-{ORIGIN_PORT_HI}, "
            f"pass-through {PASSTHROUGH_PORT_LO}-{PASSTHROUGH_PORT_HI})")
        # Park until SIGTERM/SIGINT, then clean up both runners so `docker
        # stop` gets a graceful exit instead of hitting the kill timeout.
        # (web.run_app handled SIGINT for free; SIGTERM — docker's stop
        # signal — needs the explicit handler.)
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        try:
            await stop.wait()
        finally:
            daily.cancel()
            for s in pt_servers:
                s.close()
            await origin_runner.cleanup()
            await root_runner.cleanup()

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
