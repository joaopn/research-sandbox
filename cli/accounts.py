"""accounts — the operator's accounts for the agents RS runs in its services.

Stdlib only; of RS it imports only `paths` and `search` (for the numbers of runs
at once and the atomic write). RS runs throwaway agents for two services, the
security review and the search service. Each signs in with an account the
operator enters once, under Services → Accounts, and both services use the same
ones.

An account is a harness (Claude Code or pi), a provider and a kind of sign-in.
Those three are its identity: there is one account of each, so one Claude
account, and separate API and login accounts for pi.

Host state lives in ``services/search/accounts/`` of the data folder (0700,
never mounted into a container): the list, which holds no credential, and one
file per key or token (0600), named by the account's id. A login stays in
its own pi container on the runner.

Refusal texts reach the browser verbatim: they name an account or a page, never
a credential, a host path outside RS's own folder or a host command.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterator

import paths
import search

CREDENTIAL_SUFFIX = ".credential"
LIST_VERSION = 1
# The version of what the search service is handed (service.py ACCOUNTS_VERSION
# — MIRROR).
SERVICE_VERSION = 1

HARNESSES = ("claude", "pi")
CLAUDE_PROVIDER = "anthropic"
LOGIN_PROVIDER = "openai-codex"
LOGIN_ID = "pi-openai-codex-login"
KINDS = {"oauth": "OAUTH", "api": "API", "login": "LOGIN"}
# The default kind for each harness (a supplied key or token).
KIND_OF = {"claude": "oauth", "pi": "api"}
# ready: usable as far as RS knows. refused: the provider did not accept the
# credential. limit: the provider's limit is reached; the account's `limit` is
# then {"text": the provider's words, "until": when it ends (seconds since the
# epoch), or None when that is not known}. sign_in_again: a `login` account's
# sign-in ended; no other kind has this state. (service.py ACCOUNT_STATES —
# MIRROR.) While the search service runs, the state is what it holds; the list
# keeps the last one RS read from it.
STATES = ("ready", "refused", "limit", "sign_in_again")
# The provider's words on a limit, cut (service.py AGENT_TEXT_MAX_CHARS — MIRROR).
LIMIT_TEXT_MAX = 2000

# The part of a pi model before its first `/`.
_PROVIDER_RE = re.compile(r"\A[A-Za-z0-9._-]+\Z")
# A setup-token is one line of letters, digits, `-` and `_` (sk-ant-oat01-…).
# The charset is what an env file and the services carry literally; nothing
# else about the token is checked here (Test signs in with it).
_TOKEN_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")
# pi runs a stored key that starts with `!` as a shell command and expands
# `$NAME` in one, so a key is held to the characters of a bearer token
# (RFC 6750), which have neither.
_KEY_RE = re.compile(r"\A[A-Za-z0-9._~+/=-]+\Z")
# The name of a credential file, as credential_path makes it.
CREDENTIAL_NAME = (rf"(?:claude-{CLAUDE_PROVIDER}-oauth|pi-[A-Za-z0-9._-]+-api)"
                   + re.escape(CREDENTIAL_SUFFIX))

PAGE = "Services → Accounts"
HARNESS_BAD = f"the harness must be one of {', '.join(HARNESSES)}"
PROVIDER_BAD = "the provider must be the part of pi's model before the first /"
CLAUDE_PROVIDER_BAD = f"Claude Code's provider is {CLAUDE_PROVIDER} and no other"
TOKEN_BAD = ("that is not a token `claude setup-token` prints (one line of "
             "letters, digits, - and _); nothing was stored")
ID_BAD = f"the account must be one that can be added under {PAGE}"
KEY_BAD = ("that is not an API key pi can use (one line of letters, digits, ., _, ~, "
           "+, /, = and -); nothing was stored")
MISSING = f"there is no account {{label}}; add it under {PAGE}"
NO_SUCH_ACCOUNT = f"there is no such account under {PAGE}"
LIST_DAMAGED = ("the list of accounts kept on the host cannot be used ({why}), so none of "
                f"them is used; adding an account under {PAGE} starts a new list and "
                "deletes the credentials of the old one, so each of the others has to be "
                "added again")
CREDENTIAL_DAMAGED = ("the credential of the account {label} kept on the host {why}, so it "
                      f"was not used; under {PAGE}, Replace stores it again and Remove "
                      "takes the account away")
BUSY = "the accounts are being changed, try again"

# Where the two services kept their own credentials before there were accounts, by
# the names a services backup gives them (`_earlier_path` is their place on the
# host). Nothing reads them.
EARLIER_FILES = ("dev/reviewer/token", "dev/reviewer/pi-keys.json",
                 "search/claude.env", "search/pi-keys.json")


class AccountError(Exception):
    """A refusal whose text is safe to show in the browser."""


class ListDamaged(AccountError):
    pass


# Only public catalog metadata, independent of signed-in models.
PI_PROVIDERS = """
const runtime = await ModelRuntime.create({allowModelNetwork: false});
console.log(JSON.stringify(runtime.getProviders().map(({id, name, auth}) => ({
    id, name, api: Boolean(auth?.apiKey?.login), login: Boolean(auth?.oauth),
    models: runtime.getModels(id).map(({id, name, contextWindow}) => ({id, name,
        ...(Number.isSafeInteger(contextWindow) && contextWindow > 0 ? {contextWindow} : {})}))
}))));
"""


def pi_providers(raw: str) -> list[dict]:
    """The downloaded pi's catalog. Never use it to validate stored records."""
    try:
        rows = json.loads(raw)
    except (ValueError, RecursionError):
        rows = None
    if not isinstance(rows, list) or not rows or not all(
            isinstance(p, dict) and set(p) == {"id", "name", "api", "login", "models"}
            and isinstance(p["models"], list) and all(
                isinstance(m, dict) and set(m) <= {"id", "name", "contextWindow"}
                and all(isinstance(m.get(k), str) and m[k] for k in ("id", "name"))
                and ("contextWindow" not in m or (type(m["contextWindow"]) is int
                     and 0 < m["contextWindow"] <= 2**53 - 1)) for m in p["models"])
            and identity_problem("pi", p["id"]) is None
            and isinstance(p["name"], str) and p["name"]
            and isinstance(p["api"], bool) and isinstance(p["login"], bool)
            for p in rows):
        raise AccountError("The pi provider list is unavailable. Check the pi download.")
    return rows


