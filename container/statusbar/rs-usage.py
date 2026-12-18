#!/opt/conda/bin/python3
"""RS's usage tally: the tokens and dollars Claude Code and pi used in one
container, headless runs included, added up from the agents' own logs.
Staged root-owned at /usr/local/lib/rs/rs-usage.py in every project container
and agent box, beside the activity recorder (rs-activity.py), which starts it,
detached, when a turn or a session ends, when an agent process exits and when
the container starts. It takes no arguments.

Each run reads what every log gained since the last one and writes
/workspace/.rs/usage.json: per agent and model, all-time sums and one entry
per UTC day of the last DAYS days. What was read is kept in
/workspace/.rs/usage.sqlite, so a log deleted later stays counted. A log is
known by its path below its agent's log folder, which may be a folder or a
link to one.

- Claude Code writes a call's line several times: each message id counts once.
  Its dollars come from rs-usage-prices.json, applied to each call; a call of
  a model that is not there has no dollars (`unpriced`).
- When a session closes, Claude Code writes its own totals per model into the
  session's log (a `cost-state` line). They include background calls the log
  has no line for. Where they cost more than the session's calls up to there,
  the difference is added on the closing day; of several closing records only
  the largest difference is. A killed and resumed session's record can be
  lower than its calls, and adds nothing. A forked session's log repeats its
  parent's calls and its record includes them: they count once, and the record
  is compared with what both sessions hold.
- pi writes each call once, with its own dollars.

A database it cannot use is left as it is and nothing is written. It prints
nothing and always exits 0, like the recorder.
"""
import datetime
import fcntl
import json
import os
import re
import sqlite3
import stat
import sys
import time

