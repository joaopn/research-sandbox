#!/usr/bin/env python3
"""research — CLI for Research Sandbox.

Stdlib only. Subcommand layout:

    research start                     # start shared infra (router)
    research stop                      # stop shared infra
    research project create <name> [--mount PATHS] [--profile python]
                                   [--dind auto|sysbox|privileged]
                                   [--memory SIZE] [--cpus N]
                                   [--egress open|locked] [--ssh-port N]
    research project attach  <name>
    research project list
    research project status  <name>
    research project stop    <name> | --all
    research project start   <name> | --all
    research project destroy <name>
    research project ssh     <name>

State is stored in ``.env`` beside this script, plus Docker labels on the
supervisor container (``sandbox.project=<name>``). Per-project host
directory ``<PROJECTS_DIR>/<name>/workspace/`` is bind-mounted into the
supervisor's ``/workspace``; named volume ``rs-docker-<name>`` holds the
inner Docker daemon state when ``--dind privileged`` is used (sysbox keeps
it internal to the container).
"""

from __future__ import annotations

import argparse
import base64
import datetime
import errno
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
from pathlib import Path

# Make cli/ helpers importable.
sys.path.insert(0, str(Path(__file__).resolve().parent / "cli"))
import defaults  # noqa: E402  (host-side default-enablement for worker services)
import mcp_registry  # noqa: E402
import role_mcp  # noqa: E402
import extension  # noqa: E402  (per-project box surface)
import workflow  # noqa: E402  (workflow manifest schema + store catalog; read-only here)
import gitea  # noqa: E402  (STAGE_DEV_GITEA: dev-lane host state paths for the CLI shims)
import aldine  # noqa: E402  (the shared Aldine editor: container names for the fleet stop)
import search  # noqa: E402  (the search service: its container name for the fleet stop)
import broker  # noqa: E402  (host-side lifecycle-verb daemon over a unix socket; opt-in)

# --- lifecycle core ---------------------------------------------------------
# rscore holds the validated request objects + the lifecycle verbs (one
# implementation shared by the CLI and the future browser surface). The
# star-import re-binds the relocated substrate helpers so the cmd_* below
# resolve them unchanged.
import rscore  # noqa: E402
from rscore import *  # noqa: E402,F401,F403
import service_backup  # noqa: E402  (one backup and restore of every shared service)



def confirm(prompt: str) -> bool:
    try:
        return input(prompt).strip() == "yes"
    except EOFError:
        return False


def cmd_images_versions(args: argparse.Namespace) -> None:
    """Print the current image version pins from versions.env."""
    pins = load_versions()
    if not pins:
        die(f"no pins found at {VERSIONS_FILE}")
    width = max(len(k) for k in pins)
    for key, value in pins.items():
        print(f"{key.ljust(width)}  {value}")


def cmd_images_outdated(args: argparse.Namespace) -> None:
    """Query each pin's upstream and report current vs latest. Pull-model
    freshness check — no PR noise, run when a bump is being considered."""
    pins = load_versions()
    if not pins:
        die(f"no pins found at {VERSIONS_FILE}")
    width = max(len(k) for k in pins)
    cur_w = max((len(v) for v in pins.values()), default=7)
    print(f"{'PIN'.ljust(width)}  {'CURRENT'.ljust(cur_w)}  "
          f"{'LATEST'.ljust(cur_w)}  STATUS")
    any_update = False
    for key, current in pins.items():
        source = VERSION_SOURCES.get(key)
        if source is None:
            print(f"{key.ljust(width)}  {current.ljust(cur_w)}  "
                  f"{'?'.ljust(cur_w)}  no source configured")
            continue
        if source["kind"] == "manual":
            print(f"{key.ljust(width)}  {current.ljust(cur_w)}  "
                  f"{'manual'.ljust(cur_w)}  check: {source['url']}")
            continue
        try:
            latest = _latest_version(source)
        except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
            print(f"{key.ljust(width)}  {current.ljust(cur_w)}  "
                  f"{'?'.ljust(cur_w)}  unreachable: {e}")
            continue
        if latest == current:
            status = "up to date"
        else:
            status = "UPDATE AVAILABLE"
            any_update = True
            note = source.get("note")
            if note:
                status += f"  ({note})"
        print(f"{key.ljust(width)}  {current.ljust(cur_w)}  "
              f"{latest.ljust(cur_w)}  {status}")
    if any_update:
        print("\nbump a pin in versions.env, then propagate:")
        print("  new projects:      `research start --rebuild`")
        print("  running projects:  `research project update --rebuild <name>` "
              "(recreates the supervisor + re-stages inner images)")


def cmd_start(args: argparse.Namespace) -> None:
    """Bring the shared fleet up: ensure images and the agent/editor dists, start
    the router, re-wire it and the registry to every project network, resume the
    browser UI if a `research stop` took it down, spawn the enabled shared MCPs,
    and re-wire gitea last."""
    _preflight()
    rscore.check_engine_floor()
    _build_images(force=args.rebuild)
    # Ensure the fleet agent dist exists so research projects can deploy claude at
    # create/boot (no bake; STAGE_AGENT_DIST slice 2). PULL-ONLY-IF-ABSENT — never
    # every-start (a re-pull is `agent pull`/`refresh`; a multi-minute build on each
    # `start` is wrong). Needs rs-minimal-base, which _build_images just ensured.
    if not rscore.dist_present(rscore.DEFAULT_AGENT):
        print(f"pulling {rscore.DEFAULT_AGENT} agent dist (first run)...")
        info = rscore.agent_pull(rscore.DEFAULT_AGENT)
        print(f"pulled {info['agent']} {info['version']}")
    # Same model for the editor dist (no bake; STAGE_EDITOR_DIST slice 2) so the
    # create-time editor floor is satisfied in the common path. PULL-ONLY-IF-ABSENT.
    if not rscore.editor_dist_present():
        print("pulling code-server editor dist (first run)...")
        einfo = rscore.editor_pull()
        print(f"pulled code-server {einfo['code_server_version']}")
    print("starting router...")
    # The router is always built from this tree (cached: seconds): its
    # firewall scripts live in its image, and a start that reused an older
    # image would hand the current resolver list to a script that ignores it
    # and silently keep the old rules. Compose recreates the container only
    # when the built image id differs; the re-wiring below handles that.
    compose_up = ["docker", "compose", "-f", str(SCRIPT_DIR / "docker-compose.yml"),
                  "up", "-d", "--build", "router"]
    # First: a shared container attached to a removed network cannot start.
    for c, net in rscore.detach_dead_networks():
        print(f"{c}: detached from {net}, a network that no longer exists")
    run_check(compose_up)
    # Every shared container RS connects to project networks must keep its
    # default route on rs-sandbox (docker would otherwise pick the first
    # project network by name). New containers are born pinned; this heals the
    # ones created before gateway pinning, running or stopped, FIRST — before
    # any step below that could die and skip it.
    for c in rscore.pin_shared_gateways():
        print(f"pinned {c}'s default gateway to {rscore.ROUTER_NETWORK}")
    # If the router was recreated (compose --build, or simply a fresh `up`
    # after `stop`), it lost its `docker network connect` attachments to
    # every per-project network. Re-attach so subsequent `project update`
    # calls find rs-router on rs-net-<project>.
    wire_router_to_projects()
    # Every bridge's rules re-applied with the configured resolvers (the
    # router keeps each bridge's mode in its own records): a SANDBOX_DNS
    # change, or an upgrade whose records predate the resolver-pinned rules,
    # takes effect here. Running projects keep their previous resolvers until
    # recreated, so say so when something moved.
    changed = rscore.reapply_firewall_rules(rscore.load_config().sandbox_dns)
    if changed:
        print(f"re-applied the router's rules: {len(changed)} bridge(s) now allow DNS "
              f"to {','.join(rscore.load_config().sandbox_dns)} only; a running project "
              f"keeps the resolvers it was started with until recreated")
    # Re-attach the image registry to existing projects after a restart that
    # recreated it. LAZY: no-op until a project has stood the registry up (first
    # box delivery — sandbox-dind create or research box_add). STAGE_FEATURE_STAGING C1.
    wire_registry_to_projects()
    # Bring the browser UI back if `research stop` took it down (existence is the
    # operator's signal — `research webui stop` removes the container).
    _resume_webui()
    # Renew a Tailscale certificate the operator staged, restarting a running
    # webui onto it (B58); a self-signed install makes no docker call here.
    rscore.renew_webui_cert_at_start()
    _start_enabled_mcps()
    # The shared MCP gateway: nothing above or below depends on it, so a
    # failure warns and the start carries on.
    rscore.start_mcp_gateway_with_fleet(rebuild=args.rebuild)
    # RS's image for MCP servers run from a package (cached; a failure warns).
    rscore.start_mcp_runner_with_fleet()
    # The MCP servers RS runs (each not stopped by the operator): back up with
    # their route out re-injected and the gateway on their networks. A
    # failure warns and the start carries on. Rebuild all never touches them
    # (third-party images, pinned by digest).
    rscore.resume_mcp_run_servers_with_fleet()
    # Re-attach shared rs-gitea to the projects in the dev-lane attachment record.
    # SELECTIVE (only recorded projects), unlike the registry. No-op until a dev
    # repo has been attached. Runs LAST of the wiring passes: it is the only one
    # that can wait on a readiness probe, and nothing above depends on it, so an
    # unhealthy gitea must not delay work that never needed it.
    wire_gitea_to_projects()
    # The shared Aldine editor, only when the operator turned it on: back onto
    # the installation's pinned images (data kept). Never blocks the fleet: a
    # failure warns.
    rscore.resume_aldine_with_fleet()
    # The Research viewer, whenever the browser UI is there. A failure warns.
    rscore.resume_research_viewer_with_fleet(rebuild=args.rebuild)
    # The search service, only when the operator turned it on: rebuilt from
    # this tree (cached), re-created when its code or pins changed (the staged
    # images are kept), its route re-injected. A failure warns.
    rscore.resume_search_with_fleet()
    # A webui from before the narrowed listen address that _resume_webui could
    # not stop still answers every project: the fleet is otherwise up, but the
    # start must not report success over an open hole (B156). Re-read here
    # rather than trusting the resume's return, so the verdict is the state.
    if (rscore.container_running(WEBUI_CONTAINER)
            and not rscore.webui_container_has_listen_contract()):
        die(f"{WEBUI_CONTAINER} still runs an image built before the webui listened "
            f"on the router network only, so it is reachable from every project, "
            f"and it could not be stopped; run `research webui start`, which "
            f"rebuilds or recreates it")
    # Same verdict for a webui published on every address (or on an address
    # that cannot be read) that _resume_webui could not stop (B162): reachable
    # from every project at its own bridge gateway.
    if rscore.container_running(WEBUI_CONTAINER):
        state = rscore.webui_bind_state()
        if state == "wildcard":
            die(f"{WEBUI_CONTAINER} is published on every address and could not "
                f"be stopped; {rscore.WEBUI_WILDCARD_REFUSAL}")
        if state != "ok":
            die(f"{WEBUI_CONTAINER} is published on an address that could not be "
                f"read and could not be stopped; run `research webui start --bind "
                f"<address>`, which recreates it on one address")
    print("up.")


def cmd_stop(_: argparse.Namespace) -> None:
    """Tear the whole shared fleet down: the browser UI, the shared MCP
    services, gitea, the image registry and the router. Images, volumes and
    projects are left untouched — per-project shutdown is `research project
    stop`, and the broker is a host process with its own `research broker stop`.

    Every service is attempted independently: one that refuses to stop warns and
    the teardown carries on, because the operator asked for the whole fleet down
    and stranding the services behind the first refusal is worse than finishing
    and reporting. Survivors are named at the end and the command exits
    non-zero, so `stopped.` can never again mean "one of five containers".

    Issues no docker call of its own: every step goes through a helper in rscore
    so the whole teardown has a single interception point."""
    # Probe the daemon ONCE up front. container_running() cannot tell "not
    # running" from "cannot reach the daemon", so without this a dead daemon
    # would make every per-service check read as already-stopped and the summary
    # would name only the router while all five were still up — the exact
    # misreport this change exists to remove.
    if not run_quiet(["docker", "info"]):
        die("cannot reach the docker daemon; nothing was stopped")
    failed: list[str] = []
    # Reverse of the start order, front-to-back: the operator's entry point goes
    # dark first, so nothing half-serves a request against a fleet that is
    # already coming apart.
    if not _stop_infra_container(WEBUI_CONTAINER):
        failed.append(WEBUI_CONTAINER)
    if not _stop_infra_container(rscore.RESEARCH_VIEWER_CONTAINER):
        failed.append(rscore.RESEARCH_VIEWER_CONTAINER)
    failed += _stop_shared_mcps()
    failed += _stop_mcp_run_servers()
    if not _stop_infra_container(rscore.MCP_GATEWAY_CONTAINER):
        failed.append(rscore.MCP_GATEWAY_CONTAINER)
    for cname in (aldine.APP_CONTAINER, aldine.COMPILER_CONTAINER,
                  search.SERVICE_CONTAINER, gitea.GITEA_CONTAINER, REGISTRY_PUSH_CONTAINER, REGISTRY_CONTAINER):
        if not _stop_infra_container(cname):
            failed.append(cname)
    # The router leg keeps its return inspected so a compose-level refusal is
    # named like any other survivor rather than vanishing into a zero exit.
    if not _stop_router():
        failed.append(ROUTER_CONTAINER)
    if failed:
        die("still running: " + ", ".join(failed))
    print("stopped.")


def cmd_broker_serve(_: argparse.Namespace) -> None:
    broker.serve()


def cmd_broker_start(_: argparse.Namespace) -> None:
    broker.start()


def cmd_broker_stop(_: argparse.Namespace) -> None:
    broker.stop()


def cmd_broker_status(_: argparse.Namespace) -> None:
    broker.status()


def cmd_broker_passwd(_: argparse.Namespace) -> None:
    broker.passwd()


def cmd_broker_run_build(args: argparse.Namespace) -> None:
    """Hidden: the detached build-lane child. The running broker daemon spawns
    this via _spawn_build_child (one per pull/rebuild); never an operator command."""
    broker.run_build(args.op_id, args.verb, args.args_json)


def cmd_broker_run_review(args: argparse.Namespace) -> None:
    """Hidden: the detached review-lane child (one per PR review, parallel).
    Spawned by the daemon via _spawn_review_child; never an operator command."""
    broker.run_review(args.op_id, args.args_json)


def cmd_broker_run_dev_box(args: argparse.Namespace) -> None:
    """Hidden: the detached dev-lane provision child (one per op, parallel —
    dev box OR dev project, selected by the verb argv). Spawned by the daemon
    via _spawn_dev_box_child; never an operator command. The args JSON
    arrives on STDIN, never argv — it carries the per-repo PAT."""
    broker.run_dev_box(args.op_id, args.verb)


def cmd_broker_run_create_import(args: argparse.Namespace) -> None:
    """Hidden: the detached child of a browser-relayed create or destroy.
    Spawned by the daemon via _spawn_create_import_child, holding the
    lifecycle flock through the inherited `lock_fd`; never an operator
    command. The args JSON arrives on STDIN (a create can carry secrets)."""
    broker.run_create_import(args.op_id, args.lock_fd, args.verb)


def cmd_broker_run_lifecycle(args: argparse.Namespace) -> None:
    """Hidden: the detached lifecycle-lane child (one per project start / stop /
    update; they run one at a time host-wide, a later one waiting its turn).
    Spawned by the daemon via _spawn_lifecycle_child; never an operator command."""
    broker.run_lifecycle(args.op_id, args.verb, args.args_json)


def _build(reqcls, **kw):
    """Build a validated rscore request from CLI args, mapping the
    input-validation channel (ValidationError) to the terminal's die()."""
    try:
        return reqcls.from_kwargs(**kw)
    except rscore.ValidationError as e:
        die(str(e))


def _add_model_flags(p: argparse.ArgumentParser, *, unset_note: str) -> None:
    """Per-container-type agent model/effort flags, shared by `project create` and
    `project update`. The two parsers differ ONLY in what an unset flag means:
    at create it falls back to the type's configured default; at update it means
    LEAVE UNCHANGED. Keep them in one place so a new container type can't reach
    one parser and miss the other."""
    for ctype, what in (("supervisor", "the agent you talk to"),
                        ("worker", "analysis workers"),
                        ("role", "role-MCP services")):
        p.add_argument(f"--{ctype}-model", default="", metavar="MODEL",
                       help=f"agent model for {what} ({unset_note})")
        p.add_argument(f"--{ctype}-effort", default="", metavar="LEVEL",
                       help=f"agent effort level for {what} ({unset_note}; "
                            f"ignored for a model with no effort levels)")


def _call(fn, *args):
    """Invoke an rscore verb, mapping a mid-verb ValidationError to die(). The
    dev verbs are the first to re-raise (e.g. a GiteaError→ValidationError inside
    the verb), which _build (from_kwargs-only) and main() do not net."""
    try:
        return fn(*args)
    except rscore.ValidationError as e:
        die(str(e))


def _print_create_report(res, cfg) -> None:
    """Format rscore.create()'s CreateResult into the terminal report. The
    browser front-end serialises the same dataclass instead."""
    inner_fw = "on" if res.inner_firewall else "off"
    mcps_line = ", ".join(res.mcps) if res.mcps else "(none)"
    role_mcps_line = ", ".join(res.workers) if res.workers else "(none)"
    if res.mounts:
        mount_lines = "\n".join(
            f"             /workspace/mnt/{b}/  ←  {src}"
            for b, src in sorted(res.mounts.items()))
        mount_block = f"  Mounted folders (RO):\n{mount_lines}\n"
    else:
        mount_block = ""

    # Webui block — show URL + import string only when rs-webui is up.
    if container_running(WEBUI_CONTAINER):
        webui_bind = read_env_value("WEBUI_BIND") or "127.0.0.1"
        webui_port = read_env_value("WEBUI_PORT") or "7777"
        import_str = _webui_import_string(res.project, res.ssh_password)
        webui_block = (
            f"  Webui:     https://{webui_bind}:{webui_port}\n"
            f"  Import:    {import_str}\n"
        )
    else:
        webui_block = ""

    is_docker = res.substrate == rscore.Substrate.DOCKER.value
    agents = list(getattr(res, "agents", None) or [])
    agent_cmds = " or ".join(f"`{a}`" for a in agents)
    which_agent = "the agent" if len(agents) == 1 else "one of its agents"
    steps: list[str] = []
    if is_docker and agents:
        steps.append(
            "  1. Open the box: `python research.py project attach "
            f"{res.project}` (a plain shell) or the Editor tab. It runs no\n"
            "     inner docker — a single confined container. Start "
            f"{which_agent} there:\n"
            f"     {agent_cmds}. Sign in with /login before anything "
            "else: the project\n"
            "     starts signed out."
        )
    elif is_docker:
        steps.append(
            "  1. Open the box: `python research.py project attach "
            f"{res.project}` (a plain shell) or the Editor tab. It runs no\n"
            "     inner docker and no agent — a single confined container."
        )
    elif res.project_type == PROJECT_TYPE_SANDBOX_DIND and agents:
        steps.append(
            "  1. Open the project's terminal: `python research.py project "
            f"attach {res.project}`\n"
            f"     (or its tab in the web interface) and start {which_agent} "
            "there:\n"
            f"     {agent_cmds}. Sign in with /login before anything "
            "else:\n"
            "     the project starts signed out. Boxes are optional: "
            "`rs-sandbox create`\n"
            "     spins one."
        )
    elif res.project_type == PROJECT_TYPE_SANDBOX_DIND:
        steps.append(
            "  1. Open the Management shell and spin a box:\n"
            f"     `python research.py project attach {res.project}`, then run\n"
            "     `rs-sandbox create` (auto-named) — see `rs-sandbox` for the "
            "cheatsheet.\n"
            "     Boxes are auth-free; run `claude` + /login inside one if you "
            "want an LLM. Management runs no agent by design."
        )
    else:
        steps.append(
            "  1. Authenticate Claude Code inside the supervisor (once per project):\n"
            f"     `python research.py project attach {res.project}`, then in byobu run\n"
            "     `claude` and complete the device-code flow in a local browser."
        )
    if not is_docker and res.project_type == PROJECT_TYPE_RESEARCH:
        steps.append(
            f"  {len(steps)+1}. Start working on a problem with the supervisor.")
    next_steps = "\n".join(steps)

    # Light-path harness (WORKFLOW_TAXONOMY_S4): show the clone only when a repo
    # was actually cloned. Non-secret — the report never carries the PAT.
    clone_block = (f"  Cloned:    {res.repo} → {res.clone_dir}\n"
                   if getattr(res, "clone_dir", "") else "")
    history_block = (f"  {res.history_line}\n"
                     if getattr(res, "history_line", "") else "")
    # Agent dists (STAGE_MULTI_AGENT): shown when the create deployed some — a
    # docker box's set, or sandbox-dind's selection (exactly what its own
    # ~/.local gets); accurate either way. Research stays empty.
    agent_block = (f"  Agents:    {', '.join(res.agents)} (deployed to ~/.local)\n"
                   if getattr(res, "agents", None) else "")

    print(f"""
Project '{res.project}' is running.

  Container: {res.container}
  Workspace: {res.workspace}
  Workflow:  {res.workflow}
{clone_block}{history_block}{agent_block}  Network:   {res.network} (egress: {res.egress})
  Substrate: {res.substrate}
  DIND mode: {res.dind_mode}
  Inner FW:  {inner_fw}
  MCPs:      {mcps_line}
  Role-MCPs: {role_mcps_line}
{mount_block}  SSH:       research@localhost -p {res.ssh_port}   password: {res.ssh_password}
{webui_block}
Next steps:
{next_steps}
""")


class _AppendAgents(argparse.Action):
    """`--agent claude --agent codex` AND `--agents claude,codex` both accumulate
    into one list (STAGE_MULTI_AGENT). Comma-splits each value and extends.
    from_kwargs is the validation choke point (per-agent enum + dist-present), so
    no argparse `choices` here — known agents are named in the help text."""

    def __call__(self, parser, namespace, values, option_string=None):
        cur = list(getattr(namespace, self.dest) or [])
        cur += [v.strip() for v in str(values).split(",") if v.strip()]
        setattr(namespace, self.dest, cur)


def _read_github_ssh_key() -> str:
    """Read the optional GitHub SSH private key from the path in
    RS_GITHUB_SSH_KEY_FILE. A PATH, not the key itself: an env var holding key
    MATERIAL is readable via /proc/<pid>/environ for the process's lifetime and
    tends to end up in shell history and CI logs, and a CLI flag would leak via
    `ps` — so the key never becomes an argv or env VALUE anywhere in the chain
    (rscore stages it into the container over stdin for the same reason).
    Unset => "" (the feature is optional). Set-but-unreadable dies rather than
    silently creating a project without the auth the operator asked for."""
    path = os.environ.get("RS_GITHUB_SSH_KEY_FILE") or ""
    if not path:
        return ""
    try:
        return Path(path).expanduser().read_text()
    except OSError as e:
        die(f"RS_GITHUB_SSH_KEY_FILE={path!r} could not be read: {e}")


def cmd_project_create(args: argparse.Namespace) -> None:
    cfg = load_config()
    req = _build(
        rscore.CreateRequest,
        name=args.name, workflow=args.workflow,
        egress=args.egress, dind=args.dind,
        # --mount, --enable and --disable are repeatable; join the flags into
        # the comma form so the request sees exactly what one comma-separated
        # flag produces (a list would be taken element-by-element, leaving
        # "/b,/c" or "websearcher,reader" as one token).
        profile=args.profile,
        mount=",".join(args.mount) if args.mount else None,
        memory=args.memory,
        cpus=args.cpus, ssh_port=args.ssh_port,
        inner_firewall=args.inner_firewall,
        enable=",".join(args.enable) if args.enable else None,
        disable=",".join(args.disable) if args.disable else None,
        role_mcp_upstream=args.role_mcp_upstream,
        mcp=args.mcp,
        repo=args.repo, ref=args.ref, setup=args.setup_script,
        fetch=args.fetch,
        history=args.history,
        github_pat=os.environ.get("RS_GITHUB_PAT") or "",   # never a CLI flag
        # Key material never rides a flag or an env VALUE — only a file path
        # (RS_GITHUB_SSH_KEY_FILE). The identity is not secret, so plain flags.
        github_ssh_key=_read_github_ssh_key(),
        git_user_name=args.git_user_name or "",
        git_user_email=args.git_user_email or "",
        # repeatable --agent + --agents a,b feed the list; --no-agents (mutually
        # exclusive with them) sends the EXPLICIT empty set, which from_kwargs
        # keeps distinct from None/unset (unset => the workflow's preset).
        agents=([] if args.no_agents else args.agents),
        dev_repo=args.dev_repo,
        dev_branch=args.dev_branch,
        import_from=args.import_from,
        supervisor_model=args.supervisor_model,
        supervisor_effort=args.supervisor_effort,
        worker_model=args.worker_model, worker_effort=args.worker_effort,
        role_model=args.role_model, role_effort=args.role_effort,
        pi_model=args.pi_model, pi_thinking=args.pi_thinking,
        referee_model=args.referee_model, referee_effort=args.referee_effort,
        analyst_model=args.analyst_model, analyst_effort=args.analyst_effort,
        surveyor_model=args.surveyor_model, surveyor_effort=args.surveyor_effort,
        pi_referee_model=args.pi_referee_model, pi_referee_thinking=args.pi_referee_thinking,
        editor_model=args.editor_model, editor_effort=args.editor_effort,
        pi_editor_model=args.pi_editor_model, pi_editor_thinking=args.pi_editor_thinking,
        pi_analyst_model=args.pi_analyst_model, pi_analyst_thinking=args.pi_analyst_thinking,
        planner_model=args.planner_model, planner_effort=args.planner_effort,
        work_model=args.work_model, work_effort=args.work_effort,
        pi_planner_model=args.pi_planner_model, pi_planner_thinking=args.pi_planner_thinking,
        pi_work_model=args.pi_work_model, pi_work_thinking=args.pi_work_thinking,
        subagents_switch=args.subagents_switch, checks_switch=args.checks_switch,
        planner_switch=args.planner_switch,
        status_bar=args.status_bar,
        block_account_links=args.block_account_links,
        **{f: getattr(args, f) for f in rscore.HARNESS_PROJECT_FIELDS},
    )
    try:
        res = rscore.create(req, cfg)
    except rscore.ValidationError as e:
        # create() re-raises for its PRE-side-effect dev-lane refusals (branch
        # resolution; a retired dev identity). _build nets from_kwargs only and
        # main() nets nothing, so without this arm an ordinary refusal reaches
        # the operator as a traceback — and a harness asserting the refusal text
        # would happily match it.
        die(str(e))
    except rscore.HarnessError as e:
        # Off-broker there is no durable webui sink, so the diagnostic on the
        # operator's own terminal is fine (WORKFLOW_TAXONOMY_S4 rule 4).
        die(f"{e.log_msg}: {e.client_detail}" if e.client_detail else e.log_msg)
    _print_create_report(res, cfg)
    # The import's end-of-operation error, after the project's details.
    if res.import_error:
        die(res.import_error)


