#!/usr/bin/env python3
"""Run the project lifecycle tests in a throwaway Docker-in-Docker environment.

    python3 tests/lifecycle/run.py                 # one run: build, start RS, run the tests
    python3 tests/lifecycle/run.py --editor        # the same, the projects with the editor
    python3 tests/lifecycle/run.py --only sandbox  # one part of the tests
    python3 tests/lifecycle/run.py down            # remove the environment and its volumes

The tests create, stop, start and update real projects, so they never run
against a Docker daemon that holds anything else. A run stands up a privileged
`docker:dind` container with a daemon of its own, builds this tree's images
inside it, starts RS there as an ordinary uid-1000 user (its own container,
which brings up the router and the web UI), and runs pytest on
tests/lifecycle/ inside it. Nothing reaches the Docker daemon the command is
started from except the environment's own container, image and two volumes,
all named after ENV_NAME. conftest.py refuses to run the tests against any
daemon that does not carry DAEMON_LABEL, which only the environment's has.

Between runs two named volumes are kept: the environment's Docker store (so a
later run reuses the images and the build cache) and RS's cache folder inside
(so the agent, editor and reader downloads are not fetched again). The
container itself is replaced at every run, so the copy of the tree and RS's
data folder, which live in the container's own filesystem, start empty.
What the previous run left in the store (containers, volumes, networks) is
removed with Docker's own commands at the start of the next run; images stay.
No path is ever deleted.

Only one run (or `down`) at a time uses the volumes: a lock file in the
system's temporary folder is held for the whole command.

Standard library only, like research.py.
"""
from __future__ import annotations

import argparse
import fcntl
import io
import json
import os
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

# The repository this file belongs to (tests/lifecycle/run.py -> the root).
TREE = Path(__file__).resolve().parents[2]

# Every name the environment creates on the outer daemon derives from this.
ENV_NAME = "rs-lifecycle-tests"
DOCKER_VOLUME = f"{ENV_NAME}-docker"      # the inner daemon's store
HOME_VOLUME = f"{ENV_NAME}-rs-home"       # RS's cache folder inside

# The label on the environment's container and volumes (outer daemon), and on
# its inner daemon (`docker info` Labels). conftest.py reads DAEMON_LABEL.
LABEL_KEY = "research-sandbox.lifecycle-tests"
CONTAINER_LABEL = f"{LABEL_KEY}=environment"
DAEMON_LABEL = f"{LABEL_KEY}=daemon"

# The inner daemon. 29.5.3 is the Engine RS is developed against; RS refuses
# to start below Engine 29.0.0 (rscore.ENGINE_VERSION_FLOOR), so the stock
# image of an older line cannot serve. The derived image adds what RS and the
# tests need inside (research.py is stdlib Python and calls only `docker`,
# whose Compose and Buildx plugins the stock image has; GNU tar unpacks the
# tree streamed in; pytest runs the tests) and the uid-1000 user RS runs as, as
# on a real host.
DIND_BASE = "docker:29.5.3-dind"
ENV_IMAGE = f"{ENV_NAME}:29.5.3"
ENV_DOCKERFILE = f"""\
FROM {DIND_BASE}
RUN apk add --no-cache bash python3 py3-pytest tar \\
 && (getent group docker >/dev/null || addgroup -S docker) \\
 && adduser -D -u 1000 -s /bin/bash research && addgroup research docker \\
 && mkdir -p /work && chown research:research /work
"""

# The inner daemon's own address pools. They sit outside every range the
# product uses (172.17/16 for a daemon's docker0, 10.201/16 for networks
# created inside a project, 192.168.99-111 for RS's fixed networks) and
# outside 10.210/16 and 10.211/16, which another private runner on a
# development machine may use, so both can run side by side.
INNER_BRIDGE_IP = "10.221.0.1/16"
INNER_NETWORK_POOL = "10.220.0.0/16"
# A /24 per network, Docker's own default slice size: 256 networks in the pool,
# far more than a lifecycle run creates.
INNER_NETWORK_SLICE = 24

