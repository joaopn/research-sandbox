"""image_set — the images RS builds, from rs-images.json at the repository's root.

Stdlib only; it imports nothing of RS. The file lists every image in build
order (an image comes after the one its FROM names), each with its name
(built as `<name>:latest`), its Dockerfile and its build context, both relative
to the root. Its optional `pins` names a file of KEY=VALUE lines. An image is
built with `--build-arg KEY=VALUE` for each pin whose `ARG KEY` its Dockerfile
declares, and with nothing else. Compose builds the router from
cli/docker-compose.yml, which names the same folder.

A published set is in a registry as `<registry>/<name>:<version>`, and its
rs-broker image names both (agent/Dockerfile.broker): that RS pulls the set
instead of building it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
FILE_NAME = "rs-images.json"


class ImageSetError(Exception):
    """What is wrong with the file, or an image it does not list. The text can
    reach the browser: it names files of the repository, never a host path."""


@dataclass(frozen=True)
class Image:
    name: str
    dockerfile: str
    context: str

    @property
    def tag(self) -> str:
        return f"{self.name}:latest"


def _relative(value: object, what: str) -> str:
    """`value`, checked to be a path inside the repository."""
    if not isinstance(value, str) or not value:
        raise ImageSetError(f"{FILE_NAME}: {what} is missing or is not text")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ImageSetError(f"{FILE_NAME}: {what} is {value!r}, which is not a path "
                            "inside the repository")
    return value


def _read() -> dict:
    try:
        data = json.loads((ROOT / FILE_NAME).read_text(encoding="utf-8"))
    except OSError as e:
        raise ImageSetError(f"{FILE_NAME} cannot be read ({e.strerror})") from None
    except ValueError as e:
        raise ImageSetError(f"{FILE_NAME} is not valid JSON: {e}") from None
    if not isinstance(data, dict):
        raise ImageSetError(f"{FILE_NAME} is not a JSON object")
    return data


def images() -> list[Image]:
    """The set, in build order."""
    entries = _read().get("images")
    if not isinstance(entries, list) or not entries:
        raise ImageSetError(f"{FILE_NAME}: `images` is missing or is not a list of images")
    out: list[Image] = []
    for number, entry in enumerate(entries, 1):
        name = entry.get("name") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            raise ImageSetError(f"{FILE_NAME}: image number {number} has no `name`")
        if any(image.name == name for image in out):
            raise ImageSetError(f"{FILE_NAME}: {name} is listed twice")
        out.append(Image(name, _relative(entry.get("dockerfile"), f"{name}'s `dockerfile`"),
                         _relative(entry.get("context"), f"{name}'s `context`")))
    return out


def find(tag: str) -> Image:
    """The image built as `tag` (`<name>:latest`)."""
    for image in images():
        if image.tag == tag:
            return image
    raise ImageSetError(f"{FILE_NAME} does not list the image {tag}")


def pins_file() -> "Path | None":
    """The file `pins` names, or None when the set has none."""
    data = _read()
    if "pins" not in data:
        return None
    path = ROOT / _relative(data["pins"], "`pins`")
    if not path.is_file():
        raise ImageSetError(f"{FILE_NAME}: `pins` names {data['pins']}, which is not a file")
    return path


def build_argv(image: Image, pins: dict[str, str]) -> list[str]:
    """The `docker build` command of one image, given the pins' values."""
    dockerfile = ROOT / image.dockerfile
    try:
        text = dockerfile.read_text(encoding="utf-8")
    except OSError as e:
        raise ImageSetError(f"{FILE_NAME}: {image.name}'s Dockerfile {image.dockerfile} "
                            f"cannot be read ({e.strerror})") from None
    declared = set(re.findall(r"^\s*ARG\s+(\w+)", text, re.M))
    build_args: list[str] = []
    for key, value in pins.items():
        if key in declared:
            build_args += ["--build-arg", f"{key}={value}"]
    return ["docker", "build", "-f", str(dockerfile), "-t", image.tag,
            *build_args, str(ROOT / image.context)]
