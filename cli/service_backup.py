"""service_backup — one encrypted backup of every shared service, and its restore.

One file covers Gitea, Aldine, the search service and the MCP servers RS runs:
each one's data and the state RS keeps for it on the host. The file is a gpg
(AES-256) encrypted tar:

  manifest.json         the format, the date, each service's version, and every
                        data folder inside with its unpacked size
  state/<name>          the host state files, only names of _STATE_FILES
  gitea/ aldine-data/ aldine-secrets/ search-conversations/ mcp/<server>/
                        one folder per data volume, named by service

Not inside: Gitea's package store (the built images) and what Gitea rebuilds by
itself (its search index and queues), the search service's inner Docker store,
the installed packages of MCP servers (a restore installs them again at their
recorded version), the master password, the projects and RS's own settings.

Every volume is read and written only by a helper container (RS's base image,
which carries gpg and GNU tar) that has no network and mounts what that one
step needs. The passphrase reaches it on stdin, never on a command line.

The file travels to and from a browser through one volume the web UI's
container mounts too (TRANSFER_VOLUME). The folder the backups are kept in is
never mounted there. A file a browser sent is restored only onto a machine
whose services hold nothing (restore_uploaded); the host command (restore)
replaces what is there.

It imports rscore, like the broker and research.py do; rscore imports it only
inside _clear_cut_off_restore, once a restore was cut off.
Refusals and failures are ValidationError / HarnessError, whose texts can reach
a browser: no host path, no host command.
"""

from __future__ import annotations

import contextlib
import datetime
import errno
import fcntl
import hashlib
import io
import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

import accounts
import aldine
import gitea
import mcp_run
import mcp_servers
import paths
import rscore
import search
from rscore import HarnessError, ValidationError

# The file's own format. A file with a higher number is refused, so it is raised
# whenever an older RS could not restore what a newer one writes.
ARCHIVE_FORMAT = 2
MANIFEST = "manifest.json"
STATE = "state"

# One fixed name: the rename onto it is what keeps exactly one backup.
BACKUP_NAME = "services.gpg"


def _safety_dir() -> Path:
    """What a restore replaces is kept here first, one dated file per restore, so a
    second attempt never overwrites the first one's way back."""
    return paths.backups_dir() / "pre-restore"


# The volume the stopped services are copied into before anything is encrypted,
# and the helper container. Both by fixed name, so what a killed backup left is
# found and removed by the next one.
COPY_VOLUME = "rs-service-backup"
HELPER_CONTAINER = "rs-service-backup-helper"
OWNER_LABEL = "research.service-backup"

# The one file on its way to or from a browser. The web UI's container mounts
# the volume read-write (docker-compose.yml, which makes it; webui/server.py
# has the same file name), so nothing in it is trusted: the helper opens the
# file without following a link or waiting on a pipe, and refuses anything
# that is not a plain file.
TRANSFER_VOLUME = "rs-services-transfer"
TRANSFER_NAME = "services.gpg"

# The services in the order they are copied and restored.
SERVICES = ("gitea", "aldine", "search", "mcp")
TITLES = {"gitea": "Gitea", "aldine": "Aldine", "search": "the runner",
          "mcp": "the MCP servers"}
GITEA_FOLDER = "gitea"
MCP_FOLDER_PREFIX = "mcp/"
# The folders with a fixed volume; Gitea's volume name and the MCP servers'
# are looked up (_volumes).
_FIXED_VOLUMES = {
    "aldine": {"aldine-data": aldine.DATA_VOLUME, "aldine-secrets": aldine.SECRETS_VOLUME},
    "search": {"search-conversations": search.CONVERSATIONS_VOLUME},
}
# Left out of Gitea's data, relative to its volume.
_GITEA_LEFT_OUT = ("gitea/packages", "gitea/indexers", "gitea/queues")


# --- the state files ----------------------------------------------------------

def _token_problem(path: Path) -> str | None:
    text = path.read_text().strip()
    return None if text and "\n" not in text else "it does not hold one token"


def _empty_problem(path: Path) -> str | None:
    return None if path.stat().st_size == 0 else "it should be empty"


def _json_problem(kind: type) -> Callable[[Path], "str | None"]:
    def check(path: Path) -> str | None:
        data = json.loads(path.read_bytes())
        return None if isinstance(data, kind) else "it does not have the expected shape"
    return check


def _judged_problem(judge: Callable[[bytes], tuple]) -> Callable[[Path], "str | None"]:
    def check(path: Path) -> str | None:
        state, _data, why = judge(path.read_bytes())
        if state == mcp_servers.NEWER:
            return "it was written by a newer version of RS"
        return why
    return check


def _read_problem(read: Callable[[Path], Any]) -> Callable[[Path], "str | None"]:
    """The check of a file whose own reader raises a worded refusal."""
    def check(path: Path) -> str | None:
        try:
            read(path)
        except ValidationError as e:    # a ValueError, which _check_state words as damage
            return str(e)
        return None
    return check


# One path component: never `.` or `..`, no separator.
_NAME = r"(?!\.{1,2}(?:/|$))[A-Za-z0-9._-]+"
_SERVER = r"[a-z][a-z0-9-]*"
# Every state file there is: (service, its name in the backup, the check its
# reader in RS applies). Nothing else is backed up, and a restore writes no other
# name. The first part of a name says where the file is on the host (_PLACES).
_STATE_FILES = tuple((service, re.compile(name), problem) for service, name, problem in (
    ("gitea", r"dev/(?:admin|operator|issue-reader|image-reader)\.token", _token_problem),
    ("gitea", rf"dev/tokens/{_NAME}\.token", _token_problem),
    ("gitea", r"dev/reviewer/choice\.json", _read_problem(rscore.read_reviewer_choice)),
    ("gitea", rf"dev/mirrors/{_NAME}", _empty_problem),
    ("gitea", r"dev/attachments\.json", _json_problem(list)),
    ("gitea", r"dev/(?:active-forks|fetch-repos|image-dockerfiles)\.json",
     _json_problem(dict)),
    ("gitea", rf"reviews/{_NAME}/(?:pr-[0-9]+-[0-9]+-(?:[0-9a-f]+|unknown)"
              r"|commit-[0-9a-f]+|[0-9]+)\.json", _json_problem(dict)),
    ("aldine", r"aldine/on", _empty_problem),
    ("aldine", r"aldine/app\.env", _read_problem(aldine.read_token)),
    ("search", r"search/on", _empty_problem),
    ("search", r"search/settings\.json",
     _read_problem(lambda p: search.read_settings(rscore._account_choice_problem,
                                                  accounts.id_for_model, p))),
    ("search", r"search/vpn\.json", _read_problem(search.read_exits_file)),
    ("search", r"search/provider-keys\.json", _read_problem(search.read_provider_keys)),
    ("search", r"accounts/accounts\.json", _read_problem(accounts.read)),
    ("search", r"accounts/" + accounts.CREDENTIAL_NAME,
     _read_problem(lambda p: accounts.read_credential(
         p.name[:-len(accounts.CREDENTIAL_SUFFIX)], p))),
    ("mcp", rf"mcp-run/{_SERVER}\.env",
     _read_problem(lambda p: mcp_run.read_env(p.name[:-len(mcp_run.ENV_SUFFIX)], p))),
    ("mcp", r"mcp-servers\.json", _judged_problem(mcp_servers.judge)),
    ("mcp", r"mcp-grants\.json", _judged_problem(mcp_servers.judge_grants)),
))
_STATE_ROOTS = {"gitea": ("dev", "reviews"), "aldine": ("aldine",),
                "search": ("search", "accounts"),
                "mcp": ("mcp-run", "mcp-servers.json", "mcp-grants.json")}
_PLACES: dict[str, Callable[[], Path]] = {
    "dev": paths.gitea_dir, "reviews": paths.gitea_reviews_dir,
    "aldine": paths.aldine_dir,
    "search": paths.search_dir, "accounts": paths.accounts_dir,
    "mcp-run": paths.mcp_run_env_dir, "mcp-servers.json": paths.mcp_servers_file,
    "mcp-grants.json": paths.mcp_grants_file}
# The older list of MCP servers, which RS no longer has. A backup an earlier
# RS made may hold it: a restore leaves it out and says so.
OLDER_MCP_LIST = "mcp-registry.json"
OLDER_MCP_LIST_LEFT_OUT = ("the older list of MCP servers (RS no longer has it; a server on it "
                           "that is still needed is added again in Services → MCP)")
# Likewise the credentials the security review and the search service each kept
# (accounts.EARLIER_FILES).
EARLIER_CREDENTIALS_LEFT_OUT = ("the tokens and API keys the security review and the search "
                                "service signed in with (RS now keeps accounts; add them under "
                                "Services → Accounts)")
# In those folders and left out on purpose: the record of a Gitea upgrade (it
# describes volumes of this host) and a writer's temporary file.
_STATE_LEFT_OUT = re.compile(r"dev/gitea-upgrade\.json|.*\.tmp")


def _state_rule(name: str) -> tuple | None:
    return next((r for r in _STATE_FILES if r[1].fullmatch(name)), None)


def _state_path(name: str) -> Path:
    """Where the state file of that name in a backup is on the host."""
    root, _, rest = name.partition("/")
    return _PLACES[root]() / rest


def _in_data_folder(path: Path) -> str:
    """A host file as a text for the browser names it."""
    return f"{path.relative_to(paths.data_root())} in RS's data folder"


