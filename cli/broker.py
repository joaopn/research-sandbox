"""broker — host-side daemon that exposes a closed lifecycle verb vocabulary
over a unix-domain socket, so a future browser surface can drive project
lifecycle without ever holding a docker socket.

Runs as the user, with the user's existing docker access. Opt-in
(`research broker start`); with it stopped the CLI-first system is unchanged.

Wire protocol — length-prefixed JSON over a unix socket (no HTTP, no network
listener). One request per connection:

    →  [4-byte big-endian length] [UTF-8 JSON: {"verb": <str>, "args": {…}, "token"?: <str>}]
    ←  [4-byte big-endian length] [UTF-8 JSON reply]
        success:  {"ok": true,  "result": <verb result>}
        failure:  {"ok": false, "error": {"kind": <str>, "message": <str>}}

  `token` is optional and backward-compatible: read verbs (`list`/`status`)
  omit it; write verbs require it; `login` returns a fresh one.

Containment, by construction:
  * **Closed verb allowlist** (`VERBS`) — a request can only name a verb in
    this dict; never a docker passthrough. **Deny-by-default gating**: a verb
    in `VERBS` but not in the `OPEN_VERBS` read allowlist requires a valid
    session token, so a newly-added verb is gated automatically. `login`
    (auth, no docker capability) lives outside `VERBS` on a distinct path.
  * **Filesystem-gated** — the socket lives 0600 in the user's own tree; the
    server additionally verifies the peer's uid via SO_PEERCRED (defence in
    depth atop the file perms).
  * **Bounded input** — a request frame larger than MAX_REQUEST_BYTES is
    rejected before its body is read.
  * **Verb failures don't kill the daemon** — a verb that calls rscore.die()
    raises SystemExit; the dispatcher catches it and returns an error envelope
    (the same SystemExit channel the CLI lets exit the process).

Requests are handled one at a time (a single local operator). Serial handling
also keeps the stderr-capture below race-free. Anything slow never runs on
that one thread: builds, reviews, dev provisions and project start/stop/update
each run in a DETACHED child (the lanes below), so the daemon keeps answering
while they work.

The daemon imports its `cli/` modules once, at start, and serves those bytes
until it is restarted. So it records what it loaded (a content hash per loaded
`cli/` file, in paths.broker_code_file) and says when the files on disk no longer
match: `broker status` / `broker start` print it, and every reply from such a
daemon carries `"stale": true` (absent otherwise). It keeps serving either way;
restarting is the operator's call.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import io
import json
import os
import re
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

# broker lives in cli/; make sibling modules importable when run directly.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import rscore  # noqa: E402
import broker_auth  # noqa: E402
import gitea  # noqa: E402  (the dev lane's host file checks before a spawn)
import workflow  # noqa: E402
import paths  # noqa: E402
import model_catalog  # noqa: E402  (agent model/effort catalog + per-type defaults)
import service_backup  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# The daemon's files. The webui mounts paths.run_dir read-only and nothing else of
# the cache folder, so what sits where decides what a network-facing container can
# read. The socket (paths.broker_socket_file) lives in that folder: a folder mount
# is inode-safe across daemon restarts, a mount of the socket file is not.
# paths.broker_code_file: what the running daemon loaded, {"pid", "root", "files":
# {"cli/x.py": sha256}}. Host-only (NOT under run/): it names repo paths. Written
# by serve() before the socket exists, removed by name with the pidfile.
#
# Per-operation progress logs, on both sides of that mount on purpose:
#   * View log → paths.broker_oplogs_dir (in the webui at /run/rs-broker/oplogs).
#     Holds only allowlist-emit milestones (step key + safe description).
#   * Full log → paths.broker_full_oplogs_dir (HOST-ONLY, never mounted). Holds
#     the verb's raw stdout+stderr, which carries host paths ("created mount
#     directory: <abs path>", "=== Creating project: … ==="). Must stay outside
#     the mount.

# Verbs that get a per-op progress log: the long-running lifecycle writes. Reads
# (OPEN_VERBS) and auth verbs never produce one. op_id-driven from the webui.
# (start/stop/update now run on the lifecycle lane and create/destroy on the
# create lane, whose children own their op-logs directly; they stay listed for
# history. agents_update was born lane-only and is not listed: this set gates
# only the inline path, which it never takes.)
PROGRESS_VERBS = frozenset({"create", "update", "destroy", "start", "stop",
                            "box_add", "box_remove", "dev_gitea_start",
                            "dev_passwd", "dev_repo_remove",
                            "dev_purge_consumer", "services_backup_discard",
                            "dev_board_discard", "dev_gitea_discard_previous",
                            "dev_gitea_remove_keys"})

# op_id names a file, so it is validated as a safe basename before it ever does:
# first char alnum, rest alnum/dot/dash/underscore — no path separator, no
# leading dot (so "..", "/", absolute paths, and traversal are all rejected).
# The webui generates "<project>-<action>-<ts>-<rand>"; this is the containment
# check on that. Length is bounded already (the 64 KiB request frame caps it;
# the OS caps the filename) so no separate numeric limit is invented here.
_OP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Max bytes in a single request frame. Lifecycle requests are tiny (a verb name
# + a handful of short fields/lists); even a create with many --enable tokens
# and several long --mount host paths stays well under a few KiB. 64 KiB leaves
# generous headroom for any legitimate request while bounding the memory a
# hostile peer can force from one frame. At ~6 KiB a legit create with several
# long paths could brush the ceiling; at ~640 KiB we'd be allocating for input
# that, for this closed verb set, is certainly malformed.
MAX_REQUEST_BYTES = 64 * 1024

# The build lane (software pulls / refreshes / the fleet rebuild) runs one build
# at a time; a later one waits its turn. Three host-only files, never under run/:
#   * paths.build_lock — the HOLDER {pid, op_id, verb} of the build that is RUNNING.
#     The child writes it with its own pid once it holds the queue flock and
#     clears it (only if it still names its op) before releasing the flock.
#     An agent update (rscore, which cannot import broker) reads it to refuse
#     while an agent download is being built, Rebuild all included (it renews the
#     stale downloads) — a build that is only waiting never appears in it.
#   * paths.build_locks_dir — one {pid, verb, target, agent?} file per op, written
#     by the PARENT after a successful spawn and unlinked by the child's finally.
#     It is what makes a build "in flight" (waiting or running) for the
#     same-target refusal, build_active and build_alive.
#   * paths.build_queue_lock — the host-wide flock a build child BLOCKS on (that
#     wait is the queue). The kernel drops it when its holder dies, so a hard-killed
#     build can never wedge the builds behind it.

# The argv marker each detached lane child carries (`research.py broker <marker>
# <op_id> …`). The spawn puts it there and the liveness check reads it back from
# /proc, so one constant per lane keeps the two from drifting. The build marker
# is rscore's, which an agent update reads through rscore.agent_build_running.
_BUILD_CHILD_ARG = rscore._BUILD_CHILD_ARG.decode()
_REVIEW_CHILD_ARG = "__run-review"
_DEV_BOX_CHILD_ARG = "__run-dev-box"

# Per-op liveness markers for the PARALLEL review lane (paths.review_locks_dir).
# Reviews deliberately do NOT ride the build lane (any number is in flight by PI
# decision, and the build lane runs one build at a time — a review there would
# wait behind every build). One file per op_id, its child's pid and what it
# reviews (repo, and pr or commit),
# written by the PARENT after a successful spawn, unlinked by the child's
# finally — build_alive covers review ops through these. Host-only, never
# under run/ (same reasoning as paths.build_lock).

# Per-op liveness markers for the PARALLEL detached dev-box lane
# (paths.dev_box_locks_dir) — the review-locks sibling: one {pid} file per op_id,
# parent-written after a successful spawn, child-unlinked in finally; build_alive covers dev-box ops
# through these. Host-only, never under run/.

# The lifecycle lane (project start/stop/update off the accept thread). Three
# host-only files, never under run/:
#   * paths.lifecycle_locks_dir — one {pid, project, verb} file per op, written by
#     the PARENT after a successful spawn and unlinked by the child's finally. It is
#     what makes an op "in flight" (queued or running) for the same-project
#     refusals, lifecycle_active and build_alive.
#   * paths.lifecycle_lock — the host-wide flock that makes project lifecycle
#     actions run one at a time: a lane child BLOCKS on it (that wait is the queue), a
#     create/destroy takes it non-blocking and refuses when it is held. The
#     kernel drops an flock when its holder dies, so a hard-killed child can
#     never wedge the queue.
#   * paths.lifecycle_holder_file — {op_id} of the lane op currently holding the
#     flock, so a reader can tell running from queued.

# Every create and every destroy relayed by the browser runs in a detached
# child the browser tails, never on the accept thread (a create takes tens of
# seconds, one that imports a researcher project as long as its data; inline,
# either froze every other click for that long). The child holds
# paths.lifecycle_lock for its whole run: the parent takes the flock non-blocking
# (refusing busy when another project action holds it) and hands its
# descriptor to the child, which keeps it until it ends. One
# {pid, project, verb} file per op, written by the PARENT after a successful
# spawn and unlinked by the child's finally; build_alive and lifecycle_active
# cover these ops. (Their folder, paths.create_import_locks_dir, and the marker
# keep their create-import names.)
_CREATE_IMPORT_CHILD_ARG = "__run-create-import"

# Max bytes returned per op_full_tail poll. Bounds ONE reply frame — a fleet-build
# full log grows to MBs, and the whole point of tailing is not to ship it all at
# once. The webui advances its `from` byte cursor and polls again, so this is
# NEVER truncation-loss (the cursor is authoritative): at half this value the
# webui just polls twice as often; at 10× a single reply is larger but still one
# frame. 64 KiB mirrors the request-frame ceiling, keeping replies bounded.
OP_TAIL_MAX_BYTES = 64 * 1024

# 4-byte unsigned big-endian length prefix on every frame, both directions.
_LEN = struct.Struct(">I")
_LEN_SIZE = _LEN.size

# Seconds to wait for the socket to appear after `start` (resp. for the process
# to exit after `stop`). Startup is an import + bind (sub-second); 5 s is
# comfortable headroom on a loaded host and still fails fast if it crashed on
# boot. Polled in 0.1 s steps.
BROKER_WAIT_S = 5

# Default client read timeout. A read-only verb is instant; 10 s tolerates a
# momentarily-busy daemon (serial handling) without hanging a caller forever.
CLIENT_TIMEOUT_S = 10


# ---------------------------------------------------------------------------
# Per-operation progress logs (WEBUI_OPLOG)
# ---------------------------------------------------------------------------


class _Tee:
    """Fan one text stream out to several sinks. Used to send the verb's
    captured stdout/stderr to the host-only full log while stderr also keeps
    feeding the StringIO the dispatcher falls back on when a verb exits without
    die() (see `_exit_reason`)."""

    def __init__(self, *sinks):
        self._sinks = sinks

    def write(self, s: str) -> int:
        for snk in self._sinks:
            snk.write(s)
        return len(s)

    def flush(self) -> None:
        for snk in self._sinks:
            with contextlib.suppress(Exception):
                snk.flush()


class _Progress:
    """Allowlist-EMIT milestone sink for one webui-fired op. Writes JSONL
    milestones to the view log (webui-visible) and flushes after each, so a
    live tail sees progress without unbuffering the whole daemon.

    Positive-emit by construction: only the fields written here reach the file
    (op_id, project, action, step key, status, a safe description, ts) — never a
    host path, inner IP, or credential. That is what makes the view log safe to
    expose, not a blocklist filter over the firehose."""

    def __init__(self, op_id: str, project, action: str, view_path: Path):
        self.op_id = op_id
        self.project = project
        self.action = action
        # Truncate: one op per op_id, so a reused handle starts clean.
        self._f = open(view_path, "w")

    def _emit(self, status: str, key: str, msg: str) -> None:
        rec = {"op_id": self.op_id, "project": self.project,
               "action": self.action, "step": key, "status": status,
               "msg": msg, "ts": time.time()}
        self._f.write(json.dumps(rec) + "\n")
        self._f.flush()

    def step(self, key: str, msg: str = "") -> None:
        self._emit("step", key, msg)

    def done(self, msg: str = "") -> None:
        self._emit("done", "done", msg)

    def fail(self, msg: str = "") -> None:
        self._emit("failed", "failed", msg)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self._f.close()


class _OpLog:
    """Bundles the two log streams for one op: the view sink (`.progress`) and
    the host-only full-log file handle (`.full`). The dispatcher owns the
    terminal done()/fail() (so a verb that die()s still lands a terminal record)
    and closes both in a finally."""

    def __init__(self, op_id: str, action: str, project):
        paths.broker_oplogs_dir().mkdir(parents=True, exist_ok=True)
        paths.broker_full_oplogs_dir().mkdir(parents=True, exist_ok=True)
        # Open the view sink first; if the full-log open then fails, close it so
        # the half-built _OpLog leaks no handle (dispatch maps the OSError to
        # bad_request and never sees an `op` to .close()).
        self.progress = _Progress(op_id, project, action,
                                  paths.broker_oplogs_dir() / f"{op_id}.view.log")
        try:
            self.full = open(paths.broker_full_oplogs_dir() / f"{op_id}.full.log", "w")
        except OSError:
            self.progress.close()
            raise

    def close(self) -> None:
        self.progress.close()
        with contextlib.suppress(Exception):
            self.full.close()


def make_oplog(op_id: str, verb: str, args: dict) -> _OpLog:
    """Real op-log factory the daemon injects into dispatch. Validates op_id as
    a safe basename (it names a file) before opening anything. Raises ValueError
    on a malformed op_id so the dispatcher can answer bad_request without
    creating a file."""
    if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
        raise ValueError(f"op_id is not a safe basename: {op_id!r}")
    return _OpLog(op_id, verb, args.get("name"))


# ---------------------------------------------------------------------------
# Verb dispatch (the closed vocabulary)
# ---------------------------------------------------------------------------


# Every verb fn takes (args, progress). progress is the op-log milestone sink
# for write verbs fired with an op_id; the read verbs accept and ignore it
# (None for CLI/socket-direct callers). The lifecycle verbs forward it to rscore
# as the optional third arg, which the CLI omits — backward-compatible.
def _verb_list(_args: dict, _progress=None) -> list[dict]:
    return [dataclasses.asdict(s) for s in rscore.list_projects()]


def _verb_status(args: dict, _progress=None) -> dict:
    req = rscore.StatusRequest.from_kwargs(**args)   # may raise ValidationError
    return dataclasses.asdict(rscore.status(req))    # may die() → SystemExit


def _verb_models(_args: dict, _progress=None) -> dict:
    """The agent model catalog + the merged per-container-type defaults, for the
    webui's model pickers (create dialog, the per-project config box, the box
    window, the dev card). The webui cannot read `models/` itself — the directory
    sits at the repo root, OUTSIDE the scoped ./webui build context — so this
    in-broker read (host python, stdlib-only `model_catalog`) is its only source,
    and it pre-selects every control from the same `defaults` the verbs fall back
    to, so the browser and the CLI cannot diverge.

    Token-gated (NOT in OPEN_VERBS) — deny-by-default like every non-list/status
    verb. A malformed catalog or a bad operator override raises ModelCatalogError,
    which dispatch does NOT catch (only Validation/Harness/SystemExit) and would
    escape into socketserver as a TRUNCATED reply — so map it to ValidationError
    here for a clean envelope (the _verb_workflows discipline)."""
    try:
        return model_catalog.payload()
    except model_catalog.ModelCatalogError as e:
        raise rscore.ValidationError(str(e))


def _verb_working_modes(_args: dict, _progress=None) -> dict:
    """The working modes for the webui's mode cards and Doer/Checker rows: each
    mode's id, label, description and the subagents it uses, from RS's catalog
    (container/harness/modes.json — outside the webui image, so this in-broker
    read is its only source). Its own verb, apart from `models`, so a broken
    mode catalog never blanks the model pickers and a broken model catalog never
    hides the mode switch. Token-gated (NOT in OPEN_VERBS). harness_catalog
    raises only ValidationError (its text carries no host path)."""
    return {"modes": rscore.harness_catalog_public()}


def _verb_test_policies(_args: dict, _progress=None) -> dict:
    """The test policies for the webui's Test policy cards: each policy's id,
    label and description, from RS's catalog (container/harness/
    test-policies.json — outside the webui image, so this in-broker read is its
    only source). Its own verb, apart from `working_modes`, so a broken policy
    catalog never hides the mode switch and a broken mode catalog never hides
    the policy switch. Token-gated (NOT in OPEN_VERBS). harness_test_policies
    raises only ValidationError (its text carries no host path)."""
    return {"policies": rscore.harness_test_policies_public()}


def _verb_host_settings(_args: dict, _progress=None) -> dict:
    """The host settings (the Host → Defaults tab's task limit).
    Token-gated read; never raises for a damaged file — the payload names the
    problem so the page can still offer Back to default."""
    return rscore.host_settings()


def _verb_host_settings_set(args: dict, _progress=None) -> dict:
    """Save the task cap, the hold on new releases or the Allowlist, or reset
    one. Token-gated, inline (a validated file write). Projects pick the
    first two up at their next start or re-creation; a change of the
    Allowlist is pushed to every allowlist project's router rules before the
    reply (its pinned hosts looked up once, then one router apply per
    project; the reply's `allowlist_push`
    names the projects that got it and those that did not). Every failure is
    a ValidationError (the request and the writer map their own)."""
    safe = {k: v for k, v in args.items() if k in HOST_SETTINGS_SET_WEBUI_FIELDS}
    req = rscore.HostSettingsSetRequest.from_kwargs(**safe)
    return rscore.host_settings_set(req)


# --- the user's own writing styles (Host → Writing styles) ------------------
# All inline and token-gated: file work under paths.styles_dir only
# (no docker call, no network, no lock). A change reaches a project or a box at
# its next start. Every failure is a ValidationError (path-free text).

def _verb_style_list(_args: dict, _progress=None) -> dict:
    """Every writing style, RS's own and the user's, with its text."""
    return rscore.style_list()


def _verb_style_set(args: dict, _progress=None) -> dict:
    """Add or replace one of the user's own styles."""
    safe = {k: v for k, v in args.items() if k in STYLE_SET_WEBUI_FIELDS}
    req = rscore.StyleSetRequest.from_kwargs(**safe)
    return rscore.style_set(req)


def _verb_style_remove(args: dict, _progress=None) -> dict:
    """Remove one of the user's own styles (refused while one is set to it)."""
    safe = {k: v for k, v in args.items() if k in STYLE_NAME_WEBUI_FIELDS}
    req = rscore.StyleNameRequest.from_kwargs(**safe)
    return rscore.style_remove(req)


# --- the skill collection ---------------------------------------------------
# All inline and token-gated. The list, the defaults and the user's own skills
# (under paths.skills_dir only) are file work; a project's skills reach a
# running project under ONE deadline, like mcp_wire.

def _verb_skill_list(args: dict, _progress=None) -> dict:
    """The collection, its defaults and who has what on; with a project, that
    project's own."""
    safe = {k: v for k, v in args.items() if k in SKILL_LIST_WEBUI_FIELDS}
    req = rscore.SkillListRequest.from_kwargs(**safe)
    return rscore.skill_list(req)


def _verb_skill_set(args: dict, _progress=None) -> dict:
    """A project's whole list of skills; refused `busy` while that project is
    in the lifecycle lane (_INLINE_PROJECT_KEY)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SKILL_SET_WEBUI_FIELDS}
    req = rscore.SkillSetRequest.from_kwargs(**safe)
    return rscore.skill_set(req, deadline=deadline)


def _verb_skill_default(args: dict, _progress=None) -> dict:
    """The project types whose new projects start with one skill on."""
    safe = {k: v for k, v in args.items() if k in SKILL_DEFAULT_WEBUI_FIELDS}
    req = rscore.SkillDefaultRequest.from_kwargs(**safe)
    return rscore.skill_default(req)


def _verb_skill_save(args: dict, _progress=None) -> dict:
    """Add or replace one of the user's own skills."""
    safe = {k: v for k, v in args.items() if k in SKILL_SAVE_WEBUI_FIELDS}
    req = rscore.SkillSaveRequest.from_kwargs(**safe)
    return rscore.skill_save(req)


def _verb_skill_remove(args: dict, _progress=None) -> dict:
    """Remove one of the user's own skills (refused while a project has it on)."""
    safe = {k: v for k, v in args.items() if k in SKILL_NAME_WEBUI_FIELDS}
    req = rscore.SkillNameRequest.from_kwargs(**safe)
    return rscore.skill_remove(req)


# --- the MCP gateway's server list (Services → MCP) -------------------------
# All inline and token-gated. Each takes ONE deadline (rscore.MCP_INLINE_DEADLINE_S)
# that every docker call inside it shares, and takes the list lock without
# waiting (a busy list is a refusal): nothing here can hold the accept thread
# past the webui's relay bound. The gateway's Start is NOT here — it may build,
# so it is a build-lane verb (BUILD_DISPATCH).

def _verb_mcp_server_list(_args: dict, _progress=None) -> dict:
    return rscore.mcp_server_list(rscore._mcp_deadline())


def _verb_mcp_server_add(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_ADD_WEBUI_FIELDS}
    req = rscore.McpServerAddRequest.from_kwargs(**safe)
    return rscore.mcp_server_add(req, blocking=False, deadline=rscore._mcp_deadline())


def _verb_mcp_server_draft(args: dict, _progress=None) -> dict:
    """Drafts of the Add form from a pasted configuration. Changes nothing
    (no list, no lock, no docker); its registry lookups share ONE deadline,
    taken FIRST. The text and the drafts may hold keys: the audit line
    carries no args, and nothing here logs either."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_DRAFT_WEBUI_FIELDS}
    req = rscore.McpServerDraftRequest.from_kwargs(**safe)
    return rscore.mcp_server_draft(req, deadline)


def _verb_mcp_server_edit(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_EDIT_WEBUI_FIELDS}
    req = rscore.McpServerEditRequest.from_kwargs(**safe)
    return rscore.mcp_server_edit(req, blocking=False, deadline=rscore._mcp_deadline())


def _verb_mcp_server_default(args: dict, _progress=None) -> dict:
    # No deadline: one change of the list file, no docker call.
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_DEFAULT_WEBUI_FIELDS}
    req = rscore.McpServerDefaultRequest.from_kwargs(**safe)
    return rscore.mcp_server_default(req, blocking=False)


def _verb_mcp_server_remove(args: dict, _progress=None) -> dict:
    # Taken FIRST: a server RS runs is torn down too, every docker call under it.
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_NAME_WEBUI_FIELDS}
    req = rscore.McpServerNameRequest.from_kwargs(**safe)
    _mcp_run_refuse_busy(req.name)
    return rscore.mcp_server_remove(req, blocking=False, deadline=deadline)


# --- MCP servers RS runs itself (a `run` entry of the list) ---------------------
# Add, Edit, Start, Restart and Update pull an image or (re)create a container,
# so they are build-lane verbs (BUILD_DISPATCH, target "mcp-run:<name>"); their
# args (which carry setting and header VALUES) reach the build child over its
# stdin, never its command line. Stop and Logs are inline under ONE deadline.

MCP_RUN_BUSY = "the MCP server {name} is being changed; try again when that has finished"


SERVICES_BACKING_UP = ("a backup of the services is running; try again when that has "
                       "finished")


SERVICES_RESTORING = "a restore of the services is running; try again when that has finished"
# What changes a service or its records, inline or on the build lane: refused
# while a restore puts the services in place, which would undo it or be undone
# by it. (What uses Gitea is refused by _gitea_held.)
_RESTORE_GATED_VERBS = frozenset({
    "aldine_on", "aldine_restart", "aldine_off", "runner_on", "runner_restart",
    "stealth_browser_pull", "runner_off", "search_on", "search_off",
    "search_key_set", "search_key_clear", "search_settings_set",
    "search_vpn_set", "search_vpn_clear", "search_vpn_order",
    "mcp_gateway_start", "mcp_run_add", "mcp_run_edit", "mcp_run_update",
    "mcp_server_start", "mcp_server_restart", "mcp_server_stop", "mcp_server_add",
    "mcp_server_edit", "mcp_server_default", "mcp_server_remove",
    "mcp_server_list_reset", "mcp_wire", "mcp_grants_reset",
    # The accounts' store is among the search service's state files, the
    # reviewer's choice among Gitea's.
    "account_set", "account_at_once", "account_remove", "account_resume", "account_test",
    "reviewer_set",
})


def _restoring() -> bool:
    return any(op.get("target") == _BUILD_TARGETS["services_restore"]
               for op in _live_build_ops())


def _not_backing_up() -> None:
    """Refuse to take a service away while a backup runs: the backup stops and
    starts each one, so it would fail, or start again what was turned off."""
    if any(op.get("target") == _BUILD_TARGETS["services_backup"] for op in _live_build_ops()):
        raise rscore.ValidationError(SERVICES_BACKING_UP)


def _mcp_run_refuse_busy(name: str) -> None:
    """Refuse an inline change while a build-lane op works on that server."""
    _not_backing_up()
    if any(op.get("target") == f"{_MCP_RUN_TARGET}:{name}" for op in _live_build_ops()):
        raise rscore.ValidationError(MCP_RUN_BUSY.format(name=name))


def _verb_mcp_server_stop(args: dict, _progress=None) -> dict:
    # Taken FIRST: every docker call below shares it.
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_NAME_WEBUI_FIELDS}
    req = rscore.McpServerNameRequest.from_kwargs(**safe)
    _mcp_run_refuse_busy(req.name)
    return rscore.mcp_server_stop(req, blocking=False, deadline=deadline)


def _verb_mcp_server_logs(args: dict, _progress=None) -> dict:
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_NAME_WEBUI_FIELDS}
    req = rscore.McpServerNameRequest.from_kwargs(**safe)
    return rscore.mcp_server_logs(req, deadline)


def _mcp_run_request(verb: str, args: dict):
    """The build child's request: the same field allowlist and shape check the
    dispatch ran before spawning it; a refusal here is a die() (the lane's)."""
    fields, cls = _MCP_RUN_BUILD_REQUESTS[verb]
    safe = {k: v for k, v in args.items() if k in fields}
    try:
        return cls.from_kwargs(**safe)
    except rscore.ValidationError as e:
        rscore.die(str(e))


def _verb_mcp_run_add(args: dict, progress=None) -> dict:
    return rscore.mcp_run_add(_mcp_run_request("mcp_run_add", args), progress=progress)


def _verb_mcp_run_edit(args: dict, progress=None) -> dict:
    return rscore.mcp_run_edit(_mcp_run_request("mcp_run_edit", args), progress=progress)


def _verb_mcp_server_start(args: dict, progress=None) -> dict:
    return rscore.mcp_server_start(_mcp_run_request("mcp_server_start", args),
                                   progress=progress)


def _verb_mcp_server_restart(args: dict, progress=None) -> dict:
    return rscore.mcp_server_restart(_mcp_run_request("mcp_server_restart", args),
                                     progress=progress)


def _verb_mcp_run_update(args: dict, progress=None) -> dict:
    return rscore.mcp_run_update(_mcp_run_request("mcp_run_update", args),
                                 progress=progress)


MCP_GATEWAY_RESTARTING = "the MCP gateway is restarting; try again in a moment"


def _mcp_gateway_is_restarting(deadline: float) -> bool:
    """Whether a gateway that could not be asked is being (re)started by a
    RUNNING build-lane op. The gateway's own Start passes through stopped and
    absent, so any state counts. The fleet rebuild only ever REPLACES a running
    gateway (remove, then run), so under it only an ABSENT container is a
    restart — a gateway someone stopped stays "not running" for the whole
    rebuild. Reads lock files, plus one bounded container inspect in the
    rebuild case; refuses nothing (an inspect that fails reads as no restart)."""
    targets = {op.get("target") for op in _live_build_ops()
               if op.get("state") == "running" and isinstance(op.get("target"), str)}
    if "mcp-gateway" in targets:
        return True
    if "fleet" not in targets:
        return False
    try:
        return rscore._mcp_gateway_container(deadline)[0] == "absent"
    except rscore.ValidationError:
        return False


def _verb_mcp_server_test(args: dict, _progress=None) -> dict:
    """Test one server. "The gateway is not running" becomes "restarting"
    while a build-lane op is starting or replacing it (see above); a host whose
    container service cannot be reached is never relabelled."""
    # Taken FIRST: the Test and the inspect below share one deadline, so the
    # verb as a whole stays inside the relay bound.
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in MCP_SERVER_NAME_WEBUI_FIELDS}
    out = rscore.mcp_server_test(rscore.McpServerNameRequest.from_kwargs(**safe))
    if (out.get("outcome") == "gateway_down"
            and out.get("detail") != rscore._MCP_HOST_DOWN
            and _mcp_gateway_is_restarting(deadline)):
        out = dict(out, outcome="gateway_restarting", detail=MCP_GATEWAY_RESTARTING)
    return out


def _verb_mcp_server_list_reset(_args: dict, _progress=None) -> dict:
    return rscore.mcp_server_list_reset(blocking=False, deadline=rscore._mcp_deadline())


def _verb_mcp_wiring(args: dict, _progress=None) -> dict:
    """Who is wired to what, what each project last reported applying (host
    file reads), and what can be wired (one bounded container listing). No
    exec into any container."""
    safe = {k: v for k, v in args.items() if k in MCP_WIRING_WEBUI_FIELDS}
    project = safe.get("project")
    if project is not None and not isinstance(project, str):
        raise rscore.ValidationError("the project name is not valid")
    out = rscore.mcp_wiring(project)
    # What can be wired (one bounded container listing).
    out["targets"] = rscore.mcp_targets(rscore._mcp_deadline())
    return out


def _verb_mcp_wire(args: dict, _progress=None) -> dict:
    """Wire one consumer. Inline: one deadline for every docker call in it (a
    full change measures under a second per server and agent); refused `busy`
    while that project is in the lifecycle lane (_INLINE_PROJECT_KEY) or while
    a build-lane action is replacing the gateway."""
    # Taken FIRST: every step below shares it.
    deadline = rscore._mcp_deadline()
    if any(op.get("state") == "running"
           and op.get("target") in ("mcp-gateway", "fleet") for op in _live_build_ops()):
        raise rscore.ValidationError(MCP_GATEWAY_RESTARTING)
    safe = {k: v for k, v in args.items() if k in MCP_WIRE_WEBUI_FIELDS}
    req = rscore.McpWireRequest.from_kwargs(**safe)
    return rscore.mcp_wire(req, blocking=False, deadline=deadline)


def _verb_mcp_grants_reset(_args: dict, _progress=None) -> dict:
    return rscore.mcp_grants_reset(blocking=False, deadline=rscore._mcp_deadline())


def _verb_mcp_gateway_start(_args: dict, progress=None) -> dict:
    """Build-lane only: builds the gateway's one image when absent, then starts
    the gateway."""
    return rscore.mcp_gateway_start(progress=progress)


# --- the shared Aldine editor (Services → Aldine) ------------------------------
# Turn on pulls ~2.4 GB the first time, so it is a build-lane verb, and so is
# Restart (BUILD_DISPATCH, target "aldine"). Turn off and the status are inline and
# take ONE deadline (rscore.MCP_INLINE_DEADLINE_S) shared by every docker call;
# the list lock is taken without waiting. None takes a field.

def _verb_aldine_on(_args: dict, progress=None) -> dict:
    """Build-lane only: pulls the pinned images when missing, (re)creates the
    containers, waits for them to answer, lists Aldine on the gateway."""
    return rscore.aldine_on(progress=progress)


def _verb_aldine_restart(_args: dict, progress=None) -> dict:
    """Build-lane only: pulls the pinned images when missing, stops the
    containers and brings them back; every connection is kept."""
    return rscore.aldine_restart(progress=progress)


def _verb_aldine_off(_args: dict, _progress=None) -> dict:
    # Taken FIRST: every step below shares it.
    deadline = rscore._mcp_deadline()
    if any(op.get("target") == "aldine" for op in _live_build_ops()):
        raise rscore.ValidationError(rscore.ALDINE_TURNING_ON)
    _not_backing_up()
    return rscore.aldine_off(blocking=False, deadline=deadline)


def _verb_aldine_status(_args: dict, _progress=None) -> dict:
    return rscore.aldine_status(rscore._mcp_deadline())


# --- the search service: the runner (Services → Runner) and Search ------------
# The runner's Turn on builds two images and stages them into the service the
# first time, so it is a build-lane verb, and so are Restart, which builds them too,
# and the stealth browser's download (BUILD_DISPATCH, target "runner"). Search's
# switch (search_on, search_off) changes the MCP gateway's list alone. Everything
# else is inline and takes ONE
# deadline (rscore.MCP_INLINE_DEADLINE_S) at its first statement, shared by every
# docker call; the host-file lock is one non-blocking attempt.

def _verb_runner_on(_args: dict, progress=None) -> dict:
    """Build-lane only: builds the service and agent images, fetches the
    pinned SearXNG, (re)creates the service, stages the images into it, hands
    it its settings and sign-in."""
    return rscore.runner_on(progress=progress)


def _verb_runner_restart(_args: dict, progress=None) -> dict:
    """Build-lane only: builds the service's images, then stops the service
    and brings it back on them; every connection is kept."""
    return rscore.runner_restart(progress=progress)


def _verb_stealth_browser_pull(_args: dict, progress=None) -> dict:
    """Build-lane only: downloads the pinned stealth browser when it is not
    there (over a gigabyte)."""
    return rscore.stealth_browser_pull(progress=progress)


def _search_not_turning_on() -> None:
    if any(op.get("target") == "runner" for op in _live_build_ops()):
        raise rscore.ValidationError(rscore.SEARCH_TURNING_ON)


def _verb_runner_off(_args: dict, _progress=None) -> dict:
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    _not_backing_up()
    return rscore.runner_off(blocking=False, deadline=deadline)


def _verb_search_on(_args: dict, _progress=None) -> dict:
    """Search's switch on: its entries on the gateway's list."""
    return rscore.search_on(blocking=False, deadline=rscore._mcp_deadline())


def _verb_search_off(_args: dict, _progress=None) -> dict:
    """Search's switch off: its entries off the list; the runner goes on."""
    return rscore.search_off(blocking=False, deadline=rscore._mcp_deadline())


def _verb_search_status(_args: dict, _progress=None) -> dict:
    return rscore.search_status(rscore._mcp_deadline())


def _verb_search_key_set(args: dict, _progress=None) -> dict:
    """Store one provider's API key (`provider`, `key`): a file write and, to
    a running service, one delivery. The key rides the request body only."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_KEY_WEBUI_FIELDS}
    req = rscore.SearchKeyRequest.from_kwargs(**safe)
    return rscore.search_key_set(req, blocking=False, deadline=deadline)


def _verb_search_key_clear(args: dict, _progress=None) -> dict:
    """Remove one provider's API key (`provider`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_KEY_NAME_WEBUI_FIELDS}
    req = rscore.SearchKeyNameRequest.from_kwargs(**safe)
    return rscore.search_key_clear(req, blocking=False, deadline=deadline)


def _verb_search_settings(_args: dict, _progress=None) -> dict:
    """The searcher (or the defaults), the model choices, the bounds. A file
    read only, no docker."""
    return rscore.search_settings_get()


def _verb_search_settings_set(args: dict, _progress=None) -> dict:
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_SETTINGS_WEBUI_FIELDS}
    req = rscore.SearchSettingsRequest.from_kwargs(**safe)
    return rscore.search_settings_set(req, blocking=False, deadline=deadline)


