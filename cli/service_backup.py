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

It imports rscore, like the broker and research.py do; rscore never imports it.
Refusals and failures are ValidationError / HarnessError, whose texts can reach
a browser: no host path, no host command.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import io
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

import aldine
import gitea
import mcp_registry
import mcp_run
import mcp_servers
import rscore
import search
from rscore import HarnessError, ValidationError

# The file's own format. A file with a higher number is refused, so it is raised
# whenever an older RS could not restore what a newer one writes.
ARCHIVE_FORMAT = 1
MANIFEST = "manifest.json"
STATE = "state"

STATE_ROOT = Path.home() / ".research-sandbox"
BACKUP_DIR = rscore.BOARD_EXPORT_DIR
# One fixed name: the rename onto it is what keeps exactly one backup.
BACKUP_NAME = "services.gpg"
# What a restore replaces is kept here first, one dated file per restore, so a
# second attempt never overwrites the first one's way back.
SAFETY_DIR = BACKUP_DIR / "pre-restore"
LOCK_PATH = STATE_ROOT / "service-backup.lock"

# The volume the stopped services are copied into before anything is encrypted,
# and the helper container. Both by fixed name, so what a killed backup left is
# found and removed by the next one.
COPY_VOLUME = "rs-service-backup"
HELPER_CONTAINER = "rs-service-backup-helper"
OWNER_LABEL = "research.service-backup"

# The services in the order they are copied and restored.
SERVICES = ("gitea", "aldine", "search", "mcp")
TITLES = {"gitea": "Gitea", "aldine": "Aldine", "search": "the search service",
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


def _registry_problem(path: Path) -> str | None:
    return "; ".join(mcp_registry.validate(json.loads(path.read_bytes()))) or None


def _read_problem(read: Callable[[Path], Any]) -> Callable[[Path], "str | None"]:
    """The check of a file whose own reader raises a worded refusal."""
    def check(path: Path) -> str | None:
        read(path)
        return None
    return check


# One path component: never `.` or `..`, no separator.
_NAME = r"(?!\.{1,2}(?:/|$))[A-Za-z0-9._-]+"
_SERVER = r"[a-z][a-z0-9-]*"
# Every state file there is: (service, its name below ~/.research-sandbox, the
# check its reader in RS applies). Nothing else is backed up, and a restore
# writes no other name.
_STATE_FILES = tuple((service, re.compile(name), problem) for service, name, problem in (
    ("gitea", r"dev/(?:admin|operator|issue-reader|image-reader)\.token", _token_problem),
    ("gitea", rf"dev/tokens/{_NAME}\.token", _token_problem),
    ("gitea", r"dev/reviewer/token", _token_problem),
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
     _read_problem(lambda p: search.read_settings(rscore._search_model_ok, p))),
    ("search", r"search/claude\.env", _read_problem(search.read_token_file)),
    ("search", r"search/vpn\.json", _read_problem(search.read_exits_file)),
    ("search", r"search/provider-keys\.json", _read_problem(search.read_provider_keys)),
    ("mcp", rf"mcp-run/{_SERVER}\.env",
     _read_problem(lambda p: mcp_run.read_env(p.name[:-len(mcp_run.ENV_SUFFIX)], p))),
    ("mcp", r"mcp-servers\.json", _judged_problem(mcp_servers.judge)),
    ("mcp", r"mcp-grants\.json", _judged_problem(mcp_servers.judge_grants)),
    ("mcp", r"mcp-registry\.json", _registry_problem),
))
_STATE_ROOTS = {"gitea": ("dev", "reviews"), "aldine": ("aldine",), "search": ("search",),
                "mcp": ("mcp-run", "mcp-servers.json", "mcp-grants.json",
                        "mcp-registry.json")}
# In those folders and left out on purpose: lock files, the record of a Gitea
# upgrade (it describes volumes of this host) and a writer's temporary file.
_STATE_LEFT_OUT = re.compile(
    r"dev/gitea-upgrade\.json|dev/(?:mirror-locks|image-build-locks)/.*|.*\.(?:lock|tmp)")


def _state_rule(name: str) -> tuple | None:
    return next((r for r in _STATE_FILES if r[1].fullmatch(name)), None)