def _state_names(service: str, *, warn: bool = False) -> list[str]:
    """The state files a service has now, by their fixed names."""
    found = []
    places = {place() for place in _PLACES.values()}
    for root in _STATE_ROOTS[service]:
        top = _PLACES[root]()
        here: list[tuple[str, Path]] = []
        if root.endswith(".json"):
            here = [(root, top)] if os.path.lexists(top) else []
        else:
            for d, dirs, files in os.walk(top):
                # A folder inside this one with names of its own is its root's.
                dirs[:] = [x for x in dirs if Path(d) / x not in places]
                here += [(f"{root}/{(Path(d) / f).relative_to(top).as_posix()}", Path(d) / f)
                         for f in files + [x for x in dirs
                                           if os.path.islink(os.path.join(d, x))]]
        for name, path in here:
            if _state_rule(name):
                if not stat.S_ISREG(path.lstat().st_mode):
                    raise ValidationError(f"{_in_data_folder(path)} is not a plain file, so "
                                          "it can neither be backed up nor replaced; "
                                          "nothing was changed")
                found.append(name)
            elif warn and not _STATE_LEFT_OUT.fullmatch(name):
                print(f"warning: {_in_data_folder(path)} is not a file RS knows; it is not "
                      "in the backup", file=sys.stderr)
    return sorted(found)


def _check_state(name: str, path: Path, shown: str, check: Callable | None = None) -> None:
    """Read one state file through the check its own reader applies, or `check`.
    `shown` names the file in the refusal."""
    try:
        problem = (check or _state_rule(name)[2])(path)
    except OSError as e:
        problem = f"it cannot be read: {e.strerror or 'read failed'}"
    except (ValueError, RecursionError):
        problem = "it is damaged"
    except _REFUSALS as e:
        problem = str(e)
    if problem:
        raise ValidationError(f"{shown} cannot be used ({problem}); "
                              "nothing was changed")


# --- errors -------------------------------------------------------------------

# What RS's own service routines raise; every text is safe for the browser.
_REFUSALS = (accounts.AccountError, aldine.AldineError, search.SearchError, mcp_run.RunError,
             mcp_servers.ServerListError, gitea.GiteaError)


@contextlib.contextmanager
def _worded() -> Iterator[None]:
    """Turn what the helpers raise into the two error types a verb may raise."""
    try:
        yield
    except _REFUSALS as e:
        raise ValidationError(str(e)) from None
    except OSError as e:
        raise HarnessError("a file or Docker could not be used",
                           e.strerror or type(e).__name__) from None
    except SystemExit as e:
        raise HarnessError("the operation stopped", _reason(e)) from None


def _reason(e: BaseException) -> str:
    """One line on a failure, for an error text."""
    if isinstance(e, HarnessError):
        return e.log_msg + (f" ({e.client_detail})" if e.client_detail else "")
    if isinstance(e, (ValidationError, *_REFUSALS)):
        return str(e)
    if isinstance(e, KeyboardInterrupt):
        return "it was interrupted"
    # die() already printed its line, which can hold a host command; any other
    # exception's text can hold a path.
    return "the operation's log has the reason"


def _start(work: Callable[[], Any]) -> str | None:
    """Run one of RS's start routines; why it failed, or None."""
    try:
        work()
        return None
    except BaseException as e:
        if not isinstance(e, (SystemExit, HarnessError, ValidationError, *_REFUSALS)):
            print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return _reason(e)


# --- docker -------------------------------------------------------------------

def _docker(cmd: list[str], what: str, deadline: float | None = None) -> None:
    r = rscore._mcp_docker(["docker", *cmd], deadline)
    if r.returncode != 0:
        print((r.stderr or "").strip(), file=sys.stderr)
        raise HarnessError(what)


def _helper(script: str, *, args: tuple = (), mounts: tuple = (), stdin: bytes = b"",
            stdout: Any = subprocess.PIPE) -> subprocess.CompletedProcess:
    """Run a script in the helper container: root (the volumes hold files of
    several owners), no network, only the given mounts, and /x in memory for
    what must not reach a disk. It can make no device file: a backup holds
    none, and one a file brought along would reach the service's container."""
    cmd = ["docker", "run", "--rm", "-i", "--pull", "never", "--name", HELPER_CONTAINER,
           "--label", f"{OWNER_LABEL}=1", "--network", "none", "--user", "0:0",
           "--cap-drop", "MKNOD", "--tmpfs", "/x:mode=0700", "--entrypoint", "bash"]
    for m in mounts:
        cmd += ["-v", m]
    return subprocess.run([*cmd, rscore.MINIMAL_BASE_IMAGE, "-c", script, "bash", *args],
                          input=stdin, stdout=stdout, stderr=subprocess.PIPE)


