"""Service registry — kinds the webui knows how to render.

Two kinds today: `ssh` (WS-wrapped, browser xterm.js terminal) and `http`
(reverse-proxied with a cookie-issued session). Adding a same-kind service
is a registry entry plus a per-supervisor entrypoint conditional. New
kinds need a server-side dispatcher in server.py and a renderer branch
in static/app.js. Per-project enablement layers on top of this registry
in project_services_handler, which is probe-driven: a non-always-on http
entry is listed while its port answers. The `research` entry is in
addition listed only for a project whose record says `tracking: true`.
"""

import ipaddress
import re
import socket
from datetime import datetime, timedelta, timezone

# The listen address (B156): the webui must REACH every project network (it SSHes
# to supervisors by container DNS) but LISTEN only where the operator's browser
# arrives — the router network (`rs-sandbox`), onto whose address docker's
# published ports are mapped (the gateway pin). `research webui start` passes that
# network's subnet in; the address is found here by a route lookup, never by an
# interface name (a project network can own `eth1` and the default route).
# The port of the UDP `connect` used for the lookup: a UDP connect sends nothing,
# it only selects a route and a source address, so any port works; the discard
# port names that intent.
LISTEN_PROBE_PORT = 9


def listen_address(subnet: str) -> str:
    """The container's own address inside `subnet` (IPv4 CIDR, no host bits),
    found as the source the kernel picks toward the subnet's first host. A
    missing, malformed or IPv6 subnet, no route at all, or a route that leaves
    by another network (the container is not attached to that subnet) raises
    ValueError naming the subnet — the caller stops the webui with its remedy."""
    if not subnet:
        raise ValueError("no listen subnet given (WEBUI_LISTEN_SUBNET is empty)")
    try:
        net = ipaddress.ip_network(subnet, strict=True)
    except ValueError as e:
        raise ValueError(f"listen subnet {subnet!r} is not a network: {e}") from None
    if net.version != 4:
        raise ValueError(f"listen subnet {subnet} is not IPv4")
    first = next(net.hosts(), None) if net.num_addresses > 1 else net.network_address
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((str(first), LISTEN_PROBE_PORT))
            src = s.getsockname()[0]
    except OSError as e:
        raise ValueError(f"no route toward the listen subnet {subnet} ({e})") from None
    if ipaddress.ip_address(src) not in net:
        raise ValueError(f"this container has no address in the listen subnet "
                         f"{subnet} (the route there leaves from {src})")
    return src


# How long before its expiry the webui's TLS certificate counts as due for
# renewal (B58). Let's Encrypt — and tailscaled's own renewal — re-issue a
# 90-day certificate at about 30 days left, so a certificate below this margin
# means renewal is overdue. For the webui's 825-day self-signed certificate,
# regenerating 30 days early means an operator who restarts the webui (or the
# host) at least monthly never meets an expired one. Half the margin still
# works but halves the window in which a restart heals before the browser's
# interstitial; ten times would rotate a fresh self-signed key — and the
# browser exception the operator accepted — needlessly often.
CERT_RENEW_BEFORE = timedelta(days=30)


def cert_expiry_state(not_after: datetime | None, now: datetime) -> str:
    """Classify a certificate's notAfter against `now`: "unknown" (unreadable),
    "expired", "renew-due" (less than CERT_RENEW_BEFORE left) or "ok". A naive
    datetime is read as UTC (cryptography's legacy accessor returns naive UTC)."""
    if not_after is None:
        return "unknown"
    if not_after.tzinfo is None:
        not_after = not_after.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if not_after <= now:
        return "expired"
    if not_after - now < CERT_RENEW_BEFORE:
        return "renew-due"
    return "ok"


def self_signed_regen_reason(files_present: bool, covers_bind: bool,
                             expiry: str) -> str | None:
    """Why the webui must regenerate its self-signed certificate, or None to
    keep it. Missing files first, then the expiry, then the bind address."""
    if not files_present:
        return "no certificate yet"
    if expiry == "expired":
        return "certificate expired"
    if expiry == "renew-due":
        return f"certificate expires within {CERT_RENEW_BEFORE.days} days"
    if expiry == "unknown":
        return "certificate expiry unreadable"
    if not covers_bind:
        return "certificate does not cover the bind address"
    return None


# Cookie names (B73). Browsers key cookies on the hostname alone and ignore the
# port, so two RS webuis reached at one hostname (an outer and a nested RS, say)
# would overwrite each other's sessions under fixed names: logging into one
# signs the operator out of the other, and one webui's Gitea mint kills the
# other's Gitea tab. Two webuis at one hostname differ only by the host port the
# browser reaches each UI on (both publish it), so that port namespaces every
# cookie name the webui mints and reads. The mint and the read use the same
# helper and the same port, so they agree by construction.
BROKER_COOKIE_PREFIX = "rs_broker_"
SESSION_COOKIE_PREFIX = "rs_session_"
# Every cookie the webui mints starts with one of these, whatever its port.
WEBUI_COOKIE_PREFIXES = (BROKER_COOKIE_PREFIX, SESSION_COOKIE_PREFIX)