def cmd_agent_pull(args: argparse.Namespace) -> None:
    res = rscore.agent_pull(agent=args.agent)
    print(f"pulled {res['agent']} {res['version']} → {res['path']}")


def cmd_agent_show(args: argparse.Namespace) -> None:
    rows = rscore.agent_list()
    if not rows:
        print("no agent dists pulled yet — run `research agent pull`")
        return
    for r in rows:
        # ext_version is absent on a pre-tandem sidecar and None for an agent with
        # no companion extension — both render as a bare row, unchanged.
        ext = r.get("ext_version")
        print(f"  {r.get('agent', '?'):10} {r.get('version', '?'):14} "
              f"pulled {r.get('pulled_at', '?')}"
              + (f"\n  {'':10} extension {ext}" if ext else ""))


def _print_hold_line(prefix: str, held, days, latest: str) -> None:
    """The held-back line of a Refresh under the hold on new releases (the
    build lane's text), when a release is held back."""
    if held:
        print(f"{prefix}{rscore._hold_line(held, days, latest)}")


def cmd_agent_refresh(args: argparse.Namespace) -> None:
    """HITL: check upstream, offer to bump the local pins + re-pull. The bumps
    (CLAUDE_CODE_VERSION and, in tandem, CLAUDE_CODE_EXT_VERSION for the companion
    editor extension) land in the untracked versions.local.env override, not the
    tracked base — so it's a per-instance change, never a committed one — and it
    also moves this instance's next `start --rebuild` version (load_versions
    overlays the override for build-arg threading). Either pin moving is enough to
    offer the bump: the CLI and the extension publish independently. A pin never
    moves to an OLDER upstream (rscore.refresh_target, the policy every Refresh
    surface shares): that pin is "nothing to do"."""
    agent = args.agent
    chk = _call(rscore.agent_refresh_check, agent)
    current, latest = chk["current"], chk["latest"]
    ext_current, ext_latest = chk["ext_current"], chk["ext_latest"]
    days, held, ext_held = chk["min_age_days"], chk["held_back"], chk["ext_held_back"]
    cli_to = rscore.refresh_target(current, latest)
    ext_to = rscore.refresh_target(ext_current, ext_latest) if ext_latest else ext_current
    cli_moved = cli_to != current
    ext_moved = bool(ext_latest) and ext_to != ext_current
    up = "upstream " if days is None else ""
    if not cli_moved and not ext_moved and days is not None:
        # The hold on new releases is on: the same lines the build lane writes.
        print(f"{agent}: {rscore._hold_nothing_line(current, held, days)}")
        _print_hold_line(f"{agent}: ", held, days, cli_to)
        if ext_latest or ext_current:
            print(f"  extension: {rscore._hold_reason(ext_current, ext_held, days)}")
            _print_hold_line("  extension: ", ext_held, days, ext_to)
        if not rscore.dist_present(agent):
            print(f"  (no dist cached yet — run `research agent pull --agent {agent}`)")
        return
    if not cli_moved and not ext_moved:
        if current == latest:
            print(f"{agent}: up to date (effective pin {current} == upstream {latest})")
        else:
            print(f"{agent}: upstream latest {latest} is older than the effective "
                  f"pin {current} — nothing to do")
        if ext_latest:
            if ext_current == ext_latest:
                print(f"  extension: {ext_current} == upstream {ext_latest}")
            else:
                print(f"  extension: upstream latest {ext_latest} is older than the "
                      f"pin {ext_current} — nothing to do")
        if not rscore.dist_present(agent):
            print(f"  (no dist cached yet — run `research agent pull --agent {agent}`)")
        return
    # Either-moved got us here, so ONE of these may not have moved — say so rather
    # than printing `X → upstream X`, which reads as a transition that isn't one
    # (and no longer happens: an unchanged pin is not written to the override).
    if cli_moved:
        print(f"{agent}: effective pin {current or '(unset)'} → {up}{latest}")
    elif current == latest:
        print(f"{agent}: pin {current} already at "
              f"{up.strip() or 'the newest release you can take'} (unchanged)")
    else:
        print(f"{agent}: pin {current} kept (upstream {latest} is older)")
    _print_hold_line(f"{agent}: ", held, days, cli_to)
    if ext_latest:
        if ext_moved:
            print(f"  extension: {ext_current or '(unset)'} → {up}{ext_latest}")
        elif ext_current == ext_latest:
            print(f"  extension: {ext_current} already at "
                  f"{up.strip() or 'the newest release you can take'} (unchanged)")
        else:
            print(f"  extension: pin {ext_current} kept (upstream {ext_latest} is older)")
        _print_hold_line("  extension: ", ext_held, days, ext_to)
    print("  (this also moves this instance's next `start --rebuild` version)")
    if not args.yes:
        try:
            resp = input("bump the pin(s) (writes versions.local.env) + pull it? [y/N] ").strip().lower()
        except EOFError:
            resp = "n"
        if resp not in ("y", "yes"):
            print("aborted; versions.local.env unchanged")
            return
    rscore.agent_apply_refresh(agent, cli_to, ext_to)
    print(f"bumped versions.local.env + pulled {agent} {cli_to}"
          + (f" (extension {ext_to})" if ext_latest else "")
          + " (untracked; no commit needed)")


def cmd_editor_pull(args: argparse.Namespace) -> None:
    res = rscore.editor_pull()
    print(f"pulled editor code-server {res['code_server_version']} → {res['path']}")


def cmd_editor_show(args: argparse.Namespace) -> None:
    s = rscore.editor_show()
    if not s:
        print("no editor dist pulled yet — run `research editor pull`")
        return
    exts = s.get("extensions") or {}
    print(f"  code-server {s.get('code_server_version', '?')} "
          f"({len(exts)} bundled extension(s)) "
          f"pulled {s.get('pulled_at', '?')}")
    for name, ver in sorted(exts.items()):
        print(f"    {name} {ver}")


def cmd_editor_refresh(args: argparse.Namespace) -> None:
    """HITL: check upstream code-server, offer to bump the local pin + re-pull.
    The bump (CODE_SERVER_VERSION) lands in the untracked versions.local.env
    override, not the tracked base — a per-instance change, never a committed one
    — and it also moves this instance's next `start --rebuild` version. An OLDER
    upstream is "nothing to do" (rscore.refresh_target)."""
    chk = _call(rscore.editor_refresh_check)
    current, latest = chk["current"], chk["latest"]
    days, held = chk["min_age_days"], chk["held_back"]
    target = rscore.refresh_target(current, latest)
    if target == current:
        if days is not None:
            print(f"editor: {rscore._hold_nothing_line(current, held, days)}")
        elif current == latest:
            print(f"editor: up to date (effective pin {current} == upstream {latest})")
        else:
            print(f"editor: upstream latest {latest} is older than the effective "
                  f"CODE_SERVER_VERSION {current} — nothing to do")
        _print_hold_line("editor: ", held, days, target)
        if not rscore.editor_dist_present():
            print("  (no dist cached yet — run `research editor pull`)")
        return
    print(f"editor: effective CODE_SERVER_VERSION {current or '(unset)'} → "
          f"{'upstream ' if days is None else ''}{latest}")
    _print_hold_line("editor: ", held, days, target)
    print("  (this also moves this instance's next `start --rebuild` version)")
    if not args.yes:
        try:
            resp = input("bump the pin (writes versions.local.env) + pull it? [y/N] ").strip().lower()
        except EOFError:
            resp = "n"
        if resp not in ("y", "yes"):
            print("aborted; versions.local.env unchanged")
            return
    rscore.editor_apply_refresh(target)
    print(f"bumped versions.local.env + pulled editor code-server {target} "
          "(untracked; no commit needed)")


def cmd_reader_pull(args: argparse.Namespace) -> None:
    res = rscore.reader_pull()
    print(f"pulled reader dist (nbconvert {res['nbconvert_version']}, "
          f"markdown {res['markdown_version']}) → {res['path']}")


def cmd_reader_show(args: argparse.Namespace) -> None:
    s = rscore.reader_show()
    if not s:
        print("no reader dist pulled yet — run `research reader pull`")
        return
    print(f"  nbconvert {s.get('nbconvert_version', '?')}, "
          f"markdown {s.get('markdown_version', '?')} "
          f"(python {s.get('python', '?')}) pulled {s.get('pulled_at', '?')}")


def cmd_reader_refresh(args: argparse.Namespace) -> None:
    """HITL: check upstream nbconvert, offer to bump the local pin + re-pull. The
    bump (NBCONVERT_VERSION) lands in the untracked versions.local.env override,
    never the tracked base. markdown is a bundled pin — bump it by hand-editing
    versions.env, then `research reader pull` (mirrors the editor's extensions).
    An OLDER upstream is "nothing to do" (rscore.refresh_target)."""
    chk = _call(rscore.reader_refresh_check)
    current, latest = chk["current"], chk["latest"]
    days, held = chk["min_age_days"], chk["held_back"]
    target = rscore.refresh_target(current, latest)
    if target == current:
        if days is not None:
            print(f"reader: {rscore._hold_nothing_line(current, held, days)}")
        elif current == latest:
            print(f"reader: up to date (effective nbconvert pin {current} == upstream {latest})")
        else:
            print(f"reader: upstream latest {latest} is older than the effective "
                  f"NBCONVERT_VERSION {current} — nothing to do")
        _print_hold_line("reader: ", held, days, target)
        if not rscore.reader_dist_present():
            print("  (no dist cached yet — run `research reader pull`)")
        return
    print(f"reader: effective NBCONVERT_VERSION {current or '(unset)'} → "
          f"{'upstream ' if days is None else ''}{latest}")
    _print_hold_line("reader: ", held, days, target)
    if not args.yes:
        try:
            resp = input("bump the pin (writes versions.local.env) + pull it? [y/N] ").strip().lower()
        except EOFError:
            resp = "n"
        if resp not in ("y", "yes"):
            print("aborted; versions.local.env unchanged")
            return
    rscore.reader_apply_refresh(target)
    print(f"bumped versions.local.env + pulled reader dist (nbconvert {target}) "
          "(untracked; no commit needed)")


def cmd_node_pull(args: argparse.Namespace) -> None:
    res = rscore.node_pull()
    print(f"seeded node {res['node_version']} → {res['path']}")


def cmd_node_show(args: argparse.Namespace) -> None:
    # No `node refresh` (STAGE_NODE_SEED): node is a seed, not a managed dist. To
    # move the version, hand-edit NODE_VERSION in versions.env, then `research node
    # pull` to re-seed the host cache. Existing boxes keep their node (detach).
    s = rscore.node_show()
    if not s:
        print("no node seed pulled yet — run `research node pull`")
        return
    print(f"  node {s.get('node_version', '?')} "
          f"(npm {s.get('npm_version', '?')}) pulled {s.get('pulled_at', '?')}")


def _app_pin_key(name: str) -> str:
    for key, spec in rscore.APP_PINS.items():
        if spec["name"] == name:
            return key
    die(f"unknown app {name!r} (known: "
        f"{', '.join(s['name'] for s in rscore.APP_PINS.values())})")


def cmd_app_check(args: argparse.Namespace) -> None:
    # Host → Software's OpenKnowledge row, the Refresh preview: npm's latest beside the version in
    # effect; changes nothing.
    key = _app_pin_key(args.app)
    try:
        chk = rscore.app_refresh_check(key)
    except rscore.ValidationError as e:
        die(str(e))
    current, latest = chk["current"], chk["latest"]
    days, held = chk["min_age_days"], chk["held_back"]
    if days is not None:
        print(f"{args.app}: in effect {current or '(unset)'}; "
              + (rscore._hold_nothing_line(current, held, days)
                 if rscore.refresh_target(current, latest) == current
                 else f"with the {days}-day hold Refresh takes {latest}"))
        _print_hold_line(f"{args.app}: ", held, days, latest)
        return
    print(f"{args.app}: in effect {current or '(unset)'}, latest on npm {latest}"
          + ("" if rscore.refresh_target(current, latest) == latest or current == latest
             else " (older than the version in effect: nothing to do)"))


def cmd_app_pull(args: argparse.Namespace) -> None:
    # The row's Pull: build the app's host download at the version
    # in effect (~/.research-sandbox/<name>-dist).
    key = _app_pin_key(args.app)
    try:
        r = rscore.app_pull(key)
    except rscore.ValidationError as e:
        die(str(e))
    print(f"{args.app}: downloaded {r['version']} → {r['path']}")


def cmd_app_refresh(args: argparse.Namespace) -> None:
    # The row's Refresh: move the app pin to npm's latest in the
    # untracked versions.local.env (never down) and rebuild the host download
    # at it. Projects and boxes using it move at their next start (an
    # OpenKnowledge project rebuilds once).
    key = _app_pin_key(args.app)
    try:
        r = rscore.app_refresh(key)
    except rscore.ValidationError as e:
        die(str(e))
    days, held = r["min_age_days"], r["held_back"]
    if r["changed"]:
        print(f"{args.app}: {r['previous'] or '(unset)'} -> {r['version']} "
              "(versions.local.env); projects and boxes using it move at their next start")
        _print_hold_line(f"{args.app}: ", held, days, r["version"])
        print(f"{args.app}: downloaded {r['version']} → {rscore.app_dist_dir(key)}")
    elif days is not None:
        print(f"{args.app}: {rscore._hold_nothing_line(r['version'], held, days)}")
        _print_hold_line(f"{args.app}: ", held, days, r["version"])
    elif r["downgrade"]:
        print(f"{args.app}: npm's latest {r['latest']} is older than the version in "
              f"effect {r['version']}; nothing to do")
    else:
        print(f"{args.app}: already {r['version']}; nothing to do")


def cmd_project_attach(args: argparse.Namespace) -> None:
    container = container_name_for(args.name)
    if not container_running(container):
        die(f"project {args.name!r} is not running (use `research project start` first)")
    # Sandbox-dind projects: attach lands in the Management console (no
    # agent). Print the rs-sandbox cheatsheet first so SSH/attach matches the
    # webui Management tab. Read the flavor off the container label.
    ptype = run(["docker", "inspect", "-f",
                 f"{{{{index .Config.Labels \"{PROJECT_TYPE_LABEL}\"}}}}", container],
                capture_output=True)
    if ptype.returncode == 0 and ptype.stdout.strip() == PROJECT_TYPE_SANDBOX_DIND:
        run(["docker", "exec", container, "rs-sandbox"], capture_output=False)
    # Ensure a session exists (entrypoint creates one, but if byobu was closed…).
    run(["docker", "exec", container, "bash", "-lc",
         "byobu list-sessions 2>/dev/null | grep -q '^main:' || "
         "byobu new-session -d -s main -c /workspace -x 200 -y 50"],
        capture_output=True)
    os.execvp("docker", [
        "docker", "exec", "-it", container,
        "byobu", "attach", "-t", "main",
    ])


def cmd_project_list(_: argparse.Namespace) -> None:
    rows = rscore.list_projects()
    if not rows:
        print("no projects")
        return
    w_name = max(len("PROJECT"), *(len(r.project) for r in rows))
    w_state = max(len("STATE"), *(len(r.state) for r in rows))
    header = f"{'PROJECT':<{w_name}}  {'STATE':<{w_state}}  SSH"
    print(header)
    print("-" * len(header))
    for r in sorted(rows, key=lambda x: x.project):
        print(f"{r.project:<{w_name}}  {r.state:<{w_state}}  {r.ssh or '-'}")


def cmd_project_status(args: argparse.Namespace) -> None:
    req = _build(rscore.StatusRequest, name=args.name)
    s = rscore.status(req)
    print(f"Project:   {s.project}")
    print(f"Container: {s.container}")
    print(f"State:     {s.state}")
    if s.ssh_port:
        print(f"SSH:       localhost:{s.ssh_port}")
    print(f"Workspace: {s.workspace}")
    if s.inner_workers:
        print("\nWorkers (inner docker):")
        for line in s.inner_workers:
            print(f"  {line}")
    if s.registry_count:
        print(f"\nRegistry: {s.registry_count} worker entry(ies) "
              "(see /workspace/.workers/)")


def cmd_project_stop(args: argparse.Namespace) -> None:
    req = _build(rscore.StartStopRequest, name=args.name, all=args.all)
    results = rscore.stop(req)
    if not results:
        print("no projects to act on")
        return
    for r in results:
        if r.outcome == "skip:absent":
            print(f"skip: {r.name} does not exist")
        else:
            print(f"stop: {r.name}")


def cmd_project_start(args: argparse.Namespace) -> None:
    req = _build(rscore.StartStopRequest, name=args.name, all=args.all)
    # _call: start reads the host task cap, and a damaged settings file is a
    # ValidationError — one line, not a traceback.
    for r in _call(rscore.start, req):
        if r.outcome == "skip:absent":
            print(f"skip: {r.name} does not exist")
        elif r.outcome == "skip:already":
            print(f"skip: {r.project} already running")
        else:
            print(f"start: {r.project}")


# The `research settings` verb of each host setting, by its settings-file key.
_SETTINGS_VERBS = {"pids_limit": "pids-limit", "release_min_age_days": "release-min-age"}


def _print_host_settings(s: dict) -> None:
    if s.get("error"):
        # Name the reset of each damaged setting (a damaged file: either reset
        # replaces it).
        _data, file_problem, problems = rscore._read_host_settings()
        keys = list(_SETTINGS_VERBS) if file_problem else [k for k in _SETTINGS_VERBS
                                                           if k in problems]
        die(f"{s['error']}; "
            + " or ".join(f"`research settings {_SETTINGS_VERBS[k]} default`" for k in keys)
            + " replaces it")
    p = s["pids_limit"]
    origin = (f"saved; the default is {p['default']}" if p["saved"]
              else "the default")
    print(f"pids-limit: {p['value']} ({origin}; allowed {p['min']}-{p['max']})")
    a = s["release_min_age_days"]
    print("release-min-age: "
          + (f"{a['value']} days (saved; off by default" if a["saved"]
             else "off (the default")
          + f"; allowed {a['min']}-{a['max']} days)")


def cmd_settings(args: argparse.Namespace) -> None:
    """Show or change the host settings (the webui's Host → Defaults: the task
    limit, the hold on new releases). Projects pick a task limit change up at
    their next start; the hold applies from the next Refresh, Pull or check."""
    if args.settings_action is None:
        _print_host_settings(rscore.host_settings())
        return
    age = args.settings_action == "release-min-age"
    raw = args.value.strip().lower()
    if raw == "default":
        req = _build(rscore.HostSettingsSetRequest,
                     **({"reset_release_min_age": True} if age else {"reset": True}))
    else:
        # Plain ASCII digits only, as the webui field accepts: int() alone
        # would also take "1_000" and non-ASCII digits.
        if not re.fullmatch(r"[0-9]+", raw):
            die(f"{args.settings_action} takes a whole number or 'default', "
                f"not {args.value!r}")
        req = _build(rscore.HostSettingsSetRequest,
                     **({"release_min_age_days": int(raw)} if age
                        else {"pids_limit": int(raw)}))
    _print_host_settings(_call(rscore.host_settings_set, req))
    if age:
        print("Refresh, and the pi, OpenKnowledge and reader downloads' Pull and "
              "Refresh, use it from their next run")
    else:
        print("each project uses it from its next start (running projects keep "
              "their current limit until then)")


# --- the user's own writing styles (`research style ...`) ---------------------

def cmd_style_list(_args: argparse.Namespace) -> None:
    payload = _call(rscore.style_list)
    if payload.get("error"):
        print(f"warning: {payload['error']}", file=sys.stderr)
    for row in payload["styles"]:
        origin = "RS" if row["shipped"] else "yours"
        print(f"  {row['name']}  ({origin})  {row['description']}")


def cmd_style_set(args: argparse.Namespace) -> None:
    """Add or replace one of your own writing styles; its text is read from
    --file (`-` = standard input)."""
    try:
        if args.file == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        die(f"cannot read the style's text from {args.file}: "
            f"{getattr(e, 'strerror', None) or e}")
    req = _build(rscore.StyleSetRequest, name=args.name,
                 description=args.description, text=text)
    _call(rscore.style_set, req)
    print(f"saved writing style {req.name!r}; projects and boxes set to it use it "
          "from their next start")


def cmd_style_remove(args: argparse.Namespace) -> None:
    req = _build(rscore.StyleNameRequest, name=args.name)
    _call(rscore.style_remove, req)
    print(f"removed writing style {req.name!r}")


def cmd_project_destroy(args: argparse.Namespace) -> None:
    cfg = load_config()
    # De-dup (preserve order) so a repeated name doesn't error on the 2nd pass.
    names: list[str] = []
    for nm in args.names:
        if nm not in names:
            names.append(nm)
    # Build + existence-check EVERY project up front: a bad name aborts before
    # anything is destroyed (no half-done batch).
    # A project counts as existing while ANYTHING of it remains (its container,
    # workspace, DIND volume or network) — one whose container is gone is
    # destroyable too.
    reqs = [_build(rscore.DestroyRequest, name=nm) for nm in names]
    remnants = {}
    for req in reqs:
        remnants[req.name] = rscore.project_remnants(req.name, cfg)
        if not remnants[req.name]:
            die(f"project {req.name!r} does not exist")

    print(f"=== Destroy: {', '.join(r.name for r in reqs)} ===\n")
    print("This will permanently delete, for each project:")
    for req in reqs:
        left = remnants[req.name]
        print(f"  {req.name}:")
        if "container" in left:
            print(f"    - supervisor container ({container_name_for(req.name)})")
        else:
            print("    (its container is already gone)")
        # Same condition destroy deletes the project folder under.
        root = project_root_for(req.name, cfg)
        if "workspace" in left or ("container" in left and root.exists()):
            print(f"    - workspace directory on host: {root}")
            print("        (includes .claude/ creds snapshot, plans, all worker outputs)")
        if "volume" in left:
            print(f"    - DIND volume ({docker_volume_name_for(req.name)})")
        if "network" in left:
            print(f"    - per-project network ({project_network_for(req.name)})")
    print()
    # One confirmation for the whole batch.
    if not confirm("Type 'yes' to confirm: "):
        print("aborted.")
        return
    # Fail-fast: if a destroy dies mid-batch, earlier ones are already gone and the
    # rest stay standing for a re-run.
    for req in reqs:
        rscore.destroy(req, cfg)
        print(f"destroyed {req.name}.")


def cmd_project_ssh(args: argparse.Namespace) -> None:
    container = container_name_for(args.name)
    if not container_running(container):
        die(f"project {args.name!r} is not running")
    port = get_ssh_port(container)
    if not port:
        die("could not resolve SSH port (not published?)")
    print(f"Host:     localhost")
    print(f"Port:     {port}")
    print(f"User:     research")
    print(f"Command:  ssh research@localhost -p {port}")


def cmd_project_update(args: argparse.Namespace) -> None:
    agents = None
    if args.agents or args.remove_agents:
        # A missing project reads as "runs claude" below: say what is wrong.
        if not container_exists(container_name_for(args.name)):
            die(f"project {args.name!r} does not exist")
        # From what runs in the project's own container (the server judges a
        # removal against the same set): an older Docker-in-Docker record runs
        # Claude whenever any agent is recorded, so the bare record would read
        # as a removal of Claude.
        current = rscore._project_running_agents(
            workspace_path_for(args.name, load_config()))
        both = set(args.agents or []) & set(args.remove_agents or [])
        if both:
            die(f"an agent cannot be both added and removed: {', '.join(sorted(both))}")
        absent = [a for a in (args.remove_agents or []) if a not in current]
        if absent:
            die(f"{', '.join(absent)} does not run in project {args.name!r} "
                f"(it runs: {', '.join(current) or 'no agent'})")
        agents = list(current) + [a for a in (args.agents or []) if a not in current]
        agents = [a for a in agents if a not in (args.remove_agents or [])]
    req = _build(
        rscore.UpdateRequest,
        name=args.name, rebuild=args.rebuild,
        # Repeatable flags joined into the comma form (as create does).
        enable=",".join(args.enable) if args.enable else None,
        disable=",".join(args.disable) if args.disable else None,
        role_mcp_upstream=args.role_mcp_upstream,
        supervisor_model=args.supervisor_model,
        supervisor_effort=args.supervisor_effort,
        worker_model=args.worker_model, worker_effort=args.worker_effort,
        role_model=args.role_model, role_effort=args.role_effort,
        referee_model=args.referee_model, referee_effort=args.referee_effort,
        analyst_model=args.analyst_model, analyst_effort=args.analyst_effort,
        surveyor_model=args.surveyor_model, surveyor_effort=args.surveyor_effort,
        pi_referee_model=args.pi_referee_model, pi_referee_thinking=args.pi_referee_thinking,
        editor_model=args.editor_model, editor_effort=args.editor_effort,
        pi_editor_model=args.pi_editor_model, pi_editor_thinking=args.pi_editor_thinking,
        pi_analyst_model=args.pi_analyst_model, pi_analyst_thinking=args.pi_analyst_thinking,
        planner_model=args.planner_model, planner_effort=args.planner_effort,
        work_model=args.work_model, work_effort=args.work_effort,
        pi_planner_model=args.pi_planner_model, pi_planner_thinking=args.pi_planner_thinking,
        pi_work_model=args.pi_work_model, pi_work_thinking=args.pi_work_thinking,
        subagents_switch=args.subagents_switch, checks_switch=args.checks_switch,
        planner_switch=args.planner_switch,
        agents=agents,
        pi_model=args.pi_model, pi_thinking=args.pi_thinking,
        reset=args.reset or [],
        status_bar=args.status_bar,
        block_account_links=args.block_account_links,
        egress=args.egress,
        **{f: getattr(args, f) for f in rscore.HARNESS_PROJECT_FIELDS},
    )
    res = _call(rscore.update, req)
    print(f"\nproject {req.name!r} updated.")
    if res.egress:
        print(f"  egress: {res.egress}")
    if res.agents_added:
        print(f"  agents added: {', '.join(res.agents_added)}")
    # A model change can invalidate a stored effort (haiku accepts none); the
    # requested model wins and the effort is dropped — say so, never silently.
    for ctype in res.effort_dropped:
        print(f"  note: {ctype} effort cleared — the chosen model has no effort levels")


def cmd_mcp_add(args: argparse.Namespace) -> None:
    entry = _build_mcp_entry(args)
    known_roles = set(role_mcp.ROLE_IMAGES.keys())
    with mcp_registry.lock():
        try:
            data = mcp_registry.load(expand=False, known_roles=known_roles)
        except mcp_registry.RegistryError as e:
            die(str(e))
        if args.name in data["mcps"]:
            die(f"MCP {args.name!r} already registered; remove first")
        data["mcps"][args.name] = entry
        try:
            mcp_registry.save_atomic(data, known_roles=known_roles)
        except mcp_registry.RegistryError as e:
            die(str(e))
    print(f"added MCP {args.name!r} ({entry['kind']})")
    hint = f"  next: `research mcp enable {args.name}`"
    if entry["kind"] == "shared":
        hint += f" then `research mcp start {args.name}`"
    print(hint)