def _verb_search_vpn(_args: dict, _progress=None) -> dict:
    """The VPN's exits, in order: each one's public parts and its tunnel's
    state (never a key)."""
    return rscore.search_vpn(rscore._mcp_deadline())


def _verb_search_vpn_set(args: dict, _progress=None) -> dict:
    """Store one exit (`name`, and `config`, the provider's file, or
    `manual`, its fields): a new name is added last, a stored one replaced
    where it is; its gateway's tunnel comes up with it."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_VPN_WEBUI_FIELDS}
    req = rscore.SearchVpnRequest.from_kwargs(**safe)
    return rscore.search_vpn_set(req, blocking=False, deadline=deadline)


def _verb_search_vpn_clear(args: dict, _progress=None) -> dict:
    """Remove one exit by `name` (the last one takes the `search-vpn` server
    with it)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_VPN_NAME_WEBUI_FIELDS}
    req = rscore.SearchVpnNameRequest.from_kwargs(**safe)
    return rscore.search_vpn_clear(req, blocking=False, deadline=deadline)


def _verb_search_vpn_order(args: dict, _progress=None) -> dict:
    """Put the stored exits in a new order (`names`, every stored one once)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_VPN_ORDER_WEBUI_FIELDS}
    req = rscore.SearchVpnOrderRequest.from_kwargs(**safe)
    return rscore.search_vpn_order(req, blocking=False, deadline=deadline)


def _verb_search_clear(_args: dict, _progress=None) -> dict:
    """The operator's clear: every ended, uncollected search goes, by name."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    return rscore.search_clear(deadline)


def _verb_search_list(_args: dict, _progress=None) -> dict:
    """The operator's list of waiting and running searches."""
    return rscore.search_list(rscore._mcp_deadline())


def _verb_search_running(_args: dict, _progress=None) -> dict:
    """How many searches are at work now (null when that is not known)."""
    return rscore.search_running(rscore._mcp_deadline())


def _verb_search_view(args: dict, _progress=None) -> dict:
    """A read-only view of one search's work (field `id`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_ID_WEBUI_FIELDS}
    req = rscore.SearchIdRequest.from_kwargs(**safe)
    return rscore.search_view(req, deadline)


def _verb_search_report(args: dict, _progress=None) -> dict:
    """The report of one search that ended with one (field `id`): its
    summary, sources and tiers, as text."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_ID_WEBUI_FIELDS}
    req = rscore.SearchIdRequest.from_kwargs(**safe)
    return rscore.search_report(req, deadline)


def _verb_search_stop(args: dict, _progress=None) -> dict:
    """The operator's stop of one waiting or running search (field `id`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_ID_WEBUI_FIELDS}
    req = rscore.SearchIdRequest.from_kwargs(**safe)
    return rscore.search_stop(req, deadline)


def _verb_search_ask(args: dict, _progress=None) -> dict:
    """The operator's question (Quick Search): a search in the same queue as the
    agents' (fields `question`, `conversation`, `include`, and optionally
    `vpn`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_ASK_WEBUI_FIELDS}
    req = rscore.SearchAskRequest.from_kwargs(**safe)
    return rscore.search_ask(req, deadline)


def _verb_search_conversations(_args: dict, _progress=None) -> dict:
    """The kept conversations, the one asked in last first."""
    return rscore.search_conversations(rscore._mcp_deadline())


def _verb_search_conversation(args: dict, _progress=None) -> dict:
    """One kept conversation with its asks (field `id`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_ID_WEBUI_FIELDS}
    req = rscore.SearchConversationRequest.from_kwargs(**safe)
    return rscore.search_conversation(req, deadline)


def _verb_search_conversation_delete(args: dict, _progress=None) -> dict:
    """Delete one kept conversation (field `id`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_ID_WEBUI_FIELDS}
    req = rscore.SearchConversationRequest.from_kwargs(**safe)
    return rscore.search_conversation_delete(req, deadline)


def _verb_search_conversations_clear(_args: dict, _progress=None) -> dict:
    """Clear conversations (a damaged file too)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    return rscore.search_conversations_clear(deadline)


def _verb_search_kb(_args: dict, _progress=None) -> dict:
    """The Agent KB: the inbox of suggested rules and every site it knows."""
    return rscore.search_kb(rscore._mcp_deadline())


def _verb_search_kb_site(args: dict, _progress=None) -> dict:
    """One site of the Agent KB (field `site`): its rules and starts."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_SITE_WEBUI_FIELDS}
    req = rscore.SearchKbSiteRequest.from_kwargs(**safe)
    return rscore.search_kb_site(req, deadline)


def _verb_search_kb_approve(args: dict, _progress=None) -> dict:
    """Approve a suggestion (field `id`), as it is or with `edit`."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_APPROVE_WEBUI_FIELDS}
    req = rscore.SearchKbApproveRequest.from_kwargs(**safe)
    return rscore.search_kb_approve(req, deadline)


def _verb_search_kb_reject(args: dict, _progress=None) -> dict:
    """Reject (delete) a suggestion (field `id`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_ID_WEBUI_FIELDS}
    req = rscore.SearchKbIdRequest.from_kwargs(**safe)
    return rscore.search_kb_reject(req, deadline)


def _verb_search_kb_rule_edit(args: dict, _progress=None) -> dict:
    """Change an approved rule's text (fields `id`, `situation`, `action`,
    `note`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_RULE_EDIT_WEBUI_FIELDS}
    req = rscore.SearchKbRuleEditRequest.from_kwargs(**safe)
    return rscore.search_kb_rule_edit(req, deadline)


def _verb_search_kb_rule_remove(args: dict, _progress=None) -> dict:
    """Remove an approved rule (field `id`)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_ID_WEBUI_FIELDS}
    req = rscore.SearchKbIdRequest.from_kwargs(**safe)
    return rscore.search_kb_rule_remove(req, deadline)


def _verb_search_kb_forget(args: dict, _progress=None) -> dict:
    """Forget one of a site's starts (fields `site`, `kind`: normal or vpn)."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    safe = {k: v for k, v in args.items() if k in SEARCH_KB_FORGET_WEBUI_FIELDS}
    req = rscore.SearchKbForgetRequest.from_kwargs(**safe)
    return rscore.search_kb_forget(req, deadline)


def _verb_search_kb_clear(_args: dict, _progress=None) -> dict:
    """Clear the Agent KB (a damaged store too): inbox, rules and starts."""
    deadline = rscore._mcp_deadline()
    _search_not_turning_on()
    return rscore.search_kb_clear(deadline)


def _verb_model_default_set(args: dict, _progress=None) -> dict:
    """Write (or clear) one container type's default (model, effort) pair in
    the operator's untracked model-defaults override — the write half of
    `models` (the Referee, Analyst
    and Surveyor controls on Host → Defaults). Token-gated
    (NOT in OPEN_VERBS); inline is fine — a sub-ms validated file write, no
    docker, no network. The request layer + verb map every catalog/OS error
    onto ValidationError, so nothing but the three dispatch-caught exceptions
    can escape."""
    safe = {k: v for k, v in args.items() if k in MODEL_DEFAULT_WEBUI_FIELDS}
    req = rscore.ModelDefaultSetRequest.from_kwargs(**safe)
    return rscore.model_default_set(req)


def _verb_reviewer_settings(_args: dict, _progress=None) -> dict:
    """Which account reviews, on which model, and what keeps a review from
    starting. File reads only, never a credential."""
    return rscore.reviewer_settings()


def _verb_reviewer_set(args: dict, _progress=None) -> dict:
    """Choose the reviewer (`account`, `model`, `effort`). A file write."""
    safe = {k: v for k, v in args.items() if k in REVIEWER_SET_WEBUI_FIELDS}
    return rscore.reviewer_set(rscore.ReviewerSetRequest.from_kwargs(**safe))


# --- the accounts (Services → Accounts) -----------------------------------------
# What the search service and the security review sign in with. All but the
# deletion of the earlier files talk to the search service when it runs, so each
# takes its ONE deadline first; the store's lock is one non-blocking attempt. A
# credential rides the request body only: never a command line, never a result,
# never a log.

def _verb_account_list(_args: dict, _progress=None) -> dict:
    """The accounts, with the states the running search service holds, and the
    earlier credential files still there."""
    return rscore.account_list(rscore._mcp_deadline())


def _verb_account_set(args: dict, _progress=None) -> dict:
    """Add an account or replace its credential (`harness`, `provider`, `credential`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in ACCOUNT_SET_WEBUI_FIELDS}
    req = rscore.AccountSetRequest.from_kwargs(**safe)
    return rscore.account_set(req, blocking=False, deadline=deadline)


def _verb_account_at_once(args: dict, _progress=None) -> dict:
    """Change how many run at once on one account (`id`, `at_once`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in ACCOUNT_AT_ONCE_WEBUI_FIELDS}
    req = rscore.AccountAtOnceRequest.from_kwargs(**safe)
    return rscore.account_at_once(req, blocking=False, deadline=deadline)


def _verb_account_remove(args: dict, _progress=None) -> dict:
    """Remove one account with its credential (`id`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in ACCOUNT_ID_WEBUI_FIELDS}
    req = rscore.AccountIdRequest.from_kwargs(**safe)
    return rscore.account_remove(req, blocking=False, deadline=deadline)


def _verb_account_resume(args: dict, _progress=None) -> dict:
    """Take one account whose limit was reached as ready again (`id`)."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in ACCOUNT_ID_WEBUI_FIELDS}
    req = rscore.AccountIdRequest.from_kwargs(**safe)
    return rscore.account_resume(req, blocking=False, deadline=deadline)


def _verb_account_test(args: dict, _progress=None) -> dict:
    """Sign in with one account (`id`, for pi `model`): one minimal call, made
    by the search service."""
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in ACCOUNT_TEST_WEBUI_FIELDS}
    req = rscore.AccountTestRequest.from_kwargs(**safe)
    return rscore.account_test(req, blocking=False, deadline=deadline)


def _verb_account_earlier_delete(_args: dict, _progress=None) -> dict:
    """Delete the four files of the earlier credential stores, each by its name."""
    return rscore.account_earlier_delete()


def _verb_pin_reset(args: dict, _progress=None) -> dict:
    """Remove one key from the untracked versions.local.env override, so the pin
    reads the tracked versions.env value again (the Host → Software tab's "Use repo
    version" button). Token-gated (NOT in OPEN_VERBS), not step-up (reversible
    config). Inline is fine: a sub-ms file edit, no docker, no network. Every
    file error maps to ValidationError in rscore, so nothing but the three
    dispatch-caught exceptions can escape. dispatch refuses it while a refresh
    that writes the same file is in flight (_PIN_WRITING_BUILD_VERBS)."""
    safe = {k: v for k, v in args.items() if k in PIN_RESET_WEBUI_FIELDS}
    req = rscore.PinResetRequest.from_kwargs(**safe)
    return rscore.pin_reset(req)


def _verb_workflows(_args: dict, _progress=None) -> dict:
    """The store catalog for the webui create form: built-ins + BYO, plus the
    agent enum and the default workflow. The webui image carries no `cli/`, so
    this in-broker read (host python, stdlib-only `workflow`) is its only catalog
    source. Token-gated (NOT in OPEN_VERBS) — deny-by-default, like every other
    non-`list`/`status` verb. A malformed BYO registry raises WorkflowError,
    which dispatch does NOT catch (only Validation/Harness/SystemExit) and would
    escape into socketserver as a truncated reply — so map it to ValidationError
    here for a clean envelope."""
    try:
        catalog = workflow.load_catalog()
    except workflow.WorkflowError as e:
        raise rscore.ValidationError(str(e))
    for m in catalog:
        # box_capable (STAGE_SANDBOX_DIND_AGENT): the sandbox-dind flavor shows the
        # agents + light-path group in the create dialog. Derived from data.
        m["box_capable"] = rscore.workflow_is_sandbox_dind(m)
    return {
        "workflows": catalog,                     # full manifests (substrate,
                                                  # repo/ref/setup presets, source,
                                                  # box_capable)
        # Each known agent + whether its host dist is pulled (STAGE_MULTI_AGENT). The
        # create form offers ONLY staged agents as on/off boxes — never an agent it
        # can't deploy — so a relayed `agents` set always validates in from_kwargs.
        "agents": [{"name": a, "staged": rscore.dist_present(a)}
                   for a in rscore.KNOWN_AGENTS],
        # The default-on agent for the create form (never a literal in app.js).
        "default_agent": rscore.DEFAULT_AGENT,
        # Whether the node seed is cached (STAGE_NODE_SEED) — the create form's Node
        # tickbox is an affordance off this bit (disabled + hinted when absent); the
        # real gate is from_kwargs' node floor. Same "only offer what's deployable"
        # motive as `agents` staged-state.
        "node_present": rscore.node_dist_present(),
        # RS's datasets folder, the base every browser folder path is relative to
        # (the create form's "Add folders" names it in its hint so the operator
        # knows where datasets go). Reading it never creates it.
        "data_dir": str(paths.datasets_root()),
        # Whether the install's Gitea is enabled: the create form offers a
        # history workflow's "Keep history on Gitea" switch only then (the
        # box window's listing carries the same bit).
        "gitea_enabled": gitea.bootstrap_present(),
    }


def _verb_software_status(_args: dict, _progress=None) -> dict:
    """Read-only status of the host's agent/editor dists, the built image fleet,
    and the effective version pins (base + untracked override) — the data behind
    the webui Host → Software tab. Token-gated (NOT in OPEN_VERBS) — deny-by-default,
    like every other non-`list`/`status` verb. `software_status` is crash-proof by
    construction (guarded reads, degrade-not-raise); the belt-and-braces wrap maps
    any residual exception to a clean ValidationError envelope rather than letting
    it escape dispatch as a truncated reply (the _verb_workflows discipline)."""
    try:
        return rscore.software_status()
    except (rscore.ValidationError, rscore.HarnessError, SystemExit):
        raise
    except Exception as e:                       # pragma: no cover — defensive
        raise rscore.ValidationError(f"software status unavailable: {e}")


# The dist-refresh PREVIEW reads: resolve the upstream `latest` for a dist so the
# webui can show current→latest before the operator confirms the bump+rebuild.
# Token-gated (in VERBS, NOT OPEN_VERBS), and DELIBERATELY NOT in BUILD_DISPATCH —
# they are fast(ish) reads, not builds; the actual bump+rebuild is the separate
# BUILD_DISPATCH `agent_refresh`/`editor_refresh` lane verb, which re-resolves
# child-side (this preview value never crosses back into the apply path). The
# underlying resolve runs an in-container `curl` bounded by
# rscore._UPSTREAM_RESOLVE_MAX_TIME_S so this inline (serial-daemon) read can't
# hang the accept thread. rscore.die() on a network/upstream failure → SystemExit →
# clean failed envelope (the established path); the dated reads of the hold on
# new releases (and a damaged hold setting) refuse with a pathless
# ValidationError. With the hold on, `latest` is the newest release Refresh may
# take (the pin itself when nothing old enough is newer, so `downgrade` never
# reads true because of the hold), `min_age_days` the hold (None = off) and
# `held_back` upstream's newer release the hold keeps back ({version,
# age_days}) or None.
def _verb_agent_refresh_check(args: dict, _progress=None) -> dict:
    agent = args.get("agent", rscore.DEFAULT_AGENT)
    if agent not in rscore.KNOWN_AGENTS:
        raise rscore.ValidationError(
            f"unknown agent {agent!r} (known: {', '.join(rscore.KNOWN_AGENTS)})")
    chk = rscore.agent_refresh_check(agent)
    current, latest = chk["current"], chk["latest"]
    ext_current, ext_latest = chk["ext_current"], chk["ext_latest"]
    # ext_* are absent-as-"" for an agent declaring no companion extension; the
    # webui branches on ext_latest being truthy, so an ext-less agent renders
    # exactly as it does today. downgrade/ext_downgrade say that upstream is OLDER
    # than the pin, which Refresh never applies (rscore.refresh_target — the same
    # policy the build lane re-checks child-side), so the dialog offers nothing.
    return {"current": current, "latest": latest,
            "ext_current": ext_current, "ext_latest": ext_latest,
            "downgrade": rscore.refresh_target(current, latest) != latest,
            "ext_downgrade": bool(ext_latest)
                             and rscore.refresh_target(ext_current, ext_latest) != ext_latest,
            "min_age_days": chk["min_age_days"], "held_back": chk["held_back"],
            "ext_held_back": chk["ext_held_back"]}


def _verb_editor_refresh_check(_args: dict, _progress=None) -> dict:
    chk = rscore.editor_refresh_check()
    current, latest = chk["current"], chk["latest"]
    return {"current": current, "latest": latest,
            "downgrade": rscore.refresh_target(current, latest) != latest,
            "min_age_days": chk["min_age_days"], "held_back": chk["held_back"]}


def _verb_reader_refresh_check(_args: dict, _progress=None) -> dict:
    chk = rscore.reader_refresh_check()
    current, latest = chk["current"], chk["latest"]
    return {"current": current, "latest": latest,
            "downgrade": rscore.refresh_target(current, latest) != latest,
            "min_age_days": chk["min_age_days"], "held_back": chk["held_back"]}


# An app pin (rscore.APP_PINS — OpenKnowledge): the check is inline, a
# read with nothing to build — a host-side npm GET of npm's small `latest`
# manifest under one total deadline (rscore._npm_latest_bounded, inside the
# webui's relay window). The write (`app_refresh`) moves the pin AND builds
# the host download, so it is a build-lane verb (BUILD_DISPATCH, beside
# `app_pull`, a _PIN_WRITING_BUILD_VERBS member); it re-resolves upstream
# itself and applies refresh_target — no version ever crosses from the
# browser, only the key (APP_REFRESH_WEBUI_FIELDS). Every check failure is a
# pathless ValidationError in rscore.
def _verb_app_refresh_check(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in APP_REFRESH_WEBUI_FIELDS}
    key = safe.get("key")
    chk = rscore.app_refresh_check(key)
    current, latest = chk["current"], chk["latest"]
    return {"key": key, "label": rscore.APP_PINS[key]["label"],
            "current": current, "latest": latest,
            "downgrade": rscore.refresh_target(current, latest) != latest,
            "min_age_days": chk["min_age_days"], "held_back": chk["held_back"]}


def _verb_op_full_tail(args: dict, _progress=None) -> dict:
    """Token-gated tail of a build op's HOST-ONLY full log — the raw docker/build
    firehose that carries host paths, deliberately never mounted, served ONLY
    through this authenticated relay (a compromised webui with no token can't
    reach it). Mirrors broker_op_log_handler's discipline: _OP_ID_RE basename
    guard (it names a file), guarded read, missing file → exists:false, per-poll
    byte cap (OP_TAIL_MAX_BYTES). A fast read → runs INLINE, so it stays in VERBS
    (unlike the build verbs, which spawn a child)."""
    op_id = args.get("op_id")
    if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
        raise rscore.ValidationError(f"op_id is not a safe basename: {op_id!r}")
    try:
        frm = max(0, int(args.get("from", 0)))
    except (TypeError, ValueError):
        frm = 0
    path = paths.broker_full_oplogs_dir() / f"{op_id}.full.log"
    try:
        with open(path, "rb") as f:
            f.seek(frm)
            chunk = f.read(OP_TAIL_MAX_BYTES)
    except FileNotFoundError:
        return {"exists": False, "from": frm, "next": frm, "data": ""}
    except OSError as e:
        raise rscore.ValidationError(f"cannot read op log: {e}")
    return {"exists": True, "from": frm, "next": frm + len(chunk),
            "data": chunk.decode("utf-8", "replace")}


def _verb_build_alive(args: dict, _progress=None) -> dict:
    """Token-gated liveness probe for a build op: {alive:true} iff THIS op's
    per-op build lock names a live build child for it (waiting or running). The
    terminal-first build tail has no other liveness signal, so a child
    hard-killed (OOM / kill -9 / power-loss) before its finally writes a
    view-log terminal would wedge the browser modal forever; this
    lets the tail detect that and stop. A safe read (in VERBS, runs inline). NB:
    run_build writes the terminal BEFORE releasing the lock, so a normal finish is
    seen as a terminal first — alive:false only ever means 'no longer running',
    after which the tail drains once more before declaring an interruption."""
    op_id = args.get("op_id")
    if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
        raise rscore.ValidationError(f"op_id is not a safe basename: {op_id!r}")
    # A build op is alive while its child lives, waiting or running — a
    # waiting build's tail must never read "interrupted".
    alive = _build_op(op_id) is not None
    # Review, dev-box, lifecycle and create-lane (create/destroy) ops:
    # liveness comes from the per-op lock files (same terminal-first property:
    # the children write done/fail before their finally unlinks the lock).
    if not alive:
        alive = (_review_lock_alive(op_id) or _dev_box_lock_alive(op_id)
                 or _lifecycle_op(op_id) is not None
                 or _create_import_lock_alive(op_id))
    return {"alive": bool(alive)}


def _verb_lifecycle_active(_args: dict, _progress=None) -> dict:
    """Token-gated read: every project start/stop/update in flight on the
    lifecycle lane, {op_id, project, verb, state: running|queued}, then every
    create/destroy in flight on the create lane, {op_id, project, verb:
    create|destroy, state: running} (it holds the flock from its spawn). The
    browser seeds its "starting…" labels from this after a reload, so the
    in-flight view comes from the broker and not from a page's memory. A safe
    read (in VERBS, runs inline): tolerant of vanished/garbled lock files,
    never creates one."""
    return {"ops": _live_lifecycle_ops()
            + [{**rec, "state": "running"} for rec in _live_create_import_records()]}


def _verb_build_active(_args: dict, _progress=None) -> dict:
    """Token-gated read: every software build in flight on the build lane,
    {op_id, verb, target, agent?, state: running|queued}, oldest first. The
    browser seeds its "pulling…" / "queued…" labels from this after a reload,
    so the in-flight view comes from the broker and not from a page's memory.
    A safe read (in VERBS, runs inline): tolerant of vanished/garbled lock
    files, never creates one."""
    return {"ops": _live_build_ops()}


# start/stop take ONLY the project name over the socket: `all` (every project
# at once) stays a CLI-only form — the webui never sends it, and a lane op is
# scoped to one project so the same-project refusals can key on it.
START_STOP_WEBUI_FIELDS = frozenset({"name"})


def _verb_stop(args: dict, progress=None) -> list[dict]:
    safe = {k: v for k, v in args.items() if k in START_STOP_WEBUI_FIELDS}
    req = rscore.StartStopRequest.from_kwargs(**safe)  # may raise ValidationError
    return [dataclasses.asdict(r) for r in rscore.stop(req, progress=progress)]


def _verb_agents_update(args: dict, progress=None) -> dict:
    """The Config box's Update: bring a running project's agents level with the
    host's cached downloads, live (rscore.project_add_agents with no agent — the
    Update form: the project's own home, every running agent-bearing box, the
    editors' Claude Code extension). Only the project name crosses the boundary;
    StartStopRequest validates exactly that. Runs on the lifecycle lane (a
    minute-long transfer); its per-box outcome rides the progress messages,
    since the lane discards a verb's return value."""
    safe = {k: v for k, v in args.items() if k in START_STOP_WEBUI_FIELDS}
    req = rscore.StartStopRequest.from_kwargs(**safe)  # may raise ValidationError
    if req.name is None:
        raise rscore.ValidationError("name a project")
    return dataclasses.asdict(rscore.project_add_agents(req.name, (), progress=progress))