# --- what an account is ------------------------------------------------------------

def account_id(harness: str, provider: str, kind: str) -> str:
    """The account's one id, which is its credential file's name too (service.py
    account_id — MIRROR). No harness and no kind holds a `-`, so no provider's
    name makes another account's id."""
    return f"{harness}-{provider}-{kind}"


def split_id(aid: str) -> tuple[str, str, str]:
    """(harness, provider, kind) of an account's id."""
    head, _, kind = aid.rpartition("-")
    harness, _, provider = head.partition("-")
    return harness, provider, kind


def id_for_model(harness: str, model: str) -> str:
    """The id of the account a run of this harness on this model signs in with."""
    provider = CLAUDE_PROVIDER if harness == "claude" else search.pi_provider(model)
    return account_id(harness, provider, KIND_OF[harness])


def label(harness: str, provider: str, kind: str | None = None) -> str:
    """The account's name wherever one is shown (service.py account_label — MIRROR)."""
    name = "claude code" if harness == "claude" else f"pi/{provider}"
    return f"{name} ({KINDS[kind or KIND_OF[harness]]})"


def identity_problem(harness: Any, provider: Any) -> str | None:
    if not isinstance(harness, str) or harness not in HARNESSES:
        return HARNESS_BAD
    if harness == "claude":
        return None if provider == CLAUDE_PROVIDER else CLAUDE_PROVIDER_BAD
    if not isinstance(provider, str) or not _PROVIDER_RE.match(provider):
        return PROVIDER_BAD
    return None


def id_problem(aid: str) -> str | None:
    """Why no account an operator adds has this id, or None. It says nothing of
    whether there is one."""
    if aid == LOGIN_ID:
        return None
    harness, provider, kind = split_id(aid)
    if identity_problem(harness, provider) or kind != KIND_OF[harness]:
        return ID_BAD
    return None


def credential_problem(kind: str, value: Any) -> str | None:
    """What is wrong with a credential, or None. Never quotes it."""
    rule, bad = (_TOKEN_RE, TOKEN_BAD) if kind == "oauth" else (_KEY_RE, KEY_BAD)
    return None if isinstance(value, str) and rule.match(value) else bad


