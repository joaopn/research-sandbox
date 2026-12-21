"""The lifecycle tests run only inside the throwaway environment run.py stands up.

They create, stop, start and update real projects with the Docker daemon they
find, so before any test is collected this checks that the daemon carries the
environment's label (`docker info`), which only the environment's own inner
daemon has. Anywhere else pytest stops with a message saying how to run them.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest


def _environment():
    """run.py, loaded by path: it owns the label's name."""
    spec = importlib.util.spec_from_file_location(
        "lifecycle_environment", Path(__file__).with_name("run.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _daemon_labels() -> list[str] | None:
    """The labels of the Docker daemon this process would talk to; None when
    there is no docker command or no daemon answering."""
    try:
        r = subprocess.run(["docker", "info", "--format", "{{json .Labels}}"],
                           capture_output=True, text=True)
    except FileNotFoundError:
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout) or []
    except ValueError:
        return None


def pytest_configure(config):
    label = _environment().DAEMON_LABEL
    if label not in (_daemon_labels() or []):
        pytest.exit(
            "the lifecycle tests create, stop, start and update real projects, so "
            "they run only inside their own throwaway Docker daemon, and the Docker "
            f"daemon here does not carry its label ({label}). Run them with: "
            "python3 tests/lifecycle/run.py",
            returncode=pytest.ExitCode.USAGE_ERROR)