# The shared Gitea's sign-in cookies: the plain names an older Gitea container
# uses, and the same names with the webui's port appended (`<name>_<port>`).
# Gitea's other cookies (_csrf, lang, redirect_to, _flash) carry no sign-in and
# project apps use the same names, so they are not listed.
GITEA_SIGNIN_COOKIES = ("i_like_gitea", "gitea_incredible")


def broker_cookie_name(webui_port: int) -> str:
    """The Management-session cookie's name for the webui published on
    ``webui_port``."""
    return f"{BROKER_COOKIE_PREFIX}{int(webui_port)}"


def session_cookie_name(webui_port: int, project: str) -> str:
    """The origin-gate cookie's name for ``project`` (or the shared-gitea
    sentinel) on the webui published on ``webui_port``."""
    return f"{SESSION_COOKIE_PREFIX}{int(webui_port)}_{project}"


# The browser sends every cookie of this host to every port, so a request the
# webui passes into a project carries the operator's sign-ins: each project's
# tab session, Management's session (on /broker paths) and the shared Gitea's.
# A program in the project could read them and replay them. The proxy removes
# them on the way in and refuses to let a response set them (which could sign
# the operator out). Names compare case-sensitively, as browsers do.
def _signin_cookie(name: str, keep_gitea: bool) -> bool:
    if name.startswith(WEBUI_COOKIE_PREFIXES):
        return True
    if keep_gitea:
        return False
    return any(name == g or name.startswith(g + "_") for g in GITEA_SIGNIN_COOKIES)


def strip_cookie_header(value: str, keep_gitea: bool) -> str | None:
    """A request's Cookie value without the webui's sign-in cookies (any port)
    and, unless ``keep_gitea`` (the shared Gitea's own tab), without Gitea's;
    the rest in their order, or None when nothing is left. Split on ``;`` by
    hand: a cookie parser would merge quoted spans and hide a name."""
    kept = []
    for part in value.split(";"):
        part = part.strip()
        if not part:
            continue
        if _signin_cookie(part.split("=", 1)[0].strip(), keep_gitea):
            continue
        kept.append(part)
    return "; ".join(kept) or None


def cookie_values(headers: list[str], name: str) -> list[str]:
    """The values of every cookie named exactly ``name`` in a request's raw
    Cookie headers, in the order sent (the browser sends one per path). Split
    on ``;`` by hand, as in strip_cookie_header: a part Python's parser refuses
    hides every other cookie."""
    values = []
    for header in headers:
        for part in header.split(";"):
            key, eq, value = part.partition("=")
            if eq and key.strip() == name:
                values.append(value.strip())
    return values


def set_cookie_blocked(value: str, keep_gitea: bool) -> bool:
    """Whether a response's Set-Cookie value would set one of the sign-in
    cookies ``strip_cookie_header`` removes. A leading ``=`` is skipped: a
    browser stores ``=name=x`` as a nameless cookie and sends it back as
    ``name=x``."""
    pair = value.split(";", 1)[0].strip().lstrip("=").strip()
    return _signin_cookie(pair.split("=", 1)[0].strip(), keep_gitea)


# Owner-tagged app cookies (B282). Every tab is a port of one host name and the
# browser keeps one jar per host name, so a cookie one project's app sets
# travels to every other project's tabs (and to the shared Gitea's and
# Aldine's). A cookie page scripts cannot read (HttpOnly, the usual sign-in) is
# therefore stored under a tagged name, `<prefix><webui port>.<owner>.<name>`,
# and goes upstream under its original name only on its owner's tabs. The owner
# is a project name or a shared-service sentinel (`-gitea-`, `-aldine-`); the
# webui's published port keeps two webuis on one host name apart, as B73's
# names do. `.` separates the parts: a legal cookie-name character that project
# names (`^[a-zA-Z0-9_-]+$`) and the sentinels cannot hold, so the owner ends at
# the first `.` after the port and the rest is the original name, whatever it
# holds. The prefix differs from the webui's own sign-in names (rs_session_…,
# rs_broker_…), so the sign-in filters above never confuse the two. Cookies
# scripts can read are left as they are: any tab's script reads them from the
# shared jar anyway, and renaming them would break apps that read their own.
APP_COOKIE_PREFIX = "rs_app."
APP_COOKIE_SEP = "."
# Name prefixes the browser enforces rules for (Secure, Path, no Domain): kept in
# FRONT of a tagged name, in the app's own spelling, so the rules still hold.
# Matched case-insensitively, as current browsers match them.
COOKIE_NAME_PREFIXES = ("__Host-", "__Secure-")