def at_once_problem(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 1 <= value <= search.MAX_AT_ONCE:
        return ("how many run at once on an account is a whole number from 1 to "
                f"{search.MAX_AT_ONCE}")
    return None


def _id_of(account: dict) -> str:
    return account_id(account["harness"], account["provider"], account["kind"])


def _label_of(account: dict) -> str:
    return label(account["harness"], account["provider"], account["kind"])


# --- reading ------------------------------------------------------------------------

def _account_ok(a: Any) -> bool:
    if not (isinstance(a, dict)
            and set(a) == {"harness", "provider", "kind", "at_once", "state", "limit"}
            and identity_problem(a["harness"], a["provider"]) is None
            and (a["kind"] == KIND_OF[a["harness"]] or (a["kind"] == "login"
                 and a["harness"] == "pi" and a["provider"] == LOGIN_PROVIDER))
            and at_once_problem(a["at_once"]) is None):
        return False
    return _state_ok(a["state"], a["limit"])


def _state_ok(state: Any, limit: Any) -> bool:
    if state not in STATES:
        return False
    if state != "limit":
        return limit is None
    return (isinstance(limit, dict) and set(limit) == {"text", "until"}
            and isinstance(limit["text"], str)
            and (limit["until"] is None or (isinstance(limit["until"], int)
                                            and not isinstance(limit["until"], bool))))


def held_state(raw: Any) -> dict[str, Any] | None:
    """{"state", "limit"} as the search service reports it for one account, the
    provider's words on one line and cut; None when it is not a state."""
    if not isinstance(raw, dict):
        return None
    state, limit = raw.get("state"), raw.get("limit")
    if isinstance(limit, dict) and isinstance(limit.get("text"), str):
        text = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in limit["text"])
        limit = {"text": " ".join(text.split())[:LIMIT_TEXT_MAX], "until": limit.get("until")}
    return {"state": state, "limit": limit} if _state_ok(state, limit) else None


def _limit_over(a: dict) -> bool:
    return (a["state"] == "limit" and a["limit"]["until"] is not None
            and a["limit"]["until"] <= time.time())


def read(path: Path | None = None) -> list[dict[str, Any]]:
    """The accounts, without their credentials ([] when there is no list); one
    whose limit's time has passed is `ready`. ListDamaged when the list is there
    but not one RS wrote."""
    try:
        data = json.loads((path or paths.accounts_file()).read_bytes())
    except FileNotFoundError:
        return []
    except OSError as e:
        raise ListDamaged(LIST_DAMAGED.format(
            why=f"it cannot be read: {e.strerror or 'read failed'}")) from None
    except (ValueError, RecursionError):
        raise ListDamaged(LIST_DAMAGED.format(why="it is not valid JSON")) from None
    if not (isinstance(data, dict) and set(data) == {"version", "accounts"}
            and not isinstance(data["version"], bool) and data["version"] == LIST_VERSION
            and isinstance(data["accounts"], list) and all(map(_account_ok, data["accounts"]))
            and len(set(map(_id_of, data["accounts"]))) == len(data["accounts"])):
        raise ListDamaged(LIST_DAMAGED.format(why="it does not have the expected shape"))
    return [{**a, "state": "ready", "limit": None} if _limit_over(a) else a
            for a in data["accounts"]]


def credential_path(aid: str) -> Path:
    return paths.accounts_dir() / (aid + CREDENTIAL_SUFFIX)


def read_credential(aid: str, path: Path | None = None) -> str:
    """The credential of one account. AccountError when its file is missing or
    not one RS wrote."""
    harness, provider, kind = split_id(aid)
    why = None
    try:
        text = (path or credential_path(aid)).read_text()
    except FileNotFoundError:
        why = "is missing"
    except (OSError, ValueError):
        why = "cannot be read"
    else:
        value = text.strip()
        if text == value + "\n" and credential_problem(kind, value) is None:
            return value
        why = "is not one RS wrote"
    raise AccountError(CREDENTIAL_DAMAGED.format(label=label(harness, provider, kind), why=why))


def credential_for(harness: str, provider: str) -> str | None:
    """The credential a run on this harness and provider signs in with, or None
    when there is no such account."""
    aid = account_id(harness, provider, KIND_OF[harness])
    return read_credential(aid) if any(_id_of(a) == aid for a in read()) else None


def claude_token() -> str | None:
    return credential_for("claude", CLAUDE_PROVIDER)


def pi_keys() -> dict[str, str]:
    """{provider: API key} of every account of pi's."""
    return {a["provider"]: read_credential(_id_of(a)) for a in read() if a["kind"] == "api"}


def service_record() -> str:
    """The accounts as the search service is handed them, without a credential
    (service.py read_accounts — MIRROR)."""
    return json.dumps({"version": SERVICE_VERSION, "accounts": {
        _id_of(a): {k: a[k] for k in ("at_once", "state", "limit")} for a in read()}}) + "\n"


def find(aid: str) -> dict[str, Any]:
    account = next((a for a in read() if _id_of(a) == aid), None)
    if account is None:
        raise AccountError(NO_SUCH_ACCOUNT)
    return account


def _with_states(held: dict[str, dict]) -> list[dict[str, Any]]:
    """The accounts, each with its state in `held` ({id: held_state's}) where
    there is one."""
    return [{**a, **held.get(_id_of(a), {})} for a in read()]


