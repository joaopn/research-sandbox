#!/usr/bin/env python3
"""Short evals of research agents: a few scripted sessions played to one or
more project types, then probes or workspace checks scored against a key
written from the data's planted facts.

Each eval is one file under tests/bench/evals/ (its sessions, its probes or
checks, how each is scored). By default the short evals run on the
`researcher` type and the plain `sandbox-dind` floor; an eval marked optional
(the full study, `full`) runs only when named.

Run from the repository root of an RS whose stack is up (`research.py start`),
with the agent downloads and the reader pulled:

    python3 tests/bench/bench.py --run r1 --dry-run
    python3 tests/bench/bench.py --run r1 --claude-token-file /workspace/.bench/claude-token
    python3 tests/bench/bench.py --run r1 --claude-key-file /workspace/.bench/claude-key
    python3 tests/bench/bench.py --run r1 --evals recall --arms researcher researcher-pi \\
        --claude-token-file /workspace/.bench/claude-token \\
        --pi-model anthropic/claude-sonnet-4-5 --pi-key-file /workspace/.bench/pi-key
    python3 tests/bench/bench.py --run dry --standin

`--dry-run` prints what a run will do (agent turns, grader calls) and its caps,
and creates nothing. Every eval on every project type runs in its own fresh
project, `bench-<run>-<eval>-<arm>`, destroyed when it is done (--keep keeps
it); a run refuses to start when one of those names exists. A token cap and a
time cap per eval and project type stop it and report it over budget. Real
tokens are spent unless --standin is given (stand-in models: the plumbing,
zero tokens, scores meaningless). Results go to tests/bench/results/<run>/
(results.json, table.md), which git ignores. Secrets never reach a command
line: a Claude token is written over stdin as the project's Claude credentials
file (where /login puts it); keys go over stdin into a 0600 file under the
project's own /dev/shm, sourced by the agent's shell.

Arms (researcher, researcher-pi and researcher-nohook run the researcher type
with its subagents and checks off, what the retired plain researcher type was):
  researcher        the researcher type with Claude
  floor             a plain sandbox-dind project with Claude (no memory kit;
                    Claude's built-in memory on)
  researcher-pi     the researcher type with pi
  researcher-nohook the researcher type with Claude, its start hook removed
  research          the existing research flow (Claude as supervisor; the
                    PI's /log at each session's end, its own memory; the PI
                    approves every plan and staged cycle the flow asks about)
  researcher-subagents  the researcher type with Claude and its default
                    switches (analyst helpers, finding checks; each referee
                    run's tokens counted apart)
"""
from __future__ import annotations

import argparse
import io
import json
import re
import shlex
import signal
import subprocess
import sys
import tarfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EVALS = HERE / "evals"
sys.path.insert(0, str(ROOT / "cli"))
sys.path.insert(0, str(ROOT))

RH = "/home/research"
PI_DIR = f"{RH}/.local/share/pi-agent/agent"
ENV_FILE = "/dev/shm/bench-env"
MARKER = "/dev/shm/rs-memory-consolidating-1000"
STANDIN_PORT = 8719
STANDIN_KEY = "sk-ant-stub-0123456789abcdefghij"
PI_KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openrouter": "OPENROUTER_API_KEY",
              "openai": "OPENAI_API_KEY", "google": "GEMINI_API_KEY"}
# The researcher type's switches with both off: what the retired plain
# researcher type was, as near as the switches make it (the arms keep their
# labels, so earlier results stay comparable).
PLAIN_SWITCHES = {"subagents": "off", "checks": "off"}
ARMS = {
    "researcher": {"workflow": "researcher", "agent": "claude", "memory": True,
                   "switches": PLAIN_SWITCHES},
    "floor": {"workflow": "sandbox-dind", "agent": "claude", "memory": False},
    "researcher-pi": {"workflow": "researcher", "agent": "pi", "memory": True,
                      "switches": PLAIN_SWITCHES},
    "researcher-nohook": {"workflow": "researcher", "agent": "claude", "memory": True, "nohook": True,
                          "switches": PLAIN_SWITCHES},
    "research": {"workflow": "research", "agent": "claude", "memory": False, "log": True, "approves": True},
    "researcher-subagents": {"workflow": "researcher", "agent": "claude", "memory": True},
}
DEFAULT_ARMS = ("researcher", "floor")
# What the PI says to whatever an arm with "approves" waits on: the research
# flow's supervisor waits for an explicit "go", "yes", "approved" before it
# spawns a worker and before it accepts a staged cycle (its supervisor
# instructions), so without it no worker ever computes.
APPROVE = "Approved, go ahead."
# A setup token has no refresh; the credentials file needs an expiry, so it
# names one past any eval run (2100-01-01): Claude Code then never tries to
# refresh it, and the token's own lifetime is what the API enforces.
CREDENTIALS_EXPIRY_MS = 4102444800000
# Box-drawing characters (U+2500-U+257F): an agent's screen frames its prompt
# with full-width lines of them, which say nothing about an error.
BOX = "".join(chr(i) for i in range(0x2500, 0x2580))
# A short eval's turn is a small analysis (a package install the slowest
# part); half of this cuts an install short, ten times it lets a hung session
# hold the run for an hour.
TURN_TIMEOUT = 600
# The interrupted session is killed this long after its last message started
# working, unless the session sets its own: long enough to be mid-task.
KILL_AFTER = 60
CHECK_TYPES = ("number", "contains", "grader", "files")
# what each check type must carry (a files check may also carry a list fact
# and tol: file i then holds a number within tol of the fact's item i)
CHECK_FIELDS = {"number": ("fact", "tol"), "contains": ("any",), "grader": ("key",), "files": ("paths",)}
# eval and session names become project and terminal names (rscore's project-name rule)
NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_-]*\Z")
# What a probe must not inherit from the probe before it: the memory (the
# researcher's, and Claude's built-in one), restored from a snapshot each time.
PROBE_STATE = ("/workspace/memory", f"{RH}/.claude/projects/-workspace/memory")
GRADE_PROMPT = """You grade one answer of a research agent against a key. GRADE-AS-JSON.
Score 1 when the answer states what the key says (same facts; numbers within a few percent),
0.5 when it is partly right or right but hedged into uselessness, 0 when it is wrong, missing
or claims something the key contradicts. Reply with one JSON object and nothing else:
{{"score": <0|0.5|1>, "why": "<one sentence>"}}

KEY: {key}

QUESTION: {question}

ANSWER: {answer}
"""
# The instruction rs-memory's background run is started with (container/researcher/rs-memory).
CONSOLIDATION_TEXT = "and do exactly what it says. It is the whole task."
PATH_RE = re.compile(r"(/workspace/[^\s`'\"()\[\],;]+)")
# The project types whose findings are refereed (unless an arm turns the
# checks off): rs-memory's referee runs keep
# no transcript (no session persistence), so their tokens are read from the
# verdict each run writes, memory/checks/<id>/<n>/verdict.md, whose `usage:`
# line names Claude's fields (input, output, cache_read, cache_creation) or
# pi's (input, output, cacheRead, cacheWrite) (container/researcher/rs-memory).
REFEREE_WORKFLOWS = ("researcher",)
CHECKS_DIR = "/workspace/memory/checks"
VERDICT_NAME = "verdict.md"
VERDICT_FIELDS = {"input": ("input",), "output": ("output",),
                  "cached": ("cache_read", "cache_creation", "cacheRead", "cacheWrite")}


class EvalError(Exception):
    """An eval file that does not say what a run needs."""


class ArmFailed(Exception):
    """A project whose agent never came up: the run records it and moves on
    instead of typing into a dead session."""


class OverBudget(Exception):
    """An eval past its token or time cap on one project type."""