def _verb_start(args: dict, progress=None) -> list[dict]:
    safe = {k: v for k, v in args.items() if k in START_STOP_WEBUI_FIELDS}
    req = rscore.StartStopRequest.from_kwargs(**safe)  # may raise ValidationError
    return [dataclasses.asdict(r) for r in rscore.start(req, progress=progress)]


# The webui-settable subset of CreateRequest fields — the broker's input
# boundary for `create`. Only these names are forwarded to from_kwargs, so a
# relayed request can NEVER set a bind-mount source (`mount`), pin a host
# `ssh_port`, or reach any future path/host-shaped field — those stay CLI-only. Deny-by-default,
# mirroring OPEN_VERBS: a new CreateRequest field is unreachable from the webui
# until someone explicitly adds it here. from_kwargs still validates these
# (name regex, workflow membership, egress enum, enable/disable token lists).
# `workflow` is the user-facing selector (substrate + flavor are derived from its
# manifest, never relayed); the old `type` flag is gone (WORKFLOW_TAXONOMY_S3).
# ONE gated exception lives OUTSIDE this set: `mount` (a bind-mount SOURCE) is
# honoured by _create_kwargs only through rscore's data-folder gate — every
# relayed path is RELATIVE to RS's datasets folder, which the backend appends — and
# is never forwarded raw. It stays absent here on purpose: this set's contract ("never a
# path/host-shaped field") is byte-for-byte unchanged, and the gate is the one
# visibly-special line a reviewer has to look at.
CREATE_WEBUI_FIELDS = frozenset({
    "name", "workflow", "egress", "enable", "disable", "memory", "cpus",
    # Light-path harness payload (WORKFLOW_TAXONOMY_S4). repo/ref/setup are
    # in-box fields (they act inside the locked runc box, not on the host — see
    # the boundary note in rscore), preset by the workflow + overridable here.
    # github_pat is a SECRET in-box field: forwarded over the request envelope,
    # never logged/persisted off the box, never a CreateResult field.
    "repo", "ref", "setup", "github_pat",
    # GitHub SSH auth + git commit identity for the light-path box. IN-BOX, like
    # the PAT: they configure git INSIDE the container (~/.ssh, ~/.gitconfig) and
    # are not path/host-shaped — no bind-mount source, no host port, no daemon
    # wiring. github_ssh_key is a SECRET and satisfies the three conditions that
    # let a secret be relayed at all: it reaches the container over `docker exec`
    # STDIN (never argv/env, so it cannot surface in `docker inspect` or
    # /proc/<pid>/cmdline), it is repr=False and never a CreateResult field, and
    # from_kwargs validates it pre-side-effect (shape, mutual exclusion with
    # github_pat, GitHub-host gate).
    "github_ssh_key", "git_user_name", "git_user_email",
    # agents: the agent-dist SET — in-box field (STAGE_MULTI_AGENT; was the single
    # `agent`). A docker box deploys the full set at boot; a sandbox-dind/dev
    # project's container deploys exactly the selected set into its own ~/.local and
    # stages it plus claude for its boxes (an explicit [] = agent-less, distinct
    # from an ABSENT key = the workflow's preset — from_kwargs keeps the two
    # apart).
    # Per-agent dist-must-exist is enforced in from_kwargs. Lockstep boundary
    # edit: the webui form POSTs `agents:[...]` when its agent cards are shown
    # (a field not in this set is silently dropped).
    "agents",
    # Agent model + effort per container type (STAGE_MODEL_SELECT). IN-BOX fields:
    # they select which model the agent INSIDE the container talks to — no path, no
    # host port, no bind-mount source — so they are openable under the host-root
    # boundary, the same class as repo/setup. Validated + resolved against the
    # catalog in from_kwargs (an unknown alias or an impossible model/effort pair is
    # refused pre-side-effect). There is deliberately no `box_*` here: a box's pair
    # is chosen per-box at box-add.
    "user_model", "user_effort",
    # pi's starting model (`provider/model`) + thinking level: IN-BOX like the
    # Claude pairs (they land in pi's own settings inside the container — no
    # path, host port or mount); from_kwargs holds the model to a strict
    # charset and refuses both where pi is not deployed.
    "pi_model", "pi_thinking",
    # A researcher project's referee and helper roles (the New
    # Project window's rows beside Agent): IN-BOX like the pairs above —
    # catalog tokens and a pi provider/model id frozen into the project's
    # record, which rs-memory and the kit's installer read inside the
    # container; no path, host port or mount. from_kwargs refuses them on any
    # other workflow, resolves Claude's against the catalog and holds pi's to
    # the strict charset (pi's referee: rs-memory reads it at each run).
    "referee_model", "referee_effort", "analyst_model", "analyst_effort",
    "surveyor_model", "surveyor_effort", "pi_referee_model", "pi_referee_thinking",
    "pi_analyst_model", "pi_analyst_thinking",
    # A lab project's editor (the Editor rows): IN-BOX like the referee's —
    # a catalog token pair and a pi provider/model id frozen into the record,
    # which the tracking service reads inside the container at each editor
    # run. from_kwargs refuses them on any workflow without `tracking`.
    "editor_model", "editor_effort", "pi_editor_model", "pi_editor_thinking",
    # Its session roles with the planner on (the Planning session and Work
    # session rows): IN-BOX like the helper pairs — catalog tokens and pi
    # provider/model ids frozen into the record, which the kit's installer
    # writes into the role's skill and shortcuts inside the container.
    "planner_model", "planner_effort", "work_model", "work_effort",
    "pi_planner_model", "pi_planner_thinking", "pi_work_model", "pi_work_thinking",
    # Its switches (subagents on/off, checks off/staged/all, planner off/on):
    # IN-BOX — words written into the project's record, which rs-memory and
    # RS's instruction writer read; from_kwargs holds them to their value
    # lists and refuses them on any other workflow.
    "subagents_switch", "checks_switch", "planner_switch",
    # The working mode and the doer/checker models (dev workflows only, refused
    # elsewhere in from_kwargs): IN-BOX — they land in the agent's own config
    # files inside the container; tiers, pi ids and levels are shape-checked.
    "harness_mode", "doer_model", "checker_model", "pi_doer_model", "pi_doer_thinking",
    "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
    # The skills of RS's collection that are on: IN-BOX, a list of ids checked
    # against the catalog, each a file set of RS's own.
    "skills",
    # The agent the doer and the checker run on (the same class; a project
    # only, never a box).
    "doer_agent", "checker_agent",
    # Opt-in rs-fetch (any non-dev workflow): an IN-BOX capability toggle —
    # stages the read-only fetch tool + operator token + wiring INSIDE the
    # container (the project's, on dind); no path, no host port, no mount.
    # from_kwargs refuses it on the dev workflow and floors it on gitea
    # bootstrap (fail-early).
    "fetch",
    # Keep the notes' history on Gitea (a `gitea_history` workflow): IN-BOX
    # like `fetch` — it wires the project's own git to its own notes repo; no
    # path, host port or mount. from_kwargs refuses it with fetch, without
    # Gitea, on a workflow that lacks it, and on a name too long for it.
    "history",
    # RS's status bar in the project container's agents (#524): IN-BOX, a
    # plain bool — it writes the agents' own settings inside the container.
    "status_bar",
    # The block on Claude's links to the Anthropic account: IN-BOX, a plain
    # bool — it writes Claude's own settings inside the container.
    "block_account_links",
    # The block on Claude Code's auto mode: likewise.
    "block_auto_mode",
    # The two blocks of a dev, researcher, companion or lab project: IN-BOX,
    # plain bools — written into the project's record and applied to the
    # agents' own settings inside the container; from_kwargs refuses them on
    # any other workflow.
    "block_own_web", "block_handmade_subagents",
    # The MCP servers the project's own agent is connected to: NAMES from the
    # gateway's list (from_kwargs holds them to the name grammar, create()
    # refuses one that is not on it), what `mcp_wire` takes from the browser.
    "mcp_servers",
    # The researcher project a lab project is made from: a project NAME
    # (from_kwargs holds it to the name grammar and refuses it on any other
    # workflow), nothing host-shaped. Its source is only read, inside
    # throwaway containers (no sign-in is copied). Like every relayed create,
    # it runs in the detached create-lane child (dispatch).
    "import_from",
})

# The webui-settable subset of UpdateRequest fields. `rebuild` is
# dropped on purpose: a webui update is the fast file-only recreate, and an
# image rebuild (`rebuild=True`) would block the serially-handled daemon for the
# whole multi-minute build — a self-inflicted DoS from the browser. Rebuilds
# stay a deliberate CLI action.
UPDATE_WEBUI_FIELDS = frozenset({
    "name", "enable", "disable",
    # Agent model + effort (STAGE_MODEL_SELECT). On UPDATE an unset field means
    # LEAVE UNCHANGED — not "reset to the default" (see the UpdateRequest note).
    "user_model", "user_effort",
    # The finding referee's pairs (the ⚙ Agents box of a researcher
    # project): IN-BOX like the pair above — catalog tokens (Claude's) and a
    # pi provider/model id (pi's) written into the project's record, which
    # rs-memory reads inside the container; refused in update() on any other
    # project. No container is touched.
    "referee_model", "referee_effort", "pi_referee_model", "pi_referee_thinking",
    # A lab project's editor pairs (the same box): catalog tokens and a pi
    # provider/model id written into the record, which the tracking service
    # reads at each editor run; refused in update() on any project that is not
    # a lab one. No container is touched.
    "editor_model", "editor_effort", "pi_editor_model", "pi_editor_thinking",
    # The helper roles' pairs (the same box, the same project type): catalog
    # tokens and a pi provider/model id written into the project's record,
    # which the kit's installer reads inside the container; refused in
    # update() on any other project. No container is restarted.
    "analyst_model", "analyst_effort", "surveyor_model", "surveyor_effort",
    "pi_analyst_model", "pi_analyst_thinking",
    # Its session roles' pairs (the same box, the same project type), the
    # same way: written into the record, the kit's installer re-run inside
    # the container. No container is restarted.
    "planner_model", "planner_effort", "work_model", "work_effort",
    "pi_planner_model", "pi_planner_thinking", "pi_work_model", "pi_work_thinking",
    # Its switches (the same project type): IN-BOX — words written into the
    # project's record, then RS's instructions written again in the running
    # container; value lists in from_kwargs, the project type, "on their own"
    # and the planner's refusal while a work package is open in update(). No
    # container is restarted.
    "subagents_switch", "checks_switch", "planner_switch",
    # The project's agent SET (STAGE_PI_AGENT): applied live on sandbox-dind
    # for an add; a removal (I33 slice 3) is an Update; an enum list,
    # validated in from_kwargs, removal rules in update().
    "agents",
    # The ⚙ Agents box (I33 slice 3): pi's starting pair, the working mode and
    # the doer/checker models — IN-BOX like the Claude pairs (written into the
    # agents' own settings files and the project's record), shape-checked in
    # from_kwargs, context-checked in update(); `reset` names the fields to put
    # back to their default (field names from rscore.UPDATE_RESETTABLE only).
    "pi_model", "pi_thinking", "reset",
    "harness_mode", "doer_model", "checker_model", "pi_doer_model", "pi_doer_thinking",
    "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
    # The agent the doer and the checker run on (the same class; a project
    # only, never a box).
    "doer_agent", "checker_agent",
    # The ⚙ Extensions status-bar switch (#524): IN-BOX, a plain bool, live on
    # a running project only (update refuses it otherwise).
    "status_bar",
    # The ⚙ Agents switch for Claude's links to the Anthropic account: IN-BOX,
    # a plain bool written into Claude's own settings (live when running,
    # owed to the next start otherwise).
    "block_account_links",
    # The ⚙ Agents switch for Claude Code's auto mode: likewise.
    "block_auto_mode",
    # The two blocks of a dev, researcher, companion or lab project: IN-BOX,
    # plain bools — written into the project's record and applied to the
    # agents' own settings inside the container (update refuses
    # them on any other project and with any other setting).
    "block_own_web", "block_handmade_subagents",
    # The ⚙ Project tab's Egress switch: "open", "locked" or "allowlist",
    # applied on RS's router to the project's own range at once, running or
    # stopped (update refuses it with any other setting).
    "egress",
    # The ⚙ Sharing box's project folders, saved as an Update that mounts them:
    # paths RELATIVE to RS's datasets folder, which update() passes through the same
    # gate as create (rscore.resolve_data_mount_paths), so no request can name a
    # host path (update refuses it with any other setting).
    "folders",
    # The Update window's tickbox: a plain bool, whether the new container takes
    # over what was installed outside /workspace in the project's own old one.
    "keep_installs",
})


def _create_kwargs(args: dict) -> dict:
    """The create request's fields from a relayed body: CREATE_WEBUI_FIELDS,
    plus `mount` through the data-folder gate (below). May raise
    ValidationError."""
    safe = {k: v for k, v in args.items() if k in CREATE_WEBUI_FIELDS}
    # The webui's mounted folders (the maintainer-ruled host-root boundary:
    # "only accept relative paths, and in the backend append the host's
    # path"): a relayed `mount` never reaches from_kwargs raw. Each path is
    # RELATIVE to RS's datasets folder and refused unless it stays a real folder
    # inside it (rscore.resolve_data_mount_paths). What from_kwargs receives is
    # the absolute tuple. A refusal is a ValidationError BEFORE any side effect
    # (dispatch's validation envelope; nothing created). The coercion mirrors
    # from_kwargs' own (_as_tuple: a browser list or a comma string).
    raw_mount = args.get("mount")
    if raw_mount is not None:
        safe["mount"] = rscore.resolve_data_mount_paths(rscore._as_tuple(raw_mount))
    return safe


def _verb_attach(args: dict, _progress=None) -> dict:
    """JIT keyring: return a running project's SSH coordinates (incl. password,
    in-memory). Token-gated like a write precisely because it returns the
    credential. Not in PROGRESS_VERBS — it is a fast keyring fetch, no op log."""
    req = rscore.AttachRequest.from_kwargs(**args)    # may raise ValidationError
    return dataclasses.asdict(rscore.webui_attach_info(req))  # may die() → SystemExit


def _verb_update(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in UPDATE_WEBUI_FIELDS}
    req = rscore.UpdateRequest.from_kwargs(**safe)   # may raise ValidationError
    return dataclasses.asdict(rscore.update(req, progress=progress))


# The webui-settable subset of the box verbs' inputs — the input boundary for
# box add/remove/list, mirroring CREATE_WEBUI_FIELDS. Every field acts INSIDE the
# locked-egress, credential-free inner box (project is name-regex'd; name is
# box-regex'd; agent ∈ KNOWN_AGENTS ∪ {none}; browser is a bool) — none is host-shaped, so
# they are relayable. from_kwargs still validates them. The step-up `proof`
# for box_remove is NOT here: it is verified + consumed in dispatch, never
# forwarded to rscore.
# preset = box TYPE (catalog-gated in box_add); agent overrides the preset default;
# editor bundles code-server; fetch wires the box's opt-in read-only rs-fetch
# surface (in-box; rejected on a dev preset + gitea-bootstrap-floored in box_add);
# mcps are names of Services → MCP servers (only offered ones, gated in box_add);
# repo/ref/setup seed a `byo` box and run INSIDE it (in-box, relayable per
# WORKFLOW_TAXONOMY_S4). `browser` is a TRI-STATE spawn toggle: true/false override
# the preset's image (base vs Playwright+Chromium), absent/None keeps the preset
# default — an in-box image choice, not host-shaped; rejected (true) on dev
# presets in box_add.
BOX_ADD_WEBUI_FIELDS = frozenset({"project", "name", "preset", "agent", "editor",
                                  "browser",
                                  # A trusted browser (in-box: which tool policy
                                  # the box's agents run under) — a plain bool;
                                  # needs the browser, gated in box_add.
                                  "trusted_browser",
                                  # Values for the preset's DECLARED input
                                  # fields ({NAME: value}; may carry secrets —
                                  # request field is repr=False, values reach
                                  # only a private env file, never argv/env
                                  # config/results/logs). Gated in box_add:
                                  # names must EQUAL the preset's declaration.
                                  "field_values",
                                  "fetch", "mcps", "repo", "ref", "setup",
                                  # Base branch for a DEV box (in-box: it selects
                                  # which branch of the agent's own fork gets
                                  # cloned). Rejected on non-dev presets in
                                  # box_add; resolved + existence-checked there.
                                  "branch",
                                  # This box's own agent model/effort; unset ⇒ the
                                  # project's `box` default from the marker.
                                  "model", "effort",
                                  # The box's working mode and doer/checker
                                  # models (in-box; dev boxes only, gated in box_add).
                                  "harness_mode", "doer_model", "checker_model",
                                  "pi_doer_model", "pi_doer_thinking",
                                  "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
                                  # Read-only folders. These name a mount
                                  # SOURCE — the class the host-root boundary
                                  # forbids in general — and are relayable only
                                  # because the source is confined: a path
                                  # RELATIVE to the workspace (closed-charset
                                  # levels, no "."/"..", nothing below the
                                  # trees other agents write or below a
                                  # mounted host folder), mounted from
                                  # /workspace/<path> INSIDE the project
                                  # container by its own inner daemon, every
                                  # level lstat'ed (no link followed) at add
                                  # and at each run. The host only lstat()s
                                  # the levels; no host path is reachable.
                                  # Rejected on dev.
                                  "folders",
                                  # Keep the box's notes history on the shared
                                  # Gitea (a bool; gitea_history presets only,
                                  # gated in box_add). No secret rides it —
                                  # the account and token are minted host-side.
                                  "history",
                                  # Share files with the project (a bool or
                                  # absent ⇒ the type's default). Names no
                                  # mount source: RS fixes the sources (the
                                  # project's shared/.boxes/ and shared/agent/).
                                  "share",
                                  # RS's status bar in the box's agents (a bool;
                                  # in-box: the agents' own settings).
                                  "status_bar",
                                  # The block on a Claude box's links to the
                                  # Anthropic account (a bool; in-box: Claude's
                                  # own settings).
                                  "block_account_links",
                                  # The block on Claude Code's auto mode in a
                                  # Claude box: likewise.
                                  "block_auto_mode"})
BOX_TARGET_WEBUI_FIELDS = frozenset({"project", "name"})
# The ⚙ Box folders change: the whole new set for one box (same boundary
# argument as `folders` above). Inline like port_add's box arm — it re-runs one
# box and returns once it runs again — and refused while the project has a
# start/stop/update in flight (_INLINE_PROJECT_KEY). No step-up: no data is
# destroyed; the box's own folder is untouched.
BOX_FOLDERS_WEBUI_FIELDS = frozenset({"project", "name", "folders"})
# A box's agent settings (the ⚙ Box agents section, I33 slice 3): IN-BOX values
# (the Claude model/effort written into the box agent's own settings, the
# working mode and doer/checker models on its entry) — no path, host port or
# mount; shape-checked in BoxSettingsRequest, checked against the box in
# rscore.box_settings. Refused while the project has a start/stop/update in
# flight (_INLINE_PROJECT_KEY), like a folders change.
BOX_SETTINGS_WEBUI_FIELDS = frozenset({
    "project", "name", "model", "effort", "reset",
    "harness_mode", "doer_model", "checker_model", "pi_doer_model", "pi_doer_thinking",
    "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
    # The box's status-bar switch (#524; a bool, in-box).
    "status_bar",
    # The box's switch for Claude's links to the Anthropic account (a bool,
    # in-box).
    "block_account_links",
    # The box's switch for Claude Code's auto mode: likewise.
    "block_auto_mode"})
# box_remove additionally accepts keep_workspace (a bool, not host-shaped): when
# set the box is removed but its artifacts stay on disk. The step-up `proof`
# stays OUT of the set (verified + consumed in dispatch, never forwarded).
BOX_REMOVE_WEBUI_FIELDS = BOX_TARGET_WEBUI_FIELDS | {"keep_workspace"}
# The ⚙ Sharing box's project folders. The read takes the project only; the
# write takes the whole new set of paths RELATIVE to RS's datasets folder — the
# backend appends the folder and runs the same gate as create
# (rscore.resolve_data_mount_paths), so no request can name a host path. The
# write only records the set (applied at the project's next Update) and is
# refused while that project has a start/stop/update in flight
# (_INLINE_PROJECT_KEY). No step-up: nothing is destroyed or restarted.
PROJECT_FOLDERS_WEBUI_FIELDS = frozenset({"project"})
# The ⚙ Agents box's read (I33 slice 3): the project only; read-only.
PROJECT_AGENTS_WEBUI_FIELDS = frozenset({"project"})
# The Allowlist's read for the ⚙ Project tab and the New Project window: no
# field at all (one list for the installation); read-only (the host settings
# file and the pinned hosts' last resolution).
ALLOWLIST_WEBUI_FIELDS: frozenset = frozenset()
# The ⚙ Project tab's "Blocked recently": the names RS's router refused one
# allowlist project, read from the router's record. The project only;
# read-only (an entry is added only by a save of the Allowlist, through
# host_settings_set, which the operator's Allow sends).
ALLOWLIST_BLOCKED_WEBUI_FIELDS = frozenset({"project"})
# The ⚙ Workflow section's read of a project's work packages (the planner
# lock): the project only; read-only, bounded by rscore.WORK_PACKAGES_READ_MAX.
# A researcher project's are read from its folder on the host; a lab
# project's are asked of its tracking service, through the project's
# container (rscore._track_packages).
PROJECT_PACKAGES_WEBUI_FIELDS = frozenset({"project"})
PROJECT_FOLDERS_SET_WEBUI_FIELDS = frozenset({"project", "folders"})


def _verb_box_add(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_ADD_WEBUI_FIELDS}
    req = rscore.BoxAddRequest.from_kwargs(**safe)   # may raise ValidationError
    return dataclasses.asdict(rscore.box_add(req, progress=progress))


def _verb_box_remove(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_REMOVE_WEBUI_FIELDS}
    req = rscore.BoxRemoveRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.box_remove(req, progress=progress))


def _verb_box_settings(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_SETTINGS_WEBUI_FIELDS}
    req = rscore.BoxSettingsRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.box_settings(req))


def _verb_box_folders(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_FOLDERS_WEBUI_FIELDS}
    req = rscore.BoxFoldersRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.box_folders(req))


def _verb_project_agents(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PROJECT_AGENTS_WEBUI_FIELDS}
    req = rscore.ProjectAgentsRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.project_agents(req)


def _verb_allowlist(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in ALLOWLIST_WEBUI_FIELDS}
    req = rscore.AllowlistReadRequest.from_kwargs(**safe)
    return rscore.allowlist_read(req)


def _verb_allowlist_blocked(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in ALLOWLIST_BLOCKED_WEBUI_FIELDS}
    req = rscore.AllowlistBlockedRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.allowlist_blocked(req)


# The reader of a stopped lab project's record (the Research page under
# Services asks for it when it shows that project stopped): the project only.
# Inline, ONE deadline taken at its first statement and shared by every docker
# call in it (rscore.MCP_INLINE_DEADLINE_S); refused while the project has a
# start/stop/update in flight (_INLINE_PROJECT_KEY) and by rscore while the
# project runs. Its success is not audited (UNAUDITED_SUCCESS_VERBS): the
# page asks for it at each look that finds the project stopped. A record the
# reader refuses is such a success too (state "refused" with the store's
# sentence, the reader left up answering it), not an audited refusal.
TRACK_READER_WEBUI_FIELDS = frozenset({"project"})


def _verb_track_reader(args: dict, _progress=None) -> dict:
    deadline = rscore._mcp_deadline()
    safe = {k: v for k, v in args.items() if k in TRACK_READER_WEBUI_FIELDS}
    req = rscore.TrackReaderRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.track_reader(req, deadline)


def _verb_project_packages(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PROJECT_PACKAGES_WEBUI_FIELDS}
    req = rscore.ProjectPackagesRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.project_packages(req)


def _verb_project_folders(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PROJECT_FOLDERS_WEBUI_FIELDS}
    req = rscore.ProjectFoldersRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.project_folders(req))


def _verb_project_folders_set(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PROJECT_FOLDERS_SET_WEBUI_FIELDS}
    req = rscore.ProjectFoldersSetRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.project_folders_set(req))


def _verb_box_list(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_TARGET_WEBUI_FIELDS}
    req = rscore.BoxListRequest.from_kwargs(**safe)   # may raise ValidationError
    return dataclasses.asdict(rscore.box_list(req))


def _verb_box_presets(args: dict, _progress=None) -> dict:
    # project-only read; box_presets maps a malformed box-registry.json to
    # ValidationError internally (verb-fn-raise), so nothing extra to catch here.
    safe = {k: v for k, v in args.items() if k == "project"}
    req = rscore.BoxPresetsRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.box_presets(req))


# Exported ports (STAGE_EXPORTED_PORTS) + pass-through claims
# (STAGE_PASSTHROUGH_PORTS): every field acts on the project container's own
# netns or the webui's own already-published block — none is host-shaped (cf.
# the host-root boundary). Deny-by-default field allowlist, mirroring
# BOX_ADD_WEBUI_FIELDS. Token-gated (not in OPEN_VERBS), no step-up (a tab
# carries no data), no progress (instant file write — synchronous relay).
PORT_ADD_WEBUI_FIELDS = frozenset({"project", "port", "label", "box",
                                   "passthrough", "host_port", "count"})
PORT_TARGET_WEBUI_FIELDS = frozenset({"project", "port", "passthrough"})


def _verb_port_add(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PORT_ADD_WEBUI_FIELDS}
    req = rscore.PortAddRequest.from_kwargs(**safe)   # may raise ValidationError
    return dataclasses.asdict(rscore.port_add(req))


def _verb_port_remove(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PORT_TARGET_WEBUI_FIELDS}
    req = rscore.PortRemoveRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.port_remove(req))


# A box's web-app tab being opened: the webui server derives the address from
# the request it arrived on (the tab's exact origin); the project + the tab's
# registry port pick the box. In-box, never host-shaped.
BOX_WEB_ADDRESS_WEBUI_FIELDS = frozenset({"project", "port", "address"})


def _verb_box_web_address(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in BOX_WEB_ADDRESS_WEBUI_FIELDS}
    req = rscore.BoxWebAddressRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.box_web_address(req))


# Detected ports (STAGE_AUTO_PORTS): which web apps listen in the project's own
# container. A read: the webui calls it on its tab-strip refresh. `deadline` is
# a plain number (the webui's give-up time), never host-shaped.
PORT_DETECT_WEBUI_FIELDS = frozenset({"project", "deadline"})


def _verb_port_detect(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in PORT_DETECT_WEBUI_FIELDS}
    req = rscore.PortDetectRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.port_detect(req))


def _verb_port_list(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k == "project"}
    req = rscore.PortListRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.port_list(req))


