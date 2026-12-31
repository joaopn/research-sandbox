# The body of rs-role: run one of RS's helper roles on the agent chosen for it, as
# a real subagent of that agent, and print its final report. RS's harness
# installer writes it to ~/.local/bin/rs-role, only when a role has a chosen
# agent, as a shebang, the lines setting
#   ROLE_AGENTS         {"doer": "claude", "pi", "switched" or "", "checker": ...}: the
#                       roles this project has (also analyst and surveyor)
#   ROLE_CLAUDE_MODELS  the Claude model each role names ("" = none: the
#                       subagents' model in Claude's settings)
#   TRACKING            1 in a project with a tracking service (a lab project)
# and then this text.
#
#   rs-role [--on <claude|pi>] <role> <brief file>
#
# ("-" as the file: the brief on stdin.) --on runs the role once on the named
# agent, whatever the project's choice is; the session does that only when the
# user said so.
#
# The role gets what it gets when a session of that agent launches it: its own
# definition there (text, model, tools), RS's part for the role and the
# project's instruction file. stdout is the report and nothing else, with exit
# status 0; anything else is one reason on stderr and another status. Stopping
# it (a signal, or nobody left to read its output) stops the agent too.
import ctypes
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

AGENT_NAMES = {"claude": "Claude Code", "pi": "pi"}
PI_HOME = "~/.local/share/pi-agent/agent"      # unless PI_CODING_AGENT_DIR
# Tells a lab project's tracking service whose helper the role is, as
# <runtime>:<session id>:<role> (LAUNCHED_FOR in its service.py).
TRACK_FOR = "RS_TRACK_FOR"
# Where the installer keeps each agent's own definition of a role whose chosen
# agent is the other one: no session of that agent reads these.
CLAUDE_KEPT_ROLES = "~/.claude/rs/role-agents"          # <role>.json
PI_KEPT_ROLES = "~/.local/share/pi-agent/rs/role-agents"        # <role>.md
# Claude Code starts a subagent only from a session, so a small session does
# nothing but the launch. It runs on this model, unless the role names no model
# of its own: where Claude's settings carry no subagents' model either, the role
# runs on the session's, so the session keeps Claude Code's default.
CLAUDE_LAUNCHER_MODEL = "haiku"
# That session's environment. Without a screen Claude Code ends a background
# subagent some minutes after the session's own last answer; 0 is its word for no
# such limit. And in a researcher project the memory's hooks take any session of
# Claude Code for one that talks with the user: they would consolidate the
# journal, or take a work package, at its start, and journal a session's end
# after it. Under rs-memory's mark for its own runs they do nothing, and
# rs-memory still answers the role's reads.
CLAUDE_SESSION_ENV = {"CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0", "RS_MEMORY_CONSOLIDATING": "1"}
# How long a stopped agent may take to end by itself before it is killed. When
# pi runs this command it kills it 2 seconds after asking it to stop, and the
# agent must be gone by then, so this stays under that.
STOP_GRACE_S = 1
STOP_POLL_S = 0.05
PR_SET_CHILD_SUBREAPER = 36     # linux/prctl.h
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# The frame pi-subagents puts around what it hands an external command: the
# agent file's text (RS's has none) and its own note on how a pi child asks its
# parent a question, which no other agent can do, then the brief.
PI_STDIN_HEAD, PI_STDIN_TASK = "<System instructions>\n", "\n\n<Task>\n"
# How the two agents say that a model does not exist or cannot be used here.
NO_MODEL_RE = re.compile(r"issue with the selected model|^Model .* not found|^Unknown subagent model")
# The files of a run's temporary folder: the launch a hook hands Claude Code,
# the mark that it was handed over, what subagents ended with, and the agent's
# own error output.
LAUNCH, LAUNCHED, STOPS, ERRORS = RUN_FILES = ("launch", "launched", "stops", "stderr")


class Failed(Exception):
    """The role gave no report; the text says why and what the user can do."""


class BadCall(Failed):
    """No agent was started: the fault is in the call or in what it hands over."""


