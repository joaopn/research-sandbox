"""Gitea client + dev-lane host state (STAGE_DEV_GITEA S1).

Stdlib-only satellite module (like ``cli/mcp_servers.py``): rscore
imports it, so it must NOT import rscore (that would be circular). It holds:

  - the bounded Gitea REST client (`GiteaClient`) + the `GiteaError` channel;
  - first-run account bootstrap (admin + operator) via `docker exec … gitea
    admin …` (the token is not re-readable after mint, so it's captured out);
  - the per-repo mirror→fork→token→grant sequence (idempotent/resumable — a
    bounded call can time out mid-migrate while gitea finishes, so a re-run must
    heal, ADS `sandboxcore.py:1225-1266`);
  - the host-side attachment record (`attachments.json`): which project works
    which repo (agent-class), driving the per-repo token staging and the
    dev-box repo association. (Wire-at-start is UNIVERSAL now — every project
    is connected once gitea exists, like the registry; the record is no longer
    what selects the wire set.)

Host state lives in ``services/gitea/`` of the data folder, never bind-mounted. Secrets (the GitHub PAT, the gitea agent
tokens) never enter a `GiteaError` message: API errors carry only
method/path/status, never request or response bodies.

The instance-export helpers at the bottom of this module widen that scope
deliberately and are the only exception: their refusals carry container stderr
tails and resolved host paths, because an export failure is a local fault the
operator has to diagnose and a status code names none of them. They still carry
no secret — the passphrase reaches the container on stdin and lives only in a
0600 file inside a trapped tempdir, so it cannot appear in either stream.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import http.client
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import paths
import places

# --- constants --------------------------------------------------------------

GITEA_CONTAINER = "rs-gitea"
GITEA_INNER_PORT = "3000"
GITEA_DATA_VOLUME = "rs-gitea-data"
DEFAULT_GITEA_VERSION = "28.2.0"
DEFAULT_GITEA_HOST_PORT = "3000"

# Host files, all in paths.gitea_dir (a consumer's token is its project's, in
# paths.project_gitea_dir):
# paths.gitea_mirrors_dir, the mirror stamps: one empty file per added mirror — the
# host-side "repo is added" floor (from_kwargs / attach / the box dev gate).
# paths.gitea_active_forks_file: the global per-repo ACTIVE fork map {repo: agent
# username}. Steers the Services-page reads, the reviewer's fork resolution, and
# the staged dev-gitea.json `user` rows. Absent entry = derived (single live fork,
# else the most recently created live fork).
# paths.gitea_fetch_prefs_file: per-repo rs-fetch VISIBILITY, the sibling of the
# active-fork map: a {repo: bool} preference read with a default of True, so a repo
# that has never been touched is visible and the file only ever records deliberate
# choices. Display state ONLY — it steers which repos the webui's rs-fetch LISTS
# render and nothing else. Deliberately NOT gitea's own `archived` flag: archiving a
# repo makes it read-only (a mirror would stop syncing), and `archived` already
# means "retired consumer identity" to the Remove gate, the purge gate and the
# active-fork resolver. A display preference must not change what the backend does.
# paths.gitea_reviews_dir: the review verdict ledger, HOST-ONLY state: never
# bind-mounted, never written into gitea or any container (verdicts are not
# agent-visible; the Services page, via the authenticated broker relay, is the only
# surface).
# paths.gitea_reviewer_choice_file: which account reviews, and on which model
# (absent = Claude Code's). Read, checked and written in rscore
# (read_reviewer_choice).

# Bounded so an unresponsive gitea can't wedge the broker's serial accept thread:
# must be < the webui's 30s BROKER_CALL_TIMEOUT_S (rscore._UPSTREAM_RESOLVE_MAX_TIME_S
# is the sibling precedent). At half this, a slow-but-alive API call false-fails;
# at 10x, a dead gitea holds the daemon ~2.5 min. This bounds the QUICK calls
# (metadata GETs, user/fork/grant); the one inherently-long call (migrate) has its
# own bound below.
API_TIMEOUT_S = 15
# `POST /repos/migrate` BLOCKS until gitea finishes the initial git clone + the
# GitHub metadata fetch (api.github.com), so it needs a bound matched to a clone,
# not to a metadata GET — bounding it at API_TIMEOUT_S made even a tiny repo
# fail-then-resume on every add. 120s covers a normal code repo comfortably. A
# repo that exceeds it is refused and its half-made copy deleted
# (GiteaClient.migrate_mirror): typically a much-forked one, since a mirror
# downloads every pull-request reference (measured: 65,352 of them, 1.93 GiB
# and 56 minutes for a tree of 16 objects). At
# 60s a medium repo on a slow link false-fails; at 1200s a wedged clone would hold
# the caller 20 min. This bound applies on the CLI path (research.py calls rscore
# directly) and inside the broker's DETACHED dev-box child — the only broker-side
# repo-add (there is no inline repo-add verb). A future standalone webui repo-add
# must also run detached, never inline (an inline relay would hold the serial
# daemon for the whole migrate).
MIGRATE_TIMEOUT_S = 120

ADMIN_USER = "sandbox-admin"
OPERATOR_USER = "operator"
AGENT_USER_PREFIX = "agent-"
# Email domain of every gitea account RS mints (`create_user`; the admin +
# operator bootstrap keep their own literal). A consumer account (`agent-…`)
# carries `<name>@rs.invalid`, and BOTH dev clone paths pin that same address
# as the agent's git `user.email` (rscore._run_dev_clone, and the dev block of
# agent/entrypoint.sandbox-box.sh — a bash MIRROR of this literal, since the
# entrypoint cannot import this module; pytest-pinned), so the fork's commits
# resolve to the gitea account that owns the fork (B36). `.invalid` is the
# RFC 2606 reserved TLD: never routable, never anyone else's.
EMAIL_DOMAIN = "rs.invalid"


def consumer_email(username: str) -> str:
    """The email of the gitea account `username` — ALSO the git `user.email`
    the dev clones pin as the agent's commit identity. One function for both,
    so the account and the commit identity cannot drift apart."""
    return f"{username}@{EMAIL_DOMAIN}"


# Mirror cron cadence. Gitea's default `mirror.MIN_INTERVAL` is 10m and it 500s
# a migrate that sets a shorter one — so 10m is the floor without weakening that
# guard. It's only a BACKSTOP anyway: `dev sync <repo>` (and the resume path)
# trigger an immediate pull when the human wants GitHub changes reflected now.
MIRROR_INTERVAL = "10m"
# The Services-page read bound (repo_status: up to FIVE metadata GETs per
# repo on the broker's serial thread — forks list (its first LIST_PAGE_SIZE
# rows; a mirror with more forks adds one STATUS_TIMEOUT_S-bounded read per
# further page OUTSIDE the budget below, paid only on a half-up gitea that
# answers page one and stalls a later page), mirror info, fork info,
# the FIRST page of pulls, the FIRST page of branches; an EMPTY or fork-less
# repo stops at three/two — plus the continuation pages of those two lists
# and then the upstream-sync decoration, which spend only what those five
# LEFT of REPO_STATUS_BUDGET_S below, so neither moves the per-repo worst). A
# local-bridge gitea answers these in ms and a DOWN one refuses instantly —
# the bound only matters for a HALF-UP gitea, where the quick-call
# API_TIMEOUT_S (15s) would blow the webui's 30s relay window at a single
# repo. At 1s a gitea mid-GC could false-fail a healthy read; at 15s one repo
# exhausts the relay window. A many-repo half-up worst can still exceed the
# window — accepted (the daemon keeps working; only that one relayed page
# read reports unreachable), and dev_status's per-repo degradation keeps a
# slow/sick repo from taking the other rows with it.
STATUS_TIMEOUT_S = 5
# One repo_status read's whole wall-time budget: the five-read worst the
# rationale above already accepts (5 x STATUS_TIMEOUT_S, inside the webui's 30s
# relay window), named rather than re-derived. The five reads keep their own
# per-call bound; the continuation pages of the PR and branch lists, and then
# the upstream-sync decoration, get only the REMAINDER of this budget, so a
# half-up gitea shortens a long list (the card says how many did not load) or
# drops the sentence instead of pushing one repo's read past the window.
# Approximate in the same way every
# STATUS_TIMEOUT_S bound is: urlopen's timeout bounds each blocking socket
# operation, not the call as a whole.
REPO_STATUS_BUDGET_S = 5 * STATUS_TIMEOUT_S
# Rows per page when repo_status reads the active fork's open PRs and branches.
# 50 is gitea's server-side list clamp default (api.MAX_RESPONSE_ITEMS —
# measured: limit=100 returns 50 rows): asking for more is silently clamped,
# asking for less only adds round trips inside REPO_STATUS_BUDGET_S. Nothing
# depends on it MATCHING the server's clamp: the paging loop is driven by
# X-Total-Count, so a gitea configured with a lower clamp still pages to the
# end (and without the header, a short page ends the list).
LIST_PAGE_SIZE = 50
# Bounded wait for gitea's async fork (202) to materialize. A small-repo fork is
# near-instant; 30×1s covers a busy gitea without hanging. At 5s a loaded gitea
# false-fails; at 300s a wedged fork would hold the caller 5 min.
FORK_WAIT_TRIES = 30

# Page size for the Services page's lazy per-row commit dropdowns (PR rows
# and branch rows alike — the dropdown pages, it does not clamp). The browser
# walks older history by asking for page 2, 3, … so this is a PAGE size, never
# a display ceiling. It MUST stay <= gitea's server-side list clamp
# (api.MAX_RESPONSE_ITEMS, default 50): a larger value is silently clamped
# server-side, which would make a full page look short and under-report the
# has-more flag below (which keys on len(rows) >= limit).
COMMITS_PAGE_SIZE = 5

# Rows per page of a project's commits on the review page (review_commits): one
# screenful or two to scan and tick. Every page re-reads the project's newest
# commits, so at half this size walking back costs twice the reads; at ten
# times it, comparing one page's contents would not fit the read's time budget.
REVIEW_COMMITS_PAGE_SIZE = 50

# Repo FEATURES (gitea "units") on the two dev-lane repo kinds. Gitea's built-in
# DefaultForkRepoUnits is code+pulls ONLY, so a fresh fork ships with NO issue
# tracker — but the fork IS the human<->agent channel: the agent files its
# plans and bug records there as issues, rs-board drives the two boards over
# them, and rs-sync mirrors them; without the issues unit the fork has no
# tracker to file into (the issue list route still answers, with PRs only). The MIRROR is a read-only
# upstream nobody watches, and gitea's DefaultMirrorRepoUnits DOES include
# issues — so issues are turned OFF there, leaving exactly ONE place to file.
# The mirror's WIKI is off for the same kind of reason: every consumer holds a
# read grant on the mirror, so its wiki would be one wiki readable by every
# agent on the repo. Each consumer's fork keeps its own wiki (FORK_FEATURES),
# which is not shared through the mirror. (The migrate's "wiki": False only
# skips importing GitHub's wiki; it leaves gitea's default mirror wiki unit on.)
# Unnamed units are PRESERVED by gitea's Edit (each is touched only when its
# option is non-nil), so a mirror keeps its code unit and its private flag.
FORK_FEATURES = {"has_issues": True, "has_pull_requests": True,
                 "has_wiki": True, "has_projects": True,
                 # Linear-history contract: merge-commit and squash styles are
                 # BANNED on consumer forks so every landed change exists as an
                 # individual commit the human can walk (rs-fetch --auto-commit
                 # refuses merge-bearing ranges). fast-forward-only is the
                 # default; plain rebase stays allowed as the catch-up fallback
                 # DELIBERATELY — a server-side rebase rewrites shas, but the
                 # fetch walk keys on patch-id equivalence (sha-independent),
                 # so banning only the merge-commit producers (merge, squash,
                 # rebase_explicit) is sufficient.
                 "allow_merge_commits": False,
                 "allow_squash_merge": False,
                 "allow_rebase_explicit": False,
                 "allow_rebase": True,
                 "allow_fast_forward_only_merge": True,
                 "default_merge_style": "fast-forward-only"}
MIRROR_FEATURES = {"has_issues": False, "has_wiki": False}
# A local project's repository (provision_local). A plain repository starts
# with every unit on, where a fork starts without these three: off by name.
LOCAL_FEATURES = {**FORK_FEATURES, "has_packages": False,
                  "has_actions": False, "has_releases": False}


class GiteaError(Exception):
    """Any gitea-side failure. Message carries only method/path/status — never a
    request/response body, so a token in a migrate payload can never leak here.
    One sanitised exception: the mirror-source refusals (_mirror_source_error)
    carry an 'owner/repo' slug derived from a mirror's recorded original_url,
    rendered only when it has the exact GitHub repository shape — never the
    raw value, so no userinfo or other host can appear.

    ``status`` is the HTTP status when one was actually received, else None. It
    exists so a caller can tell a DEFINITIVE 404 from "gitea is broken": _api
    otherwise collapses 404, 502, unreachable and timeout into one
    indistinguishable error, with the code surviving only inside the message
    string. Callers that refuse an operator request on a False MUST branch on
    it (see GiteaClient.branch_exists) — a swallow-everything bool there would
    report an outage as "that branch does not exist".

    NOTE: only _api sets it. The two inline urllib blocks (pull_diff /
    commit_diff) raise with status=None, which under the branch_exists rule
    means re-raise — the safe default.

    ``timed_out`` is True only when Gitea took the request and gave no answer
    within the call's bound (a refused or unreachable connection is not one):
    the work it asked for may still be running server-side. Also set only by
    _api."""

    def __init__(self, msg: str, status: int | None = None,
                 timed_out: bool = False) -> None:
        super().__init__(msg)
        self.status = status
        self.timed_out = timed_out


# --- paths / identity -------------------------------------------------------
#
# PER-CONSUMER identities: a consumer is a project's own dev agent
# ("<project>") or one dev box ("<project>.<box>"). Each consumer gets its OWN
# gitea user + fork + token — simultaneous consumers on one repo are legal
# (each works its own fork); retirement ARCHIVES the fork (history kept) and
# the user stays inert forever (deleting a gitea user PURGES its repos).

# Gitea's username length cap. The '.' consumer separator is legal in gitea's
# AlphaDashDot username charset but ILLEGAL in both the project- and box-name
# charsets — so '<project>.<box>' can never collide with a plain project's
# consumer string (project 'a_b' + box 'c' vs a project named 'a_b_c').
GITEA_USERNAME_MAX = 40


def consumer_for(project: str, box: str | None = None) -> str:
    """The consumer string. Inputs are already validated names (project regex /
    box regex choke points); the '.' join is the only added character."""
    return f"{project}.{box}" if box else project


def agent_username(consumer: str) -> str:
    """Gitea username for a consumer: 'agent-<consumer>', capped at gitea's
    limit. The cap applies to the FULL prefixed name; an over-long name keeps
    its head and appends '-XX' (2 hex chars of a stable hash of the full
    consumer string) so truncation-collided names stay distinct in practice."""
    name = f"{AGENT_USER_PREFIX}{consumer}"
    if len(name) <= GITEA_USERNAME_MAX:
        return name
    tail = hashlib.sha256(consumer.encode()).hexdigest()[:2]
    return f"{name[:GITEA_USERNAME_MAX - 3]}-{tail}"


def consumer_token_path(project: str, user: str) -> Path:
    """Host token file for a consumer's gitea user, among its project's keys
    (the file name IS the username, already prefix+capped by agent_username)."""
    return paths.project_gitea_key_file(project, user)


def mirror_stamp_path(repo: str) -> Path:
    return paths.gitea_mirrors_dir() / repo


def mirror_lock_path(repo: str) -> Path:
    """The per-repo ADD lock: one empty file per repo ever added, held (flock)
    for the whole of add_repo so two adds of the same repo on this host run one
    after the other. Lower-cased because gitea repo names are case-insensitive:
    `Hello-World` and `hello-world` are one gitea repo and must share one lock.
    The name is already validated (no separators, no dot names) by the request
    parser."""
    return paths.gitea_mirror_lock(repo.lower())


@contextlib.contextmanager
def _mirror_lock(repo: str):
    """Hold the per-repo add lock. Two provisions of one NEW repo used to race
    gitea's create-then-clone window: the second saw the first's in-flight
    record as an empty stub and deleted it, so both failed. flock, so the kernel
    releases a dead holder's lock — no stale state, and the file is never
    removed. The wait is INDEFINITE by design: the holder's own work is already
    bounded (MIGRATE_TIMEOUT_S for the migrate, API_TIMEOUT_S per other call),
    so a timeout constant here would only rename a wedged gitea. An OS failure
    is a GiteaError so callers report it on the channel they already handle."""
    path = mirror_lock_path(repo)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        raise GiteaError(f"the host lock for mirroring {repo} could not be "
                         f"opened ({e.strerror or 'I/O error'})") from None
    except ValueError as e:                 # e.g. an embedded NUL in the name
        raise GiteaError(f"the host lock for mirroring {repo} could not be "
                         f"opened ({e})") from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"waiting for another add of {repo} to finish",
                  file=sys.stderr, flush=True)
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def mirror_present(repo: str) -> bool:
    """The 'repo is added' floor — a pure host-file check (no gitea call), so
    from_kwargs and the box gate can run it pre-side-effect."""
    return mirror_stamp_path(repo).is_file()

# The mirror's live reads (mirror_state / mirror_has_branch) are NOT here: they
# call gitea, so they live with the other client-using helpers below add_repo.


def api_base(host_port: str) -> str:
    """The host-loopback API root. rscore publishes 127.0.0.1:<host_port>:3000."""
    return f"http://127.0.0.1:{host_port}/api/v1"


def _write_secret(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    # Create with 0600 from the start (never a wider window).
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(value)


# --- docker exec (bootstrap uses the gitea CLI, not the API) ----------------

def _docker_exec(argv: list[str]) -> subprocess.CompletedProcess:
    """`docker exec -u git rs-gitea <argv>`, capturing output. Bootstrap runs the
    gitea admin CLI (token mint is CLI-only — the API can't mint another user's
    token without that user's basic-auth)."""
    return subprocess.run(
        ["docker", "exec", "-u", "git", GITEA_CONTAINER, *argv],
        capture_output=True, text=True,
    )


def _gitea_admin(argv: list[str]) -> subprocess.CompletedProcess:
    return _docker_exec(["gitea", "admin", *argv])


# Where the Gitea image keeps bare repositories by default. Owner and repo
# folders are lower-case. An install that moved them fails closed: the
# question below cannot be asked and the build is refused.
REPO_ROOT_IN_CONTAINER = "/data/git/repositories"


# Bound for counting a repository's pull-request references when its first
# copy did not finish within MIGRATE_TIMEOUT_S. The count only names the cause
# in an error the add is already raising, so a miss costs the number, never
# the add. Measured: about 5 seconds for 65,352 references over a link of
# about one megabyte per second. At half this a link three times slower loses
# the number for such a repository (the generic sentence is said instead); at
# ten times a GitHub that does not answer would hold the already failed add
# five more minutes.
PULL_REF_COUNT_TIMEOUT_S = 30


def pull_ref_count(url: str, timeout: int = PULL_REF_COUNT_TIMEOUT_S) -> int | None:
    """How many pull-request references (`refs/pull/*`) GitHub lists for the
    PUBLIC repository at `url`, asked with one `git ls-remote` inside the Gitea
    container (where `source_refs` runs git too), or None when they cannot be
    counted. Never called for a private repository: its token would have to
    go on a command line."""
    try:
        r = subprocess.run(
            ["docker", "exec", "-u", "git", "-e", "GIT_TERMINAL_PROMPT=0",
             GITEA_CONTAINER, "git", "ls-remote", url, "refs/pull/*"],
            capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None
    count = 0
    for line in r.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if not (valid_sha(sha) and name.startswith("refs/pull/")):
            return None
        count += 1
    return count


def source_refs(repo: str, timeout: int = MIGRATE_TIMEOUT_S) -> dict[str, str]:
    """What GitHub has NOW for a mirror: {ref name: commit or tag-object id}
    for every branch and tag, with a peeled `<tag>^{}` entry beside each
    annotated tag. Asked by the mirror's own repository (which holds the
    address and, for a private repo, its access token) with `git ls-remote`,
    so nothing is fetched or changed. A mirror's last-sync time cannot answer
    this: it advances when a sync FAILS too (measured on Gitea 28.2.0).
    Raises GiteaError on any failure, never quoting git's output: the remote
    address in it can carry the access token."""
    path = f"{REPO_ROOT_IN_CONTAINER}/{ADMIN_USER.lower()}/{repo.lower()}.git"
    try:
        r = subprocess.run(
            ["docker", "exec", "-u", "git", "-e", "GIT_TERMINAL_PROMPT=0",
             GITEA_CONTAINER, "git", "-C", path, "ls-remote", "--heads",
             "--tags", "origin"],
            capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GiteaError(f"GitHub did not answer within {timeout} seconds") from None
    except OSError as e:
        raise GiteaError(f"could not ask GitHub ({type(e).__name__})") from None
    if r.returncode != 0:
        raise GiteaError("GitHub could not be asked for the repository's "
                         "branches and tags")
    refs: dict[str, str] = {}
    for line in r.stdout.splitlines():
        sha, _, name = line.partition("\t")
        if not (valid_sha(sha) and name.startswith("refs/")):
            raise GiteaError("GitHub's list of branches and tags was not readable")
        refs[name] = sha
    return refs


# --- the issue-reading token (rs-sync) --------------------------------------
#
# A second token of the read-only operator account, with issue read added: the
# operator token stays read:repository only. It is minted on demand when an
# rs-fetch surface is staged (rscore._ensure_issue_reader_token) and staged
# beside the operator token; rs-sync reads issues, comments and boards with
# it.

ISSUE_READER_SCOPES = "read:repository,read:issue"
# Bound for minting it through the Gitea admin CLI (a docker exec). The other
# CLI calls answer in about a second; a minute covers a cold, busy container
# while keeping a wedged Gitea from holding the mint lock, and with it a
# project start, indefinitely. At half that a slow first boot could fail the
# mint (a warning, retried at the next start); at ten times a wedged Gitea
# would stall a start for ten minutes.
ISSUE_TOKEN_MINT_TIMEOUT_S = 60


def probe_issue_read(host_port: str, token: str) -> int | None:
    """The HTTP status of one issue read with `token` (a route that needs no
    repository: 200 with issue read, 403 naming read:issue without it, 401 for
    a token Gitea does not know — measured on 28.2.0), or None when Gitea did
    not answer."""
    req = urllib.request.Request(f"{api_base(host_port)}/repos/issues/search?limit=1",
                                 headers={"Authorization": f"token {token}"})
    try:
        with urllib.request.urlopen(req, timeout=STATUS_TIMEOUT_S) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError):
        # ValueError: a token that cannot go into a header (a newline inside)
        # — no answer to report, never the value.
        return None


def mint_issue_reader_token() -> str:
    """Mint a new issue-reading token under a fresh unique name (a crash after
    a mint never blocks the next attempt). Every failure, a timeout and output
    that is not a token included, is a GiteaError."""
    name = ("rs-issue-reader-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            + "-" + os.urandom(4).hex())
    try:
        r = subprocess.run(
            ["docker", "exec", "-u", "git", GITEA_CONTAINER, "gitea", "admin", "user",
             "generate-access-token", "--username", OPERATOR_USER,
             "--scopes", ISSUE_READER_SCOPES, "--raw", "--token-name", name],
            capture_output=True, timeout=ISSUE_TOKEN_MINT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise GiteaError("minting the issue-reading token timed out")
    except OSError as e:
        raise GiteaError(f"could not run the Gitea admin command "
                         f"({e.strerror or type(e).__name__})")
    if r.returncode != 0:
        raise GiteaError("Gitea refused to mint the issue-reading token")
    try:
        out = r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise GiteaError("the minted issue-reading token is not text")
    lines = out.strip().splitlines()
    tok = lines[-1].strip() if lines else ""
    if not re.fullmatch(r"[0-9a-f]{40}", tok):
        raise GiteaError("the minted issue-reading token has an unexpected shape")
    return tok


def write_secret_atomic(path: Path, value: str) -> None:
    """Write a secret 0600 through a fresh temporary file and a rename, so an
    interrupted write never leaves a cut-short file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.urandom(6).hex()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fh = os.fdopen(fd, "w")
        except BaseException:
            os.close(fd)
            raise
        with fh:
            fh.write(value)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    # Best effort: the rename reaches the disk with its folder. The new file is
    # already in place, so a folder that cannot be synced (EINVAL on some
    # filesystems) must not turn a written secret into a reported failure.
    with contextlib.suppress(OSError):
        dfd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


# --- the image-reading token (rs-publish) -----------------------------------
#
# A third token of the read-only operator account, scope read:package only:
# rs-publish reads the built images on the shelf with it. The operator reaches
# the shelf through its membership of the image organisation's read-only team
# (made by ensure_images_org at a build). Minted and staged like the
# issue-reading token, by sibling functions (the issue token's are pinned line
# by line by archived tests); minting reuses ISSUE_TOKEN_MINT_TIMEOUT_S, whose
# reasoning (a docker exec of the admin CLI) is the same.

IMAGE_READER_SCOPES = "read:package"


def probe_package_read(host_port: str, token: str) -> int | None:
    """The HTTP status of one package listing with `token`: 200 with package
    read, 403 naming read:package without it, 401 for a token Gitea does not
    know (measured on 28.2.0); None when Gitea did not answer."""
    req = urllib.request.Request(
        f"{api_base(host_port)}/packages/{OPERATOR_USER}?limit=1",
        headers={"Authorization": f"token {token}"})
    try:
        with urllib.request.urlopen(req, timeout=STATUS_TIMEOUT_S) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (ValueError, urllib.error.URLError, OSError, http.client.HTTPException):
        # ValueError: a token that cannot go into a header — never the value.
        return None


def mint_image_reader_token() -> str:
    """Mint a new image-reading token under a fresh unique name. Every
    failure, a timeout and output that is not a token included, is a
    GiteaError."""
    name = ("rs-image-reader-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            + "-" + os.urandom(4).hex())
    try:
        r = subprocess.run(
            ["docker", "exec", "-u", "git", GITEA_CONTAINER, "gitea", "admin", "user",
             "generate-access-token", "--username", OPERATOR_USER,
             "--scopes", IMAGE_READER_SCOPES, "--raw", "--token-name", name],
            capture_output=True, timeout=ISSUE_TOKEN_MINT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise GiteaError("minting the image-reading token timed out")
    except OSError as e:
        raise GiteaError(f"could not run the Gitea admin command "
                         f"({e.strerror or type(e).__name__})")
    if r.returncode != 0:
        raise GiteaError("Gitea refused to mint the image-reading token")
    try:
        out = r.stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise GiteaError("the minted image-reading token is not text")
    lines = out.strip().splitlines()
    tok = lines[-1].strip() if lines else ""
    if not re.fullmatch(r"[0-9a-f]{40}", tok):
        raise GiteaError("the minted image-reading token has an unexpected shape")
    return tok


# --- encrypted instance export (STAGE_BOARD_BACKUP) -------------------------
#
# An agent OWNS its fork, and in gitea ownership implies destruction: a consumer
# token can delete an issue, a comment, or the whole fork with every PR and
# discussion in it, and gitea has no trash. The board — issues, PRs and their
# discussion — is the human<->agent channel and exists nowhere else and in no git
# object. This is the artifact that makes that survivable.
#
# The whole pipeline runs INSIDE the gitea container, which must be running for
# `gitea dump` anyway, using the `gpg` that image already ships. Three reasons it
# cannot run host-side: rscore is stdlib-only by contract (no cipher in the
# stdlib), `research.py` must work with any operator python (no `cryptography`),
# and shelling to a host `openssl` adds a dependency RS does not have.
#
# The scripts below are MODULE-LEVEL CONSTANTS with nothing interpolated into
# them. The passphrase arrives on stdin and is written to a 0600 file inside a
# per-run tempdir; it never enters argv, so it can never surface in `ps`, in a
# docker inspect, or in a stderr echo. That is also why nothing here scrubs
# stderr the way `rscore.dev_passwd` does — that verb scrubs because ITS secret
# rides argv into `docker exec`; this one's does not.
#
# Five mechanical facts, each measured, each fatal if dropped:
#   - `gitea dump` REFUSES to run as root, so the exec is `-u git`.
#   - the dump takes `--tempdir`; pointed at a per-run `mktemp -d` under a trap,
#     residue becomes impossible rather than swept. With the default tempdir it
#     leaves a plaintext `gitea-db.sql` carrying access_token rows behind.
#   - GNUPGHOME must be pinned INTO that tempdir. `docker exec -u git` yields
#     HOME=/data/git, which is inside the named volume, and gpg starts an agent
#     and creates $HOME/.gnupg — an unpinned run writes gpg state into persistent
#     storage, outside the trap's reach and surviving the container.
#   - `set -o pipefail` is LOAD-BEARING, not hygiene. Measured on the pinned
#     image's busybox sh: `(echo partial; exit 3) | cat` exits 3 with pipefail
#     and 0 WITHOUT it. Without pipefail a `gitea dump` that dies mid-stream is
#     encrypted as a truncated archive and the export reports success — a silent
#     corrupt backup, which is the worst outcome this module can produce.
#   - the trap stops gpg's agent BEFORE removing the tempdir. `gpg --symmetric`
#     auto-starts a gpg-agent whose sockets live in GNUPGHOME; when the script
#     ends the agent unlinks its own sockets while busybox `rm -rf` is walking
#     that directory, `rm` fails on the vanished entry, and under `set -e` that
#     fails the whole backup (measured on the pinned image: 8 runs in 200; with
#     `gpgconf --kill gpg-agent` first, 0 in 200). The kill names GNUPGHOME inline
#     because the trap is armed before the export: a failure in between must not
#     point gpgconf at $HOME/.gnupg inside the persistent volume. It is
#     best-effort (`|| :`) so a missing gpgconf or an absent agent never becomes a
#     failure of its own, and the script's real exit status is left untouched.
_DUMP_SCRIPT = r"""
set -eu
set -o pipefail
T=$(mktemp -d)
trap 'GNUPGHOME="$T/gnupg" gpgconf --kill gpg-agent 2>/dev/null || :; rm -rf "$T"' EXIT INT TERM
export GNUPGHOME="$T/gnupg"
mkdir -p "$GNUPGHOME"
chmod 700 "$GNUPGHOME"
umask 077
cat > "$T/pp"
chmod 600 "$T/pp"
gitea dump --skip-package-data --tempdir "$T" --file -   | gpg --batch --symmetric --cipher-algo AES256         --pinentry-mode loopback --passphrase-file "$T/pp"
"""

# Verification decrypts into a tmpfs rather than to /dev/null: a zip's central
# directory sits at the END of the stream, so members cannot be enumerated from a
# discarded pipe. The tmpfs keeps that plaintext — the credential-bearing blob the
# encryption exists for — in memory and disposes of it with the container.
#
# THE EXIT STATUS IS THE ONLY TRUSTWORTHY SIGNAL. Measured: a tampered ciphertext
# with the CORRECT passphrase produced ~951 KB of plausible, structurally valid
# plaintext on stdout before gpg reported `manipulated` and exited non-zero — it
# writes as it decrypts and checks the modification-detection code only at the
# end. So a caller that gates on "bytes arrived" or "the output parses" accepts a
# tampered archive. Gate on the exit code, then inspect.
_VERIFY_SCRIPT = r"""
set -eu
set -o pipefail
export GNUPGHOME=/x/gnupg
mkdir -p "$GNUPGHOME"
chmod 700 "$GNUPGHOME"
umask 077
cat > /x/pp
chmod 600 /x/pp
gpg --batch --decrypt --pinentry-mode loopback     --passphrase-file /x/pp --output /x/plain.zip /in.gpg
unzip -l /x/plain.zip
"""


def _docker_exec_stdin(argv: list[str], *, container: str, stdin_bytes: bytes,
                       stdout_to, timeout: int) -> subprocess.CompletedProcess:
    """`docker exec -i -u git <container> <argv>` with bytes on stdin and BINARY
    stdout streamed to an open file handle.

    Deliberately NOT a widening of `_docker_exec`: that helper has exactly one
    caller (`_gitea_admin`, which serves the three `gitea admin` bootstrap calls)
    and they all want text capture and a closed stdin. Adding `-i` there would
    change stdin semantics for every token mint and account create.
    """
    return subprocess.run(
        ["docker", "exec", "-i", "-u", "git", container, *argv],
        input=stdin_bytes, stdout=stdout_to, stderr=subprocess.PIPE,
        timeout=timeout,
    )


def _mount_source(path: str) -> str:
    """Resolve an operator-supplied path for a `-v <src>:<dst>` spec.

    Two hazards, both silent. A relative path is refused by docker with an
    unhelpful error, and a path containing ':' RE-PARSES the spec into different
    fields entirely — so a file named `a:b` would mount something else, or
    nothing, with no diagnostic. `_prepare_mounts` (rscore) resolves for the
    same reason; the ':' refusal is explicit here because this path comes from an
    `--out`/positional argument rather than a validated config field.
    """
    resolved = Path(path).expanduser().resolve()
    if ":" in str(resolved):
        raise GiteaError(
            "the backup file's path contains ':', which docker reads as a field "
            "separator in a mount; move or rename the file and retry")
    # Existence is checked HERE, before the path reaches a `-v` spec, because a
    # bind-mount source that does not exist is not an error to docker: it CREATES
    # A DIRECTORY at that path on the host and mounts that. So verifying a
    # missing file would silently litter the operator's filesystem with a
    # directory named after their backup, and then fail with a gpg error that
    # names neither cause.
    if not resolved.is_file():
        raise GiteaError(f"no backup file at {resolved}")
    return str(resolved)


def _dest_for_write(out_path: Path) -> Path:
    """Validate an operator-supplied destination BEFORE a long export runs.

    The input path is guarded meticulously (`_mount_source`); the output path had
    no equivalent, and three realistic values failed late and badly:
    `--out .` and `--out /` raise ValueError out of `with_name` (an empty name),
    and `--out <an existing directory>` passes every check, runs the whole
    dump-and-verify, and then dies in `replace()` — leaving the complete
    credential-bearing archive orphaned as `<directory>.part` under a name
    nothing will ever clean up. All three are now refusals, before any work.
    """
    if not out_path.name or out_path.name in (".", ".."):
        raise GiteaError(f"{out_path} is not a file name to write the export to")
    if out_path.is_dir():
        raise GiteaError(
            f"{out_path} is a directory; name the file to write, not a folder")
    # Require the parent to EXIST rather than creating it: silently materialising
    # a directory tree from a typo is the same hazard `_mount_source` refuses on
    # the input side, and here it would be created seconds before a multi-minute
    # export writes into it.
    if not out_path.parent.is_dir():
        raise GiteaError(f"no such directory: {out_path.parent}")
    return out_path


def dump_instance(*, container: str, passphrase: str, out_path: Path,
                  image: str, timeout: int) -> tuple[int, dict]:
    """Write a VERIFIED encrypted `gitea dump` of the whole instance to
    ``out_path``. Returns ``(size_bytes, verify_info)``.

    The artifact reaches ``out_path`` only after it has been decrypted end to end
    in a throwaway container and its integrity confirmed. Until then it lives
    under a `.part` sibling, so a failed, killed or UNVERIFIABLE export never
    leaves a file under a name a restore would accept — which also means the one
    resident artifact a browser surface advertises is always one that opened.

    ONE timeout covers the whole operation, split by elapsed time rather than by
    an invented per-phase share: the dump gets what is left of the budget and the
    verification gets what the dump did not spend. Two independent `timeout`
    budgets would let the verb run to twice the number its caller reasoned about
    — the trap `_UPSTREAM_RESOLVE_MAX_TIME_S` documents for sequential resolves.

    The instance must be RUNNING (the caller resumes it). `gitea dump` captures a
    live instance consistently, which is the whole reason the artifact is a dump
    rather than an API-shaped export of issues and PRs: gitea numbers issues and
    PRs from one shared per-repo sequence, and the create endpoints attribute to
    the caller and stamp "now", so an API export is a readable record and not a
    restore.
    """
    deadline = time.monotonic() + timeout
    out_path = _dest_for_write(out_path)
    part = out_path.with_name(out_path.name + ".part")
    # The open/chmod is its OWN try: an OSError out of subprocess.run means the
    # `docker` binary is missing or not executable, and reporting that as "could
    # not write the export file: [Errno 2] ... 'docker'" is a confidently wrong
    # message that would reach the operator and, later, the browser envelope.
    try:
        # 0600 FROM THE START, never a chmod after the fact — the _write_secret
        # precedent above. A default umask would otherwise leave the file 0644
        # while the first ciphertext bytes land in it. O_NOFOLLOW because `.part`
        # is a fully predictable sibling name and `--out` may point anywhere the
        # operator can write, including a world-writable directory.
        # O_EXCL as well as O_NOFOLLOW: under the threat model O_NOFOLLOW is
        # justified by ("--out may point anywhere the operator can write"), a
        # pre-created regular .part would keep ITS mode and owner — the mode
        # argument is ignored for an existing file — and `replace()` would carry
        # that mode onto the final artifact, quietly voiding the 0600 property.
        # A stale .part from a killed run is unlinked first so O_EXCL does not
        # turn that into a permanent refusal.
        part.unlink(missing_ok=True)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600)
    except OSError as e:
        raise GiteaError(f"could not create the export file: {e}") from None
    try:
        with os.fdopen(fd, "wb") as fh:
            r = _docker_exec_stdin(["sh", "-c", _DUMP_SCRIPT],
                                   container=container,
                                   stdin_bytes=passphrase.encode(),
                                   stdout_to=fh,
                                   timeout=max(1, int(deadline - time.monotonic())))
    except subprocess.TimeoutExpired:
        part.unlink(missing_ok=True)
        # Precise about what was stopped: subprocess's timeout kills the `docker
        # exec` CLIENT, so "nothing was written" is true of the HOST and must not
        # be claimed of the container. What the in-container pipeline then does
        # is deliberately NOT asserted here — it may take SIGPIPE or may run to
        # completion with the daemon draining it, and that has not been measured.
        # Either way its own trap reclaims the tempdir when that shell exits.
        raise GiteaError(
            f"the export exceeded its {timeout}s budget; the partial file was "
            f"removed (the export inside the container stops on its own)"
        ) from None
    except OSError as e:
        part.unlink(missing_ok=True)
        raise GiteaError(f"the export could not be run: {e}") from None
    if r.returncode != 0:
        part.unlink(missing_ok=True)
        # stderr carries gitea/gpg diagnostics only — the passphrase reached the
        # container on stdin and lives in a 0600 file, never in argv.
        detail = (r.stderr or b"").decode("utf-8", "replace").strip()
        raise GiteaError(f"gitea dump failed: {detail[-300:]}")
    # VERIFY THE PART, PROMOTE ONLY IF IT OPENS.
    try:
        info = verify_export(path=part, passphrase=passphrase, image=image,
                             timeout=max(1, int(deadline - time.monotonic())))
        # The inspection has to GATE the promote or performing it is theatre. An
        # archive that decrypts cleanly but carries no database is exactly as
        # unrestorable as one that does not decrypt, and promoting it hands the
        # operator a file that opens and is useless — a fact they would discover
        # at restore time, which is the worst possible moment.
        #
        # Keyed on has_db, NOT on member_count: the count is a PARSED number and
        # its miss-value is None, so gating on it would turn a listing-format
        # change into a refused good backup. has_db is a content property read
        # straight out of the listing text.
        if not info.get("has_db"):
            raise GiteaError(
                "the export decrypted but contains no database — it would not "
                "restore, so it was discarded rather than kept as a backup")
    except GiteaError:
        part.unlink(missing_ok=True)
        raise
    size = part.stat().st_size
    part.replace(out_path)
    return size, info


def verify_export(*, path: Path, passphrase: str, image: str,
                  timeout: int) -> dict:
    """Decrypt ``path`` end to end in a throwaway container and report on it.

    Gates on gpg's EXIT STATUS before looking at the contents (see _VERIFY_SCRIPT
    on why that is the only trustworthy signal). Returns
    ``{"member_count": int, "has_db": bool}``; raises GiteaError on any failure,
    which is what every destructive caller must treat as "stop".

    ``image`` is a PARAMETER, not a module constant: cli/gitea.py cannot import
    rscore (circular — rscore imports this module), so it cannot resolve the
    version pin, and the harness needs to point this at its own instance.
    """
    src = _mount_source(str(path))
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "-i", "--entrypoint", "sh",
             # no size= on the tmpfs: the archive's size is the operator's
             # instance, not a number this module may invent. Docker's own
             # default bound applies. mode=0700 because this holds the full
             # decrypted, credential-bearing archive.
             "--tmpfs", "/x:mode=0700",
             "-v", f"{src}:/in.gpg:ro", image, "-c", _VERIFY_SCRIPT],
            input=passphrase.encode(), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        # Deliberately does NOT name the number: this bound is whatever the dump
        # left of the shared budget, so interpolating it tells the operator
        # "exceeded its 1s budget" for a limit nobody configured, while the
        # dump's own message names the real one.
        raise GiteaError(
            "verifying the backup ran out of the export's time budget") from None
    if r.returncode != 0:
        detail = (r.stderr or b"").decode("utf-8", "replace").strip()
        # Do NOT lead with a cause. The three obvious ones (wrong passphrase,
        # damaged file, altered file) are not the only ones — the decrypt also
        # fails with ENOSPC when the archive does not fit the container's tmpfs,
        # and naming a cause we did not establish is a confident misdiagnosis.
        # The tail carries what actually happened.
        raise GiteaError(
            f"the backup file did not open: {detail[-200:]}")
    listing = (r.stdout or b"").decode("utf-8", "replace")
    return {
        "member_count": _zip_member_count(listing),   # None when unparseable
        "has_db": "gitea-db.sql" in listing,
    }


# The restore, which is the only thing here that DESTROYS. Its shape is dictated
# by one fact: gitea must be STOPPED while its database and repository tree are
# replaced, and a stopped container cannot be `docker exec`'d into — so this runs
# in a THROWAWAY container mounting the same named volume, which is also why the
# helper takes the volume rather than the container name.
#
# Order inside the script is load-bearing and is NOT the obvious one. The archive
# is decrypted and inspected BEFORE anything is removed, so a bad passphrase, a
# damaged file or an archive from a DIFFERENT gitea costs the operator nothing:
# the script exits with the volume untouched. Only once the contents are known
# good does it start replacing.
#
# The instance check is the part that is easy to get wrong, and the obvious
# predicate is the wrong one. Restoring another instance's archive does not fail
# loudly — it succeeds, and anything that instance had encrypted then decrypts to
# nothing, silently, which is the worst outcome this code can produce.
#
# `SECRET_KEY` is what governs that decryption, so it looks like the predicate.
# MEASURED on this deployment: it is EMPTY in the on-disk config, in both the
# live instance and the archive. Building the guard on it would compare "" with
# "" — it would refuse nothing and, written fail-closed, would refuse EVERY
# legitimate restore instead. `INTERNAL_TOKEN` is populated (a signed 105-char
# value), per-instance, and identical between an archive and the instance it came
# from, so it answers the question the refusal actually asks: is this archive
# from THIS gitea?
#
# It reads the archive's `data/conf/app.ini` — the on-disk copy — and not the
# top-level `app.ini` the dump also writes, so the comparison is like for like.
# Neither value is ever echoed: the script prints a marker and the host maps it
# to a message.
#
# GNUPGHOME is pinned into the tmpfs for the same measured reason as the export:
# gpg creates its home under $HOME, and any $HOME inside this container is either
# ephemeral or — if the image's user resolves into the mounted tree — INSIDE the
# volume being restored.
_RESTORE_SCRIPT = r"""
set -eu
set -o pipefail
export GNUPGHOME=/x/gnupg
mkdir -p "$GNUPGHOME"
chmod 700 "$GNUPGHOME"
umask 077
cat > /x/pp
chmod 600 /x/pp

# --- decrypt and unpack, before touching anything -------------------------
gpg --batch --decrypt --pinentry-mode loopback \
    --passphrase-file /x/pp --output /x/plain.zip /in.gpg
mkdir -p /x/ex
unzip -q /x/plain.zip -d /x/ex

# EVERY pre-flight lives here, above the first destructive command, and each
# tests a thing the replace below will USE. A check that is merely implied is
# worthless: an absent member or a missing tool would otherwise be discovered
# after `rm` had already run, which is the one outcome this ordering exists to
# prevent.
CONF=/data/gitea/conf/app.ini
[ -f "$CONF" ] || { echo "RESTORE-REFUSED no-live-config"; exit 3; }
[ -f /x/ex/gitea-db.sql ] || { echo "RESTORE-REFUSED no-database-in-archive"; exit 4; }
# The repository tree, checked for the same reason as the database. Without this
# `rm -rf "$REPOROOT"` would delete every repository and the copy after it would
# then fail — reported as a restore failure, having destroyed the thing it was
# restoring.
[ -d /x/ex/repos ] || { echo "RESTORE-REFUSED no-repos-in-archive"; exit 8; }
# sqlite3 loads the database dump. gpg and unzip are established by the export
# path; this one is introduced here, so a pin bump to an image without it must
# fail BEFORE the database is removed, not after.
command -v sqlite3 >/dev/null 2>&1 || { echo "RESTORE-REFUSED no-sqlite"; exit 9; }

# --- refuse an archive from a different instance --------------------------
# The file is tested before it is read. `set -eu` with a failing command
# substitution aborts the whole script, so a `sed` over a missing file would
# take the interpreter down BEFORE the marker below could print — the refusal
# would exist and be unreachable, and the caller would see an empty failure.
ARCHCONF=/x/ex/data/conf/app.ini
[ -f "$ARCHCONF" ] || { echo "RESTORE-REFUSED no-identity"; exit 5; }
ARCH_ID=$(sed -n 's/^INTERNAL_TOKEN *= *//p' "$ARCHCONF" | head -1 || true)
LIVE_ID=$(sed -n 's/^INTERNAL_TOKEN *= *//p' "$CONF" | head -1 || true)
[ -n "$ARCH_ID" ] && [ -n "$LIVE_ID" ] || { echo "RESTORE-REFUSED no-identity"; exit 5; }
[ "$ARCH_ID" = "$LIVE_ID" ] || { echo "RESTORE-REFUSED foreign-archive"; exit 6; }

# --- refuse an archive from a newer gitea release ---------------------------
# The same instance can move to a newer release and come back to the older one
# on its old data (going back after an upgrade keeps the instance identity), so
# the identity check above cannot see this. A backup taken on the newer release
# carries a database the newer release has already migrated, and gitea has no
# downgrade: the older release refuses that database at start, so gitea would
# not come up after the restore.
# The deciding fact is gitea's own schema migration number, row id 1 of table
# `version` — exactly what gitea compares at boot. Measured: 1.25.1 is at 323,
# 28.2.0 at 358. `gitea dump` writes it, in both releases, as exactly one line
#   INSERT INTO `version` (`id`, `version`) VALUES (1,323);
# User content cannot forge that line: the dump escapes a newline inside a value
# (1.25.1 as ' || X'0a' || ', 28.2.0 as unistr('...\u000a...'), both measured),
# so no value ever starts a line, and the pattern is anchored at both ends. The
# live number is the running release's own: gitea
# migrates its database at every boot, and a restore runs only on a gitea that
# has been up. An older or equal backup is allowed (an older one is migrated
# forward at the next start, which is the upgrade path itself); a newer one is
# refused.
# No `head -1`: two matching lines leave a newline in ARCH_V, which the digit
# test rejects, so an ambiguous dump fails closed instead of trusting the first.
# `-readonly` because nothing above the marker may change the volume (measured:
# it creates no file, not even when the database is missing). A live database
# left with a hot journal by a killed gitea cannot be read that way; that is a
# no-db-version refusal, gitea is started again (which rolls the journal back),
# and a retry passes. Every substitution ends in `|| true`: under `set -eu` a
# failing one would end the script before its refusal could print. An
# unreadable number on either side fails CLOSED, since there is then no telling
# whether the running release can open the backup.
DB=/data/gitea/gitea.db
ARCH_V=$(sed -n 's/^INSERT INTO `version` (`id`, `version`) VALUES (1, *\([0-9][0-9]*\));$/\1/p' /x/ex/gitea-db.sql || true)
LIVE_V=$(sqlite3 -readonly "$DB" 'SELECT version FROM version WHERE id = 1;' 2>/dev/null || true)
case "$ARCH_V" in ''|*[!0-9]*) echo "RESTORE-REFUSED no-db-version"; exit 11;; esac
case "$LIVE_V" in ''|*[!0-9]*) echo "RESTORE-REFUSED no-db-version"; exit 11;; esac
[ "$ARCH_V" -le "$LIVE_V" ] || { echo "RESTORE-REFUSED newer-archive"; exit 12; }

# --- replace ---------------------------------------------------------------
# EVERYTHING above this line is non-destructive: the decrypt, the unpack and
# every pre-flight. This marker is what lets the caller tell a failure that
# changed nothing — a wrong passphrase, a damaged file, an archive from another
# instance, a missing tool — from one that got part way through replacing. That
# distinction decides whether gitea is safe to start again, so it is drawn from
# a fact the script emits rather than from a list of error kinds somebody has to
# remember to keep complete.
# The repository root is read from the live config rather than assumed, and
# ownership is taken from what is already there. Both are READS and both can
# fail, so they belong above the marker: a failure here changes nothing, and
# classifying it as "may be half-replaced" would leave gitea stopped over it.
REPOROOT=$(sed -n 's/^ROOT *= *//p' "$CONF" | head -1 || true)
[ -n "$REPOROOT" ] || { echo "RESTORE-REFUSED no-repo-root"; exit 7; }
OWNER=$(stat -c '%u:%g' "$CONF" || true)
[ -n "$OWNER" ] || { echo "RESTORE-REFUSED no-owner"; exit 10; }

# IMMEDIATELY above the first destructive command, with nothing between. Every
# line above it is a read or a check; every line below it may have changed the
# volume. Any command inserted into that gap would be misclassified on failure —
# reported as "your data may be half-replaced" when it changed nothing — so the
# gap is kept empty on purpose and a test asserts it. ($DB is set above, where
# the version check first reads it.)
echo "RESTORE-POINT-OF-NO-RETURN"
rm -f "$DB" "$DB-wal" "$DB-shm"
sqlite3 "$DB" < /x/ex/gitea-db.sql
rm -rf "$REPOROOT"
cp -a /x/ex/repos "$REPOROOT"
# The search index and the queues describe the database that WAS here. Left in
# place they index content the restored database no longer has, and across a
# gitea version change the old index is not even readable. Gitea rebuilds both.
rm -rf /data/gitea/indexers /data/gitea/queues
# Built images are not in a backup (the dump skips them), and the image store
# is not part of the database: left in place it would hold files the restored
# database knows nothing about, which nothing would ever remove. The path is
# Gitea's default package store, the one this instance is created with.
rm -rf /data/gitea/packages
chown -R "$OWNER" "$DB" "$REPOROOT"
echo "RESTORE-OK"
"""

_RESTORE_REFUSALS = {
    "no-live-config": "the running gitea has no config file on its volume, so "
                      "there is nothing to check this backup against",
    "no-database-in-archive": "the backup contains no database and could not "
                              "restore anything",
    "no-identity": "either the backup or the live gitea carries no instance "
                   "identity in its config, so they cannot be told apart — "
                   "refusing rather than risking a restore that silently "
                   "decrypts everything to nothing",
    "foreign-archive": "this backup was taken from a DIFFERENT gitea. Restoring "
                       "it would appear to work and then silently fail to read "
                       "everything the other instance had encrypted. A gitea "
                       "that has been destroyed and re-created cannot be "
                       "restored from a backup of the old one",
    "no-repo-root": "the live config does not say where repositories live",
    "no-owner": "the live config's ownership could not be read, so the restored "
                "files could not be given the right owner",
    "no-repos-in-archive": "the backup contains no repository tree",
    "no-sqlite": "the gitea image has no sqlite3, so the database in the backup "
                 "cannot be loaded",
    "newer-archive": "this backup was taken on a newer Gitea release than the "
                     "one running now. The running release cannot open a "
                     "database that a newer release has already upgraded, so "
                     "Gitea would not start after the restore. Upgrade Gitea to "
                     "the release the backup was taken on, or a later one, and "
                     "restore it then",
    "no-db-version": "the database version of the backup or of the running "
                     "gitea could not be read, so there is no telling whether "
                     "the running release can open this backup — refusing "
                     "rather than risking a gitea that will not start",
}


class RestoreRefused(GiteaError):
    """The restore was refused by a PRE-FLIGHT check, before anything on the
    volume was touched.

    It exists so a caller can tell the two failure kinds apart, which they must:
    after a refusal the instance is exactly as it was and should be started again
    immediately, while after a mid-replace failure the volume is half-written and
    starting gitea on it would run migrations against a broken database. The
    marker the script prints is the only reliable signal — a non-zero exit alone
    cannot distinguish them.
    """


def restore_instance(*, volume: str, image: str, passphrase: str,
                     path: Path, timeout: int) -> None:
    """Replace a STOPPED gitea's database and repository tree from ``path``.

    The caller stops the container first and starts it afterwards; this touches
    only the volume. It is the one destructive operation in this module, and
    everything above about ordering is why it reads the way it does.

    NOT restored, deliberately, and stated by the caller rather than hidden here:
    attachments, avatars and LFS objects are IN the archive but are left alone,
    so rows can point at files this did not bring back.
    """
    try:
        src = _mount_source(str(path))
        data = places.mount(volume, "/data")
    except (GiteaError, places.PlaceError) as e:
        # A PRE-FLIGHT refusal: nothing has run — no container, no mount — so the
        # volume is untouched and the caller must start gitea again rather than
        # leave it stopped as if the replace had got part way. Reachable when the
        # file is moved or removed between the caller's verify pass and here.
        raise RestoreRefused(str(e)) from None
    try:
        r = subprocess.run(
            ["docker", "run", "--rm", "-i", "--entrypoint", "sh",
             # The decrypted archive AND its extracted tree live here, in RAM,
             # so the whole dump must fit — the caller says so out loud.
             "--tmpfs", "/x:mode=0700",
             *data,
             "-v", f"{src}:/in.gpg:ro", image, "-c", _RESTORE_SCRIPT],
            input=passphrase.encode(), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        # NOT a RestoreRefused: the timeout kills the docker CLIENT, so the
        # restore container may still be writing into the volume. Gitea must NOT
        # be started on top of it — two writers on one database is worse than
        # being down — and the message says what to do instead.
        raise GiteaError(
            f"the restore exceeded its {timeout}s budget. The container doing "
            f"the work may still be running, so gitea has been left stopped: "
            f"wait for it to finish, then start gitea and check the result "
            f"before restoring again") from None
    out = (r.stdout or b"").decode("utf-8", "replace")
    touched = "RESTORE-POINT-OF-NO-RETURN" in out
    for marker, message in _RESTORE_REFUSALS.items():
        if f"RESTORE-REFUSED {marker}" in out:
            raise RestoreRefused(f"refused: {message}")
    if r.returncode != 0 or "RESTORE-OK" not in out:
        detail = (r.stderr or b"").decode("utf-8", "replace").strip()
        if not touched:
            # The script never reached its replace section, so the volume is
            # exactly as it was. The commonest case by far is a wrong passphrase,
            # and leaving the operator's gitea stopped over a typo would be a
            # harsh way to report one.
            raise RestoreRefused(
                f"the backup did not open — wrong passphrase, or the file is "
                f"damaged: {detail[-300:]}")
        raise GiteaError(f"the restore failed part way: {detail[-300:]}")


def _zip_member_count(listing: str) -> int | None:
    """The member count from a busybox `unzip -l` listing.

    The image ships BUSYBOX unzip (no `-Z`), whose listing wraps the entries in
    three header lines and two footer lines — so counting non-blank lines
    overstates by five, and that number is shown to the operator and rendered by
    the Backup panel, where "a wrong number is worse than no number". The footer
    states the real total ("      151                     3 files"); parse it, and
    return None — not 0 — if the format ever moves, so a parse miss reads as
    "unknown" at every surface instead of as a confident zero beside a good
    multi-megabyte artifact.
    """
    for line in reversed(listing.strip().splitlines()):
        m = re.search(r"(\d+)\s+files?\s*$", line.strip())
        if m:
            return int(m.group(1))
    return None


def _migrate_500_hint(pat_sent: bool) -> str:
    """The likely cause appended to a migrate HTTP 500. Measured on gitea
    1.25.1: a private source with no token, and a nonexistent source, both
    answer 500 (GitHub's API 404s a repo the caller cannot see; gitea has no
    mapping for that). Browser-reachable text: names no CLI verb, no secret."""
    if pat_sent:
        return (" — the GitHub PAT may not be able to read this repository "
                "(a classic PAT needs the repo scope; a fine-grained PAT must "
                "include this repository) or the URL may be wrong")
    return (" — the GitHub repository may be private (supply a GitHub PAT "
            "that can read it) or the URL may be wrong")


# --- the REST client --------------------------------------------------------

def _name_collision(repo: str) -> GiteaError:
    """sandbox-admin/<repo> exists and is NOT a mirror: the operator's own repo
    colliding on name. One message for both places that find it (the migrate's
    resume path and its 409 arm), so they cannot drift."""
    return GiteaError(
        f"{ADMIN_USER}/{repo} exists as a non-mirror repo (name "
        f"collision); remove it manually or use a different repo name")


# A mirror is named by the GitHub repository's NAME alone (owner dropped), so
# alice/tools and bob/tools both map to sandbox-admin/tools. Before the migrate
# reuses or replaces an existing mirror record, the record's recorded source
# (Gitea's `original_url` — measured on 28.2.0 to be the migrate's clone_addr
# stored verbatim, i.e. the URL RS sent) must be the requested repository.
_GITHUB_PREFIX = "https://github.com/"


def _github_repo_id(url: Any) -> tuple[str, str] | None:
    """(owner, repo) from a GitHub repository URL, by the same acceptance as
    rscore._parse_github_repo (strip; the prefix; '/' stripped at both ends of
    the rest; exactly two segments; one case-sensitive trailing '.git' off the
    repo; no empty/'.'/'..'/backslash segment) — so "the same repository" means
    what the parser means by it. One deliberate difference: the prefix matches
    ignoring case, for a recorded value typed into Gitea's own UI (every URL
    that passed the parser already matches it exactly). Case is kept for
    display; None for anything else."""
    if not isinstance(url, str) or not url.strip():
        return None
    u = url.strip()
    if u[:len(_GITHUB_PREFIX)].lower() != _GITHUB_PREFIX:
        return None
    parts = u[len(_GITHUB_PREFIX):].strip("/").split("/")
    if len(parts) != 2:
        return None
    owner, repo = parts
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    for seg in (owner, repo):
        if seg in ("", ".", "..") or "\\" in seg:
            return None
    return owner, repo


def _source_key(url: Any) -> tuple[str, str] | None:
    """The comparison form of a mirror source: (owner, repo) lower-cased for a
    GitHub repository URL (GitHub names are case-insensitive); ("", value
    lower-cased) for any other non-blank string — never equal to a parsed key,
    since a parsed owner is never empty; None when missing or blank."""
    ident = _github_repo_id(url)
    if ident is not None:
        return ident[0].lower(), ident[1].lower()
    if isinstance(url, str) and url.strip():
        return "", url.strip().lower()
    return None


# GitHub's owner and repository name characters. A source outside them is
# never handed to the page: its rs-sync button pastes the value into a shell.
_GITHUB_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")


def repo_source(url: Any) -> str | None:
    """The mirror's GitHub 'owner/repo' for the Fetch tab's rs-sync copy
    button: _source_slug's shape, and both parts within GitHub's name
    characters and not starting with "-" (rs-sync refuses such a name); None
    otherwise. The raw recorded value is never returned (it could carry
    userinfo)."""
    ident = _github_repo_id(url)
    if ident is None or not all(_GITHUB_NAME_RE.fullmatch(p) and not p.startswith("-")
                                for p in ident):
        return None
    return f"{ident[0]}/{ident[1]}"


def _source_slug(url: Any) -> str | None:
    """'owner/repo' for display, ONLY for the exact GitHub repository shape — a
    recorded source of any other shape (another host, a userinfo-bearing URL)
    is never echoed, so no secret or foreign address can reach a message."""
    ident = _github_repo_id(url)
    return None if ident is None else f"{ident[0]}/{ident[1]}"


def _mirror_source_error(repo: str, info: dict, url: str, *,
                         missing_ok: bool) -> GiteaError | None:
    """None when the existing mirror record `info` mirrors the repository `url`
    names; else the refusal (raised by the caller, like _name_collision). A
    record with no recorded source is accepted only when `missing_ok` (an
    empty record about to be replaced loses nothing and the re-migrate records
    the requested source; a healthy mirror hands out its code, so its source
    must be positively verified). Browser-reachable text: it names the webui
    remedy, no CLI verb, no host path, no secret."""
    recorded = info.get("original_url")
    have = _source_key(recorded)
    requested = _source_slug(url) or "the requested repository"
    remedy = (f"remove it with its Remove button on the Services page's "
              f"Fetch tab (if it is not listed there, switch its rs-fetch back "
              f"on in the Repos tab first), then add {requested} again.")
    if have is None:
        if missing_ok:
            return None
        return GiteaError(
            f"{ADMIN_USER}/{repo} already exists as a mirror, but Gitea does "
            f"not record which repository it mirrors, so it cannot be reused "
            f"for {requested}. If nothing works on it any more, {remedy}")
    if have == _source_key(url):
        return None
    existing = _source_slug(recorded)
    shown = existing or "a source that is not a GitHub repository URL"
    return GiteaError(
        f"{ADMIN_USER}/{repo} already mirrors {shown}, not {requested}. "
        f"Mirrors are named by repository name alone, so only one GitHub "
        f"repository named '{repo}' can be added at a time. If nothing works "
        f"on {existing or 'it'} any more, {remedy}")


class GiteaClient:
    """Bounded admin-token client. Every call is API_TIMEOUT_S-bounded; failures
    raise GiteaError with method/path/status only."""

    def __init__(self, base: str, token: str) -> None:
        self._base = base
        self._token = token

    def _api(self, method: str, path: str, body: Any = None,
             sudo: str | None = None, ok: tuple[int, ...] = (200, 201, 204),
             timeout: float | None = None,
             headers_out: dict | None = None) -> Any:
        """``headers_out``, when passed, receives the response headers with
        lower-cased names for any response urlopen returns (it is filled before
        the status check, so a 2xx outside ``ok`` fills it and then raises) —
        the only way a caller can read a
        header-borne value (X-Total-Count). It rides THIS method rather than a
        sibling with its own urlopen so every test that stubs _api wholesale
        intercepts the header-reading calls too."""
        url = self._base + path
        to = API_TIMEOUT_S if timeout is None else timeout
        data = None
        headers = {
            "Authorization": f"token {self._token}",
            "Accept": "application/json",
        }
        if sudo:
            headers["Sudo"] = sudo
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=to) as resp:
                status = resp.status
                raw = resp.read()
                if headers_out is not None:
                    headers_out.update((k.lower(), v)
                                       for k, v in resp.headers.items())
        except urllib.error.HTTPError as e:
            # e.code is the status; DO NOT include the response body (it can echo
            # the request, which for migrate carries auth_token).
            raise GiteaError(f"gitea {method} {path} -> HTTP {e.code}",
                             status=e.code) from None
        except urllib.error.URLError as e:
            raise GiteaError(f"gitea {method} {path} unreachable: {e.reason}") from None
        except OSError as e:
            # A connection that is refused, or not made within the bound,
            # arrives above as a URLError. A bare TimeoutError here means the
            # request was sent and the answer did not come in time.
            raise GiteaError(f"gitea {method} {path} failed: {e}",
                             timed_out=isinstance(e, TimeoutError)) from None
        except http.client.HTTPException as e:
            # A torn body (IncompleteRead) or a malformed status line
            # (BadStatusLine): urllib wraps neither. AFTER OSError so
            # RemoteDisconnected (both) keeps its message. Type name only: the
            # str() of BadStatusLine is the peer's raw status line. No status:
            # a torn 200 is not a definitive answer.
            raise GiteaError(
                f"gitea {method} {path} failed: {type(e).__name__}") from None
        if status not in ok:
            raise GiteaError(f"gitea {method} {path} -> HTTP {status}",
                             status=status)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):  # non-UTF-8 body
            return None

    def repo_exists(self, owner: str, repo: str) -> bool:
        try:
            self._api("GET", f"/repos/{owner}/{repo}")
            return True
        except GiteaError:
            return False

    def branch_exists(self, owner: str, repo: str, branch: str) -> bool:
        """Does <branch> exist on <owner>/<repo>?

        DELIBERATELY NOT repo_exists' swallow-everything shape — do not
        "harmonize" the two. repo_exists' swallow is safe at ITS call sites:
        they are resume/idempotency decisions where False means "do the work"
        and a spurious retry costs nothing. Here False means "REFUSE the
        operator's request", so swallowing an outage would report a live branch
        as nonexistent and send them to fix their own input. Hence: True on a
        hit, False ONLY on a definitive 404, re-raise everything else so the
        caller can say "could not verify" instead of lying. Same strict-vs-
        best-effort split as consumer_forks vs list_forks."""
        try:
            self._api("GET", f"/repos/{owner}/{repo}/branches/"
                             f"{urllib.parse.quote(branch, safe='/')}")
            return True
        except GiteaError as e:
            if e.status == 404:
                return False
            raise

    def user_exists(self, username: str) -> bool:
        try:
            self._api("GET", f"/users/{username}")
            return True
        except GiteaError:
            return False

    def user_exists_strict(self, username: str) -> bool:
        """Does <username> exist? The STRICT sibling of user_exists — do not
        "harmonize" the two, for exactly the reason branch_exists spells out.
        user_exists' swallow is safe at ITS one call site (create_user, where
        False means "do the work" and a spurious retry costs nothing). Here
        False decides whether the caller REFUSES an operator's create, so
        swallowing an outage would report a surviving retired identity as
        absent and send the create on to a token mint that fails with the
        opaque message this whole surface exists to remove. True on a hit,
        False ONLY on a definitive 404, re-raise everything else."""
        try:
            self._api("GET", f"/users/{username}")
            return True
        except GiteaError as e:
            if e.status == 404:
                return False
            raise

    def migrate_mirror(self, url: str, repo: str, pat: str | None) -> None:
        """Create the read-only mirror admin/<repo> from GitHub. Resumable: a
        COMPLETE existing mirror → trigger a sync; an INCOMPLETE stub (an `empty`
        repo left by an interrupted migrate — the D2 tail) → delete + re-migrate,
        since gitea 400s "not a mirror" on syncing a half-migrated repo. `auth_token`
        (the caller-supplied per-repo PAT; private source = bool(pat)) is sent only
        when present; gitea persists it in its own per-repo mirror config, so a
        private mirror keeps auto-syncing with no host-side copy — and a NEW PAT
        for an already-mirrored repo is NOT re-delivered (the healthy-mirror resume
        path above returns before the migrate): refresh = repo remove + re-add.
        It never appears in a GiteaError. An existing mirror is reused or
        replaced only when its recorded source is the requested repository
        (_mirror_source_error) — the name alone can belong to another owner's.
        A migrate Gitea does not answer within MIGRATE_TIMEOUT_S is refused,
        with its half-made copy deleted (_migrate_timed_out)."""
        if self.repo_exists(ADMIN_USER, repo):
            info = self._api("GET", f"/repos/{ADMIN_USER}/{repo}") or {}
            if info.get("mirror"):
                # Never sync another owner's mirror for this request, nor swap
                # it out: an empty record with no recorded source is the B29
                # stub (replaceable); a healthy one must name this repository.
                err = _mirror_source_error(
                    repo, info, url, missing_ok=bool(info.get("empty")))
                if err is not None:
                    raise err
            if info.get("mirror") and not info.get("empty"):
                self.trigger_sync(repo)         # healthy mirror → refresh + done
                return
            if not info.get("empty"):
                # A NON-empty, non-mirror repo under sandbox-admin is the human's
                # own repo (Q5: sandbox-admin is the operator's interactive gitea
                # identity) that collides on name — NEVER delete data.
                raise _name_collision(repo)
            # An EMPTY repo carries no data, so the stub-heal deletes + re-migrates.
            # Two in-model quirks (converge, harmless): a zero-commit GitHub source
            # stays empty after a SUCCESSFUL migrate, so each re-add re-migrates it;
            # and a migrate that OUTRAN MIGRATE_TIMEOUT_S deletes its own copy
            # below, so one is met here only when that deletion failed (Gitea's
            # API reads a running import and a failed one alike). Concurrent
            # adds on this host never reach here mid-clone: add_repo serialises
            # them on the per-repo lock.
            self.delete_repo(ADMIN_USER, repo)
        body = {
            "clone_addr": url,
            "repo_name": repo,
            "repo_owner": ADMIN_USER,
            "mirror": True,
            "mirror_interval": MIRROR_INTERVAL,
            "private": True,          # private always (D1: cross-tenant isolation)
            "service": "github",
            # Mirror the GIT TREE ONLY — not GitHub's issue tracker. The dev lane
            # works with code (the agent pushes to its fork; issues/PRs live on
            # GitHub). Importing issues/PRs/releases is both semantically wrong here
            # AND catastrophically slow for a high-traffic repo (octocat/Spoon-Knife
            # has thousands of demo PRs — its metadata import runs many minutes).
            "wiki": False,
            "issues": False,
            "pull_requests": False,
            "releases": False,
            "labels": False,
            "milestones": False,
        }
        if pat:
            body["auth_token"] = pat
        try:
            self._api("POST", "/repos/migrate", body, timeout=MIGRATE_TIMEOUT_S)
        except GiteaError as e:
            if e.status == 409:
                # 409: a repo of this name ALREADY exists, so it is never ours to
                # sweep — an out-of-band creator's, or one the exists-check above
                # misread as absent (it reads every error, a timeout included, as
                # absent). Re-read it ONCE and classify it like the resume path;
                # an unreadable record re-raises the original 409 unchanged.
                info = None
                try:
                    info = self._api("GET", f"/repos/{ADMIN_USER}/{repo}")
                except GiteaError:
                    pass
                if not isinstance(info, dict):
                    raise
                if info.get("mirror") and not info.get("empty"):
                    err = _mirror_source_error(repo, info, url,
                                               missing_ok=False)
                    if err is not None:
                        raise err from None
                    self.trigger_sync(repo)     # healthy mirror → refresh + done
                    return
                if not info.get("empty"):
                    raise _name_collision(repo) from None
                # Empty: possibly another migrate still cloning into it — deleting
                # it would kill that migrate, so leave it and say so.
                raise GiteaError(
                    f"{ADMIN_USER}/{repo} already exists but is still empty — "
                    f"another migrate of it may still be running; retry once it "
                    f"finishes", status=409) from None
            # Gitea CREATES the repo record and THEN clones into it, so a clone
            # that fails (no such GitHub repo, a bad PAT on a private source)
            # leaves a data-free mirror stub that `dev repo list` shows forever
            # while every consumer path correctly treats the repo as not added
            # (the stamp is never written). Sweep it when gitea ANSWERED (a
            # status-bearing error). A migrate that took the request but did
            # not answer within MIGRATE_TIMEOUT_S is still cloning server-side,
            # and a re-add could only delete it and start from zero (Gitea's
            # API reads it like a failed one), so it is refused clearly and its
            # record deleted. Any other status-less error is an outage that
            # never reached Gitea: nothing to sweep.
            if e.timed_out:
                raise self._migrate_timed_out(url, repo, pat) from None
            if e.status is not None:
                self._sweep_empty_stub(repo)
            if e.status == 500:
                # Gitea's migrate maps a GitHub API 404 (a private repo it may
                # not see, or a nonexistent one) to a bare 500, and _api drops
                # the body — so say what most likely happened.
                raise GiteaError(f"{e}{_migrate_500_hint(bool(pat))}",
                                 status=e.status) from None
            raise

    def _migrate_timed_out(self, url: str, repo: str,
                           pat: str | None) -> GiteaError:
        """Delete the copy a migrate that outran MIGRATE_TIMEOUT_S is still
        making, and return the error that says why the add failed. The delete
        does not stop Gitea's clone: measured on 28.2.0, it keeps downloading
        into the deleted folder until Gitea's own migrate limit ends it (600 s
        by default), then fails and leaves nothing. The record is this add's
        own: anything else of that name made the migrate answer
        409, and add_repo holds the per-repo lock. The text reaches the
        browser, and never carries the PAT (a private repository is not
        counted: its token would have to go on a command line)."""
        try:
            self._api("DELETE", f"/repos/{ADMIN_USER}/{repo}")
            delete_err = None
        except GiteaError as e:
            delete_err = None if e.status == 404 else e  # 404: nothing was left
        head = f"{repo} did not finish copying within {MIGRATE_TIMEOUT_S} seconds"
        count = None if pat else pull_ref_count(url)
        if count:
            msg = (f"{head}: GitHub lists {count:,} pull-request references "
                   f"for it, and a Gitea mirror downloads everything they "
                   f"point to.")
        else:
            msg = (f"{head}; the usual cause is a repository with very many "
                   f"pull requests or a very large history.")
        if delete_err is None:
            msg += " Nothing was kept"
            msg += "; such a repository cannot be added." if count else "."
        else:
            msg += (f" Removing the unfinished copy failed ({delete_err}), so its "
                    f"record may remain in Gitea; it can be removed from the "
                    f"Gitea tab.")
            if count:
                msg += " Such a repository cannot be added."
        return GiteaError(msg)

    def _sweep_empty_stub(self, repo: str) -> None:
        """Delete admin/<repo> if it exists and reads `empty` (the failed-migrate
        residue); never a repo carrying data. Best-effort: a failure here warns
        and the caller re-raises the migrate error it was already holding."""
        try:
            info = self._api("GET", f"/repos/{ADMIN_USER}/{repo}") or {}
        except GiteaError as e:
            if e.status == 404:
                return                           # nothing was left behind
            print(f"warning: could not inspect the failed migrate's leftover "
                  f"{ADMIN_USER}/{repo} ({e}); remove it from the Gitea tab if "
                  f"it lingers", file=sys.stderr)
            return
        if not isinstance(info, dict) or not info.get("empty"):
            return                               # has data: never delete
        self.delete_repo(ADMIN_USER, repo)

    def trigger_sync(self, repo: str) -> None:
        self._api("POST", f"/repos/{ADMIN_USER}/{repo}/mirror-sync")

    # -- reads the image build needs ----------------------------------------

    def server_version(self) -> str:
        """Gitea's own release string, or "" when it cannot be read."""
        data = self._api("GET", "/version")
        v = data.get("version") if isinstance(data, dict) else None
        return v if isinstance(v, str) else ""

    def mirror_info(self, repo: str) -> dict:
        """The mirror's {sync, default_branch, empty, source} in one GET. `sync`
        is Gitea's own time of the last mirror sync, and "" when Gitea reports
        none — never another field standing in for it: the build compares two
        reads of it to know that a refresh happened."""
        data = self._api("GET", f"/repos/{ADMIN_USER}/{repo}")
        if not isinstance(data, dict):
            raise GiteaError(f"gitea GET repo {ADMIN_USER}/{repo} -> no data")
        sync = data.get("mirror_updated")
        return {"sync": sync if isinstance(sync, str) else "",
                "default_branch": data.get("default_branch") or "",
                "empty": bool(data.get("empty")),
                "mirror": bool(data.get("mirror")),
                "source": repo_source(data.get("original_url"))}

    def ref_commit(self, repo: str, ref: str) -> "tuple[str, str] | None":
        """(commit id, subject) of the mirror's branch or tag `ref` — a branch
        wins when both exist, as in git — or None when the mirror has neither.
        Anything but a definitive miss raises."""
        quoted = urllib.parse.quote(ref, safe="/")
        sha = ""
        for kind in ("branches", "tags"):
            try:
                data = self._api("GET", f"/repos/{ADMIN_USER}/{repo}/{kind}/{quoted}")
            except GiteaError as e:
                if e.status == 404:
                    continue
                raise
            commit = data.get("commit") if isinstance(data, dict) else None
            cand = (commit.get("id") or commit.get("sha")) if isinstance(commit, dict) else None
            if isinstance(cand, str) and valid_sha(cand):
                sha = cand
                break
        if not sha:
            return None
        data = self._api("GET", f"/repos/{ADMIN_USER}/{repo}/git/commits/{sha}")
        inner = data.get("commit") if isinstance(data, dict) else None
        msg = inner.get("message") if isinstance(inner, dict) else None
        subject = msg.strip().splitlines()[0] if isinstance(msg, str) and msg.strip() else ""
        # Repository-controlled text that goes to a terminal and a log.
        subject = "".join(ch for ch in subject if ch.isprintable())
        return sha, subject

    def tags_at(self, repo: str, sha: str) -> list[str]:
        """The names of every tag on the mirror that points at commit `sha`.
        Every page, each raising on failure: a partial list would silently
        drop a version name."""
        pager = _ListPager(self, f"/repos/{ADMIN_USER}/{repo}/tags", "name")
        pager.all()
        out = []
        for row in pager.rows:
            commit = row.get("commit")
            name = row.get("name")
            if isinstance(commit, dict) and commit.get("sha") == sha \
                    and isinstance(name, str):
                out.append(name)
        return sorted(out)

    def commits_between(self, repo: str, head: str, base: str) -> "int | None":
        """How many commits the mirror has on `head` that are not in `base`
        (both commit ids), read from Gitea's own count of the list rather than
        by paging through it. None when the mirror does not hold one of the two
        commits: Gitea answers 404 for an unknown `head` and 500 for an unknown
        `base` (measured on Gitea 28.2.0). Anything else that is not an answer
        raises."""
        headers: dict = {}
        try:
            self._api("GET", f"/repos/{ADMIN_USER}/{repo}/commits?sha={head}"
                             f"&not={base}&limit=1&stat=false&verification=false"
                             f"&files=false", headers_out=headers)
        except GiteaError as e:
            if e.status in (404, 500):
                return None
            raise
        n = _total_count(headers)
        if n is None:
            raise GiteaError(f"gitea GET commits of {ADMIN_USER}/{repo} -> no count")
        return n

    def newest_tag(self, repo: str) -> str:
        """The name of the mirror's first listed tag (Gitea lists the tag on
        the newest commit first), or "" when it has none."""
        data = self._api("GET", f"/repos/{ADMIN_USER}/{repo}/tags?limit=1")
        row = data[0] if isinstance(data, list) and data else None
        name = row.get("name") if isinstance(row, dict) else None
        return name if isinstance(name, str) else ""

    def open_archive(self, repo: str, sha: str):
        """An open response streaming the mirror's tree at `sha` as a gzipped
        tar. The caller reads and closes it. No bound on the body: its length
        is the repository's. The migrate bound, not the quick-call one: Gitea
        packs the archive before the first byte, which for a large repository
        takes as long as cloning it."""
        path = f"/repos/{ADMIN_USER}/{repo}/archive/{sha}.tar.gz"
        req = urllib.request.Request(
            self._base + path, headers={"Authorization": f"token {self._token}"})
        try:
            return urllib.request.urlopen(req, timeout=MIGRATE_TIMEOUT_S)
        except urllib.error.HTTPError as e:
            raise GiteaError(f"gitea GET {path} -> HTTP {e.code}",
                             status=e.code) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise GiteaError(
                f"gitea GET {path} failed: {type(e).__name__}") from None

    def create_user(self, username: str, password: str, admin: bool = False) -> bool:
        """Idempotent create via the admin API; whether it made the account."""
        if self.user_exists(username):
            return False
        self._api("POST", "/admin/users", {
            "username": username,
            "password": password,
            "email": consumer_email(username),
            "must_change_password": False,
        })
        return True

    def fork_repo(self, src_owner: str, repo: str, as_user: str) -> None:
        """Fork admin/<repo> into <as_user>/<repo> (Sudo = act as that user).
        Resumable: skip if the fork already exists. Gitea forks ASYNCHRONOUSLY
        (202 Accepted), so accept 202 and wait, bounded, for the fork to
        materialize — the operator-grant that follows operates on it.

        The existence probe is INLINE (not repo_exists) so it can read the
        `archived` flag off the same GET — zero extra calls — because an
        ARCHIVED fork must NOT be adopted. Retiring a consumer archives its
        fork, and gitea archived repos are read-only (pushes, issues and
        comments all rejected), so silently reusing one hands the agent a fork
        it cannot write: a SILENT breakage, where refusing is loud. Un-archiving
        instead is deliberately not done — reviving a fork the operator chose to
        keep as history is not what reusing a name means.

        Strict semantics, the branch_exists split: definitive 404 => fork;
        archived => raise; anything else => raise (repo_exists would swallow an
        outage here and fall through to a POST that then fails)."""
        try:
            info = self._api("GET", f"/repos/{as_user}/{repo}") or {}
        except GiteaError as e:
            if e.status != 404:
                raise
            info = None                          # definitive miss -> fork below
        if info is not None:
            if isinstance(info, dict) and info.get("archived"):
                # Browser-reachable (box_add / dev_attach wrap this as a
                # ValidationError) — no CLI verb, and it must not promise the
                # purge is always one click away (a fork-less identity is not
                # listed anywhere).
                raise GiteaError(
                    f"the gitea identity {as_user!r} was retired and its fork "
                    f"of {repo!r} is archived (read-only), so it cannot be "
                    f"reused. Purge that retired identity from the Services "
                    f"page, or use a different project or box name")
            return                               # live fork — resume/heal path
        self._api("POST", f"/repos/{src_owner}/{repo}/forks", {}, sudo=as_user,
                  ok=(200, 201, 202))
        for _ in range(FORK_WAIT_TRIES):
            if self.repo_exists(as_user, repo):
                return
            time.sleep(1)
        raise GiteaError(f"fork {as_user}/{repo} did not appear in time")

    def create_local_repo(self, as_user: str, repo: str) -> None:
        """Create <as_user>/<repo>, private, with one first commit on
        LOCAL_BRANCH (Sudo = act as that user, so the commit is that account's
        own). Resumable: skip if it already exists. fork_repo's strict probe:
        definitive 404 => create; anything else that is not an answer raises.
        An existing repository that this call would not have made (archived, a
        fork, a mirror, empty, another spelling of the name) is refused, never
        adopted. The text reaches the browser."""
        info = self.repo_info(as_user, repo)
        if info is None:
            self._api("POST", "/user/repos",
                      {"name": repo, "private": True, "auto_init": True,
                       "default_branch": LOCAL_BRANCH, "readme": "Default"},
                      sudo=as_user, ok=(201,))
            return
        name = info.get("name")
        found = ("is archived (read-only)" if info.get("archived")
                 else "is a fork" if info.get("fork")
                 else "is a mirror" if info.get("mirror")
                 else "has no commits" if info.get("empty")
                 else f"is stored as {name!r}" if name != repo else "")
        if found:
            raise GiteaError(
                f"the repository {as_user}/{repo} already exists in Gitea and "
                f"{found}, so it cannot be used as the new project's "
                f"repository. Delete the user {as_user!r} under Site "
                f"Administration in the Gitea tab with its purge option ticked "
                f"(that deletes its repositories too), or use a different "
                f"project name")

    def set_default_branch(self, owner: str, repo: str, branch: str) -> None:
        """PATCH ONLY the default branch (unnamed EditRepoOption fields are
        preserved). Gitea answers 200 without changing anything when the repo
        does not carry <branch>, so the caller reads it back to know."""
        self._api("PATCH", f"/repos/{owner}/{repo}", {"default_branch": branch})

    def default_branch(self, owner: str, repo: str) -> str:
        data = self._api("GET", f"/repos/{owner}/{repo}") or {}
        return str(data.get("default_branch") or "") if isinstance(data, dict) else ""

    def set_repo_features(self, owner: str, repo: str, features: dict) -> None:
        """PATCH a repo's unit flags. Idempotent (re-runnable on resume); every
        EditRepoOption field is optional, so unnamed fields (private, default
        branch, mirror interval) are untouched. Legal on a mirror and on an
        archived fork — gitea's Edit special-cases neither."""
        self._api("PATCH", f"/repos/{owner}/{repo}", dict(features))

    def grant_collaborator(self, owner: str, repo: str, collaborator: str,
                           permission: str) -> None:
        """PUT is idempotent — safe to re-run on resume."""
        self._api("PUT", f"/repos/{owner}/{repo}/collaborators/{collaborator}",
                  {"permission": permission})

    def grant_read(self, owner: str, repo: str, collaborator: str) -> None:
        self.grant_collaborator(owner, repo, collaborator, "read")

    def subscribe(self, owner: str, repo: str) -> None:
        """The ACTING identity watches the repo. We call with the admin token,
        so the watcher is sandbox-admin — the human's gitea identity — and agent
        activity on the fork raises notifications for them."""
        self._api("PUT", f"/repos/{owner}/{repo}/subscription")

    def pull_info(self, owner: str, repo: str, index: int) -> dict:
        """One PR's metadata for the review header, the verdict's staleness
        stamp, and the verdict's own record of WHAT it reviewed (the branch and
        the fork the PR was opened on — a verdict outlives both its PR row and
        its branch, so anything it does not stamp is unrecoverable later).
        Fields picked by name.

        `fork_id` comes from the BASE side: the page lists PRs by the repo they
        were opened INTO, so that is the id a status read holds to match
        against. Gitea serves it flat (`base.repo_id`) and nested; the flat
        field survives a deleted head repo, where the nested object is null."""
        data = self._api("GET", f"/repos/{owner}/{repo}/pulls/{index}")
        if not isinstance(data, dict):
            raise GiteaError(f"gitea GET pull {owner}/{repo}#{index} -> no data")
        base = data.get("base") or {}
        return {"title": data.get("title") or "",
                "body": data.get("body") or "",
                "state": data.get("state") or "",
                "merged": bool(data.get("merged")),
                "head": (data.get("head") or {}).get("ref") or "",
                "fork_id": (base.get("repo_id")
                            or (base.get("repo") or {}).get("id") or 0),
                "head_sha": (data.get("head") or {}).get("sha") or ""}

    def pull_diff(self, owner: str, repo: str, index: int,
                  max_bytes: int) -> str:
        """The PR's raw unified diff (gitea's `.diff` endpoint) — a non-JSON
        sibling of _api with the same headers/timeout/no-bodies discipline.
        Reads max_bytes + 1 so overflow is detected exactly; the overflow error
        names sizes only, never content (the diff is adversarial input and the
        message may reach a client envelope)."""
        path = f"/repos/{owner}/{repo}/pulls/{index}.diff"
        req = urllib.request.Request(self._base + path, headers={
            "Authorization": f"token {self._token}",
        })
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT_S) as resp:
                raw = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            raise GiteaError(f"gitea GET {path} -> HTTP {e.code}") from None
        except urllib.error.URLError as e:
            raise GiteaError(f"gitea GET {path} unreachable: {e.reason}") from None
        except OSError as e:
            raise GiteaError(f"gitea GET {path} failed: {e}") from None
        except http.client.HTTPException as e:   # torn chunked body / bad status line
            raise GiteaError(
                f"gitea GET {path} failed: {type(e).__name__}") from None
        if len(raw) > max_bytes:
            raise GiteaError(
                f"gitea GET {path} -> diff exceeds the review cap "
                f"({max_bytes} bytes)")
        return raw.decode("utf-8", "replace")

    def commit_info(self, owner: str, repo: str, sha: str) -> dict:
        """One commit's metadata (subject + full message) for the commit-review
        header — the pull_info mold, fields picked by name. _COMMITS_QS keeps
        the read metadata-cheap (no diffstat/verification/files)."""
        data = self._api("GET", f"/repos/{owner}/{repo}/git/commits/{sha}"
                                f"?{_COMMITS_QS}")
        if not isinstance(data, dict):
            raise GiteaError(
                f"gitea GET commit {owner}/{repo}@{sha} -> no data")
        msg = (data.get("commit") or {}).get("message") or ""
        return {"subject": msg.splitlines()[0] if msg else "",
                "message": msg}

    def commit_diff(self, owner: str, repo: str, sha: str,
                    max_bytes: int) -> str:
        """One commit's raw unified diff (gitea's commit `.diff` endpoint) —
        the pull_diff shape verbatim: reads max_bytes + 1 so overflow is
        detected exactly; the overflow error names sizes only, never content
        (the diff is adversarial input and the message may reach a client
        envelope)."""
        path = f"/repos/{owner}/{repo}/git/commits/{sha}.diff"
        req = urllib.request.Request(self._base + path, headers={
            "Authorization": f"token {self._token}",
        })
        try:
            with urllib.request.urlopen(req, timeout=API_TIMEOUT_S) as resp:
                raw = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as e:
            raise GiteaError(f"gitea GET {path} -> HTTP {e.code}") from None
        except urllib.error.URLError as e:
            raise GiteaError(f"gitea GET {path} unreachable: {e.reason}") from None
        except OSError as e:
            raise GiteaError(f"gitea GET {path} failed: {e}") from None
        except http.client.HTTPException as e:   # torn chunked body / bad status line
            raise GiteaError(
                f"gitea GET {path} failed: {type(e).__name__}") from None
        if len(raw) > max_bytes:
            raise GiteaError(
                f"gitea GET {path} -> diff exceeds the review cap "
                f"({max_bytes} bytes)")
        return raw.decode("utf-8", "replace")

    def delete_repo(self, owner: str, repo: str) -> None:
        try:
            self._api("DELETE", f"/repos/{owner}/{repo}")
        except GiteaError:
            pass                                 # already gone — best-effort teardown

    # --- history (OK_BOX slice 3): organisation / repo / user primitives ---

    def get_login(self, username: str) -> str | None:
        """The STORED login of <username> (gitea matches names ignoring letter
        case, so the stored spelling is how a case variant is told apart), or
        None on a definitive 404. Anything else raises."""
        try:
            data = self._api("GET", f"/users/{username}")
        except GiteaError as e:
            if e.status == 404:
                return None
            raise
        return str((data or {}).get("login") or username) if isinstance(data, dict) \
            else username

    def org_state(self, name: str) -> str:
        """"org" | "user" (the name is taken by a plain user) | "absent"."""
        try:
            self._api("GET", f"/orgs/{name}")
            return "org"
        except GiteaError as e:
            if e.status != 404:
                raise
        return "user" if self.get_login(name) is not None else "absent"

    def create_private_org(self, name: str) -> None:
        self._api("POST", "/orgs", {"username": name, "visibility": "private"})

    # -- the image shelf (built images waiting to be published) -------------

    def ensure_images_org(self) -> None:
        """The private organisation built images live under, its read-only
        team and the operator's membership of it — checked at every use and
        created when missing, so an existing install and a restored older
        database both get them. An `rs-images` that does not carry RS's marker
        is someone else's and is refused, never adopted."""
        try:
            org = self._api("GET", f"/orgs/{IMAGES_ORG}")
        except GiteaError as e:
            if e.status != 404:
                raise
            try:
                self._api("POST", "/orgs", {
                    "username": IMAGES_ORG, "visibility": "private",
                    "description": IMAGES_ORG_MARKER})
            except GiteaError as e2:
                if e2.status != 422:
                    raise
                # The name is a user's, or a sibling's first use created the
                # organisation a moment ago: read again and accept only the
                # marker.
                try:
                    org = self._api("GET", f"/orgs/{IMAGES_ORG}")
                except GiteaError as e3:
                    if e3.status != 404:    # an outage is not a name collision
                        raise
                    org = None
                if not (isinstance(org, dict)
                        and org.get("description") == IMAGES_ORG_MARKER):
                    raise GiteaError(_images_org_collision(), status=422) from None
        else:
            if not (isinstance(org, dict)
                    and org.get("description") == IMAGES_ORG_MARKER):
                raise GiteaError(_images_org_collision(), status=409)
        pager = _ListPager(self, f"/orgs/{IMAGES_ORG}/teams", "id")
        pager.all()
        team = next((t for t in pager.rows if t.get("name") == IMAGES_TEAM), None)
        if team is None:
            team = self._api("POST", f"/orgs/{IMAGES_ORG}/teams", {
                "name": IMAGES_TEAM, "permission": "read",
                "units_map": {"repo.packages": "read"},
                "includes_all_repositories": False})
        if not (isinstance(team, dict) and isinstance(team.get("id"), int)):
            raise GiteaError("gitea returned no id for the image readers team")
        self._api("PUT", f"/teams/{team['id']}/members/{OPERATOR_USER}")

    def image_versions(self, name: "str | None" = None,
                       timeout: "float | None" = None) -> list[dict]:
        """Every stored version (a tag or a manifest checksum) of the image
        `name`, or of every image when `name` is None. Every page, each raising
        on failure; an absent organisation is an empty list. `timeout` bounds
        each page (the API default when None) — a page read passes the short
        status bound so it stays inside the webui's relay window."""
        pager = _ListPager(self, f"/packages/{IMAGES_ORG}?type=container", "id")
        try:
            pager.all(timeout)
        except GiteaError as e:
            if e.status == 404:
                return []
            raise
        return [r for r in pager.rows
                if isinstance(r.get("name"), str)
                and isinstance(r.get("version"), str)
                and (name is None or r["name"] == name)]

    def delete_image_versions(self, name: "str | None" = None,
                              keep: "frozenset[str]" = frozenset()) -> int:
        """Delete the versions image_versions(name) lists, except those named
        in `keep`. Returns how many were deleted; the first failure raises."""
        n = 0
        for row in self.image_versions(name):
            if row["version"] in keep:
                continue
            self._api("DELETE", "/packages/%s/container/%s/%s" % (
                IMAGES_ORG, urllib.parse.quote(row["name"], safe=""),
                urllib.parse.quote(row["version"], safe="")))
            n += 1
        return n

    def repo_info(self, owner: str, repo: str) -> dict | None:
        """The repo JSON, or None on a definitive 404 (strict otherwise)."""
        try:
            data = self._api("GET", f"/repos/{owner}/{repo}")
        except GiteaError as e:
            if e.status == 404:
                return None
            raise
        return data if isinstance(data, dict) else {}

    def create_org_repo(self, org: str, repo: str) -> None:
        """A PRIVATE repo under <org> (gitea's API creates PUBLIC repos by
        default — privacy is what keeps the shared read-only account out),
        empty, default branch `main`."""
        self._api("POST", f"/orgs/{org}/repos",
                  {"name": repo, "private": True, "default_branch": "main",
                   "auto_init": False})

    def set_archived(self, owner: str, repo: str, archived: bool) -> None:
        self._api("PATCH", f"/repos/{owner}/{repo}", {"archived": archived})

    def ensure_branch_protection(self, owner: str, repo: str, branch: str) -> None:
        """Protect <branch> against force-push and deletion (gitea's defaults
        for a rule: `enable_force_push` false, deletion blocked) while keeping
        normal pushes open to writers. Create-if-absent: an un-archived repo
        keeps its rule."""
        rules = self._api("GET", f"/repos/{owner}/{repo}/branch_protections") or []
        if any(isinstance(r, dict) and r.get("rule_name") == branch for r in rules):
            return
        self._api("POST", f"/repos/{owner}/{repo}/branch_protections",
                  {"rule_name": branch, "enable_push": True})

    def create_user_strict(self, username: str, password: str) -> None:
        """Create a user, REFUSING to adopt an existing one (create_user's
        idempotent skip would adopt a user someone else just made)."""
        self._api("POST", "/admin/users", {
            "username": username,
            "password": password,
            "email": consumer_email(username),
            "must_change_password": False,
        })

    def forbid_repo_creation(self, username: str) -> None:
        """max_repo_creation 0 (the admin edit needs login_name + source_id
        with it — measured). Forks still bypass the limit by gitea's default;
        the history leftover rule accounts for that."""
        self._api("PATCH", f"/admin/users/{username}",
                  {"login_name": username, "source_id": 0,
                   "max_repo_creation": 0})

    def delete_user(self, username: str) -> None:
        """Delete a user AND its repos (purge=true; gitea refuses to delete a
        user that still owns repos otherwise). RAISES — deliberately not the
        best-effort swallow the teardown helpers use: the sole caller
        (purge_consumer) exists to FREE a username, and a swallowed failure
        would report success while the name stays blocked, which is precisely
        the confusing state this surface was built to end."""
        self._api("DELETE", f"/admin/users/{username}?purge=true")