# Dev lane (STAGE_DEV_GITEA S1). Deny-by-default field allowlists, mirroring the
# port verbs. `url`/`repo`/`project` act inside gitea or on the project's own
# network — none is host-shaped (no bind-mount source, no host port). Repo
# remove joins STEP_UP_VERBS (deletes agent work). None joins OPEN_VERBS.
# There is NO inline repo-add verb: broker-side repo-add exists only inside the
# detached dev-box lane (the ~120s migrate must never run on the accept
# thread); the CLI calls rscore.dev_repo_add directly.
# The review lane's input boundary (S4). Consumed by the dispatch review
# branch + _verb_review_pr, NOT by any VERBS entry — review_pr lives in
# REVIEW_DISPATCH only (see the review-lane section). `commit` is the
# single-commit locator (exactly one of pr/commit, enforced in from_kwargs);
# `user` names the fork to read, re-gated against the LIVE forks in the verb.
REVIEW_WEBUI_FIELDS = frozenset({"repo", "pr", "commit", "user"})
# klass is GONE (STAGE_DEV_GITEA S3): attachments are agent-class only — the
# fetch surface went universal and the former "control" class was retired.
DEV_ATTACH_WEBUI_FIELDS = frozenset({"project", "repo"})
DEV_DETACH_WEBUI_FIELDS = frozenset({"project", "repo"})
DEV_TARGET_WEBUI_FIELDS = frozenset({"repo"})
# The active-fork selector (per-consumer forks): a repo name + a gitea agent
# username, both shape-validated in from_kwargs and re-gated against the
# repo's LIVE forks in the verb — neither is host-shaped.
DEV_ACTIVE_FORK_WEBUI_FIELDS = frozenset({"repo", "user"})
# Purging a retired dev identity: the gitea agent username ONLY. Shape +
# agent-prefix floor in from_kwargs, then re-gated in the verb against the
# attachment ledger AND the identity's live forks. Nothing host-shaped, and no
# repo field — the purge is user-scoped by construction.
DEV_PURGE_WEBUI_FIELDS = frozenset({"user"})
# rs-fetch VISIBILITY for one repo (the Services page's Repos tab): a repo
# name + a bool. Nothing host-shaped; the repo is shape-validated in from_kwargs
# and gated on the mirror stamp in the verb. `enabled` MUST be listed here — a
# field absent from an allowlist is dropped SILENTLY, and the request validator
# refuses a missing one loudly rather than coercing it to "disable".
DEV_FETCH_ENABLED_WEBUI_FIELDS = frozenset({"repo", "enabled"})
# The per-row commit dropdown read (lazy, click-triggered): a repo name + ONE
# of pr/branch (exactly-one enforced in from_kwargs, which also normalizes
# ""-vs-absent — a webui query miss must not read as a phantom field) + the
# 1-based `page` the dropdown's "show more" walks. None is host-shaped: the
# branch name is URL-quoted at the gitea client, and `page` reaches only a
# gitea query string as a from_kwargs-validated positive int.
DEV_COMMITS_WEBUI_FIELDS = frozenset({"repo", "pr", "branch", "page"})
# The review page's read: one project's commits (a repo name + a gitea agent
# username, matched against the LIVE forks in the verb) and the 1-based `page`,
# or neither for the list of projects. None is host-shaped.
DEV_REVIEW_COMMITS_WEBUI_FIELDS = frozenset({"repo", "user", "page"})
# The dev lane's input boundaries (webui-first B; the lane keeps its dev-box
# mechanism names while carrying BOTH dev provision verbs — see
# _DEV_LANE_VERBS). Consumed by the dispatch dev-lane branch + the _verb_*
# fns, NOT by any VERBS entry — the verbs live in DEV_BOX_DISPATCH only. None
# is host-shaped: url/name/agent/editor act inside gitea / the inner box;
# workflow/egress/enable/disable are the already-relayable create policy
# fields (a subset of CREATE_WEBUI_FIELDS' vocabulary); `pat` is a SECRET
# that reaches only gitea's migrate auth_token (per-repo transient — RS stores
# no PAT): repr=False on the requests, off every Result, never argv (child
# args ride stdin), never a durable sink.
DEV_BOX_WEBUI_FIELDS = frozenset({"project", "url", "pat", "name", "agent",
                                  "editor",
                                  # The base branch this box's agent works —
                                  # in-box, and validated against the mirror
                                  # before the box is created.
                                  "branch",
                                  # The dev box's agent model/effort. Without these
                                  # the box window's dev preset would have its model
                                  # dropped HERE and again in the verb's kwarg list,
                                  # and the box would silently run the default —
                                  # on the box type where the choice matters most.
                                  "model", "effort",
                                  # The box's working mode and doer/checker
                                  # models (in-box; gated in box_add).
                                  "harness_mode", "doer_model", "checker_model",
                                  "pi_doer_model", "pi_doer_thinking",
                                  "pi_checker_model", "pi_checker_thinking", "test_policy", "style",
                                  # Share files with the project (bool or absent
                                  # ⇒ off, the dev type's default) — like the
                                  # plain box window's field.
                                  "share",
                                  # The box's MCP servers (names; offered ones
                                  # only, gated in box_add) — not host-shaped.
                                  "mcps",
                                  # RS's status bar (#524; a bool, in-box).
                                  "status_bar",
                                  # The block on Claude's links to the
                                  # Anthropic account (a bool, in-box).
                                  "block_account_links",
                                  # The block on Claude Code's auto mode (a
                                  # bool, in-box).
                                  "block_auto_mode"})
# The dev-project provision boundary (the New Project box's dev card): minimal
# and deliberate. Adding a field here is a boundary edit — never open a
# path/host-shaped one. `workflow` threads the manifest the dialog was opened
# from (a BYO dev-flagged workflow creates what ITS manifest says); fail-closed
# in from_kwargs (dev_repo is rejected outside a dev-flagged workflow).
DEV_PROJECT_WEBUI_FIELDS = frozenset({"name", "workflow", "url", "pat",
                                      # The base branch the project's agent
                                      # works; validated against the mirror
                                      # pre-side-effect in create().
                                      "branch",
                                      "egress", "enable", "disable",
                                      # The dev card carries ONE model picker — the
                                      # agent the researcher talks to.
                                      "user_model", "user_effort",
                                      # pi's starting model + thinking level
                                      # (the dialog's pi tab), validated by the
                                      # same create delegation.
                                      "pi_model", "pi_thinking",
                                      # The working mode and the doer/checker
                                      # models, validated by the same delegation.
                                      "harness_mode", "doer_model", "checker_model",
                                      "pi_doer_model", "pi_doer_thinking",
                                      "pi_checker_model", "pi_checker_thinking",
                                      "test_policy", "style",
                                      # The skills that are on (ids of RS's
                                      # catalog), validated by the same
                                      # delegation.
                                      "skills",
                                      "doer_agent", "checker_agent",
                                      # The project's agent SET (an enum list,
                                      # in-box): absent ⇒ the workflow preset;
                                      # validated pre-spawn by the create
                                      # delegation, which refuses an empty set.
                                      "agents",
                                      # Read-only project folders: RELATIVE to
                                      # RS's datasets folder, never a host path —
                                      # the request's own from_kwargs resolves
                                      # them (rscore.resolve_data_mount_paths),
                                      # so the pre-spawn check and the child
                                      # pass the same gate.
                                      "mount",
                                      # RS's status bar (#524; a bool, in-box).
                                      "status_bar",
                                      # The block on Claude's links to the
                                      # Anthropic account (a bool, in-box).
                                      "block_account_links",
                                      # The block on Claude Code's auto mode
                                      # (a bool, in-box).
                                      "block_auto_mode",
                                      # The project's two blocks (bools,
                                      # in-box), validated by the same
                                      # delegation.
                                      "block_own_web", "block_handmade_subagents",
                                      # The MCP servers of the project's own
                                      # agent (names from the gateway's list),
                                      # validated by the same delegation.
                                      "mcp_servers"})
# The gitea-password verb's input boundary: ONE field, a SECRET (repr=False on
# the request, off the Result, never a durable sink). The step-up `proof` is
# consumed in dispatch and never reaches this filter.
DEV_PASSWD_WEBUI_FIELDS = frozenset({"password"})
# The backup of every service, and the restore of an uploaded one. `passphrase`
# is the ONLY relayable field: where the file is or goes is the engine's own, so
# no browser value can steer the read or the write.
SERVICES_BACKUP_WEBUI_FIELDS = frozenset({"passphrase"})
# Discard: without `name` the kept backup; with it, one copy a restore kept,
# by its plain file name (service_backup checks it names a file directly in its
# folder for those copies; never a path).
SERVICES_BACKUP_DISCARD_WEBUI_FIELDS = frozenset({"name"})
# Set/clear one container type's model+effort default in the operator's
# untracked override file (the Referee, Analyst and Surveyor controls on Host → Defaults). Name-shaped catalog tokens + a bool only — nothing host-shaped;
# the contract is full-pair-or-clear (no partial writes).
MODEL_DEFAULT_WEBUI_FIELDS = frozenset({"type", "model", "effort", "clear"})
# What a review runs on: an account's id, and a model with its effort or thinking
# level, held to the catalog for Claude Code and to PI_MODEL_RE and pi's levels
# for pi (rscore._account_choice_problem).
REVIEWER_SET_WEBUI_FIELDS = frozenset({"account", "model", "effort"})
# An account of the services' agents: its harness, its provider and its
# credential (a SECRET: repr=False on the request, never in a result or a log;
# held to characters pi neither runs nor expands). Everything after that names
# it by its id, which is compared with the stored ones only.
ACCOUNT_SET_WEBUI_FIELDS = frozenset({"harness", "provider", "credential"})
ACCOUNT_ID_WEBUI_FIELDS = frozenset({"id"})
ACCOUNT_AT_ONCE_WEBUI_FIELDS = frozenset({"id", "at_once"})
# `model` is held to PI_MODEL_RE.
ACCOUNT_TEST_WEBUI_FIELDS = frozenset({"id", "model"})
# Save one host setting or put it back to its default (Host → Defaults: the
# task limit, the hold on new releases, the Allowlist): each setting's value
# and its own reset bool, one per request — nothing host-shaped.
HOST_SETTINGS_SET_WEBUI_FIELDS = frozenset({"pids_limit", "reset",
                                            "release_min_age_days",
                                            "reset_release_min_age",
                                            # a list of lines; pushed to
                                            # every allowlist project at once
                                            "allowlist", "reset_allowlist"})
# The user's own writing styles (Host → Writing styles): a name checked against
# the style-name pattern (the only value a file path is built from), a one-line
# description and a text that are only ever stored as JSON values.
STYLE_SET_WEBUI_FIELDS = frozenset({"name", "description", "text"})
STYLE_NAME_WEBUI_FIELDS = frozenset({"name"})
# The skill collection: a project's name, ids of RS's catalog and names of
# project types, each checked against what there is.
SKILL_LIST_WEBUI_FIELDS = frozenset({"project"})
SKILL_SET_WEBUI_FIELDS = frozenset({"project", "skills"})
SKILL_DEFAULT_WEBUI_FIELDS = frozenset({"name", "types"})
# The user's own skills: a name checked against the skill-name pattern (the only
# value a file path is built from), a group of the catalog, a one-line
# description, a yes or no, and the instructions, only ever stored as JSON values.
SKILL_SAVE_WEBUI_FIELDS = frozenset({"name", "group", "description", "user_only", "text"})
SKILL_NAME_WEBUI_FIELDS = frozenset({"name"})

# The MCP gateway's server list (Services → MCP). An address and header
# NAMES are operator text; header VALUES are secrets that go only into the 0600
# list on the host — never argv, env or a log (the audit line carries no args).
MCP_SERVER_ADD_WEBUI_FIELDS = frozenset({"name", "url", "description", "headers"})
MCP_SERVER_EDIT_WEBUI_FIELDS = frozenset({"name", "url", "description",
                                          "headers_set", "headers_remove"})
# The tick for new projects: a server's name and a bool.
MCP_SERVER_DEFAULT_WEBUI_FIELDS = frozenset({"name", "default"})
MCP_SERVER_NAME_WEBUI_FIELDS = frozenset({"name"})
# A pasted configuration to read into drafts of the Add form: one text,
# parsed only (json, shlex), never run; nothing pasted reaches docker.
MCP_SERVER_DRAFT_WEBUI_FIELDS = frozenset({"text"})
# A server RS runs (an image, or a package). The image reference, its
# arguments, port, path and data folder are operator-supplied docker inputs,
# each validated by the request (a reference by docker's grammar, the
# arguments only ever after the image, the data folder only ever a NAMED
# volume's target, never a bind source). A package's registry is npm or pypi,
# its name that registry's own name grammar, its version one exact version
# and its command a file name: each reaches the install and the run as one
# argv element, never a shell, never a docker option. Setting and header
# VALUES are secrets: they go only into the 0600 settings file and the 0600
# list on the host — never into a package's install.
MCP_RUN_ADD_WEBUI_FIELDS = frozenset({"name", "image", "args", "port", "path", "data",
                                      "settings", "headers", "destinations",
                                      "description", "registry", "package",
                                      "version", "command"})
MCP_RUN_EDIT_WEBUI_FIELDS = frozenset({"name", "description", "args", "port", "path",
                                       "data", "settings_set", "settings_remove",
                                       "headers_set", "headers_remove", "destinations",
                                       "version", "command"})
# Wiring one consumer (a project's agents, or one of its boxes) to servers.
MCP_WIRE_WEBUI_FIELDS = frozenset({"project", "box", "servers"})
# One provider's API key (search.PROVIDERS): the provider's id and the key (a
# SECRET: repr=False on the request, never in a result or a log); its
# removal names the provider only.
SEARCH_KEY_WEBUI_FIELDS = frozenset({"provider", "key"})
SEARCH_KEY_NAME_WEBUI_FIELDS = frozenset({"provider"})
# The one searcher (its account, model and effort, held to the reviewer's rule),
# the contact address, the recent list, the sidebar switch,
# the VPN version's tick, how often a VPN search tries one site through each
# exit and the kinds of file handed to agents, saved whole.
SEARCH_SETTINGS_WEBUI_FIELDS = frozenset({"name", "account", "model", "effort",
                                          "contact", "recent", "sidebar",
                                          "tiers", "vpn", "tries_per_exit",
                                          "file_kinds"})
# One VPN exit: its name, and its configuration as the provider's file as
# text, OR its fields typed by hand (an object). Both hold the tunnel's
# private key (a SECRET: repr=False on the request, never in a result or a
# log).
SEARCH_VPN_WEBUI_FIELDS = frozenset({"name", "config", "manual"})
# One VPN exit by its name (its removal).
SEARCH_VPN_NAME_WEBUI_FIELDS = frozenset({"name"})
# The exits' new order: every stored exit's name, once each.
SEARCH_VPN_ORDER_WEBUI_FIELDS = frozenset({"names"})
# One search in the service (view, report, stop), or one kept conversation,
# by its id.
SEARCH_ID_WEBUI_FIELDS = frozenset({"id"})
# The operator's question from the Search page: the text, the conversation it
# continues (or null for a new one), whether to include that conversation, and
# whether to ask it through the VPN version.
SEARCH_ASK_WEBUI_FIELDS = frozenset({"question", "conversation", "include", "vpn"})
# The Agent KB: one site by its host name; one suggestion or rule by its id;
# an approval (its id, and optionally the operator's edit: an object of
# exactly the site, situation, action and note, checked by the request); an
# approved rule's new text; one site's start to forget, by kind (normal, vpn).
SEARCH_KB_SITE_WEBUI_FIELDS = frozenset({"site"})
SEARCH_KB_ID_WEBUI_FIELDS = frozenset({"id"})
SEARCH_KB_APPROVE_WEBUI_FIELDS = frozenset({"id", "edit"})
SEARCH_KB_RULE_EDIT_WEBUI_FIELDS = frozenset({"id", "situation", "action", "note"})
SEARCH_KB_FORGET_WEBUI_FIELDS = frozenset({"site", "kind"})
MCP_WIRING_WEBUI_FIELDS = frozenset({"project"})
# Put one version pin back to the shipped value (the Host → Software tab's "Use repo
# version" button). One name-shaped token; the request refuses anything that is
# not a resettable pin of the tracked versions.env.
PIN_RESET_WEBUI_FIELDS = frozenset({"key"})
# The app-pin check and write take the key alone (never a version).
APP_REFRESH_WEBUI_FIELDS = frozenset({"key"})
# The build-lane verbs that WRITE versions.local.env (each refresh calls
# rscore._set_version_pin, a read-modify-write of the whole file). A pin reset
# landing between one's read and write would be silently undone, or would undo
# the bump, so dispatch refuses a reset while any of these is running or queued.
# Pulls and the fleet rebuild only READ pins, so they do not block a reset.
_PIN_WRITING_BUILD_VERBS = frozenset({"agent_refresh", "editor_refresh",
                                      "reader_refresh", "app_refresh"})
# Inline verbs that write versions.local.env and so wait for the verbs above.
_PIN_WRITE_VERBS = frozenset({"pin_reset"})


def _verb_dev_repo_remove(args: dict, progress=None) -> dict:
    # Step-up gated (STEP_UP_VERBS) + tailed (PROGRESS_VERBS): the delete makes
    # N bounded gitea calls (enumerate + delete each retired fork + the mirror),
    # so it runs as an op rather than inside the webui's 30s relay window.
    # `progress` is forwarded so the fork-gate / delete milestones reach the tail.
    safe = {k: v for k, v in args.items() if k in DEV_TARGET_WEBUI_FIELDS}
    req = rscore.DevRepoRemoveRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_repo_remove(req, progress))


def _image_build_in_flight(repo: str) -> bool:
    """True when a build of `repo` is running: a live build job names it (from
    its spawn, before it holds anything), or the repo's build lock is held (a
    build from the terminal, or the removal of its mirror)."""
    wanted = repo.lower() if isinstance(repo, str) else ""
    if any(op["verb"] == "dev_image_build" and op.get("target", "").lower() == wanted
           for op in _live_dev_lane_ops()):
        return True
    return rscore.image_build_running(repo)


def _verb_dev_image_active(_args: dict, _progress=None) -> dict:
    """The image builds running right now: [{op_id, repo}]. What the Images
    tab needs after a reload to show a repo as building and to offer its log
    and Cancel again. A read of the lane's own job records; no Gitea call."""
    return {"builds": [{"op_id": op["op_id"], "repo": op.get("target", "")}
                       for op in _live_dev_lane_ops()
                       if op["verb"] == "dev_image_build"]}


def _verb_dev_image_show(args: dict, _progress=None) -> dict:
    # A read: never starts Gitea, a few bounded loopback calls.
    safe = {k: v for k, v in args.items() if k in DEV_TARGET_WEBUI_FIELDS}
    req = rscore.DevImageRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_image_show(req))


def _verb_dev_image_discard(args: dict, _progress=None) -> dict:
    # No step-up: the image is rebuilt from its commit. Refused while the
    # repo is being built, so a discard never races the build's own replace.
    safe = {k: v for k, v in args.items() if k in DEV_TARGET_WEBUI_FIELDS}
    req = rscore.DevImageRequest.from_kwargs(**safe)  # may raise ValidationError
    if _image_build_in_flight(req.repo):
        raise rscore.ValidationError(
            rscore.BUILD_LOCK_HELD_MSG.format(repo=req.repo))
    return dataclasses.asdict(rscore.dev_image_discard(req))


def _verb_dev_image_cancel(args: dict, _progress=None) -> dict:
    """Stop a running image build. Writes the cancel record into the job's own
    lock FIRST, then signals the job: it ends as an interrupted build does
    (its builder removed by its own clean-up) and reads the record to say
    "cancelled". Nothing is destroyed from here, so this returns at once and
    works whatever the job is doing, a builder half created included. A build
    that is already storing its image finishes: its log then ends "done"."""
    op_id = args.get("op_id")
    if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
        raise rscore.ValidationError(f"op_id is not a safe basename: {op_id!r}")
    holder = _read_dev_box_lock(op_id)
    pid = holder.get("pid")
    if (holder.get("verb") not in _DEV_LANE_CANCELLABLE or not isinstance(pid, int)
            or not _dev_box_lock_alive(op_id)):
        raise rscore.ValidationError("that build is not running any more")
    try:
        _write_dev_box_lock(op_id, pid, holder.get("verb") or "",
                            target=holder.get("target") or "", cancelled=True)
    except OSError as e:
        raise rscore.ValidationError(
            f"the cancel could not be recorded ({e.strerror or 'I/O error'}), "
            f"so the build was not stopped")
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGTERM)
    return {"op_id": op_id, "cancelling": True}


def _verb_dev_repo_list(_args: dict, _progress=None) -> dict:
    req = rscore.DevRepoListRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_repo_list(req))


def _verb_dev_attach(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_ATTACH_WEBUI_FIELDS}
    req = rscore.DevAttachRequest.from_kwargs(**safe)    # may raise ValidationError
    return dataclasses.asdict(rscore.dev_attach(req))


def _verb_dev_detach(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_DETACH_WEBUI_FIELDS}
    req = rscore.DevDetachRequest.from_kwargs(**safe)    # may raise ValidationError
    return dataclasses.asdict(rscore.dev_detach(req))


def _verb_dev_sync(args: dict, _progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_TARGET_WEBUI_FIELDS}
    req = rscore.DevSyncRequest.from_kwargs(**safe)      # may raise ValidationError
    return dataclasses.asdict(rscore.dev_sync(req))


def _verb_dev_set_active_fork(args: dict, _progress=None) -> dict:
    # Management's global per-repo active-fork selector (the ≥2-live-forks
    # edge). A user-initiated WRITE (dev_sync posture: resumes an enabled
    # gitea, never creates); re-stages the wiring on attached projects.
    safe = {k: v for k, v in args.items() if k in DEV_ACTIVE_FORK_WEBUI_FIELDS}
    req = rscore.DevSetActiveForkRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_set_active_fork(req))


def _verb_dev_set_fetch_enabled(args: dict, _progress=None) -> dict:
    # Show/hide one repo on the webui's rs-fetch lists. A pure host-file write —
    # no gitea call at all, so it is neither step-up (it destroys nothing and the
    # same click reverses it) nor a progress verb (nothing to tail); an inline
    # relay inside the webui's 30s window is right. Token-gated by the
    # deny-by-default rule like every other dev verb.
    safe = {k: v for k, v in args.items() if k in DEV_FETCH_ENABLED_WEBUI_FIELDS}
    req = rscore.DevSetFetchEnabledRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_set_fetch_enabled(req))


def _verb_dev_purge_consumer(args: dict, progress=None) -> dict:
    # Delete a RETIRED dev identity (gitea user + every fork it owns) so its
    # name can be reused. STEP-UP gated (it deletes history irreversibly) and a
    # TAILED op — hence dev_purge_consumer sits in BOTH STEP_UP_VERBS and
    # PROGRESS_VERBS; dispatch gates op-log creation on the latter, so a tailed
    # op outside it would write no file and the browser would tail nothing.
    safe = {k: v for k, v in args.items() if k in DEV_PURGE_WEBUI_FIELDS}
    req = rscore.DevPurgeConsumerRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_purge_consumer(req, progress=progress))


def _verb_dev_commits(args: dict, _progress=None) -> dict:
    # The Fetch tab's lazy per-row commit list (PR expanders + branch
    # expanders). A bounded READ on the accept thread (one fork-list GET + one
    # commits GET, both API_TIMEOUT_S=15 < the webui's 30s relay window);
    # never starts gitea.
    safe = {k: v for k, v in args.items() if k in DEV_COMMITS_WEBUI_FIELDS}
    req = rscore.DevCommitsRequest.from_kwargs(**safe)   # may raise ValidationError
    return dataclasses.asdict(rscore.dev_commits(req))


def _verb_dev_review_commits(args: dict, _progress=None) -> dict:
    # The review page's read. A READ on the accept thread inside one time
    # budget below the webui's 30s relay window; never starts gitea.
    safe = {k: v for k, v in args.items() if k in DEV_REVIEW_COMMITS_WEBUI_FIELDS}
    req = rscore.DevReviewCommitsRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_review_commits(req))


def _verb_dev_status(_args: dict, _progress=None) -> dict:
    # The Services-page read: no fields; NEVER starts gitea (a stopped one
    # reports running:false immediately — dev_gitea_start is the explicit verb).
    req = rscore.DevStatusRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_status(req))


def _verb_dev_reviews(_args: dict, _progress=None) -> dict:
    # The review HISTORY read: no fields, and no gitea/docker call at all —
    # a pure host-file walk of the verdict ledger, so it answers with gitea
    # stopped (which is the whole point: a review must outlive the row it was
    # run against).
    req = rscore.DevReviewsRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_reviews(req))


def _verb_review_active(_args: dict, _progress=None) -> dict:
    """The reviews waiting or running, each with what it is about: {"ops":
    [{op_id, repo, pr or commit}]}. Host files only. One whose lock file does
    not say what it reviews (from an earlier RS) is left out."""
    ops = []
    for op_id in _live_review_ops():
        rec = _read_review_lock(op_id)
        what = next((k for k in ("pr", "commit") if rec.get(k)), None)
        if rec.get("repo") and what:
            ops.append({"op_id": op_id, "repo": rec["repo"], what: rec[what]})
    return {"ops": ops}


def _verb_dev_repo_status(args: dict, _progress=None) -> dict:
    # ONE repo's Development status (the per-project Fetch tab) — the
    # repo-scoped sibling of dev_status: same never-starts-gitea posture, one
    # repo_status read + host-file reviews/attachments. Repo-targeted like
    # dev_sync, so it shares DEV_TARGET_WEBUI_FIELDS.
    safe = {k: v for k, v in args.items() if k in DEV_TARGET_WEBUI_FIELDS}
    req = rscore.DevRepoStatusRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_repo_status(req))


def _verb_dev_gitea_start(_args: dict, progress=None) -> dict:
    # Deliberate gitea enable/provision (the Enable button on Services → Gitea).
    # No fields. A tailed op (PROGRESS_VERBS) — thread `progress` so the one-time
    # image pull streams milestones to the view log.
    req = rscore.DevGiteaStartRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_gitea_start(req, progress))


def _verb_dev_passwd(args: dict, progress=None) -> dict:
    # Set the sandbox-admin gitea password (the Services → Gitea
    # dialog). Step-up gated (STEP_UP_VERBS): a stolen session cookie must not
    # suffice to mint a gitea-admin credential. The password is the single
    # allow-listed field; a change-password failure raises HarnessError so the
    # detail never reaches the durable full log unscrubbed.
    safe = {k: v for k, v in args.items() if k in DEV_PASSWD_WEBUI_FIELDS}
    req = rscore.DevPasswdRequest.from_kwargs(**safe)    # may raise ValidationError
    return dataclasses.asdict(rscore.dev_passwd(req, progress))


def _verb_services_backup(args: dict, progress=None) -> dict:
    """Build-lane only: one encrypted backup of every shared service in the
    operator's backups folder, which the webui does NOT mount: the encrypted
    file reaches the webui only when the operator downloads it
    (_verb_services_backup_copy). The passphrase passes through the webui, so a
    compromised webui that sees both has the services' keys. STEP-UP gated in
    dispatch, against a stolen session: the file holds every key of the
    services."""
    safe = {k: v for k, v in args.items() if k in SERVICES_BACKUP_WEBUI_FIELDS}
    try:
        req = service_backup.ServiceBackupRequest.from_kwargs(**safe)
        res = service_backup.backup(
            req, progress, gitea_done=lambda: _end_gitea_hold(progress.op_id))
    except (rscore.ValidationError, rscore.HarnessError) as e:
        # A refusal in the build child is a die(): its line is what the page's
        # log tail shows.
        rscore.die(service_backup._reason(e))
    return dataclasses.asdict(res)


def _verb_services_backup_copy(_args: dict, progress=None) -> dict:
    """Build-lane only: copy the kept backup, encrypted as it is, into the
    volume the webui reads a download from. STEP-UP gated, like the backup."""
    try:
        service_backup.copy_for_download(progress)
    except (rscore.ValidationError, rscore.HarnessError) as e:
        rscore.die(service_backup._reason(e))
    print("the copy for the download is ready")
    return {}


def _verb_services_restore(args: dict, progress=None) -> dict:
    """Build-lane only: restore the file the browser uploaded, onto a machine
    with no service data (the engine looks again itself, and refuses on any).
    The result goes to the full log, which is what the page shows."""
    safe = {k: v for k, v in args.items() if k in SERVICES_BACKUP_WEBUI_FIELDS}
    try:
        req = service_backup.UploadedRestoreRequest.from_kwargs(**safe)
        res = service_backup.restore_uploaded(req, progress)
    except (rscore.ValidationError, rscore.HarnessError) as e:
        rscore.die(service_backup._reason(e))
    print("\nRestored, from the backup taken " + res.created_at + ":")
    for s, version in res.services.items():
        print(f"  {service_backup.TITLES[s]}" + ("" if s == "mcp" else f" ({version})"))
    if res.failed:
        print("Not started:")
        for line in res.failed:
            print(f"  {line}")
        rscore.die(service_backup.NOT_ALL_STARTED)
    print("Every service that was on is running.")
    return {}


def _services_work_running(verb: str) -> str | None:
    """Why a backup or a restore of the services must wait: it stops or starts
    every service in turn, so it neither queues nor runs beside work that uses
    one of them."""
    builds = _live_build_ops()
    return _gitea_held(verb) or _gitea_work_running() or (
        f"another action is running or waiting its turn "
        f"({_build_target_name(builds[0]['target'])}) — try again when it "
        "finishes" if builds else None)


