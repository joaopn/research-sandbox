"""places — where what the services' containers write is kept.

Stdlib only; of RS it imports only paths. Everything such a container writes is
an ITEM with a fixed name (`rs-gitea-data`, `rs-aldine-secrets`, …), and an item
is one of two things: a Docker volume of that name, or a folder of that name
directly in the folder its kind's setting names (.env, or the environment):

  RS_GITEA_DATA    Gitea's data, one item per kept release
  RS_ALDINE_DATA   Aldine's papers and its secrets
  RS_SEARCH_DATA   the runner's conversations, its inner Docker and its stealth
                   browser
  RS_MCP_DATA      the data and packages of the MCP servers RS runs
  RS_INNER_DOCKER  each project's inner Docker

A setting that is not set means Docker volumes. It decides where a NEW item is
made; an item that exists is used where it is, and changing a setting moves
nothing. An item found in two places is an error, never a choice.

A folder has no labels, so RS writes down, for each item it makes in one, the
folder and the labels a volume would carry (paths.item_record_file). The folder a
setting names is the operator's: RS never makes, changes or removes it, and uses
it only when no other user of the machine can enter it (_setting_folder): what a
container writes there can be a program that runs as root for whoever starts it.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Callable, Sequence

import paths

# {setting: the names of its kind's items}. The one check of a name before it
# becomes a path.
_KINDS = {
    "RS_GITEA_DATA": re.compile(r"rs-gitea-data(?:-\d+(?:\.\d+)*)?"),
    "RS_ALDINE_DATA": re.compile(r"rs-aldine-(?:data|secrets)"),
    "RS_SEARCH_DATA": re.compile(r"rs-search-(?:conversations|docker|stealth-browser)"),
    "RS_MCP_DATA": re.compile(r"rs-mcpsrv-[a-z][a-z0-9-]*-(?:data|pkg-[1-9][0-9]*)"),
    "RS_INNER_DOCKER": re.compile(r"rs-docker-[A-Za-z0-9][A-Za-z0-9_-]*"),
}

# What removes an item's folder: it needs nothing but a shell.
REMOVE_IMAGE = "alpine:3.20"

# What makes one: RS's base image, which RS always has (rscore.MINIMAL_BASE_IMAGE).
MAKE_IMAGE = "rs-minimal-base:latest"

# The first use of an item in a folder: the archive on stdin is what the item's
# image has at the data path, owners and modes included, the folder's own too.
_MAKE_SCRIPT = 'mkdir "/place/$1" && tar -xpf - --numeric-owner -C "/place/$1"'
# What Docker says when the image has nothing at the path.
_NO_SUCH_PATH = "Could not find the file"
# The one recursive delete, of the item's own folder. `rm` follows no link
# inside it.
_REMOVE_SCRIPT = 'cd /place && [ -d "$1" ] && [ ! -L "$1" ] && rm -rf -- "$1"'

Docker = Callable[[Sequence[str]], subprocess.CompletedProcess]


class PlaceError(Exception):
    """An item that cannot be used, made or removed where it is. The text names
    the setting and what was found; it can reach the browser."""


def _docker(cmd: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def _setting(item: str) -> "str | None":
    return next((s for s, names in _KINDS.items() if names.fullmatch(item)), None)


def check() -> None:
    """Raise paths.LocationError when a setting is not an absolute path. Whether
    its folder is there and closed to others is asked when an item is used."""
    for setting in _KINDS:
        paths._folder(setting)


def _setting_folder(setting: str) -> "Path | None":
    """The folder a setting names, refused unless it is a real one that only the
    user RS runs as can enter; None: not set."""
    folder = paths._folder(setting)
    if folder is None:
        return None
    if not _is_there(folder):
        raise PlaceError(f"{setting} in .env names the folder {folder}, which does not exist; "
                         "RS does not make it. Make the folder (or connect its disk), or "
                         f"change {setting}")
    found = folder.lstat()
    wrong = ("belongs to another user" if found.st_uid != os.geteuid() else
             "other users of this machine can enter"
             if found.st_mode & (stat.S_IRWXG | stat.S_IRWXO) else "")
    if wrong:
        raise PlaceError(f"{setting} in .env names the folder {folder}, which {wrong}. RS keeps "
                         "data there only in a folder that only its own user can enter")
    return folder


def folder_for(item: str) -> "Path | None":
    """The folder a new item of this name is made in; None: a Docker volume."""
    setting = _setting(item)
    return _setting_folder(setting) if setting else None


def _is_there(path: Path) -> bool:
    """Whether the folder exists; anything else of its name is refused."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return False
    except OSError as e:
        raise PlaceError(f"{path} cannot be read ({e.strerror or 'read failed'})") from None
    if not stat.S_ISDIR(mode):
        raise PlaceError(f"{path} is {'a link' if stat.S_ISLNK(mode) else 'not a folder'}; RS "
                         "keeps data only in a real folder of that name, so nothing was used "
                         "or removed")
    return True