def cmd_mcp_describe(args: argparse.Namespace) -> None:
    new_desc = "" if args.clear else (args.text or "").strip()
    if not args.clear and not new_desc:
        die("description text is required (or pass --clear to remove)")
    with mcp_registry.lock():
        try:
            data = mcp_registry.load(expand=False)
        except mcp_registry.RegistryError as e:
            die(str(e))
        entry = data["mcps"].get(args.name)
        if entry is None:
            die(f"no MCP named {args.name!r}")
        if new_desc:
            entry["description"] = new_desc
        else:
            entry.pop("description", None)
        try:
            mcp_registry.save_atomic(data)
        except mcp_registry.RegistryError as e:
            die(str(e))
    if new_desc:
        print(f"set description for {args.name!r}")
    else:
        print(f"cleared description for {args.name!r}")


def cmd_mcp_set_roles(args: argparse.Namespace) -> None:
    """Replace the MCP's roles list. Empty CSV (``""``) clears it. Roles
    are validated against role_mcp.ROLE_IMAGES at save time, so a typo
    surfaces here rather than as a silent miss in auto-wire derivation."""
    new_roles = _parse_csv_list(args.csv)
    known_roles = set(role_mcp.ROLE_IMAGES.keys())
    unknown = [r for r in new_roles if r not in known_roles]
    if unknown:
        die(f"unknown role(s) {sorted(unknown)}; known: "
            f"{sorted(known_roles) or '(none)'}")
    with mcp_registry.lock():
        try:
            data = mcp_registry.load(expand=False, known_roles=known_roles)
        except mcp_registry.RegistryError as e:
            die(str(e))
        entry = data["mcps"].get(args.name)
        if entry is None:
            die(f"no MCP named {args.name!r}")
        if new_roles:
            entry["roles"] = new_roles
        else:
            entry.pop("roles", None)
        try:
            mcp_registry.save_atomic(data, known_roles=known_roles)
        except mcp_registry.RegistryError as e:
            die(str(e))
    if new_roles:
        print(f"set roles for {args.name!r}: {','.join(new_roles)}")
    else:
        print(f"cleared roles for {args.name!r}")


def cmd_mcp_list(args: argparse.Namespace) -> None:
    try:
        data = mcp_registry.load(expand=False)
    except mcp_registry.RegistryError as e:
        die(str(e))
    if args.json:
        out: dict = {"version": data["version"], "mcps": {}}
        for name, e in data["mcps"].items():
            row = dict(e)
            if e["kind"] == "shared":
                row["running"] = container_running(mcp_container_name_for(name))
            out["mcps"][name] = row
        print(json.dumps(out, indent=2, sort_keys=True))
        return
    rows: list[tuple[str, ...]] = []
    descs: list[str] = []
    for name, e in sorted(data["mcps"].items()):
        kind = e["kind"]
        enabled = "yes" if e.get("enabled", False) else "no"
        if kind == "external":
            target = f"{e.get('host_address', 'host.docker.internal')}:{e['host_port']}"
            status = "-"
        else:
            cname = mcp_container_name_for(name)
            target = f"{cname}:{e['port']}"
            status = "running" if container_running(cname) else "stopped"
        roles_cell = ",".join(sorted(e.get("roles") or [])) or "-"
        rows.append((name, kind, e["transport"], target, enabled, status, roles_cell))
        descs.append(e.get("description", ""))
    if not rows:
        print("(no MCPs registered)")
        return
    headers = ("NAME", "KIND", "TRANSPORT", "TARGET", "ENABLED", "STATUS", "ROLES")
    cols = list(zip(*([headers] + rows)))
    widths = [max(len(str(v)) for v in col) for col in cols]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    for r, d in zip(rows, descs):
        print(fmt.format(*r))
        if d:
            print(f"    {d}")


def cmd_mcp_remove(args: argparse.Namespace) -> None:
    in_use = projects_using_mcp(args.name)
    if in_use and not args.force:
        die(f"MCP {args.name!r} is currently allowed for projects: "
            f"{', '.join(in_use)}.\n"
            f"  Run `research project mcp deny <proj> {args.name}` for each, "
            f"or pass --force.")
    with mcp_registry.lock():
        try:
            data = mcp_registry.load(expand=False)
        except mcp_registry.RegistryError as e:
            die(str(e))
        if args.name not in data["mcps"]:
            die(f"no MCP named {args.name!r}")
        entry = data["mcps"].pop(args.name)
        try:
            mcp_registry.save_atomic(data)
        except mcp_registry.RegistryError as e:
            die(str(e))
    if entry["kind"] == "shared":
        cname = mcp_container_name_for(args.name)
        if container_exists(cname):
            run(["docker", "rm", "-f", cname], capture_output=True)
    print(f"removed MCP {args.name!r}")


def cmd_mcp_enable(args: argparse.Namespace) -> None:
    entry = _set_enabled(args.name, True)
    msg = f"enabled {args.name!r}"
    if entry["kind"] == "shared":
        msg += (f" (use `research mcp start {args.name}` "
                f"or `research start` to launch)")
    print(msg)


def cmd_mcp_disable(args: argparse.Namespace) -> None:
    cfg = load_config()
    affected = projects_using_mcp(args.name)
    if affected and not args.keep_projects:
        denied: list[str] = []
        for project in affected:
            ok, msg = _deny_mcp_for_project(project, cfg, args.name)
            if ok:
                denied.append(project)
            else:
                print(f"warning: deny {args.name!r} from {project!r}: {msg}",
                      file=sys.stderr)
    else:
        denied = []

    entry = _set_enabled(args.name, False)
    suffix = ""
    if entry["kind"] == "shared":
        cname = mcp_container_name_for(args.name)
        if container_running(cname):
            run_check(["docker", "stop", cname])
            suffix = f"; stopped {cname}"

    if affected:
        if args.keep_projects:
            print(f"disabled {args.name!r}{suffix}; --keep-projects: "
                  f"{len(affected)} project(s) still allow it: "
                  f"{', '.join(affected)}")
        else:
            print(f"disabled {args.name!r}{suffix}; denied from "
                  f"{len(denied)} project(s): {', '.join(denied)}")
    else:
        print(f"disabled {args.name!r}{suffix}")


# --- the MCP gateway's server list (`research mcp server ...`) ---------------

MCP_TEST_SENTENCES = {
    "mcp": "answers as an MCP server",
    "refused": "reachable, but it refuses the credentials",
    "not_mcp": "reachable, but it does not speak MCP at that address",
    "unreachable": "not reachable",
    "unknown": "is not on the list",
    "gateway_down": "could not be asked",
}


def _mcp_cli_headers(args: argparse.Namespace) -> dict:
    """Secret headers from --header NAME=VALUE and --header-stdin NAME (one
    line read from stdin per name, in order — read BEFORE any list lock)."""
    headers: dict = {}
    for item in args.header or []:
        name, sep, value = item.partition("=")
        if not sep:
            die("--header takes NAME=VALUE")
        headers[name] = value
    for name in args.header_stdin or []:
        line = sys.stdin.readline()
        if not line:
            die(f"no value on stdin for the header {name}")
        headers[name] = line.rstrip("\r\n")
    return headers


def _print_mcp_servers(payload: dict) -> None:
    if payload.get("error"):
        print(f"warning: {payload['error']}", file=sys.stderr)
    print(f"gateway: {payload['gateway']}")
    for row in payload["servers"]:
        secrets_note = (f"  [secret headers: {', '.join(row['headers'])}]"
                        if row["headers"] else "")
        print(f"  {row['name']}  {row['url']}{secrets_note}")
        if row["description"]:
            print(f"      {row['description']}")
        if row.get("state") == "leftover":
            print(f"      {row['reason']}")
        elif row.get("kind") == "run":
            run_ = row["run"]
            reason = f" ({row['reason']})" if row.get("reason") else ""
            what = (f"{run_['registry']} {run_['package']}@{run_['version']} "
                    f"(command {' '.join([run_['command']] + run_['args'])})"
                    if run_.get("source") == "package"
                    else f"{run_['image']} as {run_['digest']}")
            print(f"      runs {what}: "
                  f"{row.get('state', 'unknown')}{reason}"
                  + ("  [stopped by the operator]" if run_["stopped"] else ""))
            for s in run_["settings"]:
                print(f"      setting {s['name']}" + (" (secret)" if s["secret"]
                                                      else f" = {s['value']}"))
            for d in run_["destinations"]:
                print(f"      may reach {d}")
    if not payload["servers"]:
        print("  (no servers)")


def cmd_mcp_server_list(args: argparse.Namespace) -> None:
    payload = _call(rscore.mcp_server_list)
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        _print_mcp_servers(payload)


# The flags only a server RS runs takes (its image, its settings, ...).
_MCP_RUN_FLAGS = ("image", "package", "command", "arg", "port", "path", "data",
                  "setting", "secret_stdin", "destination", "no_args", "no_data",
                  "no_destinations", "remove_setting")
MCP_PACKAGE_FORM = ("--package takes npm:NAME@VERSION or pypi:NAME==VERSION, with one "
                    "exact version (as in npm:@scope/server@1.2.3 or "
                    "pypi:mcp-server-fetch==1.2.3)")


def _mcp_cli_package(spec: str) -> tuple[str, str, str]:
    """(registry, name, version) of --package npm:NAME@VERSION |
    pypi:NAME==VERSION. Only the shape is read here; the request checks the
    name and the exact version by each registry's own grammar."""
    registry, sep, rest = spec.partition(":")
    if sep and registry == "npm":
        name, at, version = rest.rpartition("@")      # a scope starts with @ too
        if at and name:
            return registry, name, version
    elif sep and registry == "pypi":
        name, eq, version = rest.partition("==")
        if eq:
            return registry, name, version
    die(MCP_PACKAGE_FORM)


def _mcp_cli_run_flags_given(args: argparse.Namespace) -> list[str]:
    return ["--" + f.replace("_", "-") for f in _MCP_RUN_FLAGS
            if getattr(args, f, None) not in (None, False, [])]


def _mcp_cli_settings(args: argparse.Namespace) -> dict:
    """Settings from --setting NAME=VALUE (not secret) and --secret-stdin NAME
    (secret: one line read from stdin per name, in order, AFTER the
    --header-stdin lines — read BEFORE any list lock). A secret value is never
    taken from the command line."""
    settings: dict = {}
    for item in args.setting or []:
        name, sep, value = item.partition("=")
        if not sep:
            die("--setting takes NAME=VALUE")
        settings[name] = {"secret": False, "value": value}
    for name in args.secret_stdin or []:
        line = sys.stdin.readline()
        if not line:
            die(f"no value on stdin for the secret setting {name}")
        settings[name] = {"secret": True, "value": line.rstrip("\r\n")}
    return settings


def cmd_mcp_server_add(args: argparse.Namespace) -> None:
    if args.package is not None:
        if args.url is not None or args.image is not None:
            die("--package excludes --url and --image: a server RS runs from a package "
                "has its address made from its name")
        if args.port is not None or args.path is not None:
            die("a server RS runs from a package is served on RS's own port and path; "
                "--port and --path do not apply")
        if args.command is None:
            die("--command is required with --package (the program the package installs)")
        registry, package, version = _mcp_cli_package(args.package)
        headers = _mcp_cli_headers(args)
        settings = _mcp_cli_settings(args)
        req = _build(rscore.McpRunAddRequest, name=args.name, registry=registry,
                     package=package, version=version, command=args.command,
                     args=args.arg or [], data=args.data, settings=settings,
                     headers=headers, destinations=args.destination or [],
                     description=args.description)
        out = rscore.mcp_run_add(req)
        print(f"added MCP server {req.name!r}, running {out['package']}")
        return
    if args.command is not None:
        die("--command belongs to a server RS runs from a package (--package)")
    if args.image is None:
        if args.url is None:
            die("give the server's address (--url), the image RS runs it from (--image) "
                "or the package (--package)")
        given = _mcp_cli_run_flags_given(args)
        if given:
            die(f"only a server RS runs (--image) takes {', '.join(given)}")
        req = _build(rscore.McpServerAddRequest, name=args.name, url=args.url,
                     description=args.description, headers=_mcp_cli_headers(args))
        _call(rscore.mcp_server_add, req)
        print(f"added MCP server {req.name!r}")
        return
    if args.url is not None:
        die("--url and --image exclude each other: a server RS runs has its address "
            "made from its name")
    if args.port is None:
        die("--port is required with --image (the port the server serves MCP on)")
    headers = _mcp_cli_headers(args)
    settings = _mcp_cli_settings(args)
    req = _build(rscore.McpRunAddRequest, name=args.name, image=args.image,
                 args=args.arg or [], port=args.port, path=args.path, data=args.data,
                 settings=settings, headers=headers,
                 destinations=args.destination or [], description=args.description)
    out = rscore.mcp_run_add(req)
    print(f"added MCP server {req.name!r}, running {out['digest']}")


def _mcp_cli_is_run(name: str) -> bool:
    state, data, _why = rscore.mcp_servers.read()
    entry = data["servers"].get(name) if state == rscore.mcp_servers.OK else None
    return bool(entry) and rscore.mcp_servers.is_run(entry)


def cmd_mcp_server_edit(args: argparse.Namespace) -> None:
    if not _mcp_cli_is_run(args.name):
        given = _mcp_cli_run_flags_given(args)
        if given:
            die(f"only a server RS runs takes {', '.join(given)}")
        req = _build(rscore.McpServerEditRequest, name=args.name, url=args.url,
                     description=args.description, headers_set=_mcp_cli_headers(args),
                     headers_remove=args.remove_header or [])
        _call(rscore.mcp_server_edit, req)
        print(f"changed MCP server {req.name!r}")
        return
    if args.url is not None:
        die("a server RS runs has its address made from its name; --url does not apply")
    if args.image is not None:
        die("a server RS runs keeps its image; remove it and add it again to run "
            "another (update re-fetches the same one)")
    version = None
    if args.package is not None:
        registry, package, version = _mcp_cli_package(args.package)
        _state, data, _why = rscore.mcp_servers.read()
        run_ = data["servers"][args.name]["run"]
        if not rscore.mcp_run.is_package(run_) or (registry, package) != (
                run_["registry"], run_["package"]):
            die("a server RS runs keeps its package; --package may change only its "
                "version (remove the server and add it again to run another)")
    if args.arg and args.no_args:
        die("--arg and --no-args exclude each other")
    if args.data is not None and args.no_data:
        die("--data and --no-data exclude each other")
    if args.destination and args.no_destinations:
        die("--destination and --no-destinations exclude each other")
    headers = _mcp_cli_headers(args)
    settings = _mcp_cli_settings(args)
    req = _build(rscore.McpRunEditRequest, name=args.name, description=args.description,
                 args=[] if args.no_args else (args.arg or None),
                 port=args.port, path=args.path,
                 data="" if args.no_data else args.data,
                 settings_set=settings, settings_remove=args.remove_setting or [],
                 headers_set=headers, headers_remove=args.remove_header or [],
                 destinations=[] if args.no_destinations else (args.destination or None),
                 version=version, command=args.command)
    out = rscore.mcp_run_edit(req)
    print(f"changed MCP server {req.name!r} ({out['state']})")


