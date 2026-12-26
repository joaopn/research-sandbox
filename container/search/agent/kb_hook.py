#!/usr/bin/env python3
"""The search agent's PreToolUse hook: what earlier searches learned about a
site, given on the first call that opens one of its pages.

Claude Code runs it (the managed settings the image bakes,
managed-settings.d/rs-kb-hook.json), and in a search on pi RS's extension
does (pi_tool_hooks.ts), before every call of a tool that opens
a page by its address — `fetch_page`, `browser_navigate`, `browser_tabs` —
on a plain, browser or stealth server of any exit (`plain`, `stealth_2`, …),
with the call as JSON on stdin. On the FIRST such call to a site in this
search (the site: the address's host, lower case, without a leading `www.`,
as tools.site_of keys it) it reads the site's entry from the knowledge file
the service wrote into the search's volume (its approved rules and its
learned start for this search's kind):

  - the site has a start on a tier above the call's (plain < browser <
    stealth; the call's tier is its server's name without the exit's
    number): the call is denied, once, its reason the site's rules and start
    and the tier to call again on;
  - otherwise the call goes ahead, with the site's rules and start added for
    the model (nothing when the site has neither).

A call that opens a keyed provider's address (tools.KEYED: the operator stored
an API key for it) in a browser is denied every time, with the plain server
that asks that provider: a browser carries no key, and the limit of the key is
not gone round. On the plain tier such a call is never moved to a browser by
the site's start.

Every later call to that site goes ahead with nothing added. The sites
already given are listed in the search's volume (GIVEN_PATH, in its out
folder: the agent's own user writes it, and nothing of the search reads it
but this hook — the model has no file tool, the plain tier's tool server
never writes that name, and the browser sidecars see only the files folder;
the service never reads it). A list changed under the hook only gives a
site's notes again or not at all: what they hold is the operator's approved
text, read from a file the search cannot change.

Anything the hook cannot read (no knowledge file — the service's store is
damaged —, a call without an address) lets the call go ahead with nothing
added. Stdlib only (the image's Python), run with -I: it imports tools.py
from its own baked folder by path.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import sys

AGENT_DIR = "/opt/rs-search-agent"
sys.path.insert(0, AGENT_DIR)
import tools  # noqa: E402  — site_of, KNOWLEDGE_PATH, OUT_DIR, keyed_at (the plain tier's own)

GIVEN_PATH = os.path.join(tools.OUT_DIR, "kb-given.txt")
# A tool the hook is called for, as the agent names it: the server (a tier,
# and in a VPN search the exit's position) and the tool (the managed
# settings' matcher and pi_tool_hooks.ts OPENS_A_PAGE — MIRRORS).
CALL_RE = re.compile(r"^mcp__(plain|browser|stealth)(?:_([1-9][0-9]*))?__"
                     r"(fetch_page|browser_navigate|browser_tabs)$")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
TIER_RANK = {"plain": 0, "browser": 1, "stealth": 2}
# The tool that opens a page on each tier.
OPENER = {"plain": "fetch_page", "browser": "browser_navigate", "stealth": "browser_navigate"}
TIER_SHOWN = {"plain": "the plain fetch", "browser": "the browser", "stealth": "the stealth browser"}
# What the service tells the agent (its environment, which both agents
# hand their hooks): the browser tiers this search has (run.sh's RS_SEARCH_TIERS; the
# plain tier always), and in a VPN search each of its exits' position, which
# names its servers (RS_SEARCH_LANES, a JSON object; service.py — MIRROR).
TIERS_UP = {"plain", *os.environ.get("RS_SEARCH_TIERS", "").split()}
try:
    LANES = json.loads(os.environ.get("RS_SEARCH_LANES") or "{}")
except ValueError:
    LANES = {}
LANES = LANES if isinstance(LANES, dict) else {}


def exit_text(name) -> str:
    """An exit's name as the instructions write it (service.py exit_text —
    MIRROR): a JSON string, its backticks as \\u0060."""
    return json.dumps(str(name), ensure_ascii=False).replace("`", "\\u0060")


def _given(site: str) -> bool:
    """Whether the site's notes were given already in this search; marks it
    given. One lock over the list (the agent may run calls side by side)."""
    os.makedirs(tools.OUT_DIR, exist_ok=True)
    fd = os.open(GIVEN_PATH, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.seek(0)
        if site in f.read().split("\n"):
            return True
        f.write(site + "\n")
        f.flush()
    return False


def _entry(site: str) -> dict | None:
    """The site's entry of the knowledge file ({"rules", "start"}), or None
    (no file, or nothing for the site)."""
    try:
        with open(tools.KNOWLEDGE_PATH, "rb") as f:
            known = json.loads(f.read())
        e = known["sites"].get(site)
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return None
    return e if isinstance(e, dict) and (e.get("rules") or e.get("start")) else None


def _start_text(start: dict) -> str:
    where = TIER_SHOWN.get(start.get("tier"), "an unknown tier")
    if "exit" in start:
        where += f" through the exit {exit_text(start['exit'])}"
    return f"its last successful visit ({start.get('at')}) used {where}"


def notes_text(site: str, entry: dict) -> str:
    lines = [f"What earlier searches learned about {site}:"]
    for r in entry.get("rules") or []:
        lines.append(f"- A rule the operator approved: when {r.get('situation')}: "
                     f"{r.get('action')}" + (f" (note: {r['note']})" if r.get("note") else ""))
    if entry.get("start"):
        st = _start_text(entry["start"])
        lines.append("- " + st[:1].upper() + st[1:] + ".")
    return "\n".join(lines)


def _deny(reason: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def keyed_text(provider: dict) -> str:
    """Why a browser does not open a keyed provider's address, and what does."""
    name = provider["name"]
    return (f"This call was not run: {name} is asked only with the operator's API key, which a "
            "browser does not carry, and a browser is no way round the key's limit. "
            + (f"Use `mcp__{tools.KEYED_SERVER}__{OPENER['plain']}` for this address."
               if tools.KEYED_SERVER else
               "The exit that asks it did not come up, so this search does not ask it: go on "
               "with other sources."))


