"""Project lifecycle: create, stop, start, update and update with rebuild.

Three project types, each with its default agent (Claude Code): `sandbox` (a
plain container), `sandbox-dind` (a container with its own Docker) and `lab`
(one agent with its research record). Each type is one test class; its tests
run in the order written and share one project, created under a name unique to
the run and destroyed at the end with `research project destroy`, also when a
test failed. The projects are created without the editor, unless the run was
started with `run.py --editor`.

The verbs are driven through the CLI as an operator does (`python3 research.py
project ...`); the web interface's broker calls the same core functions. What
each test checks is read from the project's own container (`docker container
inspect`, `docker exec`), its workspace folder on the host, and the core's
project list (`rscore.list_projects`, what `research project list` and the web
interface show), never from a command's printed text. Every comparison is
against a value read and checked earlier in the same run:

- after create: a file written in the project's /workspace is read back from the
  workspace folder on the host; the SSH port the project list shows answers
  with an SSH greeting; a placeholder sign-in file is planted where Claude Code
  keeps its sign-in and read back; in the types with their own Docker, a small
  image is loaded into the project's Docker under a tag unique to the run.
- each later step compares the same file, sign-in, SSH port and image with what
  was read after create, so a property lost at one step also shows red at the
  steps after it.

A `sandbox` project's update (a new container, kept beside the old one until it
has passed its start checks) is not tested here: its class stops after start.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

TREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TREE / "cli"))
import rscore  # noqa: E402  (the core's own project list and remnants)

# The file each project gets in its workspace, named so nothing RS writes there
# can be mistaken for it.
WORKSPACE_FILE = "lifecycle-test-file"
# Where Claude Code keeps its sign-in in the project's container (the project's
# user is `research` in every type tested here). RS carries this folder across
# a re-creation through the workspace; the file planted is a placeholder, never
# a real credential.
SIGNIN_FILE = "/home/research/.claude/.credentials.json"
# The image loaded into a project's own Docker: the one the environment's
# daemon already holds (run.py checks it can run it, and RS's SSH relay uses
# it), so no registry is asked. It is tagged inside under a name unique to the
# run, so nothing RS stages into that Docker can be mistaken for it.
INNER_SOURCE_IMAGE = "alpine:3.20"
INNER_PROBE_REPO = "lifecycle-test-probe"
# How long one read of the SSH greeting may take. Measured in the environment:
# the greeting arrived 0.06 s after create returned and 0.01 s after start
# returned. Ten seconds is far above that and still ends a dead port's check
# quickly.
SSH_GREETING_WAIT_S = 10
# The first read of the greeting: the check needs only its "SSH-" prefix, and
# OpenSSH's whole greeting line is about 40 bytes.
SSH_GREETING_BYTES = 64
# Random hex digits: 3 bytes in a project's name (lowercase, valid as an RS
# name, 16 million names per type, so two runs never meet on one), 8 bytes in
# the file contents and tags, which only need to differ from anything else
# there.
NAME_TOKEN_BYTES = 3
TOKEN_BYTES = 8
# Docker's state of a running and of a stopped container.
RUNNING = "running"
STOPPED = "exited"

# The project types: the workflow, the extra create arguments, and whether the
# project has its own Docker. A `sandbox` create without --agent is agent-less
# on the CLI, while the web interface's New Project window has Claude Code on
# for every type; --agent claude gives it that default.
TYPES = {
    "sandbox": {"workflow": "sandbox", "create_args": ["--agent", "claude"]},
    "sandbox-dind": {"workflow": "sandbox-dind", "create_args": []},
    "lab": {"workflow": "lab", "create_args": []},
}
# Added to every type's create: the editor is off unless `run.py --editor` set
# the variable (its EDITOR_ENV). An update keeps the project's own setting.
EDITOR_ARGS = [] if os.environ.get("RS_LIFECYCLE_EDITOR") else ["--disable", "code-server"]


@dataclass
class Project:
    """One project under test and what was read from it after create."""
    type: str
    name: str
    container: str
    done: set = field(default_factory=set)
    workspace: Path | None = None
    file_text: str = ""
    signin_text: str = ""
    ssh_port: int | None = None
    image_tag: str = ""
    inner_tag: str = ""
    inner_image_id: str = ""
    image_before_rebuild: str = ""


# --- commands ----------------------------------------------------------------

def run(argv: list[str], stdin: str = "") -> subprocess.CompletedProcess:
    """A command with its output captured; stdin is given (empty by default),
    so a prompt reads end-of-file instead of waiting."""
    return subprocess.run(argv, input=stdin, capture_output=True, text=True,
                          cwd=TREE)


def research(*args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return run([sys.executable, "research.py", *args], stdin=stdin)


def docker(*args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return run(["docker", *args], stdin=stdin)


def outcome(r: subprocess.CompletedProcess) -> str:
    """The end of a command's output, for a failure's message only."""
    tail = (r.stdout + r.stderr).strip().splitlines()[-20:]
    return f"exit {r.returncode}:\n" + "\n".join(tail)


def ok(r: subprocess.CompletedProcess, what: str) -> str:
    assert r.returncode == 0, f"{what} failed, {outcome(r)}"
    return r.stdout


def in_project(p: Project, script: str, stdin: str = "") -> subprocess.CompletedProcess:
    """A shell script in the project's container, as the project's user."""
    return docker("exec", "-i", "-u", "research", p.container, "sh", "-c", script, stdin=stdin)


# --- reading the project -----------------------------------------------------

def container_state(p: Project) -> str:
    r = docker("container", "inspect", "-f", "{{.State.Status}}", p.container)
    return r.stdout.strip() if r.returncode == 0 else ""


def listed(p: Project):
    """The project's row in the core's project list, None when absent."""
    return {row.project: row for row in rscore.list_projects()}.get(p.name)


def listed_ssh_port(p: Project) -> int | None:
    """The SSH port the project list shows (`localhost:<port>`), None when it
    shows none."""
    row = listed(p)
    if row is None or not row.ssh:
        return None
    host, _, port = row.ssh.rpartition(":")
    assert host and port.isdigit(), f"the project list's SSH address is {row.ssh!r}"
    return int(port)


def ssh_greeting(port: int) -> bytes:
    """The first bytes the SSH port sends; b"" when it sends nothing."""
    try:
        with socket.create_connection(("127.0.0.1", port),
                                      timeout=SSH_GREETING_WAIT_S) as s:
            s.settimeout(SSH_GREETING_WAIT_S)
            return s.recv(SSH_GREETING_BYTES)
    except OSError:
        return b""


def workspace_mount(p: Project) -> Path | None:
    """The host folder mounted at the project's /workspace."""
    r = docker("container", "inspect", "-f", "{{json .Mounts}}", p.container)
    if r.returncode != 0:
        return None
    for m in json.loads(r.stdout or "[]") or []:
        if m.get("Destination") == "/workspace" and m.get("Type") == "bind":
            return Path(m["Source"])
    return None