class Stopped(BaseException):
    """A signal, or a closed stdout."""


# -- processes --------------------------------------------------------------

def on_stop_signals(action):
    for s in STOP_SIGNALS:
        signal.signal(s, action)


def stopped(num, _frame):
    on_stop_signals(signal.SIG_IGN)
    raise Stopped(num)


def descendants():
    """Every live process below this one."""
    children = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as fh:
                state, ppid = fh.read().rpartition(b")")[2].split()[:2]
        except (OSError, ValueError):
            continue
        if state != b"Z":
            children.setdefault(int(ppid), []).append(int(name))
    found, todo = [], [os.getpid()]
    while todo:
        below = children.get(todo.pop(), [])
        found += below
        todo += below
    return found


def reap():
    try:
        while os.waitpid(-1, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        pass


def stop_all():
    """End everything this command started. pi runs a role in a process of its
    own session; as the subreaper this process stays its ancestor whatever
    dies in between."""
    def send(sig):
        for pid in descendants():
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
    send(signal.SIGTERM)
    deadline = time.monotonic() + STOP_GRACE_S
    while descendants():
        if time.monotonic() >= deadline:
            send(signal.SIGKILL)
        time.sleep(STOP_POLL_S)
        reap()


def end(proc):
    """The report is in: let the agent's session end. Only the session: what
    the role left running on purpose stays, as under any session."""
    if proc.stdin:
        proc.stdin.close()
    else:
        proc.terminate()
    try:
        proc.wait(STOP_GRACE_S)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def start(argv, folder, stdin, env):
    with open(os.path.join(folder, ERRORS), "wb") as err:
        return subprocess.Popen(argv, stdin=stdin, stdout=subprocess.PIPE, stderr=err, env=env)


def last_error(folder):
    """The last line the agent wrote to its error output, or ""."""
    with open(os.path.join(folder, ERRORS), encoding="utf-8", errors="replace") as fh:
        lines = fh.read().split("\n")
    return next((x.strip() for x in reversed(lines) if x.strip()), "")


def events(proc):
    """The agent's JSON lines as they come; Stopped once nobody reads our
    output any more."""
    poll = select.poll()
    poll.register(proc.stdout, select.POLLIN)
    poll.register(1, 0)
    rest = b""
    while True:
        ready = dict(poll.poll())
        if ready.get(1, 0) & (select.POLLERR | select.POLLHUP):
            raise Stopped(signal.SIGPIPE)
        if proc.stdout.fileno() not in ready:
            continue
        data = proc.stdout.read1()
        if not data:
            return
        *lines, rest = (rest + data).split(b"\n")
        for line in lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def agent_env():
    """This environment without the marks of a surrounding session; a sign-in
    token among them is the user's and stays."""
    return {k: v for k, v in os.environ.items()
            if (not k.startswith("CLAUDE_CODE_") or k == "CLAUDE_CODE_OAUTH_TOKEN")
            and k not in ("CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT",
                          "PI_SUBAGENT_PARENT_SESSION", "PI_SESSION_ID", "PI_SESSION_FILE")}


def launching_session(role):
    """The session that runs this command, as <runtime>:<id>. pi's shell gives
    a command its session's id; the command of an agent file gets it as the
    parent's."""
    claude = os.environ.get("CLAUDE_CODE_SESSION_ID")
    pi = os.environ.get("PI_SUBAGENT_PARENT_SESSION") or os.environ.get("PI_SESSION_ID")
    if bool(claude) == bool(pi):
        raise BadCall(f"cannot tell which session launches the {role}: "
                      "ask a session of Claude Code or pi to launch it")
    return f"claude:{claude}" if claude else f"pi:{pi}"


def not_signed_in(agent, role):
    return Failed(f"{AGENT_NAMES[agent]} is not signed in here, and the {role} runs on it: open a "
                  f"terminal tab, start `{agent}`, sign in with /login, then launch the {role} again")


def run_failed(agent, role, why):
    if NO_MODEL_RE.search(why):
        return Failed(f"{AGENT_NAMES[agent]} has no usable model for the {role}: open a terminal tab, "
                      f"start `{agent}` and choose one with /model, or change the {role}'s model in the "
                      f"project's settings. It said: {why}")
    return Failed(f"the {role}'s run on {AGENT_NAMES[agent]} failed: {why}")


# -- pi ---------------------------------------------------------------------

def run_pi(exe, role, brief, folder, kept):
    """pi-subagents' own /run command, in a pi session without a screen: it
    launches the subagent with no model in between."""
    message = f"/run {role} {brief}"
    if re.search(r" --(bg|fork)\s*$", message):
        # /run takes these words at the very end for its own flags.
        message = message.rstrip() + "\n\n(End of the brief.)"
    # In the background, as a session of pi's launches a role: pi ends a /run in
    # the foreground after 30 minutes, whatever deadline the role's file sets.
    message += " --bg"
    # Any value but "1" in PI_SUBAGENT_CHILD keeps this session out of two of
    # RS's records: the sidebar's activity, and a lab project's sessions
    # (rs-track.ts knows it by this very value).
    # --no-tools is this session's only (the role has its own): a notice about
    # the run can wake its model, which must not act on the role's work.
    # A session folder of its own among pi's: the role's log is kept and its use
    # counted like any other's, and the user's next `pi -c` does not continue
    # this session.
    sessions = os.path.join(os.path.expanduser(os.environ.get("PI_CODING_AGENT_DIR") or PI_HOME),
                            "sessions", "rs-role")
    env = {**agent_env(), "PI_SUBAGENT_CHILD": "rs-role"}
    if kept:
        # pi's agent file of the role is then this command, which has the role's
        # name as an alias only; an agent of that very name goes first.
        env["PI_SUBAGENT_EXTRA_AGENT_DIRS"] = os.path.expanduser(PI_KEPT_ROLES)
    proc = start([exe, "--mode", "rpc", "--no-tools", "--session-dir", sessions], folder, subprocess.PIPE, env)

    def send(command):
        proc.stdin.write(json.dumps(command).encode() + b"\n")
        proc.stdin.flush()

    launches = 0        # /run's messages: one when it starts, one with the run's id
    status = ""         # the file in which pi keeps the run's state and result
    notice = ""
    send({"id": "models", "type": "get_available_models"})
    for e in events(proc):
        m = e.get("message") if isinstance(e.get("message"), dict) else {}
        if e.get("type") == "response" and e.get("id") == "models":
            if not (e.get("data") or {}).get("models"):
                raise not_signed_in("pi", role)
            send({"id": "run", "type": "prompt", "message": message})
        elif e.get("type") == "response" and e.get("id") == "run":
            if not e.get("success") or not launches:
                raise Failed(f"pi did not launch the {role}: "
                             f"{e.get('error') or notice or 'it does not know the /run command'}")
        elif e.get("type") == "extension_ui_request" and e.get("notifyType") == "error":
            notice = e.get("message")
        elif e.get("type") != "message_end":
            continue
        elif m.get("customType") == "subagent-slash-result":
            launches += 1
            if launches == 2:
                result = m["details"]["result"]
                if not result["details"].get("asyncDir"):
                    raise run_failed("pi", role, result["content"][0]["text"])
                status = os.path.join(result["details"]["asyncDir"], "status.json")
        elif status and (m.get("customType") == "subagent-notify"
                         or m.get("customType") == "subagent-incremental-child-notify"
                         and m["details"]["outcome"] != "completed"):
            # The run's end. A role that failed is told of twice, first by the
            # second of these; each wakes this session's model.
            return pi_report(role, status, proc)
    raise run_failed("pi", role, f"pi ended before the report. {last_error(folder)}")


def pi_report(role, status, proc):
    with open(status, encoding="utf-8") as fh:
        run = json.load(fh)
    end(proc)       # before the notice gives its model a turn
    flow = run["workflow"]
    if run["state"] != "complete":
        # The role's own error is its last step in the trace.
        raise run_failed("pi", role, (flow.get("trace") or [{}])[-1].get("error") or run.get("error"))
    return flow["value"]["results"][0].get("finalOutput")


# -- Claude Code ------------------------------------------------------------

def run_claude(exe, role, brief, folder, kept):
    """A small headless session launches the role once. Hooks put the exact
    brief in and take the report out, so neither passes through its model."""
    with open(os.path.join(folder, LAUNCH), "w", encoding="utf-8") as fh:
        json.dump({"description": role, "subagent_type": role, "prompt": brief,
                   "run_in_background": False}, fh)
    hook = [{"type": "command", "command": shlex.join(
        [sys.executable, "-I", os.path.abspath(__file__), "--hook", folder])}]
    settings = {"hooks": {"PreToolUse": [{"matcher": "Agent|Task|SendMessage", "hooks": hook}],
                          "SubagentStop": [{"hooks": hook}]}}
    model = ["--model", CLAUDE_LAUNCHER_MODEL] if ROLE_CLAUDE_MODELS[role] else []
    own = ["--agents", os.path.expanduser(f"{CLAUDE_KEPT_ROLES}/{role}.json")] if kept else []
    proc = start([exe, "-p", *model, *own, "--settings", json.dumps(settings),
                  "--output-format", "stream-json", "--verbose",
                  f'Launch the `{role}` agent once with the Agent tool (description "{role}", prompt '
                  '"brief"); set no model. A hook puts the real brief in. When it returns, answer '
                  'with the single word done. Do nothing else.'],
                 folder, subprocess.DEVNULL, {**agent_env(), **CLAUDE_SESSION_ENV})
    child = None                # the role's id
    said = ""
    for e in events(proc):
        kind = e.get("subtype") if e.get("type") == "system" else e.get("type")
        if e.get("error") == "authentication_failed":
            raise not_signed_in("claude", role)
        if kind == "task_started" and e.get("subagent_type") and not child:
            child = e["task_id"]
        elif kind == "task_notification" and child and e.get("task_id") == child:
            # The role's end. The launch's own answer can come at once instead:
            # a definition can say that the role always runs in the background.
            if e.get("status") != "completed":
                raise run_failed("claude", role, e.get("summary") or e.get("status"))
            end(proc)
            return claude_report(folder, child)
        elif kind == "result":
            said = e.get("result") or said
    raise run_failed("claude", role, said or last_error(folder))


def claude_report(folder, child):
    report = None
    with open(os.path.join(folder, STOPS), encoding="utf-8") as fh:
        for line in fh:
            stop = json.loads(line)
            if stop["agent_id"] == child:
                report = stop["last_assistant_message"]
    return report


def hook(folder):
    """Called by that session's hooks, with the event on stdin."""
    e = json.load(sys.stdin)
    if e["hook_event_name"] == "SubagentStop":
        with open(os.path.join(folder, STOPS), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({k: e.get(k) for k in ("agent_id", "last_assistant_message")}) + "\n")
    elif not e.get("agent_id"):     # else it is the role's own call
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **decide(e, folder)}}))


