"""mcp_servers — the MCP gateway's server list.

Stdlib only. The list is the set of MCP servers the shared gateway container
(`rs-mcpgw`) knows, each with optional secret request headers. A server is
either an ADDRESS the operator typed (`url`) or a server RS RUNS from a
container image or an npm or PyPI package (`run`, cli/mcp_run.py), whose
address is derived from its name. The list lives in services/mcp/servers.json of
the data folder (0600); what the gateway needs of it (name, address, headers) is rendered into the one folder
the gateway container mounts read-only. A run server's setting values are in
neither file: they live in its own settings file (mcp_run.env_path).

Every value is LITERAL: nothing is expanded from an environment, so the list
reads the same from the host command and from the broker daemon.

Refusal texts reach the browser verbatim: they name a field or a header NAME,
never a value, a host path or a command.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
import re
import secrets
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any, Iterator

import aldine
import mcp_run
import paths
import search

# In paths.gateway_dir, the only folder the gateway container sees (a directory
# bind, read-only: the rendered file is replaced by rename, which a single-file
# bind would not follow).
RENDERED_NAME = "servers.json"

# The version the writer writes. 2 added servers RS runs from an image (`run`
# entries); 3 added servers RS runs from a package (`run` entries with
# `source: package`); 4 added the tick for new projects (`default`, on either
# kind of entry). Older entries are unchanged, so a file of an earlier version
# is read as it is and written as 4 at its next change. An RS that knows only
# 3 would judge a ticked entry not valid and the WHOLE list damaged — whose
# only remedy discards every server — so it must read a 4 as "written by a
# newer version" (nothing changed) instead, as each earlier one reads the next.
VERSION = 4
READABLE_VERSIONS = (1, 2, 3, 4)
# What the gateway mounts keeps its own version: its format (name → url,
# headers, description) did not change, and the gateway program is not
# rebuilt for it.
RENDERED_VERSION = 1
NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
# RFC 7230 token: what a header field name may be made of.
HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")
SCHEMES = ("http", "https")
# `default`: the New Project window opens with the server ticked. Only ever
# True; absent means off.
ENTRY_KEYS = frozenset({"url", "description", "headers", "default"})
RUN_ENTRY_KEYS = frozenset({"run", "description", "headers", "default"})

OK, DAMAGED, NEWER = "ok", "damaged", "newer"

DAMAGED_TEXT = ("the MCP server list on the host cannot be used ({why}); "
                "use Start an empty list in Services → MCP to replace it "
                "(every server and secret on it is discarded)")
NEWER_TEXT = ("the MCP server list on the host was written by a newer version "
              "of RS than the one running; update RS to use it (nothing was "
              "changed)")
BUSY_TEXT = "the MCP server list is being changed, try again"


class ServerListError(Exception):
    """A refusal whose text is safe to show in the browser."""


class Busy(ServerListError):
    pass


def empty() -> dict[str, Any]:
    return {"version": VERSION, "servers": {}}


def normalize_url(url: Any) -> str:
    """The address as stored: scheme://host[:port]/path. Refuses anything else
    (a login, a query or a fragment in particular: a key belongs in a secret
    header, and the address is shown on the page). Never echoes the input."""
    if not isinstance(url, str) or not url.strip():
        raise ServerListError("an address is required")
    try:
        p = urllib.parse.urlsplit(url.strip())
        port = p.port
    except ValueError:
        raise ServerListError("the address is not a valid URL") from None
    if p.scheme not in SCHEMES:
        raise ServerListError("the address must start with http:// or https://")
    if p.username is not None or p.password is not None or "@" in p.netloc:
        raise ServerListError("the address must not carry a login; put "
                              "credentials in a secret header")
    if p.query or p.fragment or "?" in url or "#" in url:
        raise ServerListError("the address must not carry a query (?...) or a "
                              "fragment (#...); put a key in a secret header")
    host = p.hostname
    if not host or any(ord(c) < 0x21 or ord(c) >= 0x7f for c in host):
        raise ServerListError("the address needs a plain ASCII host name "
                              "(an international name in its xn-- form)")
    if port is not None and not 1 <= port <= 65535:
        raise ServerListError("the address's port must be from 1 to 65535")
    path = p.path or "/"
    if any(ord(c) < 0x21 or ord(c) >= 0x7f for c in path):
        raise ServerListError("the address's path may hold only plain ASCII "
                              "characters without spaces (write others "
                              "percent-encoded, as in %C3%A9)")
    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc += f":{port}"
    return f"{p.scheme}://{netloc}{path}"


def header_problem(name: Any, value: Any) -> str | None:
    if not isinstance(name, str) or not HEADER_NAME_RE.match(name):
        return "a header name may hold only letters, digits and - _ . ! # $ % & ' * + ^ ` | ~"
    if name.lower() in ("host", "content-length", "transfer-encoding", "connection"):
        return f"the header {name} is set by the gateway and cannot be a secret header"
    if not isinstance(value, str) or not value:
        return f"the header {name} needs a value"
    if any(c in value for c in "\r\n\0"):
        return f"the value of the header {name} must be a single line"
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        # http.client can send nothing else in a header.
        return (f"the value of the header {name} may hold only Latin-1 "
                "characters (a key or token normally does)")
    return None


def entry_problem(name: Any, entry: Any) -> str | None:
    """Why (name, entry) is not a valid server, or None. Used both for input
    and for judging a file read from disk."""
    if not isinstance(name, str) or not NAME_RE.match(name):
        return ("a server name starts with a lowercase letter and holds only "
                "lowercase letters, digits and dashes")
    if not isinstance(entry, dict):
        return "a server must be an object"
    if "run" in entry:
        if set(entry) - RUN_ENTRY_KEYS:
            return "a server holds an unknown field"
        problem = mcp_run.run_problem(entry["run"])
        if problem:
            return problem
        try:
            if normalize_url(entry_url(name, entry)) != entry_url(name, entry):
                return "a server's address is not in its stored form"
        except ServerListError as e:
            return str(e)
    else:
        if set(entry) - ENTRY_KEYS:
            return "a server holds an unknown field"
        try:
            if normalize_url(entry.get("url")) != entry.get("url"):
                return "a server's address is not in its stored form"
        except ServerListError as e:
            return str(e)
    desc = entry.get("description", "")
    if not isinstance(desc, str) or any(c in desc for c in "\r\n\0"):
        return "a description must be a single line of text"
    headers = entry.get("headers", {})
    if not isinstance(headers, dict):
        return "the secret headers must be an object"
    for hn, hv in headers.items():
        problem = header_problem(hn, hv)
        if problem:
            return problem
    if "default" in entry and entry["default"] is not True:
        return "a server's tick for new projects is either on or left out"
    return None


def is_run(entry: dict[str, Any]) -> bool:
    return "run" in entry


def entry_url(name: str, entry: dict[str, Any]) -> str:
    """The address the gateway forwards to: typed for an address server,
    derived from the name for a server RS runs."""
    if is_run(entry):
        return mcp_run.url_for(name, entry["run"])
    return entry["url"]


def judge(raw: bytes) -> tuple[str, dict[str, Any], str | None]:
    """(state, data, why) for the bytes of a list file."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return DAMAGED, empty(), "it is not valid JSON"
    if not isinstance(data, dict):
        return DAMAGED, empty(), "it does not hold a list object"
    version = data.get("version")
    if isinstance(version, int) and not isinstance(version, bool) \
            and version > max(READABLE_VERSIONS):
        return NEWER, empty(), None
    # `True == 1`: a boolean is not a version.
    if isinstance(version, bool) or version not in READABLE_VERSIONS \
            or set(data) != {"version", "servers"} \
            or not isinstance(data["servers"], dict):
        return DAMAGED, empty(), "it does not have the expected shape"
    for name, entry in data["servers"].items():
        if entry_problem(name, entry):
            return DAMAGED, empty(), "it holds a server that is not valid"
        if (version == 1 and is_run(entry)) or (
                version == 2 and is_run(entry) and mcp_run.is_package(entry["run"])) or (
                version < 4 and "default" in entry):
            return DAMAGED, empty(), "it holds a server that is not valid"
    return OK, data, None