def host_file(p: Project) -> str | None:
    f = p.workspace / WORKSPACE_FILE
    return f.read_text() if f.is_file() else None


def project_file(p: Project) -> str | None:
    r = in_project(p, f"cat /workspace/{WORKSPACE_FILE}")
    return r.stdout if r.returncode == 0 else None


def signin(p: Project) -> str | None:
    r = in_project(p, f"cat {SIGNIN_FILE}")
    return r.stdout if r.returncode == 0 else None


def inner_image_id(p: Project, ref: str) -> str:
    """The id of an image in the project's own Docker, "" when absent."""
    r = docker("exec", "-u", "research", p.container,
               "docker", "image", "inspect", "-f", "{{.Id}}", ref)
    return r.stdout.strip() if r.returncode == 0 else ""


def env_image_id(ref: str) -> str:
    """The id of an image in the environment's Docker, "" when absent."""
    r = docker("image", "inspect", "-f", "{{.Id}}", ref)
    return r.stdout.strip() if r.returncode == 0 else ""


def container_image_id(p: Project) -> str:
    r = docker("container", "inspect", "-f", "{{.Image}}", p.container)
    return r.stdout.strip() if r.returncode == 0 else ""


# --- the shared checks -------------------------------------------------------

def require(p: Project, step: str) -> None:
    if step not in p.done:
        pytest.fail(f"the {step} step of {p.name} did not complete; see its test")


def assert_running(p: Project) -> None:
    assert container_state(p) == RUNNING, f"{p.container} is {container_state(p)!r}"
    row = listed(p)
    assert row is not None and row.state == RUNNING, \
        f"the project list shows {p.name} as {row and row.state!r}"