def _verb_services_restore_check(_args: dict, _progress=None) -> dict:
    """Whether an upload may start: refused for what would refuse the restore
    itself, so nobody sends a large file for nothing. STEP-UP gated for the
    same reason: a mistyped master password shows before the upload."""
    service_backup.refuse_found(rscore._mcp_deadline())
    busy = _services_work_running("services_restore")
    if busy:
        raise rscore.ValidationError(busy)
    return {}


def _verb_services_backup_status(_args: dict, _progress=None) -> dict:
    # Where the kept backup is, how big and how old, the same for a backup of
    # Gitea alone, and whether this machine has any service data (`data`; None
    # when Docker did not say): without, the page offers a restore. What a
    # restore that was cut off had left is not data: the next one removes it. File stats
    # and one bounded docker call, no fields. A verb rather than a webui
    # filesystem read because the files sit OUTSIDE the webui's mount, and
    # because only the host knows the host path.
    try:
        data = bool(service_backup.found_here(rscore._mcp_deadline()))
    except (rscore.ValidationError, rscore.HarnessError):
        data = None
    return {**service_backup.status(), "data": data}


def _verb_services_backup_discard(args: dict, progress=None) -> dict:
    # STEP-UP gated and a progress verb, for dev_board_discard's reasons (below).
    safe = {k: v for k, v in args.items() if k in SERVICES_BACKUP_DISCARD_WEBUI_FIELDS}
    return service_backup.discard(progress, **safe)


def _verb_dev_board_discard(args: dict, progress=None) -> dict:
    # Remove the kept backup of Gitea alone. STEP-UP GATED (maintainer ruling,
    # 2026-09-14): after an agent has destroyed a fork this file may be the ONLY copy of that
    # board, so a live session alone must not be enough to delete it — the
    # earlier reasoning that it is cheap because you can "just take another" is
    # false in exactly the case the feature exists for.
    #
    # In PROGRESS_VERBS despite being two unlinks: the browser's confirm dialog
    # tails an op, so a verb reachable from it must mint one or the dialog has no
    # success path to take.
    req = rscore.DevBoardDiscardRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_board_discard(req, progress))


def _verb_dev_gitea_discard_previous(_args: dict, progress=None) -> dict:
    # Remove the Gitea release kept after an upgrade: its container, its data,
    # the backup taken just before the upgrade. STEP-UP gated — it deletes the
    # only way back. A progress verb, so the confirm dialog has an op to tail.
    req = rscore.DevGiteaDiscardPreviousRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_gitea_discard_previous(req, progress))


def _verb_dev_gitea_remove_keys(_args: dict, progress=None) -> dict:
    # Remove the keys a deleted Gitea left. No field; STEP-UP gated and a
    # progress verb for dev_gitea_discard_previous's reasons (above).
    req = rscore.DevGiteaRemoveKeysRequest.from_kwargs()
    return dataclasses.asdict(rscore.dev_gitea_remove_keys(req, progress))


# The closed lifecycle vocabulary — the host-root boundary. Adding a verb here
# is a deliberate, security-reviewed edit; never a docker passthrough.
VERBS = {
    "list": _verb_list,
    "status": _verb_status,
    "workflows": _verb_workflows,
    "models": _verb_models,
    "working_modes": _verb_working_modes,
    "test_policies": _verb_test_policies,
    "model_default_set": _verb_model_default_set,
    "reviewer_settings": _verb_reviewer_settings,
    "reviewer_set": _verb_reviewer_set,
    "account_list": _verb_account_list,
    "account_set": _verb_account_set,
    "account_at_once": _verb_account_at_once,
    "account_remove": _verb_account_remove,
    "account_resume": _verb_account_resume,
    "account_test": _verb_account_test,
    "account_earlier_delete": _verb_account_earlier_delete,
    "host_settings": _verb_host_settings,
    "host_settings_set": _verb_host_settings_set,
    "style_list": _verb_style_list,
    "style_set": _verb_style_set,
    "style_remove": _verb_style_remove,
    "skill_list": _verb_skill_list,
    "skill_set": _verb_skill_set,
    "skill_default": _verb_skill_default,
    "skill_save": _verb_skill_save,
    "skill_remove": _verb_skill_remove,
    "mcp_server_list": _verb_mcp_server_list,
    "aldine_off": _verb_aldine_off,
    "aldine_status": _verb_aldine_status,
    "runner_off": _verb_runner_off,
    "search_on": _verb_search_on,
    "search_off": _verb_search_off,
    "search_status": _verb_search_status,
    "search_key_set": _verb_search_key_set,
    "search_key_clear": _verb_search_key_clear,
    "search_settings": _verb_search_settings,
    "search_settings_set": _verb_search_settings_set,
    "search_vpn": _verb_search_vpn,
    "search_vpn_set": _verb_search_vpn_set,
    "search_vpn_clear": _verb_search_vpn_clear,
    "search_vpn_order": _verb_search_vpn_order,
    "search_clear": _verb_search_clear,
    "search_list": _verb_search_list,
    "search_running": _verb_search_running,
    "search_view": _verb_search_view,
    "search_report": _verb_search_report,
    "search_stop": _verb_search_stop,
    "search_ask": _verb_search_ask,
    "search_conversations": _verb_search_conversations,
    "search_conversation": _verb_search_conversation,
    "search_conversation_delete": _verb_search_conversation_delete,
    "search_conversations_clear": _verb_search_conversations_clear,
    "search_kb": _verb_search_kb,
    "search_kb_site": _verb_search_kb_site,
    "search_kb_approve": _verb_search_kb_approve,
    "search_kb_reject": _verb_search_kb_reject,
    "search_kb_rule_edit": _verb_search_kb_rule_edit,
    "search_kb_rule_remove": _verb_search_kb_rule_remove,
    "search_kb_forget": _verb_search_kb_forget,
    "search_kb_clear": _verb_search_kb_clear,
    "mcp_server_add": _verb_mcp_server_add,
    "mcp_server_draft": _verb_mcp_server_draft,
    "mcp_server_edit": _verb_mcp_server_edit,
    "mcp_server_default": _verb_mcp_server_default,
    "mcp_server_remove": _verb_mcp_server_remove,
    "mcp_server_stop": _verb_mcp_server_stop,
    "mcp_server_logs": _verb_mcp_server_logs,
    "mcp_server_test": _verb_mcp_server_test,
    "mcp_server_list_reset": _verb_mcp_server_list_reset,
    "mcp_wiring": _verb_mcp_wiring,
    "mcp_wire": _verb_mcp_wire,
    "mcp_grants_reset": _verb_mcp_grants_reset,
    "pin_reset": _verb_pin_reset,
    "software_status": _verb_software_status,
    "agent_refresh_check": _verb_agent_refresh_check,
    "app_refresh_check": _verb_app_refresh_check,
    "editor_refresh_check": _verb_editor_refresh_check,
    "reader_refresh_check": _verb_reader_refresh_check,
    "op_full_tail": _verb_op_full_tail,
    "build_alive": _verb_build_alive,
    "lifecycle_active": _verb_lifecycle_active,
    "build_active": _verb_build_active,
    # start / stop / update are NOT here: they run on the lifecycle lane
    # (LIFECYCLE_DISPATCH), so the inline path cannot hold the accept thread
    # for a container recreate. create / destroy are NOT here either: they run
    # on the create lane (dispatch's create/destroy branch, run_create_import).
    "attach": _verb_attach,
    "box_add": _verb_box_add,
    "box_remove": _verb_box_remove,
    "box_list": _verb_box_list,
    "box_presets": _verb_box_presets,
    "box_folders": _verb_box_folders,
    "box_settings": _verb_box_settings,
    "project_folders": _verb_project_folders,
    "project_agents": _verb_project_agents,
    "allowlist": _verb_allowlist,
    "allowlist_blocked": _verb_allowlist_blocked,
    "project_packages": _verb_project_packages,
    "track_reader": _verb_track_reader,
    "project_folders_set": _verb_project_folders_set,
    "port_add": _verb_port_add,
    "port_remove": _verb_port_remove,
    "box_web_address": _verb_box_web_address,
    "port_list": _verb_port_list,
    "port_detect": _verb_port_detect,
    "dev_repo_remove": _verb_dev_repo_remove,
    "dev_repo_list": _verb_dev_repo_list,
    "dev_image_show": _verb_dev_image_show,
    "dev_image_active": _verb_dev_image_active,
    "dev_image_discard": _verb_dev_image_discard,
    "dev_image_cancel": _verb_dev_image_cancel,
    "dev_attach": _verb_dev_attach,
    "dev_detach": _verb_dev_detach,
    "dev_sync": _verb_dev_sync,
    "dev_status": _verb_dev_status,
    "dev_repo_status": _verb_dev_repo_status,
    "dev_reviews": _verb_dev_reviews,
    "review_active": _verb_review_active,
    "dev_gitea_start": _verb_dev_gitea_start,
    "dev_passwd": _verb_dev_passwd,
    "dev_set_active_fork": _verb_dev_set_active_fork,
    "dev_set_fetch_enabled": _verb_dev_set_fetch_enabled,
    "dev_purge_consumer": _verb_dev_purge_consumer,
    "dev_commits": _verb_dev_commits,
    "dev_review_commits": _verb_dev_review_commits,
    "services_backup_status": _verb_services_backup_status,
    "services_backup_discard": _verb_services_backup_discard,
    "services_restore_check": _verb_services_restore_check,
    "dev_board_discard": _verb_dev_board_discard,
    "dev_gitea_discard_previous": _verb_dev_gitea_discard_previous,
    "dev_gitea_remove_keys": _verb_dev_gitea_remove_keys,
    # NOTE: there is deliberately NO verb that restores a backup over existing
    # services. It is destructive enough that it stays a host-side act; the
    # build lane's services_restore refuses on a machine with service data.
}

# Verbs requiring step-up re-auth: a FRESH login proof (derived client-side
# from the re-typed master password) in the request, not just a live session
# token, so a stolen token alone cannot trigger them. `destroy` is
# the data-destroying verb; this is the cheap half of its gate (the recoverable
# soft-delete + rate-limit land before the webui is exposed beyond localhost).
STEP_UP_VERBS = frozenset({"destroy", "box_remove", "dev_repo_remove",
                           "dev_passwd", "dev_purge_consumer",
                           "services_backup", "services_backup_discard",
                           "services_backup_copy", "services_restore_check",
                           "services_restore", "dev_board_discard",
                           "dev_gitea_upgrade", "dev_gitea_discard_previous",
                           "dev_gitea_remove_keys", "dev_gitea_rollback"})

# Deny-by-default gating: a verb in VERBS but NOT in this read allowlist
# requires a valid session token. Inverting the set (vs an explicit *gated*
# set) means any verb added to VERBS is gated automatically unless someone
# *explicitly* opens it — the safe direction for a host-root-equivalent
# surface. `list`/`status` expose no SSH password, so they stay open (a
# same-uid peer already reads them via the CLI).
OPEN_VERBS = frozenset({"list", "status"})

# Token-gated verbs whose SUCCESSFUL calls leave no audit line: the webui asks
# for them again and again while a page is open (port_detect on every tab-strip
# refresh of an open project, track_reader at each look at a stopped project's
# record, search_running on the timer of the sidebar's and the Activity tab's
# number), so auditing each success would bury real events (maintainer ruling
# 2026-10-24). Their refusals are still audited like any other verb's.
UNAUDITED_SUCCESS_VERBS = frozenset({"port_detect", "track_reader", "search_running"})

# Auth verbs live OUTSIDE VERBS — they grant no docker capability, so they are
# handled on a distinct path in dispatch and never reach rscore. `logout`
# revokes the presented token (idempotent; you can only revoke your own).
AUTH_VERBS = frozenset({"login", "logout"})


# ---------------------------------------------------------------------------
# Build lane (F2 Slice 2)
#
# Long builds (agent/editor dist pulls, a full fleet rebuild) are multi-minute —
# running one inline on the serial UnixStreamServer would freeze every other
# verb. So build verbs live in a SEPARATE dispatch table (BUILD_DISPATCH),
# DELIBERATELY absent from VERBS: the inline-exec path (dispatch's `table.get`
# over VERBS) physically cannot resolve a build verb, so no future edit can run a
# build on the accept thread. dispatch's build branch is the sole entry — it
# token-gates, validates, refuses a second build of the same target, spawns a
# DETACHED child, and returns started:true at once. The child (run_build) owns
# the op-log, points fd 1/2 at the HOST-ONLY full log (the raw firehose the
# authenticated op_full_tail relays), waits its turn on the build queue, emits
# coarse view-log milestones, and always releases its locks.
# ---------------------------------------------------------------------------

# Only `agent` is browser-relayable (an enum); editor/rebuild take no args.
AGENT_PULL_WEBUI_FIELDS = frozenset({"agent"})


def _verb_agent_pull(args: dict, progress=None) -> dict:
    agent = args.get("agent", rscore.DEFAULT_AGENT)
    if agent not in rscore.KNOWN_AGENTS:          # defense-in-depth (parent re-checks pre-spawn)
        raise rscore.ValidationError(
            f"unknown agent {agent!r} (known: {', '.join(rscore.KNOWN_AGENTS)})")
    return rscore.agent_pull(agent=agent, progress=progress)


def _verb_editor_pull(_args: dict, progress=None) -> dict:
    return rscore.editor_pull(progress=progress)


def _verb_agent_refresh(args: dict, progress=None) -> dict:
    agent = args.get("agent", rscore.DEFAULT_AGENT)
    if agent not in rscore.KNOWN_AGENTS:          # defense-in-depth (parent re-checks pre-spawn)
        raise rscore.ValidationError(
            f"unknown agent {agent!r} (known: {', '.join(rscore.KNOWN_AGENTS)})")
    return rscore.agent_refresh(agent=agent, progress=progress)


def _verb_editor_refresh(_args: dict, progress=None) -> dict:
    return rscore.editor_refresh(progress=progress)


def _verb_reader_pull(_args: dict, progress=None) -> dict:
    return rscore.reader_pull(progress=progress)


def _verb_reader_refresh(_args: dict, progress=None) -> dict:
    return rscore.reader_refresh(progress=progress)


def _verb_node_pull(_args: dict, progress=None) -> dict:
    # Node is a SEED, not a managed dist — there is deliberately NO node_refresh
    # verb (STAGE_NODE_SEED). This pull is the whole build-lane surface.
    return rscore.node_pull(progress=progress)


def _app_build_key(args: dict) -> str:
    """The app pin key of an app_pull / app_refresh build child: the key alone
    (APP_REFRESH_WEBUI_FIELDS), checked again here (defense-in-depth — the
    dispatch checked it before spawning)."""
    key = {k: v for k, v in args.items() if k in APP_REFRESH_WEBUI_FIELDS}.get("key")
    if not (isinstance(key, str) and key in rscore.APP_PINS):
        raise rscore.ValidationError("unknown app version setting")
    return key


def _verb_app_pull(args: dict, progress=None) -> dict:
    key = _app_build_key(args)
    # A refusal in the build child is a die(): the lane prints nothing for a
    # ValidationError, so its text would never reach the page's log tail.
    try:
        return rscore.app_pull(key, progress=progress)
    except rscore.ValidationError as e:
        rscore.die(str(e))


def _verb_app_refresh(args: dict, progress=None) -> dict:
    key = _app_build_key(args)
    try:
        return rscore.app_refresh(key, progress=progress)
    except rscore.ValidationError as e:
        rscore.die(str(e))


def _verb_rebuild(_args: dict, progress=None) -> dict:
    rscore.rebuild(progress=progress)
    return {"rebuilt": True}


# The child-only build vocabulary — NOT in VERBS (see the section header).
BUILD_DISPATCH = {
    "agent_pull": _verb_agent_pull,
    "editor_pull": _verb_editor_pull,
    "reader_pull": _verb_reader_pull,
    "node_pull": _verb_node_pull,
    "agent_refresh": _verb_agent_refresh,
    "editor_refresh": _verb_editor_refresh,
    "reader_refresh": _verb_reader_refresh,
    "app_pull": _verb_app_pull,
    "app_refresh": _verb_app_refresh,
    "rebuild": _verb_rebuild,
    "mcp_gateway_start": _verb_mcp_gateway_start,
    "aldine_on": _verb_aldine_on,
    "aldine_restart": _verb_aldine_restart,
    "runner_on": _verb_runner_on,
    "runner_restart": _verb_runner_restart,
    "stealth_browser_pull": _verb_stealth_browser_pull,
    "mcp_run_add": _verb_mcp_run_add,
    "mcp_run_edit": _verb_mcp_run_edit,
    "mcp_server_start": _verb_mcp_server_start,
    "mcp_server_restart": _verb_mcp_server_restart,
    "mcp_run_update": _verb_mcp_run_update,
    "services_backup": _verb_services_backup,
    "services_backup_copy": _verb_services_backup_copy,
    "services_restore": _verb_services_restore,
}
# The build verbs that act on one server RS runs: (field allowlist, request
# class). The dispatch checks the request's shape BEFORE spawning a child (a
# bad request must never start one: the client already holds started:true),
# and the child checks it again from the same table.
_MCP_RUN_BUILD_REQUESTS = {
    "mcp_run_add": (MCP_RUN_ADD_WEBUI_FIELDS, rscore.McpRunAddRequest),
    "mcp_run_edit": (MCP_RUN_EDIT_WEBUI_FIELDS, rscore.McpRunEditRequest),
    "mcp_server_start": (MCP_SERVER_NAME_WEBUI_FIELDS, rscore.McpServerNameRequest),
    "mcp_server_restart": (MCP_SERVER_NAME_WEBUI_FIELDS, rscore.McpServerNameRequest),
    "mcp_run_update": (MCP_SERVER_NAME_WEBUI_FIELDS, rscore.McpServerNameRequest),
}
_MCP_RUN_TARGET = "mcp-run"


def _build_lock_holder() -> dict | None:
    """The current build.lock {pid, op_id, verb}, or None if absent/unreadable."""
    try:
        return json.loads(paths.build_lock().read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None


def _build_in_progress() -> bool:
    """True iff the holder names a RUNNING build child for its op (a waiting
    build is never the holder). A holder whose child is dead, a zombie, or
    whose pid now belongs to another process is stale (False). No product path
    calls this since the build queue (the same-target refusal reads the per-op
    locks; an agent update reads the holder through rscore); it stays as the
    broker-side read of the holder, which archived pins exercise."""
    holder = _build_lock_holder()
    if holder is None:
        return False
    pid = holder.get("pid")
    op_id = holder.get("op_id")
    return (isinstance(pid, int) and isinstance(op_id, str)
            and _lane_child_alive(pid, _BUILD_CHILD_ARG, op_id))


def _write_build_lock(pid: int, op_id: str, verb: str) -> None:
    paths.build_lock().parent.mkdir(parents=True, exist_ok=True)
    paths.build_lock().write_text(json.dumps({"pid": pid, "op_id": op_id, "verb": verb}))


def _release_build_lock() -> None:
    with contextlib.suppress(FileNotFoundError):
        paths.build_lock().unlink()


def _clear_build_holder(op_id: str) -> None:
    # Only our own record: the holder is written under the queue flock, which
    # this child still holds, so nothing else can have replaced it meanwhile —
    # but a child that never got the flock must not touch another build's.
    holder = _build_lock_holder()
    if isinstance(holder, dict) and holder.get("op_id") == op_id:
        _release_build_lock()


# What a build works on — the unit the same-target refusal keys on: a Pull and
# a Refresh of one dist are the same work, different dists queue freely.
_BUILD_TARGETS = {
    "agent_pull": "agent", "agent_refresh": "agent",
    "editor_pull": "editor", "editor_refresh": "editor",
    "reader_pull": "reader", "reader_refresh": "reader",
    "node_pull": "node",
    "app_pull": "app", "app_refresh": "app",
    "rebuild": "fleet",
    "mcp_gateway_start": "mcp-gateway",
    "aldine_on": "aldine", "aldine_restart": "aldine",
    "runner_on": "runner", "runner_restart": "runner", "stealth_browser_pull": "runner",
    "services_backup": "services-backup",
    "services_backup_copy": "services-download",
    "services_restore": "services-restore",
    **{verb: _MCP_RUN_TARGET for verb in _MCP_RUN_BUILD_REQUESTS},
}
# Browser-facing names for the refusal text.
_BUILD_TARGET_NAMES = {"editor": "the editor download", "reader": "the reader download",
                       "node": "the node runtime", "fleet": "the image fleet",
                       "mcp-gateway": "the MCP gateway", "aldine": "Aldine",
                       "runner": "the runner",
                       "services-backup": "a backup of the services",
                       "services-download": "a download of the backup",
                       "services-restore": "a restore of the services"}


def _build_target(verb: str, args: dict) -> str:
    base = _BUILD_TARGETS[verb]
    if base == "agent":
        # The same default the verb applies, so {} and {"agent": "claude"}
        # are one target.
        return f"agent:{args.get('agent', rscore.DEFAULT_AGENT)}"
    if base == "app":
        # One app at a time; a Pull and a Refresh of it are the same work (the
        # key was checked before this is reached).
        return f"app:{args.get('key')}"
    if base == _MCP_RUN_TARGET:
        # One server at a time; different servers queue (the name was checked
        # before this is reached).
        return f"{_MCP_RUN_TARGET}:{args.get('name')}"
    return base


def _build_target_name(target: str) -> str:
    if target.startswith("agent:"):
        return f"the {target[len('agent:'):]} agent download"
    if target.startswith("app:"):
        spec = rscore.APP_PINS.get(target[len("app:"):])
        return f"the {spec['label']} download" if spec else "the app download"
    if target.startswith(_MCP_RUN_TARGET + ":"):
        return f"the MCP server {target[len(_MCP_RUN_TARGET) + 1:]}"
    return _BUILD_TARGET_NAMES.get(target, target)


def _build_op_lock_path(op_id: str) -> Path:
    return paths.build_locks_dir() / f"{op_id}.json"


def _write_build_op_lock(op_id: str, pid: int, verb: str, target: str,
                         agent: str | None) -> None:
    paths.build_locks_dir().mkdir(parents=True, exist_ok=True)
    rec = {"pid": pid, "verb": verb, "target": target}
    if agent is not None:
        rec["agent"] = agent
    if verb in ("services_backup", "services_restore"):
        rec["holds_gitea"] = True           # a backup: until _end_gitea_hold
    _build_op_lock_path(op_id).write_text(json.dumps(rec))


def _end_gitea_hold(op_id: str) -> None:
    """Called in a backup's child once Gitea's part is over: the verbs that
    reach Gitea work again while the other services are copied. The record is
    replaced by a rename, since the broker reads it meanwhile. A failed write
    only leaves them refused until the backup ends."""
    rec = _build_op(op_id)
    if rec is None or not rec.pop("holds_gitea", False):
        return
    path = _build_op_lock_path(op_id)
    tmp = path.with_suffix(".tmp")          # not *.json: readers never see it
    with contextlib.suppress(OSError):
        tmp.write_text(json.dumps(rec))
        tmp.replace(path)


def _release_build_op_lock(op_id: str) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _build_op_lock_path(op_id).unlink()


def _build_op(op_id: str) -> dict | None:
    """This build op's lock record if it is in flight (its child is alive),
    else None. Tolerant: a vanished, unreadable or garbled file reads as not
    in flight."""
    try:
        rec = json.loads(_build_op_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None
    if not isinstance(rec, dict):
        return None
    pid = rec.get("pid")
    if not isinstance(pid, int) or not _lane_child_alive(pid, _BUILD_CHILD_ARG, op_id):
        return None
    return rec


def _live_build_ops() -> list[dict]:
    """Every build in flight, oldest first: {op_id, verb, target, agent?, state}.
    A read — never creates the directory, never raises on a bad file."""
    try:
        found = list(paths.build_locks_dir().glob("*.json"))
    except (FileNotFoundError, OSError):
        return []
    stamped = []
    for path in found:
        try:
            stamped.append((path.stat().st_mtime, path))
        except OSError:                           # finished between glob and stat
            continue
    holder = _build_lock_holder()
    running = holder.get("op_id") if isinstance(holder, dict) else None
    out = []
    for _mtime, path in sorted(stamped):
        op_id = path.name[: -len(".json")]
        if not _OP_ID_RE.match(op_id):
            continue
        rec = _build_op(op_id)
        if rec is None:
            continue
        op = {"op_id": op_id, "verb": rec.get("verb"), "target": rec.get("target"),
              "state": "running" if running == op_id else "queued"}
        if isinstance(rec.get("agent"), str):
            op["agent"] = rec["agent"]
        out.append(op)
    return out


def _prune_dead_op_locks(locks_dir: Path, in_flight) -> None:
    """Drop the per-op lock files in `locks_dir` whose child is gone (a hard
    kill, or a child that ended before the parent wrote its lock).
    `in_flight(op_id)` is the lane's own liveness read, so a file is removed only
    when that read says its child is not running this op. Removes named files
    one by one, never the directory. Called only from each lane's write path in
    the parent, before it writes the new op's lock — reads never mutate."""
    try:
        paths = list(locks_dir.glob("*.json"))
    except (FileNotFoundError, OSError):
        return
    for path in paths:
        op_id = path.name[: -len(".json")]
        if not in_flight(op_id):
            with contextlib.suppress(FileNotFoundError, OSError):
                path.unlink()


def _prune_dead_build_locks() -> None:
    _prune_dead_op_locks(paths.build_locks_dir(), lambda op_id: _build_op(op_id) is not None)


def _spawn_build_child(op_id: str, verb: str, args: dict) -> int:
    """Spawn the DETACHED build child (`broker __run-build`). Mirrors start()'s
    Popen: start_new_session=True so a SIGTERM to the daemon's process group (or a
    broker restart) doesn't kill an in-flight build; stdout/stderr → paths.broker_log_file is
    only a startup backstop — run_build re-points fd 1/2 at its host-only full log
    once it has an _OpLog. Returns the child pid the parent records in the op's
    per-op build lock. The args JSON rides the child's STDIN, never argv (as the
    dev lane's): an MCP server's settings carry secret values, and an argv value
    is readable in /proc/<pid>/cmdline for the child's lifetime. The write+close
    is BrokenPipe-tolerant (a child dying at exec must not raise on the accept
    thread)."""
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(research_py), "broker", _BUILD_CHILD_ARG,
             op_id, verb],
            stdin=subprocess.PIPE, stdout=log, stderr=log, start_new_session=True,
            cwd=str(rscore.SCRIPT_DIR))
    finally:
        log.close()                               # the child holds its own dup'd fd
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.write(json.dumps(args).encode())
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.close()
    return proc.pid


def run_build(op_id: str, verb: str, args_json: str | None = None) -> None:
    """The DETACHED build child (invoked by `broker __run-build`). Owns the op-log
    for one build: points fd 1/2 at the HOST-ONLY full log (so docker build's
    inherited stdout/stderr + all prints stream there for the authenticated tail),
    waits its turn on the build queue flock (a `queue` milestone first when
    another build holds it), marks itself the holder, runs the build verb
    DIRECTLY from BUILD_DISPATCH (NEVER dispatch() — that would re-hit the build
    branch and fork-bomb), writes a terminal done/fail to the mounted view-log,
    and ALWAYS releases in the order terminal → op-log close → holder (only its
    own) → per-op lock → flock, so a reader that sees the op gone could already
    read its terminal. An unknown verb or an unwritable op-log releases only its own
    per-op lock — never the holder, which belongs to whichever build runs. The view-log fail reason is a
    COARSE allowlist-safe token, NEVER str(exception) — a build error can carry a
    host path, and _Progress flushes straight to the mounted file; the raw detail's
    only home is the full log (already streamed via the fd redirect). A RAW
    exception prints nothing on its own, so its arm print_exc()s to that full log
    FIRST — without it a crashed child leaves an EMPTY log and is undiagnosable
    from the browser tail AND the host."""
    if verb not in BUILD_DISPATCH:
        _release_build_op_lock(op_id)
        return
    try:
        # The daemon sends the args on stdin (_spawn_build_child).
        args = json.loads(sys.stdin.read() if args_json is None else args_json)
    except (ValueError, OSError):
        args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        op = make_oplog(op_id, verb, args)
    except (ValueError, OSError):
        _release_build_op_lock(op_id)
        return
    lock_f = None
    held = False
    try:
        # fd-level redirect: contextlib.redirect_stdout swaps only sys.stdout and
        # misses the subprocess's inherited OS fd 1/2, so use dup2 on the real fds,
        # then rebind Python's line-buffered wrappers so print()s also stream.
        os.dup2(op.full.fileno(), 1)
        os.dup2(op.full.fileno(), 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, closefd=False)
        paths.build_queue_lock().parent.mkdir(parents=True, exist_ok=True)
        lock_f = open(paths.build_queue_lock(), "a")      # close-on-exec: no build subprocess inherits it
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            op.progress.step("queue", "waiting for another build to finish")
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            # Its turn came: say so at once, so the "queued" label and the
            # box's waiting line clear before the build's own first step.
            op.progress.step("start", "starting")
        held = True
        _write_build_lock(os.getpid(), op_id, verb)
        BUILD_DISPATCH[verb](args, op.progress)
        op.progress.done()
    except rscore.ValidationError:
        op.progress.fail("invalid request")
    except SystemExit:
        op.progress.fail("build failed")          # die() already printed to the full log
    except (rscore.HarnessError, Exception):
        # A RAW exception prints nothing on its own — without this the full log is
        # EMPTY and the failure is undiagnosable from the browser tail AND the host.
        # Stdout/stderr are the fd-redirected HOST-ONLY full log here; print_exc
        # emits frames + source lines, never locals.
        traceback.print_exc()
        op.progress.fail("build failed")          # coarse token; detail is in the full log
    finally:
        op.close()
        if held:
            _clear_build_holder(op_id)
        _release_build_op_lock(op_id)
        if lock_f is not None:
            lock_f.close()                        # releases the flock