def public_view(held: dict[str, dict]) -> list[dict[str, Any]]:
    """The accounts as a page or a listing shows them: each with its id, its
    label, its state (`held`: what the running search service holds) and what is
    wrong with its credential ("" when nothing is), never the credential."""
    rows = []
    for a in _with_states(held):
        try:
            if a["kind"] != "login":
                read_credential(_id_of(a))
            problem = ""
        except AccountError as e:
            problem = str(e)
        rows.append({"id": _id_of(a), "label": _label_of(a), **a, "problem": problem})
    return sorted(rows, key=lambda r: r["id"])


# --- writing (under the lock) ---------------------------------------------------------

@contextlib.contextmanager
def _worded(what: str) -> Iterator[None]:
    try:
        yield
    except OSError as e:
        raise AccountError(f"{what} ({e.strerror or 'file error'})") from None


@contextlib.contextmanager
def lock(blocking: bool = True) -> Iterator[None]:
    """Serialize the writers, between the broker and the host command. Holders do
    FILE work only. `blocking=False` is the broker's form: one attempt, then a
    refusal."""
    with _worded("the accounts on the host cannot be locked"):
        paths.accounts_lock().parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(paths.accounts_lock(), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        with _worded("the accounts on the host cannot be locked"):
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                raise AccountError(BUSY) from None
        yield
    finally:
        os.close(fd)


def _write(accounts: list[dict]) -> None:
    """Store the list; none left removes the file."""
    with _worded("the list of accounts cannot be stored on the host"):
        if accounts:
            search._write_atomic(paths.accounts_file(), json.dumps(
                {"version": LIST_VERSION, "accounts": accounts}, indent=2, sort_keys=True) + "\n")
        else:
            paths.accounts_file().unlink(missing_ok=True)


def _change(aid: str, **fields: Any) -> None:
    find(aid)
    _write([{**a, **fields} if _id_of(a) == aid else a for a in read()])


def store(harness: str, provider: str, credential: str) -> str:
    """Add an account, or replace the credential of the one there is (it keeps
    its number at once); either way it is `ready`. Over a damaged list a new one
    starts, as its error says. Returns the account's id. The values are checked
    first."""
    kind = KIND_OF[harness]
    aid = account_id(harness, provider, kind)
    try:
        accounts = read()
    except ListDamaged:
        accounts = []
        with _worded("the credentials of the damaged list cannot be deleted"):
            for path in list(paths.accounts_dir().iterdir()):
                if re.fullmatch(CREDENTIAL_NAME, path.name):
                    path.unlink()
    with _worded("the credential cannot be stored on the host"):
        search._write_atomic(credential_path(aid), credential + "\n")
    _store_record(accounts, aid)
    return aid


def store_login() -> None:
    _store_record(read(), LOGIN_ID)


def _store_record(accounts: list[dict], aid: str) -> None:
    harness, provider, kind = split_id(aid)
    old = next((a for a in accounts if _id_of(a) == aid), None)
    _write([a for a in accounts if a is not old] + [
        {"harness": harness, "provider": provider, "kind": kind,
         "at_once": old["at_once"] if old else search.DEFAULT_AT_ONCE,
         "state": "ready", "limit": None}])


def set_at_once(aid: str, at_once: int) -> None:
    _change(aid, at_once=at_once)


def set_state(aid: str, state: str, limit: dict[str, Any] | None = None) -> None:
    """`ready`, `refused`, or `limit` with its `limit` (held_state's)."""
    _change(aid, state=state, limit=limit)


def keep_states(held: dict[str, dict]) -> None:
    """Store the states the running search service holds, when they differ."""
    accounts = _with_states(held)
    if accounts != read():
        _write(accounts)


def remove(aid: str) -> None:
    find(aid)
    with _worded("the credential cannot be removed on the host"):
        if aid != LOGIN_ID:
            credential_path(aid).unlink(missing_ok=True)
    _write([a for a in read() if _id_of(a) != aid])


# --- the earlier stores ----------------------------------------------------------------

def _earlier_path(name: str) -> Path:
    folder, _, rest = name.partition("/")
    return {"dev": paths.gitea_dir, "search": paths.search_dir}[folder]() / rest


def _earlier_shown(name: str) -> str:
    return f"{_earlier_path(name).relative_to(paths.data_root())} in RS's data folder"


def earlier_files() -> list[str]:
    """Those of EARLIER_FILES that are still there, as they are shown."""
    return [_earlier_shown(n) for n in EARLIER_FILES if os.path.lexists(_earlier_path(n))]


def delete_earlier_files() -> list[str]:
    """Delete them, each by its name; the ones that were there."""
    there = earlier_files()
    for name in EARLIER_FILES:
        with _worded(f"{_earlier_shown(name)} cannot be deleted"):
            _earlier_path(name).unlink(missing_ok=True)
    return there