# --- bootstrap (first stand-up) ---------------------------------------------

def bootstrap_present() -> bool:
    return paths.gitea_admin_token_file().is_file()


def bootstrap_accounts(host_port: str, admin_password: str,
                       operator_password: str) -> None:
    """Create the admin + operator gitea accounts and capture their tokens.
    Idempotent: no-op once admin.token exists (the stale-token guard in
    rscore._provision_gitea catches a token-present-but-gitea-gone mismatch
    BEFORE this runs). Tokens are minted via the gitea CLI (`docker exec`) — the
    only way to obtain another user's token without that user's basic-auth."""
    if bootstrap_present():
        return
    # Admin: create + mint an all-scope token.
    _gitea_admin(["user", "create", "--username", ADMIN_USER,
                  "--password", admin_password, "--email", f"{ADMIN_USER}@rs.invalid",
                  "--admin", "--must-change-password=false"])
    admin_tok = _mint_token(ADMIN_USER, "all")
    _write_secret(paths.gitea_admin_token_file(), admin_tok)
    # Operator: create + mint a read-only token (fetch-side identity; per-fork
    # read grants are added at repo-add).
    _gitea_admin(["user", "create", "--username", OPERATOR_USER,
                  "--password", operator_password,
                  "--email", f"{OPERATOR_USER}@rs.invalid",
                  "--must-change-password=false"])
    op_tok = _mint_token(OPERATOR_USER, "read:repository")
    _write_secret(paths.gitea_operator_token_file(), op_tok)