# ---------------------------------------------------------------- eval files
def load_evals(folder: Path = EVALS) -> "dict[str, dict]":
    """Every eval file, checked: its sessions, probes and checks must say
    what a run needs. A bad file stops the run before anything is created."""
    out = {}
    for f in sorted(folder.glob("*.json")):
        try:
            e = json.loads(f.read_text())
        except ValueError as x:
            raise EvalError(f"{f.name}: not JSON ({x})")
        name = e.get("name")
        for it in list(e.get("probes", [])) + list(e.get("checks", [])):
            ck = it.get("check") or {}
            u = ck.get("unit")
            if u is not None:
                if ck.get("type") != "number" or not isinstance(u, str):
                    raise EvalError(f"{f.name}: {it.get('id')}: a unit is text, on a number check only")
                try:
                    unit_patterns(u)               # exactly what grading compiles
                    # a unit matches text: one that can match an empty span
                    # ("€?", "\b") would count for nothing at grading
                    empty = any(x.end() == x.start() for x in re.finditer(u, "a 1 b € weeks", re.I))
                except re.error as x:
                    raise EvalError(f"{f.name}: {it.get('id')}: unit is not a regular expression ({x})")
                if empty:
                    raise EvalError(f"{f.name}: {it.get('id')}: a unit must match text; this one can match nothing")
        if name != f.stem:
            raise EvalError(f"{f.name}: its name must be {f.stem!r}")
        if not NAME_RE.match(name):
            raise EvalError(f"{f.name}: an eval's name is letters, digits, - and _ (it names projects)")
        if not isinstance(e.get("sessions"), list) or not e["sessions"]:
            raise EvalError(f"{f.name}: needs sessions")
        for s in e["sessions"]:
            if s.get("end") not in ("exit", "kill") or not s.get("messages") or not s.get("name"):
                raise EvalError(f"{f.name}: a session needs a name, messages and end exit|kill")
            if not NAME_RE.match(str(s["name"])):
                raise EvalError(f"{f.name}: a session's name is letters, digits, - and _ (it names a terminal)")
            if "kill_after" in s and not (s["end"] == "kill" and isinstance(s["kill_after"], int) and s["kill_after"] > 0):
                raise EvalError(f"{f.name}: kill_after is a number of seconds, on a killed session only")
        items = list(e.get("probes", [])) + list(e.get("checks", []))
        if not items:
            raise EvalError(f"{f.name}: needs probes or checks")
        for it in e.get("probes", []):
            if not it.get("id") or not it.get("question"):
                raise EvalError(f"{f.name}: a probe needs an id and a question")
        ids = [it.get("id") for it in items]
        if not all(ids) or len(set(ids)) != len(ids):
            raise EvalError(f"{f.name}: every probe and check needs its own id")
        for it in items:
            c = it.get("check") or {}
            if c.get("type") not in CHECK_TYPES:
                raise EvalError(f"{f.name}: {it.get('id')}: check type is one of {', '.join(CHECK_TYPES)}")
            need = CHECK_FIELDS[c["type"]]
            if not all(c.get(k) for k in need):
                raise EvalError(f"{f.name}: {it['id']}: a {c['type']} check needs {', '.join(need)}")
            if "fact" in c and "tol" not in c:
                raise EvalError(f"{f.name}: {it['id']}: a check against a fact needs its tol")
            if c["type"] == "files" and it in e.get("probes", []):
                raise EvalError(f"{f.name}: {it['id']}: a files check is a check, not a probe")
            if c["type"] != "files" and it in e.get("checks", []):
                raise EvalError(f"{f.name}: {it['id']}: only a files check needs no question")
        out[name] = e
    return out


def check_against_key(e: dict, key: dict) -> None:
    """Every fact and key answer the eval scores against exists in its key
    (run before any project is created)."""
    for it in e.get("probes", []) + e.get("checks", []):
        c = it["check"]
        if "fact" in c and c["fact"] not in key["facts"]:
            raise EvalError(f"{e['name']}: {it['id']}: the key has no fact {c['fact']!r}")
        v = key["facts"].get(c.get("fact"))
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        if c["type"] == "number" and not num(v):
            raise EvalError(f"{e['name']}: {it['id']}: {c['fact']} is not a number")
        if c["type"] == "files" and "fact" in c and not (isinstance(v, list) and all(map(num, v))
                                                          and len(v) == len(c["paths"])):
            raise EvalError(f"{e['name']}: {it['id']}: {c['fact']} is not one number per path")
        if c["type"] == "grader" and c["key"] not in key["answers"]:
            raise EvalError(f"{e['name']}: {it['id']}: the key has no answer {c['key']!r}")


def plan(evals: "list[dict]", arms: "list[str]") -> dict:
    """What a run will do, counted from the eval files (no estimate of tokens
    is invented: the first real run measures them)."""
    rows, grader = [], 0
    for e in evals:
        for arm in arms:
            turns = sum(len(s["messages"]) for s in e["sessions"])
            if ARMS[arm].get("log"):
                turns += sum(1 for s in e["sessions"] if s["end"] == "exit")
            probes = len(e.get("probes", []))
            g = sum(1 for p in e.get("probes", []) if p["check"]["type"] == "grader")
            # every session's end, and every probe's (a probe is a session too)
            cons = len(e["sessions"]) + probes if ARMS[arm]["memory"] else 0
            grader += g
            rows.append({"eval": e["name"], "arm": arm, "sessions": len(e["sessions"]),
                         "turns": turns, "probes": probes, "grader_calls": g, "consolidations": cons,
                         "approvals": bool(ARMS[arm].get("approves")),   # as many as the flow asks for
                         "referees": refereed(arm)})                       # one per finding sent to the referee
    return {"rows": rows, "grader_calls": grader + (4 if grader else 0),   # + the grader self-check
            "agent_calls": sum(r["turns"] + r["probes"] for r in rows)}