# ---------------------------------------------------------------------------
# Review lane (STAGE_DEV_GITEA S4)
#
# The PARALLEL sibling of the build lane: each PR review runs in its own
# detached child (`broker __run-review`) with NO shared lock — any number may be
# in flight (PI decision); the search service, which runs them, queues them per
# account. review_pr
# lives in its OWN table, absent from VERBS (the inline path structurally
# cannot run a multi-minute review on the accept thread) AND absent from
# BUILD_DISPATCH (that lane runs one build at a time — a review there would
# wait behind every build). Per-op review-lock files give build_alive its
# liveness signal.
# ---------------------------------------------------------------------------


def _verb_review_pr(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in REVIEW_WEBUI_FIELDS}
    req = rscore.ReviewRequest.from_kwargs(**safe)   # may raise ValidationError
    return rscore.review_pr(req, progress)


# The child-only review vocabulary — NOT in VERBS, NOT in BUILD_DISPATCH.
REVIEW_DISPATCH = {
    "review_pr": _verb_review_pr,
}


def _review_lock_path(op_id: str) -> Path:
    return paths.review_locks_dir() / f"{op_id}.json"


def _write_review_lock(op_id: str, pid: int, req: "rscore.ReviewRequest") -> None:
    paths.review_locks_dir().mkdir(parents=True, exist_ok=True)
    _review_lock_path(op_id).write_text(json.dumps({
        "pid": pid, "repo": req.repo,
        **({"commit": req.commit} if req.commit else {"pr": req.pr})}))


def _read_review_lock(op_id: str) -> dict:
    try:
        holder = json.loads(_review_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return holder if isinstance(holder, dict) else {}


def _release_review_lock(op_id: str) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _review_lock_path(op_id).unlink()


def _review_lock_alive(op_id: str) -> bool:
    """True iff this op's review lock names a RUNNING review child for this op
    (a dead, zombie or reused pid is a crashed child — reads as not-alive, the
    wedge-escape signal)."""
    pid = _read_review_lock(op_id).get("pid")
    return isinstance(pid, int) and _lane_child_alive(pid, _REVIEW_CHILD_ARG, op_id)


def _prune_dead_review_locks() -> None:
    _prune_dead_op_locks(paths.review_locks_dir(), _review_lock_alive)


def _spawn_review_child(op_id: str, args: dict) -> int:
    """Spawn the DETACHED review child (`broker __run-review`). Mirrors
    _spawn_build_child: start_new_session so a daemon restart doesn't kill an
    in-flight review; paths.broker_log_file is only the startup backstop — run_review
    re-points fd 1/2 at its host-only full log."""
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(research_py), "broker", _REVIEW_CHILD_ARG,
             op_id, json.dumps(args)],
            stdout=log, stderr=log, start_new_session=True,
            cwd=str(rscore.SCRIPT_DIR))
    finally:
        log.close()                               # the child holds its own dup'd fd
    return proc.pid


def run_review(op_id: str, args_json: str) -> None:
    """The DETACHED review child (invoked by `broker __run-review`). Mirrors
    run_build: owns the op-log, points fd 1/2 at the HOST-ONLY full log (review
    detail can carry host + gitea paths; the review-specific one-line reason
    lives in the LEDGER entry review_pr writes), calls the review verb DIRECTLY
    from REVIEW_DISPATCH (never dispatch() — re-entry), writes a terminal
    done/fail to the mounted view-log, and unlinks ITS OWN review lock in
    finally (never paths.build_lock). Terminal-first: done/fail lands before the lock
    release, so build_alive's alive:false always trails a written terminal on
    every in-process path. View-log fail reasons are COARSE tokens; the full log
    gets the detail — a RAW exception print_exc()s there (it prints nothing on
    its own, so without it a crashed child is undiagnosable), and the
    ValidationError arm prints str(e) there (_verb_review_pr runs from_kwargs
    INSIDE this try, so a malformed request lands here and would otherwise leave
    no reason anywhere)."""
    try:
        args = json.loads(args_json)
    except ValueError:
        args = {}
    try:
        op = make_oplog(op_id, "review_pr", args)
    except (ValueError, OSError):
        _release_review_lock(op_id)
        return
    try:
        os.dup2(op.full.fileno(), 1)
        os.dup2(op.full.fileno(), 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, closefd=False)
        REVIEW_DISPATCH["review_pr"](args, op.progress)
        op.progress.done()
    except rscore.ValidationError as e:
        print(f"validation: {e}")                 # full log — ReviewRequest is repo+pr, secret-free
        op.progress.fail("invalid request")
    except SystemExit:
        op.progress.fail("review failed")         # die() already printed to the full log
    except (rscore.HarnessError, Exception):
        traceback.print_exc()                     # a raw exception prints nothing on its own
        op.progress.fail("review failed")         # coarse token; detail is in the full log
    finally:
        op.close()
        _release_review_lock(op_id)


# ---------------------------------------------------------------------------
# Dev provision lane (STAGE_DEV_GITEA webui-first B; dev-project create added)
#
# The review lane's parallel sibling for the URL-driven dev surfaces: the box
# window's dev box (mirror+box-create) AND the New Project box's dev project
# (mirror+project-create), each one detached child (`broker __run-dev-box`).
# A GitHub migrate can block ~120s and must never sit on the serial accept
# thread, so both verbs live in their OWN table — absent from VERBS (the
# inline path structurally cannot reach them), absent from BUILD_DISPATCH
# (that lane runs one build at a time), absent from REVIEW_DISPATCH (that branch filters
# review fields). Per-op locks give build_alive its liveness signal, exactly
# like reviews. ONE deliberate deviation from the review-lane mirror: the
# child args carry the per-repo GitHub PAT, so they ride the child's STDIN —
# never argv, which is world-readable in /proc/<pid>/cmdline for the child's
# lifetime. (The lane predates the second verb; it keeps its dev-box
# mechanism names — table, locks, child subcommand — by deliberate choice.)
# ---------------------------------------------------------------------------


def _verb_dev_box_provision(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_BOX_WEBUI_FIELDS}
    req = rscore.DevBoxProvisionRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.dev_box_provision(req, progress)


def _verb_dev_project_provision(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_PROJECT_WEBUI_FIELDS}
    req = rscore.DevProjectProvisionRequest.from_kwargs(**safe)  # may raise ValidationError
    return rscore.dev_project_provision(req, progress)


# The upgrade's one browser field: the passphrase for the backup it takes
# first. The step-up proof is read by dispatch BEFORE this filter and never
# reaches the child.
DEV_GITEA_UPGRADE_WEBUI_FIELDS = frozenset({"passphrase"})


def _verb_dev_gitea_upgrade(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_GITEA_UPGRADE_WEBUI_FIELDS}
    req = rscore.DevGiteaUpgradeRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_gitea_upgrade(req, progress))


# Going back takes no browser field: the step-up proof is its only input, and
# dispatch reads (and drops) it before this filter.
DEV_GITEA_ROLLBACK_WEBUI_FIELDS: frozenset = frozenset()


def _verb_dev_gitea_rollback(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_GITEA_ROLLBACK_WEBUI_FIELDS}
    req = rscore.DevGiteaRollbackRequest.from_kwargs(**safe)
    return dataclasses.asdict(rscore.dev_gitea_rollback(req, progress))


# Building a repo's image: minutes of work (a throwaway builder container, a
# docker build, the push), so it runs detached. Several repos build at once; one
# repo's second build is refused at dispatch and again by the job's own lock.
DEV_IMAGE_BUILD_WEBUI_FIELDS = frozenset({"repo", "ref", "dockerfile"})


def _verb_dev_image_build(args: dict, progress=None) -> dict:
    safe = {k: v for k, v in args.items() if k in DEV_IMAGE_BUILD_WEBUI_FIELDS}
    req = rscore.DevImageBuildRequest.from_kwargs(**safe)  # may raise ValidationError
    return dataclasses.asdict(rscore.dev_image_build(req, progress))


# The lane's SINGLE source of truth: verb → (webui field allowlist, request
# class for the dispatch-side PRE-SPAWN shape validation, verb fn the child
# executes). DEV_BOX_DISPATCH is DERIVED below so the two key sets cannot
# drift — a verb added here is automatically dispatchable, and there is no
# hand-maintained second table to forget (a mismatch would KeyError in
# dispatch and escape as a truncated reply).
_DEV_LANE_VERBS = {
    "dev_box_provision": (
        DEV_BOX_WEBUI_FIELDS, rscore.DevBoxProvisionRequest,
        _verb_dev_box_provision),
    "dev_project_provision": (
        DEV_PROJECT_WEBUI_FIELDS, rscore.DevProjectProvisionRequest,
        _verb_dev_project_provision),
    # Upgrading the shared gitea: minutes of work (a backup, a copy, a
    # migration), so it runs detached; the passphrase travels on stdin.
    "dev_gitea_upgrade": (
        DEV_GITEA_UPGRADE_WEBUI_FIELDS, rscore.DevGiteaUpgradeRequest,
        _verb_dev_gitea_upgrade),
    # Going back from an upgrade: the old release's start (and possibly its
    # image pull) plus the projects' reconnect — detached for the same reason.
    "dev_gitea_rollback": (
        DEV_GITEA_ROLLBACK_WEBUI_FIELDS, rscore.DevGiteaRollbackRequest,
        _verb_dev_gitea_rollback),
    "dev_image_build": (
        DEV_IMAGE_BUILD_WEBUI_FIELDS, rscore.DevImageBuildRequest,
        _verb_dev_image_build),
}

# Lane verbs whose failure text is written for the operator and carries no host
# path by construction (their ValidationError and HarnessError.log_msg texts),
# so the view log shows it instead of the lane's coarse token. The upgrade's
# operator needs to know whether Gitea is back or down; "failed" says neither.
_DEV_LANE_OPERATOR_TEXT = frozenset({"dev_gitea_upgrade", "dev_gitea_rollback",
                                     "dev_image_build"})
# The coarse token a lane verb's unexpected failure shows; provisions keep theirs.
_DEV_LANE_FAIL_TOKEN = {"dev_gitea_upgrade": "upgrade failed",
                        "dev_gitea_rollback": "rollback failed",
                        "dev_image_build": "build failed"}
# Lane verbs that mark their own die() texts as written for the operator
# (rscore._build_die: a build's refusals — which tag, which file, what to do —
# which name no path on the machine). The view log shows a MARKED message
# instead of the coarse token; an unmarked one (a project create's docker
# error under a build) stays coarse, its detail in the host-only full log.
_DEV_LANE_DIE_TEXT = frozenset({"dev_image_build"})
# Lane verbs a Cancel may stop, and what their view log then ends with.
_DEV_LANE_CANCELLABLE = frozenset({"dev_image_build"})
_DEV_LANE_CANCELLED = "cancelled"

# The child-only vocabulary — NOT in VERBS / BUILD_DISPATCH / REVIEW_DISPATCH.
DEV_BOX_DISPATCH = {v: spec[2] for v, spec in _DEV_LANE_VERBS.items()}


def _dev_box_lock_path(op_id: str) -> Path:
    return paths.dev_box_locks_dir() / f"{op_id}.json"


def _write_dev_box_lock(op_id: str, pid: int, verb: str = "",
                        target: str = "", cancelled: bool = False) -> None:
    # The verb is recorded so the Gitea gate can see an upgrade from its spawn,
    # before its child reaches the gitea lock; the target (a build's repo) so
    # a reader can say what each job works on; `cancelled` is the Cancel
    # verb's record, which the job reads to say how it ended.
    paths.dev_box_locks_dir().mkdir(parents=True, exist_ok=True)
    record = {"pid": pid, "verb": verb}
    if target:
        record["target"] = target
    if cancelled:
        record["cancelled"] = True
    path = _dev_box_lock_path(op_id)
    tmp = path.with_suffix(".tmp")          # not *.json: readers never see it
    try:
        tmp.write_text(json.dumps(record))
        tmp.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()                    # the one file this call made
        raise


def _read_dev_box_lock(op_id: str) -> dict:
    try:
        holder = json.loads(_dev_box_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return holder if isinstance(holder, dict) else {}


def _live_dev_lane_ops() -> list[dict]:
    """Every dev-lane op whose child is alive: [{op_id, verb}], plus `target`
    (the repo) for an image build."""
    out = []
    try:
        names = sorted(paths.dev_box_locks_dir().glob("*.json"))
    except OSError:
        return out
    for path in names:
        op_id = path.stem
        if not _dev_box_lock_alive(op_id):
            continue
        holder = _read_dev_box_lock(op_id)
        op = {"op_id": op_id, "verb": holder.get("verb") or ""}
        if holder.get("target"):
            op["target"] = holder["target"]     # a build's repo
        out.append(op)
    return out


def _live_review_ops() -> list[str]:
    """The op_ids of every review whose child is alive."""
    try:
        names = sorted(paths.review_locks_dir().glob("*.json"))
    except OSError:
        return []
    return [p.stem for p in names if _review_lock_alive(p.stem)]


# The dev-lane verbs that move Gitea's data: from their spawn until their child
# releases the gitea lock, everything else that reaches Gitea waits.
_GITEA_MOVING_VERBS = frozenset({"dev_gitea_upgrade", "dev_gitea_rollback"})

# Actions that touch gitea and are refused while an upgrade, a go-back, a
# restore or a backup holds it: they would stop, start, write to or read from a
# gitea whose data is being moved or copied. Applied at every dispatch site that
# can reach them (inline, the dev, review, lifecycle, create and build lanes).
_GITEA_GATED_VERBS = frozenset({
    "create", "destroy", "box_add", "box_remove",
    "dev_repo_remove", "dev_purge_consumer", "dev_passwd",
    "dev_set_active_fork", "dev_sync", "dev_attach", "dev_detach",
    "services_backup", "services_restore", "dev_gitea_start",
    "dev_box_provision", "dev_project_provision", "dev_gitea_upgrade",
    "dev_gitea_rollback", "dev_gitea_discard_previous", "dev_gitea_remove_keys",
    "dev_image_build", "dev_image_discard",
    "review_pr",
    "start", "stop", "update", "agents_update",
})


def _gitea_held(verb: str = "") -> str | None:
    """Why gitea-touching work must wait, or None: an upgrade, a go-back, a
    restore or a backup holds gitea (its child holds the gitea lock, or it was
    spawned and its child has not reached the lock yet), or an
    interrupted upgrade or go-back left a state only Recover may settle —
    anything written to Gitea now would be thrown away. Enable is exempt from
    the second: it IS Recover."""
    if (any(op["verb"] in _GITEA_MOVING_VERBS for op in _live_dev_lane_ops())
            or any((_build_op(op["op_id"]) or {}).get("holds_gitea")
                   for op in _live_build_ops())):
        return rscore.GITEA_BUSY_MSG
    reason = rscore._gitea_held_reason()
    if reason and reason != rscore.GITEA_BUSY_MSG and verb in _PERSISTENT_HOLD_EXEMPT:
        return None
    return reason


# Verbs the PERSISTENT hold (an interrupted or damaged upgrade record, as
# opposed to a live upgrade or restore) lets through: Enable is how Recover
# runs, and project start/stop/update/create WRITE to gitea only through
# _resume_gitea, which refuses or skips on such a record by itself (their other
# contact is best-effort reads that fall back on error; a fetch create refuses
# on the record before it builds anything) — holding
# them would stop every project on the host over a dev-lane problem. The
# fork-archiving verbs (destroy, box_remove, detach) and every dev verb stay held.
_PERSISTENT_HOLD_EXEMPT = frozenset({"dev_gitea_start", "start", "stop", "update",
                                     "agents_update", "create"})


def _gitea_work_running() -> str | None:
    """Why an action that stops gitea must wait: a provision, a review, a
    project create, start or stop in flight would lose gitea under it."""
    if (_live_dev_lane_ops() or _live_review_ops() or _live_lifecycle_ops()
            or _live_create_import_ops()):
        return "other work that uses Gitea is running — try again when it finishes"
    return None


def _release_dev_box_lock(op_id: str) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _dev_box_lock_path(op_id).unlink()


def _dev_box_lock_alive(op_id: str) -> bool:
    """True iff this op's dev-box lock names a RUNNING dev-box child for this op
    (mirrors _review_lock_alive — a dead, zombie or reused pid reads as
    not-alive, the wedge-escape)."""
    try:
        holder = json.loads(_dev_box_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return False
    pid = holder.get("pid") if isinstance(holder, dict) else None
    return isinstance(pid, int) and _lane_child_alive(pid, _DEV_BOX_CHILD_ARG, op_id)


def _prune_dead_dev_box_locks() -> None:
    _prune_dead_op_locks(paths.dev_box_locks_dir(), _dev_box_lock_alive)


def _spawn_dev_box_child(op_id: str, verb: str, args: dict) -> int:
    """Spawn the DETACHED dev-lane child (`broker __run-dev-box <op_id>
    <verb>`). Mirrors _spawn_review_child EXCEPT the args JSON rides the
    child's STDIN, never argv: the args carry the per-repo GitHub PAT, and an
    argv value is world-readable in /proc/<pid>/cmdline for the child's
    lifetime. The VERB NAME does ride argv — it is fixed lane vocabulary, not
    a secret, and the child needs it before it can trust anything on stdin.
    The write+close is BrokenPipe-tolerant: a child dying at exec must not
    raise on the serial accept thread (an uncaught error would escape dispatch
    into socketserver and truncate the client reply) — the op then degrades
    through the never-alive per-op lock into the tail's wedge-escape."""
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(research_py), "broker", _DEV_BOX_CHILD_ARG,
             op_id, verb],
            stdin=subprocess.PIPE, stdout=log, stderr=log,
            start_new_session=True, cwd=str(rscore.SCRIPT_DIR))
    finally:
        log.close()                               # the child holds its own dup'd fd
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.write(json.dumps(args).encode())
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.close()
    return proc.pid


def run_dev_box(op_id: str, verb: str) -> None:
    """The DETACHED dev-lane child (invoked by `broker __run-dev-box <op_id>
    <verb>`). Mirrors run_review: owns the op-log, points fd 1/2 at the
    HOST-ONLY full log, calls the verb DIRECTLY from DEV_BOX_DISPATCH (never
    dispatch() — re-entry), writes a terminal done/fail to the mounted
    view-log, and unlinks ITS OWN dev-box lock in finally (never paths.build_lock).
    Terminal-first: done/fail lands before the lock release. The args JSON
    arrives on STDIN (never argv — it carries the PAT; see
    _spawn_dev_box_child); the verb rides argv (fixed lane vocabulary). An
    unknown verb releases the lock and returns BEFORE make_oplog — the parent
    only spawns known verbs, and a bogus one must write no op files
    (gate-before-sink). View-log fail reasons are COARSE tokens; the
    ValidationError arm additionally prints str(e) to the full log FIRST — a
    bad PAT or a private-without-PAT source surfaces as
    GiteaError→ValidationError, and without that print it would be
    undiagnosable from the browser AND the full log. Safe by construction:
    GiteaError carries method/path/status only, never a body or the PAT."""
    if verb not in DEV_BOX_DISPATCH:
        _release_dev_box_lock(op_id)
        return
    try:
        args = json.loads(sys.stdin.read())
    except (ValueError, OSError):
        args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        op = make_oplog(op_id, verb, args)
    except (ValueError, OSError):
        _release_dev_box_lock(op_id)
        return
    cancel_armed = [True]

    def cancel_signal(_signum, _frame) -> None:
        # Not once the build is storing its image or cleaning up: it ends
        # the way it was going to, and the log says that.
        if cancel_armed[0] and not rscore._BuildSignals.held:
            cancel_armed[0] = False
            raise KeyboardInterrupt

    try:
        os.dup2(op.full.fileno(), 1)
        os.dup2(op.full.fileno(), 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, closefd=False)
        if verb in _DEV_LANE_CANCELLABLE:
            # Cancel's signal ends the job as an interrupt whenever it lands
            # before the verb's own handling of it begins, and does nothing
            # once the verb has returned (a finished build is not "cancelled").
            signal.signal(signal.SIGTERM, cancel_signal)
        try:
            DEV_BOX_DISPATCH[verb](args, op.progress)
        finally:
            # However the verb ended: a signal from here on must not break
            # into the lines that write how it ended.
            cancel_armed[0] = False
        op.progress.done()
    except rscore.ValidationError as e:
        print(f"validation: {e}")                 # full log — status-only, PAT-free
        op.progress.fail(str(e) if verb in _DEV_LANE_OPERATOR_TEXT
                         else "invalid request")
    except SystemExit as e:
        # die() already printed to the full log
        token = _DEV_LANE_FAIL_TOKEN.get(verb, "provision failed")
        reason = (getattr(e, "die_message", None)
                  if verb in _DEV_LANE_DIE_TEXT and getattr(e, "operator_text", False)
                  else None)
        op.progress.fail(reason if isinstance(reason, str) and reason else token)
    except KeyboardInterrupt:
        # The job was told to stop (the Cancel verb's signal, or the machine
        # shutting down). Only Cancel's own record makes it "cancelled": what
        # the builder looks like says nothing about why the job ended.
        if verb in _DEV_LANE_CANCELLABLE and _read_dev_box_lock(op_id).get("cancelled"):
            op.progress.fail(_DEV_LANE_CANCELLED)
        else:
            op.progress.fail(_DEV_LANE_FAIL_TOKEN.get(verb, "provision failed"))
    except (rscore.HarnessError, Exception) as e:
        # A RAW exception prints nothing on its own — without this the full log
        # is EMPTY and the failure is undiagnosable (bit the first acceptance
        # run: a NameError died silently behind the coarse token). Stdout/stderr
        # are the fd-redirected HOST-ONLY full log here, the sanctioned home for
        # host detail; print_exc emits frames + source lines, never locals, so
        # the PAT (never in an exception message by the GiteaError/HarnessError
        # constructions) cannot ride it.
        traceback.print_exc()
        if isinstance(e, rscore.HarnessError) and verb in _DEV_LANE_OPERATOR_TEXT:
            op.progress.fail(e.log_msg)           # operator text, path-free by construction
        else:                                     # coarse token; detail is in the full log
            op.progress.fail(_DEV_LANE_FAIL_TOKEN.get(verb, "provision failed"))
    finally:
        op.close()
        _release_dev_box_lock(op_id)


# ---------------------------------------------------------------------------
# Lifecycle lane (project start / stop / update)
#
# An update gives the project a new container and re-runs what is in it — tens of
# seconds to minutes — and a start brings each running box back; inline on the
# serial accept thread they froze every other verb (Management, login, attach)
# for that long. So the three live in their OWN
# child-only table, absent from VERBS, reached only through dispatch's
# lifecycle branch: gate → validate → same-project refusal → spawn a DETACHED
# child (`broker __run-lifecycle`) → the parent writes the per-op lock → reply
# started:true at once. The child owns the op-log and waits its turn on the
# host-wide paths.lifecycle_lock flock (one lifecycle action at a time; the wait is
# the queue, announced by a `queue` milestone). Its view-log failure text is
# the SAME text the inline path wrote before (ValidationError text, the die()
# message, HarnessError.log_msg) — lifecycle messages are operator-facing, and
# the browser shows them as the reason.
# ---------------------------------------------------------------------------

# The child-only lifecycle vocabulary — NOT in VERBS. verb → (field allowlist
# the parent filters by, request class for the PRE-SPAWN shape validation,
# verb fn the child runs). One table so the three cannot drift.
_LIFECYCLE_VERBS = {
    "start": (START_STOP_WEBUI_FIELDS, rscore.StartStopRequest, _verb_start),
    "stop": (START_STOP_WEBUI_FIELDS, rscore.StartStopRequest, _verb_stop),
    "update": (UPDATE_WEBUI_FIELDS, rscore.UpdateRequest, _verb_update),
    # The Config box's Update: the project name only (StartStopRequest).
    "agents_update": (START_STOP_WEBUI_FIELDS, rscore.StartStopRequest, _verb_agents_update),
}
LIFECYCLE_DISPATCH = {v: spec[2] for v, spec in _LIFECYCLE_VERBS.items()}

# The argv marker a live lane child carries (`research.py broker
# __run-lifecycle <op_id> …`) — the liveness check reads it back from /proc.
_LIFECYCLE_CHILD_ARG = "__run-lifecycle"

_BUSY_MSG = "another project action is running — try again when it finishes"

# Whether this host exposes per-process command lines (Linux /proc). Without it
# a missing /proc/<pid> would read every lane child as dead.
_PROC_READABLE = Path("/proc/self/cmdline").exists()

# Inline verbs refused while their project has a lane op in flight (a
# start/stop/update, or a create/destroy on the create lane) → the arg naming
# the project.
_INLINE_PROJECT_KEY = {
    "box_add": "project", "box_remove": "project", "box_folders": "project",
    "box_settings": "project",
    "project_folders_set": "project",
    "port_add": "project", "port_remove": "project", "port_detect": "project",
    "box_web_address": "project",
    "mcp_wire": "project",
    "skill_set": "project",
    "track_reader": "project",
}
# Inline verbs that take the host-wide lifecycle flock (non-blocking). Empty
# since create and destroy moved to the create lane, which takes the flock in
# its own dispatch branch; kept for a future host-exclusive inline verb.
_INLINE_EXCLUSIVE = frozenset()


def _lifecycle_lock_path(op_id: str) -> Path:
    return paths.lifecycle_locks_dir() / f"{op_id}.json"


def _write_lifecycle_lock(op_id: str, pid: int, project: str, verb: str) -> None:
    paths.lifecycle_locks_dir().mkdir(parents=True, exist_ok=True)
    _lifecycle_lock_path(op_id).write_text(
        json.dumps({"pid": pid, "project": project, "verb": verb}))


def _release_lifecycle_lock(op_id: str) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _lifecycle_lock_path(op_id).unlink()


def _lane_child_alive(pid: int, child_arg: str, op_id: str) -> bool:
    """True iff `pid` is a RUNNING lane child for THIS op, on the lane whose
    argv marker is `child_arg` (build, review, dev-box and lifecycle children
    all carry `<marker> <op_id>` on their command line). A bare `kill(pid, 0)`
    is not enough here: the daemon never waits on its lane children, so a
    hard-killed one lingers as a zombie (which `kill` still reaches) until the
    daemon next spawns something, and after a reboot a leftover lock can name a
    pid the OS has handed to an unrelated process. Both read wrong through
    `kill`; the process's command line tells them apart — a zombie's is empty,
    a stranger's does not carry this lane's argv marker and op_id."""
    if not _PROC_READABLE:
        return _alive(pid)                    # no /proc on this host: best effort
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except FileNotFoundError:
        return False
    except OSError:
        return _alive(pid)
    argv = raw.split(b"\0")
    return (child_arg.encode() in argv) and (op_id.encode() in argv)


def _lifecycle_child_alive(pid: int, op_id: str) -> bool:
    return _lane_child_alive(pid, _LIFECYCLE_CHILD_ARG, op_id)


