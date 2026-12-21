"""workflow — the workflow manifest schema + store catalog.

Stdlib only (the host CLI imports it; it must not drag docker/yaml deps). A
*workflow* is what the user ultimately launches: a declaration of `substrate +
payload (+ surfacing)`. This module is the data layer — the JSON schema, its
validator, and `load_catalog()` that merges the in-repo built-ins with a
host-side BYO registry. Nothing here touches container lifecycle; `create()`
wiring + the `--type` replacement + the rs-sandbox-dind rename are a LATER slice
(WORKFLOW_TAXONOMY — the breaking create-wiring pass), and the harness
(`repo+setup` / `image_overlay` execution), tab/mcp-export surfacing, and the
BYO `workflow add` writer are later still. So `tabs`/`mcp_exports`/`resources`
are *shape-validated but unconsumed* here, and there is intentionally no `lock()`
(it lands with the writer).

Two on-disk shapes, ONE in-memory validator:
  • built-in file  workflows/<name>.json  — a bare, name-BEARING manifest object
  • BYO registry   ~/.research-sandbox/workflow-registry.json — a {version,
    workflows} envelope keyed by name; entries do NOT repeat the name
`load_catalog()` normalizes both to one `{name: manifest}` map (injecting the
registry key as `name` for BYO entries), so `_validate_entry` only ever sees a
name-bearing dict.
"""

from __future__ import annotations

import json
import re
import stat
from pathlib import Path
from typing import Any

# Built-in manifests are tracked product data at the repo root; the BYO registry
# is host-side, mirroring the MCP / sandbox registries.
BUILTIN_DIR = Path(__file__).resolve().parent.parent / "workflows"
REGISTRY_DIR = Path.home() / ".research-sandbox"
REGISTRY_PATH = REGISTRY_DIR / "workflow-registry.json"
# How a refusal names the registry. Browser-reachable (the broker relays a
# WorkflowError's text), so it names neither the file nor its folder.
REGISTRY_TEXT = "the workflow registry on the host"

VERSION = 1

# Substrate values mirror cli/rscore.py's Substrate enum. Duplicated as bare
# strings (not imported) to keep this module stdlib-light and independently
# importable; keep in lockstep with rscore.Substrate if a substrate is added.
SUBSTRATES = ("docker", "dind-sysbox")

# tabs[].kind mirrors the webui services.py contract (keep it in lockstep);
# mcp_exports[].transport names the transports a manifest may declare.
TAB_KINDS = ("http", "ssh")
EXPORT_TRANSPORTS = ("http", "sse")

# Per-flavor service defaults (STAGE_EDITOR_DIST slice 2): a manifest may declare
# `services: {<id>: <bool>}` to override the create-time default for a service —
# e.g. the `sandbox` workflow sets {"code-server": false} for a lean box. Mirror
# rscore.KNOWN_SERVICES / ALWAYS_ON_SERVICES (kept here as bare strings to keep
# this module stdlib-light + independently importable; lockstep with rscore).
SERVICE_IDS = ("supervisor", "code-server", "reader", "node")
ALWAYS_ON_SERVICE_IDS = ("supervisor",)

# Create-window presentation (STAGE_STORE_WORKFLOWS). `group` buckets a workflow
# under one of the New Project window's section headers; `tags` are the small
# visual chips on a create card. Both are presentation-only — consumed by the
# webui, never by the lifecycle. A group-less manifest falls into Store (the
# webui's catch-all bucket), so `group` is optional, not required.
GROUPS = ("research", "base", "store")
TAG_VALUES = ("research", "code", "dind", "data")

NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
# A surfacing path (tab path, proxy mount): absolute, no '..' segments.
PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]*$")
# A TCP port: the kernel's 1–65535 range. Not a tuning knob — the protocol bound.
PORT_MIN, PORT_MAX = 1, 65535