def _state_names(service: str, *, warn: bool = False) -> list[str]:
    """The state files a service has now, by their fixed names."""
    found = []
    for root in _STATE_ROOTS[service]:
        top = STATE_ROOT / root
        paths = ([top] if os.path.lexists(top) else []) if root.endswith(".json") else [
            Path(d) / f for d, dirs, files in os.walk(top)
            for f in files + [x for x in dirs if os.path.islink(os.path.join(d, x))]]
        for path in paths:
            name = path.relative_to(STATE_ROOT).as_posix()
            if _state_rule(name):
                if not stat.S_ISREG(path.lstat().st_mode):
                    raise ValidationError(f"{name} in RS's state is not a plain file, so "
                                          "it can neither be backed up nor replaced; "
                                          "nothing was changed")
                found.append(name)
            elif warn and not _STATE_LEFT_OUT.fullmatch(name):
                print(f"warning: {name} in RS's state is not a file RS knows; it is not "
                      "in the backup", file=sys.stderr)
    return sorted(found)


def _check_state(name: str, path: Path, where: str) -> None:
    """Read one state file through the check its own reader applies."""
    try:
        problem = _state_rule(name)[2](path)
    except OSError as e:
        problem = f"it cannot be read: {e.strerror or 'read failed'}"
    except (ValueError, RecursionError):
        problem = "it is damaged"
    except _REFUSALS as e:
        problem = str(e)
    if problem:
        raise ValidationError(f"{name} {where} cannot be used ({problem}); "
                              "nothing was changed")


# --- errors -------------------------------------------------------------------