def _helped(what: str, script: str, **kw: Any) -> bytes:
    r = _helper(script, **kw)
    if r.returncode != 0:
        print(r.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
        raise HarnessError(what)
    return r.stdout or b""


def _drop_leftovers(deadline: float | None = None) -> None:
    """Remove the helper container and the copy volume, by their names; one RS
    did not make here is refused."""
    for kind, name, rm in (("container", HELPER_CONTAINER, ["rm", "-f"]),
                           ("volume", COPY_VOLUME, ["volume", "rm"])):
        fmt = "{{json .Config.Labels}}" if kind == "container" else "{{json .Labels}}"
        r = rscore._mcp_docker(["docker", kind, "inspect", "-f", fmt, name], deadline)
        if r.returncode != 0:
            continue
        if rscore._mcp_run_labels(r.stdout.strip()).get(OWNER_LABEL) != "1":
            raise ValidationError(f"a {kind} named {name} exists that RS did not make for "
                                  "a backup, so nothing was changed; it has to be removed "
                                  "or renamed on the host first")
        _docker([*rm, name], f"the {kind} {name} of an earlier backup could not be removed",
                deadline)


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    """One backup or restore at a time: two would start each other's stopped
    services in the middle of a copy."""
    paths.service_backup_lock().parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(paths.service_backup_lock(), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValidationError("another backup or restore of the services is running; "
                                  "try again when it finishes") from None
        yield
    finally:
        os.close(fd)


# --- the archive (inside the helper) --------------------------------------------

# gpg keeps its own files in the in-memory /x, and the passphrase is a 0600
# file there.
_GPG = r"""
set -euo pipefail
umask 077
export GNUPGHOME=/x/gnupg
mkdir "$GNUPGHOME"
cat > /x/pp
"""
# Compression off: git objects and attachments are compressed already.
_ENCRYPT_SCRIPT = _GPG + r"""
tar -C /copy -c --numeric-owner -- "$@" \
  | gpg --batch --quiet --symmetric --cipher-algo AES256 --compress-algo none \
        --pinentry-mode loopback --passphrase-file /x/pp > /out.gpg
"""
_PYTHON = "/opt/conda/bin/python3 -I -c"       # the base image's own
# What the helper ends with when the transfer volume holds, at the file's name,
# something other than a plain file, or no room for it.
_ODD_FILE, _NO_ROOM, _NO_FILE = 12, 13, 14
# Run the rest of the command line on a file opened without following a link
# and without waiting on a pipe.
_OPEN_PY = f"""
import os, stat, sys
try:
    fd = os.open(sys.argv[1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
except FileNotFoundError:
    sys.exit({_NO_FILE})
except OSError:
    sys.exit({_ODD_FILE})
if not stat.S_ISREG(os.fstat(fd).st_mode):
    sys.exit({_ODD_FILE})
os.dup2(fd, 0)
os.execvp(sys.argv[2], sys.argv[2:])
"""
# Decrypt to the end and unpack the named members. ONLY THE EXIT STATUS COUNTS:
# gpg writes an altered file's contents out in full before it reports it. tar's
# side reads to the end whatever tar does, so that gpg's status is gpg's own.
_GPG_FAILED, _TAR_FAILED = 10, 11
_DECRYPT = _GPG + f"open='{_OPEN_PY}'" + r"""
from=$1; into=$2; shift 2
set +e
""" + _PYTHON + r""" "$open" "$from" \
  gpg --batch --quiet --decrypt --pinentry-mode loopback --passphrase-file /x/pp \
  | { tar -C "$into" -x -p --numeric-owner -- "$@" 2> /x/tar; rc=$?; cat > /dev/null; exit $rc; }
st=("${PIPESTATUS[@]}")
set -e
""" + f"""
case "${{st[0]}}" in {_ODD_FILE}|{_NO_FILE}) exit "${{st[0]}}";; esac
if [ "${{st[0]}}" -ne 0 ]; then exit {_GPG_FAILED}; fi
if [ "${{st[1]}}" -ne 0 ]; then cat /x/tar >&2; exit {_TAR_FAILED}; fi
"""
# The whole file checked; the manifest and the state come out on stdout, and
# only once the file proved good.
_CHECK_SCRIPT = ("mkdir /x/out\n" + _DECRYPT
                 + f"tar -C /x/out -c {MANIFEST} {STATE}\n")


def _encrypt(members: list[str], passphrase: str, part: Path) -> None:
    _helped("the backup could not be written", _ENCRYPT_SCRIPT, args=tuple(members),
            mounts=(f"{COPY_VOLUME}:/copy:ro", f"{part}:/out.gpg"),
            stdin=passphrase.encode())


@dataclass(frozen=True)
class _Archive:
    """A backup file as the helper gets at it: the mount and the name in it."""
    mount: str
    name: str


def _kept(path: Path) -> _Archive:
    """A file in a folder of the host."""
    return _Archive(f"{path}:/in.gpg:ro", "/in.gpg")


_UPLOADED = _Archive(f"{TRANSFER_VOLUME}:/transfer:ro", f"/transfer/{TRANSFER_NAME}")


def _decrypt(script: str, archive: _Archive, passphrase: str, *, args: tuple,
             mounts: tuple = (), stdout: Any) -> None:
    r = _helper(script, args=(archive.name, *args), mounts=(archive.mount, *mounts),
                stdin=passphrase.encode(), stdout=stdout)
    if r.returncode == 0:
        return
    if r.returncode == _ODD_FILE:
        raise ValidationError(_ODD_TRANSFER)
    if r.returncode == _NO_FILE:
        raise ValidationError("the uploaded file is not there any more; nothing was changed")
    print(r.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
    if r.returncode == _GPG_FAILED:
        raise HarnessError("the backup did not open", "the passphrase is wrong, or the "
                           "file is damaged or was altered")
    if r.returncode == _TAR_FAILED:
        raise HarnessError("the backup did not unpack", "the file opened, but it is not a "
                           "backup of the services, or there was no room to unpack it")
    raise HarnessError("the backup could not be read")


def _check_backup(archive: _Archive, passphrase: str, stdout: Any) -> None:
    _decrypt(_CHECK_SCRIPT, archive, passphrase, args=("/x/out", MANIFEST, STATE),
             stdout=stdout)


# --- the file on its way to or from a browser -----------------------------------

_ODD_TRANSFER = (f"the volume {TRANSFER_VOLUME}, which carries the file to and from the "
                 "browser, holds a link, a pipe or a folder at the file's name; RS never puts "
                 "one there, so something else wrote to the web UI's storage. Nothing was read "
                 "or changed; it has to be removed on the host first")
# Remove what an earlier transfer left; `put` then copies the kept backup in,
# under a name that must not exist, owned like the folder (by the web UI) and
# with the backup's own time, which names the downloaded file.
_TRANSFER_PY = f"""
import os, shutil, stat, sys
name = "/transfer/{TRANSFER_NAME}"
try:
    if not stat.S_ISREG(os.lstat(name).st_mode):
        sys.exit({_ODD_FILE})
    os.unlink(name)
except FileNotFoundError:
    pass
if sys.argv[1] == "put":
    with open("/in.gpg", "rb") as kept:
        have, free = os.fstat(kept.fileno()), os.statvfs("/transfer")
        if free.f_bavail * free.f_frsize < have.st_size:
            sys.exit({_NO_ROOM})
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(kept, out)
                out.flush()
                to = os.stat("/transfer")
                os.fchown(fd, to.st_uid, to.st_gid)
                os.utime(fd, ns=(have.st_mtime_ns, have.st_mtime_ns))
        except BaseException:
            os.unlink(name)
            raise
"""


def _require_transfer_volume() -> None:
    """Never made here: a helper's mount would make it with the wrong owner."""
    if not rscore.volume_exists(TRANSFER_VOLUME):
        raise ValidationError(f"the volume {TRANSFER_VOLUME}, which carries the file to and "
                              "from the browser, is missing; it is made with the web UI")


def _transfer(step: str, what: str, *mounts: str) -> None:
    r = _helper(f'{_PYTHON} "$@"', args=(_TRANSFER_PY, step),
                mounts=(f"{TRANSFER_VOLUME}:/transfer", *mounts))
    if r.returncode == 0:
        return
    if r.returncode == _ODD_FILE:
        raise ValidationError(_ODD_TRANSFER)
    if r.returncode == _NO_ROOM:
        raise ValidationError("there is not enough free disk space for the copy the download "
                              "is read from; nothing was copied")
    print(r.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
    raise HarnessError(what)


def copy_for_download(progress=None) -> None:
    """Put a copy of the kept backup, encrypted as it is, where the web UI can
    read it. The web UI removes it once it was downloaded."""
    progress = progress or rscore._NULL_PROGRESS
    with _worded(), _lock():
        _drop_leftovers()
        _require_image()
        _require_transfer_volume()
        kept = paths.backups_dir() / BACKUP_NAME
        if not kept.is_file():
            raise ValidationError("no backup is kept any more")
        progress.step("copy", "copying the backup for the download")
        _transfer("put", "the backup could not be copied for the download",
                  f"{kept}:/in.gpg:ro")


# --- what is here ---------------------------------------------------------------

def _run_servers() -> dict[str, dict]:
    """The MCP servers RS runs: {name: entry}."""
    return {n: e for n, e in sorted(mcp_servers.load()["servers"].items())
            if mcp_servers.is_run(e)}


def _volumes(service: str) -> dict[str, str]:
    """{archive folder: volume} of the data a service has on this host. A
    volume of one of RS's names that RS did not make is refused."""
    if service == "gitea":
        volume = rscore._gitea_data_volume()
        return {GITEA_FOLDER: volume} if rscore.volume_exists(volume) else {}
    if service == "mcp":
        out = {}
        for name in _run_servers():
            owner = rscore._mcp_run_volume(name, None)
            if owner not in (None, name):
                raise rscore._mcp_run_foreign("volume", mcp_run.volume_name(name), name)
            if owner == name:
                out[MCP_FOLDER_PREFIX + name] = mcp_run.volume_name(name)
        return out
    out = {f: v for f, v in _FIXED_VOLUMES[service].items() if rscore.volume_exists(v)}
    if service == "search" and out:
        rscore._search_conversations_volume_up()        # it exists: refuses a foreign one
    return out


def _data_volume_service(volume: str) -> str | None:
    """The service a Docker volume holds the data of, by the names RS gives."""
    if rscore._GITEA_DATA_VOLUME_RE.fullmatch(volume):
        return "gitea"
    if volume.startswith(mcp_run.PREFIX) and volume.endswith(mcp_run.VOLUME_SUFFIX):
        return "mcp"
    return next((s for s, fixed in _FIXED_VOLUMES.items() if volume in fixed.values()), None)


def _empty_record(name: str, path: Path) -> bool:
    """Whether a state file is one of the MCP lists (the older one included)
    with nothing on it. A fresh install has no state file at all; these stay
    behind, empty, when their last entry is removed."""
    key = {"mcp-servers.json": "servers", "mcp-grants.json": "projects",
           "mcp-registry.json": "mcps"}.get(name)
    if key is None:
        return False
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(data, dict) and data.get(key) == {}


def found_here(deadline: float | None = None) -> list[str]:
    """The service data this machine has, one text per service: its data
    volumes, named on a list or not, and its state files that hold something.
    What a restore that was cut off had left does not count (the next one
    removes it first). One Docker call and a few small files: the broker runs it
    on its accept thread, under its `deadline`."""
    out = []
    with _worded():
        r = rscore._mcp_docker(["docker", "volume", "ls", "--format", "{{.Name}}"], deadline)
        if r.returncode != 0:
            raise ValidationError(rscore._MCP_HOST_DOWN)
        left = _read_record() or {"volumes": [], "state": {}}
        volumes = sorted(set(r.stdout.split()) - set(left["volumes"]))
        for s in SERVICES:
            found = [f"the volume {v}" for v in volumes if _data_volume_service(v) == s]
            records = [n for n in _state_names(s) if not _empty_record(n, _state_path(n))
                       and _digest(_state_path(n)) != left["state"].get(n)]
            if records:
                found.append(f"the record {_in_data_folder(_state_path(records[0]))}" + (
                    f" and {len(records) - 1} more" if records[1:] else ""))
            if found:
                out.append(f"{TITLES[s]} ({', '.join(found)})")
    return out


def refuse_found(deadline: float | None = None) -> None:
    found = found_here(deadline)
    if found:
        raise ValidationError(
            "this machine already has data of " + "; ".join(found) + ". A restore from the "
            "browser replaces nothing, so nothing was changed. The Backup dialog on the "
            "Services page says how a restore over existing services is done")


# --- what a restore that was cut off had left ------------------------------------
#
# A restore from the browser that fails removes what it had put in place. One that
# is killed, or that loses power, cannot: so it first writes down what it is about
# to make (paths.service_restore_record_file), and the next operation that would meet
# the leftovers removes them. The record names each state file with the digest of
# what the restore puts there: a file the operator has stored since, or an empty
# list the restore had not replaced yet, is not the restore's and stays.

_RECORD_DAMAGED = ("the record of a restore that was cut off, {name} in RS's data folder, is damaged, "
                   "so what that restore had left cannot be told from other data; nothing was "
                   "removed, and the record has to be removed on the host first")


def _digest(path: Path) -> str:
    """The SHA-256 of a plain file's bytes; "" when there is none at that name."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return ""
    except FileNotFoundError:
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sync_folder(folder: Path) -> None:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_record(volumes: list[str], files: dict[str, Path]) -> None:
    """Record what the restore is about to make, on the disk before it makes it."""
    record = paths.service_restore_record_file()
    part = record.with_name(record.name + ".tmp")
    with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600),
              "w") as f:
        json.dump({"volumes": volumes, "state": {n: _digest(p) for n, p in files.items()}}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part, record)
    _sync_folder(record.parent)


def _drop_record() -> None:
    """Everything done so far reaches the disk before the record goes, and the
    record is gone from the disk before a service starts: one that came back
    after a power loss would name data in use."""
    os.sync()
    paths.service_restore_record_file().unlink()
    _sync_folder(paths.service_restore_record_file().parent)


def _read_record() -> dict | None:
    """The record, or None without one. It decides what is removed, so one that
    names anything but data of a service is refused whole."""
    path = paths.service_restore_record_file()
    try:
        data = json.loads(path.read_bytes()) if stat.S_ISREG(path.lstat().st_mode) else None
    except FileNotFoundError:
        return None
    except (ValueError, RecursionError):
        data = None
    if not (isinstance(data, dict) and set(data) == {"volumes", "state"}
            and isinstance(data["volumes"], list) and isinstance(data["state"], dict)
            and all(isinstance(v, str) and _data_volume_service(v) for v in data["volumes"])
            and all(_state_rule(n) and isinstance(d, str) and re.fullmatch(r"[0-9a-f]{64}", d)
                    for n, d in data["state"].items())):
        raise ValidationError(_RECORD_DAMAGED.format(name=path.name))
    return data


def _finish_cut_off(progress, deadline: float | None = None) -> None:
    """Remove the restore's private folder, what the record names, then the
    record; nothing while a container uses one of the volumes. The caller holds
    the lock. Cut off itself, it is finished by running it again."""
    record = _read_record()
    if record is None:
        return
    r = rscore._mcp_docker(["docker", "volume", "ls", "--format", "{{.Name}}"], deadline)
    if r.returncode != 0:
        raise ValidationError(rscore._MCP_HOST_DOWN)
    volumes = [v for v in record["volumes"] if v in r.stdout.split()]
    for volume in volumes:
        r = rscore._mcp_docker(["docker", "ps", "-a", "--filter", f"volume={volume}",
                                "--format", "{{.Names}}"], deadline)
        if r.returncode != 0:
            raise ValidationError(rscore._MCP_HOST_DOWN)
        users = [c for c in r.stdout.split() if c != HELPER_CONTAINER]
        if users:
            raise ValidationError(
                f"a restore that was cut off had left the volume {volume}, and the container "
                f"{users[0]} uses it, so nothing was removed; that container has to be removed "
                "on the host first")
    progress.step("leftovers", "removing what a restore that was cut off had left")
    _remove_staged_folders()            # first: it can refuse too
    _drop_leftovers(deadline)
    for volume in volumes:
        _docker(["volume", "rm", volume], f"the volume {volume}, which a restore that did not "
                                          "finish had left, could not be removed", deadline)
    for name, digest in record["state"].items():
        if _digest(_state_path(name)) == digest:
            _state_path(name).unlink()
    rscore._aldine_write_tab_record()
    _drop_record()


def _remove_staged_folders() -> None:
    """Remove the folders of restores that were cut off (_Staged; they hold the
    services' keys): the plain files by name, then the empty folders. Anything
    else in one refuses before the first is removed."""
    files, folders = [], []

    def fail(e: OSError) -> None:
        raise e

    def take(path: Path) -> None:
        mode = path.lstat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise ValidationError(
                f"{_in_data_folder(path)}, left by a restore that was cut "
                "off, is neither a file nor a folder; RS never puts one there, so nothing was "
                "removed or changed, and it has to be removed on the host first")
        (folders if stat.S_ISDIR(mode) else files).append(path)

    for root in sorted(paths.data_root().glob(_STAGED_PREFIX + "*")):
        take(root)
        for d, dirs, names in os.walk(root, onerror=fail):      # never into a link
            for name in dirs + names:
                take(Path(d) / name)
    for path in files:
        path.unlink()
    for folder in reversed(folders):
        folder.rmdir()


def _clear_cut_off(progress) -> None:
    """What a backup and every restore start with, under the lock."""
    _finish_cut_off(progress)
    _remove_staged_folders()            # of one cut off before it had a record


def clear_cut_off_restore(progress=None, deadline: float | None = None) -> None:
    """For rscore, before it turns a service on: finish the clean-up of a restore
    that was cut off. Why it cannot (a restore that is running included) is a
    ValidationError."""
    try:
        with _worded(), _lock():
            _finish_cut_off(progress or rscore._NULL_PROGRESS, deadline)
    except HarnessError as e:
        raise ValidationError(_reason(e)) from None


def _installed_version(service: str) -> str:
    """The version this installation runs the service at."""
    if service == "gitea":
        return rscore._gitea_pinned_version(rscore.load_versions())
    if service == "aldine":
        return rscore._aldine_pins()["version"]
    if service == "search":
        return rscore._search_pins()["searxng_version"]
    return str(mcp_servers.VERSION)


def _version_here(service: str) -> str:
    """The version that wrote the service's data: its container's, or the
    installed one when it has no container (the next start runs that)."""
    if service == "gitea" and rscore.container_exists(gitea.GITEA_CONTAINER):
        version = rscore._running_gitea_version()
        if not version:
            raise ValidationError("the version of the Gitea that is here cannot be read; "
                                  "nothing was changed")
        return version
    label = ""
    if service == "aldine":
        label = rscore._aldine_container(aldine.APP_CONTAINER, None)[1].get(
            aldine.VERSION_LABEL, "")
    elif service == "search":
        label = rscore._search_container(None)[1].get(search.SEARXNG_LABEL, "")
    return label or _installed_version(service)


def _refuse_gitea_state(*, replacing: bool) -> None:
    """Refuse while an upgrade of Gitea is unfinished and, for a restore, while
    the release from before an upgrade is still kept."""
    rec = rscore._read_upgrade_record()
    if rec is not None and rec["phase"] != "committed":
        raise ValidationError(rscore._gitea_interrupted_msg(rec))
    if replacing and (rec is not None
                      or rscore.container_exists(rscore.GITEA_PREVIOUS_CONTAINER)):
        raise ValidationError("the previous version of Gitea is still kept — discard it "
                              "first in Services → Gitea; nothing was changed")


def _require_image() -> None:
    if not rscore.run_quiet(["docker", "image", "inspect", rscore.MINIMAL_BASE_IMAGE]):
        raise ValidationError("RS's base image is not on this computer, and the backup is "
                              "read and written with it; under Host → Software, Rebuild "
                              "all builds it")


def _size_kib(service: str, volume: str) -> int:
    """What a volume's copy and its part of the file can take: the larger of the
    room it takes on disk and the length of its files (a filesystem that
    compresses stores less than the encrypted file will hold)."""
    left_out = _GITEA_LEFT_OUT if service == "gitea" else ()
    out = _helped("the size of the services' data could not be measured; nothing was changed",
                  'set -euo pipefail\n'
                  'du -sk "$@" /from | cut -f1\n'
                  'du -sk --apparent-size "$@" /from | cut -f1\n',
                  args=tuple(f"--exclude=/from/{p}" for p in left_out),
                  mounts=(f"{volume}:/from:ro",))
    return max(int(n) for n in out.split())


def _require_room(volumes_kib: int, file_kib: int) -> None:
    """Refuse when Docker's storage has no room for `volumes_kib` of new volume
    data, or the backups folder none for a file of `file_kib`. On one filesystem
    the two add up. Measured through an unnamed volume, which goes with the
    helper."""
    out = _helped("the free disk space could not be measured; nothing was changed",
                  'set -euo pipefail\n'
                  "df -Pk /probe | awk 'END {print $4}'\n"
                  "df -Pk /backups | awk 'END {print $4}'\n"
                  "stat -c %d /probe /backups\n",
                  mounts=("/probe", f"{paths.backups_dir()}:/backups:ro"))
    docker_free, backups_free, docker_fs, backups_fs = (int(n) for n in out.split())
    if docker_fs == backups_fs:
        short = docker_free < volumes_kib + file_kib
    else:
        short = docker_free < volumes_kib or backups_free < file_kib
    if short:
        raise ValidationError("there is not enough free disk space: the copies need "
                              f"{volumes_kib // 1024} MiB" + (
                                  f" and the backup file {file_kib // 1024} MiB"
                                  if file_kib else "") + "; nothing was changed")


# --- the backup -----------------------------------------------------------------

@dataclass(frozen=True)
class ServiceBackupRequest:
    """Back up every service into the one encrypted file. ``passphrase`` is a
    secret of its own: a lost one cannot be recovered."""
    passphrase: str = field(repr=False)

    @classmethod
    def from_kwargs(cls, **kw: Any) -> "ServiceBackupRequest":
        return cls(passphrase=rscore.DevBoardExportRequest.from_kwargs(
            passphrase=kw.get("passphrase")).passphrase)


@dataclass
class ServiceBackupResult:
    path: str
    size: int
    created_at: str
    services: dict                      # {service: the version that wrote its data}


@contextlib.contextmanager
def _stopped(title: str, containers: tuple, start: Callable[[list], Any],
             progress) -> Iterator[None]:
    """Stop those of the containers that run, and have `start` bring the same
    ones back whatever happens in between. One that was not running stays that
    way."""
    running = [c for c in containers if rscore.container_running(c)]
    failure: BaseException | None = None
    try:
        if running:
            progress.step("stop", f"stopping {title}")
        for c in running:
            _docker(["stop", c], f"{title} could not be stopped")
        progress.step("copy", f"copying the data of {title}")
        yield
    except BaseException as e:
        failure = e
    if running:
        progress.step("start", f"starting {title} again")
        why = _start(lambda: start(running))
        if why:
            raise HarnessError(f"{title} could not be started again after it was stopped for "
                               "the backup", (f"{_reason(failure)}; " if failure else "") + why)
    if failure:
        raise failure


def _copy_volume_in(service: str, folder: str, volume: str) -> None:
    left_out = _GITEA_LEFT_OUT if service == "gitea" else ()
    _helped(f"the data of {TITLES[service]} could not be copied",
            'set -euo pipefail\n'
            'mkdir -p "/copy/$1"\n'
            'into="/copy/$1"; shift\n'
            'tar -C /from -c --numeric-owner --anchored "$@" . '
            '| tar -C "$into" -x -p --numeric-owner\n',
            args=(folder, *(f"--exclude=./{p}" for p in left_out)),
            mounts=(f"{volume}:/from:ro", f"{COPY_VOLUME}:/copy"))


def _put_in_copy(files: list[tuple[str, bytes, int]]) -> None:
    """Write small files (a name, its bytes, its mode) into the copy volume."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data, mode in files:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            tar.addfile(info, io.BytesIO(data))
    _helped("the services' state could not be copied",
            f"set -euo pipefail\nmkdir -p /copy/{STATE}\ntar -C /copy -x -p\n",
            mounts=(f"{COPY_VOLUME}:/copy",), stdin=buf.getvalue())


def _copy_state(service: str) -> None:
    files = []
    for name in _state_names(service):
        fd = os.open(_state_path(name), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as f:
            files.append((f"{STATE}/{name}", f.read(),
                          stat.S_IMODE(os.fstat(f.fileno()).st_mode)))
    _put_in_copy(files)


def _copy_gitea(volumes: dict[str, str], progress) -> bool:
    """Copy Gitea's data and its state with Gitea stopped. The caller holds the
    Gitea lock exclusive. Returns whether Gitea was restarted."""
    was_running = rscore.container_running(gitea.GITEA_CONTAINER)
    with _stopped("Gitea", (gitea.GITEA_CONTAINER,),
                  lambda _: rscore._start_gitea_unlocked(rscore._gitea_host_port()), progress):
        for folder, volume in volumes.items():
            _copy_volume_in("gitea", folder, volume)
        _copy_state("gitea")
    return was_running


# Turning Aldine or the search service on also builds or pulls their images and
# replaces a container of another version, and a package MCP server's start
# refuses once RS's runner image changed. A backup must do none of that: what
# ran before it runs after it, in the same container, with no registry needed.

def _start_aldine_again(containers: list) -> None:
    for c in reversed(containers):                      # the compiler before the app
        _docker(["start", c], f"{c} could not be started")
    if not rscore._aldine_wait_healthy():
        raise aldine.AldineError("Aldine did not answer its health check within "
                                 f"{rscore.ALDINE_HEALTH_WAIT_S} seconds of starting")


def _start_search_again(_containers: list) -> None:
    """Besides its route, a started container needs what the service keeps in
    memory only: its settings, sign-in, keys and exits."""
    rscore._search_start_container()
    rscore._search_wait_answering()
    rscore._search_deliver(None)
    rscore._search_ensure_searxng()


def _start_mcp_again(name: str) -> None:
    _docker(["start", mcp_run.container_name(name)],
            f"the MCP server {name} could not be started")
    rscore._mcp_run_after_start(name)


def _copy_others(service: str, volumes: dict[str, str], progress) -> None:
    if service == "mcp":
        with mcp_servers.lock():
            _copy_state("mcp")
        for folder, volume in volumes.items():
            name = folder[len(MCP_FOLDER_PREFIX):]
            with _stopped(f"the MCP server {name}", (mcp_run.container_name(name),),
                          lambda _: _start_mcp_again(name), progress):
                _copy_volume_in("mcp", folder, volume)
        return
    containers, start = {
        "aldine": ((aldine.APP_CONTAINER, aldine.COMPILER_CONTAINER),
                   _start_aldine_again),
        "search": ((search.SERVICE_CONTAINER,), _start_search_again),
    }[service]
    with _stopped(TITLES[service], containers, start, progress):
        for folder, volume in volumes.items():
            _copy_volume_in(service, folder, volume)
        _copy_state(service)


def _take_backup(services: tuple, passphrase: str, dest: Path, progress, *,
                 gitea_lock: Any, gitea_done: Callable[[], Any] = lambda: None,
                 safety: bool = False) -> ServiceBackupResult:
    """Copy the services and write the one encrypted file to `dest`, which gets
    its name only after it was decrypted to the end. Everything that can refuse
    runs before the first service is stopped. `safety`: the copy a restore takes
    of what it replaces, which must not refuse a damaged state file (that can be
    what is being restored over)."""
    part = dest.with_name(dest.name + ".part")
    restarted = False
    try:
        with gitea_lock:
            _refuse_gitea_state(replacing=False)
            _require_image()
            progress.step("space", "checking there is room for the backup")
            volumes = {s: _volumes(s) for s in services}
            names = {s: _state_names(s, warn=True) for s in services}
            services = tuple(s for s in services if volumes[s] or names[s])
            if not services:
                raise ValidationError("there is nothing to back up: no service has been "
                                      "used here yet")
            if not safety:
                for name in (n for s in services for n in names[s]):
                    _check_state(name, _state_path(name), _in_data_folder(_state_path(name)))
            contents = {f: _size_kib(s, v) for s in services for f, v in volumes[s].items()}
            total = sum(contents.values())
            manifest = {
                "format": ARCHIVE_FORMAT,
                "created_at": datetime.datetime.now(
                    datetime.timezone.utc).isoformat(timespec="seconds"),
                "services": {s: {"version": _version_here(s)} for s in services},
                "contents": contents,
            }
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            _require_room(total, total)
            part.unlink(missing_ok=True)
            os.close(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o600))
            _docker(["volume", "create", "--label", f"{OWNER_LABEL}=1", COPY_VOLUME],
                    "the volume for the copies could not be created")
            _put_in_copy([(MANIFEST, (json.dumps(manifest, indent=2) + "\n").encode(), 0o600)])
            if "gitea" in services:
                restarted = _copy_gitea(volumes["gitea"], progress)
        if restarted:
            # Its address on the projects' networks can have changed.
            rscore._wire_after_gitea_moved(progress)
        gitea_done()
        for service in services:
            if service != "gitea":
                _copy_others(service, volumes[service], progress)
        progress.step("encrypt", "encrypting the backup")
        _encrypt([MANIFEST, STATE, *contents], passphrase, part)
        progress.step("check", "checking the backup opens")
        _check_backup(_kept(part), passphrase, subprocess.DEVNULL)
        os.replace(part, dest)
    finally:
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
        why = _start(_drop_leftovers)
        if why:
            print(f"warning: {why}", file=sys.stderr)
    return ServiceBackupResult(
        path=str(dest), size=dest.stat().st_size, created_at=manifest["created_at"],
        services={s: v["version"] for s, v in manifest["services"].items()})


def backup(req: ServiceBackupRequest, progress=None, *,
           gitea_done: Callable[[], Any] = lambda: None) -> ServiceBackupResult:
    """Back up every service into the one resident file. Each service is down
    only while its own data is copied; the file is encrypted from the copies.
    `gitea_done` is called once Gitea's data is copied and the projects are
    connected to it again."""
    progress = progress or rscore._NULL_PROGRESS
    with _worded(), _lock():
        _clear_cut_off(progress)
        _drop_leftovers()
        progress.step("wait", "waiting for other Gitea work to finish")
        return _take_backup(SERVICES, req.passphrase, paths.backups_dir() / BACKUP_NAME, progress,
                            gitea_lock=rscore._gitea_lock(exclusive=True, blocking=True),
                            gitea_done=gitea_done)


def _file_facts(path: Path) -> dict:
    """A kept file's path on the host, size and date; the path also when there
    is no such file."""
    try:
        st = path.stat()
    except OSError:
        return {"present": False, "path": str(path), "size": 0, "created_at": ""}
    return {"present": True, "path": str(path), "size": st.st_size,
            "created_at": datetime.datetime.fromtimestamp(
                st.st_mtime, datetime.timezone.utc).isoformat(timespec="seconds")}


def _safety_dir_fd() -> int | None:
    """_safety_dir() opened as a folder, never through a link; None when there is
    no such folder."""
    try:
        return os.open(_safety_dir(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        if e.errno == errno.ELOOP:      # it is a link
            return None
        raise


def _kept_by_restores() -> list[dict]:
    """The copies restores took of what they replaced: each regular file
    directly in _safety_dir(), newest first. A link, a folder or anything else is
    left out."""
    fd = _safety_dir_fd()
    if fd is None:
        return []
    copies = []
    try:
        with os.scandir(fd) as entries:
            for entry in entries:
                st = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(st.st_mode):
                    continue
                copies.append({"name": entry.name, "path": str(_safety_dir() / entry.name),
                               "size": st.st_size, "mtime": st.st_mtime})
    finally:
        os.close(fd)
    copies.sort(key=lambda c: (c["mtime"], c["name"]), reverse=True)
    for c in copies:
        c["created_at"] = datetime.datetime.fromtimestamp(
            c.pop("mtime"), datetime.timezone.utc).isoformat(timespec="seconds")
    return copies


def status() -> dict:
    """The kept backup, the backup of Gitea alone an earlier RS took, and the
    copies restores kept. File stats only: the broker runs this on its one
    accept thread."""
    return {"backup": _file_facts(paths.backups_dir() / BACKUP_NAME),
            "gitea_only": _file_facts(paths.backups_dir() / rscore.BOARD_EXPORT_NAME),
            "kept_by_restores": _kept_by_restores()}


_GONE = "that copy is no longer here"


def _discard_copy(name: Any) -> None:
    """Remove one copy a restore kept: `name` is a plain file name of a regular
    file directly in _safety_dir(), anything else is refused."""
    if (not isinstance(name, str) or not name or "/" in name or "\0" in name
            or name.startswith(".")):
        raise ValidationError(_GONE)
    fd = _safety_dir_fd()
    if fd is None:
        raise ValidationError(_GONE)
    try:
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            raise ValidationError(_GONE) from None
        if not stat.S_ISREG(st.st_mode):
            raise ValidationError(_GONE)
        os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)


def discard(progress=None, name: Any = None) -> dict:
    """Remove the kept backup and a stale part of one; with `name`, only that
    copy a restore kept. Refused while a backup or a restore runs."""
    progress = progress or rscore._NULL_PROGRESS
    progress.step("discard", "removing the backup")
    removed = 0
    with _worded(), _lock():
        if name is not None:
            _discard_copy(name)
            return {"removed": 1}
        for kept in (BACKUP_NAME, BACKUP_NAME + ".part"):
            with contextlib.suppress(FileNotFoundError):
                (paths.backups_dir() / kept).unlink()
                removed += 1
    return {"removed": removed}


# --- the restore ------------------------------------------------------------------

@dataclass(frozen=True)
class ServiceRestoreRequest:
    """Restore the services from a backup file; ``only`` = "gitea" restores
    Gitea alone and leaves the others as they are."""
    path: str
    passphrase: str = field(repr=False)
    only: str = ""

    @classmethod
    def from_kwargs(cls, **kw: Any) -> "ServiceRestoreRequest":
        # The same two checks as today's Gitea restore: the passphrase is
        # supplied, not chosen, so no length rule applies to it.
        base = rscore.DevBoardImportRequest.from_kwargs(
            path=kw.get("path"), passphrase=kw.get("passphrase"))
        only = kw.get("only") or ""
        if only not in ("", "gitea"):
            raise ValidationError("only Gitea can be restored on its own")
        return cls(path=base.path, passphrase=base.passphrase, only=only)


@dataclass(frozen=True)
class UploadedRestoreRequest:
    """Restore the uploaded file. It has one place, so nothing names it."""
    passphrase: str = field(repr=False)

    @classmethod
    def from_kwargs(cls, **kw: Any) -> "UploadedRestoreRequest":
        return cls(passphrase=rscore.DevBoardImportRequest.from_kwargs(
            path=TRANSFER_NAME, passphrase=kw.get("passphrase")).passphrase)


@dataclass
class ServiceRestoreResult:
    created_at: str                     # when the restored backup was taken
    services: dict                      # {what was restored: the version that wrote its data}
    safety_backup: str                  # "" when there was nothing to replace
    left_out: list                      # what the file holds and was not restored
    failed: list                        # what did not start, each with its reason


_DAMAGED = "the backup's list of contents is not one RS wrote; nothing was changed"


def _read_manifest(raw: bytes) -> dict:
    """The manifest, refused when a newer RS wrote it or it is not one RS
    wrote."""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise ValidationError(_DAMAGED) from None
    fmt = data.get("format") if isinstance(data, dict) else None
    if not isinstance(fmt, int) or isinstance(fmt, bool):
        raise ValidationError(_DAMAGED)
    if fmt > ARCHIVE_FORMAT:
        raise ValidationError("the backup was written by a newer version of RS than the one "
                              "running; update RS to restore it (nothing was changed)")
    services, contents = data.get("services"), data.get("contents")
    if not (isinstance(data.get("created_at"), str)
            and isinstance(services, dict) and isinstance(contents, dict)
            and all(s in SERVICES and isinstance(v, dict) and isinstance(v.get("version"), str)
                    for s, v in services.items())
            and all(_folder_service(f) in services and isinstance(n, int) and n >= 0
                    for f, n in contents.items())):
        raise ValidationError(_DAMAGED)
    return data


def _folder_service(folder: str) -> str | None:
    """Which service a data folder of the archive belongs to."""
    if folder == GITEA_FOLDER:
        return "gitea"
    if folder.startswith(MCP_FOLDER_PREFIX):
        name = folder[len(MCP_FOLDER_PREFIX):]
        return "mcp" if mcp_servers.NAME_RE.fullmatch(name) else None
    return next((s for s, fixed in _FIXED_VOLUMES.items() if folder in fixed), None)


# The name of a restore's private folder starts with it.
_STAGED_PREFIX = "service-restore."


class _Staged:
    """The manifest and the state files of a checked backup, unpacked into a
    private folder beside their destinations (so each is put in place by a
    rename). What it made is removed by name at the end."""

    def __init__(self) -> None:
        paths.data_root().mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix=_STAGED_PREFIX, dir=paths.data_root()))
        self.folders = [self.root]
        self.files: dict[str, Path] = {}
        self.manifest: dict = {}
        # Whether the backup held the older list of MCP servers with something
        # on it (it is never staged for a restore).
        self.older_mcp_list = False
        # Whether it held credentials from before accounts (likewise).
        self.earlier_credentials = False

    def unpack(self, archive: Any) -> None:
        with tarfile.open(fileobj=archive, mode="r:") as tar:
            for member in tar:
                if member.name == MANIFEST and member.isreg():
                    # First in the file: a newer format refuses before anything
                    # else in it is judged.
                    self.manifest = _read_manifest(tar.extractfile(member).read())
                    continue
                name = member.name[len(STATE) + 1:]
                if member.isdir():
                    continue
                if name == OLDER_MCP_LIST and member.isreg() \
                        and member.name.startswith(STATE + "/") and name not in self.files:
                    self._write(name, tar.extractfile(member).read(), 0o600)
                    self.older_mcp_list = self.leave_out(name)
                    continue
                if name in accounts.EARLIER_FILES and member.isreg() \
                        and member.name.startswith(STATE + "/"):
                    self.earlier_credentials = True
                    continue
                if not member.isreg() or not member.name.startswith(STATE + "/") \
                        or not _state_rule(name) or name in self.files:
                    raise ValidationError(f"the backup holds {member.name!r}, which is not a "
                                          "state file RS restores; nothing was changed")
                self._write(name, tar.extractfile(member).read(), member.mode & 0o755)
        if not self.manifest:
            raise ValidationError(_DAMAGED)

    def _write(self, name: str, data: bytes, mode: int) -> None:
        folder = self.root
        for part in name.split("/")[:-1]:
            folder = folder / part
            if folder not in self.folders:
                folder.mkdir(mode=0o700)
                self.folders.append(folder)
        path = folder / name.rpartition("/")[2]
        self.files[name] = path
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            os.fchmod(f.fileno(), mode)
            # On the disk before it is put in place: after a power loss the
            # record's digest must still tell it.
            f.flush()
            os.fsync(f.fileno())

    def leave_out(self, name: str) -> bool:
        """Drop one state file; whether it held anything."""
        path = self.files.pop(name, None)
        if path is None:
            return False
        held = not _empty_record(name, path)
        path.unlink()
        return held

    def of(self, service: str) -> dict[str, Path]:
        return {n: p for n, p in self.files.items() if _state_rule(n)[0] == service}

    def remove(self) -> None:
        with contextlib.suppress(OSError):
            for path in self.files.values():
                path.unlink(missing_ok=True)
            for folder in reversed(self.folders):
                folder.rmdir()


@contextlib.contextmanager
def _staged(archive: _Archive, passphrase: str) -> Iterator[_Staged]:
    staged = _Staged()
    try:
        with tempfile.TemporaryFile(dir=staged.root) as out:
            _check_backup(archive, passphrase, out)
            out.seek(0)
            staged.unpack(out)
        yield staged
    finally:
        staged.remove()


def _refuse_versions(staged: _Staged, services: tuple) -> None:
    for s in services:
        theirs, ours = staged.manifest["services"][s]["version"], _installed_version(s)
        if rscore._version_older(ours, theirs):
            raise ValidationError(
                f"the backup holds {TITLES[s]} at version {theirs}, newer than the {ours} "
                "this installation runs; update RS to restore it (nothing was changed)")


def _staged_run_servers(staged: _Staged) -> dict[str, dict]:
    """The MCP servers RS runs on the backup's list (checked before)."""
    path = staged.files.get("mcp-servers.json")
    servers = mcp_servers.read(path)[1]["servers"] if path else {}
    return {n: e for n, e in sorted(servers.items()) if mcp_servers.is_run(e)}


# --- what an uploaded file is held to besides --------------------------------------
#
# Whoever holds the browser can make such a file, and its records are read back
# as paths, docker arguments, git remotes and branches. So every value in them
# is held to the rule of the action that writes it. Only here: a backup and the
# host's restore keep to what each file's reader asks (_STATE_FILES), because an
# unusual value, as an earlier RS may have left one, must not cost the operator
# the backup. A `$` in RS's patterns lets a final line break through, hence _text.

def _text(value: Any) -> bool:
    """One line of text with no control character."""
    return isinstance(value, str) and not any(ord(c) < 32 or ord(c) == 127 for c in value)


def _repo_ok(value: Any) -> bool:
    return rscore._valid_dev_repo_name(value) and bool(gitea._GITHUB_NAME_RE.fullmatch(value))


def _user_ok(value: Any) -> bool:
    return isinstance(value, str) and bool(rscore._GITEA_USERNAME_RE.fullmatch(value))


def _map_problem(value_ok: Callable[[Any], bool], what: str) -> Callable[[Path], "str | None"]:
    """The check of a {repository: value} record."""
    def check(path: Path) -> str | None:
        data = json.loads(path.read_bytes())
        if not all(_repo_ok(repo) for repo in data):
            return "it holds a repository name that is not valid"
        return None if all(value_ok(v) for v in data.values()) else \
            f"it holds {what} that is not valid"
    return check


# "control": a project that only fetched, in records of the first dev lane.
_ATTACHMENT_CLASSES = ("agent", gitea.LOCAL_CLASS, gitea.HISTORY_CLASS, "control")
_ATTACHMENT_KEYS = {"project", "class", "repo", "gitea_ip", "box", "user", "branch"}


def _attachments_problem(path: Path) -> str | None:
    """Which agent works on which repository (gitea.record_attachment)."""
    rows = json.loads(path.read_bytes())
    if not all(isinstance(r, dict) and not set(r) - _ATTACHMENT_KEYS for r in rows):
        return "it does not have the expected shape"
    for r in rows:
        project, box, repo, klass = (r.get(k) for k in ("project", "box", "repo", "class"))
        user, branch, ip = (r.get(k) or "" for k in ("user", "branch", "gitea_ip"))
        if not rscore.valid_project_name(project):
            return "it holds a project name that is not valid"
        if box is not None and not (isinstance(box, str) and rscore._BOX_NAME_RE.match(box)):
            return "it holds a box name that is not valid"
        if klass not in _ATTACHMENT_CLASSES:
            return "it holds a kind of entry RS does not write"
        if not (_repo_ok(repo) or (repo is None and klass == "control")):
            return "it holds a repository name that is not valid"
        # The account is named after the project and the box, never chosen: its
        # token goes into that project, and removing the project removes it.
        if klass == gitea.HISTORY_CLASS:
            names = (gitea.history_names(project, box) if box
                     else gitea.project_history_names(project))
            if (user, repo) != names:
                return "it holds an account or repository of notes that is not its project's"
        elif user and user != gitea.agent_username(gitea.consumer_for(project, box)):
            return "it holds an account that is not its project's"
        if branch and not (_text(branch) and rscore._valid_branch_name(branch)):
            return "it holds a branch name that is not valid"
        if ip and not _ipv4(ip):
            return "it holds an address that is not an IPv4 address"
    return None


def _ipv4(value: Any) -> "ipaddress.IPv4Address | None":
    try:
        return ipaddress.IPv4Address(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _review_problem(path: Path) -> str | None:
    """One review: what names a file or reaches a Gitea address must be valid and
    the file's own; the rest is only shown or compared, so any text will do."""
    r = json.loads(path.read_bytes())
    if not _repo_ok(path.parent.name) or r.get("repo") not in (None, path.parent.name):
        return "it holds a repository name that is not its own"
    number = re.fullmatch(r"(?:pr-)?([0-9]+)(?:-.*)?", path.stem)
    commit = path.stem[len("commit-"):] if path.stem.startswith("commit-") else None
    pr = r.get("pr")
    if pr is not None and not (type(pr) is int and number and pr == int(number[1])):
        return "it holds a pull request number that is not its own"
    if (commit is not None and not gitea.valid_sha(commit)) or r.get("commit") not in (None, commit):
        return "it holds a commit that is not its own"
    if r.get("head_sha") and not gitea.valid_sha(r["head_sha"]):
        return "it holds a commit that is not valid"
    if r.get("fork") and not _user_ok(r["fork"]):
        return "it holds an account that is not valid"
    if not (r.get("fork_id") is None or (type(r["fork_id"]) is int and r["fork_id"] >= 0)):
        return "it holds a repository number that is not valid"
    if not all(isinstance(r.get(k) or "", str) for k in (
            "title", "subject", "summary", "head", "reviewed_at", "content_id", "model",
            "status", "outcome", "reason", "risk")):
        return "it holds a value that is not text"
    findings = r.get("findings") or []
    if not (isinstance(findings, list) and all(
            isinstance(f, dict) and all(isinstance(f.get(k) or "", str) for k in ("file", "note"))
            for f in findings)):
        return "its findings do not have the expected shape"
    return None


def _plain_token_problem(path: Path) -> str | None:
    """A token of the characters Gitea's tokens are made of: it goes into
    request headers and a git credentials line."""
    return None if re.fullmatch(r"[A-Za-z0-9_-]+", path.read_text().strip()) \
        else "it does not hold one token"


def _user_token_problem(path: Path) -> str | None:
    user = path.name[:-len(".token")]
    if not _user_ok(user) or not user.startswith(
            (gitea.AGENT_USER_PREFIX, gitea.PROJECT_HISTORY_USER_PREFIX)):
        return "it is not named after an agent's Gitea account"
    return _plain_token_problem(path)


def _servers_problem(path: Path) -> str | None:
    """The server list, each server held to what adding it checks (Add and
    Edit: the same request classes)."""
    for name, e in mcp_servers.read(path)[1]["servers"].items():
        try:
            if not mcp_servers.is_run(e):
                rscore._mcp_run_name(name)
                rscore.McpServerAddRequest.from_kwargs(name=name, **e)
            else:
                run = e["run"]
                asked = {k: run[k] for k in
                         (("registry", "package", "version", "command") if mcp_run.is_package(run)
                          else ("image", "port", "path"))}
                rscore.McpRunAddRequest.from_kwargs(
                    name=name, args=run["args"], data=run.get("data"),
                    settings={n: {"secret": v["secret"], "value": v.get("value", "")}
                              for n, v in run["settings"].items()},
                    destinations=run["destinations"], headers=e.get("headers"),
                    description=e.get("description"), **asked)
                for dest, ip in run["resolved"].items():
                    host = mcp_run.split_destination(dest)[0]
                    if not _ipv4(ip) or (_ipv4(host) and host != ip):
                        raise ValidationError("a destination's address is not its own")
        except ValidationError as err:
            return f"its server {name!r} is not valid: {err}"
        if not all(mcp_servers.HEADER_NAME_RE.fullmatch(h) for h in e.get("headers", {})):
            return f"its server {name!r} holds a header name that is not valid"
    return None


def _one_line_problem(path: Path) -> str | None:
    """A JSON record in which no text may hold a control character."""
    def fine(value: Any) -> bool:
        if isinstance(value, dict):
            return all(map(_text, value)) and all(map(fine, value.values()))
        if isinstance(value, list):
            return all(map(fine, value))
        return not isinstance(value, str) or _text(value)
    return None if fine(json.loads(path.read_bytes())) else \
        "it holds a text with a control character"


def _grants_problem(path: Path) -> str | None:
    """The gateway takes a project's calls from its recorded range alone: one no
    Docker network of a project has would let others call in its name."""
    if _one_line_problem(path):
        return "it holds a name that is not valid"
    private = [ipaddress.ip_network(n) for n in rscore.PRIVATE_RESOLVER_RANGES]
    for project, row in mcp_servers.read_grants(path)[1]["projects"].items():
        net = ipaddress.ip_network(row["subnet"])
        try:
            mcp_servers.gateway_address(row["subnet"])
        except ValueError:
            return f"the network range of the project {project} has no room for the gateway"
        if not any(net.subnet_of(p) for p in private):
            return f"the network range of the project {project} is not a private one"
    return None


def _exits_problem(path: Path) -> str | None:
    """RS opens its router towards an exit's address, so it must be one that
    storing an exit accepts."""
    for e in search.read_exits_file(path):
        ip = _ipv4(e["endpoint_ip"])
        if ip is None or any(ip in ipaddress.ip_network(n)
                             for n in rscore.PRIVATE_RESOLVER_RANGES):
            return f"the address of the exit {e['name']!r} is not one on the internet"
    return _one_line_problem(path)


def _reader_is_enough(_path: Path) -> None:
    """For a file whose reader already lets nothing but RS's own form through."""


# The strict check of every state file an upload may bring, run after its
# reader's. A name without one is refused. The older list of MCP servers and the
# credentials from before accounts have none: they are left out before this.
_UPLOAD_CHECKS = tuple((re.compile(name), check) for name, check in (
    (r"dev/[a-z-]+\.token", _plain_token_problem),
    (r"dev/tokens/.+", _user_token_problem),
    (r"dev/attachments\.json", _attachments_problem),
    (r"dev/active-forks\.json", _map_problem(_user_ok, "an account")),
    (r"dev/fetch-repos\.json", _map_problem(lambda v: isinstance(v, bool), "a setting")),
    (r"dev/image-dockerfiles\.json",
     _map_problem(rscore._valid_dockerfile_path, "a Dockerfile path")),
    (r"reviews/.+", _review_problem),
    (r"search/(?:settings|provider-keys)\.json|accounts/accounts\.json", _one_line_problem),
    (r"search/vpn\.json", _exits_problem),
    (r"mcp-servers\.json", _servers_problem),
    (r"mcp-grants\.json", _grants_problem),
    (r"dev/mirrors/.+|aldine/on|aldine/app\.env|search/on|accounts/.+|mcp-run/.+"
     # held by their reader to the very rules of the actions that write them
     r"|dev/reviewer/choice\.json",
     _reader_is_enough),
))


def _upload_check(name: str) -> Callable[[Path], "str | None"]:
    for rule, check in _UPLOAD_CHECKS:
        if rule.fullmatch(name):
            return check
    raise ValidationError(f"{name} in the backup is a state file RS does not restore from a "
                          "browser; nothing was changed")


def _refuse_contents(staged: _Staged, services: tuple, here: dict, *, uploaded: bool) -> None:
    """Every state file through its reader's check (an uploaded one's through
    the strict one too), every data folder of a server on the backup's list,
    and nothing replaced by nothing."""
    for s in services:
        for name, path in staged.of(s).items():
            _check_state(name, path, f"{name} in the backup")
            if uploaded:
                _check_state(name, path, f"{name} in the backup", _upload_check(name))
    if uploaded and not all(map(_text, (staged.manifest["created_at"],
                                        *(v["version"] for v in
                                          staged.manifest["services"].values())))):
        raise ValidationError(_DAMAGED)
    contents = staged.manifest["contents"]
    if "mcp" in services:
        servers = _staged_run_servers(staged)
        if any(f[len(MCP_FOLDER_PREFIX):] not in servers for f in contents
               if _folder_service(f) == "mcp"):
            raise ValidationError(_DAMAGED)
        for name in servers:
            if rscore._mcp_run_volume(name, None) not in (None, name):
                raise rscore._mcp_run_foreign("volume", mcp_run.volume_name(name), name)
    for s in services:
        if s != "mcp" and here[s] and not any(_folder_service(f) == s for f in contents):
            raise ValidationError(f"the backup holds no data of {TITLES[s]}, which has data "
                                  "here that the restore would replace; nothing was changed")
    if "gitea" in services:
        live = here["gitea"].get(GITEA_FOLDER)
        if live and not rscore._GITEA_DATA_VOLUME_RE.fullmatch(live):
            raise ValidationError("Gitea's data is on a volume RS did not name, so it is not "
                                  "replaced; nothing was changed")
        if live != gitea.GITEA_DATA_VOLUME and rscore.volume_exists(gitea.GITEA_DATA_VOLUME):
            raise ValidationError(f"another copy of Gitea's data ({gitea.GITEA_DATA_VOLUME}) "
                                  "exists beside the one in use, so the restore has no fresh "
                                  "place to write to; nothing was changed")


def _remove_old(service: str, volumes: dict[str, str], staged: _Staged) -> None:
    """Remove a service's containers and data volumes, each by its name."""
    if service == "mcp":
        for name in sorted({*_run_servers(), *_staged_run_servers(staged)}):
            rscore._mcp_run_teardown(name, None)
        return
    if service == "aldine":
        for c in (aldine.APP_CONTAINER, aldine.COMPILER_CONTAINER):
            rscore._aldine_remove_container(c, rscore._aldine_container(c, None)[0], None)
    else:
        # Not container_exists for the search service: its image has the same
        # name, and `docker inspect` would find that.
        c, exists = ((gitea.GITEA_CONTAINER, rscore.container_exists(gitea.GITEA_CONTAINER))
                     if service == "gitea" else
                     (search.SERVICE_CONTAINER, rscore._search_container(None)[0] != "absent"))
        if exists:
            _docker(["stop", c], f"{TITLES[service]} could not be stopped")
            _docker(["rm", c], f"the container of {TITLES[service]} could not be removed")
    for volume in volumes.values():
        _docker(["volume", "rm", volume], f"the old data of {TITLES[service]} could not be "
                                          "removed")


def _new_volume(folder: str) -> tuple[str, list[str]]:
    """The volume a data folder is unpacked into, and the docker command that
    makes it as RS makes it."""
    service = _folder_service(folder)
    if service == "mcp":
        name = folder[len(MCP_FOLDER_PREFIX):]
        volume, argv = mcp_run.volume_name(name), mcp_run.volume_create_argv(name)[1:]
    elif service == "search":
        volume = search.CONVERSATIONS_VOLUME
        argv = search.conversations_volume_create_argv()[1:]
    else:
        volume = (gitea.GITEA_DATA_VOLUME if service == "gitea"
                  else _FIXED_VOLUMES[service][folder])
        argv = ["volume", "create", volume]
    return volume, argv


def _fresh_volume(folder: str) -> str:
    """Make the empty volume a data folder is unpacked into."""
    volume, argv = _new_volume(folder)
    _docker(argv, f"a volume for the data of {TITLES[_folder_service(folder)]} could not be "
                  "created")
    return volume


def _put_state(service: str, staged: _Staged, *, uploaded: bool) -> None:
    """Put a service's state files in place, one rename each (never the folders:
    a container can hold one mounted), and remove those the backup does not
    have (a machine an uploaded file is restored onto has only empty lists,
    which stay)."""
    files = staged.of(service)
    for name, path in files.items():
        target = _state_path(name)
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.replace(path, target)
    for name in [] if uploaded else _state_names(service):
        if name not in files:
            _state_path(name).unlink()


def _start_restored_gitea() -> None:
    version = _installed_version("gitea")
    rscore._run_gitea_container("gitea/gitea:" + version, gitea.GITEA_DATA_VOLUME, version,
                                rscore._gitea_host_port())
    # An older release's data is migrated at this start. The wait uses the
    # restored admin token, so it also proves that the two belong together.
    rscore._wait_for_gitea_version(rscore._gitea_host_port(), version,
                                   tries=rscore.GITEA_UPGRADE_READY_TRIES)


def _gateway_up() -> None:
    """The gateway on the restored list and wiring table: it reads its own
    rendering of both."""
    with mcp_servers.lock():
        mcp_servers.render_grants(mcp_servers.load_grants())
    ok, why = rscore._mcp_gateway_up()
    if not ok:
        raise mcp_servers.ServerListError(why)
    rscore.mcp_gateway_attach_all()


def _start_services(services: tuple, staged: _Staged, progress) -> list[str]:
    """Start what was restored, each through RS's own routine; one that fails is
    named and the others go on. Returns the failures."""
    quiet = rscore._NULL_PROGRESS
    steps: list[tuple[str, Callable[[], Any]]] = []       # (what it does, the routine)
    if "gitea" in services and GITEA_FOLDER in staged.manifest["contents"]:
        steps += [("starting Gitea", _start_restored_gitea),
                  ("clearing the record of built images",
                   lambda: rscore._clear_built_images(rscore._gitea_host_port())),
                  ("reconnecting the projects to Gitea",
                   lambda: rscore._wire_after_gitea_moved(progress))]
    # Aldine is an entry of the MCP server list, so a restored list needs it to
    # put its own back. Search's entries stay as the restored list has them:
    # they are its switch.
    listed = "mcp" in services
    if listed:
        steps.append(("starting the MCP gateway", _gateway_up))
    if ("aldine" in services or listed) and aldine.is_on():
        steps.append(("starting Aldine", lambda: rscore._aldine_up(quiet)))
    if listed:
        for name, entry in _run_servers().items():
            if mcp_run.is_package(entry["run"]):
                # Its package is not in the backup: install the recorded version.
                steps.append((f"starting the MCP server {name}",
                              lambda n=name, e=entry: rscore._mcp_run_reinstall(n, e, progress)))
            elif not entry["run"]["stopped"]:
                steps.append((f"starting the MCP server {name}",
                              lambda n=name, e=entry: rscore._mcp_run_up(n, e, recreate=True)))
    if "search" in services and search.is_on():
        steps.append(("starting the runner", lambda: rscore._search_up(quiet)))
    failed = []
    for what, work in steps:
        progress.step("start", what)
        why = _start(work)
        if why:
            failed.append(f"{what} failed: {why}")
    return failed


def restore(req: ServiceRestoreRequest, progress=None) -> ServiceRestoreResult:
    """Replace the services by what a backup holds.

    The whole file is checked and everything that can refuse runs before
    anything changes; then what is here is backed up, then it is replaced."""
    path = Path(req.path).expanduser().resolve()
    if not path.is_file():
        raise ValidationError("there is no backup file of that name")
    if ":" in str(path):
        raise ValidationError("the backup file's path contains ':', which Docker reads as a "
                              "separator; move or rename the file")
    progress = progress or rscore._NULL_PROGRESS
    with _worded(), _lock():
        _clear_cut_off(progress)
        res = _restore(_kept(path), req, progress, uploaded=False)
    if res.failed:
        raise HarnessError(NOT_ALL_STARTED, "; ".join(res.failed))
    return res


def restore_uploaded(req: UploadedRestoreRequest, progress=None) -> ServiceRestoreResult:
    """Restore the file a browser sent, onto a machine without service data: it
    replaces nothing, so anything found refuses it. Whoever holds the browser
    can make such a file, so it gets no further than a browser's own actions
    could: every value is checked as those check it, and the older list of MCP
    servers and the credentials from before accounts, which RS no longer has, are
    left out (as from every restore). The uploaded file is removed whatever happens."""
    progress = progress or rscore._NULL_PROGRESS
    with _worded(), _lock():
        _drop_leftovers()
        _require_transfer_volume()
        try:
            _clear_cut_off(progress)
            refuse_found()
            return _restore(_UPLOADED, ServiceRestoreRequest("", req.passphrase),
                            progress, uploaded=True)
        finally:
            why = _start(lambda: _transfer("remove", "the uploaded file could not be removed"))
            if why and why != str(sys.exc_info()[1]):           # said already
                print(f"warning: {why}", file=sys.stderr)


NOT_ALL_STARTED = "the backup was restored, but not everything started"


def _restore(archive: _Archive, req: ServiceRestoreRequest, progress, *,
             uploaded: bool) -> ServiceRestoreResult:
    _drop_leftovers()
    progress.step("wait", "waiting for other Gitea work to finish")
    with rscore._gitea_lock(exclusive=True, blocking=True):
        _refuse_gitea_state(replacing=True)
        _require_image()
        progress.step("check", "checking the backup")
        with _staged(archive, req.passphrase) as staged:
            return _restore_checked(req, archive, staged, progress, uploaded)


def _restore_checked(req: ServiceRestoreRequest, archive: _Archive, staged: _Staged,
                     progress, uploaded: bool) -> ServiceRestoreResult:
    services = tuple(s for s in SERVICES if s in staged.manifest["services"]
                     and req.only in ("", s))
    if not services:
        raise ValidationError("the backup holds no Gitea; nothing was changed" if req.only
                              else "the backup holds no service; nothing was changed")
    left_out = [text for held, text in (
        (staged.older_mcp_list, OLDER_MCP_LIST_LEFT_OUT),
        (staged.earlier_credentials, EARLIER_CREDENTIALS_LEFT_OUT)) if held]
    _refuse_versions(staged, services)
    here = {s: {} if uploaded else _volumes(s) for s in services}
    _refuse_contents(staged, services, here, uploaded=uploaded)
    folders = [f for f in staged.manifest["contents"] if _folder_service(f) in services]
    if GITEA_FOLDER in folders:
        image = "gitea/gitea:" + _installed_version("gitea")
        if not rscore.run_quiet(["docker", "image", "inspect", image]):
            progress.step("pull", "fetching Gitea")
            _docker(["pull", image], "Gitea could not be downloaded; nothing was changed")

    progress.step("space", "checking there is room for the restore")
    paths.backups_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    old = sum(_size_kib(s, v) for s in services for v in here[s].values())
    new = sum(staged.manifest["contents"][f] for f in folders)
    # The safety backup's copies are gone before the new data is written; its
    # file stays.
    _require_room(max(old, new), old)

    safety = ""
    if uploaded:
        refuse_found()                  # the look that counts: right before the first change
    elif any(here[s] or _state_names(s) for s in services):
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        progress.step("safety", "backing up what is here now")
        safety = _take_backup(services, req.passphrase, _safety_dir() / f"services-{stamp}.gpg",
                              progress, gitea_lock=contextlib.nullcontext(),
                              safety=True).path
        progress.step("safety", "what is here now is kept in pre-restore, beside the backup, "
                                f"as services-{stamp}.gpg")

    made: list[str] = []
    try:
        if uploaded:
            _write_record([_new_volume(f)[0] for f in folders],
                          {n: p for s in services for n, p in staged.of(s).items()})
        else:
            progress.step("replace", "removing the services' old data")
            for s in services:
                _remove_old(s, here[s], staged)
        progress.step("unpack", "unpacking the backup")
        for f in folders:
            made.append(_fresh_volume(f))
        if folders:
            _decrypt(_DECRYPT, archive, req.passphrase, args=("/to", *folders),
                     mounts=tuple(f"{v}:/to/{f}" for v, f in zip(made, folders)),
                     stdout=subprocess.DEVNULL)
        for s in services:
            with (mcp_servers.lock() if s == "mcp" else contextlib.nullcontext()):
                _put_state(s, staged, uploaded=uploaded)
        if "aldine" in services:
            rscore._aldine_write_tab_record()
        if uploaded:
            _drop_record()
    except BaseException as e:
        if uploaded:
            why = _start(lambda: _finish_cut_off(rscore._NULL_PROGRESS))
            raise HarnessError("the restore stopped part way", _reason(e) + (
                f"; what it had restored could not all be removed again ({why})" if why else
                "; what it had restored was removed again, so it can be tried again")) from None
        raise HarnessError(
            "the restore stopped part way",
            f"{_reason(e)}; the services it was replacing are down or incomplete, so restore "
            "again" + (", from this backup or from the one just taken of what was here before"
                       if safety else "")) from None
    failed = _start_services(services, staged, progress)
    return ServiceRestoreResult(
        created_at=staged.manifest["created_at"],
        services={s: staged.manifest["services"][s]["version"] for s in services},
        safety_backup=safety, left_out=left_out, failed=failed)