def _lifecycle_op(op_id: str) -> dict | None:
    """This op's lock record if it is in flight (its child is alive), else None.
    Tolerant: a vanished, unreadable or garbled file reads as not in flight."""
    try:
        rec = json.loads(_lifecycle_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None
    if not isinstance(rec, dict):
        return None
    pid = rec.get("pid")
    if not isinstance(pid, int) or not _lifecycle_child_alive(pid, op_id):
        return None
    return rec


def _lifecycle_holder_op() -> str | None:
    try:
        rec = json.loads(paths.lifecycle_holder_file().read_text())
    except (FileNotFoundError, ValueError, OSError):
        return None
    op = rec.get("op_id") if isinstance(rec, dict) else None
    return op if isinstance(op, str) else None


def _live_lifecycle_ops() -> list[dict]:
    """Every lane op in flight, oldest first: {op_id, project, verb, state}. A
    read — never creates the directory, never raises on a bad file."""
    try:
        found = list(paths.lifecycle_locks_dir().glob("*.json"))
    except (FileNotFoundError, OSError):
        return []
    stamped = []
    for path in found:
        try:
            stamped.append((path.stat().st_mtime, path))
        except OSError:                           # finished between glob and stat
            continue
    holder = _lifecycle_holder_op()
    out = []
    for _mtime, path in sorted(stamped):
        op_id = path.name[: -len(".json")]
        if not _OP_ID_RE.match(op_id):
            continue
        rec = _lifecycle_op(op_id)
        if rec is None:
            continue
        out.append({"op_id": op_id, "project": rec.get("project"),
                    "verb": rec.get("verb"),
                    "state": "running" if holder == op_id else "queued"})
    return out


def _project_in_flight(project) -> bool:
    """True iff `project` has a start/stop/update in flight on the lane."""
    if not isinstance(project, str):
        return False
    return any(op["project"] == project for op in _live_lifecycle_ops())


def _prune_dead_lifecycle_locks() -> None:
    _prune_dead_op_locks(paths.lifecycle_locks_dir(), lambda op_id: _lifecycle_op(op_id) is not None)


def _try_lifecycle_flock():
    """Take the host-wide lifecycle flock WITHOUT waiting (the create lane's
    parent and any _INLINE_EXCLUSIVE verb, which must never block the accept
    thread). Returns the open
    file holding the lock, or None when another action holds it. OSError
    propagates to the caller, which maps it to an error envelope."""
    paths.lifecycle_lock().parent.mkdir(parents=True, exist_ok=True)
    f = open(paths.lifecycle_lock(), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    except OSError:
        f.close()
        raise
    return f


def _spawn_lifecycle_child(op_id: str, verb: str, args: dict) -> int:
    """Spawn the DETACHED lifecycle child (`broker __run-lifecycle <op_id> <verb>
    <args_json>`). Mirrors _spawn_review_child: start_new_session so a daemon
    restart doesn't kill an in-flight start; paths.broker_log_file is only the startup
    backstop. The args ride argv — the filtered start/stop/update fields carry
    no secret (a name, component tokens, model choices, an agent set)."""
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(research_py), "broker", _LIFECYCLE_CHILD_ARG,
             op_id, verb, json.dumps(args)],
            stdout=log, stderr=log, start_new_session=True,
            cwd=str(rscore.SCRIPT_DIR))
    finally:
        log.close()                               # the child holds its own dup'd fd
    return proc.pid


def _write_lifecycle_holder(op_id: str) -> None:
    paths.lifecycle_holder_file().write_text(json.dumps({"op_id": op_id}))


def _clear_lifecycle_holder(op_id: str) -> None:
    # Only our own record: a crashed predecessor's stale holder was already
    # overwritten when we took the flock, and nothing else writes it while we
    # hold it.
    if _lifecycle_holder_op() == op_id:
        with contextlib.suppress(FileNotFoundError, OSError):
            paths.lifecycle_holder_file().unlink()


def run_lifecycle(op_id: str, verb: str, args_json: str) -> None:
    """The DETACHED lifecycle child (invoked by `broker __run-lifecycle`). Owns
    the op-log for one start/stop/update: points fd 1/2 at the HOST-ONLY full
    log, waits its turn on the host-wide flock (a `queue` milestone first when
    another action holds it), marks itself the holder, runs the verb DIRECTLY
    from LIFECYCLE_DISPATCH (never dispatch() — re-entry), and writes the
    terminal. Release order is terminal → holder → per-op lock → flock, so a
    reader that sees the op gone has already been able to read its terminal. An
    unknown verb or an unwritable op-log releases the per-op lock and returns
    before writing anything (gate-before-sink)."""
    if verb not in LIFECYCLE_DISPATCH:
        _release_lifecycle_lock(op_id)
        return
    try:
        args = json.loads(args_json)
    except ValueError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        op = make_oplog(op_id, verb, args)
    except (ValueError, OSError):
        _release_lifecycle_lock(op_id)
        return
    lock_f = None
    held = False
    buf = io.StringIO()                           # die() text → the terminal reason
    try:
        os.dup2(op.full.fileno(), 1)
        os.dup2(op.full.fileno(), 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, closefd=False)
        paths.lifecycle_lock().parent.mkdir(parents=True, exist_ok=True)
        lock_f = open(paths.lifecycle_lock(), "a")
        try:
            fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            op.progress.step("queue", "waiting for another project action to finish")
            fcntl.flock(lock_f, fcntl.LOCK_EX)
        held = True
        _write_lifecycle_holder(op_id)
        with contextlib.redirect_stderr(_Tee(buf, sys.stderr)):
            LIFECYCLE_DISPATCH[verb](args, op.progress)
        op.progress.done()
    except rscore.ValidationError as e:
        print(f"validation: {e}")                 # full log
        op.progress.fail(str(e))
    except rscore.HarnessError as e:
        # log_msg only (the step name) — never client_detail, which is the
        # client-envelope-only half of the split sink.
        print(e.log_msg)
        op.progress.fail(e.log_msg)
    except SystemExit as e:
        # die() recorded its message on the exit; the same reason the inline
        # dispatch path relays. The full log keeps every stderr line.
        op.progress.fail(_exit_reason(e, buf.getvalue()))
    except Exception:
        traceback.print_exc()                     # a raw exception prints nothing on its own
        op.progress.fail("operation failed")      # coarse token; detail is in the full log
    finally:
        op.close()
        if held:
            _clear_lifecycle_holder(op_id)
        _release_lifecycle_lock(op_id)
        if lock_f is not None:
            lock_f.close()                        # releases the flock


# ---------------------------------------------------------------------------
# Create lane (every relayed create and destroy; named create-import after the
# create that first used it)
#
# token → (destroy: step-up proof) → op_id → gitea gate → pre-spawn validation
# (from_kwargs over the filtered fields; no docker) → (destroy: refused while
# its project has a start/stop/update in flight) → busy refusal (a lifecycle
# op in flight, or the flock held) → the flock taken → spawn a DETACHED child
# holding the flock's descriptor → the parent writes the per-op lock → reply
# started:true. The child owns the op log and runs the create or destroy;
# everything docker-shaped (for a create with an import: the source checks,
# the dry run, the copy) is child-side, so its refusals end the op with their
# text. The args ride the child's STDIN: a create's fields can carry a GitHub
# PAT or SSH key. A destroy's child gets the project name only, never the
# step-up proof.
# ---------------------------------------------------------------------------

# The verbs this lane runs (the child's argv carries one of them).
_CREATE_LANE_VERBS = frozenset({"create", "destroy"})


def _create_import_lock_path(op_id: str) -> Path:
    return paths.create_import_locks_dir() / f"{op_id}.json"


def _write_create_import_lock(op_id: str, pid: int, project, verb: str) -> None:
    paths.create_import_locks_dir().mkdir(parents=True, exist_ok=True)
    _create_import_lock_path(op_id).write_text(
        json.dumps({"pid": pid, "project": project, "verb": verb}))


def _release_create_import_lock(op_id: str) -> None:
    with contextlib.suppress(FileNotFoundError, OSError):
        _create_import_lock_path(op_id).unlink()


def _create_import_lock_alive(op_id: str) -> bool:
    """True iff this op's lock names a RUNNING create-lane child for it."""
    try:
        holder = json.loads(_create_import_lock_path(op_id).read_text())
    except (FileNotFoundError, ValueError, OSError):
        return False
    pid = holder.get("pid") if isinstance(holder, dict) else None
    return isinstance(pid, int) and _lane_child_alive(pid, _CREATE_IMPORT_CHILD_ARG, op_id)


def _live_create_import_ops() -> list[str]:
    """The op_ids of every create or destroy whose child is alive."""
    try:
        names = sorted(paths.create_import_locks_dir().glob("*.json"))
    except OSError:
        return []
    return [p.stem for p in names if _create_import_lock_alive(p.stem)]


def _live_create_import_records() -> list[dict]:
    """Every live create or destroy, {op_id, project, verb}, from each live
    op's lock file. A record without a verb (written before destroys joined
    the lane) is a create. A read: tolerant of vanished or garbled files."""
    out = []
    for op_id in _live_create_import_ops():
        try:
            rec = json.loads(_create_import_lock_path(op_id).read_text())
        except (FileNotFoundError, ValueError, OSError):
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get("project"), str):
            continue
        verb = rec.get("verb", "create")
        if verb not in _CREATE_LANE_VERBS:
            continue
        out.append({"op_id": op_id, "project": rec["project"], "verb": verb})
    return out


def _creating_projects() -> dict:
    """project name → "create" | "destroy" for every project a live
    create-lane child is making or destroying."""
    return {rec["project"]: rec["verb"] for rec in _live_create_import_records()}


def _create_lane_busy_msg(project: str, verb: str) -> str:
    """The refusal for an action on a project the create lane holds."""
    if verb == "destroy":
        return f"{project} is being destroyed — try again when it finishes"
    return f"{project} is still being created — try again when it finishes"


def _prune_dead_create_import_locks() -> None:
    _prune_dead_op_locks(paths.create_import_locks_dir(), _create_import_lock_alive)


def _spawn_create_import_child(op_id: str, verb: str, args: dict, lock_fd: int) -> int:
    """Spawn the DETACHED create-lane child (`broker __run-create-import
    <op_id> <lock_fd> <verb>`): the args JSON on its STDIN (never argv), the
    lifecycle flock's descriptor inherited at the same number (pass_fds), so
    the child holds the lock the parent took. start_new_session so a daemon
    restart does not kill an in-flight create. BrokenPipe-tolerant like the
    dev lane's spawn."""
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    try:
        proc = subprocess.Popen(
            [sys.executable, str(research_py), "broker", _CREATE_IMPORT_CHILD_ARG,
             op_id, str(lock_fd), verb],
            stdin=subprocess.PIPE, stdout=log, stderr=log, pass_fds=(lock_fd,),
            start_new_session=True, cwd=str(rscore.SCRIPT_DIR))
    finally:
        log.close()                               # the child holds its own dup'd fd
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.write(json.dumps(args).encode())
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.close()
    return proc.pid


def run_create_import(op_id: str, lock_fd: int, verb: str) -> None:
    """The DETACHED create-lane child (invoked by `broker
    __run-create-import`). Owns the op log of one create or destroy: points
    fd 1/2 at the HOST-ONLY full log, checks that `lock_fd` holds the
    lifecycle flock (the parent's; flock on the same open file succeeds),
    runs rscore.create / rscore.destroy DIRECTLY (never dispatch() —
    re-entry), and writes the terminal: done, or fail with the operator text
    (a refusal's, die()'s, or a create's end-of-operation import error, after
    the project was made). Release order: terminal → per-op lock → flock (the
    descriptor closed last). An unknown verb or an unwritable op log releases
    both and returns before writing anything."""
    if verb not in _CREATE_LANE_VERBS:
        _release_create_import_lock(op_id)
        with contextlib.suppress(OSError):
            os.close(lock_fd)
        return
    try:
        args = json.loads(sys.stdin.read())
    except (ValueError, OSError):
        args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        op = make_oplog(op_id, verb, args)
    except (ValueError, OSError):
        _release_create_import_lock(op_id)
        with contextlib.suppress(OSError):
            os.close(lock_fd)
        return
    buf = io.StringIO()                           # die() text → the terminal reason
    try:
        os.dup2(op.full.fileno(), 1)
        os.dup2(op.full.fileno(), 2)
        sys.stdout = os.fdopen(1, "w", buffering=1, closefd=False)
        sys.stderr = os.fdopen(2, "w", buffering=1, closefd=False)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            op.progress.fail(_BUSY_MSG)
            return
        res = None
        with contextlib.redirect_stderr(_Tee(buf, sys.stderr)):
            if verb == "destroy":
                rscore.destroy(rscore.DestroyRequest.from_kwargs(name=args.get("name")),
                               progress=op.progress)
            else:
                req = rscore.CreateRequest.from_kwargs(**_create_kwargs(args))
                res = rscore.create(req, progress=op.progress)
        if res is not None and res.import_error:
            print(f"error: {res.import_error}")   # full log
            op.progress.fail(res.import_error)
        else:
            op.progress.done()
    except rscore.ValidationError as e:
        print(f"validation: {e}")                 # full log
        op.progress.fail(str(e))
    except rscore.HarnessError as e:
        # log_msg only (the step name) — never client_detail.
        print(e.log_msg)
        op.progress.fail(e.log_msg)
    except SystemExit as e:
        op.progress.fail(_exit_reason(e, buf.getvalue()))
    except Exception:
        traceback.print_exc()                     # a raw exception prints nothing on its own
        op.progress.fail("operation failed")      # coarse token; detail is in the full log
    finally:
        op.close()
        _release_create_import_lock(op_id)
        with contextlib.suppress(OSError):
            os.close(lock_fd)                     # releases the flock


def _err(kind: str, message: str) -> dict:
    return {"ok": False, "error": {"kind": kind, "message": message}}


def _exit_reason(exc: SystemExit, captured: str) -> str:
    """The failure reason for a verb that exited: die()'s own message when die()
    raised the exit, else the captured stderr after its first "error: " (a bare
    sys.exit after its own error line), else "operation failed".

    The message comes from the exception, not from re-parsing stderr: an
    operation can catch an earlier die() and carry on (printing warnings), and
    a final die() can itself carry tool stderr with "error: " lines in it
    (run_check), so no cut of the captured text finds the final message."""
    reason = getattr(exc, "die_message", None)
    if isinstance(reason, str) and reason.strip():
        return reason.strip()
    msg = captured.strip() or "operation failed"
    return msg.split("error: ", 1)[-1]


def _auth_login(args: dict, tokens) -> dict:
    """Verify the operator login proof and issue a session token. Never calls
    rscore / docker. `proof` carries the client-side login derivation
    (broker_auth.derive_login_proof) — the raw master password never transits;
    the browser derives it, and `broker passwd` stores scrypt(proof). An
    absent/wrong proof (or no secret set, which fails closed) → kind 'auth'."""
    proof = args.get("proof")
    if not isinstance(proof, str) or not broker_auth.verify_password(proof):
        return _err("auth", "invalid credentials")
    token, expires_at = tokens.issue(broker_auth.DEFAULT_PRINCIPAL)
    return {"ok": True, "result": {
        "token": token, "expires_at": expires_at,
        "principal": broker_auth.DEFAULT_PRINCIPAL}}


def dispatch(verb, args, token=None, tokens=None, *, op_id=None,
             verbs: dict | None = None, audit=None, oplog=None,
             spawn_build=None, spawn_review=None, spawn_dev_box=None,
             spawn_lifecycle=None, spawn_create_import=None) -> dict:
    """Resolve and run one verb, mapping every failure mode to a reply dict.
    Pure by default (no socket; no file I/O unless an `audit` or `oplog` sink is
    passed) so it is unit-testable on its own.

    `tokens` is the daemon's TokenStore (needed for `login` + gated verbs).
    `audit`, if given, is called audit(principal, verb, outcome) for auth +
    write events; left None in tests to keep dispatch side-effect-free.
    `oplog`, if given, is the op-log factory oplog(op_id, verb, args) → _OpLog;
    created AFTER the gates so a rejected caller writes no file (and never
    learns the step-up gate exists), and only for a write verb fired with an
    `op_id`. Left None in tests for the same side-effect-free reason as `audit`.
    `spawn_build(op_id, verb, args) → child pid` launches the detached build
    child for a BUILD_DISPATCH verb; the daemon injects `_spawn_build_child`,
    tests pass None (the branch then gates + validates but never spawns).
    `spawn_review(op_id, args) → child pid` is the review lane's analog
    (daemon injects `_spawn_review_child`; tests pass None likewise), and
    `spawn_dev_box(op_id, verb, args) → child pid` the dev lane's (daemon
    injects `_spawn_dev_box_child`; the lane carries both dev provision
    verbs, so the verb threads through to the child's argv).
    `spawn_lifecycle(op_id, verb, args) → child pid` the lifecycle lane's
    (daemon injects `_spawn_lifecycle_child`; tests pass None likewise).
    `spawn_create_import(op_id, verb, args, lock_fd) → child pid` the create
    lane's, for every create and destroy (daemon injects
    `_spawn_create_import_child`; tests pass None likewise, and the branch
    then gates, validates and takes and releases the flock, never spawning).
    """
    def _audited(principal, outcome, reply):
        if audit is not None:
            audit(principal, verb, outcome)
        return reply

    table = VERBS if verbs is None else verbs

    # Auth path — distinct from the lifecycle vocabulary, no docker capability.
    if verb in AUTH_VERBS:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        if verb == "login":
            reply = _auth_login(args, tokens)
            if reply.get("ok"):
                return _audited(reply["result"]["principal"], "ok", reply)
            return _audited(None, "auth_fail", reply)
        # logout: revoke the presented token. Idempotent — an absent/unknown
        # token is a no-op success; you can only revoke the token you hold.
        principal = tokens.principal_for(token) if tokens is not None else None
        if tokens is not None and isinstance(token, str):
            tokens.revoke(token)
        return _audited(principal, "logout",
                        {"ok": True, "result": {"logged_out": True}})

    # Build lane — the SOLE entry for a build verb (BUILD_DISPATCH is absent from
    # VERBS, so the inline-exec path below can never reach one). Placed before the
    # VERBS `table.get`: token-gate → op_id + pre-spawn arg validation →
    # same-target refusal → spawn a DETACHED child → its per-op lock → return
    # started:true at once. The child owns the op-log, waits its turn on the
    # build queue and releases its locks; nothing here runs the build on the
    # accept thread. Uses `verbs is None` so an alternate table passed by a test can't
    # accidentally re-route builds (the daemon always passes the real BUILD path).
    if verbs is None and verb in BUILD_DISPATCH:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))
        if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
            return _audited(principal, "bad_request",
                            _err("bad_request", "a valid op_id is required"))
        # An op_id names this op's lock and logs; reusing one that is still in
        # flight would overwrite them and hide the first build from every check.
        if _build_op(op_id) is not None:
            return _audited(principal, "bad_request",
                            _err("bad_request", "this op_id is already in use"))
        if verb in STEP_UP_VERBS:
            # The proof is read here, before the field filter below drops it,
            # so it never reaches the child.
            step_proof = args.get("proof")
            if not isinstance(step_proof, str) or not broker_auth.verify_password(step_proof):
                return _audited(principal, "step_up_fail",
                                _err("step_up_required",
                                     "this action requires re-entering your password"))
        if verb in _RESTORE_GATED_VERBS and _restoring():
            return _audited(principal, "busy", _err("busy", SERVICES_RESTORING))
        if verb == "services_backup_copy":
            args = {}
        if verb in ("services_backup", "services_restore"):
            args = {k: v for k, v in args.items() if k in SERVICES_BACKUP_WEBUI_FIELDS}
            try:
                (service_backup.ServiceBackupRequest if verb == "services_backup"
                 else service_backup.UploadedRestoreRequest).from_kwargs(**args)
            except rscore.ValidationError as e:
                return _audited(principal, "validation", _err("validation", str(e)))
            busy = _services_work_running(verb)
            if busy:
                return _audited(principal, "busy", _err("busy", busy))
        # Pre-spawn arg validation: a bad agent must NOT spawn a child — the client
        # already holds started:true and would never see a child-side failure.
        agent = None
        if verb in ("agent_pull", "agent_refresh"):
            agent = args.get("agent", rscore.DEFAULT_AGENT)
            if agent not in rscore.KNOWN_AGENTS:
                return _audited(principal, "validation",
                                _err("validation",
                                     f"unknown agent {agent!r} (known: "
                                     f"{', '.join(rscore.KNOWN_AGENTS)})"))
        # The app verbs take the key alone; an unknown key never spawns a child.
        if verb in ("app_pull", "app_refresh"):
            args = {k: v for k, v in args.items() if k in APP_REFRESH_WEBUI_FIELDS}
            key = args.get("key")
            if not (isinstance(key, str) and key in rscore.APP_PINS):
                return _audited(principal, "validation",
                                _err("validation", "unknown app version setting"))
        if verb in _MCP_RUN_BUILD_REQUESTS:
            fields, request_cls = _MCP_RUN_BUILD_REQUESTS[verb]
            args = {k: v for k, v in args.items() if k in fields}
            try:
                request_cls.from_kwargs(**args)
            except rscore.ValidationError as e:
                return _audited(principal, "validation", _err("validation", str(e)))
        # Builds of DIFFERENT targets queue (the child waits on the flock); a
        # second build of the same target, running or waiting, would only redo
        # the same work, so it is refused.
        target = _build_target(verb, args)
        if any(op["target"] == target for op in _live_build_ops()):
            return _audited(principal, "busy",
                            _err("busy", f"{_build_target_name(target)} is already "
                                         "being built or is waiting its turn"))
        if spawn_build is None:              # tests: gate + validate, never spawn
            return _audited(principal, "ok",
                            {"ok": True, "result": {"op_id": op_id, "started": True}})
        _prune_dead_build_locks()
        # strerror, never str(e): the latter carries a host path, and this
        # message reaches the browser verbatim.
        try:
            pid = spawn_build(op_id, verb, args)     # detached child
        except OSError as e:
            return _audited(principal, "failed",
                            _err("failed", f"could not start the build: {e.strerror or 'I/O error'}"))
        try:
            _write_build_op_lock(op_id, pid, verb, target, agent)   # PARENT, post-spawn
        except OSError as e:
            # A child with no lock file is invisible to every refusal and to the
            # browser — never leave one running behind a "failed" reply. It is a
            # session leader (start_new_session), so its group is its own.
            with contextlib.suppress(OSError):
                os.killpg(pid, signal.SIGKILL)
            return _audited(principal, "failed",
                            _err("failed", f"could not start the build: {e.strerror or 'I/O error'}"))
        return _audited(principal, "ok",
                        {"ok": True, "result": {"op_id": op_id, "started": True}})

    # Review lane (S4) — the SOLE entry for review_pr (REVIEW_DISPATCH is
    # absent from VERBS and BUILD_DISPATCH). Same gate order as the build
    # branch but NO lock check — reviews run in PARALLEL; the parent writes a
    # PER-OP review lock only AFTER a successful spawn, so a rejected caller
    # leaves no lock and no op-log (gate-before-sink).
    if verbs is None and verb in REVIEW_DISPATCH:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))
        if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
            return _audited(principal, "bad_request",
                            _err("bad_request", "a valid op_id is required"))
        held = _gitea_held(verb)
        if held:
            return _audited(principal, "busy", _err("busy", held))
        # Pre-spawn validation: a bad request must NOT spawn a child — the
        # client already holds started:true and would never see a child-side
        # failure. Shape via from_kwargs + the review's own sub-ms host file
        # gates (the chosen agent has its account and its download, and the
        # search service, which runs the review, is on: the host's record of
        # it, no docker call).
        safe = {k: v for k, v in args.items() if k in REVIEW_WEBUI_FIELDS}
        try:
            req = rscore.ReviewRequest.from_kwargs(**safe)
            rscore.reviewer_for_run()
        except rscore.ValidationError as e:
            return _audited(principal, "validation",
                            _err("validation", str(e)))
        if spawn_review is None:            # tests: gate + validate, never spawn
            return _audited(principal, "ok",
                            {"ok": True, "result": {"op_id": op_id, "started": True}})
        _prune_dead_review_locks()
        pid = spawn_review(op_id, safe)          # detached child, FILTERED args
        _write_review_lock(op_id, pid, req)      # PARENT writes, post-spawn only
        return _audited(principal, "ok",
                        {"ok": True, "result": {"op_id": op_id, "started": True}})

    # Dev provision lane (webui-first B) — the SOLE entry for the
    # _DEV_LANE_VERBS vocabulary (dev_box_provision + dev_project_provision;
    # DEV_BOX_DISPATCH is derived from the same map and absent from every
    # other table). Mirrors the review branch: token → op_id → per-verb
    # pre-spawn validation → spawn → the parent writes a PER-OP lock only
    # AFTER a successful spawn (gate-before-sink). NO lock check — provisions
    # run N-at-a-time; two provisions mirroring the same repo serialise inside
    # gitea.add_repo on its per-repo host lock. The spawn passes
    # the FILTERED args over the child's stdin (they carry the PAT — see
    # _spawn_dev_box_child); the verb rides the child's argv.
    if verbs is None and verb in DEV_BOX_DISPATCH:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))
        if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
            return _audited(principal, "bad_request",
                            _err("bad_request", "a valid op_id is required"))
        # Step-up for the lane verbs that need it (the upgrade). The proof is
        # read from the RAW args, before the field filter below drops it, so it
        # never reaches the child's stdin, the op log or the verb.
        if verb in STEP_UP_VERBS:
            step_proof = args.get("proof")
            if not isinstance(step_proof, str) or not broker_auth.verify_password(step_proof):
                return _audited(principal, "step_up_fail",
                                _err("step_up_required",
                                     "this action requires re-entering your password"))
        held = _gitea_held(verb)
        if held:
            return _audited(principal, "busy", _err("busy", held))
        # Pre-spawn validation: per-verb shape via from_kwargs + one cheap
        # file gate — a bad request must NOT spawn a child (the client already
        # holds started:true and would never see a child-side failure).
        # Everything docker-shaped stays child-side.
        fields, req_cls, _fn = _DEV_LANE_VERBS[verb]
        safe = {k: v for k, v in args.items() if k in fields}
        try:
            req_cls.from_kwargs(**safe)
        except rscore.ValidationError as e:
            return _audited(principal, "validation",
                            _err("validation", str(e)))
        if not gitea.bootstrap_present():
            return _audited(principal, "validation",
                            _err("validation",
                                 "Gitea isn't enabled — enable it under "
                                 "Services → Gitea first"))
        # A dev box lands in a running project's container; one that is being
        # started, stopped or recreated right now would lose it mid-way.
        if verb == "dev_image_build":
            # Refuse here what the job would refuse at once anyway, so the
            # browser hears it now instead of from a failed tail.
            repo = safe.get("repo")
            if not gitea.mirror_present(repo):
                return _audited(principal, "validation",
                                _err("validation",
                                     f"repo {repo!r} is not added yet — add it "
                                     "first (the dev workflow card and the dev "
                                     "box dialog take its GitHub URL)"))
            if _image_build_in_flight(repo):
                return _audited(principal, "busy",
                                _err("busy", rscore.BUILD_LOCK_HELD_MSG.format(
                                    repo=repo)))
        if verb == "dev_box_provision" and _project_in_flight(safe.get("project")):
            return _audited(principal, "busy",
                            _err("busy", f"{safe.get('project')} is starting, "
                                         "stopping or updating — try again "
                                         "when it finishes"))
        if verb in _GITEA_MOVING_VERBS:
            # Refuse here what the child would refuse anyway, so the browser
            # hears it at once instead of from a failed tail. The child asks
            # again under the gitea lock.
            refusal = (rscore.gitea_upgrade_refusal() if verb == "dev_gitea_upgrade"
                       else rscore.gitea_rollback_refusal())
            if refusal:
                return _audited(principal, "validation", _err("validation", refusal))
            running = _gitea_work_running()
            if running:
                return _audited(principal, "busy", _err("busy", running))
        if spawn_dev_box is None:           # tests: gate + validate, never spawn
            return _audited(principal, "ok",
                            {"ok": True, "result": {"op_id": op_id, "started": True}})
        _prune_dead_dev_box_locks()
        pid = spawn_dev_box(op_id, verb, safe)   # detached child, args via stdin
        if verb == "dev_image_build":            # PARENT writes, post-spawn only
            _write_dev_box_lock(op_id, pid, verb, target=safe.get("repo") or "")
        else:
            _write_dev_box_lock(op_id, pid, verb)
        return _audited(principal, "ok",
                        {"ok": True, "result": {"op_id": op_id, "started": True}})

    # Lifecycle lane — the SOLE entry for start/stop/update (absent from VERBS,
    # so the inline path below cannot run a recreate on the accept thread).
    # token → op_id → per-verb pre-spawn validation (filtered fields; pure
    # from_kwargs, no docker) → same-project refusal → spawn → the parent writes
    # the per-op lock AFTER a successful spawn (gate-before-sink). NO global
    # busy check here: a second project's action is accepted and QUEUES in its
    # child on the host-wide flock. The same project twice is refused — its
    # queued or running op already owns it. The parent writes the lock in this
    # serial section, so two requests cannot both pass the refusal.
    if verbs is None and verb in LIFECYCLE_DISPATCH:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))
        if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
            return _audited(principal, "bad_request",
                            _err("bad_request", "a valid op_id is required"))
        held = _gitea_held(verb)
        if held:
            return _audited(principal, "busy", _err("busy", held))
        # An op_id names this op's lock and logs; reusing one that is still in
        # flight would overwrite them and hide the first op from every check.
        if _lifecycle_op(op_id) is not None:
            return _audited(principal, "bad_request",
                            _err("bad_request", "this op_id is already in use"))
        fields, req_cls, _fn = _LIFECYCLE_VERBS[verb]
        safe = {k: v for k, v in args.items() if k in fields}
        try:
            req_cls.from_kwargs(**safe)
        except rscore.ValidationError as e:
            return _audited(principal, "validation",
                            _err("validation", str(e)))
        project = safe.get("name")
        if _project_in_flight(project):
            return _audited(principal, "busy",
                            _err("busy", f"{project} already has an action in "
                                         "progress — wait for it to finish"))
        # A project the create lane is making or destroying: an action queued
        # behind it on the flock would run on a half-made or vanished project.
        lane_verb = _creating_projects().get(project)
        if lane_verb is not None:
            return _audited(principal, "busy",
                            _err("busy", _create_lane_busy_msg(project, lane_verb)))
        if spawn_lifecycle is None:         # tests: gate + validate, never spawn
            return _audited(principal, "ok",
                            {"ok": True, "result": {"op_id": op_id, "started": True}})
        _prune_dead_lifecycle_locks()
        # strerror, never str(e): the latter carries a host path, and this
        # message reaches the browser verbatim.
        try:
            pid = spawn_lifecycle(op_id, verb, safe)   # detached child
        except OSError as e:
            return _audited(principal, "failed",
                            _err("failed", f"could not start the action: {e.strerror or 'I/O error'}"))
        try:
            _write_lifecycle_lock(op_id, pid, project, verb)  # PARENT, post-spawn
        except OSError as e:
            # A child with no lock file is invisible to every refusal and to
            # the browser — never leave one running behind a "failed" reply.
            # It is a session leader (start_new_session), so its group is its
            # own: this takes any docker call it already began with it.
            with contextlib.suppress(OSError):
                os.killpg(pid, signal.SIGKILL)
            return _audited(principal, "failed",
                            _err("failed", f"could not start the action: {e.strerror or 'I/O error'}"))
        return _audited(principal, "ok",
                        {"ok": True, "result": {"op_id": op_id, "started": True}})

    # Every create and every destroy — the create lane (above). create and
    # destroy are absent from VERBS, so the inline path below cannot run one.
    if verbs is None and verb in _CREATE_LANE_VERBS:
        if not isinstance(args, dict):
            return _err("bad_request", "args must be a JSON object")
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))
        # Step-up re-auth for destroy, AFTER the token gate (an unauthenticated
        # caller gets a plain 'unauthorized' and never learns the step-up
        # exists). The proof is read from the RAW args and never reaches the
        # child: a destroy's child gets the name only.
        if verb in STEP_UP_VERBS:
            step_proof = args.get("proof")
            if not isinstance(step_proof, str) or not broker_auth.verify_password(step_proof):
                return _audited(principal, "step_up_fail",
                                _err("step_up_required",
                                     "this action requires re-entering your password"))
        if not isinstance(op_id, str) or not _OP_ID_RE.match(op_id):
            return _audited(principal, "bad_request",
                            _err("bad_request", "a valid op_id is required"))
        held = _gitea_held(verb)
        if held:
            return _audited(principal, "busy", _err("busy", held))
        try:
            if verb == "destroy":
                rscore.DestroyRequest.from_kwargs(name=args.get("name"))
            else:
                rscore.CreateRequest.from_kwargs(**_create_kwargs(args))
        except rscore.ValidationError as e:
            return _audited(principal, "validation", _err("validation", str(e)))
        if verb == "destroy" and _project_in_flight(args.get("name")):
            return _audited(principal, "busy",
                            _err("busy", f"{args.get('name')} is starting, "
                                         "stopping or updating — try again when "
                                         "it finishes"))
        # One project action at a time: a lane op counts from its spawn, then
        # the flock itself.
        if _live_lifecycle_ops():
            return _audited(principal, "busy", _err("busy", _BUSY_MSG))
        try:
            lc_lock = _try_lifecycle_flock()
        except OSError as e:
            return _audited(principal, "failed",
                            _err("failed", f"cannot take the lifecycle lock: {e.strerror or 'I/O error'}"))
        if lc_lock is None:
            return _audited(principal, "busy", _err("busy", _BUSY_MSG))
        # A create's child gets the filtered fields and the RAW `mount` (it
        # runs the data-folder gate again itself); a destroy's the name only.
        if verb == "destroy":
            child_args = {"name": args.get("name")}
        else:
            child_args = {k: v for k, v in args.items() if k in CREATE_WEBUI_FIELDS}
            if args.get("mount") is not None:
                child_args["mount"] = args.get("mount")
        # The parent's descriptor closes on every path; the flock stays held
        # through the child's copy of it until the child ends.
        with lc_lock:
            if spawn_create_import is None:     # tests: gate + validate, never spawn
                return _audited(principal, "ok",
                                {"ok": True, "result": {"op_id": op_id, "started": True}})
            _prune_dead_create_import_locks()
            try:
                pid = spawn_create_import(op_id, verb, child_args, lc_lock.fileno())
            except OSError as e:
                return _audited(principal, "failed",
                                _err("failed", f"could not start the action: {e.strerror or 'I/O error'}"))
            try:
                _write_create_import_lock(op_id, pid, args.get("name"), verb)
            except OSError as e:
                # A child with no lock file is invisible to the browser's tail.
                with contextlib.suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)
                return _audited(principal, "failed",
                                _err("failed", f"could not start the action: {e.strerror or 'I/O error'}"))
        return _audited(principal, "ok",
                        {"ok": True, "result": {"op_id": op_id, "started": True}})

    fn = table.get(verb)
    if fn is None:
        return _err("unknown_verb",
                    f"unknown verb {verb!r}; allowed: {sorted(table)}")
    if not isinstance(args, dict):
        return _err("bad_request", "args must be a JSON object")

    # Deny-by-default: anything not explicitly open needs a valid token.
    principal = None
    if verb not in OPEN_VERBS:
        principal = tokens.principal_for(token) if tokens is not None else None
        if principal is None:
            return _audited(None, "unauthorized",
                            _err("unauthorized",
                                 "a valid session token is required; call login"))

    # Step-up re-auth for the data-destroying verbs. Checked AFTER the token
    # gate, so an unauthenticated caller gets a plain 'unauthorized' and never
    # learns the step-up exists. The fresh proof is verified here and never
    # reaches rscore's request fields (from_kwargs / the WEBUI_FIELDS
    # allow-lists read only their own keys).
    if verb in STEP_UP_VERBS:
        step_proof = args.get("proof")
        if not isinstance(step_proof, str) or not broker_auth.verify_password(step_proof):
            return _audited(principal, "step_up_fail",
                            _err("step_up_required",
                                 "this action requires re-entering your password"))

    # One project action at a time (the lifecycle lane's contract), without
    # ever blocking this thread: an _INLINE_EXCLUSIVE verb takes the host-wide
    # flock NON-blocking for its whole run and refuses when a lane op holds it
    # or waits for it; verbs that act inside ONE project's container refuse
    # while that project has a lane op in flight (a start/stop/update replacing
    # it, or a create/destroy making or removing it). Decided here — after the token + step-up gates, BEFORE the
    # op-log exists — so a refused caller writes no file (gate-before-sink).
    # `verbs is None` only: a test's stub table never touches the real lock.
    lc_lock = None
    if verbs is None:
        held = _gitea_held(verb) if verb in _GITEA_GATED_VERBS else None
        if held:
            return _audited(principal, "busy", _err("busy", held))
        if verb in _RESTORE_GATED_VERBS and _restoring():
            return _audited(principal, "busy", _err("busy", SERVICES_RESTORING))
        if verb in _PIN_WRITE_VERBS and any(
                op.get("verb") in _PIN_WRITING_BUILD_VERBS
                for op in _live_build_ops()):
            return _audited(principal, "busy",
                            _err("busy", "a software refresh is running or queued "
                                         "— try again when it finishes"))
        project_key = _INLINE_PROJECT_KEY.get(verb)
        if project_key is not None and _project_in_flight(args.get(project_key)):
            return _audited(principal, "busy",
                            _err("busy", f"{args.get(project_key)} is starting, "
                                         "stopping or updating — try again when "
                                         "it finishes"))
        # A project the create lane is making or destroying: the inline
        # create/destroy held this thread for its whole run, the lane does not,
        # so the project's own verbs wait for it.
        if project_key is not None and isinstance(args.get(project_key), str):
            lane_verb = _creating_projects().get(args.get(project_key))
            if lane_verb is not None:
                return _audited(principal, "busy",
                                _err("busy", _create_lane_busy_msg(
                                    args.get(project_key), lane_verb)))
        if verb in _INLINE_EXCLUSIVE:
            # A lane op counts from its spawn, not from the moment its child
            # reaches the flock — the gap is the child's interpreter startup.
            if _live_lifecycle_ops():
                return _audited(principal, "busy", _err("busy", _BUSY_MSG))
            try:
                lc_lock = _try_lifecycle_flock()
            except OSError as e:
                return _audited(principal, "failed",
                                _err("failed", f"cannot take the lifecycle lock: {e.strerror or 'I/O error'}"))
            if lc_lock is None:
                return _audited(principal, "busy", _err("busy", _BUSY_MSG))

    # Per-op progress log: write verbs only, and only when the caller supplied
    # an op_id (the webui does; the CLI/socket-direct callers don't). Created
    # HERE — after the token + step-up gates — so a rejected caller leaves no
    # file behind. A malformed op_id (it names a file) → bad_request, no file.
    op = None
    if (oplog is not None and op_id is not None
            and verb in PROGRESS_VERBS and verb not in OPEN_VERBS
            and verb not in AUTH_VERBS):
        try:
            op = oplog(op_id, verb, args)
        except (ValueError, OSError) as e:
            if lc_lock is not None:
                lc_lock.close()                   # releases the flock
            return _audited(principal, "bad_request",
                            _err("bad_request", f"invalid op_id: {e}"))
    progress = op.progress if op is not None else None

    # A verb that calls die() raises SystemExit after printing to stderr; the
    # die() message reaches the caller instead of the daemon log, and the
    # captured stderr is the fallback for a bare exit (`_exit_reason`). When an
    # op log is active, stdout+stderr also tee to the host-only full log —
    # stderr to BOTH buf (the fallback) and the full log, stdout to the full
    # log only. Serial request handling makes the global stream swap race-free.
    buf = io.StringIO()
    out_stream = _Tee(op.full) if op is not None else None
    err_stream = _Tee(buf, op.full) if op is not None else buf
    try:
        with contextlib.ExitStack() as stack:
            stack.enter_context(contextlib.redirect_stderr(err_stream))
            if out_stream is not None:
                stack.enter_context(contextlib.redirect_stdout(out_stream))
            result = fn(args, progress)
        reply, outcome = {"ok": True, "result": result}, "ok"
        if op is not None:
            op.progress.done()
    except rscore.ValidationError as e:
        reply, outcome = _err("validation", str(e)), "validation"
        if op is not None:
            op.progress.fail(str(e))
    except rscore.HarnessError as e:
        # Split-sink (WORKFLOW_TAXONOMY_S4 rule 4): the light-path clone/setup
        # failed. client_detail (token-scrubbed git/setup stderr) goes to the
        # CLIENT envelope ONLY; log_msg (step name only) goes to the DURABLE
        # full log + view log — NEVER through _Tee (the ExitStack has already
        # restored the streams here, so op.full.write is an un-redirected plain
        # write). The command argv (which carries the PAT) is never stringified.
        reply, outcome = _err("failed", e.client_detail or e.log_msg), "failed"
        if op is not None:
            op.full.write(e.log_msg + "\n")
            op.progress.fail(e.log_msg)
    except SystemExit as e:
        # die()'s own message (recorded on the exit), never an earlier caught
        # die() or a warning printed in between.
        msg = _exit_reason(e, buf.getvalue())
        reply, outcome = _err("failed", msg), "failed"
        if op is not None:
            op.progress.fail(msg)
    except Exception as e:
        # Backstop for an exception type the arms above do not map (a verb bug,
        # an un-netted OSError). Without it the exception escapes dispatch and
        # handle(): the client gets no reply at all, and the browser reads
        # "Broker unreachable." while the broker is up. Placed LAST so the typed
        # arms keep winning. The reply is the coarse token, never str(e): the
        # text can carry a host path or a relayed secret. The reply is set
        # FIRST and every side write is suppressed, so no logging failure can
        # cost the reply. The traceback goes to the daemon's own stderr (the
        # host-only broker log, where socketserver put it before); the
        # browser-tailable full log gets the exception type name only.
        reply, outcome = _err("failed", "operation failed"), "failed"
        with contextlib.suppress(Exception):
            traceback.print_exc()
        if op is not None:
            with contextlib.suppress(Exception):
                op.full.write(f"unexpected error: {type(e).__name__}\n")
            with contextlib.suppress(Exception):
                op.progress.fail("operation failed")
    finally:
        if op is not None:
            op.close()
        if lc_lock is not None:
            lc_lock.close()                       # releases the flock

    # Audit write verbs only (reads stay open + low-value/noisy).
    if verb in UNAUDITED_SUCCESS_VERBS and outcome == "ok":
        return reply
    if verb not in OPEN_VERBS:
        return _audited(principal, outcome, reply)
    return reply


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------