def _record(item: str) -> "dict | None":
    """{folder, labels} of an item RS made in a folder, or None."""
    path = paths.item_record_file(item)
    try:
        record = json.loads(path.read_text())
        return {"folder": Path(record["folder"]), "labels": dict(record["labels"])}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        raise PlaceError(f"RS's record of where {item} is ({path}) cannot be read, so "
                         "nothing was changed") from None


def in_folder(item: str) -> "Path | None":
    """The item's own folder; None when it is not in one."""
    folder, record = folder_for(item), _record(item)
    if record and record["folder"] != folder and _is_there(record["folder"] / item):
        setting = _setting(item)
        raise PlaceError(
            f"{item} is in the folder {record['folder']}, which {setting} in .env does not "
            f"name any more, so RS does not use it and makes no new one. Set {setting} to "
            "that folder again. " + (
                "A project's inner Docker is not moved to another folder: destroying the "
                "project leaves this one as it is" if setting == "RS_INNER_DOCKER" else
                "To move the data instead: back up the services with the old setting, change "
                "it, and restore over them; RS leaves the old folder as it is"))
    return folder / item if folder and _is_there(folder / item) else None


def exists(item: str, docker: Docker = _docker) -> bool:
    """Whether the item is there, in either form; in both is an error."""
    here = in_folder(item)
    volume = docker(["docker", "volume", "inspect", item]).returncode == 0
    if here and volume:
        raise PlaceError(f"{item} exists twice: as the Docker volume {item} and as the folder "
                         f"{here}. RS does not choose between them; one of the two has to be "
                         "renamed or removed on the host first")
    return bool(here) or volume


def left_behind(item: str, docker: Docker = _docker) -> "Path | None":
    """The item's folder when RS made it in one its setting does not name any more
    and there is none where the setting says; else None. A restore leaves such a
    folder where it is and makes the item anew (forget)."""
    folder, record = folder_for(item), _record(item)
    if (record is None or record["folder"] == folder or not _is_there(record["folder"] / item)
            or (folder and _is_there(folder / item))
            or docker(["docker", "volume", "inspect", item]).returncode == 0):
        return None
    return record["folder"] / item


def forget(item: str) -> None:
    """RS does not know the item's folder any more; the folder stays."""
    paths.item_record_file(item).unlink(missing_ok=True)


def labels(item: str) -> "dict | None":
    """The labels RS gave an item that is in a folder ({} when RS did not make
    it); None when it is not in one, and a volume's are Docker's to tell."""
    if in_folder(item) is None:
        return None
    record = _record(item)
    return record["labels"] if record and record["folder"] == folder_for(item) else {}


def folder_items(*settings: str) -> dict[str, Path]:
    """{name: its path} of everything named like an item in the folders these
    settings (all five when none is given) name, and of each item of their kinds
    RS made in a folder its setting does not name now."""
    found = {}
    settings = settings or tuple(_KINDS)
    for setting in settings:
        folder, names = _setting_folder(setting), _KINDS[setting]
        if folder is None:
            continue
        try:
            found.update({n: folder / n for n in os.listdir(folder) if names.fullmatch(n)})
        except OSError as e:
            raise PlaceError(f"the folder {folder}, which {setting} in .env names, cannot be "
                             f"read ({e.strerror or 'read failed'})") from None
    for item in paths.recorded_items():
        record = _record(item) if _setting(item) in settings else None
        if record and os.path.lexists(record["folder"] / item):
            found.setdefault(item, record["folder"] / item)
    return found


def _bind(source: Path, target: str, *options: str) -> list[str]:
    """--mount, not -v: Docker refuses a missing folder instead of making it."""
    quoted = str(source).replace('"', '""')
    return ["--mount", ",".join(("type=bind", f'"src={quoted}"', f"dst={target}", *options))]


def mount(item: str, target: str, *, read_only: bool = False,
          docker: Docker = _docker) -> list[str]:
    """The `docker run` arguments that mount the item at `target`."""
    here = in_folder(item)
    if folder_for(item) is not None and not exists(item, docker):
        raise PlaceError(f"{item} is neither in the folder {folder_for(item)} nor a Docker "
                         "volume")
    if here is None:
        return ["-v", f"{item}:{target}" + (":ro" if read_only else "")]
    return _bind(here, target, *(["readonly"] if read_only else []))