def _name_lead(name: str) -> tuple[str, str]:
    """``name`` split into its browser-enforced prefix (or "") and the rest."""
    for p in COOKIE_NAME_PREFIXES:
        if name[:len(p)].lower() == p.lower():
            return name[:len(p)], name[len(p):]
    return "", name


def app_cookie_name(webui_port: int, owner: str, name: str) -> str:
    """The name under which the browser keeps ``owner``'s cookie ``name`` for the
    webui published on ``webui_port``."""
    lead, rest = _name_lead(name)
    return (f"{lead}{APP_COOKIE_PREFIX}{int(webui_port)}{APP_COOKIE_SEP}"
            f"{owner}{APP_COOKIE_SEP}{rest}")


def is_app_cookie(name: str) -> bool:
    """Whether ``name`` is a tagged name, of any owner and any webui port."""
    return _name_lead(name)[1].startswith(APP_COOKIE_PREFIX)


def app_cookie_original(name: str, webui_port: int, owner: str) -> str | None:
    """The original name when ``name`` is ``owner``'s tagged cookie on this
    webui's port; None for any other name, another owner's or port's tag, an
    empty owner (a lane without one) and a tag with no name left."""
    lead, rest = _name_lead(name)
    own = f"{APP_COOKIE_PREFIX}{int(webui_port)}{APP_COOKIE_SEP}{owner}{APP_COOKIE_SEP}"
    if not owner or not rest.startswith(own) or len(rest) == len(own):
        return None
    return lead + rest[len(own):]


def owner_cookie_header(value: str, webui_port: int,
                        owner: str) -> tuple[str | None, frozenset[str]]:
    """A request's Cookie value for ``owner``'s upstream, and the original names
    of the owner's tagged cookies it carried. The owner's tagged cookies go
    under their original names; every other tagged cookie (another owner's,
    another webui port's, or any when ``owner`` is empty) is dropped; an
    untagged cookie named like one of the owner's restored ones is dropped (the
    copy the app set before tagging); the rest pass, all in their order. None
    when nothing is left. The sign-in strip (strip_cookie_header) still runs on
    the result. Split on ``;`` by hand: a cookie parser would merge quoted
    spans and hide a name."""
    parts: list[tuple[str, str, bool]] = []
    own: set[str] = set()
    for part in value.split(";"):
        part = part.strip()
        if not part:
            continue
        name, eq, val = part.partition("=")
        name = name.strip()
        if not is_app_cookie(name):
            parts.append((name, part, False))
            continue
        orig = app_cookie_original(name, webui_port, owner)
        if orig is None:
            continue
        own.add(orig)
        parts.append((orig, f"{orig}{eq}{val}", True))
    kept = [p for n, p, restored in parts if restored or n not in own]
    return "; ".join(kept) or None, frozenset(own)


def owner_set_cookie(value: str, webui_port: int, owner: str,
                     own_names: frozenset[str]) -> str | None:
    """A response's Set-Cookie value as the browser gets it from ``owner``'s
    tab, or None to drop it. Run after set_cookie_blocked. A cookie that sets a
    tagged name is dropped (an app could otherwise overwrite or delete another
    owner's cookie). The cookie gets ``owner``'s tag when it carries HttpOnly
    (attribute names compare case-insensitively) or when the request carried
    the owner's tagged cookie of that name (``own_names``, from
    owner_cookie_header: a bare logout ``name=; Max-Age=0`` then deletes it).
    Its attributes pass unchanged. Every other cookie, and every cookie when
    ``owner`` is empty, passes as it is. A leading ``=`` is skipped, as in
    set_cookie_blocked: the browser sends ``=name=x`` back as ``name=x``."""
    pair, semi, attrs = value.partition(";")
    name, eq, val = pair.strip().lstrip("=").strip().partition("=")
    name = name.strip()
    if is_app_cookie(name):
        return None
    if not owner or not eq or not name:
        return value
    httponly = any(a.split("=", 1)[0].strip().lower() == "httponly"
                   for a in attrs.split(";"))
    if not httponly and name not in own_names:
        return value
    return f"{app_cookie_name(webui_port, owner, name)}={val}{semi}{attrs}"