def decide(e, folder):
    """The session's first launch, and only that one, goes through, as the
    launch this command was asked for."""
    try:
        if e["tool_name"] == "SendMessage":
            raise FileExistsError
        os.close(os.open(os.path.join(folder, LAUNCHED), os.O_CREAT | os.O_EXCL, 0o600))
        with open(os.path.join(folder, LAUNCH), encoding="utf-8") as fh:
            return {"permissionDecision": "allow", "updatedInput": json.load(fh)}
    except FileExistsError:
        why = "The one launch was made. Answer done."
    except OSError as err:
        why = f"The brief cannot be read ({err}). Answer failed."
    return {"permissionDecision": "deny", "permissionDecisionReason": why}


# -- the command ------------------------------------------------------------

def next_step(role, agent):
    """What the session that ran this command does when the role's chosen agent
    could not run it: the rule of its instructions (mode_text in install.sh, the
    researcher's and the lab's text), in the same words, where it reads it."""
    # Only a session of the other agent comes here: one of the chosen agent has
    # the role as its own subagent.
    other, how = {"claude": ("pi", "with the same brief; leave out the bash tool's `timeout`, which would end the role"),
                  "pi": ("claude", "as a background command with the same brief")}[agent]
    return (f"Tell the user this error and ask whether to run the {role} once on {AGENT_NAMES[other]}; only on "
            f"the user's yes, run `rs-role --on {other} {role} <file>` {how}.")