def make(item: str, *, image: str, path: str, labels: Sequence[str] = (),
         docker: Docker = _docker) -> None:
    """Make the item where its setting says. `labels` are `docker volume create`
    arguments (--label name=value …). `image` and `path`: what a folder is first
    filled from (a volume is filled by the first container that mounts it)."""
    folder = folder_for(item)
    if folder is None:
        r = docker(["docker", "volume", "create", *labels, item])
    else:
        if exists(item, docker):
            raise PlaceError(f"{item} exists already, so no new one was made")
        # First, so that a folder RS was cut off making is still known as RS's.
        _write_record(item, folder, labels)
        r = _fill(item, folder, image, path, docker)
        if r.returncode != 0 and not _is_there(folder / item):
            forget(item)
    _refuse_failed(r, f"{item} could not be made")


def _fill(item: str, folder: Path, image: str, path: str,
          docker: Docker) -> subprocess.CompletedProcess:
    """Make the item's folder with what the image has at `path`, as Docker fills
    a new volume; else empty, root's. Nothing of the image runs (it may have no
    shell): Docker copies out of a container that is never started."""
    source = f"{item}_image"            # no other container of RS's has such a name
    docker(["docker", "rm", "-f", "-v", source])        # one a cut-off make left
    r = docker(["docker", "create", "--name", source, "--network", "none", image, "sh"])
    if r.returncode != 0:
        return r
    try:
        copy = subprocess.Popen(["docker", "cp", f"{source}:{path}/.", "-"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        r = subprocess.run(["docker", "run", "--rm", "-i", "--pull", "never", "--network",
                            "none", "--user", "0:0", "--cap-drop", "MKNOD",
                            *_bind(folder, "/place"), "--entrypoint", "sh", MAKE_IMAGE,
                            "-c", _MAKE_SCRIPT, "sh", item],
                           stdin=copy.stdout, capture_output=True, text=True)
        copy.stdout.close()             # a helper that ended early ends the copy too
        said = copy.stderr.read()
        failed = copy.wait() != 0
    finally:
        docker(["docker", "rm", "-f", "-v", source])
    if failed and _NO_SUCH_PATH in said and _is_there(folder / item):
        return subprocess.CompletedProcess(r.args, 0, "", "")       # an empty folder
    if failed and r.returncode == 0:
        return subprocess.CompletedProcess(copy.args, 1, "", said)
    return r


def make_for_first_use(item: str, *, image: str, path: str) -> None:
    """Before a container mounts an item without labels: make it when it belongs
    in a folder and is nowhere yet. A volume Docker makes with the container."""
    if folder_for(item) is not None and not exists(item):
        make(item, image=image, path=path)


def remove(item: str, docker: Docker = _docker) -> None:
    """Remove the item. In a folder this deletes the item's own folder, and only
    that: a real folder with an item's name, directly in the folder the setting
    names now (in_folder), by a root container that has nothing else mounted
    (the files belong to the service's user). A disk mounted inside it is not
    carried into that container."""
    here = in_folder(item)
    if here is None:
        r = docker(["docker", "volume", "rm", item])
    else:
        exists(item, docker)            # refuses one that is also a volume
        # Docker itself refuses to remove a volume a container mounts.
        users = docker(["docker", "ps", "-a", "--filter", f"volume={here}",
                        "--format", "{{.Names}}"])
        _refuse_failed(users, f"{item} could not be removed")
        if users.stdout.strip():
            raise PlaceError(f"{item} could not be removed: the container "
                             f"{users.stdout.split()[0]} uses the folder {here}")
        r = docker(["docker", "run", "--rm", "--network", "none", "--user", "0:0",
                    *_bind(here.parent, "/place", "bind-recursive=disabled"),
                    "--entrypoint", "sh", REMOVE_IMAGE, "-c", _REMOVE_SCRIPT, "sh", item])
    _refuse_failed(r, f"{item} could not be removed")
    if here is not None:
        forget(item)


def _refuse_failed(r: subprocess.CompletedProcess, what: str) -> None:
    if r.returncode != 0:
        said = [line.strip() for line in (r.stderr or "").splitlines() if line.strip()]
        raise PlaceError(what + (f" ({said[0]})" if said else ""))


def _write_record(item: str, folder: Path, labels: Sequence[str]) -> None:
    path = paths.item_record_file(item)
    part = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part.write_text(json.dumps({
            "folder": str(folder),
            "labels": dict(v.split("=", 1) for v in labels if v != "--label")}) + "\n")
        part.replace(path)
    except OSError as e:
        raise PlaceError(f"RS could not write down where it makes {item} "
                         f"({e.strerror or 'write failed'}), so it was not made") from None