# Each entry's `command` is what the SSH-kind service runs after auth — the
# byobu invocation lands the user in /workspace, the supervisor's project root.
# `default_port` is the in-container port the webui reaches via container DNS
# (rs-project-<proj>:<port>); for code-server this is the lazy-start stub's
# listen port, NOT the underlying code-server's. The stub takes the request
# and either spawns / reuses the code-server child behind 127.0.0.1.
# Tab order in the SPA = SERVICES dict insertion order. Editor (code-
# server) is the primary work surface (notebooks, file editing, code-
# reading); it leads. The project's terminal (byobu in its top-level
# container) follows. Boxes are synthesized per-project (box-term-<name>),
# not static entries here.
SERVICES = {
    "code-server": {
        "label": "Editor",
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "default_port": 8443,
        "upstream_path": "/",
    },
    # The mobile reader — a read-only markdown/notebook/text viewer over the
    # project's workspace, default OFF (opt-in via `--enable reader` / the create
    # tickbox). http like the editor: probe-gated on READER_PORT (rscore) and served
    # on its own origin port. Every dind workflow gets a useful view: the reader
    # shows the workspace minus a deny-list, so a dev project reads as its clone and
    # worktrees rather than as the empty listing a research-shaped allowlist gave it.
    # Still rejected on the docker substrate at create (no dist mount there).
    "reader": {
        "label": "Reader",
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "default_port": 8445,
        "upstream_path": "/",
    },
    # The Research tab: a lab project's research record. Its reads and calls
    # are its tracking service's (container/track/service.py PORT, rscore
    # TRACK_PORT), or a stopped project's reader's; its page files are the
    # shared Research viewer's, on the same port (server.py _proxy_research).
    # Not an operator's switch: _assemble_services probes and lists it only for
    # a project whose record says `tracking: true`, and only while the port
    # answers; Services → Research opens it for a stopped one too.
    "research": {
        "label": "Research",
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "default_port": 8446,
        "upstream_path": "/",
    },
    # The project's terminal: byobu in its top-level container, attached via
    # SSH. Its static label names the research supervisor; every other project
    # type is relabelled SHELL_TAB_LABEL by project_services_handler. The id
    # stays `supervisor` everywhere. The new-session lands in bash (NON-login,
    # as before) after cat-ing the workflow greeting if one was staged
    # (STAGE_SPAWN_GREETING): the research workflow ships no greeting yet, so
    # this is a clean no-op today — the mechanism is in place for a later
    # manifest-only add.
    # The service id was once `xterm` (named after the renderer)
    # and is now `supervisor` (named after what it actually connects
    # to). Existing projects' `research.service.xterm` labels are
    # orphaned by the rename — harmless (label-reading iterates
    # KNOWN_SERVICES, so missing labels default to enabled) and cleared
    # naturally on the next `research project update`.
    # LOCKSTEP: the tracking service starts this same byobu session detached
    # when its Open session button finds it absent (container/track/service.py
    # TERMINAL_START: session name, folder, greeting then bash); a change to
    # one is a change to both.
    "supervisor": {
        "label": "Supervisor (CLI)",
        "kind": "ssh",
        "always_on": True,
        "renderer": "xterm.js",
        "default_port": 22,
        "command": (
            "byobu attach -t main 2>/dev/null || "
            "byobu new-session -s main -c /workspace -- "
            "bash -c 'cat /workspace/.orchestrator/greeting 2>/dev/null; exec bash'"
        ),
    },
    # (The agent-less `management` tab was retired in STAGE_SANDBOX_DIND_AGENT —
    # sandbox-dind shows this same terminal tab, labelled SHELL_TAB_LABEL.)
    # Boxes (kind="sandbox") are NOT static entries — they're per-project and
    # arbitrarily named, synthesized on demand as `box-term-<name>` tabs by
    # project_services_handler (see box_term_service below).
}

# The terminal tab's label for every project whose top-level container is not
# the research supervisor (image rs-supervisor): the dind workflows on
# rs-sandbox-dind (dev, sandbox-dind, store dind workflows) and every
# docker-substrate project. Their terminal is a shell: an agent may run there,
# but no research supervisor.
SHELL_TAB_LABEL = "Shell (CLI)"


# Boxes (kind="sandbox") are per-project and arbitrarily named, so they can't be
# static SERVICES entries. Their tab id is `box-term-<name>` and the tab is
# synthesized on demand: project_services_handler adds one per box entry in the
# project's extensions.json, and `resolve()` reconstructs the command
# server-side for the ssh handler.
import re as _re

BOX_TERM_ID_PREFIX = "box-term-"
# Same grammar as the box NAME_RE. Validated before the name is interpolated
# into the docker-exec command string — a non-matching id is rejected (404)
# rather than executed, closing shell-injection via the URL.
_BOX_NAME_RE = _re.compile(r"^[a-z][a-z0-9-]*$")