WORKSPACE = "/workspace"
RS_DIR = ".rs"
DB_NAME = "usage.sqlite"
SUMMARY_NAME = "usage.json"
SUMMARY_VERSION = 1
PRICES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rs-usage-prices.json")
LOCK = f"/dev/shm/rs-usage-{os.getuid()}"
CLAUDE_LOGS = "~/.claude/projects"
PI_HOME = "~/.local/share/pi-agent/agent"      # unless PI_CODING_AGENT_DIR
DAYS = 30                        # the window the usage page shows, today included
NICE = 19                        # the lowest priority: nothing waits for a tally
# Claude Code can write a turn's last lines after its Stop hook has started (by
# up to 90 ms, measured on 2.1.325), and a closing record 200 ms after the
# SessionEnd of a /clear. A tally that missed them would show them only at the
# next one, so each waits a second first; nothing waits for the tally.
SETTLE_S = 1
MAX_COUNT = 2 ** 53              # the largest whole number every JSON reader keeps exactly
# Two float sums of the same calls differ in their last digits: a difference
# below this (a millionth of a dollar) is none.
SAME_USD = 1e-6
# A model id's date and bracketed suffix: the same model at the same price,
# and Claude Code's own totals can name it with or without them.
MODEL_TAIL = re.compile(r"(-[0-9]{8})?(\[[^\]]*\])?$")
TIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z")

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (agent, path, pos, last, PRIMARY KEY (agent, path));
CREATE TABLE IF NOT EXISTS calls (agent, id, session, model, ts, input, output,
    cache_write, cache_read, usd, PRIMARY KEY (agent, id)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS calls_by_session ON calls (session, model, ts);
CREATE TABLE IF NOT EXISTS closings (session, model, ts, input, output,
    cache_write, cache_read, usd, UNIQUE (session, model, ts, usd));
CREATE TABLE IF NOT EXISTS shared (session, other, until, PRIMARY KEY (session, other));
"""


# -- reading a line ----------------------------------------------------------
# Each raises ValueError on a field it cannot take; the line is then skipped.

def _count(v) -> int:
    if v is None:
        return 0
    if type(v) is int and 0 <= v <= MAX_COUNT:
        return v
    raise ValueError("not a count")


def _usd(v) -> float:
    if type(v) in (int, float) and 0 <= v <= MAX_COUNT:
        return float(v)
    raise ValueError("not an amount")


def _text(v) -> str:
    if isinstance(v, str) and v and v.isprintable():
        return v
    raise ValueError("not a name")


def _time(v) -> str:
    if isinstance(v, str) and TIME_RE.fullmatch(v):
        return v
    raise ValueError("not a time")


def claude_usd(prices: dict, model: str, u: dict, w5: int, w1h: int) -> "float | None":
    p = prices["models"].get(model)
    if p is None:
        return None
    fresh, read = _count(u.get("input_tokens")), _count(u.get("cache_read_input_tokens"))
    factor = 1
    if u.get("speed") == "fast":
        if "fast" not in p:
            return None
        factor = p["fast"]
    if "above" in p and fresh + read + w5 + w1h > p["above"]["prompt_tokens"]:
        p = p["above"]
    tokens = (fresh * p["input"] + w5 * p["cache_write_5m"] + w1h * p["cache_write_1h"]
              + read * p["cache_read"] + _count(u.get("output_tokens")) * p["output"])
    searches = _count((u.get("server_tool_use") or {}).get("web_search_requests"))
    return tokens * factor / 1e6 + searches * prices["web_search"]


def claude_line(db, prices: dict, d: dict, session: str, last: str) -> None:
    """One parsed line of a Claude Code log; `last`: the time of the log's
    last timed line, which places a closing record (it carries none)."""
    if d.get("type") == "cost-state":
        totals: dict = {}
        for name, u in d["modelUsage"].items():
            row = [_count(u.get("inputTokens")), _count(u.get("outputTokens")),
                   _count(u.get("cacheCreationInputTokens")),
                   _count(u.get("cacheReadInputTokens")), _usd(u.get("costUSD"))]
            model = MODEL_TAIL.sub("", _text(name))
            totals[model] = [a + b for a, b in zip(totals.get(model, [0] * 5), row)]
        for model, row in totals.items():
            db.execute("INSERT OR IGNORE INTO closings VALUES (?,?,?,?,?,?,?,?)",
                       (session, model, _time(last), *row))
        return
    if d.get("type") != "assistant" or not d["message"].get("usage"):
        return
    m = d["message"]
    u = m["usage"]
    written = _count(u.get("cache_creation_input_tokens"))
    w1h = _count((u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens"))
    model = MODEL_TAIL.sub("", _text(m.get("model")))
    add_call(db, "claude", _text(m.get("id")), session, model, _time(d.get("timestamp")),
             (_count(u.get("input_tokens")), _count(u.get("output_tokens")), written,
              _count(u.get("cache_read_input_tokens"))),
             claude_usd(prices, model, u, max(0, written - w1h), w1h))


def pi_line(db, d: dict, session: str) -> None:
    """One parsed line of a pi log. Only the calls' own lines: a subagent
    tool's result repeats what the subagent's own log holds."""
    m = d.get("message") or {}
    if d.get("type") != "message" or m.get("role") != "assistant" or not m.get("usage"):
        return
    u = m["usage"]
    ts = _time(d.get("timestamp"))
    model = _text(m.get("model"))
    if m.get("provider"):
        model = f"{_text(m['provider'])}/{model}"
    usd = (u.get("cost") or {}).get("total")
    # pi's ids are short and unique in one session only; a forked session's
    # log repeats its parent's lines, id and time alike.
    add_call(db, "pi", f"{_text(d.get('id'))} {ts}", session, model, ts,
             (_count(u.get("input")), _count(u.get("output")), _count(u.get("cacheWrite")),
              _count(u.get("cacheRead"))),
             None if usd is None else _usd(usd))


def add_call(db, agent: str, cid: str, session: str, model: str, ts: str,
             tokens: tuple, usd: "float | None") -> None:
    if not any(tokens):             # an error message's line carries zeros: no call
        return
    new = db.execute("INSERT OR IGNORE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (agent, cid, session, model, ts, *tokens, usd)).rowcount
    if new or agent != "claude":
        return
    # A copy in a fork's log, or, with the fork read first, in its parent's:
    # the two sessions share their calls up to here.
    owner, = db.execute("SELECT session FROM calls WHERE agent = ? AND id = ?",
                        (agent, cid)).fetchone()
    if owner != session:
        db.executemany("INSERT INTO shared VALUES (?,?,?) ON CONFLICT DO UPDATE"
                       " SET until = max(until, excluded.until)",
                       ((session, owner, ts), (owner, session, ts)))


# -- reading the logs ---------------------------------------------------------

def read_log(db, prices: dict, agent: str, path: str, rel: str, pos: int, last: str) -> None:
    """The whole lines of one log from `pos` on; a last line still being
    written waits for the next run. A log shorter than what was read was
    written anew: read from its start (a call counted already is skipped)."""
    st = os.stat(path)
    if st.st_size == pos or not stat.S_ISREG(st.st_mode):
        return
    if st.st_size < pos:
        pos, last = 0, ""
    # Claude: <folder>/<session>.jsonl, its subagents below <folder>/<session>/
    parts = rel.split("/")
    main = len(parts) <= 2
    session = parts[-1 if main or agent == "pi" else 1].removesuffix(".jsonl")
    with open(path, "rb") as fh:
        fh.seek(pos)
        for line in fh:
            if not line.endswith(b"\n"):
                break
            pos += len(line)
            if b'"usage"' not in line and not (
                    agent == "claude" and main
                    and (b'"timestamp"' in line or b'"cost-state"' in line)):
                continue
            try:
                d = json.loads(line)
                if agent == "pi":
                    pi_line(db, d, session)
                    continue
                if isinstance(d.get("timestamp"), str):
                    last = d["timestamp"]
                claude_line(db, prices, d, session, last)
            except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                continue
    db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (agent, rel, pos, last))


def read_logs(db, prices: dict) -> None:
    known = {(a, p): (pos, last) for a, p, pos, last in db.execute("SELECT * FROM files")}
    pi_home = os.environ.get("PI_CODING_AGENT_DIR") or PI_HOME
    for agent, root in (("claude", CLAUDE_LOGS), ("pi", os.path.join(pi_home, "sessions"))):
        root = os.path.expanduser(root)
        for folder, _, names in os.walk(root):
            for name in names:
                if not name.endswith(".jsonl"):
                    continue
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, root)
                try:
                    read_log(db, prices, agent, path, rel, *known.get((agent, rel), (0, "")))
                except OSError:
                    continue            # gone or unreadable: the next run tries again


# -- the sums -----------------------------------------------------------------

def family(links: dict, session: str, ts: str) -> "dict[str, str]":
    """{session: until}: the session itself up to `ts`, and every session it
    shares calls with, directly or through another (a fork of a fork), each
    up to the last call they share."""
    reach = {session: ts}
    todo = [session]
    while todo:
        at = todo.pop()
        for other, until in links.get(at, ()):
            until = min(until, reach[at])
            if until > reach.get(other, ""):
                reach[other] = until
                todo.append(other)
    return reach


def closing_differences(db) -> "dict[tuple, tuple]":
    """{(session, model): (closing time, tokens, dollars, family)}: what Claude
    Code's own totals hold beyond the calls up to that closing, the session's
    and those it shares with a fork's parent. Worked out from all the calls
    every time, so a call read after the closing record it belongs to is never
    counted twice, and the order the logs are read in does not matter."""
    links: dict = {}
    for session, other, until in db.execute("SELECT * FROM shared"):
        links.setdefault(session, []).append((other, until))
    found: dict = {}                # every difference, per session and model
    best: dict = {}
    for session, model, ts, *own in db.execute("SELECT * FROM closings ORDER BY ts, usd"):
        reach = family(links, session, ts)
        for other, until in reach.items():
            had = db.execute(
                "SELECT coalesce(sum(input), 0), coalesce(sum(output), 0),"
                " coalesce(sum(cache_write), 0), coalesce(sum(cache_read), 0), total(usd)"
                " FROM calls WHERE agent = 'claude' AND session = ? AND model = ? AND ts <= ?",
                (other, model, until)).fetchone()
            own = [a - b for a, b in zip(own, had)]
            if other == session or (other, model) not in found:
                continue
            # a fork's record also carries what the parent's closing added
            # before the fork: before the parent's next call of its own
            later, = db.execute("SELECT min(ts) FROM calls WHERE agent = 'claude'"
                                " AND session = ? AND ts > ?", (other, until)).fetchone()
            before = [d for t, d in found[other, model] if later is None or t < later]
            if before:
                own = [a - b for a, b in zip(own, max(before, key=lambda d: d[-1]))]
        if own[-1] <= SAME_USD:
            continue
        own = [max(0, n) for n in own]
        found.setdefault((session, model), []).append((ts, own))
        if own[-1] > best.get((session, model), (None, None, 0))[2] + SAME_USD:
            best[session, model] = (ts, own[:-1], own[-1], reach)
    return best


def summary(db, now: datetime.datetime) -> dict:
    agents: dict = {"claude": {}, "pi": {}}
    first = (now.date() - datetime.timedelta(days=DAYS - 1)).isoformat()

    def add(agent, model, day, tokens, usd, unpriced) -> None:
        m = agents[agent].setdefault(model, {"total": _zero(), "days": {}})
        for c in [m["total"]] + ([m["days"].setdefault(day, _zero())] if day >= first else []):
            for k, v in zip(("input", "output", "cache_write", "cache_read"), tokens):
                c[k] += v
            c["usd"] += usd
            c["unpriced"] += unpriced

    for agent, model, day, *tokens, usd, unpriced in db.execute(
            "SELECT agent, model, substr(ts, 1, 10), sum(input), sum(output), sum(cache_write),"
            " sum(cache_read), total(usd), sum(usd IS NULL) FROM calls GROUP BY 1, 2, 3"):
        add(agent, model, day, tokens, usd, unpriced)
    covered: dict = {}
    for (_, model), (ts, tokens, usd, reach) in closing_differences(db).items():
        add("claude", model, ts[:10], tokens, usd, 0)
        for session, until in reach.items():
            covered[session, model] = max(until, covered.get((session, model), ""))
    # the differences hold the dollars of the calls that had no price
    for (session, model), until in covered.items():
        for day, n in db.execute(
                "SELECT substr(ts, 1, 10), count(*) FROM calls WHERE agent = 'claude'"
                " AND session = ? AND model = ? AND ts <= ? AND usd IS NULL GROUP BY 1",
                (session, model, until)):
            add("claude", model, day, (0, 0, 0, 0), 0, -n)
    since = db.execute("SELECT substr(min(ts), 1, 10) FROM calls").fetchone()[0]
    return {"version": SUMMARY_VERSION, "since": since,
            "updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "agents": agents}


def _zero() -> dict:
    return {"input": 0, "output": 0, "cache_write": 0, "cache_read": 0, "usd": 0.0,
            "unpriced": 0}


def open_rs_dir() -> int:
    """/workspace/.rs, made if missing, never through a link."""
    wfd = os.open(WORKSPACE, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.mkdir(RS_DIR, 0o777, dir_fd=wfd)
        except FileExistsError:
            pass
        return os.open(RS_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=wfd)
    finally:
        os.close(wfd)


def write_summary(dfd: int, data: dict) -> None:
    """usage.json by a temp name and a rename, never through a link; it takes
    the process umask, as the recorder's activity.json does."""
    tmp = f".{SUMMARY_NAME}.{os.getpid()}.tmp"
    try:
        os.unlink(tmp, dir_fd=dfd)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=dfd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.rename(tmp, SUMMARY_NAME, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dfd)
        except OSError:
            pass
        raise


# -- one run at a time --------------------------------------------------------

def _lock_file(name: str) -> int:
    return os.open(f"{LOCK}.{name}", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)


def take_turn() -> bool:
    """Hold the run lock until this process ends. With a run in progress one
    start waits for it; a start that finds one waiting leaves, because the
    waiting one has read nothing yet and will see its lines too."""
    waiting = _lock_file("next")
    try:
        fcntl.flock(waiting, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    fcntl.flock(_lock_file("run"), fcntl.LOCK_EX)
    os.close(waiting)
    return True


def main() -> None:
    os.nice(NICE)
    time.sleep(SETTLE_S)            # before the lock: whoever holds it reads later
    if not take_turn():
        return
    with open(PRICES, encoding="utf-8") as fh:
        prices = json.load(fh)
    dfd = open_rs_dir()
    db = sqlite3.connect(os.path.join(WORKSPACE, RS_DIR, DB_NAME), isolation_level=None)
    db.executescript(SCHEMA)
    db.execute("BEGIN IMMEDIATE")
    read_logs(db, prices)
    db.execute("COMMIT")
    write_summary(dfd, summary(db, datetime.datetime.now(datetime.timezone.utc)))


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