def assert_workspace_file(p: Project) -> None:
    """The file written after create, read on the host and in the project."""
    assert host_file(p) == p.file_text, \
        f"{WORKSPACE_FILE} on the host reads {host_file(p)!r}"
    assert project_file(p) == p.file_text, \
        f"/workspace/{WORKSPACE_FILE} in the project reads {project_file(p)!r}"


def assert_signin(p: Project) -> None:
    assert signin(p) == p.signin_text, f"{SIGNIN_FILE} reads {signin(p)!r}"


def assert_ssh_port(p: Project) -> None:
    port = listed_ssh_port(p)
    assert port == p.ssh_port, f"the project list's SSH port is {port}, was {p.ssh_port}"
    assert ssh_greeting(port).startswith(b"SSH-"), f"port {port} sends no SSH greeting"


def assert_inner_image(p: Project) -> None:
    got = inner_image_id(p, p.inner_tag)
    assert got == p.inner_image_id, \
        f"{p.inner_tag} in the project's Docker is {got!r}, was {p.inner_image_id!r}"


def cli_step(p: Project, *args: str) -> None:
    ok(research("project", *args), f"`research project {' '.join(args)}`")


# --- the project of a class --------------------------------------------------

def destroy(name: str) -> None:
    """Destroy a project and check that nothing of it is left."""
    cfg = rscore.load_config()
    if not rscore.project_remnants(name, cfg):
        return      # create made nothing
    r = research("project", "destroy", name, stdin="yes\n")
    left = rscore.project_remnants(name, cfg)
    assert r.returncode == 0 and not left, \
        f"destroying {name} left {left}, {outcome(r)}"


@pytest.fixture(scope="class")
def project(request):
    kind = request.cls.TYPE
    name = f"lc-{kind}-{secrets.token_hex(NAME_TOKEN_BYTES)}"
    p = Project(type=kind, name=name, container=rscore.container_name_for(name))
    yield p
    destroy(name)


# --- the tests ---------------------------------------------------------------

class Lifecycle:
    """create, stop and start, for every type."""
    TYPE = ""

    def plant_inner_image(self, p: Project) -> None:
        """A project with its own Docker gets an image there (see below)."""

    def test_create(self, project):
        p = project
        spec = TYPES[p.type]
        cli_step(p, "create", p.name, "--workflow", spec["workflow"], *spec["create_args"],
                 *EDITOR_ARGS)
        assert_running(p)
        p.image_tag = docker("container", "inspect", "-f", "{{.Config.Image}}",
                             p.container).stdout.strip()
        assert p.image_tag, f"{p.container} names no image"

        p.workspace = workspace_mount(p)
        assert p.workspace is not None and p.workspace.is_dir(), \
            f"{p.container} has no workspace folder mounted ({p.workspace})"
        p.file_text = f"lifecycle {secrets.token_hex(TOKEN_BYTES)}\n"
        ok(in_project(p, f"cat > /workspace/{WORKSPACE_FILE}", stdin=p.file_text),
           "writing the workspace file in the project")
        assert_workspace_file(p)

        p.ssh_port = listed_ssh_port(p)
        assert p.ssh_port, f"the project list shows no SSH port for {p.name}"
        assert ssh_greeting(p.ssh_port).startswith(b"SSH-"), \
            f"port {p.ssh_port} sends no SSH greeting"

        p.signin_text = json.dumps({"lifecycleTestPlaceholder": secrets.token_hex(TOKEN_BYTES)})
        ok(in_project(p, f"cat > {SIGNIN_FILE}", stdin=p.signin_text),
           "planting the placeholder sign-in file")
        assert_signin(p)

        self.plant_inner_image(p)
        p.done.add("create")

    def test_stop(self, project):
        p = project
        require(p, "create")
        assert container_state(p) == RUNNING
        cli_step(p, "stop", p.name)
        assert container_state(p) == STOPPED, f"{p.container} is {container_state(p)!r}"
        row = listed(p)
        assert row is not None and row.state == STOPPED, \
            f"the project list shows {p.name} as {row and row.state!r}"
        p.done.add("stop")

    def test_stop_keeps_workspace_file(self, project):
        p = project
        require(p, "stop")
        assert host_file(p) == p.file_text, \
            f"{WORKSPACE_FILE} on the host reads {host_file(p)!r}"

    def test_start(self, project):
        p = project
        require(p, "stop")
        assert container_state(p) == STOPPED
        cli_step(p, "start", p.name)
        assert_running(p)
        p.done.add("start")

    def test_start_keeps_workspace_file(self, project):
        require(project, "start")
        assert_workspace_file(project)

    def test_start_keeps_signin(self, project):
        require(project, "start")
        assert_signin(project)

    def test_start_keeps_ssh_port(self, project):
        require(project, "start")
        assert_ssh_port(project)