# A web app the project runs itself and the webui shows as a tab that follows
# the browser's address: {port, label, start} (the box preset's `web`; built-in
# docker workflows only). `instructions` is RS's text for the project's agent
# (written into its home rules folder), folded in from the sibling workflows/<name>.instructions.md of a built-in (never JSON).
_ALLOWED_KEYS = {"name", "substrate", "image_overlay", "repo", "ref", "setup",
                 "tabs", "mcp_exports", "resources", "services", "description",
                 "greeting", "title", "group", "tags", "agents", "dev", "web",
                 "instructions", "gitea_history", "memory", "subagents",
                 "companion", "tracking", "tagline", "egress_hosts"}
_WEB_KEYS = {"port", "label", "start"}
# MIRROR of rscore's top-level exported-port rule (_EXPORT_RESERVED_PORTS and
# the box editor + box loopback bands, _EXPORT_BOX_EDITOR_PORT_LO ..
# _EXPORT_BOX_LOOPBACK_PORT_HI): a workflow's web app becomes a top-level
# exported port, so its port must be one that rule accepts. This module stays
# importable without rscore, hence the copy (pytest-pinned to the original).
WEB_RESERVED_PORTS = frozenset({22, 8443, 8444, 8445, 8446})
WEB_RESERVED_BAND = (8500, 8699)  # inclusive
# An `egress_hosts` entry: a host the workflow's project needs under the
# allowlist egress (an exact DNS name, or `*.` and one for its subdomains).
# MIRROR of rscore.allowlist_entry's rule (labels of letters, digits and
# hyphens, 1 to 63 characters each, at most 253 in all: DNS's own limits; the
# last label not all digits), lower-case as manifests are written; this module
# stays importable without rscore, hence the copy (pytest-pinned to the
# original).
EGRESS_HOST_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
EGRESS_HOST_LABEL_MAX = 63
EGRESS_HOST_NAME_MAX = 253


def valid_egress_host(v: Any) -> bool:
    """Whether `v` is one allowlist entry as a manifest writes it."""
    if not isinstance(v, str):
        return False
    name = v[2:] if v.startswith("*.") else v
    labels = name.split(".")
    return (bool(name) and len(name) <= EGRESS_HOST_NAME_MAX
            and all(EGRESS_HOST_LABEL_RE.match(lb) and len(lb) <= EGRESS_HOST_LABEL_MAX
                    for lb in labels)
            and not labels[-1].isdigit())


_TAB_KEYS = {"name", "port", "kind", "path"}
_EXPORT_KEYS = {"name", "port", "transport"}
_RESOURCE_KEYS = {"memory", "cpus"}


class WorkflowError(Exception):
    pass


# ---------------------------------------------------------------------------
# Validation — one entry-validator over a normalized, name-bearing manifest.
# ---------------------------------------------------------------------------