def read(path: Path | None = None) -> tuple[str, dict[str, Any], str | None]:
    """The ONE reader: (state, data, why). An absent file is an empty list."""
    path = paths.mcp_servers_file() if path is None else path
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return OK, empty(), None
    except OSError as e:
        return DAMAGED, empty(), f"it cannot be read: {e.strerror or 'read failed'}"
    return judge(raw)


def load() -> dict[str, Any]:
    """The list, or a refusal naming what the operator can do."""
    state, data, why = read()
    if state == NEWER:
        raise ServerListError(NEWER_TEXT)
    if state == DAMAGED:
        raise ServerListError(DAMAGED_TEXT.format(why=why))
    return data


def _write_private(target: Path, text: str) -> None:
    """Write through a fresh 0600 temp + rename (never opens an existing name)."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def save(data: dict[str, Any]) -> None:
    """Always written at VERSION, whatever version it was read at."""
    try:
        _write_private(paths.mcp_servers_file(), _dump(dict(data, version=VERSION)))
    except OSError as e:
        raise ServerListError("cannot save the MCP server list on the host "
                              f"({e.strerror or 'write failed'})") from e


def rendered(data: dict[str, Any]) -> dict[str, Any]:
    """What the gateway mounts: per server its address (derived for a server
    RS runs), its secret headers and its description — never a run server's
    image, settings or anything else of its `run` record, nor the tick for
    new projects. RS's own search
    entry is marked (search.PASS_CALLER_KEY): the gateway hands that server,
    and no other, the caller's project and consumer. The mark exists only in
    the rendering — the stored list keeps its format — and is decided here,
    by name and address, so no entry anyone else writes can carry it."""
    servers: dict[str, Any] = {}
    for name, entry in data["servers"].items():
        out: dict[str, Any] = {"url": entry_url(name, entry)}
        for key in ("description", "headers"):
            if key in entry:
                out[key] = entry[key]
        if search.is_rs_entry(name, entry):
            out[search.PASS_CALLER_KEY] = True
        servers[name] = out
    return {"version": RENDERED_VERSION, "servers": servers}


def render(data: dict[str, Any]) -> None:
    """Write the list where the gateway container reads it. The gateway's wiring
    table follows, since it leaves out the servers that are not on the list; one
    that cannot be made now stays as the gateway has it."""
    try:
        paths.gateway_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(paths.gateway_dir(), 0o700)
        _write_private(paths.gateway_dir() / RENDERED_NAME, _dump(rendered(data)))
    except OSError as e:
        raise ServerListError("cannot write the MCP gateway's server list on "
                              f"the host ({e.strerror or 'write failed'})") from e
    if read_grants()[0] == OK:
        render_grants()


@contextlib.contextmanager
def lock(blocking: bool = True) -> Iterator[None]:
    """Serialize list edits across processes. Holders do FILE work only (never
    a docker call, never a read from a terminal). `blocking=False` is the
    broker's form: one attempt, then Busy — its accept thread must not wait."""
    try:
        paths.mcp_servers_lock().parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(paths.mcp_servers_lock(), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as e:
        raise ServerListError("cannot lock the MCP server list on the host "
                              f"({e.strerror or 'open failed'})") from e
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Busy(BUSY_TEXT) from None
        except OSError as e:
            raise ServerListError("cannot lock the MCP server list on the host "
                                  f"({e.strerror or 'lock failed'})") from None
        yield
    finally:
        os.close(fd)


def public_view(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows a page or a listing may show: header NAMES only; for a server
    RS runs, where it comes from (`source`: its image, digest, port and path,
    or its registry, package, exact version, command and the runner image it
    was installed with), its arguments, data folder, destinations and
    settings — each setting's name and secret flag, and the value only of one
    that is not secret (a secret value is not on the list at all). `default`:
    whether the New Project window opens with it ticked."""
    rows = []
    for name, e in sorted(data["servers"].items()):
        row: dict[str, Any] = {"name": name,
                               "kind": "run" if is_run(e) else "address",
                               "url": entry_url(name, e),
                               "description": e.get("description", ""),
                               "headers": sorted(e.get("headers", {})),
                               "default": "default" in e}
        if is_run(e):
            run = e["run"]
            common = {
                "args": list(run["args"]), "data": run.get("data"),
                "settings": [dict({"name": sn, "secret": spec["secret"]},
                                  **({} if spec["secret"] else {"value": spec["value"]}))
                             for sn, spec in sorted(run["settings"].items())],
                "destinations": list(run["destinations"]),
                "stopped": run["stopped"]}
            if mcp_run.is_package(run):
                row["run"] = dict(common, source=mcp_run.SOURCE_PACKAGE,
                                  registry=run["registry"], package=run["package"],
                                  version=run["version"], command=run["command"],
                                  runner_id=run["runner_id"])
            else:
                row["run"] = dict(common, source="image", image=run["image"],
                                  digest=run["digest"], port=run["port"],
                                  path=run["path"])
        rows.append(row)
    return rows


# --- wiring: which consumer may use which server ------------------------------
# A consumer is one project's own agents ("agent") or one of its boxes
# ("box:<name>"). Each has a token; the gateway forwards a call only for a known
# token, arriving from that project's network, to a server on that consumer's
# list. Each project's part is a file of its own among its keys
# (paths.project_mcp_file: {"version", "subnet", "consumers"}), with the tokens in
# clear (0600, host only); what the gateway mounts is one table of them all, with
# the tokens' SHA-256.

GRANTS_RENDERED_NAME = "grants.json"
GRANTS_VERSION = 1
GRANTS_RENDERED_VERSION = 1
AGENT_CONSUMER = "agent"
BOX_CONSUMER_PREFIX = "box:"
# Project and box names as RS itself validates them (ASCII alnum first, then
# alnum, dash, underscore); re-checked here because the table is a file.
_NAME_PART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_TOKEN_RE = re.compile(r"^[0-9a-f]{64}$")

GRANTS_DAMAGED_TEXT = ("the MCP wiring of {why}; use Start with no wiring in "
                       "Services → MCP to discard it (the other projects keep theirs)")
GRANTS_NEWER_TEXT = ("the MCP wiring of {why}; update RS to use it (nothing was "
                     "changed)")


def new_token() -> str:
    """32 random bytes, hex: no `$`, no leading `!`, so both agents store and
    send it literally."""
    return secrets.token_hex(32)


def consumer_key(box: str | None) -> str:
    return AGENT_CONSUMER if box is None else BOX_CONSUMER_PREFIX + box


def consumer_problem(key: Any) -> str | None:
    if key == AGENT_CONSUMER:
        return None
    if isinstance(key, str) and key.startswith(BOX_CONSUMER_PREFIX) \
            and _NAME_PART_RE.match(key[len(BOX_CONSUMER_PREFIX):]):
        return None
    return "a consumer is the project's agent or one of its boxes"


def _subnet_ok(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return ipaddress.ip_network(value).version == 4
    except ValueError:
        return False


def _grants_shape_problem(data: dict) -> str | None:
    if set(data) != {"version", "subnet", "consumers"} \
            or not _subnet_ok(data["subnet"]) or not isinstance(data["consumers"], dict):
        return "it does not have the expected shape"
    for key, c in data["consumers"].items():
        if consumer_problem(key) or not isinstance(c, dict) \
                or set(c) != {"token", "servers"} \
                or not isinstance(c["token"], str) or not _TOKEN_RE.match(c["token"]) \
                or not isinstance(c["servers"], list) \
                or not all(isinstance(n, str) and NAME_RE.match(n) for n in c["servers"]) \
                or len(set(c["servers"])) != len(c["servers"]):
            return "it holds a consumer that is not valid"
    return None


def _read_project_grants(project: str) -> tuple[str, "dict[str, Any] | None", str | None]:
    """One project's file: (state, {"subnet", "consumers"} or None, why)."""
    if not _NAME_PART_RE.match(project):
        return OK, None, None                   # no project has such a name
    try:
        data = json.loads(paths.project_mcp_file(project).read_bytes())
    except FileNotFoundError:
        return OK, None, None
    except OSError as e:
        return DAMAGED, None, f"it cannot be read: {e.strerror or 'read failed'}"
    except (ValueError, RecursionError):
        return DAMAGED, None, "it is not valid JSON"
    if not isinstance(data, dict):
        return DAMAGED, None, "it does not hold an object"
    version = data.get("version")
    # `True == 1`: a boolean is not a version.
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return DAMAGED, None, "it does not have the expected shape"
    if version > GRANTS_VERSION:
        return NEWER, None, None
    problem = _grants_shape_problem(data)
    if problem:
        return DAMAGED, None, problem
    return OK, {"subnet": data["subnet"], "consumers": data["consumers"]}, None


def read_grants(project: str | None = None) -> tuple[str, dict[str, Any], str | None]:
    """The ONE reader of the wiring: (state, data, why). `data` is {"projects":
    {project: {"subnet", "consumers"}}}, of every project or of `project` alone.
    One without a file is not in it, nor is one whose file cannot be used:
    `state` is then DAMAGED (else NEWER), and `why` names each such project."""
    projects: dict[str, Any] = {}
    unusable: dict[str, list[str]] = {}
    for name in ([project] if project is not None
                 else [p.parent.name for p in paths.project_mcp_files()]):
        state, row, why = _read_project_grants(name)
        if row is not None:
            projects[name] = row
        elif state == DAMAGED:
            unusable.setdefault(state, []).append(f"project {name} cannot be used ({why})")
        elif state == NEWER:
            unusable.setdefault(state, []).append(
                f"project {name} was written by a newer version of RS than the one running")
    for state in (DAMAGED, NEWER):
        if state in unusable:
            return state, {"projects": projects}, ", and that of ".join(unusable[state])
    return OK, {"projects": projects}, None


def grants_error(state: str, why: str | None) -> str | None:
    """What a page or a refusal says of what read_grants gave; None when usable."""
    if state == OK:
        return None
    return (GRANTS_DAMAGED_TEXT if state == DAMAGED else GRANTS_NEWER_TEXT).format(why=why)


def load_grants(project: str | None = None) -> dict[str, Any]:
    state, data, why = read_grants(project)
    if state != OK:
        raise ServerListError(grants_error(state, why))
    return data


def save_grants(project: str, row: dict[str, Any]) -> None:
    """Write one project's wiring ({"subnet", "consumers"})."""
    try:
        paths.project_keys_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        _write_private(paths.project_mcp_file(project), _dump(dict(row, version=GRANTS_VERSION)))
    except OSError as e:
        raise ServerListError(f"cannot save the MCP wiring of project {project} on the host "
                              f"({e.strerror or 'write failed'})") from e


def remove_grants(project: str) -> bool:
    """Remove one project's wiring, usable or not; whether there was any."""
    try:
        paths.project_mcp_file(project).unlink()
    except FileNotFoundError:
        return False
    except OSError as e:
        raise ServerListError(f"cannot remove the MCP wiring of project {project} on the host "
                              f"({e.strerror or 'removal failed'})") from e
    return True


def gone_servers(names: list[str], listed: tuple[str, dict[str, Any], str | None]) -> list[str]:
    """Those of a grant's servers that are not on the list (`listed`: what read()
    gave). A list that cannot be used says nothing about them: none is gone."""
    state, data, _why = listed
    return [n for n in names if n not in data["servers"]] if state == OK else []


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def rendered_grants(data: dict[str, Any]) -> dict[str, Any]:
    """What the gateway mounts: tokens as digests only, each project's network
    range (a call must arrive from inside it), and of each consumer's servers
    those that are on the list."""
    listed = read()
    consumers: dict[str, Any] = {}
    subnets: dict[str, str] = {}
    for project, row in data["projects"].items():
        subnets[project] = row["subnet"]
        for key, c in row["consumers"].items():
            gone = gone_servers(c["servers"], listed)
            consumers[token_digest(c["token"])] = {
                "project": project, "consumer": key,
                "servers": [n for n in c["servers"] if n not in gone]}
    return {"version": GRANTS_RENDERED_VERSION, "consumers": consumers, "subnets": subnets}


def render_grants() -> None:
    """Make the gateway's wiring table from every project's file. One that
    cannot be used refuses it, and the gateway keeps the table it has: without
    that project's part it would stop answering it."""
    data = load_grants()
    try:
        paths.gateway_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(paths.gateway_dir(), 0o700)
        _write_private(paths.gateway_dir() / GRANTS_RENDERED_NAME, _dump(rendered_grants(data)))
    except OSError as e:
        raise ServerListError("cannot write the MCP gateway's wiring table on "
                              f"the host ({e.strerror or 'write failed'})") from e
    # Every wiring change passes through here, so the webui's Aldine tab record
    # (which projects have a consumer wired to `aldine`) follows it.
    try:
        aldine.write_tab_record(data)
    except OSError as e:
        raise ServerListError("cannot write the Aldine tab record on the host "
                              f"({e.strerror or 'write failed'})") from e


def gateway_address(subnet: str) -> str:
    """The gateway's fixed address on a project network: the last usable host
    address of that network's range. Raises ValueError for a range with no
    room (a /31 or /32), which RS never creates."""
    net = ipaddress.ip_network(subnet)
    if net.version != 4 or net.num_addresses < 4:
        raise ValueError("no room for a gateway address")
    return str(net.broadcast_address - 1)


def wired_to(data: dict[str, Any], server: str) -> list[tuple[str, str]]:
    """(project, consumer) pairs that have `server`, sorted."""
    return sorted((project, key)
                  for project, row in data["projects"].items()
                  for key, c in row["consumers"].items() if server in c["servers"])
