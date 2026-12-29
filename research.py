#!/usr/bin/env python3
"""research — the command on the machine.

RS's control code (cli/) runs in a container, rs-broker, which compose.yaml
describes. This file starts and stops that container, does the three things that
need the machine itself (its settings file .env, building the image set,
Tailscale's certificate), and passes every other command on to the container.

Python's standard library only; it imports nothing of RS.
"""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import NoReturn

ROOT = Path(__file__).resolve().parent
CONTROL_CODE = [sys.executable, str(ROOT / "cli" / "main.py")]
CONTAINER = "rs-broker"
IMAGE = "rs-broker:latest"
# LOCKSTEP with compose.yaml's `name:`. Passed too: a COMPOSE_PROJECT_NAME in the
# environment would win over the file's.
COMPOSE_PROJECT = "rs-control"
# What a command reads from the shell it is typed in, and not from its arguments
# (cli/main.py): passed on by name, so a secret is never on a command line.
PASSED_ON = ("RS_GITHUB_PAT", "RS_GITHUB_SSH_KEY_FILE")
# How often a start is looked at. Each look costs three short docker calls; a
# start takes from seconds to many minutes, so its output is at most this late.
POLL_S = 1


def die(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr)


def output(argv: list[str], **kw) -> str:
    """The command's output; its own error ends this one."""
    r = subprocess.run(argv, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        die((r.stderr or r.stdout).strip() or f"{argv[0]} ended with {r.returncode}")
    return r.stdout


# --- the container ------------------------------------------------------------


def container() -> "tuple[str, str, str] | None":
    """(status, when it was started, what it was made from), or None when there
    is no such container."""
    r = subprocess.run(
        ["docker", "container", "inspect", CONTAINER, "-f",
         '{{.State.Status}}|{{.State.StartedAt}}|'
         '{{index .Config.Labels "research.broker.entry"}}'],
        capture_output=True, text=True)
    if r.returncode != 0:
        if "no such container" in r.stderr.lower():
            return None
        die(r.stderr.strip())
    status, started, entry = r.stdout.rstrip("\n").split("|")
    return status, started, entry


def running() -> bool:
    found = container()
    return found is not None and found[0] == "running"


def research(*args: str) -> list[str]:
    """The command that runs `research <args>` in the container."""
    terminal = ["-t"] if sys.stdin.isatty() and sys.stdout.isatty() else []
    passed = [word for name in PASSED_ON if name in os.environ for word in ("-e", name)]
    return ["docker", "exec", "-i", *terminal, *passed, CONTAINER, "research", *args]


def hidden(*args: str, **kw) -> subprocess.CompletedProcess:
    """`research broker <args>`, a command only this file uses. Its output is read
    and its standard input is empty, unless `kw` says otherwise."""
    return subprocess.run(["docker", "exec", "-i", CONTAINER, "research", "broker", *args],
                          text=True, **{"input": "", "stdout": subprocess.PIPE, **kw})


def answers() -> bool:
    """Does RS's control code run in the container? One whose entry script refuses
    its settings is `running` too, for a moment, at each of Docker's restarts."""
    return running() and hidden("__start-state",
                                stderr=subprocess.DEVNULL).returncode == 0


def compose(*args: str) -> list[str]:
    files = [ROOT / "compose.yaml", ROOT / "compose.override.yaml"]
    return ["docker", "compose", "-p", COMPOSE_PROJECT, "--project-directory", str(ROOT),
            *(word for f in files if f.exists() for word in ("-f", str(f))), *args]


def compose_env(entry: str = "") -> dict[str, str]:
    return {**os.environ, "RS_UID": str(os.getuid()), "RS_GID": str(os.getgid()),
            "RS_BROKER_ENTRY": entry}


def image_content() -> str:
    """What identifies the image by its layers and configuration, "" when there is
    none. Not its id: a build that changed nothing can give a new one."""
    r = subprocess.run(["docker", "image", "inspect", IMAGE, "-f",
                        "{{json .RootFS.Layers}}{{json .Config}}"],
                       capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def entry_now() -> str:
    """What the container would be made from now: the compose entry with every
    setting filled in, and the image. Not `compose config --hash`, which leaves
    out what env_file brings."""
    entry = output(compose("config"), env=compose_env())
    return hashlib.sha256((entry + image_content()).encode()).hexdigest()


def build_image() -> None:
    if subprocess.run([*CONTROL_CODE, "images", "build", CONTAINER]).returncode != 0:
        sys.exit(1)


def check_settings() -> None:
    """Make a missing .env, and require RS_DATA, read as compose reads it."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        env_file.write_text((ROOT / ".env.example").read_text())
        print("created .env (copied from .env.example)", flush=True)
    settings = output(["docker", "compose", "--project-directory", str(ROOT), "-f", "-",
                       "config", "--environment"], input="services: {}\n", cwd=ROOT)
    data = next((line.partition("=")[2] for line in settings.splitlines()
                 if line.startswith("RS_DATA=")), "")
    if not data:
        die("RS_DATA is not set. It names the folder RS keeps its data in, and it "
            "has no default: set it in .env to an absolute path, for example "
            "RS_DATA=${HOME}/.research-sandbox")
    if not os.path.isabs(data):
        die(f"RS_DATA must be an absolute path (got {data!r}); set it in .env")


# --- start and stop -----------------------------------------------------------


def refuse_while_jobs_run() -> None:
    """A restart of the container ends every job that runs in it."""
    r = hidden("__jobs")
    if r.returncode != 0:
        sys.exit(1)
    if r.stdout.strip():
        die("RS has to restart for this, and these are still running:\n"
            + "".join(f"  {job}\n" for job in r.stdout.splitlines())
            + "Try again when they have finished.")


def follow_start() -> int:
    """Show the output of the start the container runs by itself until it has
    ended; 0 when it went well."""
    first = container()
    started = first[1] if first else ""
    shown = ""
    while True:
        r = hidden("__start-state", stderr=subprocess.DEVNULL)
        state = r.stdout.strip() if r.returncode == 0 else ""
        # Read after the state: an ended start has written all of it.
        log = subprocess.run(["docker", "logs", "--since", started, CONTAINER],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
        text = log.decode(errors="replace")
        found = container()
        if found is None or found[0] != "running" or found[1] != started:
            lines = [line for line in text.splitlines() if line.strip()]
            errors = [line for line in lines if line.startswith("error: ")]
            last = (errors or lines or ["error: RS's container has ended"])[-1]
            if last not in shown:
                print(last, file=sys.stderr)
            return 1
        sys.stdout.write(text[len(shown):])
        sys.stdout.flush()
        shown = text
        if state in ("ok", "failed"):
            return 0 if state == "ok" else 1
        time.sleep(POLL_S)


def start(rebuild: bool) -> int:
    if 0 in (os.getuid(), os.getgid()):
        die("research-sandbox is not run as root: the user inside every project gets "
            "the user and group ids RS runs under. Run it as an ordinary user who may "
            "use Docker, without sudo; see docs/user-guide/prerequisites.md.")
    if not shutil.which("docker"):
        die("docker not found on PATH. Install Docker Engine first.")
    if subprocess.run(["docker", "info"], capture_output=True).returncode != 0:
        die("docker daemon is not reachable. Start it and try again.")
    check_settings()
    # Before the build too: a refused start leaves the image as it was.
    if rebuild and answers():
        refuse_while_jobs_run()
    if rebuild or not image_content():
        build_image()
    entry = entry_now()
    found, up = container(), answers()
    again = ["start", *(["--rebuild"] if rebuild else [])]
    if up and found[2] == entry:
        code = subprocess.run(research(*again)).returncode
    else:
        if up:
            refuse_while_jobs_run()
        elif found:                     # Docker may be restarting it without end
            output(["docker", "stop", CONTAINER])
        code = subprocess.run(compose("up", "-d", "--no-build"),
                              env=compose_env(entry)).returncode
        if code == 0:
            code = follow_start()
        if code == 0 and rebuild:       # its own start kept the images there were
            code = subprocess.run(research(*again)).returncode
    return code or renew_certificate()


def stop() -> int:
    if answers():
        code = subprocess.run(research("stop")).returncode
    else:
        # The control code that stops the rest, in a container for this one command.
        check_settings()
        if not image_content():
            build_image()
        code = subprocess.run(compose("--progress", "quiet", "run", "--rm", "-T", "broker",
                                      "research", "stop"), env=compose_env(),
                              stdin=subprocess.DEVNULL).returncode
    if container() is not None:
        output(["docker", "stop", CONTAINER])
    return code


# --- the Tailscale certificate --------------------------------------------------
# Tailscale runs on the machine; the certificate is staged by the container.


def tailscale(*args: str) -> str:
    """What `tailscale <args>` printed, "" when it failed."""
    r = subprocess.run(["tailscale", *args], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def fetch_certificate(name: str) -> tuple[dict, str]:
    """`tailscale cert` for `name`: ({cert, key}, "") or ({}, its error)."""
    with tempfile.TemporaryDirectory() as folder:
        cert, key = Path(folder) / "cert.pem", Path(folder) / "key.pem"
        r = subprocess.run(["tailscale", "cert", "--cert-file", str(cert),
                            "--key-file", str(key), name], capture_output=True, text=True)
        if r.returncode != 0:
            return {}, (r.stderr or r.stdout).strip() or f"exit {r.returncode}"
        return {"cert": cert.read_text(), "key": key.read_text()}, ""


def stage_certificate(name: str, certificate: dict, *flags: str) -> int:
    return hidden("__stage-certificate", *flags, stdout=None,
                  input=json.dumps({"name": name, **certificate})).returncode


def renew_certificate() -> int:
    """Ask Tailscale again for the certificate that is staged, if one is. It hands
    out the same one until a new one is due."""
    name = hidden("__staged-certificate").stdout.strip()
    if not name:
        return 0
    if shutil.which("tailscale") is None:
        warn(f"the web UI's certificate for {name} was not renewed: tailscale is not on PATH")
        return 0
    certificate, error = fetch_certificate(name)
    if error:
        warn(f"could not renew the webui's Tailscale certificate for {name}: {error}")
        return 0
    return stage_certificate(name, certificate, "--renewal")


def cert_tailscale() -> int:
    require_running()
    if shutil.which("tailscale") is None:
        die("tailscale CLI not on PATH. Install Tailscale first: "
            "https://tailscale.com/download")
    try:
        name = json.loads(tailscale("status", "--json"))["Self"]["DNSName"].rstrip(".")
    except (ValueError, KeyError, TypeError, AttributeError):
        name = ""
    if not name:
        die("could not detect tailnet FQDN. Verify with `tailscale status` "
            "that the daemon is running and the host is registered.")
    print(f"requesting Tailscale cert for {name}...", flush=True)
    certificate, error = fetch_certificate(name)
    if error:
        low = error.lower()
        if "https" in low and ("not enabled" in low or "not configured" in low):
            die("HTTPS is not enabled for your tailnet. Toggle it on at "
                "https://login.tailscale.com/admin/dns then re-run.\n"
                f"  tailscale: {error}")
        if "operator" in low or "permission" in low or "denied" in low:
            die("`tailscale cert` requires sudo unless you're the "
                "configured tailscaled operator. One-time fix:\n"
                "  sudo tailscale up --operator=$USER\n"
                f"(raw error: {error})")
        die(f"tailscale cert failed: {error}")
    for line in tailscale("ip", "-4").splitlines():
        try:
            certificate["address"] = str(ipaddress.IPv4Address(line.strip()))
            break
        except ValueError:
            continue
    # Set up for this name before: a renewal, which leaves the web UI running. The
    # question's warnings only ask for the command that is running.
    staged = hidden("__staged-certificate", stderr=subprocess.DEVNULL).stdout.strip()
    return stage_certificate(name, certificate, *(["--renewal"] if staged == name else []))


# --- the command line -----------------------------------------------------------


def require_running() -> None:
    if not running():
        die("RS is not running; start it with `python3 research.py start`")


def main() -> int:
    args = sys.argv[1:]
    options = args[:args.index("--")] if "--" in args else args
    if (not args or {"-h", "--help"} & set(options)
            or args[:2] in (["images", "list"], ["images", "build"])):
        os.execv(sys.executable, [*CONTROL_CODE, *args])
    if args[0] in ("start", "stop"):
        parser = argparse.ArgumentParser(prog=f"research {args[0]}")
        if args[0] == "stop":
            parser.parse_args(args[1:])
            return stop()
        parser.add_argument("--rebuild", action="store_true")
        return start(parser.parse_args(args[1:]).rebuild)
    if args == ["webui", "cert-tailscale"]:
        return cert_tailscale()
    require_running()
    os.execvp("docker", research(*args))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