def cmd_mcp_server_start(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    rscore.mcp_server_start(req)


def cmd_mcp_server_restart(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    rscore.mcp_server_restart(req)
    print(f"restarted MCP server {req.name!r}")


def cmd_mcp_server_stop(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    _call(rscore.mcp_server_stop, req)
    print(f"stopped MCP server {req.name!r}")


def cmd_mcp_server_update(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    out = rscore.mcp_run_update(req)
    if "package" in out:
        print(f"MCP server {req.name!r}: {out['package']} installed again"
              + (f" on a new runner image ({out['old']} -> {out['new']})"
                 if out["old"] != out["new"] else "") + f" ({out['state']})")
        return
    print(f"MCP server {req.name!r}: {out['old']} -> {out['new']} ({out['state']})"
          if out["old"] != out["new"] else
          f"MCP server {req.name!r}: image unchanged ({out['state']})")


def cmd_mcp_server_logs(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    out = _call(rscore.mcp_server_logs, req)
    if out["state"] == "absent":
        print("(the server has no container)")
        return
    sys.stdout.write(out["log"])


def cmd_mcp_server_remove(args: argparse.Namespace) -> None:
    req = _build(rscore.McpServerNameRequest, name=args.name)
    _call(rscore.mcp_server_remove, req)
    print(f"removed MCP server {req.name!r}")


MCP_APPLIED_SENTENCES = {
    "added": "added; available from the agent's next session",
    "kept": "already there",
    "removed": "removed",
    "conflict": "NOT added: the agent already has a server of that name",
    "failed": "could not be changed",
}
MCP_STATE_SENTENCES = {
    "pending": "saved; applied when it next starts",
    "applying": "saved; still being applied in the container",
    "no agent": "saved; no agent is deployed there",
    "failed": "saved, but it could not be applied in the container",
}


def _print_mcp_applied(consumer: str, applied) -> None:
    if not applied:
        print(f"  {consumer}: not applied yet")
        return
    if applied.get("state") != "applied":
        print(f"  {consumer}: {MCP_STATE_SENTENCES.get(applied.get('state'), 'not applied yet')}")
        return
    for agent, servers in sorted((applied.get("agents") or {}).items()):
        for name, outcome in sorted(servers.items()):
            print(f"  {consumer} / {agent} / {name}: "
                  f"{MCP_APPLIED_SENTENCES.get(outcome, outcome)}")


# The analysis workers' consumer is staged, never applied: what is printed for
# it instead of an apply report.
MCP_WORKERS_SENTENCE = ("spawned workers can be given these; running ones keep "
                        "theirs until spawned again")


def _print_mcp_consumer(consumer: str, applied, label: str) -> None:
    if consumer == rscore.mcp_servers.WORKERS_CONSUMER:
        print(f"  {label}: {MCP_WORKERS_SENTENCE}")
    else:
        _print_mcp_applied(label, applied)


def cmd_mcp_wire(args: argparse.Namespace) -> None:
    servers = [n for n in (args.set or "").split(",") if n.strip()]
    req = _build(rscore.McpWireRequest, project=args.project, box=args.box,
                 servers=[n.strip() for n in servers], workers=bool(args.workers))
    out = _call(rscore.mcp_wire, req)
    print(f"wired {out['consumer']} of {req.project} to: "
          f"{', '.join(req.servers) or '(nothing)'}")
    _print_mcp_consumer(out["consumer"], out["applied"], out["consumer"])


def cmd_mcp_wiring(args: argparse.Namespace) -> None:
    out = _call(rscore.mcp_wiring, args.project)
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return
    if out.get("error"):
        die(out["error"])
    if not out["projects"]:
        print("(nothing is wired)")
    for project, consumers in out["projects"].items():
        print(project)
        for consumer, row in consumers.items():
            print(f"  {consumer}: {', '.join(row['servers']) or '(nothing)'}")
            _print_mcp_consumer(consumer, row["applied"], "  " + consumer)


def cmd_mcp_wiring_reset(_args: argparse.Namespace) -> None:
    _call(rscore.mcp_grants_reset)
    print("the damaged MCP wiring table was replaced by an empty one")


def cmd_mcp_server_reset(_args: argparse.Namespace) -> None:
    _call(rscore.mcp_server_list_reset)
    print("the damaged MCP server list was replaced by an empty one")


def cmd_mcp_server_test(args: argparse.Namespace) -> None:
    if args.name is not None:
        names = [_build(rscore.McpServerNameRequest, name=args.name).name]
    else:
        payload = _call(rscore.mcp_server_list)
        if payload.get("error"):
            die(payload["error"])
        # A leftover row is no server: there is nothing to ask.
        names = [row["name"] for row in payload["servers"] if row.get("state") != "leftover"]
        if not names:
            print("(no servers)")
            return
    failed = False
    for name in names:
        res = rscore.mcp_server_test(rscore.McpServerNameRequest(name=name))
        detail = f" — {res['detail']}" if res["detail"] else ""
        print(f"{name}: {MCP_TEST_SENTENCES[res['outcome']]}{detail}")
        failed = failed or res["outcome"] != "mcp"
    if failed:
        sys.exit(1)


def cmd_aldine_on(_args: argparse.Namespace) -> None:
    rscore.aldine_on()


def cmd_aldine_off(_args: argparse.Namespace) -> None:
    _call(rscore.aldine_off)
    print("Aldine is off (its papers are kept for when it is turned on again)")


def cmd_aldine_status(args: argparse.Namespace) -> None:
    out = rscore.aldine_status()
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return
    print(f"aldine: {'on' if out['on'] else 'off'}")
    print(f"  app: {out['app']}   compiler: {out['compiler']}")
    print(f"  pinned version: {out['version'] or '?'}   running: "
          f"{out['running_version'] or '-'}   current: {'yes' if out['current'] else 'no'}")
    if out["healthy"] is not None:
        print(f"  answering: {'yes' if out['healthy'] else 'no'}")
    print(f"  MCP gateway entry: {out['mcp_entry']}")
    if out["error"]:
        print(f"warning: {out['error']}", file=sys.stderr)


def cmd_search_on(_args: argparse.Namespace) -> None:
    rscore.search_on()


def cmd_search_off(_args: argparse.Namespace) -> None:
    _call(rscore.search_off)
    print("the search service is off (its settings, sign-in and staged images "
          "are kept for when it is turned on again)")


def cmd_search_status(args: argparse.Namespace) -> None:
    out = rscore.search_status()
    if args.json:
        print(json.dumps(out, indent=2, sort_keys=True))
        return
    print(f"search: {'on' if out['on'] else 'off'}")
    print(f"  container: {out['container']}   current: {'yes' if out['current'] else 'no'}"
          f"   SearXNG pin: {out['searxng_version'] or '?'}")
    if out["answering"] is not None:
        print(f"  answering: {'yes' if out['answering'] else 'no'}")
    if out["images"] is not None:
        print(f"  images staged: agent {'yes' if out['images']['agent'] else 'no'}, "
              f"SearXNG {'yes' if out['images']['searxng'] else 'no'}   SearXNG: {out['searxng']}")
    if out["searches"] is not None:
        print("  searches: " + ", ".join(f"{k} {v}" for k, v in out["searches"].items()))
    print(f"  sign-in: {out['credential']}   MCP gateway entry: {out['mcp_entry']}"
          f"   VPN version's entry: {out['vpn_entry']}")
    print("  provider API keys: " + ", ".join(
        f"{p['id']} {'stored' if p['key'] == 'set' else 'none' if p['key'] == 'absent' else p['key']}"
        for p in out.get("providers") or []))
    if out["settings"]:
        sr = out["settings"]["searcher"]
        print(f"  searcher: {sr['name']} ({sr['model']}"
              + (f" {sr['effort']}" if sr["effort"] else "")
              + f", {sr['at_once']} at once)   contact: "
              + (out["settings"]["contact"] or f"(generic: {search.GENERIC_CONTACT})")
              + f"   VPN version: {'on' if out['settings']['vpn'] else 'off'}")
    if out["error"]:
        print(f"warning: {out['error']}", file=sys.stderr)


def cmd_search_token(_args: argparse.Namespace) -> None:
    """Store the service's long-lived token (mint it with `claude setup-token`):
    from stdin (piped) or a hidden prompt — never argv."""
    import getpass
    tok = sys.stdin.readline().strip() if not sys.stdin.isatty() \
        else getpass.getpass("Search service setup-token (input hidden): ").strip()
    req = _build(rscore.SearchTokenRequest, token=tok)
    out = _call(rscore.search_token_set, req)
    print("token stored" + ("" if out.get("delivered") else f" ({out.get('note')})"))


def cmd_search_token_clear(_args: argparse.Namespace) -> None:
    _call(rscore.search_token_clear)
    print("token removed")


def cmd_search_key(args: argparse.Namespace) -> None:
    """Store one provider's API key: from stdin (piped) or a hidden prompt —
    never argv."""
    import getpass
    key = sys.stdin.readline().strip() if not sys.stdin.isatty() \
        else getpass.getpass(f"{search.provider(args.provider)['name']} API key "
                             "(input hidden): ").strip()
    req = _build(rscore.SearchKeyRequest, provider=args.provider, key=key)
    out = _call(rscore.search_key_set, req)
    print(f"key checked with {search.provider(args.provider)['name']} and stored"
          + ("" if out.get("delivered") else f" ({out.get('note')})"))


def cmd_search_key_clear(args: argparse.Namespace) -> None:
    req = _build(rscore.SearchKeyNameRequest, provider=args.provider)
    out = _call(rscore.search_key_clear, req)
    print("removed: " + (", ".join(out["cleared"]) or "no key was stored"))


def cmd_search_settings(args: argparse.Namespace) -> None:
    cur = _call(rscore.search_settings_get)
    if not any(v is not None for v in (args.name, args.model, args.effort,
                                         args.at_once, args.contact)):
        print(json.dumps(cur["settings"], indent=2, sort_keys=True))
        if cur["error"]:
            die(cur["error"])
        return
    base = (cur["settings"] or search.default_settings())
    sr = base["searcher"]
    req = _build(rscore.SearchSettingsRequest,
                 name=sr["name"] if args.name is None else args.name,
                 model=sr["model"] if args.model is None else args.model,
                 effort=sr["effort"] if args.effort is None else args.effort,
                 at_once=sr["at_once"] if args.at_once is None else args.at_once,
                 contact=base["contact"] if args.contact is None else args.contact,
                 recent=base["recent"], sidebar=base["sidebar"], tiers=sr["tiers"],
                 vpn=base["vpn"], exits_per_site=base["exits_per_site"])
    out = _call(rscore.search_settings_set, req)
    print(json.dumps(out["settings"], indent=2, sort_keys=True))


def cmd_search_clear(_args: argparse.Namespace) -> None:
    out = _call(rscore.search_clear)
    print(f"cleared {out['cleared']} ended search(es)")
    for p in out["problems"]:
        print(f"warning: {p}", file=sys.stderr)


def cmd_worker_list(args: argparse.Namespace) -> None:
    """Host catalog of worker *types*: the always-available analysis worker
    (spawned per-task by the supervisor) + the built-in role-MCP service types
    (enable-able per project). The DEFAULT column marks services flagged for
    auto-enable in new projects (`research worker enable <name>`). Per-project
    lifecycle is `research project worker`."""
    default_on = set(defaults.enabled("worker"))
    cat = [{"name": "analysis", "kind": "task", "default": False,
            "detail": "headless analysis worker (spawned per question by the "
                      "supervisor; no per-project enable)"}]
    for name, image in sorted(role_mcp.ROLE_IMAGES.items()):
        cat.append({"name": name, "kind": "service",
                    "default": name in default_on, "detail": image})
    if args.json:
        print(json.dumps(cat, indent=2, sort_keys=True))
        return
    rows = [(c["name"], c["kind"], "✓" if c["default"] else "-", c["detail"])
            for c in cat]
    headers = ("NAME", "KIND", "DEFAULT", "DETAIL")
    cols = list(zip(*([headers] + rows)))
    widths = [max(len(str(v)) for v in col) for col in cols]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    for r in rows:
        print(fmt.format(*r))


def cmd_worker_default_enable(args: argparse.Namespace) -> None:
    """Flag a worker service for auto-enable in NEW projects (mirrors
    `mcp enable`). Validates the name is a known service; the always-on
    analysis worker isn't a service and can't be flagged."""
    if args.name not in role_mcp.ROLE_IMAGES:
        die(f"unknown worker service {args.name!r}. Known services: "
            f"{', '.join(sorted(role_mcp.ROLE_IMAGES))}. (The analysis worker "
            f"is always available and isn't a default-enable target.)")
    defaults.set_enabled("worker", args.name, True)
    print(f"worker {args.name!r}: default-enabled (auto-enabled in new "
          f"projects; override per-project with `project create --disable`)")


def cmd_worker_default_disable(args: argparse.Namespace) -> None:
    defaults.set_enabled("worker", args.name, False)
    print(f"worker {args.name!r}: default-disabled (not auto-enabled in new "
          f"projects)")


def cmd_mcp_start(args: argparse.Namespace) -> None:
    _ensure_router_running()
    if args.name is not None:
        try:
            entry = mcp_registry.entry_for(args.name)
        except mcp_registry.RegistryError as e:
            die(str(e))
        if entry is None:
            die(f"no MCP named {args.name!r}")
        if entry["kind"] != "shared":
            die(f"`start` only applies to shared MCPs (got kind={entry['kind']!r})")
        _spawn_shared_mcp(args.name, entry)
        return
    targets = _shared_mcps(only_enabled=True)
    if not targets:
        try:
            data = mcp_registry.load()
        except mcp_registry.RegistryError as e:
            die(str(e))
        ext = [n for n, e in data["mcps"].items()
               if e.get("enabled", False) and e["kind"] == "external"]
        if ext:
            print(f"(nothing to start: {len(ext)} enabled MCP(s) are "
                  f"external and have no container lifecycle)")
        else:
            print("(no enabled MCPs)")
        return
    for name, entry in targets:
        _spawn_shared_mcp(name, entry)


def cmd_mcp_stop(args: argparse.Namespace) -> None:
    if args.name is not None:
        try:
            entry = mcp_registry.entry_for(args.name, expand=False)
        except mcp_registry.RegistryError as e:
            die(str(e))
        if entry is None:
            die(f"no MCP named {args.name!r}")
        if entry["kind"] != "shared":
            die(f"`stop` only applies to shared MCPs (got kind={entry['kind']!r})")
        targets = [(args.name, entry)]
    else:
        targets = _shared_mcps()
    stopped_any = False
    for name, _entry in targets:
        cname = mcp_container_name_for(name)
        if not container_running(cname):
            continue
        # Shares the fleet teardown's primitive so the two cannot drift, but
        # keeps this verb's own contract: the container_running pre-check above
        # still drives the "(no running shared MCPs)" line, and a failed stop is
        # fatal HERE (the operator named one MCP and it did not stop) where the
        # fleet teardown deliberately warns and carries on.
        if not _stop_infra_container(cname):
            die(f"could not stop {cname}")
        stopped_any = True
    if not stopped_any:
        print("(no running shared MCPs)")


def cmd_mcp_test(args: argparse.Namespace) -> None:
    try:
        data = mcp_registry.load()
    except mcp_registry.RegistryError as e:
        die(str(e))
    if args.name is not None:
        entry = data["mcps"].get(args.name)
        if entry is None:
            die(f"no MCP named {args.name!r}")
        names = [args.name]
    else:
        names = sorted(data["mcps"].keys())
        if not names:
            print("(no MCPs registered)")
            return
    _ensure_router_running()
    failed = False
    for name in names:
        ok, err = _probe_mcp(name, data["mcps"][name])
        if ok:
            print(f"{name}: reachable")
        else:
            print(f"{name}: unreachable" + (f"\n  {err}" if err else ""),
                  file=sys.stderr)
            failed = True
    if failed:
        sys.exit(1)


def cmd_project_mcp_list(args: argparse.Namespace) -> None:
    cfg = load_config()
    project = args.project
    _require_project(project)

    allow_entries = load_project_allowlist(project, cfg)
    try:
        registry = mcp_registry.load(expand=False)
    except mcp_registry.RegistryError as e:
        die(str(e))
    reg_mcps = registry["mcps"]

    if args.json:
        out = []
        for e in allow_entries:
            name = e.get("name", "")
            r = reg_mcps.get(name, {})
            row = dict(e)
            row["enabled"] = bool(r.get("enabled", False))
            row["registered"] = name in reg_mcps
            if r.get("kind") == "shared":
                row["running"] = container_running(mcp_container_name_for(name))
            out.append(row)
        print(json.dumps(out, indent=2, sort_keys=True))
        return

    if not allow_entries:
        print(f"(project {project!r} allows no MCPs)")
        return

    rows: list[tuple[str, ...]] = []
    descs: list[str] = []
    for e in sorted(allow_entries, key=lambda x: x.get("name", "")):
        name = e.get("name", "")
        r = reg_mcps.get(name, {})
        kind = e.get("kind") or r.get("kind") or "?"
        if name not in reg_mcps:
            enabled = "missing"
        else:
            enabled = "yes" if r.get("enabled", False) else "no"
        if kind == "shared":
            running = "yes" if container_running(mcp_container_name_for(name)) else "no"
        else:
            running = "-"
        ok, _err = (False, "") if not container_running(ROUTER_CONTAINER) \
            else _probe_mcp(name, r) if name in reg_mcps else (False, "")
        reachable = "yes" if ok else "no"
        rows.append((name, kind, enabled, running, reachable))
        descs.append(e.get("description", "") or r.get("description", ""))

    headers = ("NAME", "KIND", "ENABLED", "RUNNING", "REACHABLE")
    cols = list(zip(*([headers] + rows)))
    widths = [max(len(str(v)) for v in col) for col in cols]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    for r, d in zip(rows, descs):
        print(fmt.format(*r))
        if d:
            print(f"    {d}")


def cmd_project_mcp_allow(args: argparse.Namespace) -> None:
    cfg = load_config()
    project = args.project
    container_name = _require_project(project)
    if not container_running(ROUTER_CONTAINER):
        die(f"{ROUTER_CONTAINER} is not running. Run `research start` first.")
    succeeded, failed = _batch_apply(project, cfg, args.mcp,
                                     _allow_mcp_for_project, "allowed")
    if succeeded:
        _supervisor_mcp_reload(container_name)
    if failed:
        sys.exit(1)


def cmd_project_mcp_deny(args: argparse.Namespace) -> None:
    cfg = load_config()
    project = args.project
    container_name = _require_project(project)
    succeeded, failed = _batch_apply(project, cfg, args.mcp,
                                     _deny_mcp_for_project, "denied")
    if succeeded:
        _supervisor_mcp_reload(container_name)
    if failed:
        sys.exit(1)


def cmd_project_mcp_sync(args: argparse.Namespace) -> None:
    cfg = load_config()
    project = args.project
    container_name = _require_project(project)
    try:
        registry = mcp_registry.load(expand=False)
    except mcp_registry.RegistryError as e:
        die(str(e))
    reg_mcps = registry["mcps"]
    enabled = {n for n, e in reg_mcps.items() if e.get("enabled", False)}
    allowed = {e.get("name") for e in load_project_allowlist(project, cfg)
               if e.get("name")}

    to_add = sorted(enabled - allowed)
    # Drop entries that are no longer enabled OR no longer in the registry.
    to_remove = sorted(n for n in allowed
                       if n not in enabled or n not in reg_mcps)

    allow_changed = bool(to_add or to_remove)

    if to_add or to_remove:
        added, _ = _batch_apply(project, cfg, to_add,
                                _allow_mcp_for_project, "allowed")
        removed, _ = _batch_apply(project, cfg, to_remove,
                                  _deny_mcp_for_project, "denied")
        if added or removed:
            _supervisor_mcp_reload(container_name)

    # Phase 3 — re-derive auto-wired role-MCP upstreams against the updated
    # allow list and restart any role-MCP whose upstream set actually
    # changed. PI mirror (if enabled) restarts in lockstep. Skip entries
    # marked `upstream_source=explicit` (operator override). Phase runs
    # AFTER phase 1+2 so _derive_auto_upstreams sees the current allow set.
    workspace_path = workspace_path_for(project, cfg)
    role_entries = role_mcp.load_role_mcps(workspace_path)
    role_changes: list[str] = []
    for role, entry in list(role_entries.items()):
        if entry.get("upstream_source") != "auto":
            continue
        old = list(entry.get("upstream_mcps") or [])
        new = _derive_auto_upstreams(role, project, cfg)
        if set(old) == set(new):
            continue
        entry["upstream_mcps"] = new
        role_mcp.save_role_mcps(workspace_path, role_entries)
        _role_mcp_start(container_name, project, cfg, role)
        added_up = sorted(set(new) - set(old))
        removed_up = sorted(set(old) - set(new))
        diff = []
        if added_up:
            diff.append("+" + ",".join(added_up))
        if removed_up:
            diff.append("-" + ",".join(removed_up))
        role_changes.append(f"restarted worker {role!r} ({' '.join(diff)})")

    if not allow_changed and not role_changes:
        print(f"(project {project!r} already in sync with the registry)")
        return
    if role_changes:
        # mcp-proxy already routes by role-mcp name; restart doesn't
        # change the route table, but reload is cheap and re-affirms.
        _supervisor_mcp_reload(container_name)
        for line in role_changes:
            print(line)


def cmd_project_role_mcp_enable(args: argparse.Namespace) -> None:
    """Three-state upstream semantics:
      --upstream <csv>  → explicit list (survives sync)
      --upstream ""     → explicit empty (survives sync; daemon comes up
                          with no DB MCPs)
      --auto            → re-derive from registry × allow intersection,
                          mark as ``upstream_source: auto``
      (no flag)         → first enable: auto-derive; re-enable: preserve
                          existing source + upstreams (idempotent re-run,
                          no silent flips)
    --upstream and --auto are mutually exclusive (argparse-enforced)."""
    cfg = load_config()
    _require_project(args.project)
    raw_upstream = getattr(args, "upstream", None)
    force_auto = bool(getattr(args, "auto", False))
    if raw_upstream is not None:
        upstreams: list[str] | None = _parse_csv_list(raw_upstream)
    else:
        upstreams = None
    memory = getattr(args, "memory", None)
    mcc_raw = getattr(args, "max_concurrent_calls", None)
    max_concurrent_calls = int(mcc_raw) if mcc_raw is not None else None
    _role_mcp_enable(args.project, cfg, args.role, upstreams,
                     force_auto=force_auto,
                     memory=memory,
                     max_concurrent_calls=max_concurrent_calls)


def cmd_project_role_mcp_disable(args: argparse.Namespace) -> None:
    cfg = load_config()
    _require_project(args.project)
    _role_mcp_disable(args.project, cfg, args.role)
    print(f"role-mcp {args.role!r}: disabled")


def cmd_project_worker_stop(args: argparse.Namespace) -> None:
    """Gracefully park a registered worker service: refuse if it has
    in-flight send_job calls (read-only check), else `docker stop` it and
    mark the role-mcps.json entry `stopped`. The entry is preserved — the
    worker stays part of the project and the park survives supervisor
    recreate — distinct from `disable`, which removes + deregisters."""
    cfg = load_config()
    supervisor = _require_project(args.project)
    role = args.role
    role_mcp.validate_role(role)
    workspace_path = workspace_path_for(args.project, cfg)
    entries = role_mcp.load_role_mcps(workspace_path)
    if role not in entries:
        die(f"worker {role!r} is not enabled for project {args.project!r}; "
            f"nothing to stop.")

    if container_running(supervisor) and _role_mcp_inner_running(supervisor, role):
        in_flight = _role_mcp_in_flight(workspace_path, role)
        if in_flight and not args.force:
            named = ", ".join(
                f"{e.get('call_id', '?')}({e.get('caller', '?')})"
                for e in in_flight)
            die(f"worker {role!r} has {len(in_flight)} in-flight call(s): "
                f"{named}.\nWait for them to finish (poll with `research "
                f"project worker status {args.project} {role}`), or re-run "
                f"with --force to stop anyway — the in-flight call(s) will be "
                f"lost and marked failed (daemon_restart_orphan) on next "
                f"start.")
        _role_mcp_park(supervisor, role)

    # Re-load before mutating: nothing should have raced us, but the park is
    # a separate process boundary, so read-modify-write the freshest entry.
    entries = role_mcp.load_role_mcps(workspace_path)
    if role in entries:
        entries[role]["stopped"] = True
        role_mcp.save_role_mcps(workspace_path, entries)
    print(f"worker {role!r}: stopped (parked; entry preserved). Restart with "
          f"`research project worker start {args.project} {role}`.")


def cmd_project_worker_start(args: argparse.Namespace) -> None:
    """Restart a parked worker service: respawn the container against its
    preserved role-mcps.json entry (same upstreams, IP, caps, memory) and
    clear the `stopped` flag. Idempotent on an already-running worker."""
    cfg = load_config()
    supervisor = _require_project(args.project)
    role = args.role
    role_mcp.validate_role(role)
    if not container_running(supervisor):
        die(f"project {args.project!r} is not running; bring it up first "
            f"with `research project start {args.project}`.")
    workspace_path = workspace_path_for(args.project, cfg)
    entries = role_mcp.load_role_mcps(workspace_path)
    if role not in entries:
        die(f"worker {role!r} is not enabled for project {args.project!r}; "
            f"enable it first with `research project worker enable "
            f"{args.project} {role}`.")
    _role_mcp_start(supervisor, args.project, cfg, role)
    entries = role_mcp.load_role_mcps(workspace_path)
    if role in entries:
        entries[role]["stopped"] = False
        role_mcp.save_role_mcps(workspace_path, entries)
    print(f"worker {role!r}: started")


def cmd_project_worker_list(args: argparse.Namespace) -> None:
    """Comprehensive worker listing: the enable-able **services** (role-MCPs,
    with upstreams + state) AND the spawned **analysis instances** (ephemeral
    task containers, any state — running / exited / dead). Reads service config
    from the project's host bind-mount so it renders even with the supervisor
    **down**; enriches with live `docker ps -a` state when it's up. The two
    halves are different kinds under one umbrella (see STAGE_CLI_TAXONOMY)."""
    cfg = load_config()
    supervisor = _require_project(args.project)
    workspace_path = workspace_path_for(args.project, cfg)
    services = role_mcp.load_role_mcps(workspace_path)
    up = container_running(supervisor)
    states = _inner_container_states(supervisor)

    def svc_state(role: str) -> str:
        # A deliberately-parked worker (`project worker stop`) reads as
        # `parked` regardless of supervisor/container state — the flag is the
        # disambiguator between "operator stopped it" and "crashed / absent".
        if services.get(role, {}).get("stopped"):
            return "parked"
        if not up:
            return "unknown"
        return states.get(f"rs-{role}", "absent")

    # Analysis instances: ephemeral, label-tracked (research.worker=1), no
    # registry. Enumerated live from `docker ps -a` (all states) when up.
    instances: list[tuple[str, str]] = []  # (name, state)
    if up:
        r = run(["docker", "exec", supervisor, "docker", "ps", "-a",
                 "--filter", "label=research.worker",
                 "--format", "{{.Names}}\t{{.State}}"], capture_output=True)
        if r.returncode == 0:
            for line in r.stdout.splitlines():
                if "\t" in line:
                    n, _, s = line.partition("\t")
                    instances.append((n.strip(), s.strip()))

    if args.json:
        out = {
            "services": [
                {**e, "name": role, "kind": "service", "state": svc_state(role)}
                for role, e in sorted(services.items())
            ],
            "analysis_instances": [
                {"name": n, "kind": "analysis", "state": s}
                for n, s in sorted(instances)
            ],
            "supervisor_up": up,
        }
        print(json.dumps(out, indent=2, sort_keys=True))
        return

    print("Services (enable-able worker-facing role-MCPs):")
    if services:
        rows = []
        for role, e in sorted(services.items()):
            upstreams = ",".join(e.get("upstream_mcps", []) or []) or "-"
            rows.append((role, e.get("ip", "?"), str(e.get("port", "?")),
                         svc_state(role), upstreams))
        headers = ("NAME", "IP", "PORT", "STATE", "UPSTREAMS")
        cols = list(zip(*([headers] + rows)))
        widths = [max(len(str(v)) for v in col) for col in cols]
        fmt = "  ".join(f"{{:<{w}}}" for w in widths)
        print("  " + fmt.format(*headers))
        for r in rows:
            print("  " + fmt.format(*r))
    else:
        print("  (none enabled)")

    print("\nAnalysis instances (ephemeral, supervisor-spawned):")
    if not up:
        print("  (supervisor stopped — start the project to list running tasks)")
    elif instances:
        for n, s in sorted(instances):
            print(f"  {n}  [{s}]")
    else:
        print("  (none)")


def cmd_project_role_mcp_status(args: argparse.Namespace) -> None:
    cfg = load_config()
    supervisor = _require_project(args.project)
    workspace_path = workspace_path_for(args.project, cfg)
    entries = role_mcp.load_role_mcps(workspace_path)
    entry = entries.get(args.role)
    if entry is None:
        die(f"role-mcp {args.role!r} is not enabled for project "
            f"{args.project!r}")

    state = {
        "role": args.role,
        "project": args.project,
        "entry": entry,
        "container": role_mcp.role_container_name(args.role),
        "exists": False,
        "running": False,
    }
    if container_running(supervisor):
        state["exists"] = _role_mcp_inner_exists(supervisor, args.role)
        state["running"] = _role_mcp_inner_running(supervisor, args.role)

    # Per-caller watermark + memory counts. Useful for spotting whether a
    # role-MCP has actually processed any traffic since enable. State lives
    # under .role-mcps/<role>/ (daemon-private); the publish surface at
    # shared/<role>/ is a separate concern surfaced below.
    state_dir = workspace_path / ".role-mcps" / args.role
    wm = state_dir / ".summarize-watermark"
    if wm.is_file():
        try:
            state["watermarks"] = json.loads(wm.read_text())
        except json.JSONDecodeError:
            state["watermarks"] = "(invalid json)"
    else:
        state["watermarks"] = {}
    memories = state_dir / "memories"
    if memories.is_dir():
        state["calls_by_caller"] = {
            p.name: sum(1 for _ in p.glob("*.md"))
            for p in sorted(memories.iterdir()) if p.is_dir()
        }
    else:
        state["calls_by_caller"] = {}

    # Publish-surface presence. Empty dir is normal (echo, possibly
    # websearcher); non-empty (wrangler's extracts/, librarian's refs/)
    # indicates the role is producing artifacts.
    publish_dir = workspace_path / "shared" / args.role
    state["publish_dir"] = str(publish_dir)
    state["publish_present"] = (
        publish_dir.is_dir() and any(publish_dir.iterdir())
    )

    if args.json:
        print(json.dumps(state, indent=2, sort_keys=True))
        return

    print(f"role:        {state['role']}")
    print(f"project:     {state['project']}")
    print(f"container:   {state['container']}")
    print(f"  exists:    {state['exists']}")
    print(f"  running:   {state['running']}")
    print(f"ip:          {entry.get('ip')}")
    print(f"port:        {entry.get('port')}")
    print(f"image:       {entry.get('image')}")
    upstreams = entry.get("upstream_mcps") or []
    print(f"upstreams:   {', '.join(upstreams) or '(none)'}")
    print(f"  source:    {entry.get('upstream_source', 'explicit (legacy)')}")
    print(f"watermarks:  {json.dumps(state['watermarks'], sort_keys=True)}")
    print(f"calls:       {json.dumps(state['calls_by_caller'], sort_keys=True)}")
    print(f"publish_dir: {state['publish_dir']}"
          f" ({'has artifacts' if state['publish_present'] else 'empty'})")


def cmd_project_update_agent(args: argparse.Namespace) -> None:
    """Re-stage the host agent dist(s) into a running project — no image rebuild,
    no in-supervisor network install — and, with `--agent`, ADD an agent to a
    sandbox-dind project's set (the additive twin of `project update --agent`).

    No agent is baked anywhere (STAGE_AGENT_DIST slice 2); the dists live in the
    host cache (`research agent pull`/`refresh`) and every container deploys them
    via `cp` at boot. Without `--agent` (or naming only agents the project
    carries) this is an UPDATE: it re-streams the project's CURRENT set (in place,
    so every box's mount stays live) and deploys it into the supervisor's own
    home, every RUNNING agent-bearing box, and the editors (Claude Code's
    extension forced to the shipped version) — live, no recreate. On the docker
    substrate it streams the set straight into the box (its dist mounts go stale
    after a Pull). A stopped box, and long-lived research role services, keep
    their copy until they next run during an update or are re-created. Pull a new
    version first with `research agent pull`."""
    _require_project(args.name)
    res = _call(rscore.project_add_agents, args.name, tuple(args.agents or ()))
    if not res.agents_added:      # an Add printed its own lines in update()
        print(f"re-staged the agent set into {args.name!r}.")
        if res.boxes_refreshed:
            print(f"running boxes refreshed: {', '.join(res.boxes_refreshed)}")
        if res.boxes_not_refreshed:
            print(f"warning: boxes NOT refreshed: {', '.join(res.boxes_not_refreshed)}",
                  file=sys.stderr)
    print("note: restart running agent sessions to use the new version; a stopped box "
          "catches up at the next update while it runs, or when re-created.")


def cmd_webui_cert_tailscale() -> None:
    """Stage a Tailscale-issued Let's Encrypt cert into rs-webui-tls,
    replacing the auto-generated self-signed cert. Browser ServiceWorker
    registration (markdown preview, notebook output rendering, Data
    Wrangler webview, …) requires a publicly-trusted cert; Tailscale
    serves this for free on tailnet names with zero per-device CA
    install."""
    # The in-place recreate below rebuilds the webui from .env, so a wildcard
    # (or non-address) bind is refused before anything is requested or staged
    # (B162).
    bind = read_env_value("WEBUI_BIND") or "127.0.0.1"
    try:
        rscore.webui_bind_address(bind)
    except ValidationError as e:
        die(str(e))
    if shutil.which("tailscale") is None:
        die("tailscale CLI not on PATH. Install Tailscale first: "
            "https://tailscale.com/download")
    fqdn = _detect_tailscale_fqdn()
    if not fqdn:
        die("could not detect tailnet FQDN. Verify with `tailscale status` "
            "that the daemon is running and the host is registered.")

    print(f"requesting Tailscale cert for {fqdn}...")
    with tempfile.TemporaryDirectory() as td:
        cert_path = Path(td) / "cert.pem"
        key_path = Path(td) / "key.pem"
        r = run([
            "tailscale", "cert",
            "--cert-file", str(cert_path),
            "--key-file", str(key_path),
            fqdn,
        ], capture_output=True)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip()
            low = err.lower()
            if "https" in low and ("not enabled" in low or "not configured" in low):
                die("HTTPS is not enabled for your tailnet. Toggle it on at "
                    "https://login.tailscale.com/admin/dns then re-run.\n"
                    f"  tailscale: {err}")
            if "operator" in low or "permission" in low or "denied" in low:
                die("`tailscale cert` requires sudo unless you're the "
                    "configured tailscaled operator. One-time fix:\n"
                    "  sudo tailscale up --operator=$USER\n"
                    f"(raw error: {err})")
            die(f"tailscale cert failed: {err}")
        cert_pem = cert_path.read_bytes()
        key_pem = key_path.read_bytes()

    _stage_webui_cert(cert_pem, key_pem, provider=f"tailscale:{fqdn}")
    print(f"staged Tailscale cert for {fqdn} into rs-webui-tls")

    if container_running(WEBUI_CONTAINER):
        print("recreating webui to pick up new cert...")
        _webui_recreate_in_place(broker.BROKER_RUN_DIR)

    port = read_env_value("WEBUI_PORT") or "7777"
    print()
    bind_ip = rscore._parse_webui_address(bind)
    if bind_ip is not None and bind_ip.is_loopback:
        print(f"  note: WEBUI_BIND={bind} only accepts loopback connections")
        # Never recommend 0.0.0.0 here: a webui published on every address
        # is reachable from every project at its own bridge gateway.
        print("  to reach it over the tailnet, bind this host's tailnet address:")
        ts_ip = _detect_tailscale_ipv4()
        if ts_ip:
            print(f"    research webui start --bind {ts_ip}")
        else:
            print("  (could not read this host's tailnet IPv4; "
                  "find it with: tailscale ip -4)")
            print("    research webui start --bind <that address>")
        print(f"  then open https://{fqdn}:{port}/")
        print("  (docs/SECURITY.md lists what a non-loopback bind exposes "
              "and the host rules that narrow it)")
    else:
        print(f"  webui bound to {bind}; open https://{fqdn}:{port}/ to use "
              "the trusted cert")
        print(f"  (connections via {bind} directly will see a name-mismatch "
              f"warning — the cert covers {fqdn} only)")


def _webui_probe_ports(bind: str, ports: list[int]) -> None:
    """Fail-loudly preflight for the webui's published ports: bind-probe each
    on `bind` and die() naming every busy one plus the .env remedy. Runs after
    any `docker rm -f` of the old webui (so its own docker-proxy binds don't
    read as squatters) and immediately before `compose up`; docker's own bind
    at `up` stays the authoritative TOCTOU backstop for the probe→up race.
    `bind` is never every address: `webui start` refuses that first (B162).
    The socket family follows the bind (an IPv6 literal, bare or bracketed,
    probes with an IPv6 socket), and only a port already in use counts as
    busy: any other bind failure (an address this host does not have, IPv6
    unavailable, a port this account may not bind) dies at once, named as
    what it is, never reported as a held port (B187)."""
    try:
        addr = rscore.webui_bind_address(bind)
    except ValidationError as e:
        die(str(e))
    family = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
    host = str(addr)
    busy = []
    for p in ports:
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((host, p))
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                busy.append(p)
                continue
            reason = e.strerror or str(e)
            if e.errno == errno.EACCES:
                die(f"cannot check webui port {p} on {bind}: binding it was "
                    f"refused ({reason}).\n"
                    "  This account may not bind ports below the host's "
                    "unprivileged-port limit\n"
                    "  (net.ipv4.ip_unprivileged_port_start), so the port "
                    "cannot be checked; docker may still\n"
                    "  be able to publish it. Move the webui's ports above "
                    "that limit: WEBUI_PORT (or --port)\n"
                    "  and the WEBUI_ORIGIN_PORT_LO/HI and "
                    "WEBUI_PASSTHROUGH_PORT_LO/HI ranges in .env, then\n"
                    "  re-run `research webui start`.")
            die(f"cannot check webui port {p} on {bind}: binding it failed "
                f"({reason}).\n"
                "  WEBUI_BIND must be an address of this host that accepts "
                "connections: set it in .env,\n"
                "  or pass --bind <address>, then re-run "
                "`research webui start`.")
    if busy:
        lo, hi = _webui_origin_port_range()
        try:
            pt_lo, pt_hi = webui_passthrough_port_range()
            pt_line = (f"  plus {pt_lo}-{pt_hi} (WEBUI_PASSTHROUGH_PORT_LO/HI) "
                       "for pass-through apps,\n")
        except ValidationError:
            pt_line = ""    # start() dies on the malformed block before probing
        die(f"webui port(s) already in use on {bind}: "
            f"{', '.join(str(p) for p in busy)}\n"
            f"  The webui reserves {lo}-{hi} (WEBUI_ORIGIN_PORT_LO/HI) for "
            "per-editor browser origins,\n"
            f"{pt_line}"
            "  plus WEBUI_PORT for the UI itself. Free those ports, or move "
            "the range: edit\n"
            "  the corresponding keys in .env, then re-run "
            "`research webui start`.")


def cmd_webui(args: argparse.Namespace) -> None:
    """Manage the optional webui container (start | stop | status | import |
    cert-tailscale)."""
    action = args.webui_action
    if action == "cert-tailscale":
        cmd_webui_cert_tailscale()
        return
    port = read_env_value("WEBUI_PORT") or "7777"
    bind = read_env_value("WEBUI_BIND") or "127.0.0.1"

    if action == "import":
        target = getattr(args, "project", None)
        if target:
            container = container_name_for(target)
            if not container_exists(container):
                die(f"project {target!r} does not exist")
            ssh_pass = _supervisor_ssh_pass(container)
            if not ssh_pass:
                die(f"could not read SSH password from {container}")
            print(_webui_import_string(target, ssh_pass))
            return
        rows: list[tuple[str, str]] = []
        for c in get_supervisor_containers():
            sp = _supervisor_ssh_pass(c["name"])
            if sp:
                rows.append((c["project"], _webui_import_string(c["project"], sp)))
        if not rows:
            print("no projects with SSH info available.")
            return
        name_w = max(len(p) for p, _ in rows)
        for p, s in rows:
            print(f"{p.ljust(name_w)}  {s}")
        return

    if action == "start":
        new_bind = getattr(args, "bind", None)
        # The bind in effect must be one address, never every address (B162):
        # checked before .env is rewritten or anything is removed, so a refusal
        # leaves the running webui as it is. `--bind <address>` over a
        # wildcard .env is the heal: accepted, written, recreated below.
        try:
            bind_addr = rscore.webui_bind_address(new_bind or bind)
        except ValidationError as e:
            die(str(e))
        # Compose takes only an IP literal as the published address: an
        # accepted `localhost` is written and passed on as 127.0.0.1 (the
        # .env write happens below, with the other .env writes).
        if new_bind:
            new_bind = rscore.webui_bind_literal(new_bind)
        # Same floor as `research start`, before anything is removed or
        # rebuilt: a compose below it drops the webui's gateway priority
        # silently and the container would be born with its default route on a
        # project bridge. A refusal here leaves the running webui untouched.
        rscore.check_engine_floor()
        new_port = getattr(args, "port", None)
        rebuild = getattr(args, "rebuild", False)
        recreate = False
        user_changed = False
        # The webui listens only on its address inside the router network
        # (B156). Read before anything is rewritten or removed: a missing
        # network stops here with its remedy and leaves everything as it was.
        listen_subnet = rscore.webui_listen_subnet()
        if run_quiet(["docker", "image", "inspect", WEBUI_IMAGE]) \
                and not rscore.webui_image_has_listen_contract():
            print("the webui image predates the narrowed listen address; rebuilding it")
            rebuild = True
        # container-scoped: a bare inspect also matches the rs-webui IMAGE
        if rscore._container_present(WEBUI_CONTAINER) \
                and rscore.webui_container_subnet() != listen_subnet:
            recreate = True
        # A container published on another address than the bind in effect —
        # every address included, or one that cannot be read — is recreated,
        # so "already running" never keeps a wildcard webui up (B162).
        # Compared as addresses: `[::1]` in .env is the ::1 docker records.
        # None means there is no webui container (its own presence read).
        published = rscore.webui_container_bind()
        if published is not None \
                and rscore.webui_published_address(published) != bind_addr:
            recreate = True
        # A webui running as another uid cannot reach the broker's 0700 run dir
        # (an in-place recreate before this fix ran it as compose's 1000 default).
        # None means there is no webui container, so nothing to heal.
        running_as = rscore.webui_container_user()
        if running_as is not None and running_as != f"{os.getuid()}:{os.getgid()}":
            user_changed = True
        if new_bind and new_bind != bind:
            update_env_key("WEBUI_BIND", new_bind)
            bind = new_bind
            recreate = True
        elif rscore.webui_bind_literal(bind) != bind:
            # .env spells the same address in a form compose rejects
            # (`localhost`): rewrite it; the container is judged above
            print(f"WEBUI_BIND={bind} in .env rewritten as "
                  f"{rscore.webui_bind_literal(bind)} (the form docker accepts)")
            bind = rscore.webui_bind_literal(bind)
            update_env_key("WEBUI_BIND", bind)
        if new_port and new_port != port:
            update_env_key("WEBUI_PORT", new_port)
            port = new_port
            recreate = True
        # Per-editor browser-origin range (origin isolation): resolved from
        # .env for the overlap checks below (webui_compose_env exports it for
        # compose's interpolation). The UI port must sit outside the range —
        # the range is published 1:1 (host port == container port) while 7777
        # maps from WEBUI_PORT.
        origin_lo, origin_hi = _webui_origin_port_range()
        if origin_lo <= int(port) <= origin_hi:
            die(f"WEBUI_PORT={port} falls inside the origin port range "
                f"{origin_lo}-{origin_hi}; move one of them in .env")
        # Pass-through block (STAGE_PASSTHROUGH_PORTS): resolved from .env via
        # rscore (the SAME helper PortAddRequest validation uses — one
        # definition), for the overlap checks below.
        # These are HOST-netns overlap checks against the HOST port numbers;
        # webui/server.py keeps its own IN-container guard against the fixed
        # 7777 — different netns, both correct, do not "harmonize" them.
        try:
            pt_lo, pt_hi = webui_passthrough_port_range()
        except ValidationError as e:
            die(f"{e} — fix WEBUI_PASSTHROUGH_PORT_LO/HI in .env")
        if pt_lo <= int(port) <= pt_hi:
            die(f"WEBUI_PORT={port} falls inside the pass-through block "
                f"{pt_lo}-{pt_hi}; move one of them in .env")
        if not (pt_hi < origin_lo or origin_hi < pt_lo):
            die(f"the pass-through block {pt_lo}-{pt_hi} overlaps the origin "
                f"port range {origin_lo}-{origin_hi}; move one of them in .env")
        # A container publishing other ports than the ones in effect (a range or
        # WEBUI_PORT edited in .env since it was created) is recreated, so
        # "already running" never keeps the old ports up (B204). Read from the
        # container's own port bindings, like the bind above; unreadable recreates.
        ports_changed = rscore.webui_ports_changed(port, (origin_lo, origin_hi), (pt_lo, pt_hi))
        # Everything compose interpolates for the webui, the operator's uid/gid
        # and the broker's socket subdir included, from the ONE helper the
        # in-place recreate uses too (it also pre-creates that subdir).
        try:
            os.environ.update(rscore.webui_compose_env(bind, port, listen_subnet, broker.BROKER_RUN_DIR))
        except ValidationError as e:
            die(f"{e} — fix WEBUI_PASSTHROUGH_PORT_LO/HI in .env")
        # A container binding another folder at /projects than compose would
        # bind now (PROJECTS_DIR edited since) is recreated too. Asked of
        # compose after the export above, so in the environment `up` will see.
        # None (compose cannot name a folder) is no change: the refusal stays
        # where it is today (webui_compose_env above, or compose at `up`).
        projects_changed = rscore.webui_projects_changed() is True
        # A Tailscale certificate the operator staged is renewed here, after
        # every refusal that comes before the old webui is removed (B58); a
        # renewed certificate recreates the webui onto the new files.
        renewed = rscore.refresh_webui_tailscale_cert()
        if (recreate or user_changed or renewed or rebuild or ports_changed
                or projects_changed) \
                and rscore._container_present(WEBUI_CONTAINER):
            reason = ("bind/port/listen subnet changed" if recreate
                      else "the webui runs as another user" if user_changed
                      else "the Tailscale certificate was renewed" if renewed
                      else "rebuild requested" if rebuild
                      else "the published ports changed" if ports_changed
                      else "the projects folder changed")
            print(f"{reason}; recreating webui...")
            run(["docker", "rm", "-f", WEBUI_CONTAINER], capture_output=True)

        if not rebuild and container_running(WEBUI_CONTAINER):
            wire_webui_to_projects()
            rscore.research_viewer_start()
            print(f"webui already running at https://{bind}:{port}")
            return
        if rscore._container_present(WEBUI_CONTAINER):
            run(["docker", "rm", "-f", WEBUI_CONTAINER], capture_output=True)
        if rebuild or not run_quiet(["docker", "image", "inspect", WEBUI_IMAGE]):
            print("building webui image...")
            docker_compose("--profile", "webui", "build", "webui")
        _ensure_webui_volume_ownership(os.getuid(), os.getgid())
        # Fail-loudly preflight: every published port (UI + origin range) must
        # be free. Placed after the rm -f above so the old webui's own binds
        # never read as squatters; the already-running early-return above never
        # reaches here.
        _webui_probe_ports(bind, [int(port), *range(origin_lo, origin_hi + 1),
                                  *range(pt_lo, pt_hi + 1)])
        print(f"starting webui (bind {bind}:{port})...")
        docker_compose("--profile", "webui", "up", "-d", "webui")
        wire_webui_to_projects()
        # The Research viewer beside it (its image built first when missing);
        # a failure warns, after the wiring above.
        rscore.research_viewer_start()
        print(f"webui:  https://{bind}:{port}")
        print(f"  (self-signed cert — your browser will warn on first visit; click through)")
        return

    if action == "stop":
        # The Research viewer goes down with the web interface (stopped, not
        # removed; the web interface's next start brings it back). One that
        # will not stop warns (the helper says why) and the web interface
        # still goes down.
        rscore._stop_infra_container(rscore.RESEARCH_VIEWER_CONTAINER)
        if not rscore._container_present(WEBUI_CONTAINER):
            print("webui not running.")
            return
        print("stopping webui...")
        run(["docker", "rm", "-f", WEBUI_CONTAINER], capture_output=True)
        print("webui stopped.")
        return

    if action == "status":
        if container_running(WEBUI_CONTAINER):
            print(f"webui: running")
            print(f"  https://{bind}:{port}")
        elif rscore._container_present(WEBUI_CONTAINER):
            print("webui: stopped (container exists)")
        else:
            print(f"webui: not running  (configured bind {bind}:{port})")
        return


def cmd_dev_passwd(args: argparse.Namespace) -> None:
    """Set the sandbox-admin gitea password — the human's interactive gitea
    identity (the webui Services page's Gitea tab sign-in). Bootstrap mints
    and DISCARDS a random one, so this (or the Services → Gitea
    dialog) is how the operator makes the gitea web UI passable."""
    import getpass
    pw = sys.stdin.readline().strip() if not sys.stdin.isatty() \
        else getpass.getpass("New sandbox-admin password (input hidden): ").strip()
    req = _build(rscore.DevPasswdRequest, password=pw)
    try:
        rscore.dev_passwd(req)
    except rscore.HarnessError as e:
        die(f"could not set the {gitea.ADMIN_USER} password"
            + (f" ({e.client_detail})" if e.client_detail else ""))
    print(f"password set for {gitea.ADMIN_USER} — sign in on the webui's "
          f"Services page (Gitea tab)")


def cmd_dev_board_export(args: argparse.Namespace) -> None:
    """Export the whole dev Gitea instance to one encrypted file.

    Stands alone: no browser, no broker session, no webui container. The
    passphrase is chosen here and is NOT the Management password — the file
    leaves the machine, and binding its secrecy to the login secret means
    rotating one silently weakens or orphans the other.
    """
    import getpass
    if sys.stdin.isatty():
        # DOUBLE ENTRY, the `broker passwd` precedent — not cmd_dev_passwd's
        # single read. That password is re-settable at will; this one is not:
        # a lost or mistyped passphrase is a lost backup, and verification
        # cannot catch a typo because it verifies with the SAME wrong value.
        # Same precedent for the guard: a Ctrl-D or Ctrl-C at either prompt is
        # an abort, not a traceback.
        try:
            pp = getpass.getpass("Backup passphrase (input hidden): ")
            again = getpass.getpass("Confirm passphrase: ")
        except (EOFError, KeyboardInterrupt):
            print()
            die("aborted; nothing was written")
        if pp != again:
            die("the two passphrases did not match; nothing was written")
    else:
        # Piped: one line, and deliberately NOT stripped — from_kwargs rejects a
        # whitespace-edged or newline-bearing passphrase rather than silently
        # normalising it, so the operator sees the refusal instead of getting an
        # artifact that refuses the passphrase they believe they set.
        pp = sys.stdin.readline().rstrip("\n")
    req = _build(rscore.DevBoardExportRequest, passphrase=pp)
    out = Path(args.out).expanduser()
    try:
        res = rscore.dev_board_export(req, dest=out)
    except rscore.HarnessError as e:
        die("could not export the gitea instance"
            + (f" ({e.client_detail})" if e.client_detail else ""))
    mb = res.size / (1024 * 1024)
    # member_count is None when the listing could not be parsed. Print that as
    # "an unreadable member count" rather than as a number — a bare "0 members"
    # beside a healthy multi-megabyte artifact is a confident lie.
    members = (f"{res.member_count} members" if res.member_count is not None
               else "an unreadable member count")
    print(f"wrote {res.path} ({mb:.1f} MiB, {members})")
    print("This file is the ENTIRE gitea instance, not one board: restoring it "
          "rolls every repo and every project's board back to this moment.")
    print("It also carries the server's own keys, so treat the file as the "
          "server itself. There is NO recovery for a lost passphrase.")
    print("Not included: the host-side dev ledger (which project works which "
          "repo, the per-consumer tokens). A restore does not bring back "
          "authentication for anything provisioned after this export.")


def cmd_dev_board_import(args: argparse.Namespace) -> None:
    """Restore the whole gitea instance from an encrypted backup.

    Host-side by ruling: this stops gitea, replaces its database and every
    repository, and reverts every project's board to the moment the backup was
    taken. The confirmation is not ceremony — it is the only thing between a
    mistyped path and an instance rolled back by weeks.
    """
    import getpass
    target = Path(args.file).expanduser()
    print(f"About to restore the whole gitea instance from {target}.")
    print("Every repository and every project's board goes back to the moment "
          "that backup was taken. Work done since is lost.")
    print("Not restored: the host's record of which project works which repo "
          "and the agents' own credentials, so anything set up since the backup "
          "will need setting up again.")
    if sys.stdin.isatty():
        # BOTH prompts inside the guard. A Ctrl-D or Ctrl-C at the confirmation
        # is an abort, exactly as it is at the passphrase — and main() has no
        # generic handler, so leaving the first one outside meant a raw traceback
        # on the one destructive command in the lane.
        try:
            if input("Type the word restore to continue: ").strip() != "restore":
                die("aborted; nothing was changed")
            pp = getpass.getpass("Backup passphrase (input hidden): ")
        except (EOFError, KeyboardInterrupt):
            print()
            die("aborted; nothing was changed")
    else:
        pp = sys.stdin.readline().rstrip("\n")
    req = _build(rscore.DevBoardImportRequest, path=str(target), passphrase=pp,
                 safety_export=not args.no_safety_export)
    try:
        # _call nets a MID-VERB ValidationError — which this verb raises for a
        # path that does not exist. Without it the single most likely operator
        # mistake on the one destructive command in the lane is a traceback.
        res = _call(rscore.dev_board_import, req)
    except rscore.HarnessError as e:
        # The verb's OWN headline, unlike the sibling board commands' generic
        # prefix: this verb's failures differ in kind (refused before anything
        # changed / failed part way / restored but gitea is down), each arm words
        # its headline for the operator, and a generic "could not restore" in
        # front of "the restore COMPLETED" contradicted its own detail.
        die(e.log_msg + (f" ({e.client_detail})" if e.client_detail else ""))
    print(f"restored from {res.restored_from}")
    if res.safety_export:
        print(f"the instance as it was is kept at {res.safety_export}")
    print("Attachments, avatars and LFS objects were in the backup but are NOT "
          "restored, so some rows may point at files that are not there.")


def cmd_dev_board_discard(args: argparse.Namespace) -> None:
    """Remove the resident backup. The CLI twin of the backup dialog's Discard
    (the Backup button on Services → Gitea) —
    the webui is the primary surface, but the CLI stays capable."""
    try:
        res = rscore.dev_board_discard(_build(rscore.DevBoardDiscardRequest))
    except rscore.HarnessError as e:
        # Same net as cmd_dev_board_export ten lines up: without it an
        # unlink that fails for any reason other than "already gone" reaches
        # the operator as a traceback, since main() has no generic handler.
        die("could not discard the backup"
            + (f" ({e.client_detail})" if e.client_detail else ""))
    print(f"discarded {res.removed} file(s) from the backup slot"
          if res.removed else "no backup was being held")


class _StepPrinter:
    """The progress sink of a long host command: one printed line per step."""

    def step(self, key: str, msg: str = "") -> None:
        print(f"{msg or key} ...", flush=True)


def _read_backup_passphrase(confirm: bool) -> str:
    """One line from a pipe, or a hidden prompt (twice for a passphrase being
    chosen: a mistyped one is a lost backup)."""
    import getpass
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    pp = getpass.getpass("Backup passphrase (input hidden): ")
    if confirm and pp != getpass.getpass("Confirm passphrase: "):
        die("the two passphrases did not match; nothing was changed")
    return pp


def _services_call(fn, req):
    try:
        return fn(req, _StepPrinter())
    except rscore.ValidationError as e:
        die(str(e))
    except rscore.HarnessError as e:
        die(e.log_msg + (f" ({e.client_detail})" if e.client_detail else ""))


def cmd_services_backup(_args: argparse.Namespace) -> None:
    """Back up Gitea, Aldine, the search service and the MCP servers into one
    encrypted file; each is down only while its own data is copied."""
    try:
        pp = _read_backup_passphrase(confirm=True)
        res = _services_call(service_backup.backup,
                             _build(service_backup.ServiceBackupRequest, passphrase=pp))
    except (EOFError, KeyboardInterrupt):
        print()
        die("aborted; no backup was written")
    print(f"wrote {res.path} ({res.size / (1024 * 1024):.1f} MiB): "
          + ", ".join(f"{s} {v}" for s, v in res.services.items()))
    print("It holds the services' keys and passwords, so treat it as the services "
          "themselves. There is NO recovery for a lost passphrase.")


def cmd_services_restore(args: argparse.Namespace) -> None:
    """Replace the services (or Gitea alone) by what a backup holds, after
    backing up what is here."""
    what = "Gitea" if args.only else "Gitea, Aldine, the search service and the MCP servers"
    print(f"About to replace {what} by the backup {args.file}. Work done since it was "
          "taken is lost.", flush=True)
    try:
        if sys.stdin.isatty() and \
                input("Type the word restore to continue: ").strip() != "restore":
            die("aborted; nothing was changed")
        pp = _read_backup_passphrase(confirm=False)
        res = _services_call(service_backup.restore,
                             _build(service_backup.ServiceRestoreRequest, path=args.file,
                                    passphrase=pp, only=args.only))
    except (EOFError, KeyboardInterrupt):
        print()
        die("aborted; nothing was changed")
    print(f"restored {', '.join(res.services)} from the backup taken {res.created_at}")
    if res.safety_backup:
        print(f"what was here before is kept at {res.safety_backup}")


def cmd_dev_repo_add(args: argparse.Namespace) -> None:
    """Mirror+fork a GitHub repo. `--private` prompts for a per-repo PAT (stdin
    when piped) — RS stores no PAT: it reaches only gitea's migrate auth_token,
    and a bad one fails loudly at the migrate step. To change a repo's PAT
    later: `dev repo remove` + re-add (gitea keeps it per-repo; a resume never
    re-delivers it)."""
    pat = ""
    if args.private:
        import getpass
        pat = sys.stdin.readline().strip() if not sys.stdin.isatty() \
            else getpass.getpass("GitHub PAT for this repo (input hidden): ").strip()
        if not pat:
            die("no PAT provided (--private reads one from the prompt/stdin)")
    req = _build(rscore.DevRepoAddRequest, url=args.url, pat=pat)
    res = _call(rscore.dev_repo_add, req)
    print(f"added {res.repo}")
    print(f"  mirror: {res.mirror}")
    print(f"  stamp:  {res.stamp}")
    print("  (consumer forks are minted per dev project/box, on demand)")


def cmd_dev_repo_remove(args: argparse.Namespace) -> None:
    req = _build(rscore.DevRepoRemoveRequest, repo=args.repo)
    res = _call(rscore.dev_repo_remove, req)
    purged = list(getattr(res, "purged_users", None) or [])
    tail = (f"identities purged: {', '.join(purged)}" if purged
            else "no identities purged")
    print(f"removed {args.repo} (mirror + retired agent forks; {tail})")


def cmd_dev_image_show(args: argparse.Namespace) -> None:
    """The repo's built image on the local shelf (a READ — a stopped gitea
    shows nothing, the dev_status posture)."""
    res = _call(rscore.dev_image_show, _build(rscore.DevImageRequest, repo=args.repo))
    if not res.running:
        print("gitea is not running (enable/start it to read built images)")
        return
    if not res.present:
        print(f"{args.repo}: no built image")
        return
    print(f"{args.repo}: built image {res.digest}")
    print(f"  commit:   {res.commit or '(not recorded)'}")
    print(f"  git tags: {', '.join(res.git_tags) or '(none)'}")
    print(f"  source:   {res.source or '(not recorded)'}")
    print(f"  created:  {res.created or '(not recorded)'}")
    print(f"  size:     {res.size} bytes")


def cmd_dev_image_build(args: argparse.Namespace) -> None:
    try:
        res = _call(rscore.dev_image_build, _build(
            rscore.DevImageBuildRequest, repo=args.repo, ref=args.ref,
            dockerfile=args.dockerfile))
    except KeyboardInterrupt:
        print(f"{args.repo}: the build was stopped; nothing was stored",
              file=sys.stderr)
        sys.exit(130)
    print(f"{args.repo}: built {res.ref} at commit {res.commit}")
    print(f"  git tags: {', '.join(res.git_tags) or '(none)'}")
    print(f"  image:    {res.digest}")


def cmd_dev_image_discard(args: argparse.Namespace) -> None:
    res = _call(rscore.dev_image_discard,
                _build(rscore.DevImageRequest, repo=args.repo))
    print(f"{args.repo}: built image removed" if res.removed
          else f"{args.repo}: no built image to remove")


def cmd_dev_fork_list(_args: argparse.Namespace) -> None:
    """Per-repo consumer forks + the active marker (a READ — a stopped gitea
    lists nothing, the dev_status posture)."""
    res = _call(rscore.dev_status, _build(rscore.DevStatusRequest))
    if not res.gitea.get("running"):
        print("gitea is not running (enable/start it to list forks)")
        return
    if not res.repos:
        print("no dev repos")
        return
    for r in res.repos:
        print(f"{r.get('repo')}:")
        for f in r.get("forks") or []:
            mark = " (active)" if f.get("user") == r.get("active") else ""
            state = "archived" if f.get("archived") else "live"
            print(f"  {f.get('user')}  [{state}]{mark}")
        if not (r.get("forks") or []):
            print("  no consumer forks")


def cmd_dev_fork_set_active(args: argparse.Namespace) -> None:
    """Set a repo's GLOBAL active fork (the CLI twin of the Services page's
    fork dropdown — the multi-fork edge case)."""
    req = _build(rscore.DevSetActiveForkRequest, repo=args.repo, user=args.user)
    res = _call(rscore.dev_set_active_fork, req)
    print(f"active fork for {res.repo}: {res.user}")


def cmd_dev_fork_purge(args: argparse.Namespace) -> None:
    """Delete a RETIRED dev identity — its gitea user and every fork it owns —
    freeing the name for a same-named project or box (the CLI twin of the
    Services page's retired-identity control).

    No step-up prompt, matching `dev repo remove`, which likewise deletes forks
    unprompted: the host CLI already runs with the operator's docker access, so
    a second password would be theatre. The verb's own gates still apply — it
    refuses while the attachment ledger names the identity, and while any of its
    forks is still live.

    This is also the ONLY surface that reaches an identity with no fork left
    (a create that died before its fork existed, or an owner a mirror Remove
    had to keep because it owned something else): the Services page lists
    retired identities by their forks, so those have no row to click. A plain
    mirror Remove no longer manufactures them — it purges the fully retired
    owners of the forks it deletes."""
    req = _build(rscore.DevPurgeConsumerRequest, user=args.user)
    res = _call(rscore.dev_purge_consumer, req)
    # Three outcomes, not two: an empty `repos` means "already gone" OR "existed
    # but owned no fork" — and the second is exactly the orphan this verb is the
    # only remedy for, so it must not read as "nothing happened".
    if not res.purged:
        print(f"nothing to purge: {res.user} does not exist in gitea")
    elif res.repos:
        print(f"purged {res.user} ({len(res.repos)} fork(s): "
              f"{', '.join(res.repos)})")
    else:
        print(f"purged {res.user} (no forks remained); the name is free")


def cmd_dev_repo_list(_args: argparse.Namespace) -> None:
    res = _call(rscore.dev_repo_list, _build(rscore.DevRepoListRequest))
    if not res.repos:
        print("no dev repos")
        return
    for r in sorted(res.repos, key=lambda e: e.get("repo") or ""):
        state = "on" if r.get("fetch_enabled", True) else "off"
        # Gitea holds the mirror but this host's dev-lane records do not (a
        # second RS home on the same gitea, or reset records): every write
        # that gates on the record refuses it until it is re-added, which on
        # a healthy existing mirror only syncs it and restores the record.
        # A row without the key (an older rscore) reads as added.
        added = "" if r.get("added", True) is not False else \
            "  [not added on this host — re-add: research dev repo add <github-url>]"
        print(f"  {r.get('repo')}  [rs-fetch: {state}]{added}")


def cmd_dev_repo_fetch(args: argparse.Namespace) -> None:
    """Show or hide a repo on the webui's rs-fetch lists — the CLI twin of the
    Services page's Repos-tab toggle. Display only: a hidden repo is still
    fetchable by name with `rs-fetch <repo>`."""
    req = _build(rscore.DevSetFetchEnabledRequest, repo=args.repo,
                 enabled=(args.state == "on"))
    res = _call(rscore.dev_set_fetch_enabled, req)
    shown = "shown on" if res.enabled else "hidden from"
    print(f"{res.repo} is now {shown} the rs-fetch lists")


def cmd_dev_reviews(_args: argparse.Namespace) -> None:
    """Every recorded review, newest first — the terminal twin of the webui's
    Security review page. Reads the ledger only, so it works with gitea stopped."""
    res = _call(rscore.dev_reviews, _build(rscore.DevReviewsRequest))
    if not res.reviews:
        print("no reviews recorded")
        return
    for e in res.reviews:
        what = (f"#{e.get('pr')}" if e.get("kind") == "pr"
                else f"@{str(e.get('commit') or '')[:9]}")
        label = e.get("title") or e.get("subject") or ""
        verdict = (f"{e.get('outcome') or 'reviewed'}"
                   + (f" · {e.get('risk')}" if e.get("risk") else "")
                   if e.get("status") == "ok"
                   else f"FAILED: {e.get('reason') or 'unknown'}")
        print(f"  {e.get('reviewed_at') or '':<32} {e.get('repo')} {what:<12} "
              f"{verdict}")
        if label:
            print(f"      {label}")


def cmd_dev_attach(args: argparse.Namespace) -> None:
    req = _build(rscore.DevAttachRequest, project=args.project, repo=args.repo)
    res = _call(rscore.dev_attach, req)
    print(f"attached {res.project} (repo {res.repo}); rs-gitea at {res.gitea_ip}")


def cmd_dev_detach(args: argparse.Namespace) -> None:
    req = _build(rscore.DevDetachRequest, project=args.project, repo=args.repo)
    res = _call(rscore.dev_detach, req)
    print(f"detached {res.project}"
          + (f" (repo {res.repo})" if res.repo else " (all)")
          + f"; {res.remaining} attachment(s) remain")


def cmd_dev_sync(args: argparse.Namespace) -> None:
    _call(rscore.dev_sync, _build(rscore.DevSyncRequest, repo=args.repo))
    print(f"triggered mirror sync for {args.repo}")


def cmd_dev_gitea_enable(_args: argparse.Namespace) -> None:
    """Provision/enable the shared Gitea (the CLI twin of the webui Services →
    Gitea Enable button). The SOLE stand-up path — gitea is never lazily
    created anymore; this or the button creates it, and an enabled-but-stopped
    one auto-resumes at `research start`."""
    _call(rscore.dev_gitea_start, _build(rscore.DevGiteaStartRequest))
    print("Gitea enabled.")


def _read_new_passphrase(what: str) -> str:
    """A passphrase for a new encrypted backup: twice on a terminal (a typo is a
    lost backup, and verification cannot catch it), one unstripped line when
    piped (the request refuses whitespace rather than normalising it)."""
    import getpass
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    try:
        pp = getpass.getpass(f"{what} passphrase (input hidden): ")
        again = getpass.getpass("Confirm passphrase: ")
    except (EOFError, KeyboardInterrupt):
        print()
        die("aborted; nothing was changed")
    if pp != again:
        die("the two passphrases did not match; nothing was changed")
    return pp


def cmd_dev_gitea_upgrade(_args: argparse.Namespace) -> None:
    """Upgrade the shared Gitea to the release this software ships (the CLI twin
    of Services → Gitea's Upgrade). Backs the instance up first, runs
    the new release on a copy of the data and keeps the old one until it is
    discarded; a failure puts the old one back."""
    info = rscore.gitea_version_info()
    # No lock is held here, so the probe is safe; a record mid-move is busy,
    # not interrupted.
    if rscore.gitea_upgrading():
        die(rscore.GITEA_BUSY_MSG)
    refusal = rscore.gitea_upgrade_refusal()
    if refusal:
        die(refusal)
    print(f"Upgrading Gitea {info['version']} to {info['target']}. Gitea is "
          f"unavailable for the duration, and a running dev box may be re-run once.")
    pp = _read_new_passphrase("Pre-upgrade backup")
    req = _build(rscore.DevGiteaUpgradeRequest, passphrase=pp)
    try:
        res = rscore.dev_gitea_upgrade(req)
    except rscore.ValidationError as e:
        die(str(e))
    except rscore.HarnessError as e:
        die(e.log_msg)
    print(f"Gitea upgraded from {res.from_version} to {res.to_version}.")
    print(f"  pre-upgrade backup: {res.backup}")
    print(f"  Gitea {res.from_version} and its data are kept until you discard "
          f"them (research dev gitea-discard-previous); until then you can go "
          f"back to it (research dev gitea-rollback).")


def cmd_dev_gitea_discard_previous(args: argparse.Namespace) -> None:
    """Remove the Gitea release kept after an upgrade: container, data and the
    pre-upgrade backup. This is the only way back, so it asks first."""
    info = rscore.gitea_version_info()
    up = info.get("upgrade") or {}
    if up.get("phase") is None:
        die("there is no previous Gitea version kept")
    if up["phase"] == "damaged":
        die(rscore._gitea_held_reason() or "the Gitea upgrade record is damaged")
    if up["phase"] != "committed":
        # The lock first: a record mid-move is busy, not interrupted.
        die(rscore._gitea_held_reason() or rscore._gitea_interrupted_msg(up))
    if not args.yes and not confirm(
            f"Delete Gitea {up['from_version']}, its data and the pre-upgrade "
            f"backup? This cannot be undone. Type 'yes': "):
        die("aborted; nothing was removed")
    try:
        res = _call(rscore.dev_gitea_discard_previous,
                    _build(rscore.DevGiteaDiscardPreviousRequest))
    except rscore.HarnessError as e:
        die(e.log_msg + (f" ({e.client_detail})" if e.client_detail else ""))
    print(f"Discarded Gitea {res.version}"
          + (" and its pre-upgrade backup." if res.backup_removed else "."))


def cmd_dev_gitea_rollback(args: argparse.Namespace) -> None:
    """Go back from a successful upgrade to the Gitea release kept beside it
    (the CLI twin of Services → Gitea's Go back). Everything written
    to the new release since the upgrade is deleted, so it asks first."""
    # Asked here, not inside the refusal: the verb re-asks that under its own
    # exclusive lock, where this probe would read its own holder as busy.
    if rscore.gitea_upgrading():
        die(rscore.GITEA_BUSY_MSG)
    refusal = rscore.gitea_rollback_refusal()
    if refusal:
        die(refusal)
    up = rscore.gitea_version_info().get("upgrade") or {}
    if not args.yes and not confirm(
            f"Go back to Gitea {up['from_version']}? Everything written to Gitea "
            f"since the upgrade to {up['to_version']} is deleted, and dev projects, "
            f"boxes and mirrors set up since then lose their Gitea side. "
            f"Type 'yes': "):
        die("aborted; nothing was changed")
    try:
        res = _call(rscore.dev_gitea_rollback, _build(rscore.DevGiteaRollbackRequest))
    except rscore.HarnessError as e:
        die(e.log_msg + (f" ({e.client_detail})" if e.client_detail else ""))
    print(f"Gitea {res.version} is back; {res.left_version} and everything written "
          f"to it since the upgrade are no longer in Gitea.")


def cmd_dev_reviewer_token(_args: argparse.Namespace) -> None:
    """Store the dedicated reviewer account's long-lived setup-token — the
    one-time setup step for the sandboxed reviewer. Mint the token first with
    `claude setup-token` in any terminal logged into that account; this reads
    it from stdin (piped) or a hidden prompt (TTY) — never argv."""
    import getpass
    tok = sys.stdin.readline().strip() if not sys.stdin.isatty() \
        else getpass.getpass("Reviewer setup-token (input hidden): ").strip()
    _call(rscore.reviewer_token_set, tok)


def cmd_dev_review(args: argparse.Namespace) -> None:
    req = _build(rscore.ReviewRequest, repo=args.repo, pr=args.pr,
                 commit=args.commit)
    res = _call(rscore.review_pr, req)
    target = (f"{res['repo']}@{res['commit'][:9]}" if res.get("commit")
              else f"{res['repo']}#{res['pr']}")
    print(f"review of {target}: {res['status']}"
          + (f" (risk: {res['risk']})" if res.get("risk") else "")
          + (f" (outcome: {res['outcome']})" if res.get("outcome") else "")
          + (f" (model: {res['model']})" if res.get("model") else ""))
    if res.get("summary"):
        print(f"  {res['summary']}")
    print(f"  ledger: {res['ledger']}")


def cmd_workflow_list(args: argparse.Namespace) -> None:
    """Render the store catalog: built-in workflows + any host-side BYO entries.
    Read-only — the workflow surface is not yet wired into `create()` (that, plus
    the rs-sandbox-dind rename and `--type` removal, is the create-wiring slice)."""
    try:
        catalog = workflow.load_catalog()
    except workflow.WorkflowError as e:
        die(str(e))
    if args.json:
        print(json.dumps(catalog, indent=2, sort_keys=True))
        return
    if not catalog:
        print("no workflows")
        return
    rows = [(m["name"], m["substrate"], workflow.payload_kind(m), m["source"])
            for m in catalog]
    descs = [m.get("description", "") for m in catalog]
    w_name = max(len("WORKFLOW"), *(len(r[0]) for r in rows))
    w_sub = max(len("SUBSTRATE"), *(len(r[1]) for r in rows))
    w_pay = max(len("PAYLOAD"), *(len(r[2]) for r in rows))
    w_src = max(len("SOURCE"), *(len(r[3]) for r in rows))
    header = (f"{'WORKFLOW':<{w_name}}  {'SUBSTRATE':<{w_sub}}  "
              f"{'PAYLOAD':<{w_pay}}  {'SOURCE':<{w_src}}  DESCRIPTION")
    print(header)
    print("-" * len(header))
    for (name, sub, pay, src), desc in zip(rows, descs):
        print(f"{name:<{w_name}}  {sub:<{w_sub}}  {pay:<{w_pay}}  "
              f"{src:<{w_src}}  {desc}")


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def _add_harness_args(p: argparse.ArgumentParser, what: str) -> None:
    """The working mode and the doer/checker models (dev projects and dev
    boxes only) and the writing style (any project that receives RS's
    working-mode files), one flag per rscore.HARNESS_PROJECT_FIELDS entry."""
    g = p.add_argument_group("working mode and test policy (dev only), writing style")
    # No `choices`: the modes come from RS's catalog, read only when a mode is
    # set (rscore checks the value), so a broken catalog never breaks the parser.
    g.add_argument("--harness-mode", dest="harness_mode", default="", metavar="MODE",
                   help=f"the working mode this {what}'s agent starts in, one of "
                        f"RS's working modes, e.g. direct (default none)")
    g.add_argument("--doer-model", dest="doer_model", default="", metavar="TIER",
                   help="Claude tier for the doer subagent, and for every subagent without a "
                        "model of its own (default: the project's agent model)")
    g.add_argument("--checker-model", dest="checker_model", default="", metavar="TIER",
                   help="Claude tier for the checker subagent (default: the doer's)")
    g.add_argument("--pi-doer-model", dest="pi_doer_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi model for the doer subagent, and for every pi subagent without a "
                        "model of its own (default: the project's pi agent model)")
    g.add_argument("--pi-doer-thinking", dest="pi_doer_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi thinking level for the doer subagent")
    g.add_argument("--pi-checker-model", dest="pi_checker_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi model for the checker subagent (default: the doer's)")
    g.add_argument("--pi-checker-thinking", dest="pi_checker_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi thinking level for the checker subagent")
    g.add_argument("--doer-agent", dest="doer_agent", default="", metavar="AGENT",
                   help=f"the agent the doer subagent runs on, claude or pi, in a {what} with "
                        f"both (default: the session's)")
    g.add_argument("--checker-agent", dest="checker_agent", default="", metavar="AGENT",
                   help=f"the agent the checker subagent runs on, claude or pi, in a {what} "
                        f"with both (default: the session's)")
    # No `choices`, like the mode: the policies come from RS's catalog.
    g.add_argument("--test-policy", dest="test_policy", default="", metavar="POLICY",
                   help="the test policy this project's sessions start on: light or full "
                        "(default light)")
    # No `choices` either: the styles come from RS's catalog and the user's own.
    g.add_argument("--style", dest="style", default="", metavar="STYLE",
                   help="the writing style this project's sessions start on (one of RS's "
                        "writing styles or your own, see `style list`; default none)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="research", description="Research Sandbox CLI")
    sub = p.add_subparsers(dest="command", required=True)

    st = sub.add_parser("start", help="start shared infra (router, registry, "
                                      "gitea, enabled MCPs, webui if stopped); "
                                      "build images if missing")
    st.add_argument("--rebuild", action="store_true",
                    help="force-rebuild supervisor + worker images even if they exist")
    st.set_defaults(func=cmd_start)

    sp = sub.add_parser("stop", help="stop ALL shared infra (webui, shared MCPs, "
                                     "gitea, registry, router); projects untouched")
    sp.set_defaults(func=cmd_stop)

    brk = sub.add_parser(
        "broker",
        help="host-side lifecycle-verb daemon (opt-in; closed verb vocabulary "
             "over a unix socket, no docker passthrough)")
    brk_sub = brk.add_subparsers(dest="subcommand", required=True)
    brk_sub.add_parser(
        "start", help="start the broker daemon (detached)").set_defaults(
        func=cmd_broker_start)
    brk_sub.add_parser(
        "stop", help="stop the broker daemon").set_defaults(func=cmd_broker_stop)
    brk_sub.add_parser(
        "status", help="report whether the broker is running").set_defaults(
        func=cmd_broker_status)
    brk_sub.add_parser(
        "passwd", help="set/replace the operator login secret (interactive)"
        ).set_defaults(func=cmd_broker_passwd)
    brk_sub.add_parser(
        "serve", help="run the broker loop in the foreground (what `start` "
                      "spawns; for debugging)").set_defaults(func=cmd_broker_serve)
    rb = brk_sub.add_parser("__run-build", help=argparse.SUPPRESS)  # detached build child
    rb.add_argument("op_id")
    rb.add_argument("verb")
    rb.add_argument("args_json", nargs="?")       # absent: the args JSON rides stdin
    rb.set_defaults(func=cmd_broker_run_build)
    rr = brk_sub.add_parser("__run-review", help=argparse.SUPPRESS)  # detached review child
    rr.add_argument("op_id")
    rr.add_argument("args_json")
    rr.set_defaults(func=cmd_broker_run_review)
    rdb = brk_sub.add_parser("__run-dev-box", help=argparse.SUPPRESS)  # detached dev-lane child
    rdb.add_argument("op_id")                     # args JSON rides stdin (PAT)
    rdb.add_argument("verb")                      # dev_box_provision | dev_project_provision
    rdb.set_defaults(func=cmd_broker_run_dev_box)
    rlc = brk_sub.add_parser("__run-lifecycle", help=argparse.SUPPRESS)  # detached lifecycle child
    rlc.add_argument("op_id")
    rlc.add_argument("verb")                      # start | stop | update | agents_update
    rlc.add_argument("args_json")
    rlc.set_defaults(func=cmd_broker_run_lifecycle)
    rci = brk_sub.add_parser("__run-create-import", help=argparse.SUPPRESS)  # detached create/destroy child
    rci.add_argument("op_id")                     # args JSON rides stdin (secrets)
    rci.add_argument("lock_fd", type=int)         # the lifecycle flock, inherited
    rci.add_argument("verb")                      # create | destroy
    rci.set_defaults(func=cmd_broker_run_create_import)

    img = sub.add_parser("images", help="image version pins (manifest + freshness)")
    img_sub = img.add_subparsers(dest="subcommand", required=True)
    iv = img_sub.add_parser("versions", help="print current image version pins")
    iv.set_defaults(func=cmd_images_versions)
    io = img_sub.add_parser(
        "outdated", help="query upstreams for newer versions of each pin")
    io.set_defaults(func=cmd_images_outdated)

    proj = sub.add_parser("project", help="per-project operations")
    proj_sub = proj.add_subparsers(dest="subcommand", required=True)

    c = proj_sub.add_parser("create", help="create a new project")
    c.add_argument("name")
    # The user picks a WORKFLOW; the substrate + legacy flavor are derived from
    # its manifest (CreateRequest.from_kwargs). Free string (NOT choices=catalog:
    # that would file-read the registry on every CLI call, so a malformed
    # workflow-registry.json would break the whole CLI — membership is validated
    # in from_kwargs so a bad registry only fails create). See `research workflow
    # list`. Default: research (the full lab).
    c.add_argument("--workflow", default=None,
                   help="workflow to launch (default: research). See "
                        "`research workflow list` for the catalog; e.g. "
                        "'sandbox-dind' (agent-less DIND box host), 'sandbox' (a single "
                        "confined docker container).")
    c.add_argument("--mount", metavar="PATHS", action="append",
                   help="comma-separated host folders (the flag may also be "
                        "repeated), each mounted RO at "
                        "/workspace/mnt/<basename>/ (e.g. "
                        "`--mount /home/me/raw,/srv/parsed` lands as "
                        "/workspace/mnt/raw and .../parsed). "
                        "Missing paths are mkdir -p'd. Basename collisions "
                        "across all the folders named are a hard error.")
    c.add_argument("--profile", default="python", help="supervisor image profile")
    c.add_argument("--dind", choices=["auto", "sysbox", "privileged"],
                   help="DIND mode (default: auto — sysbox if available, else privileged)")
    c.add_argument("--memory", help="memory limit (e.g. 8g)")
    c.add_argument("--cpus", help="cpu limit (e.g. 4)")
    c.add_argument("--egress", choices=["open", "locked"],
                   help="router egress policy (default from .env, usually open)")
    c.add_argument("--ssh-port", type=int, help="explicit SSH host port")
    c.add_argument("--inner-firewall", action="store_true",
                   help="enable defense-in-depth iptables ACL on the supervisor's "
                        "rs-inner bridge (workers can only reach mcp-proxy + DNS)")
    c.add_argument("--enable", metavar="IDS", action="append",
                   help=f"comma-separated tokens to force-enable (the flag "
                        f"may also be repeated). Tokens "
                        f"are matched by name against two registries: "
                        f"services ({','.join(KNOWN_SERVICES)}) and workers "
                        f"({','.join(sorted(role_mcp.ROLE_IMAGES))}). Worker "
                        f"tokens sugar for `project worker enable`; anything "
                        f"else is treated as a service id.")
    c.add_argument("--role-mcp-upstream", metavar="ROLE=CSV",
                   action="append",
                   help="repeatable: pin an explicit upstream list for a "
                        "role-mcp activated via `--enable <role>` "
                        "(e.g. `--role-mcp-upstream wrangler=postgres-mcp"
                        ",mongo-mcp`). Without this flag, the role-mcp "
                        "auto-derives upstreams from the registry × allow "
                        "intersection. Empty CSV (e.g. `wrangler=`) means "
                        "explicit no-upstreams.")
    c.add_argument("--disable", metavar="IDS", action="append",
                   help="comma-separated tokens (the flag may also be "
                        "repeated) to disable for this project, "
                        "overruling the host default-enable sets: service ids "
                        "(supervisor is always-on) and worker services. "
                        "e.g. `--disable websearcher` skips a default-enabled "
                        "worker for this one project.")
    # Agent model/effort per container type. Unset = the type's default from
    # models/defaults.json ⊕ ~/.research-sandbox/model-defaults.json.
    _add_model_flags(c, unset_note="unset = the type's configured default")
    c.add_argument("--mcp", metavar="NAMES", default="all-enabled",
                   help="MCPs to auto-allow at create time: 'all-enabled' "
                        "(default — every currently-enabled MCP), 'none', or a "
                        "comma-separated list of registry names. Per-MCP failures "
                        "(disabled, container not running, host unreachable) print "
                        "a warning and skip; the project still comes up. Add or "
                        "remove later with `research project mcp allow|deny|sync`.")
    # Light-path harness — runs on the docker substrate AND on a sandbox-dind
    # supervisor (create() calls it from both branches). These override the
    # selected workflow's manifest presets. The PAT is NOT a flag (a
    # CLI arg leaks via `ps` + shell history); read it from RS_GITHUB_PAT instead.
    c.add_argument("--repo", help="https git URL to clone into /workspace/<name> "
                                  "at create (overrides the workflow's manifest repo)")
    c.add_argument("--ref", help="commit/tag to check out for --repo (required "
                                 "when --repo is given — pins the clone)")
    c.add_argument("--setup-script", dest="setup_script", metavar="SNIPPET",
                   help="shell snippet run in the clone dir after checkout (or in "
                        "/workspace when there is no repo). Chain steps with "
                        "&& / newlines. Runs once at create.")
    # GitHub SSH auth + git commit identity for the light-path box. The key is
    # NOT a flag and NOT an env value — set RS_GITHUB_SSH_KEY_FILE to a path.
    # It is mutually exclusive with RS_GITHUB_PAT and requires a github.com repo.
    c.add_argument("--git-user-name", dest="git_user_name", metavar="NAME",
                   help="git commit identity (user.name) configured inside the "
                        "box at create. Pair with --git-user-email; without both, "
                        "git refuses to commit. Set the GitHub SSH key via "
                        "RS_GITHUB_SSH_KEY_FILE=<path to private key> (never a "
                        "flag or an env value — key material must not reach `ps` "
                        "or /proc/<pid>/environ).")
    c.add_argument("--git-user-email", dest="git_user_email", metavar="EMAIL",
                   help="git commit identity (user.email) configured inside the "
                        "box at create. See --git-user-name.")
    c.add_argument("--fetch", action="store_true",
                   help="wire the project container for rs-fetch: stage the "
                        "read-only fetch tool + operator token + dev-lane "
                        "wiring so agent commits can be fetched from the "
                        "shared gitea into a local clone (any workflow except "
                        "dev; on dind this wires the supervisor — boxes have "
                        "their own per-box toggle). Requires the dev lane "
                        "(gitea) enabled.")
    c.add_argument("--history", action="store_true",
                   help="keep the notes' history on the shared gitea (a "
                        "workflow that supports it, e.g. open-knowledge): the "
                        "project's own account pushes notes/ to a private repo "
                        "notes/<project>. Requires the dev lane (gitea) enabled; "
                        "not with --fetch.")
    cag = c.add_mutually_exclusive_group()
    cag.add_argument("--agent", "--agents", dest="agents", action=_AppendAgents,
                     default=None, metavar="AGENT[,AGENT...]",
                     help="deploy agent dist(s) into the box at boot, one writable "
                          "~/.local launcher each (cp from the host dist; run "
                          "`research agent pull` first). Repeatable, or a comma "
                          f"list. Known: {', '.join(rscore.KNOWN_AGENTS)}. Unset "
                          "=> the workflow's agent preset. Docker boxes deploy "
                          "the full set; a sandbox-dind or dev supervisor "
                          "deploys exactly the chosen set (its boxes can still "
                          "be given claude); the research workflow ignores "
                          "this (its fleet always runs claude).")
    cag.add_argument("--no-agents", dest="no_agents", action="store_true",
                     help="create with NO agent wired (an explicit empty set — "
                          "overrides the workflow's agent preset; on sandbox-dind "
                          "the supervisor boots without claude while boxes keep "
                          "their own agent toggle). Refused on the dev workflow.")
    c.add_argument("--pi-model", dest="pi_model", default="", metavar="PROVIDER/MODEL",
                   help="pi's starting model, e.g. openrouter/anthropic/claude-opus-latest "
                        "(written into pi's settings when they are first installed; a "
                        "model picked inside pi later is kept). Needs pi among the "
                        "agents; not on the research workflow.")
    c.add_argument("--pi-thinking", dest="pi_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's starting thinking level: "
                        f"{', '.join(rscore.PI_THINKING_LEVELS)}. Needs pi among the agents.")
    # The referee and helper roles of a researcher project, frozen
    # into its record instead of the installation defaults (changed later
    # with `project update`'s flags of the same names).
    c.add_argument("--referee-model", default="", metavar="MODEL",
                   help="model of the finding referee, in a researcher or lab "
                        "project (unset = the installation default)")
    c.add_argument("--referee-effort", default="", metavar="LEVEL",
                   help="effort level of the finding referee (unset = the installation default)")
    # A lab project's editor (the run that writes its pages after each
    # session report), frozen into its record the same way.
    c.add_argument("--editor-model", default="", metavar="MODEL",
                   help="model of the editor, in a lab project (unset = the installation "
                        "default)")
    c.add_argument("--editor-effort", default="", metavar="LEVEL",
                   help="effort level of the editor (unset = the installation default)")
    c.add_argument("--analyst-model", default="", metavar="MODEL",
                   help="model of Claude's analyst helper, in a researcher or lab "
                        "project (unset = the installation default)")
    c.add_argument("--analyst-effort", default="", metavar="LEVEL",
                   help="effort level of Claude's analyst helper (unset = the installation default)")
    c.add_argument("--surveyor-model", default="", metavar="MODEL",
                   help="model of Claude's surveyor helper, in a researcher or lab "
                        "project (unset = the installation default)")
    c.add_argument("--surveyor-effort", default="", metavar="LEVEL",
                   help="effort level of Claude's surveyor helper (unset = the installation default)")
    c.add_argument("--pi-referee-model", dest="pi_referee_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of the finding referee under pi, in a researcher or lab "
                        "project (unset = the Agent model). Needs pi among the agents.")
    c.add_argument("--pi-referee-thinking", dest="pi_referee_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of the finding referee under pi, with its own "
                        "model (unset = pi's default)")
    c.add_argument("--pi-editor-model", dest="pi_editor_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of the editor under pi, in a lab project "
                        "(unset = the Agent model). Needs pi among the agents.")
    c.add_argument("--pi-editor-thinking", dest="pi_editor_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of the editor under pi, with its own "
                        "model (unset = pi's default)")
    c.add_argument("--pi-analyst-model", dest="pi_analyst_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of pi's analyst helper, in a researcher or lab project "
                        "(unset = the Agent model). Needs pi among the agents.")
    c.add_argument("--pi-analyst-thinking", dest="pi_analyst_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of pi's analyst helper (unset = pi's default)")
    # The session roles of a researcher project with its planner
    # on: the planning session and a work session (their skills /rs-plan and
    # /rs-work and their shortcuts claude-plan, claude-work, pi-plan, pi-work).
    c.add_argument("--planner-model", default="", metavar="MODEL",
                   help="Claude's model of the planning session, in a researcher or lab "
                        "project (unset = the installation default)")
    c.add_argument("--planner-effort", default="", metavar="LEVEL",
                   help="Claude's effort level of the planning session (unset = the installation default)")
    c.add_argument("--work-model", default="", metavar="MODEL",
                   help="Claude's model of a work session, in a researcher or lab "
                        "project (unset = the installation default)")
    c.add_argument("--work-effort", default="", metavar="LEVEL",
                   help="Claude's effort level of a work session (unset = the installation default)")
    c.add_argument("--pi-planner-model", dest="pi_planner_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi's model of the planning session, in a researcher or lab "
                        "project (unset = pi's Agent model). "
                        "Needs pi among the agents.")
    c.add_argument("--pi-planner-thinking", dest="pi_planner_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's thinking level of the planning session (unset = pi's Agent model)")
    c.add_argument("--pi-work-model", dest="pi_work_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi's model of a work session, in a researcher or lab "
                        "project (unset = pi's Agent model). "
                        "Needs pi among the agents.")
    c.add_argument("--pi-work-thinking", dest="pi_work_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's thinking level of a work session (unset = pi's Agent model)")
    c.add_argument("--subagents", dest="subagents_switch", default="",
                   choices=("",) + rscore.RESEARCH_SWITCHES["subagents"], metavar="on|off",
                   help="a researcher or lab project's new sessions hand analyses to "
                        "parallel analysts (on) or do them themselves (off) (unset = on)")
    c.add_argument("--checks", dest="checks_switch", default="",
                   choices=("",) + rscore.research_switch_choices("checks"),
                   metavar="off|staged|all|on",
                   help="a researcher project's finding checks (a re-run and an "
                        "independent referee): needed for the findings the agent stages "
                        "(staged), staged and run on every result (all), or not needed (off) "
                        "(unset = staged); a lab project's: run when a session raises a "
                        "finding (on) or not (off) (unset = on)")
    c.add_argument("--planner", dest="planner_switch", default="",
                   choices=("",) + rscore.RESEARCH_SWITCHES["planner"], metavar="on|off",
                   help="a researcher or lab project's work split into work packages, each "
                        "worked on in a session of its own, with a planning session over them "
                        "(on), or one session at the project's top (off) (unset = off)")
    c.add_argument("--status-bar", dest="status_bar", action=argparse.BooleanOptionalAction,
                   default=True,
                   help="RS's status bar under the prompt of the project container's "
                        "agents (default on)")
    c.add_argument("--block-account-links", dest="block_account_links",
                   action=argparse.BooleanOptionalAction, default=True,
                   help="block the project container's Claude from the links to the "
                        "operator's Anthropic account: claude.ai connectors, Remote "
                        "Control, Claude in Chrome and claude.ai artifacts (default "
                        "on)")
    _add_harness_args(c, "project")
    c.add_argument("--dev-repo", dest="dev_repo", metavar="REPO",
                   help="REQUIRED with a dev workflow (--workflow dev): the name "
                        "of a repo added via `research dev repo add` — the agent "
                        "fork is cloned into the project workspace at create")
    c.add_argument("--dev-branch", dest="dev_branch", metavar="BRANCH",
                   default="",
                   help="(dev workflow) base branch the agent works: it is "
                        "cloned, named in the agent's instructions, and targeted "
                        "by its pull requests. Defaults to the repo's default "
                        "branch. Must already exist.")
    c.add_argument("--import-from", dest="import_from", metavar="PROJECT",
                   default="",
                   help="(lab workflow) start the new project from a stopped "
                        "researcher project's research: its workspace is copied "
                        "into the new one, every file at the place it had there, "
                        "and its research is imported into the new project's "
                        "record. The new project "
                        "starts signed out like any other; entries the import "
                        "could not place are finished from the project's "
                        "terminal after signing in (its Research tab says how). "
                        "PROJECT itself is not changed and must stay stopped "
                        "while it is copied.")
    c.set_defaults(func=cmd_project_create)

    a = proj_sub.add_parser("attach", help="docker exec + byobu attach")
    a.add_argument("name")
    a.set_defaults(func=cmd_project_attach)

    ls = proj_sub.add_parser("list", help="list all projects")
    ls.set_defaults(func=cmd_project_list)

    st = proj_sub.add_parser("status", help="show project status")
    st.add_argument("name")
    st.set_defaults(func=cmd_project_status)

    for op in ("stop", "start"):
        sp = proj_sub.add_parser(op, help=f"{op} the supervisor")
        g = sp.add_mutually_exclusive_group(required=True)
        g.add_argument("name", nargs="?")
        g.add_argument("--all", action="store_true")
        sp.set_defaults(func=(cmd_project_stop if op == "stop" else cmd_project_start))

    d = proj_sub.add_parser(
        "destroy", help="remove one or more projects (container + volume + network)")
    d.add_argument("names", nargs="+", metavar="name",
                   help="one or more project names")
    d.set_defaults(func=cmd_project_destroy)

    u = proj_sub.add_parser(
        "update",
        help="push edited code into a project; preserves workspace + creds",
        description="Recreates the supervisor container (rm + create + start; "
                    "the only safe shape on sysbox), preserving workspace, "
                    "creds, network, SSH port, env, mounts, memory/CPU limits. "
                    "Without --rebuild, edited supervisor-baked files (cli/, "
                    "container/supervisor/*, container/analysis/CLAUDE.md.template, "
                    "agent/entrypoint.supervisor.sh) are docker-cp'd into the "
                    "freshly-created container before its first start. With "
                    "--rebuild, all three images are rebuilt first and the "
                    "new container comes from the rebuilt image.",
    )
    u.add_argument("name")
    u.add_argument("--rebuild", action="store_true",
                   help="rebuild images first (required for Dockerfile / "
                        "mcp-proxy / worker-image changes)")
    u.add_argument("--enable", metavar="IDS", action="append",
                   help=f"comma-separated tokens to enable (the flag may "
                        f"also be repeated). Matched by "
                        f"name against services ({','.join(KNOWN_SERVICES)}) "
                        f"and workers ({','.join(sorted(role_mcp.ROLE_IMAGES))}). "
                        f"Anything else is treated as a service id.")
    u.add_argument("--role-mcp-upstream", metavar="ROLE=CSV",
                   action="append",
                   help="repeatable: pin an explicit upstream list for a "
                        "worker activated via `--enable <role>` "
                        "(see `project create --help` for full semantics).")
    u.add_argument("--disable", metavar="IDS", action="append",
                   help="comma-separated service ids (the flag may also be "
                        "repeated) to disable "
                        "(supervisor is always-on and cannot be "
                        "disabled), plus worker services to disable "
                        "for this project.")
    u.add_argument("--agent", dest="agents", action="append", metavar="AGENT",
                   help="repeatable: ADD an agent to a sandbox-dind project's "
                        f"set ({', '.join(rscore.KNOWN_AGENTS)}); applied live "
                        "(no recreate) when nothing else changes.")
    u.add_argument("--remove-agent", dest="remove_agents", action="append", metavar="AGENT",
                   choices=rscore.KNOWN_AGENTS,
                   help="repeatable: REMOVE an agent from a sandbox-dind project's "
                        "own container (restarts the project; its login and settings "
                        "are kept for a later re-add)")
    # Agent model/effort. Unset = LEAVE UNCHANGED (not "reset to the default").
    # A worker-only change touches no container at all; a role-only change re-runs
    # just the role containers; the agent's own model is written into its settings
    # file (no restart) on a current image.
    _add_model_flags(u, unset_note="unset = leave unchanged")
    # The finding referee of a researcher project (update only: at
    # create it takes the installation's default). Read at each referee run.
    u.add_argument("--referee-model", default="", metavar="MODEL",
                   help="model of the finding referee under Claude, in a "
                        "researcher or lab project (unset = leave unchanged)")
    u.add_argument("--referee-effort", default="", metavar="LEVEL",
                   help="effort level of the finding referee (unset = leave unchanged)")
    # A lab project's editor: written into its record, read at each editor
    # run, no restart.
    u.add_argument("--editor-model", default="", metavar="MODEL",
                   help="model of the editor under Claude, in a lab project "
                        "(unset = leave unchanged)")
    u.add_argument("--editor-effort", default="", metavar="LEVEL",
                   help="effort level of the editor (unset = leave unchanged)")
    # The helper roles of a researcher project (update only, like
    # the referee): written into each helper's definition, no restart.
    u.add_argument("--analyst-model", default="", metavar="MODEL",
                   help="model of Claude's analyst helper, in a researcher or lab "
                        "project (unset = leave unchanged)")
    u.add_argument("--analyst-effort", default="", metavar="LEVEL",
                   help="effort level of Claude's analyst helper (unset = leave unchanged)")
    u.add_argument("--surveyor-model", default="", metavar="MODEL",
                   help="model of Claude's surveyor helper, in a researcher or lab "
                        "project (unset = leave unchanged)")
    u.add_argument("--surveyor-effort", default="", metavar="LEVEL",
                   help="effort level of Claude's surveyor helper (unset = leave unchanged)")
    u.add_argument("--pi-referee-model", dest="pi_referee_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of the finding referee under pi, in a researcher or lab "
                        "project (unset = leave unchanged; --reset pi_referee_model = "
                        "the Agent model)")
    u.add_argument("--pi-referee-thinking", dest="pi_referee_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of the finding referee under pi "
                        "(unset = leave unchanged)")
    u.add_argument("--pi-editor-model", dest="pi_editor_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of the editor under pi, in a lab project "
                        "(unset = leave unchanged; --reset pi_editor_model = "
                        "the Agent model)")
    u.add_argument("--pi-editor-thinking", dest="pi_editor_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of the editor under pi "
                        "(unset = leave unchanged)")
    u.add_argument("--pi-analyst-model", dest="pi_analyst_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="model of pi's analyst helper, in a researcher or lab project "
                        "(unset = leave unchanged; --reset pi_analyst_model = "
                        "the Agent model)")
    u.add_argument("--pi-analyst-thinking", dest="pi_analyst_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="thinking level of pi's analyst helper (unset = leave unchanged)")
    # The session roles of a researcher project with its planner
    # on: the planning session and a work session (their skills /rs-plan and
    # /rs-work and their shortcuts claude-plan, claude-work, pi-plan, pi-work).
    u.add_argument("--planner-model", default="", metavar="MODEL",
                   help="Claude's model of the planning session, in a researcher or lab "
                        "project (unset = leave unchanged)")
    u.add_argument("--planner-effort", default="", metavar="LEVEL",
                   help="Claude's effort level of the planning session (unset = leave unchanged)")
    u.add_argument("--work-model", default="", metavar="MODEL",
                   help="Claude's model of a work session, in a researcher or lab "
                        "project (unset = leave unchanged)")
    u.add_argument("--work-effort", default="", metavar="LEVEL",
                   help="Claude's effort level of a work session (unset = leave unchanged)")
    u.add_argument("--pi-planner-model", dest="pi_planner_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi's model of the planning session, in a researcher or lab "
                        "project (unset = leave unchanged; --reset pi_planner_model = pi's Agent model). "
                        "Needs pi among the agents.")
    u.add_argument("--pi-planner-thinking", dest="pi_planner_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's thinking level of the planning session (unset = leave unchanged)")
    u.add_argument("--pi-work-model", dest="pi_work_model", default="",
                   metavar="PROVIDER/MODEL",
                   help="pi's model of a work session, in a researcher or lab "
                        "project (unset = leave unchanged; --reset pi_work_model = pi's Agent model). "
                        "Needs pi among the agents.")
    u.add_argument("--pi-work-thinking", dest="pi_work_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's thinking level of a work session (unset = leave unchanged)")
    u.add_argument("--subagents", dest="subagents_switch", default="",
                   choices=("",) + rscore.RESEARCH_SWITCHES["subagents"], metavar="on|off",
                   help="what a researcher or lab project's new sessions start with: "
                        "analysts on or off (unset = leave unchanged; on its own, with "
                        "--checks; running sessions keep theirs)")
    u.add_argument("--checks", dest="checks_switch", default="",
                   choices=("",) + rscore.research_switch_choices("checks"),
                   metavar="off|staged|all|on",
                   help="what a researcher or lab project's new sessions start with: "
                        "finding checks off, staged or all (a researcher project), on or off "
                        "(a lab project) (unset = leave unchanged; on its own, with "
                        "--subagents; running sessions keep theirs)")
    u.add_argument("--planner", dest="planner_switch", default="",
                   choices=("",) + rscore.RESEARCH_SWITCHES["planner"], metavar="on|off",
                   help="a researcher or lab project's work packages: on, or off (refused "
                        "while a package is open) (unset = leave unchanged; on its own, with "
                        "--subagents and --checks)")
    u.add_argument("--pi-model", dest="pi_model", default="", metavar="PROVIDER/MODEL",
                   help="pi's starting model (written into pi's settings)")
    u.add_argument("--pi-thinking", dest="pi_thinking", default="",
                   choices=("",) + rscore.PI_THINKING_LEVELS, metavar="LEVEL",
                   help="pi's starting thinking level")
    u.add_argument("--status-bar", dest="status_bar", action=argparse.BooleanOptionalAction,
                   default=None,
                   help="turn RS's status bar in the project container's agents on or "
                        "off (a running project only; on its own)")
    u.add_argument("--block-account-links", dest="block_account_links",
                   action=argparse.BooleanOptionalAction, default=None,
                   help="block or allow the project container's Claude's links to the "
                        "operator's Anthropic account (claude.ai connectors, Remote "
                        "Control, Claude in Chrome, claude.ai artifacts) for Claude "
                        "sessions started afterwards; a stopped project gets it at "
                        "its next start (on its own)")
    u.add_argument("--egress", dest="egress", default=None, choices=("open", "locked"),
                   help="switch the project's egress at once, running or stopped; "
                        "switching to locked cuts its open connections (on its own)")
    _add_harness_args(u, "project")
    u.add_argument("--reset", action="append", metavar="FIELD",
                   choices=rscore.UPDATE_RESETTABLE,
                   help="repeatable: put a field back to its default "
                        f"({', '.join(rscore.UPDATE_RESETTABLE)})")
    u.set_defaults(func=cmd_project_update)

    uc = proj_sub.add_parser(
        "update-agent",
        help="re-stage the host agent dist into a running project (no image "
             "rebuild); newly-spawned containers pick up the new version. "
             "Pull a new version first with `research agent pull`/`refresh`.")
    uc.add_argument("name")
    uc.add_argument("--agent", dest="agents", action="append",
                    choices=rscore.KNOWN_AGENTS,
                    help="repeatable: ADD this agent to the project's set "
                         "(sandbox-dind only); omitted = re-stage the current set")
    uc.set_defaults(func=cmd_project_update_agent)

    sh = proj_sub.add_parser("ssh", help="print SSH connection info")
    sh.add_argument("name")
    sh.set_defaults(func=cmd_project_ssh)

    pm = proj_sub.add_parser("mcp",
                             help="per-project MCP allowlist (list / allow / deny / sync)")
    pm_sub = pm.add_subparsers(dest="mcp_action", required=True)

    pml = pm_sub.add_parser("list",
                            help="show every MCP allowed for the project, "
                                 "with kind / enabled / running / reachable / description")
    pml.add_argument("project")
    pml.add_argument("--json", action="store_true")
    pml.set_defaults(func=cmd_project_mcp_list)

    pma = pm_sub.add_parser("allow",
                            help="grant the project access to one or more registered MCPs "
                                 "(per-MCP failures warn + skip; supervisor reload runs once)")
    pma.add_argument("project")
    pma.add_argument("mcp", nargs="+")
    pma.set_defaults(func=cmd_project_mcp_allow)

    pmd = pm_sub.add_parser("deny",
                            help="revoke the project's access to one or more allowed MCPs")
    pmd.add_argument("project")
    pmd.add_argument("mcp", nargs="+")
    pmd.set_defaults(func=cmd_project_mcp_deny)

    pms = pm_sub.add_parser("sync",
                            help="reconcile the project's allowlist against the registry: "
                                 "add every newly-enabled MCP, remove any that are no longer "
                                 "enabled or have been deregistered")
    pms.add_argument("project")
    pms.set_defaults(func=cmd_project_mcp_sync)

    # ----- Role-MCP lifecycle (B.0) --------------------------------------
    rm = proj_sub.add_parser(
        "worker",
        help="per-project worker lifecycle (enable / disable / list / "
             "status). Workers are pipeline-side agents: the role-MCP "
             "services workers call via the proxy, plus (in `list`) the "
             "ephemeral analysis containers the supervisor spawns.",
    )
    rm_sub = rm.add_subparsers(dest="role_action", required=True)

    rme = rm_sub.add_parser("enable",
                            help="bring up a worker service container in the "
                                 "supervisor's inner dockerd")
    rme.add_argument("project")
    rme.add_argument("role",
                     help="worker service name (e.g. echo-mcp, wrangler, "
                          "websearcher) — see `research worker list`.")
    rme_src = rme.add_mutually_exclusive_group()
    rme_src.add_argument("--upstream",
                         help="comma-separated upstream MCP names the role-"
                              "worker's spawned `claude -p` will see (must "
                              "already be allowed via `project mcp allow`). "
                              "Pins the entry as `upstream_source=explicit` "
                              "so `project mcp sync` leaves it alone. Pass "
                              "an empty string ('') for an explicit no-"
                              "upstreams entry.")
    rme_src.add_argument("--auto", action="store_true",
                         help="(re-)derive the upstream set from the "
                              "registry × allow intersection (MCPs with "
                              "matching `roles`) and mark the entry as "
                              "`upstream_source=auto` so `project mcp sync` "
                              "keeps it current. Use this to flip a pinned "
                              "entry back to auto-derive.")
    rme.add_argument("--memory",
                     help="per-worker-service container memory cap (docker syntax, "
                          "e.g. 4g). Persists in role-mcps.json and survives "
                          "_recreate_supervisor. Default from "
                          "DEFAULT_ROLE_MCP_MEMORY in .env (2g if unset).")
    rme.add_argument("--max-concurrent-calls", type=int,
                     help="daemon-side cap on in-flight send_job calls; "
                          "beyond this the daemon returns an MCP tool "
                          "error with structured concurrency_limit payload "
                          "immediately (no spawn). 0 disables the cap. "
                          "Default from DEFAULT_ROLE_MCP_MAX_CONCURRENT_CALLS "
                          "in .env (3 if unset).")
    rme.set_defaults(func=cmd_project_role_mcp_enable)

    rmd = rm_sub.add_parser("disable",
                            help="stop + remove the worker service container "
                                 "(workspace state under shared/<role> "
                                 "survives)")
    rmd.add_argument("project")
    rmd.add_argument("role")
    rmd.set_defaults(func=cmd_project_role_mcp_disable)

    rmstop = rm_sub.add_parser(
        "stop",
        help="gracefully PARK a running worker service (docker stop, NOT "
             "remove): the role-mcps.json entry is preserved so the worker "
             "stays part of the project and the park survives supervisor "
             "recreate. Refuses if the worker has in-flight send_job calls "
             "unless --force. Contrast `disable`, which removes + "
             "deregisters the worker entirely.")
    rmstop.add_argument("project")
    rmstop.add_argument("role")
    rmstop.add_argument(
        "--force", action="store_true",
        help="stop even with in-flight calls; the in-flight call(s) are lost "
             "and marked failed (daemon_restart_orphan) on next start.")
    rmstop.set_defaults(func=cmd_project_worker_stop)

    rmstart = rm_sub.add_parser(
        "start",
        help="restart a PARKED worker service (see `worker stop`). Respawns "
             "the container against its preserved entry (same upstreams, IP, "
             "caps) and clears the parked flag.")
    rmstart.add_argument("project")
    rmstart.add_argument("role")
    rmstart.set_defaults(func=cmd_project_worker_start)

    rml = rm_sub.add_parser("list",
                            help="show worker services (running state + "
                                 "upstreams) AND, with --instances would be "
                                 "implicit, the spawned analysis containers "
                                 "in every state; works supervisor up or down")
    rml.add_argument("project")
    rml.add_argument("--json", action="store_true")
    rml.set_defaults(func=cmd_project_worker_list)

    rms = rm_sub.add_parser("status",
                            help="deep-print one worker service's container "
                                 "state, watermarks, and per-caller call "
                                 "counts")
    rms.add_argument("project")
    rms.add_argument("role")
    rms.add_argument("--json", action="store_true")
    rms.set_defaults(func=cmd_project_role_mcp_status)

    # ----- MCP registry (Stage 2.1) -------------------------------------
    mcp = sub.add_parser("mcp", help="MCP registry operations")
    mcp_sub = mcp.add_subparsers(dest="subcommand", required=True)

    a = mcp_sub.add_parser("add", help="register an MCP in the host registry")
    a.add_argument("name")
    a.add_argument("--kind", choices=("external", "shared"), required=True)
    a.add_argument("--transport", choices=("http", "sse"), default="http")
    a.add_argument("--host", metavar="HOST:PORT",
                   help="(external) HOST:PORT the supervisor reaches the MCP at "
                        "(use host.docker.internal:<port> for a service on the docker host)")
    a.add_argument("--header", action="append", default=[],
                   metavar="K=V",
                   help="(external) HTTP header to inject (repeatable)")
    a.add_argument("--image",
                   help="(shared) docker image of the MCP server")
    a.add_argument("--port", type=int,
                   help="(shared) port the MCP listens on inside its container")
    a.add_argument("--env", action="append", default=[],
                   metavar="K=V",
                   help="(shared) env var passed to the MCP container (repeatable)")
    a.add_argument("--path", default=mcp_registry.DEFAULT_PATH,
                   help=f"upstream URL path the MCP listens on "
                        f"(default {mcp_registry.DEFAULT_PATH!r}, the SDK convention)")
    a.add_argument("--description",
                   help="PI-authored project-level intent for what this MCP "
                        "gives access to (e.g. 'parsed event aggregates'); "
                        "propagates into per-project allowlists and into each "
                        "worker's CLAUDE.md when granted")
    a.add_argument("--roles", metavar="CSV",
                   help=f"comma-separated role-MCP affinities — declares "
                        f"that this MCP serves the named role-MCP(s) as an "
                        f"upstream. Used by `--enable <role>` (sugar for "
                        f"`project worker enable`) and `project mcp sync` "
                        f"to auto-wire the per-project upstream set. Known "
                        f"roles: "
                        f"{','.join(sorted(role_mcp.ROLE_IMAGES)) or '(none)'}")
    a.set_defaults(func=cmd_mcp_add)

    md_d = mcp_sub.add_parser("describe",
                              help="set or clear an MCP's description")
    md_d.add_argument("name")
    g = md_d.add_mutually_exclusive_group(required=True)
    g.add_argument("text", nargs="?", help="new description text")
    g.add_argument("--clear", action="store_true",
                   help="remove the existing description")
    md_d.set_defaults(func=cmd_mcp_describe)

    sr = mcp_sub.add_parser("set-workers",
                            help="replace an MCP's worker affinities — which "
                                 "worker services auto-wire this MCP as an "
                                 "upstream (comma-separated; empty CSV clears)")
    sr.add_argument("name")
    sr.add_argument("csv", help="comma-separated worker service names, or "
                                "empty string to clear")
    sr.set_defaults(func=cmd_mcp_set_roles)

    ml = mcp_sub.add_parser("list", help="list registered MCPs")
    ml.add_argument("--json", action="store_true")
    ml.set_defaults(func=cmd_mcp_list)

    mr = mcp_sub.add_parser("remove", help="remove MCP from registry (and stop its container)")
    mr.add_argument("name")
    mr.add_argument("--force", action="store_true",
                    help="remove even if projects currently allow it (Stage 2.2 state)")
    mr.set_defaults(func=cmd_mcp_remove)

    me = mcp_sub.add_parser("enable",
                            help="mark an MCP as enabled (required for `project mcp allow`; "
                                 "shared MCPs auto-start on `research start`)")
    me.add_argument("name")
    me.set_defaults(func=cmd_mcp_enable)

    md = mcp_sub.add_parser("disable",
                            help="clear the enabled flag, deny from every project that "
                                 "currently allows it (a failed deny is named in a "
                                 "warning), and (if shared and running) stop "
                                 "the container")
    md.add_argument("name")
    md.add_argument("--keep-projects", action="store_true",
                    help="leave per-project allowlists untouched; project workers "
                         "keep the stale wiring until you `project mcp deny` or "
                         "`project mcp sync` them yourself")
    md.set_defaults(func=cmd_mcp_disable)

    msp = mcp_sub.add_parser("start", help="(shared) start MCP containers (defaults to all enabled)")
    msp.add_argument("name", nargs="?",
                     help="MCP name; omit to start every enabled shared MCP")
    msp.set_defaults(func=cmd_mcp_start)

    mst = mcp_sub.add_parser("stop", help="(shared) stop MCP containers (defaults to all running)")
    mst.add_argument("name", nargs="?",
                     help="MCP name; omit to stop every running shared MCP")
    mst.set_defaults(func=cmd_mcp_stop)

    mts = mcp_sub.add_parser("test", help="probe reachability of MCPs (defaults to every registered MCP)")
    mts.add_argument("name", nargs="?",
                     help="MCP name; omit to test every registered MCP")
    mts.set_defaults(func=cmd_mcp_test)

    # ----- the MCP gateway's server list ---------------------------------
    msv = mcp_sub.add_parser(
        "server", help="the shared MCP gateway's servers (the Services → MCP tab's list)")
    msv_sub = msv.add_subparsers(dest="server_command", required=True)

    def _mcp_header_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--header", action="append", metavar="NAME=VALUE",
                       help="a secret request header the gateway adds (repeatable)")
        p.add_argument("--header-stdin", action="append", metavar="NAME",
                       help="a secret header whose value is one line read from "
                            "stdin, so it stays out of the shell history (repeatable)")

    msl = msv_sub.add_parser("list", help="list the gateway's servers (secrets by name only)")
    msl.add_argument("--json", action="store_true")
    msl.set_defaults(func=cmd_mcp_server_list)

    def _mcp_run_flags(p: argparse.ArgumentParser, *, add: bool) -> None:
        p.add_argument("--arg", action="append", metavar="ARG",
                       help="(a server RS runs) an argument given to the server after "
                            "its image (repeatable, in order)"
                            + ("" if add else "; replaces the arguments"))
        p.add_argument("--port", type=int, default=None,
                       help="(a server RS runs) the port it serves MCP on "
                            "(streamable HTTP)")
        p.add_argument("--path", default=None,
                       help="(a server RS runs) the path it serves MCP on"
                            + (" (default: /mcp)" if add else ""))
        p.add_argument("--data", default=None, metavar="PATH",
                       help="(a server RS runs) a folder inside the server kept "
                            "across restarts (a docker volume RS makes)")
        p.add_argument("--setting", action="append", metavar="NAME=VALUE",
                       help="(a server RS runs) an environment setting that is NOT "
                            "secret (repeatable)")
        p.add_argument("--secret-stdin", action="append", metavar="NAME",
                       help="(a server RS runs) a secret environment setting whose "
                            "value is one line read from stdin, after the "
                            "--header-stdin lines (repeatable)")
        p.add_argument("--destination", action="append", metavar="HOST:PORT[/udp]",
                       help="(a server RS runs) a host:port it may reach, any host and port "
                            "(repeatable"
                            + ("" if add else "; replaces the destinations") + ")")

    msa = msv_sub.add_parser("add", help="add a server at an http:// or https:// address "
                                         "(--url), or one RS runs from a container "
                                         "image (--image) or a package (--package)")
    msa.add_argument("name")
    msa.add_argument("--url", default=None, metavar="URL")
    msa.add_argument("--image", default=None, metavar="REF",
                     help="run the server from this container image (pinned by "
                          "content digest at add)")
    msa.add_argument("--package", default=None, metavar="npm:NAME@VERSION|pypi:NAME==VERSION",
                     help="run the server from this npm or PyPI package, at this one "
                          "exact version (installed once, served on RS's own port)")
    msa.add_argument("--command", default=None, metavar="CMD",
                     help="(with --package) the program the package installs; it must "
                          "speak MCP over stdio")
    msa.add_argument("--description", default=None)
    _mcp_header_flags(msa)
    _mcp_run_flags(msa, add=True)
    msa.set_defaults(func=cmd_mcp_server_add, no_args=False, no_data=False,
                     no_destinations=False, remove_setting=None)

    mse = msv_sub.add_parser("edit", help="change a server; what is not given stays as it is")
    mse.add_argument("name")
    mse.add_argument("--url", default=None, metavar="URL")
    mse.add_argument("--image", default=None, help=argparse.SUPPRESS)
    mse.add_argument("--package", default=None, metavar="npm:NAME@VERSION|pypi:NAME==VERSION",
                     help="(a server RS runs from a package) the same package at another "
                          "exact version, installed again before the server moves to it")
    mse.add_argument("--command", default=None, metavar="CMD",
                     help="(a server RS runs from a package) the program to run")
    mse.add_argument("--description", default=None)
    _mcp_header_flags(mse)
    mse.add_argument("--remove-header", action="append", metavar="NAME",
                     help="drop a secret header (repeatable)")
    _mcp_run_flags(mse, add=False)
    mse.add_argument("--no-args", action="store_true",
                     help="(a server RS runs) give it no arguments")
    mse.add_argument("--no-data", action="store_true",
                     help="(a server RS runs) mount no data folder (the volume is "
                          "kept until the server is removed)")
    mse.add_argument("--no-destinations", action="store_true",
                     help="(a server RS runs) allow it no destination")
    mse.add_argument("--remove-setting", action="append", metavar="NAME",
                     help="(a server RS runs) drop a setting (repeatable)")
    mse.set_defaults(func=cmd_mcp_server_edit)

    for verb, fn, text in (
            ("start", cmd_mcp_server_start, "start a server RS runs (and bring it back "
                                            "with every research start from now on)"),
            ("stop", cmd_mcp_server_stop, "stop a server RS runs (research start leaves "
                                          "it stopped until its start)"),
            ("restart", cmd_mcp_server_restart, "re-create a server RS runs on its "
                                                "saved settings"),
            ("update", cmd_mcp_server_update, "fetch a server's image again, pin the "
                                              "digest it now names and re-create it (a "
                                              "package server: install its version "
                                              "again)"),
            ("logs", cmd_mcp_server_logs, f"the last {rscore.MCP_RUN_LOG_LINES} lines "
                                          "of a server RS runs (it may print its own "
                                          "secrets there)")):
        mrv = msv_sub.add_parser(verb, help=text)
        mrv.add_argument("name")
        mrv.set_defaults(func=fn)

    msr = msv_sub.add_parser("remove", help="take a server off the list")
    msr.add_argument("name")
    msr.set_defaults(func=cmd_mcp_server_remove)

    msx = msv_sub.add_parser(
        "reset", help="replace a DAMAGED server list by an empty one (every "
                      "server and secret on it is discarded); refuses a readable list")
    msx.set_defaults(func=cmd_mcp_server_reset)

    mst = msv_sub.add_parser(
        "test", help="ask a server (default: every server), from the gateway, "
                     "to introduce itself as an MCP server")
    mst.add_argument("name", nargs="?")
    mst.set_defaults(func=cmd_mcp_server_test)

    ald = sub.add_parser("aldine", help="the shared Aldine LaTeX editor (one for the "
                                        "whole installation, offered to agents as the "
                                        "MCP gateway server `aldine`)")
    ald_sub = ald.add_subparsers(dest="subcommand", required=True)
    ald_sub.add_parser("on", help="pull, start and list Aldine on the MCP gateway "
                                  "(also moves it onto the pinned version)"
                       ).set_defaults(func=cmd_aldine_on)
    ald_sub.add_parser("off", help="remove Aldine's containers and gateway entry; "
                                   "its papers are kept").set_defaults(func=cmd_aldine_off)
    als = ald_sub.add_parser("status", help="on/off, containers, version and health")
    als.add_argument("--json", action="store_true")
    als.set_defaults(func=cmd_aldine_status)

    srch = sub.add_parser("search", help="the search service (one for the whole "
                                         "installation, offered to agents as the MCP "
                                         "gateway server `search`)")
    srch_sub = srch.add_subparsers(dest="subcommand", required=True)
    srch_sub.add_parser("on", help="build, start and stage the search service and list "
                                   "it on the MCP gateway").set_defaults(func=cmd_search_on)
    srch_sub.add_parser("off", help="remove the service's container, networks and gateway "
                                    "entry; settings, sign-in and staged images are kept"
                        ).set_defaults(func=cmd_search_off)
    sst = srch_sub.add_parser("status", help="on/off, container, sign-in, images, searches")
    sst.add_argument("--json", action="store_true")
    sst.set_defaults(func=cmd_search_status)
    srch_sub.add_parser("token", help="store the long-lived token `claude setup-token` "
                                      "prints (stdin or hidden prompt, never argv)"
                        ).set_defaults(func=cmd_search_token)
    srch_sub.add_parser("token-clear", help="remove the stored token"
                        ).set_defaults(func=cmd_search_token_clear)
    skey = srch_sub.add_parser("key", help="store a provider's API key (stdin or hidden "
                                           "prompt, never argv), used by every search")
    skey.add_argument("provider", choices=search.PROVIDER_IDS)
    skey.set_defaults(func=cmd_search_key)
    skc = srch_sub.add_parser("key-clear", help="remove a provider's stored API key")
    skc.add_argument("provider", choices=search.PROVIDER_IDS)
    skc.set_defaults(func=cmd_search_key_clear)
    sse = srch_sub.add_parser("settings", help="show the searcher, or change fields of it")
    sse.add_argument("--name")
    sse.add_argument("--model")
    sse.add_argument("--effort", help='an effort level, or "" for none')
    sse.add_argument("--at-once", type=int, dest="at_once")
    sse.add_argument("--contact", help='an email address, or "" for the generic one')
    sse.set_defaults(func=cmd_search_settings)
    srch_sub.add_parser("clear", help="remove every ended search nobody collected"
                        ).set_defaults(func=cmd_search_clear)

    mw = mcp_sub.add_parser(
        "wire", help="give a project's agent, one of its boxes, or a research "
                     "project's analysis workers a set of the gateway's servers "
                     "(available from the agent's next session; a worker gets "
                     "those the supervisor names when it spawns it)")
    mw.add_argument("project")
    mw_who = mw.add_mutually_exclusive_group()
    mw_who.add_argument("--box", default=None, metavar="NAME",
                        help="wire this box instead of the project's own agent")
    mw_who.add_argument("--workers", action="store_true",
                        help="wire a research project's analysis workers instead "
                             "of its own agent")
    mw.add_argument("--set", required=True, metavar="A,B,C",
                    help="the servers it has from now on; '' unwires it")
    mw.set_defaults(func=cmd_mcp_wire)

    mwl = mcp_sub.add_parser("wiring", help="who is wired to which gateway server")
    mwl.add_argument("project", nargs="?")
    mwl.add_argument("--json", action="store_true")
    mwl.set_defaults(func=cmd_mcp_wiring)

    mwr = mcp_sub.add_parser(
        "wiring-reset", help="replace a DAMAGED wiring table by an empty one "
                             "(every project's wiring is discarded)")
    mwr.set_defaults(func=cmd_mcp_wiring_reset)

    # ----- worker catalog (host visibility) -----------------------------
    wk = sub.add_parser(
        "worker",
        help="worker-side agents: catalog of built-in service types "
             "(role-MCPs) the supervisor can run, plus the analysis worker "
             "baseline. Per-project lifecycle is `research project worker`.")
    wk_sub = wk.add_subparsers(dest="subcommand", required=True)
    wkl = wk_sub.add_parser("list", help="list available worker types")
    wkl.add_argument("--json", action="store_true")
    wkl.set_defaults(func=cmd_worker_list)
    wke = wk_sub.add_parser("enable",
                            help="flag a worker service for auto-enable in new "
                                 "projects (like `mcp enable`)")
    wke.add_argument("name")
    wke.set_defaults(func=cmd_worker_default_enable)
    wkd = wk_sub.add_parser("disable",
                            help="clear a worker service's default-enable flag")
    wkd.add_argument("name")
    wkd.set_defaults(func=cmd_worker_default_disable)

    # ----- webui (browser SSH multiplexer) ------------------------------
    wf = sub.add_parser("workflow",
                        help="workflow store catalog (substrate + payload definitions)")
    wf_sub = wf.add_subparsers(dest="subcommand", required=True)
    wfl = wf_sub.add_parser("list", help="list available workflows (built-in + BYO)")
    wfl.add_argument("--json", action="store_true")
    wfl.set_defaults(func=cmd_workflow_list)

    sv = sub.add_parser("services",
                        help="one encrypted backup of every shared service (Gitea, "
                             "Aldine, search, MCP servers), and its restore")
    sv_sub = sv.add_subparsers(dest="subcommand", required=True)
    svb = sv_sub.add_parser("backup",
                            help="write the backup; prompts for a passphrase (reads one "
                                 "line when piped)")
    svb.set_defaults(func=cmd_services_backup)
    svr = sv_sub.add_parser("restore",
                            help="replace the services by a backup, after backing up what "
                                 "is here (destructive)")
    svr.add_argument("file", help="the backup file to restore from")
    svr.add_argument("--only", choices=("gitea",), default="",
                     help="restore Gitea alone and leave the other services as they are")
    svr.set_defaults(func=cmd_services_restore)

    # Dev lane (STAGE_DEV_GITEA S1): shared-gitea repo lifecycle + attachment.
    dv = sub.add_parser("dev",
                        help="dev workflow: shared Gitea repo mirror/fork + "
                             "per-project attachment (ADS-style dev sandbox)")
    dv_sub = dv.add_subparsers(dest="subcommand", required=True)
    dvpw = dv_sub.add_parser("passwd",
                             help="set the sandbox-admin gitea password (the "
                                  "human web-UI sign-in); reads stdin when piped")
    dvpw.set_defaults(func=cmd_dev_passwd)
    dvb = dv_sub.add_parser("board",
                            help="encrypted export of the whole dev Gitea "
                                 "instance (issues, PRs and discussion included)")
    dvb_sub = dvb.add_subparsers(dest="board_action", required=True)
    dvbe = dvb_sub.add_parser("export",
                              help="write an encrypted export to --out; prompts "
                                   "for a passphrase (reads one line when piped)")
    # --out is REQUIRED, not optional: a CLI export must never land on the ONE
    # fixed name the browser path owns. It holds no broker lock, so it would
    # replace the backup the page is describing, silently and from underneath a
    # surface that has no idea it happened. (A restore's safety copy also lives
    # under that directory now, in a `pre-restore/` subdirectory — it cannot
    # collide with the fixed name, which is the property this flag protects.)
    dvbe.add_argument("--out", required=True,
                      help="destination file for the encrypted export")
    dvbe.set_defaults(func=cmd_dev_board_export)
    dvbd = dvb_sub.add_parser("discard",
                              help="remove the resident backup (does not touch "
                                   "a --out file you exported yourself)")
    dvbd.set_defaults(func=cmd_dev_board_discard)
    dvbi = dvb_sub.add_parser("import",
                              help="restore the whole gitea instance from an "
                                   "encrypted backup (stops gitea; destructive)")
    dvbi.add_argument("file", help="the encrypted backup file to restore from")
    dvbi.add_argument("--no-safety-export", action="store_true",
                      help="skip backing up the current instance first (it is "
                           "the only rollback a failed restore has)")
    dvbi.set_defaults(func=cmd_dev_board_import)
    dvr = dv_sub.add_parser("repo", help="mirror/fork lifecycle for a repo")
    dvr_sub = dvr.add_subparsers(dest="repo_action", required=True)
    dvra = dvr_sub.add_parser("add", help="mirror a GitHub repo (consumer forks are minted per dev project/box)")
    dvra.add_argument("url", help="https://github.com/<owner>/<repo> URL")
    dvra.add_argument("--private", action="store_true",
                      help="private source: prompts for a per-repo GitHub PAT "
                           "(reads stdin when piped; prefer a read-only "
                           "fine-grained PAT). RS stores no PAT — gitea keeps it "
                           "in its own per-repo mirror config; to change it "
                           "later, remove the repo and re-add it.")
    dvra.set_defaults(func=cmd_dev_repo_add)
    dvrr = dvr_sub.add_parser("remove", help="delete mirror + fork + agent user + token")
    dvrr.add_argument("repo")
    dvrr.set_defaults(func=cmd_dev_repo_remove)
    dvrl = dvr_sub.add_parser("list", help="list dev repos")
    dvrl.set_defaults(func=cmd_dev_repo_list)
    dvrf = dvr_sub.add_parser(
        "fetch",
        help="show/hide a repo on the webui's rs-fetch lists — the CLI twin of "
             "the Services page's Repos tab. Display only: a hidden repo is "
             "still fetchable by name")
    dvrf.add_argument("repo")
    dvrf.add_argument("state", choices=["on", "off"],
                      help="on = shown on the rs-fetch lists (the default for "
                           "every repo); off = hidden")
    dvrf.set_defaults(func=cmd_dev_repo_fetch)
    dvi = dv_sub.add_parser(
        "image", help="a repo's built image on the local shelf, waiting to be "
                      "published")
    dvi_sub = dvi.add_subparsers(dest="image_action", required=True)
    dvis = dvi_sub.add_parser("show", help="show the repo's built image")
    dvis.add_argument("repo")
    dvis.set_defaults(func=cmd_dev_image_show)
    dvib = dvi_sub.add_parser(
        "build", help="build the repo's image from what GitHub has now; it "
                      "replaces the repo's previous built image",
        description="Build the repo's image from what GitHub has now; it "
                    "replaces the repo's previous built image. The build sees "
                    "the commit's files as an archive of the repository: "
                    "submodule contents, Git LFS objects and paths marked "
                    "export-ignore are not in it.")
    dvib.add_argument("repo")
    dvib.add_argument("--ref", default="",
                      help="branch or tag to build (default: the default branch)")
    dvib.add_argument("--dockerfile", default="",
                      help="the Dockerfile's path in the repository (default: "
                           "the path used last time, else Dockerfile)")
    dvib.set_defaults(func=cmd_dev_image_build)
    dvid = dvi_sub.add_parser("discard", help="remove the repo's built image")
    dvid.add_argument("repo")
    dvid.set_defaults(func=cmd_dev_image_discard)
    dvrv = dv_sub.add_parser("reviews",
                             help="list every recorded review verdict, newest "
                                  "first (the ledger; no gitea needed)")
    dvrv.set_defaults(func=cmd_dev_reviews)
    dva = dv_sub.add_parser("attach",
                            help="attach a dev repo to a project (agent fork "
                                 "wiring; fetch access is universal already)")
    dva.add_argument("project")
    dva.add_argument("--repo", required=True, help="dev repo NAME the project works")
    dva.set_defaults(func=cmd_dev_attach)
    dvd = dv_sub.add_parser("detach", help="disconnect a project from rs-gitea")
    dvd.add_argument("project")
    dvd.add_argument("--repo", default=None,
                     help="detach only this repo's entry (default: all of the project)")
    dvd.set_defaults(func=cmd_dev_detach)
    dvs = dv_sub.add_parser("sync", help="trigger a mirror sync from GitHub")
    dvs.add_argument("repo")
    dvs.set_defaults(func=cmd_dev_sync)
    dvfk = dv_sub.add_parser(
        "fork",
        help="consumer-fork controls (per-consumer forks)")
    dvfk_sub = dvfk.add_subparsers(dest="fork_cmd", required=True)
    dvfkl = dvfk_sub.add_parser(
        "list", help="list each repo's consumer forks + the active marker")
    dvfkl.set_defaults(func=cmd_dev_fork_list)
    dvfka = dvfk_sub.add_parser(
        "set-active",
        help="set a repo's GLOBAL active fork (steers PR reads, rs-fetch and "
             "reviews) — the CLI twin of the Services page's dropdown")
    dvfka.add_argument("repo")
    dvfka.add_argument("user", help="a live consumer fork's gitea username")
    dvfka.set_defaults(func=cmd_dev_fork_set_active)
    dvfkp = dvfk_sub.add_parser(
        "purge",
        help="delete a RETIRED agent identity (its gitea user + every fork it "
             "owns) to free its name — the CLI twin of the Services page's "
             "retired-identity control, and the only way to reach one that no "
             "longer has a fork")
    dvfkp.add_argument("user", help="a retired consumer's gitea username "
                                    "(agent-<project>[.<box>])")
    dvfkp.set_defaults(func=cmd_dev_fork_purge)
    dvge = dv_sub.add_parser(
        "gitea-enable",
        help="enable the shared Gitea backend (create if absent, else resume) — "
             "the CLI twin of the webui Services → Gitea Enable button")
    dvge.set_defaults(func=cmd_dev_gitea_enable)
    dvgu = dv_sub.add_parser(
        "gitea-upgrade",
        help="upgrade the shared Gitea to the release this software ships, "
             "keeping the old one until it is discarded — the CLI twin of the "
             "webui Services → Gitea Upgrade button")
    dvgu.set_defaults(func=cmd_dev_gitea_upgrade)
    dvgd = dv_sub.add_parser(
        "gitea-discard-previous",
        help="delete the Gitea release kept after an upgrade (its container, "
             "data and pre-upgrade backup)")
    dvgd.add_argument("--yes", action="store_true", help="do not ask first")
    dvgd.set_defaults(func=cmd_dev_gitea_discard_previous)
    dvgr = dv_sub.add_parser(
        "gitea-rollback",
        help="go back from an upgrade to the Gitea release kept beside it, "
             "deleting everything written since — the CLI twin of the webui "
             "Services → Gitea Go back button")
    dvgr.add_argument("--yes", action="store_true", help="do not ask first")
    dvgr.set_defaults(func=cmd_dev_gitea_rollback)
    dvrt = dv_sub.add_parser(
        "reviewer-token",
        help="store the dedicated reviewer account's long-lived setup-token "
             "(mint it first with `claude setup-token`; one-time setup, "
             "stdin or hidden prompt)")
    dvrt.set_defaults(func=cmd_dev_reviewer_token)
    dvrv = dv_sub.add_parser(
        "review",
        help="review a PR or a single commit in the ephemeral sandboxed "
             "reviewer (advisory; verdict -> host ledger + the Services "
             "page)")
    dvrv.add_argument("repo", help="dev repo NAME (reviews its ACTIVE consumer fork)")
    dvrv.add_argument("--pr", type=int, help="PR number to review")
    dvrv.add_argument("--commit",
                      help="full commit sha to review (exactly one of "
                           "--pr/--commit)")
    dvrv.set_defaults(func=cmd_dev_review)

    ag = sub.add_parser("agent",
                        help="host-cached agent dists (claude, …) deployed into "
                             "boxes at boot via cp, not baked")
    ag_sub = ag.add_subparsers(dest="subcommand", required=True)
    agp = ag_sub.add_parser("pull",
                            help="build + cache the versions.env-pinned agent dist")
    agp.add_argument("--agent", default=rscore.DEFAULT_AGENT, choices=list(rscore.KNOWN_AGENTS))
    agp.set_defaults(func=cmd_agent_pull)
    ags = ag_sub.add_parser("show", help="list cached agent dists + versions")
    ags.set_defaults(func=cmd_agent_show)
    agr = ag_sub.add_parser("refresh",
                            help="check upstream; offer to bump the pin + re-pull")
    agr.add_argument("--agent", default=rscore.DEFAULT_AGENT, choices=list(rscore.KNOWN_AGENTS))
    agr.add_argument("--yes", action="store_true", help="skip the confirm prompt")
    agr.set_defaults(func=cmd_agent_refresh)

    ed = sub.add_parser("editor",
                        help="host-cached code-server (the Editor tab) deployed "
                             "into interactive containers at boot via cp, not baked")
    ed_sub = ed.add_subparsers(dest="subcommand", required=True)
    edp = ed_sub.add_parser("pull",
                            help="build + cache the versions.env-pinned editor dist")
    edp.set_defaults(func=cmd_editor_pull)
    eds = ed_sub.add_parser("show", help="show the cached editor dist + versions")
    eds.set_defaults(func=cmd_editor_show)
    edr = ed_sub.add_parser("refresh",
                            help="check upstream; offer to bump the pin + re-pull")
    edr.add_argument("--yes", action="store_true", help="skip the confirm prompt")
    edr.set_defaults(func=cmd_editor_refresh)

    rd = sub.add_parser("reader",
                        help="host-cached mobile artifact reader (the Reader tab) — "
                             "nbconvert + markdown dist deployed into reader-enabled "
                             "supervisors at boot via cp, not baked")
    rd_sub = rd.add_subparsers(dest="subcommand", required=True)
    rdp = rd_sub.add_parser("pull",
                            help="build + cache the versions.env-pinned reader dist")
    rdp.set_defaults(func=cmd_reader_pull)
    rds = rd_sub.add_parser("show", help="show the cached reader dist + versions")
    rds.set_defaults(func=cmd_reader_show)
    rdr = rd_sub.add_parser("refresh",
                            help="check upstream nbconvert; offer to bump the pin + re-pull")
    rdr.add_argument("--yes", action="store_true", help="skip the confirm prompt")
    rdr.set_defaults(func=cmd_reader_refresh)

    nd = sub.add_parser("node",
                        help="host-cached node runtime SEED for node-based workflows "
                             "— cp'd into a box once, then detached (no refresh lane)")
    nd_sub = nd.add_subparsers(dest="subcommand", required=True)
    ndp = nd_sub.add_parser("pull",
                            help="fetch + cache the versions.env-pinned node seed")
    ndp.set_defaults(func=cmd_node_pull)
    nds = nd_sub.add_parser("show", help="show the cached node seed + version")
    nds.set_defaults(func=cmd_node_show)

    ap = sub.add_parser(
        "app",
        help="versions of the apps RS's own project and box types install "
             "(OpenKnowledge); projects and boxes follow at their next start")
    ap_sub = ap.add_subparsers(dest="subcommand", required=True)
    app_names = [s["name"] for s in rscore.APP_PINS.values()]
    apc = ap_sub.add_parser("check", help="npm's latest release beside the version in effect")
    apc.add_argument("app", choices=app_names)
    apc.set_defaults(func=cmd_app_check)
    app_ = ap_sub.add_parser("pull",
                             help="download the app at the version in effect into "
                                  "~/.research-sandbox/<app>-dist")
    app_.add_argument("app", choices=app_names)
    app_.set_defaults(func=cmd_app_pull)
    apr = ap_sub.add_parser("refresh",
                            help="move the app's version to npm's latest (never down), "
                                 "in versions.local.env")
    apr.add_argument("app", choices=app_names)
    apr.set_defaults(func=cmd_app_refresh)

    st = sub.add_parser(
        "settings",
        help="show or change host settings (the webui's Host → "
             "Defaults)")
    st.set_defaults(func=cmd_settings)
    st_sub = st.add_subparsers(dest="settings_action")
    stp = st_sub.add_parser(
        "pids-limit",
        help="the task limit (threads + processes) of every project container; "
             f"default {rscore.PROJECT_PIDS_LIMIT_DEFAULT}. Each project picks "
             "a change up at its next start")
    stp.add_argument("value", metavar="N|default",
                     help=f"a whole number from 1 to {rscore.PROJECT_PIDS_LIMIT_MAX}, "
                          "or 'default'")
    stp.set_defaults(func=cmd_settings)
    sta = st_sub.add_parser(
        "release-min-age",
        help="the hold on new releases: while set, Refresh moves the downloads it "
             "manages only to releases published at least N days ago, and the pi, "
             "OpenKnowledge and reader downloads take only dependencies that old; "
             "off by default")
    sta.add_argument("value", metavar="DAYS|default",
                     help=f"a whole number of days from 1 to {rscore.RELEASE_MIN_AGE_DAYS_MAX}, "
                          "or 'default' (off)")
    sta.set_defaults(func=cmd_settings)

    sty = sub.add_parser(
        "style",
        help="your own writing styles, beside RS's (the webui's Host → Writing styles); "
             "a change reaches each project and box at its next start")
    sty_sub = sty.add_subparsers(dest="style_action", required=True)
    sty_sub.add_parser("list", help="list every writing style, RS's and yours"
                       ).set_defaults(func=cmd_style_list)
    sts = sty_sub.add_parser("set", help="add one of your own writing styles, or replace it")
    sts.add_argument("name", help="lowercase words joined by single hyphens")
    sts.add_argument("--description", required=True,
                     help="one line saying what the style does")
    sts.add_argument("--file", required=True, metavar="PATH",
                     help="the file holding the style's text, the agent's instructions "
                          "(- reads standard input)")
    sts.set_defaults(func=cmd_style_set)
    str_ = sty_sub.add_parser("remove", help="remove one of your own writing styles "
                                             "(refused while a project or box is set to it)")
    str_.add_argument("name")
    str_.set_defaults(func=cmd_style_remove)

    wu = sub.add_parser("webui", help="manage the optional browser UI container")
    wu_sub = wu.add_subparsers(dest="webui_action", required=True)

    wus = wu_sub.add_parser("start",
                            help="start the webui (builds image if missing)")
    wus.add_argument("--bind",
                     help="host IP to bind to (default 127.0.0.1; a LAN or tailnet "
                          "address exposes it beyond this host; never 0.0.0.0; "
                          "updates .env, regenerates TLS cert SAN)")
    wus.add_argument("--port",
                     help="host port to bind to (default 7777; updates .env). "
                          "Container always listens on 7777 internally")
    wus.add_argument("--rebuild", action="store_true",
                     help="rebuild the webui image and recreate the container "
                          "(use after editing webui/server.py, app.js, etc.)")
    wus.set_defaults(func=cmd_webui)

    wup = wu_sub.add_parser("stop", help="remove the webui container")
    wup.set_defaults(func=cmd_webui)

    wut = wu_sub.add_parser("status", help="show webui status")
    wut.set_defaults(func=cmd_webui)

    wui = wu_sub.add_parser(
        "import",
        help="print the base64 import string the SPA's add-project form auto-fills from",
    )
    wui.add_argument("project", nargs="?",
                     help="project name; omit to list every project that has SSH info")
    wui.set_defaults(func=cmd_webui)

    wct = wu_sub.add_parser(
        "cert-tailscale",
        help="replace the self-signed cert with a Tailscale-issued "
             "Let's Encrypt cert (fixes browser ServiceWorker / webview)",
        description="Auto-detects the host's tailnet FQDN, runs "
                    "`tailscale cert <fqdn>`, stages the resulting "
                    "cert+key into the rs-webui-tls volume, and recreates "
                    "the webui container so the new cert takes effect. "
                    "Requires HTTPS enabled in your tailnet's admin UI "
                    "(login.tailscale.com/admin/dns) and either sudo or "
                    "`sudo tailscale up --operator=$USER` set once.",
    )
    wct.set_defaults(func=cmd_webui)

    return p


def main() -> None:
    try:
        load_config()
    except rscore.ValidationError as e:
        # A refused .env value (e.g. a SANDBOX_DNS entry that is not a public
        # IPv4 address) is one line, before anything is touched, on every verb.
        die(str(e))
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