def read_brief(source):
    try:
        if source == "-":
            text = sys.stdin.buffer.read().decode("utf-8")
            if text.startswith(PI_STDIN_HEAD) and PI_STDIN_TASK in text:
                text = text.partition(PI_STDIN_TASK)[2]
        else:
            with open(source, "rb") as fh:
                text = fh.read().decode("utf-8")
    except OSError as e:
        raise BadCall(f"cannot read the brief {source}: {e.strerror}")
    except UnicodeDecodeError:
        raise BadCall(f"the brief {source} is not UTF-8 text")
    if not text.strip():
        raise BadCall("the brief is empty")
    return text


def run_role(role, source, agent):
    if not agent:
        raise BadCall(f"no agent is chosen for the {role} in this project: launch it as a subagent of "
                      "your own session")
    if (role, agent) == ("surveyor", "pi"):
        # pi would find rs-role's own file for the role, and run it on Claude Code.
        raise BadCall("pi has no surveyor: it runs on Claude Code only")
    brief = read_brief(source)
    exe = shutil.which(agent, path=os.path.expanduser("~/.local/bin") + os.pathsep
                       + os.environ.get("PATH", ""))
    if not exe:
        raise Failed(f"{AGENT_NAMES[agent]} is not installed here, and the {role} runs on it: add it to "
                     f"this project, or change the {role}'s agent in the project's settings")
    ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    folder = tempfile.mkdtemp(prefix="rs-role-")
    report = None
    try:
        on_stop_signals(stopped)
        report = {"claude": run_claude, "pi": run_pi}[agent](exe, role, brief, folder,
                                                           kept=ROLE_AGENTS[role] not in ("", agent))
    finally:
        on_stop_signals(signal.SIG_IGN)
        if report is None:
            stop_all()
        for name in RUN_FILES:
            try:
                os.unlink(os.path.join(folder, name))
            except FileNotFoundError:
                pass
        os.rmdir(folder)
    if not (report or "").strip():
        raise Failed(f"the {role}'s run on {AGENT_NAMES[agent]} ended without a report")
    return report