# What RS's own service routines raise; every text is safe for the browser.
_REFUSALS = (aldine.AldineError, search.SearchError, mcp_run.RunError,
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

def _docker(cmd: list[str], what: str) -> None:
    r = rscore.run(["docker", *cmd], capture_output=True)
    if r.returncode != 0:
        print((r.stderr or "").strip(), file=sys.stderr)
        raise HarnessError(what)


def _helper(script: str, *, args: tuple = (), mounts: tuple = (), stdin: bytes = b"",
            stdout: Any = subprocess.PIPE) -> subprocess.CompletedProcess:
    """Run a script in the helper container: root (the volumes hold files of
    several owners), no network, only the given mounts, and /x in memory for
    what must not reach a disk."""
    cmd = ["docker", "run", "--rm", "-i", "--pull", "never", "--name", HELPER_CONTAINER,
           "--label", f"{OWNER_LABEL}=1", "--network", "none", "--user", "0:0",
           "--tmpfs", "/x:mode=0700", "--entrypoint", "bash"]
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


def _drop_leftovers() -> None:
    """Remove the helper container and the copy volume, by their names; one RS
    did not make here is refused."""
    for kind, name, rm in (("container", HELPER_CONTAINER, ["rm", "-f"]),
                           ("volume", COPY_VOLUME, ["volume", "rm"])):
        fmt = "{{json .Config.Labels}}" if kind == "container" else "{{json .Labels}}"
        r = rscore.run(["docker", kind, "inspect", "-f", fmt, name], capture_output=True)
        if r.returncode != 0:
            continue
        if rscore._mcp_run_labels(r.stdout.strip()).get(OWNER_LABEL) != "1":
            raise ValidationError(f"a {kind} named {name} exists that RS did not make for "
                                  "a backup, so nothing was changed; it has to be removed "
                                  "or renamed on the host first")
        _docker([*rm, name], f"the {kind} {name} of an earlier backup could not be removed")


@contextlib.contextmanager
def _lock() -> Iterator[None]:
    """One backup or restore at a time: two would start each other's stopped
    services in the middle of a copy."""
    STATE_ROOT.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT, 0o600)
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
# Decrypt to the end and unpack the named members. ONLY THE EXIT STATUS COUNTS:
# gpg writes an altered file's contents out in full before it reports it. tar's
# side reads to the end whatever tar does, so that gpg's status is gpg's own.
_GPG_FAILED, _TAR_FAILED = 10, 11
_DECRYPT = _GPG + r"""
into=$1; shift
set +e
gpg --batch --quiet --decrypt --pinentry-mode loopback --passphrase-file /x/pp /in.gpg \
  | { tar -C "$into" -x -p --numeric-owner -- "$@" 2> /x/tar; rc=$?; cat > /dev/null; exit $rc; }
st=("${PIPESTATUS[@]}")
set -e
""" + f"""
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


def _decrypt(script: str, path: Path, passphrase: str, *, args: tuple, mounts: tuple = (),
             stdout: Any) -> None:
    r = _helper(script, args=args, mounts=(f"{path}:/in.gpg:ro", *mounts),
                stdin=passphrase.encode(), stdout=stdout)
    if r.returncode == 0:
        return
    print(r.stderr.decode("utf-8", "replace").strip(), file=sys.stderr)
    if r.returncode == _GPG_FAILED:
        raise HarnessError("the backup did not open", "the passphrase is wrong, or the "
                           "file is damaged or was altered")
    if r.returncode == _TAR_FAILED:
        raise HarnessError("the backup did not unpack", "the file opened, but it is not a "
                           "backup of the services, or there was no room to unpack it")
    raise HarnessError("the backup could not be read")


def _check_backup(path: Path, passphrase: str, stdout: Any) -> None:
    _decrypt(_CHECK_SCRIPT, path, passphrase, args=("/x/out", MANIFEST, STATE),
             stdout=stdout)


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
                  mounts=("/probe", f"{BACKUP_DIR}:/backups:ro"))
    docker_free, backups_free, docker_fs, backups_fs = (int(n) for n in out.split())
    if docker_fs == backups_fs:
        short = docker_free < volumes_kib + file_kib
    else:
        short = docker_free < volumes_kib or backups_free < file_kib
    if short:
        raise ValidationError("there is not enough free disk space: the copies need "
                              f"{volumes_kib // 1024} MiB and the backup file "
                              f"{file_kib // 1024} MiB; nothing was changed")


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
        fd = os.open(STATE_ROOT / name, os.O_RDONLY | os.O_NOFOLLOW)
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
                    _check_state(name, STATE_ROOT / name, "on the host")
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
        _check_backup(part, passphrase, subprocess.DEVNULL)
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
        _drop_leftovers()
        progress.step("wait", "waiting for other Gitea work to finish")
        return _take_backup(SERVICES, req.passphrase, BACKUP_DIR / BACKUP_NAME, progress,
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


def status() -> dict:
    """The kept backup, and the backup of Gitea alone an earlier RS took. File
    stats only: the broker runs this on its one accept thread."""
    return {"backup": _file_facts(BACKUP_DIR / BACKUP_NAME),
            "gitea_only": _file_facts(BACKUP_DIR / rscore.BOARD_EXPORT_NAME)}


def discard(progress=None) -> dict:
    """Remove the kept backup and a stale part of one. Refused while a backup
    or a restore runs."""
    progress = progress or rscore._NULL_PROGRESS
    progress.step("discard", "removing the backup")
    removed = 0
    with _worded(), _lock():
        for name in (BACKUP_NAME, BACKUP_NAME + ".part"):
            with contextlib.suppress(FileNotFoundError):
                (BACKUP_DIR / name).unlink()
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


@dataclass
class ServiceRestoreResult:
    created_at: str                     # when the restored backup was taken
    services: list                      # what was restored
    safety_backup: str                  # "" when there was nothing to replace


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


class _Staged:
    """The manifest and the state files of a checked backup, unpacked into a
    private folder beside their destinations (so each is put in place by a
    rename). What it made is removed by name at the end."""

    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="service-restore.", dir=STATE_ROOT))
        self.folders = [self.root]
        self.files: dict[str, Path] = {}
        self.manifest: dict = {}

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

    def of(self, service: str) -> dict[str, Path]:
        return {n: p for n, p in self.files.items() if _state_rule(n)[0] == service}

    def remove(self) -> None:
        with contextlib.suppress(OSError):
            for path in self.files.values():
                path.unlink(missing_ok=True)
            for folder in reversed(self.folders):
                folder.rmdir()


@contextlib.contextmanager
def _staged(path: Path, passphrase: str) -> Iterator[_Staged]:
    staged = _Staged()
    try:
        with tempfile.TemporaryFile(dir=staged.root) as out:
            _check_backup(path, passphrase, out)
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


def _refuse_contents(staged: _Staged, services: tuple, here: dict) -> None:
    """Every state file through its reader's check, every data folder of a
    server on the backup's list, and nothing replaced by nothing."""
    for s in services:
        for name, path in staged.of(s).items():
            _check_state(name, path, "in the backup")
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