# Paths inside the environment. The tree and RS's data folder live in the
# container's filesystem, fresh at every run; RS's cache folder is HOME_VOLUME,
# mounted at its default place in the data folder, which RS's container mounts.
# The data folder has a name of its own at every run: a run that was killed left
# containers that come up again with the daemon, and Docker makes the folders
# they mount, as root.
INNER_USER = "research"
INNER_HOME = "/home/research"
INNER_RS_DATA = f"/work/data-{secrets.token_hex(3)}"
INNER_RS_CACHE = f"{INNER_RS_DATA}/cache"
INNER_TREE = "/work/research-sandbox"
INNER_RESULTS = "/work/pytest-results.xml"
# RS's own container there (compose.yaml).
RS_CONTAINER = "rs-broker"

# Set in pytest's environment by --editor; test_lifecycle.py reads it.
EDITOR_ENV = "RS_LIFECYCLE_EDITOR"
# What --only takes, and the tests each one runs: the test class of a project
# type, or a module of its own.
ONLY_TARGETS = {
    "sandbox": "test_lifecycle.py::TestSandbox",
    "sandbox-dind": "test_lifecycle.py::TestSandboxDind",
    "lab": "test_lifecycle.py::TestLab",
    "tab-session": "test_tab_session.py",
}

# How long the inner daemon may take to answer after the container starts.
# Measured on the development machine (container start to "API listen" in the
# daemon's log): 0.6 s on an empty store, 1.3 s on a store kept from an earlier
# run (some 20 images). A wait twenty times the slower reading absorbs a busy
# machine, and still ends a wedged daemon's wait within a minute, short enough
# that nobody mistakes it for a build; the failure says where to look.
DOCKERD_WAIT_S = 30
# How often the wait asks: the start takes seconds, so a one-second grain
# adds at most a second to it.
DOCKERD_POLL_S = 1
# At the end of a run the container is stopped. The inner daemon gives its
# containers Docker's default shutdown time (15 s, `dockerd --shutdown-timeout`)
# before it kills them; the outer stop waits twice that, so the inner daemon
# always finishes its own shutdown (and leaves its store clean) before the
# outer one would kill it. Measured: with Docker's default 10 s outer wait the
# container was killed mid-shutdown (exit 137) after a run.
INNER_SHUTDOWN_S = 15
ENV_STOP_S = 2 * INNER_SHUTDOWN_S

# One run at a time: held for the whole command, never deleted (removing a
# lock file another process holds open would let a third one in).
LOCK_PATH = Path(tempfile.gettempdir()) / f"{ENV_NAME}.lock"


class EnvError(Exception):
    """A step of the environment failed; the message says which and why."""