def _peer_is_self(conn: socket.socket) -> bool:
    """Verify the connecting process's uid == ours, via SO_PEERCRED. Defence in
    depth on top of the 0600 socket perms."""
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                              struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
    except AttributeError:
        return True                      # no SO_PEERCRED here → rely on perms
    except OSError:
        return False                     # supported but unverifiable → deny
    if uid == os.getuid():
        return True
    # Self-diagnosing: the wire reply stays generic ("forbidden"), but the log
    # names the mismatch so a host whose webui runs under a different uid (the
    # uid-equality contract) has a clear signal instead of a silent 503.
    print(f"peer reject: uid {uid} != owner {os.getuid()}", flush=True)
    return False


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        if not _peer_is_self(self.connection):
            self._send(_err("forbidden", "peer is not the owning user"))
            return
        hdr = self.rfile.read(_LEN_SIZE)
        if len(hdr) != _LEN_SIZE:
            return                        # client closed / sent nothing
        (length,) = _LEN.unpack(hdr)
        if length > MAX_REQUEST_BYTES:
            self._send(_err("bad_request",
                            f"request too large: {length} > {MAX_REQUEST_BYTES}"))
            return
        body = self.rfile.read(length)
        if len(body) != length:
            self._send(_err("bad_request", "truncated request body"))
            return
        try:
            msg = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            self._send(_err("bad_request", f"invalid JSON: {e}"))
            return
        if not isinstance(msg, dict):
            self._send(_err("bad_request", "request must be a JSON object"))
            return
        self._send(dispatch(msg.get("verb"), msg.get("args") or {},
                            msg.get("token"), self.server.tokens,
                            op_id=msg.get("op_id"),
                            audit=broker_auth.audit_event,
                            oplog=make_oplog,
                            spawn_build=_spawn_build_child,
                            spawn_review=_spawn_review_child,
                            spawn_dev_box=_spawn_dev_box_child,
                            spawn_lifecycle=_spawn_lifecycle_child,
                            spawn_create_import=_spawn_create_import_child))

    def _send(self, reply: dict) -> None:
        # A daemon serving code older than what is on disk says so on every
        # reply. The check is a diagnostic: nothing it does may cost a reply.
        stamp = getattr(self.server, "code_stamp", None)
        if stamp is not None:
            try:
                stale = bool(stamp.stale_files())
            except Exception as e:
                print(f"broker: code check failed: {e}", flush=True)
                stale = False
            if stale:
                reply = {**reply, "stale": True}
        data = json.dumps(reply).encode()
        self.wfile.write(_LEN.pack(len(data)) + data)


class _Server(socketserver.UnixStreamServer):
    def server_bind(self) -> None:
        # Clear a stale socket left by a crashed daemon, then bind with a umask
        # that makes the socket 0600 race-free (vs a post-bind chmod window).
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.server_address)
        old = os.umask(0o177)
        try:
            super().server_bind()
        finally:
            os.umask(old)


def serve() -> None:
    """Run the daemon loop in the foreground (what `start` spawns detached)."""
    # Every folder of RS's own records and keys is the operator's alone. Not the
    # data folder itself: the projects and the datasets are in it.
    for folder in (paths.node_dir(), paths.project_keys_dir(), paths.services_dir(),
                   paths.backups_dir(), paths.cache_root(), paths.run_dir()):
        folder.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            folder.chmod(0o700)
    # Pre-create the op-log dirs (the factory also does, lazily). View log lives
    # under run/ (webui-mounted RO); full log under logs/ (host-only).
    paths.broker_oplogs_dir().mkdir(parents=True, exist_ok=True)
    paths.broker_full_oplogs_dir().mkdir(parents=True, exist_ok=True)
    # Record what this daemon loaded BEFORE binding: `start()` reports the
    # broker started as soon as the socket exists, and a `status` right after
    # must find the record. A failed bind removes our own record again.
    stamp = _CodeStamp.capture()
    _write_code_stamp(stamp)
    try:
        server = _Server(str(paths.broker_socket_file()), _Handler)
    except BaseException:
        _drop_own_code_stamp()
        raise
    server.code_stamp = stamp
    # `start` writes it too, but `serve` can also be run directly.
    paths.broker_pid_file().write_text(str(os.getpid()))
    # In-daemon session-token store: issued on login, never persisted, flushed
    # by construction on restart. The handler reaches it via self.server.tokens.
    server.tokens = broker_auth.TokenStore()

    def _stop(_signum, _frame):
        # shutdown() must run off the serve_forever() thread to avoid deadlock.
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    print(f"broker listening on {paths.broker_socket_file()}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        with contextlib.suppress(FileNotFoundError):
            os.unlink(paths.broker_socket_file())
        # Its own records too: when it is a container's own process, `stop` ends
        # with the container, before it can remove them.
        _drop_own_code_stamp()
        if _read_pid() == os.getpid():
            paths.broker_pid_file().unlink(missing_ok=True)
        print("broker stopped", flush=True)


# ---------------------------------------------------------------------------
# Client (reusable: the test + the future webui relay)
# ---------------------------------------------------------------------------


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks = []
    got = 0
    while got < n:
        chunk = sock.recv(n - got)
        if not chunk:
            raise ConnectionError("broker closed the connection mid-frame")
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def client_call(verb: str, args: dict | None = None, *,
                token: str | None = None, op_id: str | None = None,
                socket_path=None, timeout: float = CLIENT_TIMEOUT_S) -> dict:
    """Send one framed request and return the parsed reply dict. `token` is
    attached only when given (read verbs omit it; write verbs need it). `op_id`,
    likewise optional + backward-compatible, keys the per-op progress log for a
    write verb."""
    path = str(socket_path or paths.broker_socket_file())
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(path)
        payload = {"verb": verb, "args": args or {}}
        if token is not None:
            payload["token"] = token
        if op_id is not None:
            payload["op_id"] = op_id
        req = json.dumps(payload).encode()
        s.sendall(_LEN.pack(len(req)) + req)
        hdr = _recv_exact(s, _LEN_SIZE)
        (length,) = _LEN.unpack(hdr)
        return json.loads(_recv_exact(s, length))


# ---------------------------------------------------------------------------
# Lifecycle (research broker {start,stop,status})
# ---------------------------------------------------------------------------


def _hash_file(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class _CodeStamp:
    """The `cli/` files a daemon loaded, by content hash, and whether the bytes
    under `root` still match. Content, not mtime: a touch or a checkout and
    back is not a change; an edit then a revert clears. A per-file stat key
    (mtime_ns, size, inode) caches the verdict, so a reply costs one stat per
    loaded file and a file is re-hashed only when that key moves."""

    def __init__(self, root, hashes: dict) -> None:
        self.root = Path(root)
        self.hashes = dict(hashes)
        self._cache: dict = {}      # rel -> (stat key, changed?) — one per file

    @classmethod
    def capture(cls, modules=None, root=None) -> "_CodeStamp":
        """Hash every loaded module whose file lies under `<root>/cli/`. A file
        that cannot be read now is left out (nothing to compare against)."""
        root = Path(root if root is not None else rscore.SCRIPT_DIR).resolve()
        cli = root / "cli"
        stamp = cls(root, {})
        for mod in list((sys.modules if modules is None else modules).values()):
            f = getattr(mod, "__file__", None)
            if not f or not str(f).endswith(".py"):
                continue
            try:
                path = Path(f).resolve()
                if not path.is_relative_to(cli):
                    continue
                rel = path.relative_to(root).as_posix()
                st = os.stat(path)
                stamp.hashes[rel] = _hash_file(path)
            except (OSError, ValueError, RuntimeError):
                continue
            stamp._cache[rel] = ((st.st_mtime_ns, st.st_size, st.st_ino), False)
        return stamp

    @classmethod
    def from_record(cls, record, root=None) -> "_CodeStamp":
        """Rebuild from a paths.broker_code_file record. `root` compares the SAME
        loaded hashes against another tree's files (default: the record's)."""
        if not isinstance(record, dict):
            raise ValueError("code record is not an object")
        files, rec_root = record.get("files"), record.get("root")
        if (not isinstance(files, dict) or not isinstance(rec_root, str)
                or not all(isinstance(k, str) and isinstance(v, str)
                           for k, v in files.items())):
            raise ValueError("code record is malformed")
        return cls(root if root is not None else rec_root, files)

    def to_record(self, pid: int) -> dict:
        return {"pid": pid, "root": str(self.root), "files": self.hashes}

    def stale_files(self) -> list:
        """Sorted repo-relative names whose bytes under `root` differ from what
        was loaded. Missing, unreadable, a directory now, gone between stat
        and read — any OSError — counts as changed. Never raises for a file."""
        out = []
        for rel, want in self.hashes.items():
            path = self.root / rel
            try:
                st = os.stat(path)
                key = (st.st_mtime_ns, st.st_size, st.st_ino)
                hit = self._cache.get(rel)
                if hit is not None and hit[0] == key:
                    changed = hit[1]
                else:
                    changed = _hash_file(path) != want
                    self._cache[rel] = (key, changed)
            except OSError:
                self._cache.pop(rel, None)
                changed = True
            if changed:
                out.append(rel)
        return sorted(out)


def _write_code_stamp(stamp: _CodeStamp) -> None:
    """Best-effort: a failed write is logged and the daemon carries on (the
    in-memory stamp still marks its replies). The tmp name is pid-unique and
    removed by name on failure."""
    tmp = paths.broker_code_file().with_name(f"{paths.broker_code_file().name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(stamp.to_record(os.getpid())))
        os.replace(tmp, paths.broker_code_file())
    except OSError as e:
        with contextlib.suppress(OSError):
            tmp.unlink()
        print(f"broker: could not record the loaded code in {paths.broker_code_file()}: {e}",
              flush=True)


def _drop_own_code_stamp() -> None:
    """Remove paths.broker_code_file only when it is THIS process's record (another
    daemon's survives). Never raises: it runs while an exception propagates."""
    try:
        rec = json.loads(paths.broker_code_file().read_text())
        pid = rec.get("pid") if isinstance(rec, dict) else None
        if type(pid) is int and pid == os.getpid():
            paths.broker_code_file().unlink()
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"broker: could not clear {paths.broker_code_file()}: {e}", flush=True)


_RESTART = "research broker stop && research broker start"


def _code_report(pid: int, caller_root=None) -> tuple:
    """Lines saying whether the daemon `pid` runs the code on disk, and whether
    that is an alarm. Compared against the tree the daemon was started from;
    when the caller is in another tree, that tree is compared too."""
    caller = Path(caller_root if caller_root is not None else rscore.SCRIPT_DIR).resolve()
    try:
        rec = json.loads(paths.broker_code_file().read_text())
        rec_pid = rec.get("pid") if isinstance(rec, dict) else None
        if type(rec_pid) is not int or rec_pid != pid:
            raise ValueError("record names another daemon")
        stamp = _CodeStamp.from_record(rec)
    except (OSError, ValueError):
        return ([ "  code: UNKNOWN — no record of the code this broker loaded "
                  "(it predates code tracking)",
                 f"    restart it to load the code on disk: {_RESTART}"], True)
    lines, alarm = [], False
    stale = stamp.stale_files()
    if stale:
        lines += [f"  code: STALE — changed since the broker started: {', '.join(stale)}",
                  f"    restart it to load the code on disk: {_RESTART}"]
        alarm = True
    else:
        lines.append("  code: current")
    if caller != stamp.root:
        lines.append(f"  started from: {stamp.root} (not this tree)")
        mine = _CodeStamp.from_record(rec, root=caller).stale_files()
        if mine:
            lines += [f"  this tree: DIFFERS from the code the broker loaded: {', '.join(mine)}",
                      f"    to run this tree's code, restart the broker from here: {_RESTART}"]
            alarm = True
        else:
            lines.append("  this tree: matches the code the broker loaded")
    return lines, alarm


def _read_pid():
    try:
        return int(paths.broker_pid_file().read_text().strip())
    except (FileNotFoundError, ValueError):
        return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _running() -> bool:
    pid = _read_pid()
    return pid is not None and _alive(pid)


def _clear_pidfile() -> None:
    with contextlib.suppress(FileNotFoundError):
        paths.broker_pid_file().unlink()
    with contextlib.suppress(FileNotFoundError):
        paths.broker_code_file().unlink()


def start() -> None:
    if _running():
        pid = _read_pid()
        print(f"broker already running (pid {pid}, socket {paths.broker_socket_file()})")
        lines, alarm = _code_report(pid)
        if alarm:
            print("\n".join(lines))
        return
    paths.broker_log_file().parent.mkdir(parents=True, exist_ok=True)
    research_py = rscore.SCRIPT_DIR / "research.py"
    log = open(paths.broker_log_file(), "a")
    proc = subprocess.Popen(
        [sys.executable, str(research_py), "broker", "serve"],
        stdout=log, stderr=log, start_new_session=True, cwd=str(rscore.SCRIPT_DIR))
    paths.broker_pid_file().write_text(str(proc.pid))
    for _ in range(BROKER_WAIT_S * 10):
        if paths.broker_socket_file().exists():
            print(f"broker started (pid {proc.pid}, socket {paths.broker_socket_file()})")
            return
        if proc.poll() is not None:
            _clear_pidfile()
            print(f"broker failed to start (exited {proc.returncode}); see {paths.broker_log_file()}")
            return
        time.sleep(0.1)
    print(f"broker started (pid {proc.pid}) but socket did not appear within "
          f"{BROKER_WAIT_S}s; see {paths.broker_log_file()}")


def stop() -> None:
    pid = _read_pid()
    if pid is None or not _alive(pid):
        _clear_pidfile()
        with contextlib.suppress(FileNotFoundError):
            os.unlink(paths.broker_socket_file())
        print("broker not running")
        return
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    for _ in range(BROKER_WAIT_S * 10):
        if not _alive(pid):
            break
        time.sleep(0.1)
    _clear_pidfile()
    with contextlib.suppress(FileNotFoundError):
        os.unlink(paths.broker_socket_file())
    print("broker stopped")


def status() -> None:
    pid = _read_pid()
    if pid is not None and _alive(pid):
        missing = "" if paths.broker_socket_file().exists() else "  (MISSING!)"
        print(f"broker running (pid {pid})")
        print(f"  socket: {paths.broker_socket_file()}{missing}")
        print("\n".join(_code_report(pid)[0]))
    else:
        print("broker not running")


def passwd() -> None:
    """Set/replace the single operator secret (interactive, double-entry).
    Unified login: this must be the SAME password as the webui vault's master
    password — the browser derives a login proof from it client-side and the
    raw password never transits; what we store is scrypt(proof). Hashing +
    derivation live in broker_auth; this is the thin terminal wrapper."""
    import getpass
    print("This password must match your webui vault (master) password —")
    print("one password unlocks the vault and signs in to Host and Services.")
    try:
        pw = getpass.getpass("New broker password: ")
        pw2 = getpass.getpass("Confirm: ")
    except (EOFError, KeyboardInterrupt):
        print("\naborted")
        return
    if len(pw) < broker_auth.MIN_PASSWORD_LENGTH:
        print(f"aborted: password must be at least "
              f"{broker_auth.MIN_PASSWORD_LENGTH} characters (the webui vault "
              f"enforces the same minimum)")
        return
    if pw != pw2:
        print("aborted: passwords do not match")
        return
    broker_auth.set_password(broker_auth.derive_login_proof(pw))
    print(f"broker password set ({paths.broker_passwd_file()})")
    # Tokens live only in the running daemon's memory and are not bound to the
    # password — rotating the secret does NOT drop sessions already issued.
    if _running():
        print("note: the broker is running — existing session tokens stay valid "
              "until they expire or the broker is restarted. To revoke live "
              "sessions now: research broker stop && research broker start")