def decide(call: dict) -> dict | None:
    """The hook's answer for one PreToolUse call (its stdout JSON), or None
    (nothing: the call goes ahead as it is)."""
    m = CALL_RE.match(str(call.get("tool_name") or ""))
    args = call.get("tool_input") if isinstance(call.get("tool_input"), dict) else {}
    url = args.get("url")
    if m is None or not isinstance(url, str):
        return None
    # A browser takes an address without its scheme as an https one.
    keyed = tools.keyed_at(url.strip() if SCHEME_RE.match(url.strip())
                           else "https://" + url.strip())
    if keyed and m.group(1) != "plain":
        return _deny(keyed_text(keyed))
    if not url.strip().lower().startswith(("http://", "https://")):
        return None
    site = tools.site_of(url)
    if site is None or _given(site):
        return None
    entry = _entry(site)
    if entry is not None and keyed:
        entry = {"rules": entry["rules"]} if entry.get("rules") else None
    if entry is None:
        return None
    tier, lane = m.group(1), m.group(2)
    text = notes_text(site, entry)
    start = entry.get("start") or {}
    want = start.get("tier")
    if want in TIER_RANK and TIER_RANK[want] > TIER_RANK[tier] and want in TIERS_UP:
        # The server to call again on: the start's exit's when this search
        # has it, else this call's exit's (in a normal search, the tier's).
        n = LANES.get(start.get("exit")) if lane else None
        n = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else lane
        server = want + (f"_{n}" if lane else "")
        return _deny(text + f"\nThis call was not run: open {site}'s first page on "
                     f"{TIER_SHOWN[want]} instead, with `mcp__{server}__{OPENER[want]}`.")
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                   "permissionDecisionReason": "what earlier searches learned",
                                   "additionalContext": text}}


def main() -> int:
    try:
        call = json.loads(sys.stdin.read())
        out = decide(call) if isinstance(call, dict) else None
    except Exception as e:  # noqa: BLE001 — a hook failure never stops the call
        sys.stderr.write(f"rs-kb-hook: {type(e).__name__}\n")
        return 0
    if out is not None:
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