def box_term_service(name: str) -> dict | None:
    """Synthesize the tab/service spec for box ``name``, or None if the name
    fails validation.

    The inner command is a **login shell**, NOT ``claude`` — a box boots
    un-authed and starting claude, authenticating, etc. are all the PI's to do,
    in whatever order; auto-launching claude would pre-empt that. ``-c /workspace``
    lands the shell where the box's work lives.

    The shell is reached via the shared greet helper (STAGE_SPAWN_GREETING),
    which cats a greeting then `exec bash -l` (full PATH, claude included). The
    greeting path is the box convention ``/workspace/.rs-greeting`` (rs-sandbox
    writes the box's greeting at create). Using the helper also keeps
    the path out of single-quotes, so there's no nesting in this tab's
    ``docker exec … bash -c '…'`` wrapper."""
    if not _BOX_NAME_RE.match(name):
        return None
    return {
        "label": f"{name} (CLI)",
        "kind": "ssh",
        "always_on": False,
        "renderer": "xterm.js",
        "default_port": 22,
        "command": (
            f"docker exec -it rs-box-{name} bash -c "
            "'byobu attach -t pi 2>/dev/null || "
            "byobu new-session -s pi -c /workspace -- "
            "/opt/pi-templates/greet-and-shell.sh /workspace/.rs-greeting'"
        ),
    }


# The image types a terminal takes on paste, each with the file ending it is
# saved under. The browser names only the type; the file's name is the
# server's.
PASTED_IMAGE_EXTENSIONS = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
}

# Saves its input as the file named by one further argument, which the caller
# appends: readable by the container's user only, never over an existing file
# (set -C), and with nothing left behind when the write fails (a full disk).
_SAVE_IMAGE_COMMAND = (
    "sh -c 'umask 077; set -C; exec 3> \"$1\" || exit 1; "
    "cat >&3 || { rm -f \"$1\"; exit 1; }' sh"
)


def save_image_command(service_id: str) -> str | None:
    """The command that saves a pasted image in the container the terminal
    ``service_id`` works in (the path still to be appended): the project's, or
    the box's for a ``box-term-<name>`` id. None if the box name fails
    validation. Run without a pty, on the terminal's own SSH connection."""
    if not service_id.startswith(BOX_TERM_ID_PREFIX):
        return _SAVE_IMAGE_COMMAND
    name = service_id[len(BOX_TERM_ID_PREFIX):]
    if not _BOX_NAME_RE.match(name):
        return None
    return f"docker exec -i rs-box-{name} {_SAVE_IMAGE_COMMAND}"


# A box that opted into the editor publishes its code-server stub onto the
# supervisor netns (inner `docker run -p <editor_port>:8443`), so the webui reaches
# it at rs-project-<proj>:<editor_port> like any http service. The editor tab's id
# uses a DISTINCT fixed prefix: the box-remove ✕ in the SPA is gated on
# `id.startsWith("box-term-")`, which must stay on the terminal tab only. The two
# prefixes are chosen so neither is a prefix of the other — a shared stem such as
# `box-<name>` / `box-editor-<name>` would collide for a box literally named
# `editor-<name>`; `box-term-` / `box-editor-` cannot.
BOX_EDITOR_ID_PREFIX = "box-editor-"


def box_editor_service(name: str, port: int) -> dict | None:
    """Synthesize the http editor tab for box ``name`` (its code-server published
    at supervisor-netns ``port``), or None if the name fails validation. Labelled
    with the bare box name — the terminal tab carries the ``(CLI)`` suffix."""
    if not _BOX_NAME_RE.match(name):
        return None
    return {
        "label": name,
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "default_port": int(port),
        "upstream_path": "/",
        # The SPA's tabTypeOf honors an explicit spec tab_type before its
        # derived default, so a box's editor tab gets the same editor-type
        # border color as the project's own Editor tab instead of "other".
        "tab_type": "editor",
    }


# Exported ports (STAGE_EXPORTED_PORTS): a port the PI is serving inside the
# supervisor, surfaced as an http tab. The id is `port-<n>`; project_services_handler
# synthesizes one per LISTENING registered port, and _resolve_origin_upstream_port
# (origin_proxy_handler) resolves the upstream port from `<n>` after confirming
# it's in the project's registry (the server-side membership gate — the webui is
# on every project's bridge, so a client-chosen port would otherwise be a
# general port-forwarder).
EXPORTED_PORT_ID_PREFIX = "port-"


def exported_port_service(port: int, label: str,
                          follow_address: bool = False) -> dict | None:
    """Synthesize the http tab spec for an exported port, or None if the port is
    outside the valid TCP range. Labelled with the operator-supplied label.
    `follow_address` marks a box's own web-app tab: before loading it, the SPA
    tells the box the address the tab is opened at (the app answers only
    there) and waits until the app answers."""
    port = int(port)
    if not (1 <= port <= 65535):
        return None
    spec = {
        "label": label,
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "default_port": port,
        "upstream_path": "/",
        "surface": "visual",
    }
    if follow_address:
        spec["follow_address"] = True
    return spec


