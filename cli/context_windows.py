"""Per-model settings shared by the broker and rs-sandbox. File access and
Claude's offline alias lookup run as the agent, inside its own container."""
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


MODEL = {"pi": re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:~@+/-]+"),
         "claude": re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]*")}
TIERS = ("opus", "sonnet", "haiku", "fable")


def validate(changes, agents=MODEL):
    if not isinstance(changes, dict):
        raise ValueError("Context needs a token count per model.")
    for key, n in changes.items():
        agent, _, model = key.partition(":")
        if agent not in MODEL or not MODEL[agent].fullmatch(model):
            raise ValueError("Choose a Claude model or a pi provider/model for Context.")
        if agent not in agents:
            raise ValueError(f"Context needs {agent} in this container.")
        if n is not None:
            if type(n) is not int or n <= 0 or n > 2**53 - 1:  # exact integers in both agents
                raise ValueError("Context must be a positive whole number of tokens.")
            if agent == "claude" and n < 100000:
                raise ValueError("Claude Code needs at least 100,000 tokens.")
    return changes


def parse(flags):
    changes = {}
    for flag in flags or ():
        key, sep, value = flag.partition("=")
        if not sep or (value and not re.fullmatch("[0-9]+", value)):
            raise ValueError("Use AGENT:MODEL=TOKENS or AGENT:MODEL= to reset Context.")
        changes[key] = int(value) if value else None
    return validate(changes)


def flags(changes):
    return [f"--context={k}={'' if n is None else n}" for k, n in changes.items()]


def add_argument(parser):
    parser.add_argument("--context", action="append", metavar="AGENT:MODEL=TOKENS",
                        help="Context for claude:model or pi:provider/model. Repeat for more models; leave tokens empty to reset.")


def canonical(changes, aliases):
    out = {}
    for key, n in validate(changes).items():
        agent, model = key.split(":", 1)
        if agent == "claude":
            model = model.removesuffix("[1m]")
            key = "claude:" + aliases.get(model, model)
        out[key] = n
    return validate(out)


def applied(record, result, edits):
    # Resolve aliases only with the release that actually applied the edits.
    # Persist its full ids so a box re-run retains earlier versions separately.
    aliases = view({}, result).get("context_aliases", {})
    if aliases:
        record["context_aliases"] = aliases
    saved = canonical(record.get("contexts", {}), aliases)
    saved.update(canonical(edits, aliases))
    record["contexts"] = {key: n for key, n in saved.items() if n is not None}
    for key in edits:
        record.get("contexts_pending", {}).pop(key, None)


def merge(record, changes):
    # An agent update may have changed what an alias means since the last
    # read. Keep the requested names (including resets) until application.
    record.setdefault("contexts_pending", {}).update(canonical(changes, {}))


def view(record, current=None):
    """Only allow model ids, token counts and numeric price tiers across the relay."""
    current = current or {}
    try:
        pending = validate(record.get("contexts_pending", {}))
        tiers = current.get("context_tiers", {})
        aliases = current.get("context_aliases", record.get("context_aliases", {}))
        aliases = {k: v for k, v in aliases.items() if k in TIERS
                   and isinstance(v, str) and MODEL["claude"].fullmatch(v)
                   and ("context_aliases" in current or "claude:" + k not in pending)}
        values = {**validate(current.get("contexts", record.get("contexts", {}))),
                  **canonical(pending, aliases)}
        defaults = {}
        for key, n in current.get("context_defaults", {}).items():
            agent, _, model = key.partition(":")
            if agent in MODEL and MODEL[agent].fullmatch(model) and type(n) is int and 0 < n <= 2**53 - 1:
                defaults[key] = n
        return {"contexts": values, "context_aliases": aliases,
                "context_defaults": defaults,
                "context_tiers": {k: v for k, v in tiers.items()
                                  if MODEL["pi"].fullmatch(k) and isinstance(v, list)
                                  and len(v) == 3 and all(type(x) in (float, int)
                                      and math.isfinite(x) and x > 0 for x in v)},
                "contexts_pending": bool(record.get("contexts_pending")),
                "contexts_unread": bool(current.get("contexts_unread"))}
    except (ValueError, TypeError, AttributeError, OverflowError):
        return {"contexts": {}, "contexts_unread": True}


def execute(container, user, agent, limit, timeout, changes=None, pair=None):
    """Send the same stdlib program to either kind of container. No file text
    or process diagnostics come back across the boundary."""
    try:
        args = [agent, limit, timeout, changes, pair]
        result = subprocess.run(["docker", "exec", "-u", user, "-e", f"HOME=/home/{user}",
                                 container, "/opt/conda/bin/python", "-I", "-c",
                                 Path(__file__).read_text(), json.dumps(args)],
                                capture_output=True, timeout=timeout)
        if not result.returncode and len(result.stdout) <= limit:
            out = json.loads(result.stdout)
            if isinstance(out, dict):
                return out
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        pass
    return {"contexts_unread": True}


def _object(obj, key):
    sub = obj.setdefault(key, {})
    if not isinstance(sub, dict):
        raise ValueError
    return sub


def _load(path, limit, optional=False):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        if optional:
            return {}
        raise
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError
        text = f.read(limit + 1)
    if len(text) > limit:
        raise ValueError
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError
    return data