class LifecycleWithDocker(Lifecycle):
    """A type with its own Docker: the image loaded there survives start, and
    the type has update and update with rebuild."""

    def plant_inner_image(self, p: Project) -> None:
        source_id = env_image_id(INNER_SOURCE_IMAGE)
        assert source_id, f"the environment's Docker has no {INNER_SOURCE_IMAGE}"
        save = subprocess.Popen(["docker", "save", INNER_SOURCE_IMAGE],
                                stdout=subprocess.PIPE)
        load = subprocess.run(["docker", "exec", "-i", "-u", "research", p.container,
                               "docker", "load"],
                              stdin=save.stdout, capture_output=True, text=True)
        save.stdout.close()
        assert save.wait() == 0 and load.returncode == 0, \
            f"loading {INNER_SOURCE_IMAGE} into the project's Docker failed, {outcome(load)}"
        p.inner_tag = f"{INNER_PROBE_REPO}:{secrets.token_hex(TOKEN_BYTES)}"
        ok(docker("exec", "-u", "research", p.container,
                  "docker", "tag", INNER_SOURCE_IMAGE, p.inner_tag),
           "tagging the image in the project's Docker")
        p.inner_image_id = inner_image_id(p, p.inner_tag)
        assert p.inner_image_id == source_id, \
            f"{p.inner_tag} in the project's Docker is {p.inner_image_id!r}, " \
            f"loaded {source_id!r}"

    def test_start_keeps_inner_image(self, project):
        require(project, "start")
        assert_inner_image(project)

    def test_update(self, project):
        p = project
        require(p, "start")
        assert_running(p)
        cli_step(p, "update", p.name)
        assert_running(p)
        p.done.add("update")

    def test_update_keeps_workspace_file(self, project):
        require(project, "update")
        assert_workspace_file(project)

    def test_update_keeps_signin(self, project):
        require(project, "update")
        assert_signin(project)

    def test_update_keeps_ssh_port(self, project):
        require(project, "update")
        assert_ssh_port(project)

    def test_update_keeps_inner_image(self, project):
        require(project, "update")
        assert_inner_image(project)

    def test_update_rebuild(self, project):
        p = project
        require(p, "update")
        assert_running(p)
        p.image_before_rebuild = container_image_id(p)
        assert p.image_before_rebuild, f"{p.container} runs no image id"
        cli_step(p, "update", p.name, "--rebuild")
        assert_running(p)
        p.done.add("update --rebuild")

    def test_update_rebuild_runs_newest_image(self, project):
        p = project
        require(p, "update --rebuild")
        newest = env_image_id(p.image_tag)
        # Compared with the tag as it stands after the rebuild. Whether a
        # rebuild of an unchanged tree gives the tag a new id depends on the
        # daemon's image store (here it did, every time); either way the
        # container must run the id the tag names now.
        assert newest, f"{p.image_tag} names no image after the rebuild"
        assert container_image_id(p) == newest, \
            f"{p.container} runs {container_image_id(p)!r}, {p.image_tag} is {newest!r}"

    def test_update_rebuild_keeps_workspace_file(self, project):
        require(project, "update --rebuild")
        assert_workspace_file(project)

    def test_update_rebuild_keeps_signin(self, project):
        require(project, "update --rebuild")
        assert_signin(project)

    def test_update_rebuild_keeps_ssh_port(self, project):
        require(project, "update --rebuild")
        assert_ssh_port(project)

    def test_update_rebuild_keeps_inner_image(self, project):
        require(project, "update --rebuild")
        assert_inner_image(project)


class TestSandbox(Lifecycle):
    TYPE = "sandbox"


class TestSandboxDind(LifecycleWithDocker):
    TYPE = "sandbox-dind"


class TestLab(LifecycleWithDocker):
    TYPE = "lab"