# Detected web apps (STAGE_AUTO_PORTS): ports the broker reports listening in a
# project's own container get a `port-<n>` tab marked `detected`, the SAME id a
# hand-added port has — so adding the port by hand in Ports keeps the tab's browser address.
# Whether a listener is a web app is decided by one `HEAD / HTTP/1.0`; the pure
# halves of that decision live here so they are testable outside the image.
CHECK_PASS = "pass"         # the reply starts with HTTP/
CHECK_BYTES = "bytes"       # something answered, but not HTTP (redis, a greeting)
CHECK_SILENT = "silent"     # connected, then closed or timed out with nothing said
CHECK_REFUSED = "refused"   # nothing accepted the connection


def classify_http_reply(connected: bool, data: bytes | None) -> str:
    """The outcome of one web check: `data` is what was read before the reply
    timeout or the close (None/b"" = nothing)."""
    if not connected:
        return CHECK_REFUSED
    if not data:
        return CHECK_SILENT
    return CHECK_PASS if data.startswith(b"HTTP/") else CHECK_BYTES


def detected_needs_check(row: dict) -> bool:
    """A docker-published port is checked only once the app inside its container
    listens (a non-empty inner_key) — while it boots, a check could only fail.
    Where the inner view is unavailable, or the port is held directly by an
    app, it is checked as soon as it appears."""
    if row.get("published") and row.get("inner_readable") is True:
        return bool(row.get("inner_key"))
    return True


def detected_check_key(row: dict) -> tuple:
    """What a cached outcome is valid for: the port's own sockets plus the app's
    listener inside its container. Either changing (a restart, a dev server
    started later inside an already-published container) means a new check."""
    return (tuple(sorted(row.get("inodes") or [])), str(row.get("inner_key") or ""))


def detected_outcome_cacheable(outcome: str, row: dict,
                               publish_unknown: bool = False) -> bool:
    """Which outcomes stand until the key changes. A refusal never does (nothing
    is listening at this moment). A silent reply does, except where silence may
    only mean "still starting": a published port whose inner view is
    unavailable (its app may simply not be up yet), or any port when the inner docker
    lookup failed and whether it is published is unknown. Those are re-checked
    every refresh."""
    if outcome == CHECK_REFUSED:
        return False
    if outcome == CHECK_SILENT and (publish_unknown or (
            row.get("published") and row.get("inner_readable") is False)):
        return False
    return True


def span_membership(spans: list[tuple[int, int]]):
    """`member(port)` → True when `port` lies in any (first port, count) span, in
    O(log n): neither the number of spans nor a count is assumed to be small,
    and nothing is expanded."""
    import bisect
    rs = sorted((lo, lo + max(int(n), 1) - 1) for lo, n in spans)
    los, reach, best = [lo for lo, _ in rs], [], None
    for lo, hi in rs:
        best = hi if best is None or hi > best else best
        reach.append(best)

    def member(port: int) -> bool:
        i = bisect.bisect_right(los, port) - 1
        return i >= 0 and reach[i] >= port
    return member


def detected_check_order(key: tuple, tried: tuple | None) -> tuple:
    """Sort key for the check batch: a port never tried with its current key
    first, then re-checks of an already-tried key, the longest-waiting first.
    `tried` is (key, monotonic time) of the last check started, or None."""
    if tried is None or tried[0] != key:
        return (0, 0.0)
    return (1, tried[1])


def opened_detected_ports(origin_entries: list[dict], project: str,
                          registered_page_ports: set[int]) -> list[int]:
    """`port-<n>` addresses `project` holds that no hand-added page port uses:
    opened detected apps, plus slots left behind by a removed box or port —
    every one the operator can free from the Ports section."""
    out: set[int] = set()
    for e in origin_entries:
        sid = e.get("service", "")
        if e.get("project") != project or not sid.startswith(EXPORTED_PORT_ID_PREFIX):
            continue
        raw = sid[len(EXPORTED_PORT_ID_PREFIX):]
        if raw.isdigit() and int(raw) not in registered_page_ports:
            out.add(int(raw))
    return sorted(out)


def partition_origin_table(data, lo: int, hi: int) -> tuple[dict, list[dict]]:
    """Split the persisted origin-port table (`{"<port>": {"project",
    "service"}}`) by the configured range [lo, hi]. Returns `(kept, out_of_range)`:
    `kept` maps int port → {"project", "service"} for every well-formed entry in
    range (the webui's live table); `out_of_range` lists every well-formed entry
    OUTSIDE the range as {"port", "project", "service"}, sorted by port — the
    assignments a range change took away, which the webui reports instead of
    dropping in silence. A malformed entry (non-digit key, wrong shape) is in
    neither: it names no tab the operator could recognise. Non-dict data →
    `({}, [])`."""
    kept: dict[int, dict] = {}
    out_of_range: list[dict] = []
    if not isinstance(data, dict):
        return kept, out_of_range
    for k, v in data.items():
        if not (isinstance(k, str) and k.isdigit() and isinstance(v, dict)
                and isinstance(v.get("project"), str)
                and isinstance(v.get("service"), str)):
            continue
        port = int(k)
        if lo <= port <= hi:
            kept[port] = {"project": v["project"], "service": v["service"]}
        else:
            out_of_range.append({"port": port, "project": v["project"],
                                 "service": v["service"]})
    out_of_range.sort(key=lambda e: e["port"])
    return kept, out_of_range