def _mint_token(username: str, scopes: str) -> str:
    # Fixed token name: gitea rejects a duplicate name for one user, so a
    # deleted token FILE whose gitea-side "rs-dev" token still lives fails
    # re-mint. There is NO admin-side delete for another user's token (gitea
    # gates /users/{u}/tokens behind reqBasicAuth AS that user; Sudo does not
    # bypass it and the admin CLI has no delete subcommand), and consumer
    # retirement (destroy / box remove / detach) keeps the user — so nothing
    # clears it at retirement. That is why reusing a retired identity is
    # REFUSED early (retired_identity, checked by create/box_add/dev_attach)
    # and freeing the name means purging the whole user (purge_consumer — via a
    # Services-page row, `dev fork purge`, or mirror Remove, which purges the
    # fully retired owners of the forks it deletes): the callers keep this
    # function from ever meeting a surviving token.
    r = _gitea_admin(["user", "generate-access-token", "--username", username,
                      "--scopes", scopes, "--raw", "--token-name", "rs-dev"])
    if r.returncode != 0:
        # Never echo stderr verbatim — a mint failure detail is coarse.
        raise GiteaError(f"could not mint a gitea token for {username!r}")
    tok = (r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else ""
    if not tok:
        raise GiteaError(f"empty gitea token for {username!r}")
    return tok


def _write_consumer_token(project: str, user: str, token: str) -> None:
    paths.project_keys_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    _write_secret(consumer_token_path(project, user), token)


def mint_or_rotate_token(project: str, user: str) -> str:
    """Return a CONSUMER's gitea token, minting it (0600) if absent. The token
    is USER-scoped: a project consumer reuses one token across all its attached
    repos. Mint-if-absent (never rotate at wire/attach); the secret is written
    to a file, NOT returned into any result/report."""
    path = consumer_token_path(project, user)
    if path.is_file():
        val = path.read_text().strip()
        if val:
            return val
    tok = _mint_token(user, "write:repository,write:issue")
    _write_consumer_token(project, user, tok)
    return tok


def read_admin_token() -> str:
    if not paths.gitea_admin_token_file().is_file():
        raise GiteaError("gitea admin token missing (rs-gitea not bootstrapped)")
    return paths.gitea_admin_token_file().read_text().strip()


# --- repo lifecycle (composed sequences) ------------------------------------

def add_repo(host_port: str, url: str, repo: str, pat: str | None = None) -> None:
    """MIRROR-ONLY now: migrate + the host mirror-stamp (the 'added' floor).
    Consumer identities (user/fork/token) are minted per consumer at the point
    that needs an agent — provision_consumer, called by the dev-workflow create,
    the box dev path, and an explicit dev attach. Resumable: migrate is
    exists-checked upstream; re-stamping is a no-op. ``pat`` is the per-repo
    GitHub token (private source = bool(pat)); in memory for this call only."""
    # The whole add runs under the per-repo lock: a second add of the same
    # repo waits here, then finds the first's finished mirror and takes the
    # healthy resume path. Adds of different repos stay parallel.
    with _mirror_lock(repo):
        client = GiteaClient(api_base(host_port), read_admin_token())
        client.migrate_mirror(url, repo, pat)
        # The mirror's OWN units, set where the mirror is minted. migrate_mirror
        # early-returns on a healthy existing mirror, so THIS call — not the
        # migrate — is what heals an already-added mirror's units on a re-add.
        client.set_repo_features(ADMIN_USER, repo, MIRROR_FEATURES)
        paths.gitea_mirrors_dir().mkdir(parents=True, exist_ok=True)
        mirror_stamp_path(repo).write_text("")


# Live mirror reads. Named 'state'/'has' rather than a *_present name: beside
# the pure-file mirror_present these DO call gitea and DO raise, and a
# *_present sibling would read as "cheap bool, never raises". Both need a
# RUNNING gitea — the stamp check is not a liveness signal.


def mirror_state(host_port: str, repo: str) -> dict:
    """The mirror's {empty, default_branch} in one GET. `empty` is a legitimate
    state, not a fault: gitea treats a zero-commit GitHub source as a SUCCESSFUL
    migrate, and an empty repo has no branches at all — so a caller resolving a
    branch must check it FIRST (the branch route 404s on an empty repo, which
    would otherwise surface as 'no such branch')."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    data = client._api("GET", f"/repos/{ADMIN_USER}/{repo}")
    if not isinstance(data, dict):
        raise GiteaError(f"gitea GET repo {ADMIN_USER}/{repo} -> no data")
    return {"empty": bool(data.get("empty")),
            "default_branch": data.get("default_branch") or ""}


def mirror_has_branch(host_port: str, repo: str, branch: str) -> bool:
    """Does the mirror carry <branch>? Raises on anything but a definitive
    miss — see GiteaClient.branch_exists for why that matters here."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    return client.branch_exists(ADMIN_USER, repo, branch)


def provision_consumer(host_port: str, repo: str, project: str, user: str,
                       default_branch: str = "") -> None:
    """Create-or-reuse one consumer's identity for one repo: gitea user + a
    user-scoped token file + mirror read-grant + fork into the consumer
    namespace + operator read-grant on the fork (the universal-fetch valve) +
    the fork's issue channel. Every stage is exists-checked/idempotent (the
    add-repo resume discipline), so a re-run heals a fork that predates the
    feature block.

    ``default_branch`` (the resolved dev base, when the caller has one) is set
    on the FORK — never the mirror, whose default is GitHub's — so a PR opened
    by hand in the Gitea UI pre-selects the base every RS tool already names.
    A convenience, never a floor: any failure warns and continues, and a silent
    no-change (gitea 200s a branch the fork lacks) is detected by read-back."""
    import secrets as _secrets
    client = GiteaClient(api_base(host_port), read_admin_token())
    if client.create_user(user, _secrets.token_urlsafe(24)):
        # A key the project has for it is an earlier account's (a restore of an
        # older backup took that one away): dead, so it must not be reused.
        delete_consumer_token(project, user)
    # Writes the project's key. Directly after the user: a user without its
    # token file is refused as a retired identity, so a later step that fails
    # could otherwise never be tried again under the same name.
    mint_or_rotate_token(project, user)
    client.grant_read(ADMIN_USER, repo, user)     # consumer reads the private mirror
    client.fork_repo(ADMIN_USER, repo, user)      # fork into the consumer namespace
    client.grant_read(user, repo, OPERATOR_USER)  # operator reads the fork (fetch)
    # The fork's units MUST outlive a failure here: without the issue unit the
    # fork has no tracker and the human->agent channel is dead. So features +
    # the human's grant are STRICT; the watch is a notification nicety and warns.
    client.set_repo_features(user, repo, FORK_FEATURES)
    client.grant_collaborator(user, repo, ADMIN_USER, "admin")
    try:
        client.subscribe(user, repo)
    except GiteaError as e:
        print(f"warning: could not watch {user}/{repo} ({e})", file=sys.stderr)
    if default_branch:
        try:
            client.set_default_branch(user, repo, default_branch)
            got = client.default_branch(user, repo)
        except GiteaError as e:
            print(f"warning: could not set the default branch of {user}/{repo} "
                  f"to {default_branch!r} ({e}); PRs opened by hand in the "
                  f"Gitea tab will pre-select the fork's current default",
                  file=sys.stderr)
        else:
            if got != default_branch:
                print(f"warning: {user}/{repo} kept default branch {got!r} — "
                      f"it does not carry {default_branch!r} yet; PRs opened by "
                      f"hand in the Gitea tab will pre-select {got!r}",
                      file=sys.stderr)


def provision_local(host_port: str, repo: str, project: str, user: str) -> None:
    """provision_consumer's sibling for a local project (LOCAL_CLASS): gitea
    user + its token file + its own repository <user>/<repo> with one first
    commit + the repository's settings, the human's admin grant and the watch.
    No mirror, so no grant on one, no fork and no default branch to set; and
    NO operator read-grant: the fetch side never reads this repository. Every
    stage is exists-checked/idempotent, so a second run completes a first that
    stopped."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    if client.create_user(user, _random_password()):
        delete_consumer_token(project, user)    # dead, as in provision_consumer
    # Directly after the user, for provision_consumer's reason.
    mint_or_rotate_token(project, user)
    client.create_local_repo(user, repo)
    client.set_repo_features(user, repo, LOCAL_FEATURES)
    client.grant_collaborator(user, repo, ADMIN_USER, "admin")
    try:
        client.subscribe(user, repo)
    except GiteaError as e:
        print(f"warning: could not watch {user}/{repo} ({e})", file=sys.stderr)


def archive_fork(host_port: str, user: str, repo: str) -> None:
    """Read-only-freeze a retired consumer's fork (or a local project's
    repository) — history kept, never deleted. The gitea USER is deliberately
    kept inert until its mirror is removed (deleting a user PURGES its repos,
    including any other fork it holds; remove_repo purges the user only once its fork is gone and it owns
    nothing else). FULLY best-effort — an
    unbootstrapped/sick gitea, an already-archived or an absent fork are all
    no-ops (retirement paths must never die on this). Token cleanup is the
    CALLER's decision (a project consumer's token is shared across repos)."""
    try:
        client = GiteaClient(api_base(host_port), read_admin_token())
        client._api("PATCH", f"/repos/{user}/{repo}", {"archived": True})
    except GiteaError:
        pass


def _unlink_token(path: Path) -> None:
    """Remove one consumer's token, and the folder it is in once that is empty."""
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:                     # other consumers' tokens, or no folder
        pass