def _fresh_volume(folder: str) -> str:
    """Make the empty volume a data folder is unpacked into, as RS makes it."""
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
    _docker(argv, f"a volume for the data of {TITLES[service]} could not be created")
    return volume


def _put_state(service: str, staged: _Staged) -> None:
    """Put a service's state files in place, one rename each (never the folders:
    a container can hold one mounted), and remove those the backup does not
    have."""
    files = staged.of(service)
    for name, path in files.items():
        target = STATE_ROOT / name
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.replace(path, target)
    for name in _state_names(service):
        if name not in files:
            (STATE_ROOT / name).unlink()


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
    # Aldine and the search service are entries of the MCP server list, so a
    # restored list needs both to put theirs back.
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
    if ("search" in services or listed) and search.is_on():
        steps.append(("starting the search service", lambda: rscore._search_up(quiet)))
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
    progress = progress or rscore._NULL_PROGRESS
    path = Path(req.path).expanduser().resolve()
    if not path.is_file():
        raise ValidationError("there is no backup file of that name")
    if ":" in str(path):
        raise ValidationError("the backup file's path contains ':', which Docker reads as a "
                              "separator; move or rename the file")
    with _worded(), _lock():
        _drop_leftovers()
        progress.step("wait", "waiting for other Gitea work to finish")
        with rscore._gitea_lock(exclusive=True, blocking=True):
            _refuse_gitea_state(replacing=True)
            _require_image()
            progress.step("check", "checking the backup")
            with _staged(path, req.passphrase) as staged:
                return _restore_checked(req, path, staged, progress)


def _restore_checked(req: ServiceRestoreRequest, path: Path, staged: _Staged,
                     progress) -> ServiceRestoreResult:
    services = tuple(s for s in SERVICES if s in staged.manifest["services"]
                     and req.only in ("", s))
    if not services:
        raise ValidationError("the backup holds no Gitea; nothing was changed")
    _refuse_versions(staged, services)
    here = {s: _volumes(s) for s in services}
    _refuse_contents(staged, services, here)
    folders = [f for f in staged.manifest["contents"] if _folder_service(f) in services]
    if GITEA_FOLDER in folders:
        image = "gitea/gitea:" + _installed_version("gitea")
        if not rscore.run_quiet(["docker", "image", "inspect", image]):
            progress.step("pull", "fetching Gitea")
            _docker(["pull", image], "Gitea could not be downloaded; nothing was changed")

    progress.step("space", "checking there is room for the restore")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    old = sum(_size_kib(s, v) for s in services for v in here[s].values())
    new = sum(staged.manifest["contents"][f] for f in folders)
    # The safety backup's copies are gone before the new data is written; its
    # file stays.
    _require_room(max(old, new), old)

    safety = ""
    if any(here[s] or _state_names(s) for s in services):
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        progress.step("safety", "backing up what is here now")
        safety = _take_backup(services, req.passphrase, SAFETY_DIR / f"services-{stamp}.gpg",
                              progress, gitea_lock=contextlib.nullcontext(),
                              safety=True).path
        progress.step("safety", "what is here now is kept in pre-restore, beside the backup, "
                                f"as services-{stamp}.gpg")

    try:
        progress.step("replace", "removing the services' old data")
        for s in services:
            _remove_old(s, here[s], staged)
        progress.step("unpack", "unpacking the backup")
        mounts = tuple(f"{_fresh_volume(f)}:/to/{f}" for f in folders)
        if folders:
            _decrypt(_DECRYPT, path, req.passphrase, args=("/to", *folders), mounts=mounts,
                     stdout=subprocess.DEVNULL)
        for s in services:
            with (mcp_servers.lock() if s == "mcp" else contextlib.nullcontext()):
                _put_state(s, staged)
        if "aldine" in services:
            rscore._aldine_write_tab_record()
    except BaseException as e:
        raise HarnessError(
            "the restore stopped part way",
            f"{_reason(e)}; the services it was replacing are down or incomplete, so restore "
            "again" + (", from this backup or from the one just taken of what was here before"
                       if safety else "")) from None
    failed = _start_services(services, staged, progress)
    if failed:
        raise HarnessError("the backup was restored, but not everything started",
                           "; ".join(failed))
    return ServiceRestoreResult(created_at=staged.manifest["created_at"],
                                services=list(services), safety_backup=safety)