def docker(*args: str, check: bool = True, capture: bool = True,
           input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    """Run a docker command against the daemon this command was started with."""
    r = subprocess.run(["docker", *args], input=input_bytes,
                       capture_output=capture)
    if check and r.returncode != 0:
        err = (r.stderr or b"").decode(errors="replace").strip() if capture else ""
        raise EnvError(f"`docker {' '.join(args[:3])} …` failed (exit {r.returncode})"
                       + (f": {err}" if err else ""))
    return r


def in_env(*args: str, user: str = "0", workdir: str | None = None,
           check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    """Run a command inside the environment (as root unless `user` is given;
    in `workdir` when given)."""
    extra = []
    if user != "0":
        # Unbuffered, so research.py's own lines interleave with docker's.
        extra = ["-e", f"HOME={INNER_HOME}", "-e", f"USER={user}",
                 "-e", "PYTHONUNBUFFERED=1"]
    if workdir:
        extra += ["-w", workdir]
    return docker("exec", "-u", user, *extra, ENV_NAME, *args,
                  check=check, capture=capture)


def out(r: subprocess.CompletedProcess) -> str:
    return (r.stdout or b"").decode(errors="replace").strip()


def take_lock():
    """Hold the environment's lock for the life of this process, or refuse."""
    f = open(LOCK_PATH, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise EnvError(f"another run of the lifecycle tests is using {ENV_NAME} "
                       f"(lock {LOCK_PATH}); wait for it to finish")
    return f


def labels_of(kind: str, name: str) -> dict | None:
    """The labels of an existing container or volume, None when absent."""
    r = docker(kind, "inspect", "-f", "{{json .Labels}}" if kind == "volume"
               else "{{json .Config.Labels}}", name, check=False)
    if r.returncode != 0:
        return None
    return json.loads(out(r) or "null") or {}


def refuse_foreign(kind: str, name: str) -> bool:
    """True when `name` exists and is the environment's; error when it exists
    and is not (something else took the name: never remove it)."""
    labels = labels_of(kind, name)
    if labels is None:
        return False
    key, _, value = CONTAINER_LABEL.partition("=")
    if labels.get(key) != value:
        raise EnvError(f"a {kind} named {name} exists and was not made by this "
                       f"environment (no {CONTAINER_LABEL} label); remove or "
                       f"rename it, then run again")
    return True


def ensure_volume(name: str) -> None:
    if not refuse_foreign("volume", name):
        docker("volume", "create", "--label", CONTAINER_LABEL, name)


def build_env_image() -> None:
    """Build (or find in the cache) the environment's image."""
    r = docker("build", "-q", "-t", ENV_IMAGE, "-",
               input_bytes=ENV_DOCKERFILE.encode(), check=False)
    if r.returncode != 0:
        raise EnvError("building the environment's image failed:\n"
                       + (r.stderr or b"").decode(errors="replace"))


def start_env() -> None:
    """Replace the environment's container with a fresh one on the kept volumes."""
    if refuse_foreign("container", ENV_NAME):
        docker("rm", "-f", ENV_NAME)
    ensure_volume(DOCKER_VOLUME)
    ensure_volume(HOME_VOLUME)
    # The command starts with `dockerd`, so the image's entrypoint adds no TCP
    # listener: the inner daemon answers on its unix socket only.
    docker("run", "-d", "--privileged", "--name", ENV_NAME,
           "--label", CONTAINER_LABEL,
           "-v", f"{DOCKER_VOLUME}:/var/lib/docker",
           "-v", f"{HOME_VOLUME}:{INNER_RS_CACHE}",
           ENV_IMAGE,
           "dockerd", "--host=unix:///var/run/docker.sock",
           "--default-runtime", "runc",
           f"--shutdown-timeout={INNER_SHUTDOWN_S}",
           "--label", DAEMON_LABEL,
           "--bip", INNER_BRIDGE_IP,
           "--default-address-pool",
           f"base={INNER_NETWORK_POOL},size={INNER_NETWORK_SLICE}")
    deadline = time.monotonic() + DOCKERD_WAIT_S
    while in_env("docker", "info", check=False).returncode != 0:
        if time.monotonic() > deadline:
            raise EnvError(f"the environment's Docker daemon did not answer within "
                           f"{DOCKERD_WAIT_S}s; see: docker logs {ENV_NAME}")
        time.sleep(DOCKERD_POLL_S)
    labels = json.loads(out(in_env("docker", "info", "--format", "{{json .Labels}}")) or "[]")
    if DAEMON_LABEL not in (labels or []):
        raise EnvError(f"the environment's daemon does not carry {DAEMON_LABEL}")
    # Docker made both for the volume's mount, as root: they must be the inner
    # user's.
    in_env("chown", f"{INNER_USER}:{INNER_USER}", INNER_RS_DATA, INNER_RS_CACHE)


def clear_inner_daemon() -> None:
    """Remove what an earlier run left in the environment's daemon (its
    containers, volumes and networks; images stay as the build cache)."""
    # First: a run that was killed left RS running, so it has come up again with
    # the daemon and would make containers while the others are removed.
    in_env("docker", "rm", "-f", RS_CONTAINER, check=False)
    ids = out(in_env("docker", "ps", "-aq")).split()
    if ids:
        in_env("docker", "rm", "-f", *ids)
    vols = out(in_env("docker", "volume", "ls", "-q")).split()
    if vols:
        in_env("docker", "volume", "rm", "-f", *vols)
    nets = out(in_env("docker", "network", "ls", "-q", "--filter", "type=custom")).split()
    if nets:
        in_env("docker", "network", "rm", *nets)
    print(f"cleared the environment's daemon: {len(ids)} container(s), "
          f"{len(vols)} volume(s), {len(nets)} network(s)")
    r = in_env("docker", "run", "--rm", "alpine:3.20", "true", check=False)
    if r.returncode != 0:
        raise EnvError("the environment's daemon cannot run a container:\n"
                       + (r.stderr or b"").decode(errors="replace"))


def tree_files() -> list[str]:
    """The tree's files as git sees them: tracked, plus new files not ignored
    (a test written and not yet committed is run too). Files git ignores,
    such as .env, never travel."""
    r = subprocess.run(["git", "-C", str(TREE), "ls-files", "-z", "--cached",
                        "--others", "--exclude-standard"], capture_output=True)
    if r.returncode != 0:
        raise EnvError("`git ls-files` failed in " + str(TREE) + ": "
                       + r.stderr.decode(errors="replace").strip())
    names = sorted({n for n in r.stdout.decode().split("\0") if n})
    # A tracked file deleted in the working copy is not sent.
    return [n for n in names if os.path.lexists(TREE / n)]


def env_file_text() -> str:
    """The inner stack's .env: the template's lines, with RS's data folder
    inside the environment."""
    example = (TREE / ".env.example").read_text()
    lines = [line for line in example.splitlines() if not line.startswith("RS_DATA=")]
    return ("\n".join(lines) + "\n\n# Written by tests/lifecycle/run.py for the "
            "throwaway environment.\n" + f"RS_DATA={INNER_RS_DATA}\n")


def copy_tree() -> None:
    """Stream the tree and its .env into the fresh container as the inner user."""
    in_env("mkdir", "-p", INNER_TREE, INNER_RS_DATA, user=INNER_USER)
    files = tree_files()
    p = subprocess.Popen(["docker", "exec", "-i", "-u", INNER_USER, ENV_NAME,
                          "tar", "-xf", "-", "-C", INNER_TREE],
                         stdin=subprocess.PIPE)
    try:
        with tarfile.open(fileobj=p.stdin, mode="w|", format=tarfile.GNU_FORMAT) as tar:
            for name in files:
                tar.add(str(TREE / name), arcname=name, recursive=False)
            data = env_file_text().encode()
            info = tarfile.TarInfo(".env")
            info.size = len(data)
            info.mode = 0o644
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
    except BrokenPipeError:
        pass   # tar inside died; its own message is on stderr and its status below
    finally:
        try:
            p.stdin.close()
        except BrokenPipeError:
            pass
    if p.wait() != 0:
        raise EnvError("copying the tree into the environment failed")
    print(f"copied {len(files)} files into {ENV_NAME}:{INNER_TREE}")


def step(title: str, *cmd: str) -> float:
    """Run one command in the environment as the inner user, streaming its
    output; return how long it took."""
    print(f"\n=== {title} ===", flush=True)
    t0 = time.monotonic()
    r = in_env(*cmd, user=INNER_USER, workdir=INNER_TREE, check=False, capture=False)
    took = time.monotonic() - t0
    if r.returncode != 0:
        raise EnvError(f"{title} failed (exit {r.returncode}) after {took:.0f}s")
    print(f"--- {title}: {took:.0f}s", flush=True)
    return took


def counts_from_results() -> str | None:
    """pytest's counts, read from the JUnit XML it wrote inside."""
    r = in_env("cat", INNER_RESULTS, check=False)
    if r.returncode != 0:
        return None
    root = ET.fromstring(r.stdout)
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    n = {k: sum(int(s.get(k, 0)) for s in suites)
         for k in ("tests", "failures", "errors", "skipped")}
    passed = n["tests"] - n["failures"] - n["errors"] - n["skipped"]
    return (f"{passed} passed, {n['failures']} failed, {n['errors']} errors, "
            f"{n['skipped']} skipped ({n['tests']} tests)")


def cmd_run(editor: bool, only: str | None) -> int:
    lock = take_lock()
    t0 = time.monotonic()
    times: list[tuple[str, float]] = []

    def timed(title, fn):
        s = time.monotonic()
        fn()
        times.append((title, time.monotonic() - s))

    started = False
    try:
        timed("environment image", build_env_image)
        started = True
        timed("environment start", start_env)
        timed("clear leftovers", clear_inner_daemon)
        timed("copy tree", copy_tree)
        for title, cmd in (
                ("research start --rebuild", ("python3", "research.py", "start", "--rebuild")),
                ("research reader pull", ("python3", "research.py", "reader", "pull"))):
            times.append((title, step(title, *cmd)))
        # By node id: `-k TestSandbox` would match TestSandboxDind too.
        target = "tests/lifecycle"
        if only:
            target += f"/{ONLY_TARGETS[only]}"
        print(f"\n=== pytest {target} ===", flush=True)
        s = time.monotonic()
        r = in_env("env", *([f"{EDITOR_ENV}=1"] if editor else []),
                   "python3", "-m", "pytest", target, "-p", "no:cacheprovider",
                   "-rs", f"--junitxml={INNER_RESULTS}",
                   user=INNER_USER, workdir=INNER_TREE, check=False, capture=False)
        times.append(("pytest", time.monotonic() - s))
        counts = counts_from_results()
        print("\n=== timings ===")
        for title, took in times:
            print(f"  {title:<28}{took:7.0f}s")
        print(f"  {'total':<28}{time.monotonic() - t0:7.0f}s")
        print(f"\nlifecycle tests: {counts or 'pytest wrote no results'} "
              f"(pytest exit {r.returncode})")
        return r.returncode
    finally:
        # Nothing keeps running unattended: the container stops, and stays
        # (with its volumes) for a look until the next run or `down`.
        if started:
            # RS's container by itself first: it stops the web UI through the
            # inner daemon, which must still answer, and one stopped by a
            # command does not come up with the daemon at the next run.
            in_env("docker", "stop", RS_CONTAINER, check=False)
            docker("stop", "-t", str(ENV_STOP_S), ENV_NAME, check=False)
        lock.close()


def cmd_down() -> int:
    lock = take_lock()
    try:
        if refuse_foreign("container", ENV_NAME):
            docker("rm", "-f", ENV_NAME)
            print(f"removed container {ENV_NAME}")
        for vol in (DOCKER_VOLUME, HOME_VOLUME):
            if refuse_foreign("volume", vol):
                docker("volume", "rm", vol)
                print(f"removed volume {vol}")
        return 0
    finally:
        lock.close()


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Run the project lifecycle tests in a throwaway Docker-in-Docker "
                    "environment, or remove it (down).")
    ap.add_argument("verb", nargs="?", choices=("run", "down"), default="run",
                    help="run (default): build, start RS and run the tests inside; "
                         "down: remove the environment's container and volumes")
    ap.add_argument("--editor", action="store_true",
                    help="create the test projects with the editor (default: without it)")
    ap.add_argument("--only", choices=tuple(ONLY_TARGETS), metavar="PART",
                    help="run one part of the tests, a project type's or the tab "
                         "session's: " + ", ".join(ONLY_TARGETS))
    args = ap.parse_args()
    try:
        return cmd_down() if args.verb == "down" else cmd_run(args.editor, args.only)
    except EnvError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