def delete_consumer_token(project: str, user: str) -> None:
    _unlink_token(consumer_token_path(project, user))


def delete_project_tokens(project: str) -> None:
    """Remove each key a destroyed project had, also one whose ledger row is gone
    (a restore of an older backup brings an older ledger)."""
    for path in sorted(paths.project_gitea_dir(project).glob("*.token")):
        _unlink_token(path)


def unclaimed_token_files(user: str) -> list[Path]:
    """The token files of an account no ledger row names, so that nothing says
    which project it was made for: found by their name."""
    return [p for p in paths.project_gitea_key_files() if p.name == f"{user}.token"]


def remove_leftover_keys() -> int:
    """Remove every key a deleted Gitea made, by name, and return how many: the
    projects', the readers', the operator's. The admin's goes last: it is what
    bootstrap_present reads, so a removal that stopped part way can be run again."""
    removed = 0
    for path in paths.project_gitea_key_files():
        _unlink_token(path)
        removed += 1
    for path in (paths.gitea_issue_reader_token_file(), paths.gitea_image_reader_token_file(),
                 paths.gitea_operator_token_file(), paths.gitea_admin_token_file()):
        if path.is_file():
            path.unlink()
            removed += 1
    return removed


def retired_identity(host_port: str, project: str, user: str) -> bool:
    """Is <user> a SURVIVING RETIREMENT — a gitea consumer whose token file
    <project> does not have? That pair is the exact precondition of the
    token-mint failure:
    retirement unlinks the file but never deletes the gitea user, whose
    fixed-name 'rs-dev' token then blocks the re-mint (see _mint_token). Callers
    (create / box_add / dev_attach) use this to REFUSE BEFORE any side effect,
    instead of dying deep in provisioning with a half-built project standing.

    STRICT by construction (user_exists_strict raises on anything but a
    definitive miss): a False here sends the caller on to provisioning, so an
    outage read as 'absent' would resurrect exactly the opaque failure this
    replaces. Read-only — no writes on any path."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    return (client.user_exists_strict(user)
            and not consumer_token_path(project, user).is_file())


def stored_login(host_port: str, user: str) -> str | None:
    """The STORED spelling of the gitea account that answers to <user>, or None
    when no account does (a definitive 404).

    Gitea resolves a user name ignoring letter case, so `agent-foo` answers
    for an existing `agent-Foo` — and every read keyed on the name
    (retired_identity's existence probe, user_repos) then reports on THAT
    account. The stored spelling is the only way to tell a case variant from
    the account itself: callers compare it to the name they derived. STRICT,
    like retired_identity: anything but a 404 raises, because a caller that
    misread an outage as 'not a variant' would point the operator at purging
    another project's live identity. Read-only."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    return client.get_login(user)


def user_repos(host_port: str, user: str, *, detail: bool = False) -> list[dict]:
    """Every repo <user> owns: [{repo, archived}] — the STRICT enumeration, a
    GiteaError PROPAGATES.

    Sibling of consumer_forks, and the posture is the point: this one backs a
    DESTRUCTIVE gate (dev_purge_consumer refuses when any of the identity's
    forks is still live), so a []-on-error form would read an unverifiable
    gitea as 'this identity owns nothing' and wave the purge through. Fail
    closed; never add a best-effort wrapper for a gate to call.

    An ABSENT user maps to [] rather than raising — a purge of something already
    gone is a no-op success, not an error (see purge_consumer).

    Every page is read (gitea answers at most one clamped page per call): a
    repo beyond the first page that went unseen would make "no live fork" an
    artefact of pagination — fail-OPEN in the delete direction. Each page
    RAISES on failure, so a failing page never yields a partial list."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    # Keyed on id, unique across owners (the list_repos precedent).
    pager = _ListPager(client, f"/users/{user}/repos", "id")
    try:
        pager.all(STATUS_TIMEOUT_S)
    except GiteaError as e:
        if e.status == 404:
            return []
        raise
    out = []
    for r in pager.rows:
        if not isinstance(r, dict):
            continue
        row = {"repo": r.get("name") or "", "archived": bool(r.get("archived"))}
        if detail:
            # Fork lineage, for the history box's leftover rule (a box user may
            # own forks of its own notes repo — measured — and nothing else).
            parent = r.get("parent") if isinstance(r.get("parent"), dict) else {}
            row["fork"] = bool(r.get("fork"))
            row["parent"] = str(parent.get("full_name") or "")
        out.append(row)
    return out


def purge_consumer(host_port: str, user: str) -> list[str]:
    """Delete a consumer identity outright: the gitea USER and every repo it
    owns, plus its host token file. Returns the repo names deleted.

    ⚠ USER-SCOPED: this deletes EVERY fork the identity owns, on every repo —
    callers that surface it from a repo-scoped UI must say so.

    Carries NO fork-state gate, deliberately. Its callers need different
    things and each gates at its own entry point with the proof the others
    cannot hold: RECOVERY (dev_purge_consumer) lets an operator name an
    arbitrary user, so it fails closed on both the ledger and a live fork
    BEFORE calling this; MIRROR REMOVE (remove_repo → _purge_retired_owner)
    reaches only the owners of forks the verb's live-fork gate proved archived,
    and gates on the ledger + owns-nothing-else itself; a purge-at-RETIREMENT
    (destroy / box remove — pending B53, today those archive) would purge forks
    that are still LIVE, its proof of ownership being the ledger entry it is
    about to prune. Putting the archived-only check in here would make that
    last path structurally impossible.

    The prefix floor stays HERE as well as in the request validator: this is the
    function holding the delete, and 'operator' / 'sandbox-admin' match the
    username shape while owning zero (resp. unarchived) repos.

    Idempotent: an absent user is a no-op success. Ordering is load-bearing —
    delete_user RAISES now, so a failure leaves the token file in place rather
    than stranding a live gitea identity with no host record of it."""
    if not user.startswith(AGENT_USER_PREFIX):
        raise GiteaError(
            f"refusing to purge {user!r}: only dev-lane agent identities "
            f"({AGENT_USER_PREFIX}*) can be purged")
    client = GiteaClient(api_base(host_port), read_admin_token())
    if not client.user_exists_strict(user):
        return []                                  # already gone — no-op success
    repos = [r["repo"] for r in user_repos(host_port, user) if r["repo"]]
    client.delete_user(user)
    for path in unclaimed_token_files(user):
        _unlink_token(path)
    return repos


def _purge_retired_owner(host_port: str, owner: str) -> bool:
    """Mirror Remove's per-owner purge, run AFTER the owner's fork on the
    removed mirror is deleted and AFTER the ledger gate (G1 in remove_repo)
    passed. Decides whether the owner is FULLY retired — owns nothing else in
    gitea — and if so deletes its user (purge_consumer). WARN-and-continue on
    every arm: this runs inside remove_repo's cascade and must never abort the
    mirror delete.

    G2 reads LIVE state (user_repos, strict), not the ledger: a repo the owner
    still holds may be a live orphan fork of another mirror, an archived fork
    listed on that mirror's Services-page card, or a hand-made repo — none
    of which mirror Remove was asked to delete, and deleting the user would
    purge them all. The owner is then KEPT, and the warning names both browser
    remedies (its repo card, or Site Administration in the Gitea tab) without
    promising a card that a non-fork or a live orphan does not have.

    Returns True when the user is GONE NOW: purge_consumer returns [] both for
    'deleted' and for 'already absent', and the only way to meet the second is
    an owner enumerated seconds earlier vanishing mid-cascade — accepted
    without a probe; the caller reports the name as purged either way."""
    try:
        owned = user_repos(host_port, owner)
    except GiteaError as e:
        print(f"warning: could not verify what {owner!r} owns ({e}); left in "
              f"Gitea — delete the user under Site Administration in the Gitea "
              f"tab", file=sys.stderr)
        return False
    names = sorted(r["repo"] for r in owned if r.get("repo"))
    if names:
        print(f"warning: kept {owner!r}: it also owns {', '.join(names)} — "
              f"purge it from that repo's card on the Services page if that "
              f"is an archived fork, or delete the user under Site "
              f"Administration in the Gitea tab", file=sys.stderr)
        return False
    try:
        purge_consumer(host_port, owner)
    except GiteaError as e:
        print(f"warning: could not delete {owner!r} ({e}); left in Gitea — "
              f"delete the user under Site Administration in the Gitea tab",
              file=sys.stderr)
        return False
    return True


def remove_repo(host_port: str, repo: str) -> list[str]:
    """Delete the mirror + best-effort every consumer FORK on it, and purge the
    gitea USER (+ host token) of every fork owner that is FULLY RETIRED: no
    attachment-ledger row names it anywhere (G1, a file read) and it owns
    nothing else once its fork is gone (G2, live state). An owner some project
    still records — the B53 truncation collision, two consumers on one gitea
    username — keeps BOTH its token and its user; an
    owner that owns anything else keeps its user (its token goes: this fork's
    retirement already ended the token's use). WARN-and-continue on every
    cascade arm: a fork that survives, an enumeration failure, or a refused
    user delete prints the manual-cleanup remedy instead of failing silently or
    aborting the mirror delete. Cleans the mirror stamp + the active-fork
    entry. Returns the users purged (the names freed for reuse).

    Why the user goes with the fork: a retired identity is visible on the
    Services page ONLY through an archived fork it owns, so deleting the
    fork while keeping the user used to leave an invisible identity that still
    blocked its project or box name (B52's normal-flow source)."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    # The STRICT enumeration under this lane's own posture: warn-and-continue
    # (NOT list_forks, whose []-on-error would silently skip the cascade).
    try:
        forks = consumer_forks(host_port, repo)
    except GiteaError as e:
        forks = []
        print(f"warning: could not enumerate {repo!r}'s consumer forks ({e}); "
              f"delete any leftover agent-* forks in the gitea UI",
              file=sys.stderr)
    purged: list[str] = []
    for f in forks:
        owner = f["user"]
        # 1. The fork on THIS mirror goes regardless of what follows (the verb's
        #    live-fork gate already guarantees it is archived).
        deleted = True
        try:
            client._api("DELETE", f"/repos/{owner}/{repo}")
        except GiteaError as e:
            deleted = False
            print(f"warning: could not delete fork {owner}/{repo} ({e}); "
                  f"delete it manually in the gitea UI", file=sys.stderr)
        # 2. G1 — the ledger, BEFORE the token unlink: an owner any project
        #    still records has its token file there, so unlinking it here would
        #    break that project at its next recreate. Reads `user`, never
        #    project/repo: this repo's
        #    rows were already refused by the verb's attached_projects gate, so
        #    a hit is a row for ANOTHER repo — the collision case.
        named = sorted({e["project"] for e in load_attachments()
                        if e.get("user") == owner and e.get("project")})
        if named:
            print(f"warning: kept {owner!r}: still recorded for "
                  f"{', '.join(named)} — its token and Gitea user stay",
                  file=sys.stderr)
            continue
        # 3. Nothing records the owner: its token file has no user left.
        for path in unclaimed_token_files(owner):
            _unlink_token(path)
        # 4. A fork that survived the delete would 422 the user delete
        #    (ErrUserOwnRepos); the warning above already names the remedy.
        if not deleted:
            continue
        # 5. G2 + the purge.
        if _purge_retired_owner(host_port, owner):
            purged.append(owner)
    client.delete_repo(ADMIN_USER, repo)
    try:
        mirror_stamp_path(repo).unlink()
    except FileNotFoundError:
        pass
    active = load_active_forks()
    if repo in active:
        del active[repo]
        save_active_forks(active)
    # The rs-fetch visibility preference goes with the repo, exactly as the
    # active-fork entry above does. Without this, removing a HIDDEN repo and
    # later re-adding it under the same name (the documented way to refresh a
    # private repo's PAT) brings the mirror back already hidden, with nothing
    # on screen to explain why — and the "new repos are visible" default would
    # be false for the one case where it matters most.
    prefs = load_fetch_prefs()
    if repo in prefs:
        del prefs[repo]
        save_fetch_prefs(prefs)
    # The remembered Dockerfile path goes with the repo for the same reason.
    set_image_dockerfile(repo, None)
    return purged


def list_repos(host_port: str, timeout: "float | None" = None) -> list[dict]:
    """The mirrors: every repo sandbox-admin owns, read from that account's own
    repo list and paged to the end (one request below LIST_PAGE_SIZE mirrors),
    no per-repo fan-out.

    Not the global `repos/search`: gitea answers it with at most one clamped
    page (50 rows, ordered by name) over EVERY account's repos, and consumer
    forks (archived ones are never deleted), notes repos and other accounts'
    repos fill that window, so mirrors dropped off the list in silence.

    Every page is a read that RAISES on failure, so a failing page never yields
    a partial list: the callers keep their enumeration page-fatal. An
    ABSENT admin account owns nothing and maps to [] (as user_repos does).
    `timeout` bounds each page read (None: API_TIMEOUT_S). `source` is the
    GitHub 'owner/repo' (repo_source), None when it is not one."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    # Keyed on id, which is unique across owners (a name is unique only per
    # owner), so the pager's de-dup stays sound even for a misrouted reply.
    pager = _ListPager(client, f"/users/{ADMIN_USER}/repos", "id")
    try:
        pager.all(timeout)
    except GiteaError as e:
        if e.status == 404:
            return []
        raise
    out = []
    for r in pager.rows:
        # Defensive: the route lists only that owner's repos (measured); the
        # filter keeps a misrouted reply from surfacing someone else's repo.
        owner = (r.get("owner") or {}).get("login")
        if owner == ADMIN_USER:
            out.append({"repo": r.get("name"), "mirror": bool(r.get("mirror")),
                        "private": bool(r.get("private")),
                        "source": repo_source(r.get("original_url"))})
    return out


def sync_repo(host_port: str, repo: str) -> None:
    GiteaClient(api_base(host_port), read_admin_token()).trigger_sync(repo)


# --- consumer forks + the active-fork map ------------------------------------

def consumer_forks(host_port: str, repo: str,
                   timeout: float = STATUS_TIMEOUT_S) -> list[dict]:
    """The mirror's consumer forks: [{user, archived, created_at}] — the STRICT
    enumeration: a GiteaError PROPAGATES. Only agent-prefixed owners count (a
    manual human fork is not a consumer).

    This is the single enumeration body; its callers pick the failure posture,
    and the posture is the whole point:
      * A destructive GATE (rscore.dev_repo_remove) must FAIL CLOSED — it calls
        this and refuses when it raises. Reading a sick gitea as "no forks" would
        mean "safe to delete the mirror and every fork on it".
      * A STATUS read degrades to empty (list_forks).
      * The delete CASCADE warns and continues (remove_repo).

    Every page is read, each RAISING on failure (never a partial list): a live
    fork beyond gitea's first page must not read as "no live forks". `timeout`
    bounds each page read.
    """
    client = GiteaClient(api_base(host_port), read_admin_token())
    pager = _ListPager(client, f"/repos/{ADMIN_USER}/{repo}/forks", "id")
    pager.all(timeout)
    out = []
    for f in pager.rows:
        if not isinstance(f, dict):
            continue
        owner = (f.get("owner") or {}).get("login") or ""
        if owner.startswith(AGENT_USER_PREFIX):
            out.append({"user": owner,
                        "archived": bool(f.get("archived")),
                        "created_at": f.get("created_at") or ""})
    return out


def list_forks(host_port: str, repo: str) -> list[dict]:
    """The best-effort posture over consumer_forks: a sick gitea → empty list,
    so a STATUS read degrades to a no-fork view instead of failing the page.
    NEVER use this to gate a destructive action — it fails OPEN by design."""
    try:
        return consumer_forks(host_port, repo)
    except GiteaError:
        return []


def load_active_forks() -> dict:
    if not paths.gitea_active_forks_file().is_file():
        return {}
    try:
        data = json.loads(paths.gitea_active_forks_file().read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_active_forks(entries: dict) -> None:
    paths.gitea_dir().mkdir(parents=True, exist_ok=True)
    tmp = paths.gitea_active_forks_file().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2, sort_keys=True))
    tmp.replace(paths.gitea_active_forks_file())


def load_fetch_prefs() -> dict:
    """The {repo: bool} rs-fetch visibility map. TOLERANT by design (the
    load_active_forks posture): absent, unreadable or malformed all read as "no
    preferences recorded" rather than raising — this is consulted on every
    Services-page read, and a corrupt preference file must never take the
    page down. Its worst case is that everything shows, which is the default."""
    if not paths.gitea_fetch_prefs_file().is_file():
        return {}
    try:
        data = json.loads(paths.gitea_fetch_prefs_file().read_text())
    except (json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def save_fetch_prefs(entries: dict) -> None:
    paths.gitea_dir().mkdir(parents=True, exist_ok=True)
    tmp = paths.gitea_fetch_prefs_file().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2, sort_keys=True))
    tmp.replace(paths.gitea_fetch_prefs_file())


def fetch_enabled(repo: str) -> bool:
    """Is `repo` shown on the webui's rs-fetch lists? Default TRUE — a repo with
    no recorded preference is visible, so a newly mirrored repo needs no write to
    appear and a deleted preference file restores the default everywhere."""
    return bool(load_fetch_prefs().get(repo, True))


def set_fetch_enabled(repo: str, enabled: bool) -> None:
    """Record the preference. The explicit True is STORED rather than the key
    deleted: the write stays idempotent and the file says what was chosen."""
    prefs = load_fetch_prefs()
    prefs[repo] = bool(enabled)
    save_fetch_prefs(prefs)


def resolve_active_fork(repo: str, forks: list[dict]) -> str:
    """PURE resolution over an already-fetched forks list (unit-testable):
    the explicit map entry if it names a LIVE fork, else the single live fork,
    else the most recently created live fork (gitea `created_at` — the pinned
    recency source), else ''. Archived forks are never active."""
    live = [f for f in forks if not f.get("archived")]
    explicit = load_active_forks().get(repo)
    if explicit and any(f.get("user") == explicit for f in live):
        return explicit
    if len(live) == 1:
        return live[0].get("user") or ""
    if live:
        return max(live, key=lambda f: f.get("created_at") or "").get("user") or ""
    return ""


def active_fork_for(host_port: str, repo: str) -> str:
    """Fetch + resolve. '' when the repo has no live consumer fork."""
    return resolve_active_fork(repo, list_forks(host_port, repo))


def _count_or_none(value: Any) -> "int | None":
    """A gitea counter as an int, or None when it is absent or not a number.
    None and 0 mean different things on the Services surfaces — "not known"
    vs "none open" — so a missing counter must never collapse into a zero."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _total_count(headers: dict) -> "int | None":
    """X-Total-Count as a non-negative int, or None when it is absent or not a
    number. Never raises: on a list read the header only steers paging, and a
    missing one falls back to the short-page rule."""
    raw = headers.get("x-total-count")
    try:
        n = int(raw) if isinstance(raw, str) else -1
    except ValueError:
        n = -1
    return n if n >= 0 else None


class _ListPager:
    """One gitea list read (repo_status's PR and branch lists, list_repos),
    paged LIST_PAGE_SIZE rows at a time.

    Two phases, so repo_status can read BOTH lists' first pages before either
    list's continuation: first() is one of the per-call-bounded reads and
    raises like one (row-level degradation, B37); rest() spends only what is
    left of the caller's deadline and never raises — a later page that fails or
    finds the budget spent stops the list with the rows already read, and
    total() lets the card say how many are missing.

    The list is finished when the rows read reach X-Total-Count, when a page
    without a usable count comes back short, when a page is empty or not a list,
    or when a page adds no new row (de-duplicated by `key`) — the last rule ends
    a server that repeats a page even with a frozen clock.

    all() is the third entry point, for an enumeration with no deadline of its
    own (list_repos, and the destructive gates' user_repos and consumer_forks):
    every page, each raising on failure."""

    def __init__(self, client: "GiteaClient", path: str, key: str) -> None:
        self._client = client
        self._path = path
        self._sep = "&" if "?" in path else "?"
        self._key = key
        self._seen: set = set()
        self._page = 0
        self._header_total: "int | None" = None
        self.rows: list[dict] = []
        self.done = False

    def _read(self, timeout: "float | None") -> None:
        self._page += 1
        headers: dict = {}
        body = self._client._api(
            "GET", f"{self._path}{self._sep}limit={LIST_PAGE_SIZE}"
                   f"&page={self._page}",
            timeout=timeout, headers_out=headers)
        n = _total_count(headers)
        if n is not None:
            self._header_total = n
        if not isinstance(body, list) or not body:
            self.done = True
            return
        added = 0
        for row in body:
            if not isinstance(row, dict):
                continue
            k = row.get(self._key)
            k = k if isinstance(k, (str, int)) else repr(k)
            if k in self._seen:
                continue
            self._seen.add(k)
            self.rows.append(row)
            added += 1
        if not added:
            self.done = True
        elif self._header_total is not None:
            self.done = len(self.rows) >= self._header_total
        else:
            self.done = len(body) < LIST_PAGE_SIZE

    def first(self) -> None:
        self._read(STATUS_TIMEOUT_S)

    def all(self, timeout: "float | None" = None) -> None:
        """Every page, each a per-call-bounded read that RAISES on failure, so
        a failing page never yields a partial list. `timeout` bounds each page
        read (None: the client's default API_TIMEOUT_S — list_repos's bound;
        user_repos and consumer_forks pass STATUS_TIMEOUT_S, the bound their
        single read had before, which repo_status's budget assumes). Always
        ends: each read either finishes the list or adds at least one new row,
        and a page adding none finishes it."""
        while not self.done:
            self._read(timeout)

    def rest(self, deadline_at: float) -> None:
        while not self.done:
            # Checked BEFORE the call: urlopen raises ValueError on a negative
            # timeout and misreads 0 (the _Deadline reason).
            left = deadline_at - _monotonic()
            if left <= 0:
                return
            try:
                self._read(min(STATUS_TIMEOUT_S, left))
            except GiteaError:
                return

    def total(self) -> "int | None":
        """Gitea's count when it sent one; else the rows read when the list
        finished; else None — stopped early with the size unknown."""
        if self._header_total is not None:
            return self._header_total
        return len(self.rows) if self.done else None


def repo_status(host_port: str, repo: str) -> dict:
    """Per-repo Services-page status: mirror sync time + the ACTIVE fork's
    open PRs + branches (multi-fork reads are steered by the active-fork map —
    the deliberate simplification; no cross-fork aggregation), plus the forks
    list + active marker for the Management dropdown, plus `upstream` — where
    the active fork's recorded base stands against the mirror (upstream_sync;
    None when unknown). Both lists are PAGED to the end (_ListPager), and
    `prs_total` / `branches_total` carry how many gitea says exist (None when a
    list stopped early with no count) so the card can say what did not load.
    STATUS_TIMEOUT_S-bounded GETs inside one REPO_STATUS_BUDGET_S; fields are
    picked by NAME, so no secret can enter the result."""
    # Taken at entry: the list continuation pages and the upstream-sync
    # decoration below spend only what the reads before them leave of
    # REPO_STATUS_BUDGET_S.
    deadline_at = _monotonic() + REPO_STATUS_BUDGET_S
    client = GiteaClient(api_base(host_port), read_admin_token())
    forks = list_forks(host_port, repo)
    active = resolve_active_fork(repo, forks)
    info = client._api("GET", f"/repos/{ADMIN_USER}/{repo}",
                       timeout=STATUS_TIMEOUT_S) or {}
    prs_raw, branches_raw = [], []
    # A fork-less or empty repo's lists are complete and empty, not unknown.
    prs_total: "int | None" = 0
    branches_total: "int | None" = 0
    fork_empty = False
    # The ACTIVE fork's own gitea repo id — what a review verdict is filed
    # under, so the badge feed can tell this fork's PR #N from another
    # consumer's (or from a purged predecessor's, which gets a NEW id).
    active_id = 0
    # Gitea's own maintained counters on the ACTIVE FORK — None (not 0) when
    # there is no live consumer fork. See the field-picking block below.
    open_issues = open_prs = None
    if active:
        # The ACTIVE FORK's own info decides emptiness — the MIRROR's does
        # not suffice (a synced mirror + an agent that never pushed leaves
        # the fork empty). Gitea 404s the pulls list (and most repo
        # sub-APIs) on an EMPTY repo, and an empty fork is a NORMAL state: a
        # zero-commit GitHub source migrates "successfully" as empty (the
        # migrate_mirror stub-heal quirk) and its fork is born empty, as is
        # any fresh consumer fork before the agent's first push. So the
        # 404-prone GETs are SKIPPED, not attempted-and-tolerated (B37).
        fork_info = client._api("GET", f"/repos/{active}/{repo}",
                                timeout=STATUS_TIMEOUT_S) or {}
        fork_empty = bool(fork_info.get("empty"))
        active_id = fork_info.get("id") or 0
        # FREE: read off the fork info this call already made. `open_issues_count`
        # and `open_pr_counter` are DISJOINT on the repo JSON (measured on gitea
        # 1.25.1: filing an issue moved the first and left the second alone), so
        # this is not the issues API's "a list of issues also contains PRs"
        # behaviour. Read from the FORK, never the mirror: the mirror's issue unit
        # is off at migrate time and it has no pulls unit, so its counters are
        # structurally zero — reporting them would claim "0 issues, 0 PRs" about a
        # repo nobody has ever worked, which is exactly the state a reader needs to
        # be able to tell apart from a quiet one.
        open_issues = _count_or_none(fork_info.get("open_issues_count"))
        open_prs = _count_or_none(fork_info.get("open_pr_counter"))
        if not fork_empty:
            # Gitea pages both lists (30 rows by default, 50 at most), so one
            # read showed only the first page — on a busy fork that hid the
            # base branch (it sorts after every agent/ branch). Both FIRST
            # pages are read before either continuation, so the per-call
            # bounded reads are exactly the ones above; the branch list
            # continues first, because a missing base branch costs the most.
            pulls = _ListPager(client, f"/repos/{active}/{repo}/pulls?state=open",
                               "number")
            heads = _ListPager(client, f"/repos/{active}/{repo}/branches",
                               "name")
            pulls.first()
            heads.first()
            heads.rest(deadline_at)
            pulls.rest(deadline_at)
            prs_raw, branches_raw = pulls.rows, heads.rows
            prs_total, branches_total = pulls.total(), heads.total()
    prs = []
    for p in prs_raw if isinstance(prs_raw, list) else []:
        if not isinstance(p, dict):
            continue
        prs.append({"number": p.get("number"),
                    "title": p.get("title") or "",
                    "head": (p.get("head") or {}).get("ref") or "",
                    "sha": (p.get("head") or {}).get("sha") or "",
                    "user": (p.get("user") or {}).get("login") or "",
                    "updated_at": p.get("updated_at") or ""})
    branches = []
    for b in branches_raw if isinstance(branches_raw, list) else []:
        if not isinstance(b, dict):
            continue
        branches.append({
            "name": b.get("name") or "",
            "committed_at": (b.get("commit") or {}).get("timestamp") or ""})
    # Where the active fork's recorded base stands against upstream — the
    # card's sync sentence. A DECORATION on a row that has already loaded: any
    # failure, including a spent budget, is None (no sentence), never a lost
    # row. No ledger entry (or no branch) means no extra gitea call at all.
    upstream = None
    if active and not fork_empty:
        base = recorded_base_branch(repo, active)
        if base:
            try:
                upstream = upstream_sync(client, active, repo, base,
                                         deadline_at)
            except GiteaError:
                upstream = None
    return {"repo": repo,
            "private": bool(info.get("private")),
            # The GitHub repo the mirror was made from (the rs-sync button's
            # target); read off the mirror info above, no extra call.
            "source": repo_source(info.get("original_url")),
            "mirror_synced_at": (info.get("mirror_updated")
                                 or info.get("updated_at") or ""),
            "forks": forks,
            "active": active,
            "active_id": active_id,
            "empty": fork_empty,
            "open_issues": open_issues,
            "open_prs": open_prs,
            "prs": prs,
            "prs_total": prs_total,
            "branches": branches,
            "branches_total": branches_total,
            "upstream": upstream}


# --- per-row commit lists (the Services-page dropdowns) --------------------

def _require_active_fork(host_port: str, repo: str) -> str:
    """The active fork or a RAISE — the commit reads are row-level: the page
    only renders PR/branch rows when a fork exists, so reaching them with no
    live fork is abnormal and deserves a loud error, not an empty dropdown."""
    active = active_fork_for(host_port, repo)
    if not active:
        raise GiteaError(f"no live agent fork for {repo!r} (add a dev "
                         f"project/box on it first)")
    return active


def _commit_rows(raw: Any, limit: int) -> tuple[list[dict], bool]:
    """Field-picked commit rows, NEWEST-FIRST as displayed — gitea's own order,
    kept (the dropdown renders newest at the top and pages older downward, so
    the fetch WALK runs bottom-up). Picked by NAME so nothing unexpected can
    enter the result. has_more means a FULL page came back, so another page may
    exist — measured against the page gitea actually returned."""
    rows = []
    for c in raw if isinstance(raw, list) else []:
        if not isinstance(c, dict):
            continue
        commit = c.get("commit") or {}
        msg = commit.get("message") or ""
        rows.append({"sha": c.get("sha") or "",
                     "subject": msg.splitlines()[0] if msg else "",
                     "date": ((commit.get("committer") or {}).get("date")
                              or (commit.get("author") or {}).get("date")
                              or "")})
    has_more = len(rows) >= limit
    return rows, has_more


# Both commit endpoints compute per-commit diffstats by default; the dropdown
# needs none of that on the broker's serial accept thread — these toggles make
# the reads metadata-cheap.
_COMMITS_QS = "stat=false&verification=false&files=false"


def own_commits(commits: list, pulls: list, pr: int) -> list:
    """PR `pr`'s own commits out of Gitea's list (newest first): those before
    the first one that is another landed PR's head. When two PRs land close
    together Gitea keeps the second one's old merge base, and its list runs on
    into the commits of the one that landed before it."""
    heads = {(p.get("head") or {}).get("sha") for p in pulls
             if isinstance(p, dict) and p.get("merged") and p.get("number") != pr}
    for i, c in enumerate(commits):
        if isinstance(c, dict) and c.get("sha") in heads:
            return commits[:i]
    return commits


def pr_commits(host_port: str, repo: str, pr: int,
               page: int = 1) -> tuple[list[dict], bool]:
    """One PAGE of a PR's own commits on the ACTIVE fork, newest-first:
    (rows, has_more). `page` is 1-based; a page past the end returns []. A page
    cut by own_commits comes back short, so has_more is False and a caller
    walking the pages in order stops there."""
    active = _require_active_fork(host_port, repo)
    client = GiteaClient(api_base(host_port), read_admin_token())
    raw = client._api(
        "GET", f"/repos/{active}/{repo}/pulls/{pr}/commits"
               f"?page={page}&limit={COMMITS_PAGE_SIZE}&{_COMMITS_QS}") or []
    pulls = _ListPager(client, f"/repos/{active}/{repo}/pulls?state=closed", "number")
    pulls.all(STATUS_TIMEOUT_S)
    return _commit_rows(own_commits(raw, pulls.rows, pr), COMMITS_PAGE_SIZE)


def branch_commits(host_port: str, repo: str, branch: str,
                   page: int = 1) -> tuple[list[dict], bool]:
    """One PAGE of a branch's commits on the ACTIVE fork, newest-first:
    (rows, has_more). `page` is 1-based; a page past the end returns [].
    The branch name is the first client-supplied FREE-TEXT value to reach this
    client's URL builder (every other path piece is regex-validated or
    gitea-sourced), so it is URL-quoted — `&`/`#`/`?` are all legal in git ref
    names and would otherwise corrupt the query."""
    active = _require_active_fork(host_port, repo)
    client = GiteaClient(api_base(host_port), read_admin_token())
    raw = client._api(
        "GET", f"/repos/{active}/{repo}/commits"
               f"?sha={urllib.parse.quote(branch, safe='')}"
               f"&page={page}&limit={COMMITS_PAGE_SIZE}&{_COMMITS_QS}") or []
    return _commit_rows(raw, COMMITS_PAGE_SIZE)


def mirror_branch_head(host_port: str, repo: str, branch: str) -> str:
    """The MIRROR's head sha for <branch>, or "" when the mirror has no branch
    of that name. The Fetch-tab dropdown's boundary marker: everything newer
    than this sha in the fork's list is work the human's repo does not carry.

    EXACT ON A LINEAR BRANCH, which is what a consumer fork has: FORK_FEATURES
    bans the merge-commit producers repo-side and the dev instructions merge
    upstream fast-forward-only, so same-sha implies same transitive ancestry
    and "this commit and everything below it are in the mirror" holds. Those
    are PR-merge settings plus instruction, not branch protection — a locally
    merged commit pushed straight to the base branch would make the marker
    UNDER-report (rows below it not yet in the mirror). It can never
    over-report, because a divider is only drawn on an exact sha hit.

    STATUS_TIMEOUT_S, not branch_commits' default API_TIMEOUT_S: this is a
    decoration on a list that has already loaded, and it must not out-wait the
    data it decorates.

    404 -> "" (the ordinary "no counterpart upstream" case); every other error
    RAISES, the branch_exists split — the caller decides how to degrade. The
    branch is a path segment against gitea's wildcard branches route, so it is
    quoted with safe='/' (a `feature/foo` name must keep its slash); contrast
    branch_commits, where the branch is a query VALUE and safe='' is right."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    try:
        resp = client._api(
            "GET", f"/repos/{ADMIN_USER}/{repo}/branches/"
                   f"{urllib.parse.quote(branch, safe='/')}",
            timeout=STATUS_TIMEOUT_S)
    except GiteaError as e:
        if e.status == 404:
            return ""
        raise
    # _api returns None on an empty or unparseable body, so the strict guard
    # (pull_info/mirror_info's shape) is what keeps a malformed 200 inside the
    # GiteaError channel instead of raising AttributeError past the broker's
    # catch set — an escape there truncates the reply with no envelope.
    if not isinstance(resp, dict):
        raise GiteaError(f"gitea GET branch {ADMIN_USER}/{repo}@{branch} "
                         f"-> no data")
    commit = resp.get("commit") or {}
    # `id` is the PayloadCommit sha field (the same object repo_status reads
    # `timestamp` off); the `sha` fallback costs one `or` and cannot invent a
    # wrong divider — an unexpected value simply matches no row — while a
    # silently-renamed field would otherwise mean "no divider, ever".
    return commit.get("id") or commit.get("sha") or ""


# --- the agent's base against upstream (the Fetch card's sync sentence) -------
#
# Where the agent fork's base branch stands against the same branch on the
# mirror. Measured on gitea 1.25.1 — and the obvious tool is NOT usable: the
# compare endpoint with a cross-repo head resolves commits only in the BASE
# repo's own object store, so once upstream gains a commit the fork has never
# seen it answers 500 "bad object" (and the mirror-side form is refused: a
# mirror has no pulls unit). What works is counting inside ONE store that holds
# both heads: `commits?sha=A&not=B` reports, in X-Total-Count, exactly how many
# commits are reachable from A and not from B (exact past the 50-row clamp,
# correct across merges). A store holding neither head of the other side IS
# divergence, exactly: a fork head absent from the mirror's store cannot be
# reachable from the mirror head, and vice versa.

# The clock the budget reads — a module seam so a test can advance it
# (patching time.monotonic would patch the global time module).
_monotonic = time.monotonic

# A full commit id: sha1 or sha256 object format. Checked before a sha from a
# response is interpolated into a path or a query.
_SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class _Deadline:
    """The remainder of a caller's wall-time budget, handed out per call.

    The check happens HERE, before _api: urlopen raises ValueError on a negative
    timeout (outside the GiteaError channel) and misreads 0 as unreachable."""

    def __init__(self, at: float) -> None:
        self.at = at

    def timeout(self, what: str) -> float:
        left = self.at - _monotonic()
        if left <= 0:
            raise GiteaError(f"upstream sync: time budget spent before {what}")
        return min(STATUS_TIMEOUT_S, left)


def recorded_base_branch(repo: str, user: str) -> str:
    """The base branch the ledger records for <user>'s consumer of <repo> — the
    branch its sync and rs-land target (GITEA_BRANCH, {{BASE_BRANCH}}). NOT the
    fork's default_branch: that is a best-effort copy set warn-and-continue at
    provision, which the agent can change, so comparing it could report a
    branch nobody syncs. "" when there is no entry, or the entries disagree —
    no sentence beats a sentence about the wrong branch."""
    values = [e.get("branch") for e in load_attachments()
              if isinstance(e, dict) and e.get("repo") == repo
              and e.get("user") == user]
    if not values or not all(isinstance(v, str) for v in values):
        return ""
    distinct = set(values)
    return distinct.pop() if len(distinct) == 1 else ""


def _branch_head(client: "GiteaClient", owner: str, repo: str, branch: str,
                 deadline: _Deadline) -> str:
    """<owner>/<repo>@<branch>'s head sha, or "" on a definitive 404. The branch
    is a path segment on gitea's wildcard branches route — quoted safe='/'
    (the mirror_branch_head precedent). `id` is the field gitea serves (pinned
    live by the mirror-head harness); no fallback here, because a value that is
    not a full sha is refused rather than probed with."""
    try:
        resp = client._api(
            "GET", f"/repos/{owner}/{repo}/branches/"
                   f"{urllib.parse.quote(branch, safe='/')}",
            timeout=deadline.timeout("a branch read"))
    except GiteaError as e:
        if e.status == 404:
            return ""
        raise
    commit = resp.get("commit") if isinstance(resp, dict) else None
    sha = commit.get("id") if isinstance(commit, dict) else None
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise GiteaError(f"gitea GET branch {owner}/{repo}@{branch} -> no "
                         f"commit id")
    return sha


def _has_commit(client: "GiteaClient", owner: str, repo: str, sha: str,
                deadline: _Deadline) -> bool:
    """Is commit <sha> in <owner>/<repo>'s object store (present, not
    necessarily reachable)? 404 -> False; every other error raises. _COMMITS_QS
    keeps gitea from computing a diffstat on the broker's serial thread."""
    try:
        resp = client._api(
            "GET", f"/repos/{owner}/{repo}/git/commits/{sha}?{_COMMITS_QS}",
            timeout=deadline.timeout("a commit probe"))
    except GiteaError as e:
        if e.status == 404:
            return False
        raise
    if not isinstance(resp, dict):
        raise GiteaError(f"gitea GET commit {owner}/{repo}@{sha} -> no data")
    return True


def _count_not(client: "GiteaClient", owner: str, repo: str, tip: str,
               exclude: str, deadline: _Deadline) -> int:
    """How many commits are reachable from <tip> and not from <exclude>, counted
    in <owner>/<repo>'s store (which must hold both). limit=1 because the
    number rides the X-Total-Count header, not the rows; a missing, non-integer
    or negative header raises — a wrong number is worse than none."""
    headers: dict = {}
    client._api(
        "GET", f"/repos/{owner}/{repo}/commits?sha={tip}&not={exclude}"
               f"&limit=1&{_COMMITS_QS}",
        timeout=deadline.timeout("a commit count"), headers_out=headers)
    raw = headers.get("x-total-count")
    try:
        n = int(raw) if isinstance(raw, str) else -1
    except ValueError:
        n = -1
    if n < 0:
        raise GiteaError(f"gitea commit count {owner}/{repo} {tip}..{exclude} "
                         f"-> no usable X-Total-Count")
    return n


def _top_tree(client: "GiteaClient", owner: str, repo: str, sha: str,
              deadline: _Deadline) -> list | None:
    """Commit <sha>'s top-level tree entries, sorted, or None when the listing
    is incomplete. gitea's own `sha` on a tree response echoes the COMMIT id
    (measured, on both git/commits and git/trees), so trees are compared by
    their entries — (path, mode, type, id) is exactly what a git tree hashes,
    so equal entry lists mean equal trees."""
    resp = client._api("GET", f"/repos/{owner}/{repo}/git/trees/{sha}",
                       timeout=deadline.timeout("a tree read"))
    entries = resp.get("tree") if isinstance(resp, dict) else None
    if not isinstance(entries, list):
        raise GiteaError(f"gitea GET tree {owner}/{repo}@{sha} -> no data")
    total = resp.get("total_count")
    if resp.get("truncated") or type(total) is not int or total != len(entries):
        return None
    out = []
    for e in entries:
        fields = tuple(e.get(k) if isinstance(e, dict) else None
                       for k in ("path", "mode", "type", "sha"))
        if not all(isinstance(f, str) and f for f in fields):
            raise GiteaError(f"gitea GET tree {owner}/{repo}@{sha} -> "
                             f"malformed entry")
        out.append(fields)
    return sorted(out)


def _same_tree(client: "GiteaClient", fork_owner: str, repo: str,
               mirror_head: str, fork_head: str, deadline: _Deadline) -> bool:
    """Do the two heads carry identical file contents? An incomplete listing on
    either side answers False — the refinement is withheld, never guessed."""
    mine = _top_tree(client, ADMIN_USER, repo, mirror_head, deadline)
    if mine is None:
        return False
    theirs = _top_tree(client, fork_owner, repo, fork_head, deadline)
    return theirs is not None and mine == theirs


def upstream_sync(client: "GiteaClient", fork_owner: str, repo: str,
                  branch: str, deadline_at: float) -> dict | None:
    """Where <fork_owner>/<repo>@<branch> stands against the mirror's <branch>:
    {branch, state, behind, ahead}, or None when either side lacks the branch.

    States, each exact:
      in_sync       the two heads are the same commit;
      counted       one store holds both heads: behind = mirror-only commits,
                    ahead = fork-only commits (at least one is positive);
      same_content  both sides moved (both counts positive, or neither store
                    can count) and the two heads carry identical trees — the
                    collected-but-not-rebased case;
      diverged      neither store holds the other side's head (so each side
                    has at least one commit the other lacks), trees differ.

    Raises GiteaError on any failure, including a spent budget (`deadline_at`
    is a _monotonic() instant) — the caller degrades to no sentence."""
    if not isinstance(branch, str) or not branch:
        return None
    deadline = _Deadline(deadline_at)
    mirror_head = _branch_head(client, ADMIN_USER, repo, branch, deadline)
    if not mirror_head:
        return None
    fork_head = _branch_head(client, fork_owner, repo, branch, deadline)
    if not fork_head:
        return None

    def result(state: str, behind: int | None = None,
               ahead: int | None = None) -> dict:
        return {"branch": branch, "state": state, "behind": behind,
                "ahead": ahead}

    if mirror_head == fork_head:
        return result("in_sync", 0, 0)
    store = ""
    if _has_commit(client, ADMIN_USER, repo, fork_head, deadline):
        store = ADMIN_USER
    elif _has_commit(client, fork_owner, repo, mirror_head, deadline):
        store = fork_owner
    if store:
        behind = _count_not(client, store, repo, mirror_head, fork_head,
                            deadline)
        ahead = _count_not(client, store, repo, fork_head, mirror_head,
                           deadline)
        if not behind and not ahead:
            # Two distinct commits cannot both be reachable from each other.
            raise GiteaError(f"gitea counted no difference between distinct "
                             f"heads of {repo}@{branch}")
        if behind and ahead and _same_tree(client, fork_owner, repo,
                                           mirror_head, fork_head, deadline):
            return result("same_content", behind, ahead)
        return result("counted", behind, ahead)
    if _same_tree(client, fork_owner, repo, mirror_head, fork_head, deadline):
        return result("same_content")
    return result("diverged")


# --- Gitea history for notes boxes (OK_BOX slice 3) --------------------------
#
# A history box's notes are pushed to a PRIVATE repo `notes/<project>.<box>` of a
# private ORGANISATION, by the box's own user (`agent-<project>.<box>`, the dev
# naming) as a write collaborator who is never an organisation member and cannot
# create repos (it can still fork — measured, accepted by the maintainer). `main`
# is protected against force-push and deletion (OpenKnowledge never force-pushes —
# measured), so the notes' main history only grows. The ledger row's class is
# HISTORY_CLASS; its `repo` is the notes repo NAME, which can equal a mirror name
# (mirror names may contain `.`), so every mirror-keyed reader filters on class.

HISTORY_ORG = "notes"
HISTORY_CLASS = "history"
HISTORY_TOKEN_SCOPES = "write:repository"
HISTORY_BRANCH = "main"

# The image shelf: a private organisation whose container packages are the
# built images waiting to be published, one per repo. The marker is how RS
# recognises the organisation as its own; it lives in Gitea (the description),
# not in a host file, so it survives a restore and a second RS home.
IMAGES_ORG = "rs-images"
IMAGES_ORG_MARKER = ("Built images waiting to be published. Managed by "
                     "research-sandbox; do not edit.")
IMAGES_TEAM = "readers"


def _images_org_collision() -> str:
    return (f"the name {IMAGES_ORG!r} is already taken on Gitea by an account "
            f"or organisation research-sandbox did not create; rename or delete "
            f"it under Site Administration in the Gitea tab, then try again")


def image_build_lock_path(repo: str) -> Path:
    """The lock one build of `repo` holds for its whole life, lower-cased for
    the same reason as the mirror lock (mirror_lock_path)."""
    return paths.gitea_image_build_lock(repo.lower())


def _load_image_dockerfiles() -> dict:
    """The {repo: Dockerfile path} map. Tolerant like the other preference
    files: absent, unreadable or malformed reads as nothing remembered, whose
    worst case is the default path."""
    try:
        data = json.loads(paths.gitea_image_dockerfiles_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def image_dockerfile(repo: str) -> str:
    """The Dockerfile path remembered for `repo`, or "" when none is."""
    v = _load_image_dockerfiles().get(repo)
    return v if isinstance(v, str) else ""


def set_image_dockerfile(repo: str, path: "str | None") -> None:
    """Remember `path` for `repo`; None forgets it. Writes nothing when that
    changes nothing (removing a repo that never had one touches no file).
    The read-change-write runs under its own lock file: builds of different
    repos run at the same time, and a lost entry would silently build the
    default Dockerfile."""
    def unchanged(entries: dict) -> bool:
        return repo not in entries if path is None else entries.get(repo) == path
    if unchanged(_load_image_dockerfiles()):
        return
    target = paths.gitea_image_dockerfiles_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    paths.gitea_image_dockerfiles_lock().parent.mkdir(parents=True, exist_ok=True)
    with open(paths.gitea_image_dockerfiles_lock(), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        entries = _load_image_dockerfiles()
        if unchanged(entries):
            return
        if path is None:
            del entries[repo]
        else:
            entries[repo] = path
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(entries, indent=2, sort_keys=True))
        tmp.replace(target)


def registry_base(host_port: str) -> str:
    """The host-loopback registry root (the same publish as api_base)."""
    return f"http://127.0.0.1:{host_port}"

# Box names gitea refuses as a repo-name ending (`.git` `.wiki` `.rss` `.atom`)
# or a user-name ending (`.keys` `.gpg` `.png` `.rss` `.atom`) — measured on
# 1.25.1; the notes repo is `<project>.<box>` and the user `agent-<project>.<box>`.
HISTORY_RESERVED_BOX_NAMES = frozenset({"git", "wiki", "rss", "atom", "keys",
                                        "gpg", "png"})
# Every repo unit a notes repo does not need, off at create (the wiki above all:
# its own unprotected git repo would be rewritable through the box's token).
HISTORY_REPO_UNITS_OFF = {"has_wiki": False, "has_issues": False,
                          "has_pull_requests": False, "has_projects": False,
                          "has_releases": False, "has_packages": False,
                          "has_actions": False}
_SEPARATOR_RUN = re.compile(r"[-._]{2}")


def history_names(project: str, box: str) -> tuple[str, str]:
    """(gitea user, notes repo name) for a history box — never truncated."""
    return f"{AGENT_USER_PREFIX}{project}.{box}", f"{project}.{box}"


def history_name_problem(project: str, box: str) -> str:
    """Why <project>/<box> cannot have Gitea history, or "" when it can.
    Operator-facing (browser-reachable): names the rule, never a command."""
    user, _repo = history_names(project, box)
    # The project's own name first: when IT is the cause, no box name helps.
    proj_part = f"{AGENT_USER_PREFIX}{project}."
    if (len(proj_part) + 1 > GITEA_USERNAME_MAX
            or _SEPARATOR_RUN.search(proj_part[:-1])
            or not proj_part[-2].isalnum()):
        return ("this project's name cannot keep history on Gitea (its Gitea "
                "account names would be too long, or put two of '-', '.', '_' "
                "next to each other); history needs a project with a shorter or "
                "plainer name")
    if box.lower() in HISTORY_RESERVED_BOX_NAMES:
        return (f"a box named {box!r} cannot keep history on Gitea (Gitea "
                f"reserves that name); choose another box name")
    if len(user) > GITEA_USERNAME_MAX:
        return (f"this project and box name are too long to keep history on "
                f"Gitea (its account name {user!r} would exceed "
                f"{GITEA_USERNAME_MAX} characters); choose a shorter box name")
    if _SEPARATOR_RUN.search(user) or not user[-1].isalnum():
        return ("this project and box name cannot keep history on Gitea (its "
                "account name would put two of '-', '.', '_' next to each "
                "other or end in one); choose another box name")
    return ""


def history_claim(host_port: str, project: str, box: str,
                  ledger: list[dict]) -> dict:
    """Decide, READ-ONLY, whether <project>/<box> may take its history names.
    Returns {"user", "repo", "leftover": bool}; raises GiteaError(message) on a
    refusal (the message is operator-facing) — the caller maps it to a
    ValidationError. Order: every refusal is decided before anything is
    deleted or created (the caller deletes a leftover only afterwards)."""
    user, repo = history_names(project, box)
    lowered = user.lower()
    for e in ledger:
        if (str(e.get("user") or "").lower() == lowered
                and not (e.get("project") == project and e.get("box") == box)):
            raise GiteaError(
                f"the Gitea account {user!r} is in use by another box (Gitea "
                f"ignores letter case, so a project whose name differs only in "
                f"case counts); choose another box name")
    client = GiteaClient(api_base(host_port), read_admin_token())
    if client.org_state(HISTORY_ORG) == "user":
        raise GiteaError(
            f"a Gitea user named {HISTORY_ORG!r} exists, so the notes "
            f"organisation cannot be created; rename or remove that user under "
            f"Site Administration in the Gitea tab")
    info = client.repo_info(HISTORY_ORG, repo)
    if info is not None and str(info.get("name") or repo) != repo:
        raise GiteaError(
            f"a notes repo {HISTORY_ORG}/{info.get('name')} of a project whose "
            f"name differs only in letter case exists; remove it under Site "
            f"Administration in the Gitea tab, or choose another box name")
    login = client.get_login(user)
    if login is None:
        return {"user": user, "repo": repo, "leftover": False}
    if login != user:
        raise GiteaError(
            f"the Gitea account {login!r} is in use by another box (Gitea "
            f"ignores letter case); choose another box name")
    own_parent = f"{HISTORY_ORG}/{repo}".lower()
    for r in user_repos(host_port, user, detail=True):
        if not (r.get("fork") and r.get("parent", "").lower() == own_parent):
            raise GiteaError(
                f"the Gitea account {user!r} already exists and owns repos (an "
                f"earlier dev box of this name?); purge it from the Services "
                f"page, or choose another box name")
    # Exists, owns nothing but forks of its own notes repo, claimed by no other
    # row: a leftover (a failed add, or an account a removal could not delete).
    return {"user": user, "repo": repo, "leftover": True}


def mint_history_token(project: str, user: str) -> None:
    """A FRESH write:repository token for a just-created user. Any surviving
    file is a dead token (its user was deleted) — remove it, then mint; the
    fixed `rs-dev` token name cannot collide on a fresh user."""
    delete_consumer_token(project, user)
    _write_consumer_token(project, user, _mint_token(user, HISTORY_TOKEN_SCOPES))


def provision_history(host_port: str, project: str, user: str, repo: str, *,
                      leftover: bool) -> None:
    """Create (or reuse) the organisation, the notes repo (un-archiving a
    removed box's), its units and branch protection, then the box's user as a
    non-member write collaborator unable to create repos, then its token. Run
    only after history_claim decided; every GiteaError propagates (the caller
    treats it as "box created without history")."""
    client = GiteaClient(api_base(host_port), read_admin_token())
    if client.org_state(HISTORY_ORG) == "absent":
        client.create_private_org(HISTORY_ORG)
    info = client.repo_info(HISTORY_ORG, repo)
    if info is None:
        client.create_org_repo(HISTORY_ORG, repo)
    elif info.get("archived"):
        client.set_archived(HISTORY_ORG, repo, False)
    client.set_repo_features(HISTORY_ORG, repo, HISTORY_REPO_UNITS_OFF)
    client.ensure_branch_protection(HISTORY_ORG, repo, HISTORY_BRANCH)
    if leftover:
        client.delete_user(user)            # purge: it owns at most notes forks
    client.create_user_strict(user, _random_password())
    client.forbid_repo_creation(user)
    client.grant_collaborator(HISTORY_ORG, repo, user, "write")
    mint_history_token(project, user)


def retire_history(host_port: str, project: str, user: str, repo: str, *,
                   replaced_by: str = "the next box of this name") -> list[str]:
    """Archive the notes repo (read-only, history kept), delete the box's (or
    project's) user (with any fork it made) and its token. Each step is
    attempted; failures come back as fixed operator lines, never raised.
    `replaced_by` names what later takes the account over, for the line that
    says it could not be deleted."""
    warnings: list[str] = []
    try:
        client = GiteaClient(api_base(host_port), read_admin_token())
    except GiteaError:
        delete_consumer_token(project, user)
        return [f"the notes repo {HISTORY_ORG}/{repo} could not be archived "
                f"(Gitea is not set up); its token was deleted"]
    try:
        if client.repo_info(HISTORY_ORG, repo) is not None:
            client.set_archived(HISTORY_ORG, repo, True)
    except GiteaError:
        warnings.append(f"the notes repo {HISTORY_ORG}/{repo} could not be "
                        f"archived; archive it from the Gitea tab")
    try:
        if client.get_login(user) is not None:
            client.delete_user(user)
    except GiteaError:
        warnings.append(f"the Gitea account {user!r} could not be deleted; "
                        f"{replaced_by} replaces it")
    delete_consumer_token(project, user)
    return warnings


# --- Gitea history for an OpenKnowledge PROJECT ---------------------------------
#
# A docker project of a history workflow keeps its notes in `notes/<project>`,
# pushed by its own account `notes-<project>`. NOT the box shape without the box
# (`agent-<project>`): that is exactly the dev lane's account for a dev project
# of the same name, and the dev lane keeps retired accounts, so the two would
# block each other. The repo can never equal a box's `<project>.<box>` (project
# names carry no '.'). Same organisation, class, scopes, protection and units
# as a box's (provision_history / retire_history serve both).
PROJECT_HISTORY_USER_PREFIX = "notes-"


def project_history_names(project: str) -> tuple[str, str]:
    """(gitea user, notes repo name) for a project's history — never truncated."""
    return f"{PROJECT_HISTORY_USER_PREFIX}{project}", project


def project_history_name_problem(project: str) -> str:
    """Why project <project> cannot keep history on Gitea, or "" when it can.
    Operator-facing (browser-reachable): names the rule, never a command."""
    user, _repo = project_history_names(project)
    if len(user) > GITEA_USERNAME_MAX:
        return (f"this project's name is too long to keep history on Gitea "
                f"(its account name {user!r} would exceed {GITEA_USERNAME_MAX} "
                f"characters); choose a name of at most "
                f"{GITEA_USERNAME_MAX - len(PROJECT_HISTORY_USER_PREFIX)} "
                f"characters")
    if _SEPARATOR_RUN.search(user) or not user[-1].isalnum():
        return ("this project's name cannot keep history on Gitea (its account "
                "name would put two of '-', '.', '_' next to each other or end "
                "in one); choose another project name")
    return ""


def project_history_claim(host_port: str, project: str,
                          ledger: list[dict]) -> dict:
    """history_claim for a PROJECT: decide, READ-ONLY, whether <project> may
    take its history names. Returns {"user", "repo", "leftover": bool}; raises
    GiteaError(message) on a refusal (operator-facing, project-worded)."""
    user, repo = project_history_names(project)
    lowered = user.lower()
    for e in ledger:
        if (str(e.get("user") or "").lower() == lowered
                and not (e.get("project") == project and e.get("box") is None)):
            raise GiteaError(
                f"the Gitea account {user!r} is in use by another project (Gitea "
                f"ignores letter case, so a project whose name differs only in "
                f"case counts); choose another project name")
    client = GiteaClient(api_base(host_port), read_admin_token())
    if client.org_state(HISTORY_ORG) == "user":
        raise GiteaError(
            f"a Gitea user named {HISTORY_ORG!r} exists, so the notes "
            f"organisation cannot be created; rename or remove that user under "
            f"Site Administration in the Gitea tab")
    info = client.repo_info(HISTORY_ORG, repo)
    if info is not None and str(info.get("name") or repo) != repo:
        raise GiteaError(
            f"a notes repo {HISTORY_ORG}/{info.get('name')} of a project whose "
            f"name differs only in letter case exists; remove it under Site "
            f"Administration in the Gitea tab, or choose another project name")
    login = client.get_login(user)
    if login is None:
        return {"user": user, "repo": repo, "leftover": False}
    if login != user:
        raise GiteaError(
            f"the Gitea account {login!r} is in use by another project (Gitea "
            f"ignores letter case); choose another project name")
    own_parent = f"{HISTORY_ORG}/{repo}".lower()
    for r in user_repos(host_port, user, detail=True):
        if not (r.get("fork") and r.get("parent", "").lower() == own_parent):
            raise GiteaError(
                f"the Gitea account {user!r} already exists and owns repos; "
                f"remove it under Site Administration in the Gitea tab, or "
                f"choose another project name")
    return {"user": user, "repo": repo, "leftover": True}


def _random_password() -> str:
    import secrets
    return secrets.token_urlsafe(24)


# --- attachment record ------------------------------------------------------
#
# The CONSUMER ledger: which agent works which repo. Entries:
#   {"project": str, "class": "agent", "repo": str, "gitea_ip": str,
#    "box": str | None, "user": str}
# box=None → the project's own dev agent; box=<name> → that dev box. `user` is
# the consumer's gitea username (agent_username(consumer_for(...))). `class` is
# "agent" for every dev consumer of a mirror, LOCAL_CLASS for a project whose
# repository exists only on this Gitea (`repo` is then the project's name, box
# always None), or HISTORY_CLASS for a notes box's history
# (its `repo` is then the notes repo name and `user` its own account). Dedupe key = (project, class, repo, box) — a box entry and the
# project's own entry for the SAME repo coexist. Host-only state, never
# bind-mounted, so a plain tmp+rename is correct (no inode pin).

LOCAL_CLASS = "local"
# The branch a local project's repository is made with, its base branch.
LOCAL_BRANCH = "main"
# The rows whose `repo` names no mirror, though it can equal a mirror's name:
# every reader that goes from a mirror to its consumers leaves them out.
NO_MIRROR_CLASSES = (HISTORY_CLASS, LOCAL_CLASS)


def load_attachments() -> list[dict]:
    if not paths.gitea_attachments_file().is_file():
        return []
    try:
        data = json.loads(paths.gitea_attachments_file().read_text())
    except (json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def save_attachments_atomic(entries: list[dict]) -> None:
    paths.gitea_dir().mkdir(parents=True, exist_ok=True)
    tmp = paths.gitea_attachments_file().with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2, sort_keys=True))
    tmp.replace(paths.gitea_attachments_file())


def record_attachment(project: str, klass: str, repo: str | None,
                      gitea_ip: str, *, box: str | None = None,
                      user: str = "", branch: str = "") -> None:
    """Add/refresh a consumer's entry. Keyed on (project, class, repo, box) so
    a re-wire refreshes gitea_ip in place rather than duplicating — and so a
    box entry never clobbers the project's own entry for the same repo.

    ``branch`` is the consumer's base branch. This REPLACES on the key like
    every other field, so a caller re-recording an existing entry must pass the
    value forward explicitly (see the IP-refresh loop and dev_attach, which both
    read the prior entry) — omitting it BLANKS a branch the operator chose.
    Deliberately not a None-means-preserve sentinel: `user` already replaces on
    every re-record, and mixing the two semantics in one function is a footgun."""
    entries = [e for e in load_attachments()
               if not (e.get("project") == project and e.get("class") == klass
                       and e.get("repo") == repo and e.get("box") == box)]
    entries.append({"project": project, "class": klass, "repo": repo,
                    "gitea_ip": gitea_ip, "box": box, "user": user,
                    "branch": branch})
    save_attachments_atomic(entries)


def prune_entry(project: str, repo: str | None,
                box: str | None = None, *, klass: str | None = None) -> list[dict]:
    """Remove one consumer entry (project, repo, box) — of class <klass> when
    given (a history row and a dev row can share a repo NAME). Returns the
    project's REMAINING entries so the caller decides network disconnect /
    token cleanup (the detach-to-zero rule)."""
    kept, remaining = [], []
    for e in load_attachments():
        if (e.get("project") == project and e.get("repo") == repo
                and e.get("box") == box
                and (klass is None or e.get("class") == klass)):
            continue
        kept.append(e)
        if e.get("project") == project:
            remaining.append(e)
    save_attachments_atomic(kept)
    return remaining


def prune_project(project: str, *, klass: str | None = None) -> None:
    """Drop ALL of a project's entries (destroy path), or only those of class
    <klass> (dev detach-all must keep the project's history rows)."""
    save_attachments_atomic(
        [e for e in load_attachments()
         if not (e.get("project") == project
                 and (klass is None or e.get("class") == klass))])


def project_entries(project: str) -> list[dict]:
    return [e for e in load_attachments() if e.get("project") == project]


def attached_projects(repo: str) -> list[str]:
    """Projects holding a DEV entry that references the mirror `repo` (the
    refuse-while-attached guard for repo remove). NO_MIRROR_CLASSES rows are
    excluded: their `repo` can equal a mirror's name."""
    return sorted({e["project"] for e in load_attachments()
                   if e.get("repo") == repo and e.get("project")
                   and e.get("class") not in NO_MIRROR_CLASSES})


# --- review verdict ledger (STAGE_DEV_GITEA S4) -------------------------------
#
# Host-only (paths.gitea_reviews_dir). Three file shapes share one per-repo
# directory, kept disjoint by their name prefixes under every loader's glob:
#
#   pr-<pr>-<fork id>-<head sha>.json   one PR review, named by WHAT it read
#   commit-<sha>.json                   one commit review
#   <pr>.json                           LEGACY: the pre-content-addressing PR
#                                       shape — read, never written again
#
# A PR verdict is filed under the fork it belonged to AND the head commit it
# reviewed, so no later review can overwrite what an earlier one recorded: a
# re-review at a new head, a second consumer's fork, and a purged-and-recreated
# fork (gitea gives the new repo a NEW id) each land on their own file. That is
# what makes this a HISTORY rather than a set of current-state markers — a
# landed PR's review stays readable long after its row is gone, which is the
# whole point of the Security review page. Commit entries stay
# one-per-sha: the same sha is the same bytes, so a re-review supersedes.
#
# Schema — fields picked by name, one-line failure reasons that name no host
# path (raw detail lives in the broker's host-only full log):
#   {repo, pr, head_sha, fork, fork_id, title, head, status: "ok"|"failed",
#    reason?: <one line>, risk?: <free-text label, parse-capped>,
#    outcome?: "pass"|"fail", summary?, findings?: [{file, note}], reviewed_at,
#    model?}
# The commit twin carries {repo, commit, subject} in place of pr/head_sha/head.
# Failed entries are written too (from the diff-fetch step onward) so the page
# can show WHY nothing usable exists. Every stamp beyond the original set is
# OPTIONAL on read — an entry written before they existed still renders.

PR_ENTRY_PREFIX = "pr-"
# A head sha reaches a FILENAME, so it is validated exactly the way the commit
# locator already is (rscore's ReviewRequest): a gitea payload is not a trusted
# path segment, and one carrying a separator must not escape the repo's dir.
_SHA_LENGTHS = (40, 64)
_HEX_DIGITS = "0123456789abcdef"
# The one degenerate name: a PR entry whose head sha gitea never gave us. That
# fork+PR stays last-writer-wins, deliberately — there is nothing to key on.
UNKNOWN_SHA_TOKEN = "unknown"


def valid_sha(sha: Any) -> bool:
    """A full lowercase-hex commit id — the only shape allowed into a path."""
    return (isinstance(sha, str) and len(sha) in _SHA_LENGTHS
            and all(c in _HEX_DIGITS for c in sha))


def _sha_token(head_sha: Any) -> str:
    return head_sha if valid_sha(head_sha) else UNKNOWN_SHA_TOKEN


def _fork_token(fork_id: Any) -> str:
    """A fork's gitea repo id as a name segment. A missing or odd id degrades
    to "0" rather than raising: an unattributable entry is still worth keeping,
    and "0" simply never matches a live fork."""
    try:
        n = int(fork_id)
    except (TypeError, ValueError):
        return "0"
    return str(n) if n > 0 else "0"


def pr_verdict_path(repo: str, pr: int, fork_id: Any, head_sha: Any) -> Path:
    return (paths.gitea_reviews_dir() / repo
            / f"{PR_ENTRY_PREFIX}{int(pr)}-{_fork_token(fork_id)}"
              f"-{_sha_token(head_sha)}.json")


def _atomic_write(path: Path, payload: dict) -> Path:
    """The tmp name carries the writer's PID: reviews run in PARALLEL (S4/F5),
    and the shared `.with_suffix(".json.tmp")` idiom would let two writers
    interleave on one tmp file (A truncated by B, then A renames B's
    half-written bytes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)
    return path


def save_verdict(repo: str, pr: int, payload: dict) -> Path:
    """Write ONE PR verdict, named from the payload's OWN fork id and head sha
    so the filename and the record can never disagree."""
    return _atomic_write(
        pr_verdict_path(repo, pr, payload.get("fork_id"),
                        payload.get("head_sha")), payload)


def _read_entry(f: Path) -> dict | None:
    """Tolerant read: absent/corrupt/non-dict → None (a lost verdict re-reviews)."""
    try:
        data = json.loads(f.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def load_repo_pr_verdicts(repo: str) -> list[dict]:
    """EVERY PR verdict recorded for a repo — the content-addressed files and
    the legacy flat ones alike. Legacy entries stay readable so an operator's
    existing history, and the badges on their currently-open PRs, survive this
    change. Pure host-file reads (the page read stays structurally no-start).

    A list, not a map: one PR can now hold several verdicts (one per head it
    was reviewed at, per fork), which is exactly the history that was being
    thrown away before."""
    d = paths.gitea_reviews_dir() / repo
    if not d.is_dir():
        return []
    out: list[dict] = []
    for f in d.glob("*.json"):
        # isdigit() is true for characters int() rejects (superscripts, other
        # unicode digits), and the legacy name is converted, not just matched —
        # so the ascii test is what keeps a hand-made file from raising through
        # the page read.
        legacy = f.stem.isdigit() and f.stem.isascii()
        if not legacy and not f.stem.startswith(PR_ENTRY_PREFIX):
            continue                       # commit-<sha>.json, or anything else
        data = _read_entry(f)
        if data is None:
            continue
        entry = dict(data)
        entry.setdefault("repo", repo)
        if legacy:
            entry.setdefault("pr", int(f.stem))
        out.append(entry)
    return out


def select_pr_verdicts(entries: list[dict], prs: list[Any],
                       fork: str, fork_id: Any) -> dict[str, dict]:
    """The badge feed: per OPEN PR row, the ONE verdict that may be shown
    against it, keyed by str(pr) — the shape the page has always consumed.

    A verdict qualifies only when it belongs to the SAME fork, so a second
    consumer's PR #1, or a purged fork's, can never decorate this one. Among a
    row's own verdicts an exact head-sha match wins (the page renders it as a
    current review); failing that the newest is offered and the page renders it
    stale against the row's head. A LEGACY entry predates the fork stamp and
    cannot be attributed, so it qualifies only on an exact head-sha match — it
    is trusted precisely when it demonstrably read the code now on the row."""
    # want_id is "0" only when the caller has no active fork, and a repo with
    # no active fork has no PR rows either — so the username fallback below is
    # never the sole discriminator on a real page.
    want_id = _fork_token(fork_id)
    heads: dict[str, str] = {}
    for p in prs if isinstance(prs, list) else []:
        if isinstance(p, dict) and p.get("number") is not None:
            heads[str(p["number"])] = p.get("sha") or ""
    best: dict[str, tuple] = {}
    out: dict[str, dict] = {}
    for e in entries:
        key = str(e.get("pr"))
        if key not in heads:
            continue
        exact = bool(e.get("head_sha")) and e["head_sha"] == heads[key]
        stamped = bool(e.get("fork_id")) or bool(e.get("fork"))
        if stamped:
            same_fork = (_fork_token(e.get("fork_id")) == want_id
                         if e.get("fork_id") and want_id != "0"
                         else e.get("fork") == fork and bool(fork))
            if not same_fork:
                continue
        elif not exact:
            continue                       # unattributable and not this code
        rank = (1 if exact else 0, str(e.get("reviewed_at") or ""))
        if key not in best or rank > best[key]:
            best[key], out[key] = rank, e
    return out


def load_all_verdicts() -> list[dict]:
    """Every verdict on the host, newest first — the review history read. A
    pure filesystem walk: no gitea call, no docker, nothing to start, so the
    history stands with gitea stopped and after the last repo mirror is gone
    (which is the durability the badges never had)."""
    if not paths.gitea_reviews_dir().is_dir():
        return []
    out: list[dict] = []
    for d in sorted(paths.gitea_reviews_dir().iterdir()):
        if not d.is_dir():
            continue
        for e in load_repo_pr_verdicts(d.name):
            out.append({**e, "repo": e.get("repo") or d.name, "kind": "pr"})
        for sha, e in load_repo_commit_verdicts(d.name).items():
            out.append({**e, "repo": e.get("repo") or d.name, "kind": "commit",
                        "commit": e.get("commit") or sha})
    out.sort(key=lambda e: str(e.get("reviewed_at") or ""), reverse=True)
    return out


# Per-COMMIT verdicts live beside the PR ones as commit-<sha>.json. The
# `commit-` prefix is load-bearing: the PR loader takes a digit stem (legacy)
# or the `pr-` prefix, and a 40-hex sha CAN be all-decimal — a bare <sha>.json
# could masquerade as a legacy PR entry. The three shapes stay structurally
# disjoint in every direction: a sha is hex so it can never start `pr-`, a PR
# number is an integer so it can never start `commit-`, and neither loader's
# `*.json` glob matches the `.tmp` files an in-flight write leaves.
# Schema mirrors the PR entry minus head_sha/pr, plus the commit subject:
#   {repo, commit, status: "ok"|"failed", reason?, risk?, outcome?, summary?,
#    findings?, reviewed_at}

def commit_verdict_path(repo: str, sha: str) -> Path:
    return paths.gitea_reviews_dir() / repo / f"commit-{sha}.json"


def save_commit_verdict(repo: str, sha: str, payload: dict) -> Path:
    """Atomic per-commit write — one file per sha, superseded by a re-review."""
    return _atomic_write(commit_verdict_path(repo, sha), payload)


def load_repo_commit_verdicts(repo: str) -> dict[str, dict]:
    """All of a repo's COMMIT ledger entries keyed by sha — the dev_commits
    merge. Pure host-file reads (the page read stays structurally no-start)."""
    d = paths.gitea_reviews_dir() / repo
    if not d.is_dir():
        return {}
    out: dict[str, dict] = {}
    for f in d.glob("commit-*.json"):
        sha = f.stem[len("commit-"):]
        if not sha:
            continue
        data = _read_entry(f)
        if data is not None:
            out[sha] = data
    return out


# --- every commit, its review and its GitHub id -------------------------------
#
# The review page's list reads the bare repositories with git inside the gitea
# container: the API has no "every branch, newest first" read. Git's output is
# never quoted in an error (a mirror's config can carry an access token).

class _OutOfTime(GiteaError):
    """The caller's wall-time budget is spent."""


def _time_left(deadline_at: float) -> float:
    left = deadline_at - _monotonic()
    if left <= 0:
        raise _OutOfTime("the time budget is spent")
    return left


# Configuration that would change what git prints, fixed here.
# --no-replace-objects is a security pin: an agent can push refs/replace/<id>,
# and git would then print another commit's content under <id>.
_GIT_PINS = ("--no-replace-objects",
             "-c", "log.showSignature=false",
             "-c", "log.showRoot=true",
             "-c", "i18n.logOutputEncoding=UTF-8")

# git's own bound on --max-count (a C int); a larger number is an error to it.
_GIT_COUNT_MAX = 2**31 - 1


def _store_git_argv(owner: str, repo: str, seconds: float, args: "list[str]",
                    script: str = "") -> list[str]:
    """git on <owner>/<repo>'s bare repository in the gitea container, or a
    fixed shell `script` that runs that git as "$@". `timeout` ends it there
    too: killing the docker client does not (the one git a killed script was
    waiting for finishes by itself)."""
    path = f"{REPO_ROOT_IN_CONTAINER}/{owner.lower()}/{repo.lower()}.git"
    return ["docker", "exec", "-i", "-u", "git", "-e", "GIT_TERMINAL_PROMPT=0",
            GITEA_CONTAINER, "timeout", "-s", "KILL", str(math.ceil(seconds)),
            *(["sh", "-c", script, "sh"] if script else []),
            "git", *_GIT_PINS, "-C", path, *args]


def _store_git(owner: str, repo: str, args: "list[str]", deadline_at: float,
               stdin: bytes = b"", script: str = "") -> bytes:
    left = _time_left(deadline_at)
    try:
        r = subprocess.run(_store_git_argv(owner, repo, left, args, script),
                           input=stdin, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=left)
    except subprocess.TimeoutExpired:
        raise _OutOfTime("the time budget is spent") from None
    except OSError as e:
        raise GiteaError(f"could not run git ({type(e).__name__})") from None
    if r.returncode != 0:
        raise GiteaError("a repository could not be read")
    return r.stdout


def _sha_lines(shas: Any) -> bytes:
    return "".join(f"{s}\n" for s in shas if valid_sha(s)).encode()


# Content ids by (repo, commit id). A commit id fixes its content, so an entry
# never goes stale.
_CONTENT_IDS: "dict[tuple[str, str], str | None]" = {}


def content_ids(owner: str, repo: str, shas: Any,
                deadline_at: float) -> "dict[str, str | None]":
    """{commit id: content id}. Two commits have the same content id only when
    they touch the same files and every one of them has the same mode and blob
    id before and after. None for a merge and for a commit that touches no
    file: they have no content id and equal nothing. A commit that is missing
    from the store, or that could not be read (git failed, the time ran out),
    is ABSENT. Never raises.

    A review's verdict is carried between commits on this value and the content
    comes from an untrusted agent, so whole files are compared, not the change:
    a diff without its line numbers is the same for a line added in two
    different places. The accepted cost is that a commit whose file differs
    elsewhere on GitHub does not match its copy there and needs a new review."""
    shas = list(dict.fromkeys(s for s in shas if valid_sha(s)))
    todo = [s for s in shas if (repo, s) not in _CONTENT_IDS]
    # With no commit on stdin git would read HEAD.
    if todo:
        try:
            # --ignore-missing only covers ids read after it, so it comes before
            # --stdin. -O/dev/null: no configured file order.
            # --ignore-submodules=none: a .gitmodules `ignore` would hide a
            # submodule change.
            out = _store_git(owner, repo, [
                "log", "--ignore-missing", "--no-walk=unsorted", "--stdin",
                "--format=%H %P", "--raw", "-z", "--no-abbrev", "--no-renames",
                "-O/dev/null", "--ignore-submodules=none"],
                deadline_at, _sha_lines(todo))
            for sha, cid in _parse_raw_log(out).items():
                _CONTENT_IDS[repo, sha] = cid
        except GiteaError:
            pass
    return {s: _CONTENT_IDS[repo, s] for s in shas if (repo, s) in _CONTENT_IDS}


def _parse_raw_log(out: bytes) -> "dict[str, str | None]":
    """Content ids from `git log --raw -z --format='%H %P'`. The output is a
    run of NUL-ended fields: a commit's line, then for each file it touches a
    ":<modes> <blob ids> <status>" field (the first with a newline before it)
    and a name field. The agent writes the names, and a name can hold any byte
    but NUL, so fields are told apart by position only: the field after a
    record is its name, whatever it looks like."""
    ids: "dict[str, str | None]" = {}
    sha, merge, digest = "", False, None
    fields = iter(out.split(b"\0"))
    for field in fields:
        record = field.removeprefix(b"\n") if digest is None else field
        if sha and record.startswith(b":"):
            if digest is None:
                digest = hashlib.sha256()
            digest.update(record + b"\0" + next(fields, b"") + b"\0")
            ids[sha] = None if merge else digest.hexdigest()
        elif field:
            sha, *parents = field.decode("ascii", "replace").split()
            if not valid_sha(sha):
                raise GiteaError("git's answer was not readable")
            merge, digest = len(parents) > 1, None
            ids[sha] = None
    return ids


# Reads "<commit> <commit>" lines and answers "<commit> <commit> yes|no": is the
# first an ancestor of the second? One the repository does not hold (cat-file
# -e: 1) is nobody's ancestor. No answer for a pair git failed on.
_ANCESTOR_SCRIPT = """while read -r a b; do
  "$@" cat-file -e "$a" </dev/null; s=$?
  if [ $s = 0 ]; then
    "$@" merge-base --is-ancestor "$a" "$b" </dev/null; s=$?
    [ $s = 0 ] && echo "$a $b yes"
  fi
  [ $s = 1 ] && echo "$a $b no"
done
exit 0"""


def _ancestors(owner: str, repo: str, pairs: "list[tuple[str, str]]",
               deadline_at: float) -> "dict[tuple[str, str], bool]":
    """{(a, b): is commit a an ancestor of commit b}, asked of git itself: the
    agent writes the dates. A pair that could not be decided is ABSENT."""
    if not pairs:
        return {}
    try:
        out = _store_git(owner, repo, [], deadline_at,
                         "".join(f"{a} {b}\n" for a, b in pairs
                                 if valid_sha(a) and valid_sha(b)).encode(),
                         _ANCESTOR_SCRIPT)
    except GiteaError:
        return {}
    return {(f[0], f[1]): f[2] == "yes"
            for f in (line.split() for line in out.decode().splitlines())
            if len(f) == 3}


def _store_log(owner: str, repo: str, args: "list[str]",
               deadline_at: float) -> list[dict]:
    """Commits reachable from any branch, in git's order (newest first)."""
    out = _store_git(owner, repo, [
        "log", "--branches",
        "--format=%H%x00%P%x00%at%x00%ct%x00%cI%x00%s", *args], deadline_at)
    rows = []
    for line in out.decode("utf-8", "replace").split("\n"):
        f = line.split("\0", 5)
        if len(f) != 6:
            continue
        rows.append({"sha": f[0], "merge": " " in f[1],
                     "authored": int(f[2]) if f[2].isdigit() else 0,
                     "committed": int(f[3]) if f[3].isdigit() else 0,
                     "date": f[4], "subject": f[5]})
    return rows


def _github_matches(repo: str, rows: list[dict],
                    deadline_at: float) -> "tuple[set[str], dict[str, list[dict]] | None]":
    """For one repo's rows: the ids GitHub has as they are, and {row id: the
    mirror commits that MAY hold the same content} (same author time or same
    subject) for the others — None when that second read failed. Raises when
    the first one does."""
    out = _store_git(ADMIN_USER, repo, ["cat-file", "--batch-check"],
                     deadline_at, _sha_lines(r["sha"] for r in rows))
    present = {f[0] for f in (line.split() for line in out.decode().splitlines())
               if len(f) == 3 and f[1] == "commit"}
    # A merge has no content id, so nothing can match it.
    rest = [r for r in rows if r["sha"] not in present and not r["merge"]]
    if not rest:
        return present, {}
    # A copy is committed no earlier than the original was written.
    since = min(min(r["authored"] for r in rest), int(time.time()))
    try:
        mirrored = _store_log(ADMIN_USER, repo,
                              ["--no-merges", f"--max-age={since}"], deadline_at)
    except GiteaError:
        return present, None
    return present, {
        r["sha"]: [m for m in mirrored if m["authored"] == r["authored"]
                   or m["subject"] == r["subject"]] for r in rest}


def _may_be_review_of(entry: dict, row: dict) -> bool:
    """The cheap test before contents are compared: the entry carries its
    content id, or its subject is the row's. An entry holds the message's first
    line, git joins the lines of the first paragraph; an entry without a subject
    may be anyone's."""
    if entry.get("content_id"):
        return True
    subject = str(entry.get("subject") or "").strip()
    return (not subject or row["subject"] == subject
            or row["subject"].startswith(subject + " "))


def _decorate_commits(repo: str, source: "str | None", rows: list[dict],
                      deadline_at: float) -> list[dict]:
    """One repo's rows of a page with `github` and `review` filled in, less the
    rows whose commit the fork also holds under its GitHub id."""
    checked = True
    present: set = set()
    matches: "dict[str, list[dict]] | None" = None
    try:
        present, matches = _github_matches(repo, rows, deadline_at)
    except GiteaError:
        checked = False
    candidates = matches or {}
    ledger = load_repo_commit_verdicts(repo)
    maybe = {r["sha"]: [s for s, e in ledger.items()
                        if s != r["sha"] and not r["merge"]
                        and _may_be_review_of(e, r)] for r in rows}

    # One content read per store: the rows first, then what they may equal.
    ids: "dict[str, str | None]" = {}
    for user in dict.fromkeys(r["user"] for r in rows):
        mine = [r["sha"] for r in rows if r["user"] == user
                and (candidates.get(r["sha"]) or maybe[r["sha"]])]
        ids.update(content_ids(user, repo, mine + [
            s for sha in mine for s in maybe[sha]
            if not ledger[s].get("content_id")], deadline_at))
    ids.update(content_ids(ADMIN_USER, repo, [
        m["sha"] for found in candidates.values() for m in found], deadline_at))

    same: dict = {}
    for r in rows:
        cid = ids.get(r["sha"])
        same[r["sha"]] = [m for m in candidates.get(r["sha"], [])
                          if cid and ids.get(m["sha"]) == cid]
    # A GitHub commit the row is built on is not its copy: the row adds again
    # what was undone in between. Undecided pairs leave the row unknown.
    undecided = set()
    for user in dict.fromkeys(r["user"] for r in rows if same[r["sha"]]):
        mine = [r["sha"] for r in rows if r["user"] == user]
        below = _ancestors(user, repo, [(m["sha"], s) for s in mine
                                        for m in same[s]], deadline_at)
        for s in mine:
            if any((m["sha"], s) not in below for m in same[s]):
                undecided.add(s)
                same[s] = []
            same[s] = [m for m in same[s] if not below[m["sha"], s]]
    # Which of those GitHub commits each fork also holds on a branch.
    held: "dict[str, set[str]]" = {}
    for user in dict.fromkeys(r["user"] for r in rows if same[r["sha"]]):
        oldest = min(m["committed"] for r in rows if r["user"] == user
                     for m in same[r["sha"]])
        try:
            held[user] = {m["sha"] for m in _store_log(
                user, repo, [f"--max-age={oldest}"], deadline_at)}
        except GiteaError:
            held[user] = set()          # the row stays, marked as on GitHub

    out = []
    for r in rows:
        sha, cid, found = r["sha"], ids.get(r["sha"]), same[r["sha"]]
        on_github = ""
        if sha in present:
            state, on_github = "yes", sha
        elif found:
            if any(m["sha"] in held[r["user"]] for m in found):
                continue
            state = "yes"
            on_github = max(found, key=lambda m: (m["subject"] == r["subject"],
                                                  m["committed"]))["sha"]
        elif not checked or sha in undecided or (not r["merge"] and (
                matches is None
                or candidates[sha] and (sha not in ids or cid and any(
                    m["sha"] not in ids for m in candidates[sha])))):
            state = "unknown"
        else:
            state = "no"
        reviews = [s for s in maybe[sha]
                   if cid and (ledger[s].get("content_id") or ids.get(s)) == cid]
        if sha in ledger:
            reviews.append(sha)
        review = None
        if reviews:
            filed = max(reviews, key=lambda s: str(ledger[s].get("reviewed_at") or ""))
            review = {"commit": filed, **ledger[filed]}
        out.append({
            "repo": repo, "user": r["user"], "sha": sha,
            "subject": r["subject"], "date": r["date"],
            "github": {"state": state, "sha": on_github,
                       "url": (f"{_GITHUB_PREFIX}{source}/commit/{on_github}"
                               if source and on_github else "")},
            "review": review})
    return out


# Shown in the browser as they are.
_REVIEW_UNREADABLE = "Its commits could not be read."
_REVIEW_NO_TIME = "There was not enough time to read its commits. Try again."
_REVIEW_NO_LIST = "The list of projects could not be read from Gitea. Try again."
_REVIEW_FORK_GONE = "This project no longer has a live repository in Gitea."


def _review_error(e: GiteaError) -> str:
    return _REVIEW_NO_TIME if isinstance(e, _OutOfTime) else _REVIEW_UNREADABLE


def consumer_names() -> dict:
    """{(repo, fork user): (project, box)} of every consumer of a mirror."""
    return {(e.get("repo"), e.get("user")): (e.get("project") or "", e.get("box") or "")
            for e in load_attachments()
            if isinstance(e, dict) and e.get("class") not in NO_MIRROR_CLASSES}


def consumer_label(repo: str, user: str, names: dict) -> str:
    """The project or box a fork belongs to, as the pages name it (`names`:
    consumer_names); the fork's user when none is recorded."""
    project, box = names.get((repo, user), ("", ""))
    return f"{project} / {box}" if project and box else project or user


def review_commits(host_port: str, repo: str, user: str, page: int) -> dict:
    """The review page's read: {has_more, projects, commits, errors}. With
    `repo` and `user` unset, the projects: every live fork of every mirror, and
    no commits. With both set, one page of every commit on any branch of the
    fork <user>/<repo>, newest first, and no projects. Everything runs inside
    one REPO_STATUS_BUDGET_S, which leaves one last API read (STATUS_TIMEOUT_S)
    inside the webui's relay window. Raises GiteaError only when the mirrors
    cannot be listed; a repo or a fork that cannot be read becomes an `errors`
    row."""
    deadline_at = _monotonic() + REPO_STATUS_BUDGET_S

    def api_timeout() -> float:
        return min(STATUS_TIMEOUT_S, _time_left(deadline_at))

    found: dict = {"has_more": False, "projects": [], "commits": [], "errors": []}
    try:
        sources = {m["repo"]: m["source"]
                   for m in list_repos(host_port, api_timeout()) if m["repo"]}
    except GiteaError:
        raise GiteaError(_REVIEW_NO_LIST) from None

    if not repo:
        names = consumer_names()
        for name in sources:
            try:
                forks = consumer_forks(host_port, name, api_timeout())
            except GiteaError as e:
                found["errors"].append({"repo": name, "error": _review_error(e)})
                continue
            for f in forks:
                if f["archived"]:
                    continue
                project, box = names.get((name, f["user"]), ("", ""))
                found["projects"].append({
                    "repo": name, "user": f["user"], "project": project, "box": box,
                    "label": consumer_label(name, f["user"], names)})
        found["projects"].sort(key=lambda p: (p["label"], p["repo"], p["user"]))
        return found

    # One more than the page's end tells whether another page exists.
    end = page * REVIEW_COMMITS_PAGE_SIZE
    try:
        if repo not in sources or not any(
                f["user"] == user and not f["archived"]
                for f in consumer_forks(host_port, repo, api_timeout())):
            found["errors"].append({"repo": repo, "error": _REVIEW_FORK_GONE})
            return found
        rows = _store_log(user, repo, [
            f"--max-count={min(end + 1, _GIT_COUNT_MAX)}"], deadline_at)
    except GiteaError as e:
        found["errors"].append({"repo": repo, "error": _review_error(e)})
        return found
    found["has_more"] = len(rows) > end
    found["commits"] = _decorate_commits(
        repo, sources[repo],
        [{**r, "user": user} for r in rows[end - REVIEW_COMMITS_PAGE_SIZE:end]],
        deadline_at)
    return found