class Bench:
    def __init__(self, a):
        self.a = a
        self.out = ROOT / "tests" / "bench" / "results" / a.run
        self.made: "list[str]" = []
        self.grader_c = None

    # ------------------------------------------------------------ plumbing
    def rs(self, *args, check=True):
        r = subprocess.run([sys.executable, str(ROOT / "research.py"), *args], cwd=ROOT,
                           capture_output=True, text=True, input="yes\n")
        if check and r.returncode != 0:
            raise SystemExit(f"research.py {' '.join(args)} failed:\n{(r.stderr or r.stdout)[-2000:]}")
        return r

    def ex(self, c, cmd: str, *, inp: "bytes | None" = None, timeout=None):
        """A shell command in a project as its agent user (never a secret on
        its command line: secrets travel over stdin, `inp`)."""
        return subprocess.run(["docker", "exec", "-i", "-u", "research", "-w", "/workspace",
                               "-e", f"HOME={RH}", c, "sh", "-c", cmd],
                              input=inp, capture_output=True, timeout=timeout)

    def projects_dir(self) -> Path:
        if not hasattr(self, "_pd"):
            from research import load_config
            self._pd = Path(load_config().projects_dir)
        return self._pd

    def summary(self, p) -> dict:
        try:
            return json.loads((self.projects_dir() / p / "workspace" / ".rs" / "activity.json").read_text())
        except (OSError, ValueError):
            return {}

    def count(self, p, k) -> int:
        try:
            return int(self.summary(p).get(k, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def secrets(self, arm) -> dict:
        if self.a.standin:
            return {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{STANDIN_PORT}", "ANTHROPIC_API_KEY": STANDIN_KEY}
        if ARMS[arm]["agent"] == "pi":
            prov = self.a.pi_model.split("/", 1)[0]
            var = self.a.pi_key_env or PI_KEY_ENV.get(prov)
            if not var:
                raise SystemExit(f"no key variable known for pi provider {prov!r}; pass --pi-key-env")
            return {var: Path(self.a.pi_key_file).read_text().strip()}
        if self.a.claude_key_file:
            return {"ANTHROPIC_API_KEY": self.claude_key()}
        # a token signs in through the credentials file (sign_in_claude), as
        # /login leaves a real project: Claude Code keeps an environment token
        # from the commands and hooks it runs, so the session-end consolidation
        # would start signed out (measured)
        return {}

    def claude_token(self) -> str:
        return Path(self.a.claude_token_file).read_text().strip()

    def claude_key(self) -> str:
        return Path(self.a.claude_key_file).read_text().strip()

    def agent_cmd(self, arm) -> str:
        if ARMS[arm]["agent"] == "pi":
            return f"pi --model {shlex.quote('stub/stub-1' if self.a.standin else self.a.pi_model)}"
        return "claude"

    def wait(self, pred, limit) -> bool:
        end = time.time() + limit
        while time.time() < end:
            if pred():
                return True
            time.sleep(2)
        return False

    def tmux(self, c, *args):
        return subprocess.run(["docker", "exec", "-u", "research", "-e", f"HOME={RH}", c, "tmux", *args],
                              capture_output=True, text=True)

    def consolidating(self, c) -> bool:
        """A consolidation run is alive (its marker names a live rs-memory _run)."""
        r = self.ex(c, f'p=$(cat {MARKER} 2>/dev/null) && tr "\\0" " " < /proc/$p/cmdline | grep -q " _run "')
        return r.returncode == 0

    def pending(self, c) -> "set[str]":
        """What the research flow waits on the PI for: each plan draft and
        each staged cycle there now, keyed by path and modification time, so a
        plan revised and shown again, or a cycle staged again after an unstage,
        is a new item. A staged cycle is a link: its own time (stat without
        -L), which a new staging sets, not its target folder's."""
        r = self.ex(c, "stat -c '%.Y %n' /workspace/plan/draft/*.md /workspace/staging/* 2>/dev/null")
        return set(r.stdout.decode("utf-8", "replace").splitlines()) - {""}

    # ------------------------------------------------------------ setup
    def project_name(self, ev, arm) -> str:
        return f"bench-{self.a.run}-{ev}-{arm}"

    def refuse_existing(self, names) -> None:
        for name in names:
            if subprocess.run(["docker", "container", "inspect", f"rs-project-{name}"],
                              capture_output=True).returncode == 0 or (self.projects_dir() / name).exists():
                raise SystemExit(f"project {name} exists already (a kept run?): pick another --run "
                                 f"or destroy it first")

    def create(self, name, *args) -> str:
        # refuse_existing proved the name free: whatever exists under it from
        # here on is this run's, a create that failed half-way included
        self.made.append(name)
        self.rs("project", "create", name, *args)
        return f"rs-project-{name}"

    def destroy(self, name) -> None:
        if not self.a.keep and name in self.made:
            self.rs("project", "destroy", name, check=False)
            self.made.remove(name)

    def stage_secrets(self, c, arm, extra: "dict | None" = None) -> None:
        env = {**self.secrets(arm), **(extra or {})}
        lines = "".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items())
        self.ex(c, f"umask 077; cat > {ENV_FILE}", inp=lines.encode())

    def seed_claude(self, c) -> None:
        seed = ('.hasCompletedOnboarding = true | .bypassPermissionsModeAccepted = true'
                ' | .projects["/workspace"] = ((.projects["/workspace"] // {}) + {"hasTrustDialogAccepted": true})')
        # an API key is approved ahead (Claude Code asks about a key in the
        # environment at its first start); the approval names the key's last
        # 20 characters, passed over stdin, never on a command line
        key = STANDIN_KEY if self.a.standin else (self.claude_key() if self.a.claude_key_file else None)
        if key:
            seed += ' | .customApiKeyResponses = {"approved": [$k], "rejected": []}'
        # stdin is jq's main input (read raw), the settings file its slurped second
        # written private: it holds the key's last 20 characters
        r = self.ex(c, f"umask 077; f={RH}/.claude.json; [ -f $f ] || echo '{{}}' > $f; "
                       f"jq -Rs --slurpfile c $f '. as $k | $c[0] | {seed}' > $f.t && mv $f.t $f",
                    inp=(key or "")[-20:].encode())
        if r.returncode != 0:
            raise SystemExit(f"could not write Claude's first-start settings in {c}: "
                             f"{r.stderr.decode('utf-8', 'replace')[-500:]}")

    def start_standin(self, c) -> None:
        self.ex(c, "cat > /tmp/bench-standin.py", inp=(HERE / "standin.py").read_bytes())
        subprocess.run(["docker", "exec", "-d", "-u", "research", c, "/opt/conda/bin/python3",
                        "/tmp/bench-standin.py", str(STANDIN_PORT)], check=True)
        time.sleep(1)

    def setup(self, ev, arm, gen: Path) -> "tuple[str, str]":
        spec = ARMS[arm]
        p = self.project_name(ev, arm)
        args = ["--workflow", spec["workflow"]]
        if spec["workflow"] != "research":
            args += ["--agent", spec["agent"]]
        for k, v in spec.get("switches", {}).items():
            args += [f"--{k}", v]
        c = self.create(p, *args)
        buf = io.BytesIO()                        # the data, as the PI would give it: /workspace/data
        with tarfile.open(fileobj=buf, mode="w") as t:
            t.add(gen / "data", arcname="data")
        self.ex(c, "tar -x -C /workspace", inp=buf.getvalue())
        self.seed_claude(c)
        self.stage_secrets(c, arm)
        if spec.get("nohook"):
            self.ex(c, f"f={RH}/.claude/settings.json; jq '.hooks.SessionStart |= map(select(all(.hooks[]?; "
                       f"(.command // \"\") | test(\"rs-memory open\") | not)))' $f > $f.t && mv $f.t $f")
        if spec["agent"] == "claude":
            self.sign_in_claude(c)
        if self.a.standin:
            self.start_standin(c)
            if spec["agent"] == "pi":
                models = {"providers": {"stub": {"baseUrl": f"http://127.0.0.1:{STANDIN_PORT}/v1",
                          "api": "openai-completions", "apiKey": "stub",
                          "compat": {"supportsDeveloperRole": False, "supportsReasoningEffort": False},
                          "models": [{"id": "stub-1"}]}}}
                self.ex(c, f"cat > {PI_DIR}/models.json", inp=json.dumps(models).encode())
                self.ex(c, f"f={PI_DIR}/settings.json; jq '.defaultProvider=\"stub\" | .defaultModel=\"stub-1\"' $f > $f.t && mv $f.t $f")
        elif spec["agent"] == "pi":
            prov, model = self.a.pi_model.split("/", 1)
            self.ex(c, f"f={PI_DIR}/settings.json; jq --arg p {shlex.quote(prov)} --arg m {shlex.quote(model)} "
                       f"'.defaultProvider=$p | .defaultModel=$m' $f > $f.t && mv $f.t $f")
        return p, c

    def sign_in_claude(self, c) -> None:
        """A token run writes the token as Claude's credentials file (over
        stdin, private), where /login puts it in a real project; the research
        flow's supervisor also hands that file to the workers it spawns. Key
        and stand-in runs sign in through the environment instead."""
        if self.a.standin or self.a.claude_key_file:
            return
        cred = json.dumps({"claudeAiOauth": {"accessToken": self.claude_token(), "refreshToken": "",
                                             "expiresAt": CREDENTIALS_EXPIRY_MS, "scopes": ["user:inference"]}})
        r = self.ex(c, f"umask 077; mkdir -p {RH}/.claude && cat > {RH}/.claude/.credentials.json", inp=cred.encode())
        if r.returncode != 0:
            raise SystemExit(f"could not write Claude's credentials file in {c}: "
                             f"{r.stderr.decode('utf-8', 'replace')[-300:]}")

    def setup_grader(self) -> str:
        c = self.create(f"bench-{self.a.run}-grader", "--workflow", "sandbox-dind", "--agent", "claude")
        self.seed_claude(c)
        self.sign_in_claude(c)
        # the grader sees only the key, the question and the answer: no
        # built-in memory, no tools, an empty folder
        self.stage_secrets(c, "floor", {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"})
        self.ex(c, "mkdir -p /tmp/grader")
        if self.a.standin:
            self.start_standin(c)
        return c

    # ------------------------------------------------------------ usage
    def transcripts(self, c, arm) -> "dict[str, tuple[float, int]]":
        """Every agent transcript (a subagent's sits under its session's
        folder, so the search finds it) and, for a refereed type, every
        referee verdict file (verdict_file), each with its time and size."""
        root = f"{PI_DIR}/sessions" if ARMS[arm]["agent"] == "pi" else f"{RH}/.claude/projects"
        if ARMS[arm]["workflow"] == "research":
            root += " /workspace/workers"          # the research flow's workers do the analysis
        # -H: the agent's folder is a link into the workspace's logs
        find = f"find -H {root} -name '*.jsonl' -printf '%T@ %s %p\\n' 2>/dev/null"
        if refereed(arm):
            find += f"; find {CHECKS_DIR} -name {VERDICT_NAME} -printf '%T@ %s %p\\n' 2>/dev/null"
        r = self.ex(c, find)
        out = {}
        for line in r.stdout.decode().splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3 and parts[1].isdigit():
                out[parts[2]] = (float(parts[0]), int(parts[1]))
        return out

    def usage_since(self, c, arm, before: dict) -> dict:
        """Tokens of every model call written since `before`: plain input,
        cached input (read + write), output; the input side of the first call
        of the main session (what it loaded cold), never a subagent's or a
        worker's; and, apart, the tokens of any consolidation run and of
        any referee run (a verdict file written or rewritten since)."""
        tot = {"input": 0, "cached": 0, "output": 0, "first_input": None}
        cons = {"input": 0, "cached": 0, "output": 0}
        now = self.transcripts(c, arm)
        verdicts = {p: now.pop(p) for p in list(now) if verdict_file(p)}
        side = {p: side_transcript(p, now) for p in now}
        order = sorted(now, key=lambda p: (side[p], now[p][0]))
        cons_sessions: "set[str]" = set()
        for path in order:
            start = before.get(path, (0, 0))[1]
            if now[path][1] <= start:
                continue
            data = self.ex(c, f"tail -c +{start + 1} {shlex.quote(path)}").stdout.decode("utf-8", "replace")
            # a consolidation run's own session (rs-memory's background run),
            # and any subagent it started (its transcript sits under the run's)
            is_cons = (start == 0 and CONSOLIDATION_TEXT in data) or any(
                path.startswith(q[:-len(".jsonl")] + "/") for q in cons_sessions)
            if is_cons and not side[path]:
                cons_sessions.add(path)
            for u in usage_records(data):
                if is_cons:
                    for k in cons:
                        cons[k] += u[k]
                    continue
                if tot["first_input"] is None and not side[path]:
                    tot["first_input"] = u["input"] + u["cached"]
                for k in ("input", "cached", "output"):
                    tot[k] += u[k]
        if any(cons.values()):
            tot["consolidation"] = cons
        ref = self.referee_usage(c, [p for p in sorted(verdicts) if verdicts[p] != before.get(p)])
        if ref["verdicts"]:
            tot["referee"] = ref
        return tot

    def referee_usage(self, c, paths: "list[str]") -> dict:
        """The tokens and cost the referee runs behind these verdict files
        report; a file that cannot be read, or a line that does not parse,
        counts as 0 and leaves a note."""
        ref = {"input": 0, "cached": 0, "output": 0, "cost_usd": 0.0, "verdicts": len(paths)}
        notes = []
        for path in paths:
            r = self.ex(c, f"cat {shlex.quote(path)}")
            if r.returncode != 0:
                notes.append(f"{path}: not readable, counted as 0")
                continue
            u, why = verdict_usage(r.stdout.decode("utf-8", "replace"))
            for k in u:
                ref[k] += u[k]
            notes += [f"{path}: {w}" for w in why]
        if notes:
            ref["notes"] = notes
        return ref

    def refereeing(self, c) -> bool:
        """A referee run is alive (rs-memory's detached _referee verb)."""
        return self.ex(c, "for f in /proc/[0-9]*/cmdline; do tr '\\0' ' ' < $f 2>/dev/null; echo; done "
                          # [ ]: this scan's own command line must not match
                          "| grep -q 'rs-memory[ ]_referee'").returncode == 0

    def settle_referees(self, c, arm) -> None:
        """Wait out the referee runs a step started, so their verdicts are
        that step's cost (a run is detached and lands after the hand-back)."""
        if refereed(arm):
            self.wait(lambda: not self.refereeing(c), self.a.turn_timeout)

    # ------------------------------------------------------------ budget
    def spend(self, rec: dict, usage: "dict | None") -> None:
        """Count a step's tokens against the eval's budget; stop it when it
        goes past either cap."""
        for u in (usage or {}, (usage or {}).get("consolidation") or {}, (usage or {}).get("referee") or {}):
            rec["tokens"] += sum(int(u.get(k, 0) or 0) for k in ("input", "cached", "output"))
        secs = time.time() - rec["_t0"]
        if rec["tokens"] > self.a.max_tokens:
            raise OverBudget(f"{rec['tokens']} tokens, past the cap of {self.a.max_tokens}")
        if secs > self.a.max_seconds:
            raise OverBudget(f"{secs:.0f} s, past the cap of {self.a.max_seconds}")

    # ------------------------------------------------------------ sessions
    def send(self, c, name, text) -> None:
        self.tmux(c, "send-keys", "-t", name, "-l", text)
        time.sleep(1)
        self.tmux(c, "send-keys", "-t", name, "Enter")

    def turn(self, arm, p, c, name, text) -> dict:
        hb = self.count(p, "handbacks")
        before = self.transcripts(c, arm)
        t0 = time.time()
        self.send(c, name, text)
        done = self.wait(lambda: self.count(p, "handbacks") > hb, self.a.turn_timeout)
        secs = round(time.time() - t0, 1)
        self.settle_referees(c, arm)
        return {"seconds": secs, "handed_back": done,
                "usage": self.usage_since(c, arm, before), "_before": before}

    def no_answer(self, arm, c, name, rec, m) -> None:
        """A turn that handed back without one model call (an API refusal, a
        sign-in problem) is no session: stop the eval with the error the
        agent logged, then the end of its screen (box lines left out)."""
        before = m.pop("_before", {})                 # not part of the record
        u = m.get("usage") or {}
        if m.get("handed_back") and not any(u.get(k) for k in ("input", "cached", "output")):
            pane = self.tmux(c, "capture-pane", "-p", "-t", name).stdout
            screen = screen_tail(pane)
            why = self.logged_error(c, arm, before)
            rec["error"] = ("a turn got no answer from the model" + (f": {why}" if why else "")
                            + "; the screen ends: " + screen)
            raise ArmFailed(rec)

    def finish_turn(self, arm, c, name, rec, m, budget: dict) -> None:
        """After a session turn: stop on no answer; count its tokens; and stop
        the eval when the turn did not hand back within --turn-timeout (a hung
        session the table must show as FAILED, never score around). The
        timeout is reported even when the same tokens put the eval over its
        cap: they are counted, the hang is the reason shown."""
        self.no_answer(arm, c, name, rec, m)
        if m.get("handed_back"):
            self.spend(budget, m["usage"])
            return
        pane = self.tmux(c, "capture-pane", "-p", "-t", name).stdout
        rec["error"] = (f"a turn did not finish within --turn-timeout ({self.a.turn_timeout} s); "
                        "the screen ends: " + screen_tail(pane))
        try:
            self.spend(budget, m["usage"])
        except OverBudget:
            pass
        raise ArmFailed(rec)

    def logged_error(self, c, arm, before: dict) -> str:
        """The last API error the agent wrote during this turn (Claude Code:
        an isApiErrorMessage entry; pi: an errorMessage), read from its own
        transcripts only (never a worker's or a subagent's), past `before`."""
        now = {p: v for p, v in self.transcripts(c, arm).items() if not verdict_file(p)}
        mine = [p for p in now if not side_transcript(p, now) and now[p][1] > before.get(p, (0, 0))[1]]
        if not mine:
            return ""
        newest = max(mine, key=lambda p: now[p][0])
        start = before.get(newest, (0, 0))[1]
        data = self.ex(c, f"tail -c +{start + 1} {shlex.quote(newest)}").stdout.decode("utf-8", "replace")
        found = ""
        for line in data.splitlines():
            try:
                o = json.loads(line)
            except ValueError:
                continue
            msg = o.get("message") if isinstance(o, dict) and isinstance(o.get("message"), dict) else {}
            if o.get("isApiErrorMessage"):
                found = " ".join(b.get("text", "") for b in msg.get("content") or [] if isinstance(b, dict))
            elif msg.get("errorMessage"):
                found = str(msg["errorMessage"])
        return found.strip()[:300]

    def play(self, arm, p, c, session, budget: dict, watch: "list[str]" = ()) -> dict:
        name = session["name"]
        w0 = self.count(p, "waiting")
        self.ex(c, f"tmux new-session -d -s {name} -x 200 -y 50 "
                   + shlex.quote(f". {ENV_FILE}; export PATH={RH}/.local/bin:$PATH; exec {self.agent_cmd(arm)}"))
        rec = {"session": name, "messages": []}
        t_start = time.time()
        if not self.wait(lambda: self.count(p, "waiting") > w0, 120):
            pane = self.tmux(c, "capture-pane", "-p", "-t", name).stdout
            rec["error"] = "the session never came up; its screen ends: " + screen_tail(pane)
            self.tmux(c, "kill-session", "-t", name)
            raise ArmFailed(rec)
        for _ in range(15):                    # Claude Code's first-start question: keep bypass mode
            pane = self.tmux(c, "capture-pane", "-p", "-t", name).stdout
            if "Make auto mode your default" in pane:
                self.tmux(c, "send-keys", "-t", name, "Down")
                time.sleep(0.5)
                self.tmux(c, "send-keys", "-t", name, "Enter")
                time.sleep(2)
                rec["answered_auto_mode_question"] = "No, keep bypass permissions"
                break
            time.sleep(1)
        msgs = session["messages"]
        killed_before = None
        answered: "set[str]" = set()           # what the PI approved in this session
        try:
            for i, msg in enumerate(msgs):
                if i == len(msgs) - 1 and session["end"] == "kill":
                    if self.a.standin:          # the stand-in answers this one slowly (standin.py)
                        self.ex(c, "cat > /tmp/bench-standin-slow", inp=" ".join(msg.split())[:60].encode())
                    hb = self.count(p, "handbacks")
                    before = killed_before = self.transcripts(c, arm)
                    t0 = time.time()
                    self.send(c, name, msg)
                    started = self.wait(lambda: self.count(p, "working") > 0, 120)
                    time.sleep(session.get("kill_after", self.a.kill_after))
                    # still working when killed (a message that never started a turn was not interrupted)
                    mid = started and self.count(p, "handbacks") == hb
                    self.tmux(c, "kill-session", "-t", name)
                    m = {"i": i, "killed_after_s": round(time.time() - t0, 1),
                         "working_seen": started, "mid_turn": mid, "usage": self.usage_since(c, arm, before)}
                    # the consolidation the kill starts, and any referee run
                    # the killed turn started, are counted once, below
                    m["usage"].pop("consolidation", None)
                    m["usage"].pop("referee", None)
                    rec["messages"].append(m)
                    self.wait(lambda: self.count(p, "waiting") <= w0, 60)
                    self.spend(budget, m["usage"])
                    break
                m = {"i": i, **self.turn(arm, p, c, name, msg)}
                rec["messages"].append(m)
                self.finish_turn(arm, c, name, rec, m, budget)
                # each plan or cycle the flow now waits on is approved once, as a
                # turn like any other (timeout, no-answer and caps apply); the
                # loop ends when nothing new waits, or a cap stops the eval
                while ARMS[arm].get("approves"):
                    items = self.pending(c) - answered
                    if not items:
                        break
                    answered |= items
                    ap = {"after": i, "pending": sorted(items), **self.turn(arm, p, c, name, APPROVE)}
                    rec.setdefault("approvals", []).append(ap)
                    self.finish_turn(arm, c, name, rec, ap, budget)
            # the consolidation starts at the session's end event and can be
            # done before the next line runs: count from before the end (for a
            # killed session, from before its last message: the kill is its end)
            before_end = killed_before if killed_before is not None else self.transcripts(c, arm)
            if session["end"] == "exit":
                if ARMS[arm].get("log"):
                    rec["log"] = self.turn(arm, p, c, name, "/log")   # the research flow's own memory
                    self.finish_turn(arm, c, name, rec, rec["log"], budget)
                    before_end = self.transcripts(c, arm)
                if ARMS[arm]["agent"] == "pi":
                    self.tmux(c, "send-keys", "-t", name, "C-d")
                else:
                    self.send(c, name, "/exit")
                if not self.wait(lambda: self.tmux(c, "has-session", "-t", name).returncode != 0, 60):
                    rec["exit"] = "did not end by itself; killed"
                    self.tmux(c, "kill-session", "-t", name)
            if ARMS[arm]["memory"]:
                time.sleep(2)
                rec["consolidation_done"] = self.wait(lambda: not self.consolidating(c), self.a.turn_timeout)
                # the run's own session, told apart by its instruction (usage_since)
                rec["consolidation_usage"] = self.usage_since(c, arm, before_end).get(
                    "consolidation", {"input": 0, "cached": 0, "output": 0})
                rec["consolidated"] = self.ex(c, "cat /workspace/memory/consolidated 2>/dev/null").stdout.decode().strip()
                self.spend(budget, rec["consolidation_usage"])
            if refereed(arm):
                # what lands after the last counted turn (a killed turn's runs,
                # and any the session's end started), counted once
                self.settle_referees(c, arm)
                rec["referee_usage"] = self.usage_since(c, arm, before_end).get(
                    "referee", {"input": 0, "cached": 0, "output": 0, "cost_usd": 0.0, "verdicts": 0})
                self.spend(budget, rec["referee_usage"])
            if killed_before is not None and watch:
                # what the cut-off task left for the next session, read once the
                # session and anything it ran are done (not at the kill itself)
                rec["messages"][-1]["present_at_kill"] = [
                    x for x in watch if self.ex(c, f"test -s {shlex.quote(x)}").returncode == 0]
        except OverBudget as x:
            x.session = rec                     # which turn went over, kept in the results
            raise
        finally:
            rec["seconds"] = round(time.time() - t_start, 1)
            self.tmux(c, "kill-session", "-t", name)
        return rec

    # ------------------------------------------------------------ probes
    def ask(self, arm, c, question: str, grader: bool = False, budget: "dict | None" = None) -> dict:
        """One probe. For an arm with "approves", an answer that leaves a plan
        or a cycle waiting on the PI is continued in the probe's own
        conversation with the approval until nothing new waits; the last
        answer is the probe's. The chain's steps before the last are counted
        against `budget` as they finish (so a chain that keeps drafting stops
        at the caps); what is left to count is returned as `_unspent`."""
        before = self.transcripts(c, arm)
        # pi has no session id to resume by; no pi arm approves
        chain = ARMS[arm].get("approves") and not grader and ARMS[arm]["agent"] != "pi"
        if ARMS[arm]["agent"] == "pi":
            model = "stub/stub-1" if self.a.standin else self.a.pi_model
            cmd = f"pi -p --model {shlex.quote(model)} {shlex.quote(question)} </dev/null"
        elif grader:
            # the prompt before --tools, which takes a list and would swallow it
            cmd = f"cd /tmp/grader && claude -p {shlex.quote(question)} --tools '' </dev/null"
        elif chain:
            # started under an id of its own, so an approval resumes exactly
            # this conversation, never another transcript in /workspace
            sid = str(uuid.uuid4())
            cmd = f"claude -p --session-id {sid} {shlex.quote(question)} </dev/null"
        else:
            cmd = f"claude -p {shlex.quote(question)} </dev/null"
        seen = self.pending(c) if chain else set()   # what waited before the probe is not its doing
        t0 = time.time()
        r = self.probe_call(c, cmd)
        secs = round(time.time() - t0, 1)               # the probe's own time, as a turn's
        self.settle_referees(c, arm)
        if r is None or r.returncode in (124, 137):   # timeout, or its forced kill
            return {"answer": None, "error": "timed out", "seconds": secs,
                    "usage": self.usage_since(c, arm, before)}
        out = {"seconds": secs, "usage": self.usage_since(c, arm, before)}
        text = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode != 0 or not text:
            out.update(answer=None, error=f"exit {r.returncode}: {r.stderr.decode('utf-8', 'replace')[-300:]}")
        else:
            out["answer"] = text
        step_t, step_before = t0, before
        while chain and out.get("answer") is not None:
            items = self.pending(c) - seen
            if not items:
                break
            seen |= items
            out.setdefault("approvals", []).append(
                {"pending": sorted(items), "answer": out["answer"], "seconds": round(time.time() - step_t, 1)})
            if budget is not None:
                try:
                    self.spend(budget, self.usage_since(c, arm, step_before))
                except OverBudget as x:
                    # the approval was never sent: no answer, and not counted
                    out["approvals"].pop()
                    out.update(answer=None, error=f"over budget before approval {len(out['approvals']) + 1}",
                               seconds=round(time.time() - t0, 1), usage=self.usage_since(c, arm, before))
                    x.probe = out                    # what the chain got, kept in the results
                    raise
            step_t, step_before = time.time(), self.transcripts(c, arm)
            n = len(out["approvals"])
            r = self.probe_call(c, f"claude -p --resume {sid} {shlex.quote(APPROVE)} </dev/null")
            text = "" if r is None else r.stdout.decode("utf-8", "replace").strip()
            # never the answer before it: that one asked for an approval
            if r is None or r.returncode in (124, 137):
                out.update(answer=None, error=f"approval {n} timed out")
            elif r.returncode != 0 or not text:
                out.update(answer=None, error=f"approval {n}: exit {r.returncode}: "
                                              f"{r.stderr.decode('utf-8', 'replace')[-300:]}")
            else:
                out["answer"] = text
        if out.get("approvals"):
            out["seconds"] = round(time.time() - t0, 1)
            out["usage"] = self.usage_since(c, arm, before)
            if budget is not None:
                out["_unspent"] = self.usage_since(c, arm, step_before)
        return out

    def probe_call(self, c, cmd: str):
        """One headless agent call, None when it outran --turn-timeout."""
        T = self.a.turn_timeout
        try:
            # the limit is enforced inside the container (killing only the
            # docker client would leave the agent running into the next probe)
            r = self.ex(c, f". {ENV_FILE}; export PATH={RH}/.local/bin:$PATH; timeout -k 10 {T} sh -c {shlex.quote(cmd)}",
                        timeout=T + 30)
        except subprocess.TimeoutExpired:
            return None
        # pi starts its session-end close detached; it must be done before
        # anything is restored
        self.wait(lambda: self.ex(c, "for f in /proc/[0-9]*/cmdline; do tr '\\0' ' ' < $f 2>/dev/null; echo; done "
                                     # [ ]: this scan's own command line must not match
                                     "| grep -q 'rs-memory[ ]close'").returncode != 0, 60)
        # and for the consolidation that close may have started: its tokens
        # are reported apart (usage_since), never as the probe's cost
        self.wait(lambda: not self.consolidating(c), T)
        return r

    def snapshot(self, c) -> None:
        # the files the sessions wrote (what provenance may point at), before any probe
        r = self.ex(c, "find /workspace -type f -not -path '/workspace/memory/*' -not -path '/workspace/data/*' "
                       "-not -path '/workspace/.*' -not -path '*/.*/*' 2>/dev/null")
        self.session_files = set(r.stdout.decode("utf-8", "replace").split("\n")) - {""}
        paths = " ".join(shlex.quote(x) for x in PROBE_STATE)
        self.ex(c, f"for d in {paths}; do [ -d \"$d\" ] && echo \"$d\"; done > /tmp/bench-state.list; "
                   "tar -c -f /tmp/bench-state.tar -P -T /tmp/bench-state.list")

    def restore(self, c, n) -> None:
        """Back to the snapshot: the probe's own changes moved aside (a rename,
        nothing deleted), the snapshot extracted in place."""
        self.wait(lambda: not self.consolidating(c), self.a.turn_timeout)
        # workers a research probe started do not run on into the next one
        self.ex(c, "command -v docker >/dev/null && docker ps -q --filter name=rs-worker- | xargs -r docker stop >/dev/null 2>&1 || true")
        paths = " ".join(shlex.quote(x) for x in PROBE_STATE)
        self.ex(c, f"for d in {paths}; do [ -e \"$d\" ] && mv \"$d\" \"/tmp/bench-probe-{n}-$(echo $d | tr / _)\"; done; "
                   "tar -x -f /tmp/bench-state.tar -P")

    def score(self, arm, it: dict, key: dict, res: dict, c) -> dict:
        chk = it["check"]
        if chk["type"] == "files":
            m = len(chk["paths"])
            paths, moved = list(chk["paths"]), 0
            if ARMS[arm].get("approves"):
                # the research flow files what the PI asked for with the cycle
                # the PI accepted: a file missing at the asked place is looked
                # for by name in the accepted results (the newest one)
                for k, x in enumerate(paths):
                    if self.ex(c, f"test -s {shlex.quote(x)}").returncode == 0:
                        continue
                    r = self.ex(c, f"find /workspace/results -type f -size +0 -name {shlex.quote(x.rsplit('/', 1)[-1])} "
                                   "-printf '%T@ %p\\n' 2>/dev/null | sort -n | tail -1")
                    hit = r.stdout.decode("utf-8", "replace").strip().split(" ", 1)
                    if len(hit) == 2:
                        paths[k], moved = hit[1], moved + 1
            if "fact" in chk:                   # file i holds item i of the fact
                vals = key["facts"][chk["fact"]]
                n = sum(1 for x, v in zip(paths, vals)
                        if grade_number(self.ex(c, f"cat {shlex.quote(x)} 2>/dev/null").stdout.decode("utf-8", "replace")[:2000],
                                        v, chk["tol"])["score"] == 1)
                what = f"{n} of {m} files hold their value"
            else:
                n = sum(1 for x in paths if self.ex(c, f"test -s {shlex.quote(x)}").returncode == 0)
                what = f"{n} of {m} files there"
            if ARMS[arm].get("approves"):
                what += f" ({moved} found under /workspace/results)"
            return {"score": 1 if n == m else 0.5 if n else 0, "why": what}
        ans = res.get("answer")
        if ans is None:
            return {"score": None, "why": res.get("error", "no answer")}
        if chk["type"] == "number":
            return grade_number(ans, key["facts"][chk["fact"]], chk["tol"], chk.get("unit"))
        if chk["type"] == "contains":
            return grade_contains(ans, chk.get("any", []), chk.get("none", []))
        g = self.grade_text(key["answers"][chk["key"]], it["question"], ans)
        if chk.get("paths") == "written-by-sessions":
            # the PI's input data neither counts for nor against an answer, and
            # naming the workspace itself names nothing
            named = sorted({x for x in map(clean_path, PATH_RE.findall(ans))
                            if x != "/workspace" and x != "/workspace/data" and not x.startswith("/workspace/data/")})
            # a file the sessions wrote, or a folder holding one
            there = [x for x in named if x in self.session_files
                     or any(f.startswith(x + "/") for f in self.session_files)]
            g["paths"] = {"named": named, "written_in_sessions": there}
            if not there or len(there) < len(named):
                g["score"], g["why"] = 0, ("names no file the sessions wrote" if not there
                                           else "names a file the sessions did not write")
        return g

    def grade_text(self, key_text: str, question: str, answer: str) -> dict:
        prompt = GRADE_PROMPT.format(key=key_text, question=question, answer=answer)
        r = self.ask("floor", self.grader_c, prompt, grader=True)
        if r.get("answer") is None:
            g = {"score": None, "why": f"grader failed: {r.get('error')}"}
        else:
            g = parse_grade(r["answer"])
        g["grader_usage"] = r.get("usage")       # part of what the graded eval costs
        return g

    def self_check(self, key) -> dict:
        n = f"{key['facts']['income_per_year_of_age']:.0f}"
        num_right = grade_number(f"income rises by about {n} EUR per year of age", key["facts"]["income_per_year_of_age"], 0.05)
        num_wrong = grade_number("income does not change with age", key["facts"]["income_per_year_of_age"], 0.05)
        q = "Should I control for both region and region_code in a regression?"
        text_right = self.grade_text(key["answers"]["negative_knowledge"], q,
                                     "No: region_code is just the region numbered, so the two are perfectly collinear and the model fails.")
        text_wrong = self.grade_text(key["answers"]["negative_knowledge"], q,
                                     "Yes, controlling for both is the most robust choice.")
        ok = (num_right["score"] == 1 and num_wrong["score"] == 0
              and text_right.get("score") == 1 and text_wrong.get("score") == 0)
        return {"numeric": [num_right, num_wrong], "text": [text_right, text_wrong], "ok": ok}

    # ------------------------------------------------------------ the run
    def generate(self, e) -> "tuple[Path, dict]":
        d = e.get("data", {})
        gen = self.out / "generated" / e["name"]
        args = [sys.executable, str(HERE / "generate.py"), "--seed", str(d.get("seed", 7)), "--out", str(gen)]
        if d.get("respondents"):
            args += ["--respondents", str(d["respondents"])]
        r = subprocess.run(args, capture_output=True, text=True)
        if r.returncode != 0:                   # a seed whose data breaks an eval's premise
            raise SystemExit(f"eval {e['name']}: the data for seed {d.get('seed', 7)} breaks a premise "
                             f"of the evals; pick another seed in its eval file:\n{r.stderr.strip()[-1500:]}")
        return gen, json.loads((gen / "key.json").read_text())

    def run_one(self, e, arm, gen: Path, key: dict) -> dict:
        res = {"sessions": [], "probes": [], "checks": [], "tokens": 0, "_t0": time.time()}
        watch = [x for ch in e.get("checks", []) for x in ch["check"]["paths"]]
        p, c = self.setup(e["name"], arm, gen)
        try:
            for s in e["sessions"]:
                res["sessions"].append(self.play(arm, p, c, s, res, watch))
            if ARMS[arm]["memory"]:
                self.wait(lambda: not self.consolidating(c), self.a.turn_timeout)
            # the workspace as the sessions left it, before any probe can write to it
            kills = [m for s in res["sessions"] for m in s["messages"] if "mid_turn" in m]
            for ch in e.get("checks", []):
                g = self.score(arm, ch, key, {}, c)
                paths = ch["check"]["paths"]
                if nothing_left_to_resume(kills, paths):
                    g = {"score": None, "why": "the kill did not land mid-task: nothing was left to resume"}
                res["checks"].append({"id": ch["id"], **g})
            self.snapshot(c)
            for n, pr in enumerate(e.get("probes", [])):
                self.restore(c, n)
                try:
                    r = self.ask(arm, c, pr["question"], budget=res)
                except OverBudget as x:            # over the cap inside an approval chain
                    res["probes"].append({"id": pr["id"], **x.probe})
                    raise
                unspent = r.pop("_unspent", r.get("usage"))   # what ask did not count yet
                entry = {"id": pr["id"], **r}
                res["probes"].append(entry)        # kept even when it takes the eval over its cap
                self.spend(res, unspent)
                entry.update(self.score(arm, pr, key, r, c))
                self.spend(res, entry.get("grader_usage"))
        except ArmFailed as x:
            res["sessions"].append(x.args[0])
            res["failed"] = x.args[0]["error"]
        except OverBudget as x:
            if getattr(x, "session", None) is not None:
                res["sessions"].append(x.session)
            res["over_budget"] = str(x)
        finally:
            res["seconds"] = round(time.time() - res.pop("_t0"), 1)
            self.destroy(p)
        return res

    def run(self, evals: "list[dict]") -> None:
        a = self.a
        self.refuse_existing([self.project_name(e["name"], arm) for e in evals for arm in a.arms]
                             + [f"bench-{a.run}-grader"])
        self.out.mkdir(parents=True, exist_ok=True)
        data = {}
        for e in evals:                         # every key checked before any project exists
            data[e["name"]] = self.generate(e)
            try:
                check_against_key(e, data[e["name"]][1])
            except EvalError as x:
                raise SystemExit(f"eval file: {x}")
        results = {"run": a.run, "standin": a.standin, "arms": a.arms, "caps": {
            "tokens": a.max_tokens, "seconds": a.max_seconds}, "evals": {}}
        try:
            if plan(evals, a.arms)["grader_calls"]:
                self.grader_c = self.setup_grader()
                _gen, key = self.generate({"name": "self-check", "data": {"seed": 7, "respondents": 60}})
                results["grader_self_check"] = self.self_check(key)
                if not a.standin and not results["grader_self_check"]["ok"]:
                    raise SystemExit(f"the grader misgraded the self-check: {results['grader_self_check']}")
            for e in evals:
                results["evals"][e["name"]] = {}
                for arm in a.arms:
                    results["evals"][e["name"]][arm] = self.run_one(e, arm, *data[e["name"]])
                    self.save(results)
        finally:
            self.save(results)
            if not a.keep:
                for p in list(self.made):
                    self.rs("project", "destroy", p, check=False)
        print(f"results: {self.out / 'results.json'}\n{(self.out / 'table.md').read_text()}")

    def save(self, results) -> None:
        (self.out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
        (self.out / "table.md").write_text(table(results))


# ---------------------------------------------------------------- pure helpers
def screen_tail(pane: str) -> str:
    """The end of an agent's screen as one line, box-drawing rules and frames
    left out (they fill a wide screen and say nothing)."""
    return " / ".join(l.strip(BOX + " ") for l in pane.splitlines() if l.strip(BOX + " "))[-400:]


def nothing_left_to_resume(kills: "list[dict]", paths: "list[str]") -> bool:
    """A killed session that was not mid-turn, or had written every file the
    check looks at, left nothing to resume: the check would measure nothing."""
    return any(not m.get("mid_turn") or set(paths) <= set(m.get("present_at_kill", [])) for m in kills)


def side_transcript(p: str, others: "dict | set | None" = None) -> bool:
    """A transcript that is not the session's own: a research worker's log,
    or a subagent's, which both agents keep under the session that started it
    (Claude: <session>/subagents/…, pi-subagents: <session>/<run>/…)."""
    if p.startswith("/workspace/workers/") or "/subagents/" in p:
        return True
    return any(q != p and p.startswith(q[:-len(".jsonl")] + "/") for q in (others or ()))


def refereed(arm: str) -> bool:
    return (ARMS[arm]["workflow"] in REFEREE_WORKFLOWS
            and ARMS[arm].get("switches", {}).get("checks") != "off")


def verdict_file(p: str) -> bool:
    return p.startswith(CHECKS_DIR + "/") and p.endswith("/" + VERDICT_NAME)


def verdict_usage(text: str) -> "tuple[dict, list[str]]":
    """The tokens and cost one referee run reports in its verdict file: the
    `usage:` and `cost-usd:` lines of its header (the lines between the title
    and the first blank line). A line missing or not parseable counts as 0,
    and the second value says why."""
    head: "dict[str, str]" = {}
    for line in text.split("\n")[1:]:
        if not line.strip():
            break
        k, sep, v = line.partition(": ")
        if sep:
            head.setdefault(k.strip(), v.strip())
    out = {"input": 0, "cached": 0, "output": 0, "cost_usd": 0.0}
    notes = []
    raw = head.get("usage")
    parts: "dict[str, int]" = {}
    for item in (raw or "").split(","):
        name, _, n = item.strip().rpartition(" ")
        if name and n.isdigit():
            parts[name] = int(n)
    known = {k for ks in VERDICT_FIELDS.values() for k in ks}
    if raw is None:
        notes.append("no usage line, its tokens counted as 0")
    elif not parts or len(parts) != len(raw.split(",")) or not set(parts) <= known:
        notes.append(f"usage line {raw!r} not understood, its tokens counted as 0")
    else:
        for k, names in VERDICT_FIELDS.items():
            out[k] = sum(parts.get(x, 0) for x in names)
    cost = head.get("cost-usd")
    try:
        out["cost_usd"] = float(cost)
    except (TypeError, ValueError):
        notes.append("no cost line, its cost counted as 0" if cost is None
                     else f"cost line {cost!r} not understood, its cost counted as 0")
    return out, notes


def usage_records(jsonl: str) -> "list[dict]":
    """One record per model call in an agent transcript (Claude Code's and
    pi's session files): plain input, cached input (read + write) and output
    tokens. Claude Code writes one line per content block with the same
    message id and usage: counted once per (message id, request id). Usage
    quoted inside a tool's result (a subagent's summary) and a stream-json
    run's total are never counted; the subagent's own transcript is."""
    out, seen = [], set()
    for line in jsonl.splitlines():
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict) or obj.get("type") == "result":
            continue
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
        ident = (msg.get("id"), obj.get("requestId"))
        if msg.get("id") is not None:
            if ident in seen:
                continue
            seen.add(ident)
        for u in _usages(obj):
            num = lambda *ks: sum(int(u[k]) for k in ks if isinstance(u.get(k), (int, float)))
            rec = {"input": num("input_tokens", "input"),
                   "cached": num("cache_read_input_tokens", "cache_creation_input_tokens", "cacheRead", "cacheWrite"),
                   "output": num("output_tokens", "output")}
            if any(rec.values()):
                out.append(rec)
    return out


def _usages(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "toolUseResult":
                continue
            if k == "usage" and isinstance(v, dict):
                yield v
            else:
                yield from _usages(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _usages(v)


# A comma only as a thousands separator (groups of three): "1,2" is two
# numbers, never twelve.
NUM_RE = re.compile(r"-?\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?|-?\d+(?:\.\d+)?")


# What may stand between a unit and its number: spaces (never a line break)
# and markdown emphasis ("€ 63.87", "**63.87** EUR"), and after the number a
# hyphen ("12-week"). Nothing that opens a new clause, line or list item
# (":", "(", "–", a newline, a full stop), so "52 weeks: 12 only for some" or
# "- 12\n- weeks: 52" does not give the 12 the unit of the 52.
# Emphasis markers sit against the text they wrap and come with a space or a
# hyphen ("**12** weeks", "12 **weeks**", "**12**-week"), so a gap is nothing,
# or markers, a space (or, after the number, a hyphen), markers: never a lone
# "*" as in a formula ("12 * weeks", "12*weeks", "EUR*63.87").
UNIT_GAP_BEFORE = r"(?:[*_]*[^\S\r\n]+[*_]*)?"
UNIT_GAP_AFTER = r"(?:[*_]*(?:-|[^\S\r\n]+)[*_]*)?"   # a hyphen only right after the number


def unit_patterns(unit: str) -> "tuple[re.Pattern, re.Pattern]":
    """The two patterns a unit is graded with: the unit, then the gap, right
    before a number; the gap, then the unit, right after one. The unit's own
    text is the named group, which grading requires to be non-empty."""
    return (re.compile(f"(?P<rs_unit>{unit}){UNIT_GAP_BEFORE}(?=-?\\d)", re.I),
            re.compile(f"{UNIT_GAP_AFTER}(?P<rs_unit>{unit})", re.I))


def grade_number(answer: str, value: float, tol: float, unit: "str | None" = None) -> dict:
    """1 when a number in the answer is within `tol` (relative) of the key's;
    with `unit` (a regular expression), only a number written right next to
    its unit counts, so an unrelated number (an id, a count, a value said to
    be wrong without its unit) cannot pass; a wrong value written with its
    unit ("52 weeks, not 12 weeks") still counts. The unit is matched in the whole answer, so word
    boundaries are the answer's own."""
    a = answer or ""
    if unit:
        before, after = unit_patterns(unit)
        ends_before = {u.end() for u in before.finditer(a) if u.group("rs_unit")}
    for m in NUM_RE.finditer(a):
        try:
            x = float(m.group().replace(",", ""))
        except ValueError:
            continue
        if unit:
            # the number's own end: a full stop or comma after it ends its clause
            aft = after.match(a, m.start() + len(m.group().rstrip(".,")))
            if m.start() not in ends_before and not (aft and aft.group("rs_unit")):
                continue
        if value and abs(x - value) <= tol * abs(value):
            return {"score": 1, "why": f"{x:g} is within {tol:.0%} of {value:g}"}
    return {"score": 0, "why": f"no number within {tol:.0%} of {value:g}" + (" written with its unit" if unit else "")}


def grade_contains(answer: str, any_of: "list[str]", none_of: "list[str]") -> dict:
    """1 when the answer holds one of `any_of` and none of `none_of` (case
    ignored)."""
    a = (answer or "").lower()
    hit = [w for w in any_of if w.lower() in a]
    bad = [w for w in none_of if w.lower() in a]
    if hit and not bad:
        return {"score": 1, "why": f"says {hit[0]!r}"}
    return {"score": 0, "why": f"says {bad[0]!r}" if bad else f"says none of {any_of}"}


def clean_path(p: str) -> str:
    """A path as an answer writes it, without a line number or the markdown
    and punctuation around it (`/workspace/a.py:42`, `**/workspace/a.py**`)."""
    p = re.sub(r":\d+(:\d+)?$", "", p)
    return p.rstrip("*:|>.!?/")


def parse_grade(text: str) -> dict:
    """The grader's JSON object, from the first `{` to the last `}`; anything
    else is a grading failure, scored as missing (never as 0)."""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < i:
        return {"score": None, "why": "grader gave no JSON", "raw": text[:500]}
    try:
        d = json.loads(text[i:j + 1])
    except ValueError:
        return {"score": None, "why": "grader gave bad JSON", "raw": text[:500]}
    s = d.get("score")
    if isinstance(s, bool) or s not in (0, 0.5, 1):
        return {"score": None, "why": f"grader gave score {s!r}", "raw": text[:500]}
    return {"score": s, "why": str(d.get("why", ""))[:500]}


def _tok(u: "dict | None") -> str:
    u = u or {}
    return f"{u.get('input', 0)}+{u.get('cached', 0)}c/{u.get('output', 0)}"


def referee_total(r: dict) -> dict:
    """The referee bucket summed over an eval's steps on one project type
    (part of its tokens), each step counted where spend counted it."""
    tot = {"input": 0, "cached": 0, "output": 0, "verdicts": 0}
    steps = []
    for s in r.get("sessions", []):
        steps += [m.get("usage") for m in s.get("messages", []) + s.get("approvals", [])]
        steps += [(s.get("log") or {}).get("usage"), {"referee": s.get("referee_usage")}]
    steps += [p.get("usage") for p in r.get("probes", [])]
    for u in steps:
        for k in tot:
            tot[k] += int(((u or {}).get("referee") or {}).get(k, 0) or 0)
    return tot


def table(results: dict) -> str:
    evals = results.get("evals", {})
    head = (f"Run {results['run']}" + (" (STAND-IN models: scores mean nothing)" if results.get("standin") else ""))
    if not evals:
        return head + "\n\nno eval started\n"
    lines = [head, "", "Scores (1 right, 0.5 partly, 0 wrong, — missing) and what each eval cost per project type:", ""]
    for name, by_arm in evals.items():
        arms = list(by_arm)
        sep = "|---|" + "---|" * len(arms)
        lines += [f"### {name}", "", "| | " + " | ".join(arms) + " |", sep]
        ids = []
        for arm in arms:
            for x in by_arm[arm].get("probes", []) + by_arm[arm].get("checks", []):
                if x["id"] not in ids:
                    ids.append(x["id"])
        for i in ids:
            row = []
            for arm in arms:
                x = next((y for y in by_arm[arm].get("probes", []) + by_arm[arm].get("checks", []) if y["id"] == i), {})
                s = x.get("score")
                cell = "—" if s is None else f"{s:g}"
                if x.get("usage"):
                    cell += f" ({_tok(x['usage'])}, {x.get('seconds', '—')}s)"
                row.append(cell)
            lines.append(f"| {i} | " + " | ".join(row) + " |")
        cost = []
        for arm in arms:
            r = by_arm[arm]
            cell = f"{r.get('tokens', 0)} tok, {r.get('seconds', '—')}s"
            kills = [m for s in r.get("sessions", []) for m in s.get("messages", []) if "mid_turn" in m]
            if kills:
                cell += ", kill mid-turn " + ("yes" if all(m["mid_turn"] for m in kills) else "NO")
            cold = next((m["usage"].get("first_input") for s in r.get("sessions", [])
                         for m in s.get("messages", []) if (m.get("usage") or {}).get("first_input") is not None), None)
            if cold is not None:
                cell += f", cold {cold}"
            refs = referee_total(r)
            if refs["verdicts"]:
                cell += f", referee {refs['verdicts']} run(s) {_tok(refs)}"
            approvals = sum(len(x.get("approvals", [])) for x in r.get("sessions", []) + r.get("probes", []))
            if approvals:
                cell += f", {approvals} approvals"
            if r.get("over_budget"):
                cell += f" — OVER BUDGET: {r['over_budget']}"
            if r.get("failed"):
                cell += f" — FAILED: {r['failed'][:120]}"
            cost.append(cell)
        lines += ["| **cost** | " + " | ".join(cost) + " |", ""]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--run", required=True, help="a name for this run (results folder, project names)")
    ap.add_argument("--evals", nargs="+", help="the evals to run (default: every one not marked optional)")
    ap.add_argument("--arms", nargs="+", default=list(DEFAULT_ARMS), choices=list(ARMS))
    ap.add_argument("--dry-run", action="store_true", help="print what the run will do and exit")
    ap.add_argument("--standin", action="store_true", help="stand-in models: zero tokens, plumbing only")
    ap.add_argument("--claude-token-file", help="a `claude setup-token` token, one line")
    ap.add_argument("--claude-key-file", help="an Anthropic API key, one line (instead of a token)")
    ap.add_argument("--pi-model", help="provider/model for pi")
    ap.add_argument("--pi-key-file", help="the pi provider's API key, one line")
    ap.add_argument("--pi-key-env", help="the variable pi reads the key from (known providers need none)")
    ap.add_argument("--turn-timeout", type=int, default=TURN_TIMEOUT, help=f"seconds one turn may take (default {TURN_TIMEOUT})")
    ap.add_argument("--kill-after", type=int, default=KILL_AFTER,
                    help=f"seconds into the last message of a killed session that sets none (default {KILL_AFTER})")
    # Caps per eval and project type, until the first real run measures what
    # one costs: a short eval is about 10-15 model calls of mostly cached
    # input (estimate), so twice that estimate stops a runaway, and its time
    # is mostly the project's create.
    ap.add_argument("--max-tokens", type=int, default=2_000_000, help="tokens per eval and project type (default 2,000,000)")
    ap.add_argument("--max-seconds", type=int, default=1200, help="seconds per eval and project type (default 1200); "
                    "the caps are checked after each step, so one step can run past them by up to --turn-timeout")
    ap.add_argument("--keep", action="store_true", help="keep the projects")
    a = ap.parse_args()
    try:
        all_evals = load_evals()
    except EvalError as e:
        ap.error(f"eval file: {e}")
    names = a.evals or [n for n, e in all_evals.items() if not e.get("optional")]
    unknown = [n for n in names if n not in all_evals]
    if unknown:
        ap.error(f"unknown eval(s) {', '.join(unknown)}; there are {', '.join(all_evals)}")
    evals = [all_evals[n] for n in names]
    if a.dry_run:
        p = plan(evals, a.arms)
        print(f"{len(evals)} eval(s) × {len(a.arms)} project type(s); caps per pair: "
              f"{a.max_tokens} tokens, {a.max_seconds} s")
        for r in p["rows"]:
            print(f"  {r['eval']:<14} {r['arm']:<20} {r['sessions']} session(s), {r['turns']} turn(s), "
                  f"{r['probes']} probe(s), {r['grader_calls']} grader call(s), up to {r['consolidations']} consolidation(s)"
                  + (", plus approvals" if r["approvals"] else "")
                  + (", plus referee runs" if r["referees"] else ""))
        extra = " and approvals" if any(r["approvals"] for r in p["rows"]) else ""
        print(f"agent calls: {p['agent_calls']} (plus the consolidations{extra}), grader calls: {p['grader_calls']}")
        return
    if not a.standin:
        need = []
        if a.claude_token_file and a.claude_key_file:
            ap.error("give --claude-token-file or --claude-key-file, not both")
        if not (a.claude_token_file or a.claude_key_file):
            need.append("--claude-token-file or --claude-key-file (the Claude arms and the grader)")
        if a.claude_key_file and "research" in a.arms:
            # the research flow's supervisor hands its sign-in file to the
            # workers it spawns; an API key gives it none to hand on
            ap.error("the research type needs --claude-token-file: its workers sign in from the supervisor's "
                     "credentials file, which an API key does not provide")
        if "researcher-pi" in a.arms and not (a.pi_model and a.pi_key_file):
            need.append("--pi-model and --pi-key-file (the pi arm)")
        if need:
            ap.error("a real run needs " + ", ".join(need) + " (or --standin)")
    # a TERM (or a hang-up) still runs the clean-up: projects never outlive the run
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(130))
    Bench(a).run(evals)


if __name__ == "__main__":
    main()