def _save(path, data, limit):
    text = json.dumps(data, indent=2, allow_nan=False) + "\n"
    if len(text) > limit:
        raise ValueError
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        try:
            f.write(text)
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _resolve(alias, timeout):
    # The installed release chooses the version. Never load a user's sign-in,
    # hooks, project, or settings, and never send a prompt to a provider.
    binary = Path.home() / ".local/bin/claude"
    p = subprocess.run([binary, "--bare", "-p", "--verbose", "--output-format", "stream-json",
                        "--model", alias, "/autocompact"], cwd="/", timeout=timeout,
                       env={"HOME": "/", "PATH": "/usr/bin:/bin",
                            "ANTHROPIC_API_KEY": "offline", "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
                            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}, capture_output=True)
    full = window = None
    for line in p.stdout.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        if row.get("subtype") == "init" and MODEL["claude"].fullmatch(row["model"]):
            full = row["model"].removesuffix("[1m]")
        if row.get("type") == "result" and not row.get("is_error") and isinstance(row.get("result"), str):
            # Older releases print '1m tokens (default for this model)',
            # newer ones 'auto (400k tokens)'. Ignore the actual threshold.
            match = re.match(r"Auto-compact window for [^\n:]+: (?:auto \()?([0-9]+)([km]?) tokens\b",
                             row["result"], re.I)
            if match:
                window = int(match[1]) * {"": 1, "k": 1000, "m": 1000000}[match[2].lower()]
    if not full:
        raise ValueError
    return full, window


def _claude(data, changes, timeout):
    entries = _object(data, "modelSettings")
    if not all(isinstance(v, dict) for v in entries.values()):
        raise ValueError
    # On a live read, match alias and full-id rows even before the first
    # override. A write needs only the requested aliases and tier fallbacks.
    aliases, defaults = {}, {}
    for a in TIERS:
        if not changes or a in changes or "autoCompactWindow" in entries.get(a, {}):
            full, window = _resolve(a, timeout)
            aliases[a] = full
            if window:
                defaults["claude:" + full] = window
    for name, n in changes.items():
        key = aliases.get(name, name)
        if n is None:
            for k in [key, *(a for a, full in aliases.items() if full == key)]:
                if k in entries:
                    _object(entries, k).pop("autoCompactWindow", None)
        else:
            _object(entries, key)["autoCompactWindow"] = n
    values = {k: v["autoCompactWindow"] for k, v in entries.items()
              if "autoCompactWindow" in v and MODEL["claude"].fullmatch(k)}
    for a, full in aliases.items():
        if a in values and full not in values:
            values[full] = values[a]
    return values, aliases, defaults


def _pi(data, changes):
    providers = _object(data, "providers")
    for provider in providers.values():
        if not isinstance(provider, dict) or not isinstance(provider.get("modelOverrides", {}), dict):
            raise ValueError
        if not all(isinstance(v, dict) for v in provider.get("modelOverrides", {}).values()):
            raise ValueError
    for name, n in changes.items():
        p, m = name.split("/", 1)
        overrides = _object(_object(providers, p), "modelOverrides")
        if n is not None:
            _object(overrides, m)["contextWindow"] = n
        elif m in overrides:
            _object(overrides, m).pop("contextWindow", None)
    return {f"{p}/{m}": spec["contextWindow"] for p, provider in providers.items()
            for m, spec in provider.get("modelOverrides", {}).items()
            if "contextWindow" in spec and MODEL["pi"].fullmatch(f"{p}/{m}")}


def _prices(store):
    out = {}
    for p, provider in store.items():
        for model in provider.get("models", []):
            cost = model.get("cost", {})
            for tier in cost.get("tiers", []):
                if cost.get("input") and cost.get("output"):
                    out[p + "/" + model["id"]] = [tier["inputTokensAbove"],
                        tier["input"] / cost["input"], tier["output"] / cost["output"]]
                    break
    return out


def _inside(agent, limit, timeout, changes, pair):
    pi = Path.home() / ".local/share/pi-agent/agent"
    path = pi / "models.json" if agent == "pi" else Path.home() / ".claude/settings.json"
    data = _load(path, limit, optional=agent == "pi")
    edits = {k.split(":", 1)[1]: n for k, n in canonical(validate(changes or {}, [agent]), {}).items()}
    out = {}
    if agent == "pi":
        values = _pi(data, edits)
    else:
        values, out["context_aliases"], out["context_defaults"] = _claude(data, edits, timeout)
        env = data.get("env", {})
        out["claude"] = {"model": data.get("model"), "effortLevel": data.get("effortLevel"),
                         "env": {k: env[k] for k in ("ANTHROPIC_MODEL", "CLAUDE_CODE_EFFORT_LEVEL") if k in env},
                         "modelSettings": {k: {"effortLevel": v["effortLevel"]}
                                           for k, v in data["modelSettings"].items() if "effortLevel" in v}}
    out["contexts"] = validate({agent + ":" + k: v for k, v in values.items()})
    if agent == "pi":
        settings = _load(pi / "settings.json", limit)
        if pair:
            for key, value in pair.items():
                if value:
                    settings[key] = value
                else:
                    settings.pop(key, None)
            _save(pi / "settings.json", settings, limit)
        out["pi"] = {k: settings.get(k) for k in ("defaultProvider", "defaultModel", "defaultThinkingLevel")}
        if not changes:
            try:
                store = _load(pi / "models-store.json", limit, optional=True)
                out["context_defaults"] = {f"pi:{p}/{m['id']}": m["contextWindow"]
                                           for p, provider in store.items() for m in provider.get("models", [])
                                           if type(m.get("contextWindow")) is int}
                out["context_tiers"] = _prices(store)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
                pass  # The catalogue is optional; the UI has a generic warning.
    if edits:
        _save(path, data, limit)
    return out


if __name__ == "__main__":
    if sys.argv[1] == "defaults":
        _, aliases, defaults = _claude({}, {}, int(sys.argv[2]))
        print(json.dumps({"context_aliases": aliases, "context_defaults": defaults}))
    else:
        print(json.dumps(_inside(*json.loads(sys.argv[1])), allow_nan=False))