def _is_str(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def _valid_port(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and PORT_MIN <= v <= PORT_MAX


def _validate_path(label: str, p: Any) -> list[str]:
    if not isinstance(p, str) or not PATH_RE.match(p) \
            or any(seg == ".." for seg in p.split("/")):
        return [f"{label}: must match {PATH_RE.pattern!r} with no '..' segments, got {p!r}"]
    return []


def _validate_tabs(name: str, tabs: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(tabs, list):
        return [f"{name!r}: 'tabs' must be a list"]
    for i, t in enumerate(tabs):
        p = lambda m: f"{name!r}: tabs[{i}]: {m}"
        if not isinstance(t, dict):
            out.append(p("must be an object"))
            continue
        if not _is_str(t.get("name")):
            out.append(p("name must be a non-empty string"))
        if not _valid_port(t.get("port")):
            out.append(p(f"port must be an int in {PORT_MIN}–{PORT_MAX}"))
        if t.get("kind") not in TAB_KINDS:
            out.append(p(f"kind must be one of {TAB_KINDS}, got {t.get('kind')!r}"))
        out += [p(m) for m in _validate_path("path", t.get("path"))]
        extras = set(t) - _TAB_KEYS
        if extras:
            out.append(p(f"unknown keys: {sorted(extras)}"))
    return out


def _validate_mcp_exports(name: str, exports: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(exports, list):
        return [f"{name!r}: 'mcp_exports' must be a list"]
    for i, x in enumerate(exports):
        p = lambda m: f"{name!r}: mcp_exports[{i}]: {m}"
        if not isinstance(x, dict):
            out.append(p("must be an object"))
            continue
        if not _is_str(x.get("name")):
            out.append(p("name must be a non-empty string"))
        if not _valid_port(x.get("port")):
            out.append(p(f"port must be an int in {PORT_MIN}–{PORT_MAX}"))
        if x.get("transport") not in EXPORT_TRANSPORTS:
            out.append(p(f"transport must be one of {EXPORT_TRANSPORTS}, got {x.get('transport')!r}"))
        extras = set(x) - _EXPORT_KEYS
        if extras:
            out.append(p(f"unknown keys: {sorted(extras)}"))
    return out


def _validate_resources(name: str, res: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(res, dict):
        return [f"{name!r}: 'resources' must be an object"]
    for k in ("memory", "cpus"):
        if k in res and not _is_str(res[k]):
            out.append(f"{name!r}: resources.{k} must be a non-empty string")
    extras = set(res) - _RESOURCE_KEYS
    if extras:
        out.append(f"{name!r}: resources unknown keys: {sorted(extras)}")
    return out


def _validate_services(name: str, services: Any) -> list[str]:
    """A `services` override map: {<known service id>: <bool>}. Unknown ids and
    always-on services (which rscore forces True regardless) are config errors."""
    if not isinstance(services, dict):
        return [f"{name!r}: 'services' must be an object"]
    out: list[str] = []
    for k, v in services.items():
        if k not in SERVICE_IDS:
            out.append(f"{name!r}: services unknown id {k!r} (known: {SERVICE_IDS})")
        elif k in ALWAYS_ON_SERVICE_IDS:
            out.append(f"{name!r}: services cannot set always-on service {k!r}")
        if not isinstance(v, bool):
            out.append(f"{name!r}: services.{k} must be a boolean, got {v!r}")
    return out


def _validate_entry(name: Any, m: Any) -> list[str]:
    """Validate one normalized (name-bearing) manifest dict."""
    if not isinstance(m, dict):
        return [f"{name!r}: manifest must be an object"]
    p = lambda msg: f"{name!r}: {msg}"
    out: list[str] = []

    nm = m.get("name")
    if not isinstance(nm, str) or not NAME_RE.match(nm or ""):
        out.append(p(f"name must match {NAME_RE.pattern!r}, got {nm!r}"))

    if m.get("substrate") not in SUBSTRATES:
        out.append(p(f"substrate must be one of {SUBSTRATES}, got {m.get('substrate')!r}"))

    # Payload: image_overlay (the base image) and repo/ref/setup (the create-time
    # light-path clone) may COEXIST — the store workflows bake `rs-sandbox-dind`
    # AND clone a repo onto the supervisor at create (_run_light_harness runs for
    # the dind branch independent of the overlay). The only structural rule is
    # that a repo must pin a ref.
    overlay = m.get("image_overlay")
    repo = m.get("repo")
    ref = m.get("ref")
    setup = m.get("setup")
    if overlay is not None and not _is_str(overlay):
        out.append(p("image_overlay must be a non-empty string or null"))
    if repo is not None and not _is_str(repo):
        out.append(p("repo must be a non-empty string or null"))
    if ref is not None and not _is_str(ref):
        out.append(p("ref must be a non-empty string or null"))
    if setup is not None and not _is_str(setup):
        out.append(p("setup must be a non-empty string or null"))
    if _is_str(repo) and not _is_str(ref):
        out.append(p("ref is required when repo is set (pin the clone — no drift)"))

    if "tabs" in m:
        out += _validate_tabs(nm if isinstance(nm, str) else str(name), m["tabs"])
    if "mcp_exports" in m:
        out += _validate_mcp_exports(nm if isinstance(nm, str) else str(name), m["mcp_exports"])
    if "resources" in m:
        out += _validate_resources(nm if isinstance(nm, str) else str(name), m["resources"])
    if "services" in m:
        out += _validate_services(nm if isinstance(nm, str) else str(name), m["services"])

    if "description" in m and not _is_str(m["description"]):
        out.append(p("description must be a non-empty string"))

    # greeting — the in-container starting message (STAGE_SPAWN_GREETING),
    # distinct from `description` (the browser card blurb). Optional; like the
    # repo/ref/setup payload fields it may be a non-empty string OR null (the
    # null-allowing form, NOT description's stricter "present ⇒ non-empty").
    if m.get("greeting") is not None and not _is_str(m.get("greeting")):
        out.append(p("greeting must be a non-empty string or null"))

    # title — the create card's display name (STAGE_STORE_WORKFLOWS). `name` is a
    # slug (file stem, NAME_RE) and can't hold "[user]/[repo]"; `title` carries it.
    if "title" in m and not _is_str(m["title"]):
        out.append(p("title must be a non-empty string"))

    # tagline — one functional sentence the create card shows instead of the
    # description, and the create window under the workflow's name (the full
    # description stays one Details click away).
    if "tagline" in m and not _is_str(m["tagline"]):
        out.append(p("tagline must be a non-empty string"))

    # dev — marks the gitea dev lane (STAGE_DEV_GITEA): a dev-flagged workflow
    # REQUIRES --dev-repo at create. Semantic coupling (must derive the
    # sandbox-dind flavor) is enforced in CreateRequest.from_kwargs against the
    # DERIVED type — the single resolve choke point — not against raw manifest
    # fields here.
    if "dev" in m and not isinstance(m["dev"], bool):
        out.append(p(f"dev must be a boolean, got {m.get('dev')!r}"))

    # group — the New Project window section; optional (a group-less manifest
    # buckets into Store webui-side), ∈ GROUPS when present.
    if "group" in m and m["group"] not in GROUPS:
        out.append(p(f"group must be one of {GROUPS}, got {m.get('group')!r}"))

    # tags — small create-card chips; optional list drawn from the known set the
    # webui knows how to color.
    if "tags" in m and not (isinstance(m["tags"], list)
                            and all(t in TAG_VALUES for t in m["tags"])):
        out.append(p(f"tags must be a list of {TAG_VALUES}, got {m.get('tags')!r}"))

    # agents — default agent enable-set preset (mirrors `services`). Shape-checked
    # here (list of non-empty strings); membership in rscore.KNOWN_AGENTS is
    # delegated to CreateRequest.from_kwargs, since this module stays stdlib-light
    # (no rscore import). The docker store workflows carry ["claude"] for claude-on.
    if "agents" in m and not (isinstance(m["agents"], list)
                              and all(_is_str(a) for a in m["agents"])):
        out.append(p(f"agents must be a list of non-empty strings, got {m.get('agents')!r}"))

    # web — the project keeps `start` running with its tab's address in
    # $RS_WEB_ADDRESS and the webui shows `port` as a tab named `label`. Only the
    # docker substrate's image carries the loop that runs it. It needs a setup
    # (the app is started only once the setup has run, and the setup is re-run
    # in /workspace after a rebuild — so no repo clone, which would run it
    # inside the clone the first time and in /workspace afterwards).
    if "web" in m:
        w = m["web"]
        if not isinstance(w, dict) or set(w) != _WEB_KEYS:
            out.append(p("web must be an object with exactly port, label, start"))
        else:
            port = w.get("port")
            if (not _valid_port(port) or port in WEB_RESERVED_PORTS
                    or WEB_RESERVED_BAND[0] <= port <= WEB_RESERVED_BAND[1]):
                out.append(p(f"web.port must be a TCP port other than "
                             f"{sorted(WEB_RESERVED_PORTS)} and "
                             f"{WEB_RESERVED_BAND[0]}-{WEB_RESERVED_BAND[1]}, "
                             f"got {port!r}"))
            if not _is_str(w.get("label")):
                out.append(p("web.label must be a non-empty string"))
            if not _is_str(w.get("start")):
                out.append(p("web.start must be a non-empty string"))
        if m.get("substrate") != "docker":
            out.append(p("web applies only to the docker substrate"))
        if not _is_str(setup):
            out.append(p("web requires a setup (the app starts only after the "
                         "setup ran)"))
        if repo is not None or ref is not None:
            out.append(p("web forbids repo/ref (the setup re-runs in /workspace)"))

    # gitea_history — the project may keep its notes' history on the shared
    # Gitea (the box catalog's key). Only a web-app workflow: the history step
    # writes into the image-resident home, and only a web-app project re-runs
    # its steps after a rebuild.
    if "gitea_history" in m:
        if not isinstance(m["gitea_history"], bool):
            out.append(p(f"gitea_history must be a boolean, got "
                         f"{m.get('gitea_history')!r}"))
        elif m["gitea_history"] and "web" not in m:
            out.append(p("gitea_history requires web"))

    # instructions — RS's text for the project's agent, written into its home
    # rules folder at every start. Folded in from the built-in's sibling file.
    # Only where the host writes that file: a docker project, or a dind one on
    # the rs-sandbox-dind image (rs-supervisor writes its own at boot). A dev
    # project's file is the dev text, so the two never meet on one entry.
    if "instructions" in m:
        if not _is_str(m["instructions"]):
            out.append(p("instructions must be a non-empty string"))
        if not (m.get("substrate") == "docker"
                or (m.get("substrate") == "dind-sysbox"
                    and m.get("image_overlay") == "rs-sandbox-dind")):
            out.append(p("instructions apply only to the docker substrate, or "
                         "to dind-sysbox with the rs-sandbox-dind image (the "
                         "projects whose instruction file the host writes)"))
        if m.get("dev"):
            out.append(p("instructions and dev cannot be set together (a dev "
                         "project's instruction file is the dev text)"))

    # memory — the project's agent keeps RS's research memory (the rs-memory
    # command, its hooks and skills): the researcher and companion types. Only
    # on the rs-sandbox-dind image, which carries the command, and never with
    # dev.
    if "memory" in m:
        if not isinstance(m["memory"], bool):
            out.append(p(f"memory must be a boolean, got {m.get('memory')!r}"))
        elif m["memory"]:
            if not (m.get("substrate") == "dind-sysbox"
                    and m.get("image_overlay") == "rs-sandbox-dind"):
                out.append(p("memory applies only to dind-sysbox with the rs-sandbox-dind image"))
            if m.get("dev"):
                out.append(p("memory and dev cannot be set together"))

    # subagents — the researcher's parallel helpers (the analyst, and the
    # surveyor under Claude) and a finding's two checks (re-run, referee):
    # the researcher type; the lab type's helpers, which record into its
    # research record. It extends the memory or the record, so it needs one.
    if "subagents" in m:
        if not isinstance(m["subagents"], bool):
            out.append(p(f"subagents must be a boolean, got {m.get('subagents')!r}"))
        elif (m["subagents"] and m.get("memory") is not True
                and m.get("tracking") is not True):
            out.append(p("subagents requires memory or tracking"))

    # companion — the researcher for one-off and mixed tasks (one folder per
    # task, standing preferences instead of a line of inquiry and beliefs,
    # claims only when the PI asks): the companion project type. It shapes
    # the memory, so it needs it, and it has no helpers or checks.
    if "companion" in m:
        if not isinstance(m["companion"], bool):
            out.append(p(f"companion must be a boolean, got {m.get('companion')!r}"))
        elif m["companion"]:
            if m.get("memory") is not True:
                out.append(p("companion requires memory"))
            if m.get("subagents") is True:
                out.append(p("companion and subagents cannot be set together"))

    # tracking — the project's research record (one SQLite file behind a
    # service in the project container, and the rs-track command): the lab
    # type. Only on the rs-sandbox-dind image, which carries both, and never
    # with dev.
    if "tracking" in m:
        if not isinstance(m["tracking"], bool):
            out.append(p(f"tracking must be a boolean, got {m.get('tracking')!r}"))
        elif m["tracking"]:
            if not (m.get("substrate") == "dind-sysbox"
                    and m.get("image_overlay") == "rs-sandbox-dind"):
                out.append(p("tracking applies only to dind-sysbox with the rs-sandbox-dind image"))
            if m.get("dev"):
                out.append(p("tracking and dev cannot be set together"))

    # egress_hosts — the hosts a project of this workflow needs when its
    # egress is the allowlist (what the workflow itself fetches: a repo it
    # clones at create), shown in the project's list as "required by
    # workflow <name>". A list of entries, each an exact host or *.domain.
    if "egress_hosts" in m:
        hosts = m["egress_hosts"]
        if not (isinstance(hosts, list) and all(valid_egress_host(h) for h in hosts)):
            out.append(p(f"egress_hosts must be a list of lower-case host names or "
                         f"*.domain entries, got {hosts!r}"))

    extras = set(m) - _ALLOWED_KEYS
    if extras:
        out.append(p(f"unknown keys: {sorted(extras)}"))
    return out


def _validate_envelope(data: Any) -> list[str]:
    """Validate the BYO registry wrapper (not its entries — load_registry does
    that on the normalized, name-injected dicts)."""
    if not isinstance(data, dict):
        return ["registry root must be a JSON object"]
    errs: list[str] = []
    if data.get("version") != VERSION:
        errs.append(f"version must be {VERSION}, got {data.get('version')!r}")
    if not isinstance(data.get("workflows"), dict):
        errs.append("'workflows' must be an object")
    extras = set(data) - {"version", "workflows"}
    if extras:
        errs.append(f"registry unknown keys: {sorted(extras)}")
    return errs


# ---------------------------------------------------------------------------
# Loaders.
# ---------------------------------------------------------------------------


def empty_registry() -> dict[str, Any]:
    return {"version": VERSION, "workflows": {}}


def load_builtins(builtin_dir: Path = BUILTIN_DIR) -> dict[str, dict]:
    """Read + validate every workflows/<name>.json built-in (bare name-bearing
    manifests). Raises WorkflowError on a malformed file, a name/file mismatch,
    or a duplicate name."""
    out: dict[str, dict] = {}
    if not builtin_dir.is_dir():
        return out
    for f in sorted(builtin_dir.glob("*.json")):
        try:
            m = json.loads(f.read_text())
        except json.JSONDecodeError as e:
            raise WorkflowError(f"builtin {f.name}: not valid JSON: {e}") from e
        # A built-in's agent instructions live in a sibling markdown file
        # (readable as a document), folded in here, never in the JSON.
        if isinstance(m, dict):
            if "instructions" in m:
                raise WorkflowError(
                    f"builtin {f.name}: 'instructions' belongs in the sibling "
                    f"{f.stem}.instructions.md, not the JSON")
            sidecar = builtin_dir / f"{f.stem}.instructions.md"
            if sidecar.is_file():
                m["instructions"] = sidecar.read_text()
        errs = _validate_entry(f.stem, m)
        if errs:
            raise WorkflowError(f"builtin {f.name}: " + "; ".join(errs))
        nm = m["name"]
        if nm != f.stem:
            raise WorkflowError(
                f"builtin {f.name}: name {nm!r} must match filename stem {f.stem!r}")
        if nm in out:
            raise WorkflowError(f"duplicate built-in workflow name {nm!r}")
        out[nm] = m
    return out


def load_registry(path: Path = REGISTRY_PATH) -> dict[str, dict]:
    """Read + validate the host-side BYO registry. Missing file → {}. Entries
    are keyed by name and must NOT repeat it; the key is injected as `name`
    before per-entry validation so one validator serves both shapes.

    Every failure is a WorkflowError whose text names no file and no path (it
    reaches the browser through the broker): an unreadable file or folder,
    something other than a regular file at the path, bytes that are not UTF-8,
    or text that is not JSON. Missing (a dangling link included) is "no custom
    workflows", never a refusal. An explicit stat() rather than is_file(),
    which would hide an unreadable folder as a missing file."""
    try:
        st = path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as e:
        raise WorkflowError(
            f"{REGISTRY_TEXT} cannot be read ({e.strerror or 'read failed'})") from e
    if not stat.S_ISREG(st.st_mode):
        raise WorkflowError(f"{REGISTRY_TEXT} is not a file")
    try:
        raw = path.read_bytes()
    except OSError as e:
        raise WorkflowError(
            f"{REGISTRY_TEXT} cannot be read ({e.strerror or 'read failed'})") from e
    # Decoded explicitly (JSON is UTF-8): json.loads on bytes would guess a
    # UTF-16 encoding from a byte-order mark. UnicodeDecodeError and
    # JSONDecodeError are both ValueErrors, so they are caught first.
    try:
        data = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError as e:
        raise WorkflowError(f"{REGISTRY_TEXT} is not UTF-8 text") from e
    except json.JSONDecodeError as e:
        raise WorkflowError(
            f"{REGISTRY_TEXT} is not valid JSON (line {e.lineno} column "
            f"{e.colno}: {e.msg})") from e
    except (ValueError, RecursionError) as e:
        raise WorkflowError(
            f"{REGISTRY_TEXT} is not valid JSON (nested too deeply or out of "
            f"range)") from e
    errs = _validate_envelope(data)
    if errs:
        raise WorkflowError("registry validation failed:\n  " + "\n  ".join(errs))
    out: dict[str, dict] = {}
    for name, entry in data["workflows"].items():
        if not isinstance(name, str) or not NAME_RE.match(name):
            raise WorkflowError(f"registry: invalid workflow name {name!r}")
        if isinstance(entry, dict) and "name" in entry:
            raise WorkflowError(
                f"registry: entry {name!r} must not repeat the 'name' field "
                "(entries are keyed by name)")
        m = dict(entry) if isinstance(entry, dict) else entry
        if isinstance(m, dict):
            m["name"] = name
        ev = _validate_entry(name, m)
        if ev:
            raise WorkflowError(f"registry: " + "; ".join(ev))
        # A web app is started without being asked for and gets a tab of its
        # own, instructions are staged into the project, and history wires an
        # RS-owned Gitea account in: built-in workflows only (the loader is the
        # one place that knows the source).
        for k in ("web", "instructions", "gitea_history", "memory",
                  "subagents", "companion", "tracking"):
            if isinstance(m, dict) and k in m:
                raise WorkflowError(
                    f"registry: entry {name!r}: {k} is reserved for the "
                    f"built-in workflows")
        out[name] = m
    return out


def load_catalog(builtin_dir: Path = BUILTIN_DIR,
                 registry_path: Path = REGISTRY_PATH) -> list[dict]:
    """The store catalog: built-ins + BYO, normalized to a single list of
    manifests sorted by name, each tagged with a non-schema `source`
    ('builtin'|'byo'). A BYO name shadowing a built-in is an error, not a silent
    override."""
    builtins = load_builtins(builtin_dir)
    byo = load_registry(registry_path)
    catalog: list[dict] = []
    for nm, m in builtins.items():
        e = dict(m)
        e["source"] = "builtin"
        catalog.append(e)
    for nm, m in byo.items():
        if nm in builtins:
            raise WorkflowError(
                f"BYO workflow {nm!r} shadows a built-in of the same name; rename it")
        e = dict(m)
        e["source"] = "byo"
        catalog.append(e)
    return sorted(catalog, key=lambda e: e["name"])


def payload_kind(m: dict) -> str:
    """The manifest's payload facets for `workflow list`, every present one
    named: an image overlay, a repo clone, or both (a store workflow may bake
    an image AND clone a repo, and hiding the second facet behind the first
    made such rows read as overlay-only). `bare` when it carries neither."""
    facets = []
    if _is_str(m.get("image_overlay")):
        facets.append(f"overlay:{m['image_overlay']}")
    if _is_str(m.get("repo")):
        facets.append(f"repo:{m['repo']}")
    return " + ".join(facets) if facets else "bare"