def describe_origin_entry(project: str, service: str, gitea_key: str,
                          aldine_key: str | None = None) -> dict:
    """An origin-table entry in the operator's words: `{"where", "what"}`.
    `where` is the project name, or the Services page for the shared-Gitea
    entry (its project is the sentinel `gitea_key`, which server.py owns), or
    every Aldine tab for the shared-Aldine entry (sentinel `aldine_key`).
    `what` names the tab: a static service by its label (Editor, Reader), a box
    editor by its box name, an app tab by its port; an unknown id stays as is."""
    if project == gitea_key:
        return {"where": "Services page", "what": "Gitea"}
    if aldine_key is not None and project == aldine_key:
        return {"where": "every project", "what": ALDINE_TAB_LABEL}
    if service.startswith(BOX_EDITOR_ID_PREFIX):
        what = f"{service[len(BOX_EDITOR_ID_PREFIX):]} (box editor)"
    elif service.startswith(EXPORTED_PORT_ID_PREFIX):
        what = f"app on port {service[len(EXPORTED_PORT_ID_PREFIX):]}"
    elif service in SERVICES:
        what = SERVICES[service]["label"]
    else:
        what = service
    return {"where": project, "what": what}


# Pass-through claims (STAGE_PASSTHROUGH_PORTS): a raw-TCP host-port claim
# surfaced as a LAUNCHER tab — the pane opens https://<host>:<host_port> in a
# NEW browser tab (encrypted and/or multi-port apps the page-relay tab
# structurally can't front). Distinct prefix from `port-`: a claim never
# allocates an origin slot, and its id keys on the HOST port. The SPA branches
# on `passthrough_port` in openHttpService BEFORE the session mint.
PASSTHROUGH_ID_PREFIX = "pass-"


def passthrough_service(host_port: int, label: str, count: int = 1) -> dict | None:
    """Synthesize the launcher-tab spec for a pass-through claim, or None when
    the host port is outside the valid TCP range."""
    host_port = int(host_port)
    if not (1 <= host_port <= 65535):
        return None
    return {
        "label": label,
        "kind": "http",     # load-bearing: surfaceOf/activateService dispatch
        "always_on": False,
        "renderer": "launcher",
        "default_port": host_port,
        "surface": "visual",
        "passthrough_count": int(count),
    }


# A dev consumer's gitea FORK (the dev-workflow project's own agent, or a dev
# box) — one tab per consumer+repo, linking to that fork's home page. Distinct
# from every other prefix (`box-term-`, `box-editor-`, `port-`).
DEV_FORK_ID_PREFIX = "git-"

# The organisation that owns every Gitea-history notes repo — MIRROR of
# cli/gitea.py::HISTORY_ORG (the webui image carries no cli/; pytest-pinned).
HISTORY_ORG = "notes"

# gitea usernames and repo names are alnum + `.`/`-`/`_`. The value is baked into
# BOTH the iframe path on the shared gitea origin AND the tab id, so anything
# outside that charset (a `/` retargeting the frame elsewhere in gitea, a `:`
# colliding in the id namespace) is refused rather than sanitized.
_DEV_FORK_NAME = re.compile(r"^[A-Za-z0-9._-]+$")


def dev_fork_service(label: str, user: str, repo: str) -> dict | None:
    """Synthesize the tab spec for one dev consumer's gitea fork, or None if the
    fork's owner/repo is not a plain gitea name.

    Carries `gitea_path`, NEVER `origin_url`: this tab serves off the SHARED
    `-gitea-` sentinel origin (one gitea, one login), not a per-container origin
    port — so the synthesizer must not call `_origin_url()` for it, and its id
    never enters ORIGIN_PORTS. `kind` is load-bearing: the SPA dispatches on it
    (an absent kind falls back to "cli" and renders the tab as a terminal)."""
    if not (_DEV_FORK_NAME.match(user or "") and _DEV_FORK_NAME.match(repo or "")):
        return None
    return {
        "label": label,
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "gitea_path": f"/{user}/{repo}",
    }


# A dev repo's Fetch window as a project-strip tab — one tab per DISTINCT repo
# among the project's dev consumers (content is repo-scoped + active-fork
# steered, so agent+box on the same repo share one tab). Distinct from every
# other prefix (`git-`, `box-term-`, `box-editor-`, `port-`).
DEV_FETCH_ID_PREFIX = "fetch-"