def main(argv):
    if len(argv) == 3 and argv[1] == "--hook":
        hook(argv[2])
        return 0
    on = None
    if len(argv) == 5 and argv[1] == "--on" and argv[2] in AGENT_NAMES:
        on = argv[2]
        del argv[1:3]
    if len(argv) != 3 or argv[1] not in ROLE_AGENTS:
        print(f"usage: rs-role [--on <claude|pi>] <{'|'.join(ROLE_AGENTS)}> <brief file>   (- for a brief on stdin)",
              file=sys.stderr)
        return 2
    try:
        role = argv[1]
        agent = on or ROLE_AGENTS[role]
        if TRACKING or agent == "switched":
            session = launching_session(role)
            if TRACKING:
                os.environ[TRACK_FOR] = f"{session}:{role}"
            if agent == "switched":
                agent = "pi" if session.startswith("claude:") else "claude"
        report = run_role(role, argv[2], agent)
        sys.stdout.buffer.write(report.rstrip("\n").encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()
    except Stopped as e:
        return 128 + e.args[0]
    except Exception as e:
        print(f"rs-role: {e}" if isinstance(e, Failed) else
              f"rs-role: the {argv[1]} gave no report, unexpected error: {e!r}", file=sys.stderr)
        # pi has no surveyor to offer.
        if not on and argv[1] != "surveyor" and not isinstance(e, BadCall):
            print(next_step(role, agent), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