def dev_fetch_service(label: str, repo: str) -> dict | None:
    """Synthesize the per-project Fetch-tab spec for one dev repo, or None if
    the repo is not a plain gitea name.

    Carries `fetch_repo`, NEVER `origin_url`/`gitea_path`: the SPA renders
    this pane itself from the /broker/dev/repo-status relay — no iframe, no
    upstream, so its id never enters ORIGIN_PORTS and no session cookie is
    minted for it. `kind` stays load-bearing for the tab dispatch."""
    if not _DEV_FORK_NAME.match(repo or ""):
        return None
    return {
        "label": label,
        "kind": "http",
        "always_on": False,
        "renderer": "panel",
        "fetch_repo": repo,
    }


# The PROJECT-WIDE Fetch tab — ONE per rs-fetch-enabled project, listing EVERY
# mirrored repo. Deliberately not repo-keyed like the tab above: an rs-fetch
# consumer can pull ANY mirror (the staged ~/.dev-tokens/fetch-wiring.json maps
# every mirror -> its active fork), and the mirror list is host-side, off the
# webui's `/projects:ro` mount — so the repo set is resolved client-side from
# the /broker/dev relay when the tab is opened, never here.
#
# Shares the `fetch-` prefix ON PURPOSE: the mobile tab whitelist already
# exempts `[data-service^="fetch-"]`, so this tab reaches the phone with no CSS
# edit (and without touching that selector's exact-match neighbours). The `:` is
# what keeps the id collision-proof against a real per-repo tab — `:` is illegal
# in gitea repo names, so `_DEV_FORK_NAME` refuses it and dev_fetch_service can
# never mint this id. That matters because ONE project can carry both families
# at once (a dev box + a fetch box). Nothing parses the id back: it is a dict key
# and a quoted `data-service` attribute.
PROJECT_FETCH_ID = DEV_FETCH_ID_PREFIX + ":all"


def project_fetch_service(label: str) -> dict:
    """Synthesize the project-wide Fetch-tab spec.

    Carries `fetch_all`, NEVER `fetch_repo`/`origin_url`/`gitea_path`: the SPA
    renders every mirrored repo's card itself from the /broker/dev relay — no
    iframe, no upstream, so the id never enters ORIGIN_PORTS and no session
    cookie is minted for it. `kind` stays load-bearing for the tab dispatch.

    Returns a plain dict, not `dict | None` like its siblings: there is no
    user-supplied name to charset-guard here, so an Optional return would be
    dead shape at every call site."""
    return {
        "label": label,
        "kind": "http",
        "always_on": False,
        "renderer": "panel",
        "fetch_all": True,
    }


# The shared Aldine LaTeX editor's tab — ONE per project that has at least one
# consumer wired to the MCP gateway server `aldine` (the host-written tab
# record says which; server.py reads it). Its own id, outside every prefix
# family (`git-`, `fetch-`, `port-`, `pass-`, `box-…`) and never a SERVICES
# key, so it collides with nothing; the mobile tab whitelist names it by
# exact match (style.css).
ALDINE_TAB_ID = "aldine"
ALDINE_TAB_LABEL = "Aldine"


def aldine_service() -> dict:
    """Synthesize the Aldine tab spec.

    Carries `aldine_path`, NEVER `origin_url`: the tab serves off the SHARED
    `-aldine-` sentinel origin (one Aldine for the installation, its session
    minted by POST /broker/aldine/session), not a per-container origin port —
    so the synthesizer must not call `_origin_url()` for it, and its id never
    enters ORIGIN_PORTS under a project. The SPA branches on `aldine_path`
    before the per-project session mint, exactly like `gitea_path`. `kind` is
    load-bearing (an absent kind renders the tab as a terminal); `tab_type`
    gives it the editors' colour. This spec reaches the unauthenticated
    GET /services/<p>, so it says that the tab exists and nothing more."""
    return {
        "label": ALDINE_TAB_LABEL,
        "kind": "http",
        "always_on": False,
        "renderer": "iframe",
        "tab_type": "editor",
        "aldine_path": "/",
    }


def resolve(service_id: str) -> dict | None:
    """Static registry lookup, falling back to a synthesized box
    spec for `box-term-<name>` ids. Used by the ssh handler so it can run the
    command for a per-project agent that isn't in the static registry."""
    svc = SERVICES.get(service_id)
    if svc is not None:
        return svc
    if service_id.startswith(BOX_TERM_ID_PREFIX):
        return box_term_service(service_id[len(BOX_TERM_ID_PREFIX):])
    return None


def get(service_id: str) -> dict | None:
    return SERVICES.get(service_id)
