#!/opt/conda/bin/python3
"""rs-search — RS's search service, inside its own container.

Runs as root in the `rs-search` container (container/search/boot.sh starts it
once the inner Docker answers), and does three things:

  - the caller-facing MCP server on SERVICE_PORT, behind the MCP gateway's
    `search` entry (MCP_PATH) and, while the VPN version is on, its
    `search-vpn` entry (MCP_VPN_PATH, the same tools; a search asked there
    is a VPN search): submit a question, check a search, collect its result,
    and a file route (GET <path>/files/<search id>/<file>) under the server's
    registered path, which is where the gateway relays a caller's
    `/search/files/...` (`/search-vpn/files/...`). It hands over only a
    file the search's report names as a source's saved file, of a kind the
    delivered settings allow (FILE_KINDS). The caller is the
    `<project>/<consumer>` the gateway puts in CALLER_HEADER (the gateway
    strips any copy a caller sends). Searches are keyed on the caller's
    PROJECT and on the path they were asked through: another project's
    search is "not found", whatever its id, and the caller's own search
    asked through the other path is refused with that path's server name
    (its files are not found);
  - each search, in the inner Docker: a private network, one search-agent
    container, a browser sidecar per browser tier that is on, and a named
    volume for its files, all named after the search id and removed BY NAME
    once the caller collected the result or the operator cleared it. At
    start, whatever an earlier run left is found by label and removed by
    name. SearXNG (the plain tier's web search) runs beside them and is
    connected to a second, internal network of each search that only the
    search's agent joins (never to the search's own network, where its
    sidecars are), never the searches to each other;
  - while the VPN's exits are delivered (the host delivers them only while
    the VPN version is ticked), one VPN gateway per exit (kernel WireGuard,
    NET_ADMIN only), each with its own tunnel and its own background check,
    and a second SearXNG routed through the first exit's gateway. A VPN
    search (one asked through MCP_VPN_PATH) gets, for every exit whose
    tunnel is up when it starts, that exit's own sidecars (the plain tier
    too, over HTTP) on a network of the search and that exit, `--internal`,
    each routed through that exit's gateway by the service and
    resolving through its tunnel; its tool list names each server after its
    tier and exit, and its instructions list the exits in order and say how
    to go from one to the next. Its agent reaches only its sidecars and, by a
    network of its own, its model provider. With a tunnel down its gateway
    routes nothing (`unreachable`); with none up, a VPN search fails before
    it starts;
  - each security review the host hands over: one agent container on a
    network of its own, with the prompt and the diff in a volume it cannot
    write, waiting in the same queue as the searches. The host fetches the
    diff and judges the answer.

The search agent is Claude Code or pi, as the delivered settings say when the
search is submitted (AGENTS); a search never changes agent. Both get the same
tool servers, instructions and site notes (agent/run.sh); Claude Code signs in
with the operator's Claude account, pi with the account of its model's provider.

`service.py put NAME` / `drop NAME` (the host, over `docker exec -i`) write or
remove one of the files the host hands over (accounts, settings, token, pi's
API keys, provider API keys, VPN configuration) in RUN_DIR;
`service.py admin status|clear|ensure|vpn|vpn-apply|list|test`, `admin
vpn-renew FINGERPRINT` (an exit's, exit_fingerprint), `admin account-ready
ACCOUNT` (an account's id) and `admin view|stop ID` ask the running server
from inside the container (the admin routes answer 127.0.0.1 only): the
operator's list of waiting and running searches, a read-only view of one
search's work, stopping one, testing the sign-in of one of the operator's
accounts (its body on stdin) and setting one back to ready.
`admin review-submit|review-wait` (each its body on stdin) are the host's:
hand over a security review, and wait for what becomes of it.
`admin ask` (its body on stdin), `admin conversations|conversations-clear`
and `admin conversation|conversation-delete ID` are the Search page's Quick
Ask: the operator's own questions, searches in the same queue under a project
no caller can be, collected by the service itself at their end and kept, with
their answers, in conversations on a volume of their own.
`admin kb|kb-clear` and `admin kb-site|kb-approve|kb-reject|kb-rule-edit|
kb-rule-remove|kb-forget` (each its body on stdin) are the Search page's Agent KB, kept on that
volume too: the rules searchers suggested (an inbox the operator approves,
edits or rejects), the rules the operator approved, and each site's learned
start for normal and for VPN searches. A search gets the approved rules and
its kind's starts in a knowledge file the service writes into its volume at
its start; at its end the service reads the rules it suggested (a capped,
hardened read) into the inbox, and derives each site's start from the calls
it saw succeed on the report's sources (the searcher never writes a start).

Stdlib only (the dind image's conda Python).
"""

from __future__ import annotations

import collections
import contextlib
import copy
import errno
import hashlib
import http.client
import ipaddress
import itertools
import json
import math
import os
import re
import secrets
import select
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --- names (MIRRORS of cli/search.py where noted) ------------------------------

PORT = 8080                                   # search.SERVICE_PORT
MCP_PATH = "/mcp"                             # search.MCP_PATH
MCP_VPN_PATH = "/mcp-vpn"                     # search.MCP_VPN_PATH
# Each caller-facing path: whether its searches are VPN searches.
MCP_PATHS = {MCP_PATH: False, MCP_VPN_PATH: True}
FILES_SUFFIX = "/files/"
# The servers' names on the gateway, as the tool descriptions and refusals
# name them (search.MCP_SERVER_NAME / MCP_VPN_SERVER_NAME — MIRRORS).
SERVER_NAMES = {False: "search", True: "search-vpn"}
CALLER_HEADER = "X-RS-Caller"                 # search.CALLER_HEADER
RUN_DIR = "/run/rs-search"                    # search.SERVICE_RUN_DIR
SETTINGS_PATH = os.path.join(RUN_DIR, "settings.json")
TOKEN_PATH = os.path.join(RUN_DIR, "claude.env")
# The VPN configuration (search.VPN_FILE_NAME — MIRROR): its keys reach only
# the VPN gateway container, over `docker exec` stdin.
VPN_PATH = os.path.join(RUN_DIR, "vpn.json")
# The operator's provider API keys (search.PROVIDERS_FILE_NAME — MIRROR): an
# env file of one line, PROVIDERS_ENV (search.provider_keys_env writes it,
# agent/tools.py reads it), with each keyed provider's name, hosts, paths (if
# any), where its key goes and its note (if any); handed to each search's plain tier through `--env-file`, never
# on a command line. Absent while no key is stored.
PROVIDERS_PATH = os.path.join(RUN_DIR, "provider-keys.env")
PROVIDERS_ENV = "RS_SEARCH_PROVIDERS"          # search.PROVIDERS_ENV
PROVIDERS_VERSION = 1                          # search.PROVIDER_KEYS_VERSION
# The API keys of the model providers searches on pi sign in to
# (cli/search.py writes the file — MIRROR): {"version": PI_KEYS_VERSION,
# "keys": {provider: key}}, a provider being the part of a pi model before its
# first `/`. A search gets the one key of its model's provider
# (agent_sign_in). Absent while no key is stored.
PI_KEYS_PATH = os.path.join(RUN_DIR, "pi-keys.json")
PI_KEYS_VERSION = 1
# The operator's accounts, without a credential (cli/accounts.py service_record
# writes the file — MIRROR): {"version": ACCOUNTS_VERSION, "accounts": {id:
# {"at_once", "state", "limit"}}}, an id being account_id's.
ACCOUNTS_PATH = os.path.join(RUN_DIR, "accounts.json")
ACCOUNTS_VERSION = 1
ACCOUNT_STATES = ("ready", "refused", "limit", "sign_in_again")    # accounts.STATES
ACCOUNT_ID_RE = re.compile(r"\A(?:claude-anthropic-oauth|pi-[A-Za-z0-9._-]+-api|pi-openai-codex-login)\Z")
NO_SUCH_ACCOUNT = "the runner was not handed that account"
DELIVERED = ("accounts.json", "settings.json", "claude.env", "vpn.json", "provider-keys.env",
             "pi-keys.json")
# The agents a search can run on (cli/search.py — MIRROR; /admin/status names
# them, and the host saves none that is not there): each one's name in a text,
# its download on the host (search.SERVICE_AGENT_DIST + /<agent>), where it is
# mounted in the agent's container and its launcher in it (agent/run.sh —
# MIRRORS).
CLAUDE, PI = "claude", "pi"
AGENTS = (CLAUDE, PI)
AGENT_SHOWN = {CLAUDE: "Claude", PI: "pi"}
AGENT_DIST = {a: f"/opt/agent-dist/{a}" for a in AGENTS}
AGENT_MOUNT = {a: f"/opt/{a}" for a in AGENTS}
AGENT_LAUNCHER = {a: f"local/bin/{a}" for a in AGENTS}
# pi's thinking levels (cli/search.py — MIRROR); "" is pi's own default.
PI_THINKING = ("", "off", "minimal", "low", "medium", "high", "xhigh", "max")
STATE_DIR = "/var/lib/rs-search"              # this container's own disk
SEARXNG_DIR = os.path.join(STATE_DIR, "searxng")

AGENT_IMAGE = os.environ.get("RS_SEARCH_AGENT_IMAGE", "")
SEARXNG_IMAGE = os.environ.get("RS_SEARCH_SEARXNG_IMAGE", "")
# The browser tiers (search.TIER_NAMES — MIRROR) and the image of each one's
# sidecar (search.BROWSER_IMAGE / STEALTH_IMAGE, handed over by the host).
TIER_NAMES = ("browser", "stealth")
DEFAULT_TIERS = {"browser": True, "stealth": False}      # search.default_tiers — MIRROR
SIDECAR_IMAGES = {"browser": os.environ.get("RS_SEARCH_BROWSER_IMAGE", ""),
                  "stealth": os.environ.get("RS_SEARCH_STEALTH_IMAGE", "")}
# The stealth browser's download, mounted read-only here by the host
# (search.SERVICE_STEALTH_BROWSER_DIR — MIRROR), and where a stealth sidecar
# reads it (Dockerfile.stealth XDG_CACHE_HOME — MIRROR): camoufox's own folder
# is STEALTH_FOLDER in it. FONTCONFIG_DIR is the one folder in that a start of
# the browser writes to; the download makes it last (stealth-fetch.py), so a
# download that has it is complete.
STEALTH_BROWSER_DIR = "/var/lib/rs-search-stealth-browser"
SIDECAR_BROWSER = "/opt/camoufox-cache"
STEALTH_FOLDER = "camoufox"
FONTCONFIG_DIR = "fontconfig"
# The file without which camoufox deletes its folder as an older version's
# (camoufox's multiversion.COMPAT_FLAG).
STEALTH_FLAG = ".0.5_FLAG"
# The VPN gateway's image (search.VPN_IMAGE).
VPN_IMAGE = os.environ.get("RS_SEARCH_VPN_IMAGE", "")

# Every inner thing of one search is named SEARCH_PREFIX + its id and carries
# ID_LABEL; leftovers are found by the label and removed by the name.
SEARCH_PREFIX = "rs-search-s-"
ID_LABEL = "research.search.id"
PROJECT_LABEL = "research.search.project"
ID_RE = re.compile(r"^[0-9a-f]{16}$")
SEARXNG_CONTAINER = "rs-search-searxng"
SEARXNG_NETWORK = "rs-search-sx"
SEARXNG_ALIAS = "searxng"                     # agent/tools.py SEARXNG_URL's host
SEARXNG_LABEL = "research.search.searxng"
# A search's second network, internal (no route out), named after the search
# with this suffix and labelled like its other things: only the search's
# agent and SearXNG are on it. SearXNG is on every search's such network, so
# it is kept off the search's own network, where the browser sidecars'
# tool servers listen: nothing outside a search reaches its browsers.
SEARXNG_NET_SUFFIX = "-sx"
# A search's browser sidecar is named SEARCH_PREFIX + its id + "-" + its tier
# (sidecar_name), carries ID_LABEL like the search's other things, and
# TIER_LABEL naming its tier.
TIER_LABEL = "research.search.tier"
# The uid:gid the agent and the sidecars run as (each image's own user).
RUN_AS = "1000:1000"
AGENT_UID = 1000
# The sidecars' tool server: its port and path (Dockerfile.browser's
# ENTRYPOINT, stealth-start.py TOOL_PORT — MIRRORS), and where each mounts the
# search volume's files folder as its output folder (Dockerfile.browser /
# stealth-start.py OUTPUT_DIR — MIRROR).
SIDECAR_PORT = 8931
SIDECAR_PATH = "/mcp"
SIDECAR_OUTPUT = "/output"
# What a stealth sidecar mounts besides: the download, which it cannot change, and
# a folder of its own where the browser's start writes its font settings.
STEALTH_MOUNTS = ["-v", f"{STEALTH_BROWSER_DIR}:{SIDECAR_BROWSER}:ro",
                  "--tmpfs", f"{SIDECAR_BROWSER}/{STEALTH_FOLDER}/{FONTCONFIG_DIR}:"
                             f"uid={AGENT_UID},gid={AGENT_UID},mode=0755"]
# The plain tier's tool server, as the agent's tool list names it (the
# server's file is in the agent image).
PLAIN_SERVER = {"type": "stdio", "command": "python3", "args": ["/opt/rs-search-agent/tools.py"]}
# In a VPN search the plain tier runs as a third sidecar (the same tool
# server, served over HTTP on SIDECAR_PORT; agent/tools.py --http — MIRROR):
# every tool that touches a site runs on the VPN's route, and the agent's own
# container keeps only its route to its model provider.
PLAIN_TIER = "plain"
PLAIN_SIDECAR_CMD = ["python3", "/opt/rs-search-agent/tools.py", "--http"]
# The browser tools that act outside a page, refused on every browser tier's
# server a search lists (agent_settings; agent/managed-settings.json denies
# them by the normal search's names, agent/run.sh PI_DENIED on pi —
# MIRRORS): browser_install fetches a
# browser binary into the sidecar, browser_file_upload and browser_drop hand
# the sidecar's own files to a page, browser_run_code_unsafe runs code in the
# tool server's process.
BROWSER_DENIED_TOOLS = ("browser_install", "browser_file_upload", "browser_drop",
                        "browser_run_code_unsafe")

# --- the VPN's exits and their gateways --------------------------------------------
# The VPN is an ordered list of exits (the host delivers them only while the
# VPN version is ticked), each a name and a WireGuard configuration. Each
# exit has one gateway container inside this service, named
# VPN_GATEWAY_PREFIX + the exit's fingerprint (exit_fingerprint: its name
# has no length or character bound a container name could carry) and
# labelled with VPN_LABEL and EXIT_LABEL (the exit's name): kernel WireGuard
# with NET_ADMIN and IPv4 forwarding only (vpn/up.sh). The gateways share one network, their way to their VPN
# servers (through this container's egress and RS's router, which lets each
# server's UDP port out; each gateway takes nothing in there but its own
# server's answers and forwards nothing from there); each joins its exit's
# network of every VPN search, which is `--internal` (no way out but the one
# the service sets: through that gateway), and the FIRST exit's gateway also
# the network of the VPN's own SearXNG.
VPN_GATEWAY_PREFIX = "rs-search-vpn-"
# The one gateway of the release before exits (no EXIT_LABEL): an earlier
# run's is removed at start like the others.
V1_GATEWAY = "rs-search-vpn"
VPN_WAN_NETWORK = "rs-search-vpn-wan"
VPN_LABEL = "research.search.vpn"
# The exit a gateway, or a VPN search's sidecar or network, belongs to.
EXIT_LABEL = "research.search.exit"
# What an exit's name never holds (Unicode categories): the controls and the
# line and paragraph separators (it is written on one line: a log line, a
# docker label read back line by line, the searcher's instructions), and a
# lone surrogate (no text; it has no UTF-8 form). The rule cli/search.py
# exit_name_problem applies (its _EXIT_NAME_REFUSED and its lone-surrogate
# check — MIRROR).
_EXIT_NAME_REFUSED = ("Cc", "Zl", "Zp", "Cs")
# An exit's fingerprint (exit_fingerprint): the SHA-256 of its name, in hex.
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{%d}$" % (2 * hashlib.sha256().digest_size))
# The names exits had before any name was allowed: an earlier run's gateway
# is named VPN_GATEWAY_PREFIX + such a name (and carries it as its
# EXIT_LABEL); gateways_present finds it and the sweep removes it by name.
OLD_EXIT_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
VPN_SCRIPTS = "/opt/rs-search-vpn"        # Dockerfile.vpn — MIRROR
# How often a VPN search tries one site through each exit, when the host sent
# none (search.DEFAULT_TRIES_PER_EXIT — MIRROR).
DEFAULT_TRIES_PER_EXIT = 1
# The VPN searches started since the service did: each one takes the next
# number, which says which of its exits it starts with (run_search).
VPN_TURNS = itertools.count()
# The kinds of file a search may hand over to its asker (the names are
# search.FILE_KINDS — MIRROR), each as the answers name it. A PDF is known by
# its first bytes, whatever its name (a page saved as .pdf is not one); the
# others by their name's ending, and what is left is `other`.
FILE_KINDS = {"pdf": "PDF files", "html": "HTML pages", "text": "text files",
              "json": "JSON files", "xml": "XML files", "csv": "CSV files",
              "other": "files of any other kind"}
PDF_START = b"%PDF-"
KIND_ENDINGS = {".html": "html", ".htm": "html", ".txt": "text", ".json": "json",
                ".xml": "xml", ".csv": "csv"}
# What is handed over when the host sent no usable choice: PDFs only.
DEFAULT_FILE_KINDS = {k: k == "pdf" for k in FILE_KINDS}
# The VPN's SearXNG: the web search of VPN searches, routed through the
# first exit's gateway (its own `--internal` network holds it and that
# gateway), joined to each VPN search's SearXNG network, where only that
# search's first exit's plain-tier sidecar is (whose tool server takes no new
# connection from there).
SEARXNG_VPN_CONTAINER = "rs-search-searxng-vpn"
SEARXNG_VPN_NETWORK = "rs-search-vpn-sx"
SEARXNG_VPN_DIR = os.path.join(STATE_DIR, "searxng-vpn")
# A VPN search's agent's own way out (the model provider), named after the
# search with this suffix, which only the agent is on.
OUT_NET_SUFFIX = "-out"
# A VPN search's network of one exit, named after the search with this
# infix and the exit's position in the search (exit_net_name), `--internal`,
# labelled with LANE_LABEL: that exit's sidecars, its gateway and the agent
# are on it.
EXIT_NET_INFIX = "-x-"
# A VPN search's per-exit pieces (its sidecars, its networks and its tool
# servers' names) carry the exit's POSITION in that search (1, 2, …, fixed at
# its start), never the exit's name: the agent reaches a sidecar by its
# container name, a DNS label of at most 63 characters, and the server's
# name is inside every tool name, so an exit's name, which has no length
# bound, is kept out of both. The search keeps which exit each position is
# (AgentStream.set_exits). LANE_LABEL carries the position, EXIT_LABEL the
# exit's name.
LANE_LABEL = "research.search.lane"
LANE_RE = re.compile(r"^[1-9][0-9]*$")
# The one-shot helper with which an older version of the service set a
# sidecar's route, named after the search with this suffix and labelled like
# its things: one it left in the kept Docker store is removed with its search.
ROUTE_SUFFIX = "-route"
# A container's network namespace as Docker names it (`SandboxKey`): a file in
# Docker's own folder, named by the sandbox's id. It is gone once the
# container has stopped, so a route never lands in another namespace.
NETNS_RE = re.compile(r"/(?:var/)?run/docker/netns/[0-9a-f]+")
# WireGuard drops a session this many seconds after its handshake
# (REJECT_AFTER_TIME, the protocol's own constant): a tunnel whose last
# handshake is older carries nothing until it shakes hands again.
VPN_SESSION_MAX_AGE_S = 180
# How long a check of the tunnel waits for a renewed handshake. WireGuard
# sends its handshake at once and repeats it after 5 seconds when unanswered
# (REKEY_TIMEOUT); a handshake is one round trip to the VPN server (well under
# a second). Six seconds covers the first try and one repeat; a VPN search
# with a dead tunnel fails after this long. The page's status never waits it:
# the check runs in the background and the page reads its last result.
VPN_HANDSHAKE_WAIT_S = 6
# Why a VPN search does not run (its outcome's reason starts so).
VPN_NOT_UP = "no VPN exit's tunnel is up: "
# Where a search's volume is mounted in its agent container, and the two
# folders the agent's tool server writes (agent/tools.py — MIRROR).
AGENT_VOLUME_MOUNT = "/search"
FILES_DIR = "files"
OUT_DIR = "out"
REPORT_NAME = "report.json"
TRACE_NAME = "trace.jsonl"
# Where a review's volume is mounted (read-only) in its agent's container, and
# the two files in it (agent/review.sh — MIRROR; the host's prompt names the
# diff by this path, container/reviewer/prompts.json).
REVIEW_VOLUME_MOUNT = "/work"
REVIEW_PROMPT_NAME = "prompt.md"
REVIEW_DIFF_NAME = "diff.patch"
# A review's own managed settings, in this service's image (Dockerfile.service
# — MIRROR), bound over the ones of the agent's image: Claude Code's highest
# scope, so its bypassPermissions does not override the deny. Read, Grep and
# Glob stay, so that it finds its way in the diff; what executes, writes or
# reaches the network is denied.
REVIEW_MANAGED_SETTINGS = "/opt/rs-search/review-managed-settings.json"
CLAUDE_MANAGED_SETTINGS = "/etc/claude-code/managed-settings.json"
# The names the tool server gives saved files (agent/tools.py — MIRROR); a
# file of any other name in the folder is not offered (the agent can write
# its volume, so its contents are untrusted).
FILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
PROJECT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")

# --- bounds ----------------------------------------------------------------------

# The whole of one search. A literature question at high effort runs tens of
# tool calls and many minutes; at half this a deep search on a slow model is
# cut off mid-way, at ten times a search agent that loops holds a slot (and
# spends tokens) for most of a working day. The search is then stopped and
# collected as failed, with whatever it saved.
SEARCH_MAX_S = 3600
# The whole of one security review, from its start (not from when it was
# queued); past it the review is stopped and failed. At half, a deep review of
# a big diff with many reads is cut off; at ten times a wedged agent holds a
# slot, and the account's tokens, for hours.
REVIEW_MAX_S = 900
# One docker CLI call of the service (create, connect, inspect, remove). Each
# takes milliseconds to a second on a healthy inner daemon; the bound only
# keeps a hung daemon from holding a search's thread (or a caller's request)
# for ever. At half a loaded host could still fail a removal; at ten times a
# caller's collect would hang for many minutes before saying so.
DOCKER_CALL_S = 60
# The whole start of a search, from its slot taken to its agent's container
# started. Measured: about 17 s on a quiet disk, and about 2 minutes for the
# slowest one that still came up, on a very busy one. At half, such a slow
# start is cut off as it is about to succeed; at ten times a start on a
# stalled machine holds its account's slot, and every search waiting behind
# it, for most of an hour before it fails anyway.
SEARCH_START_MAX_S = 300
# How often a call of a start looks whether the operator stopped the search or
# the start's time is over: what a Stop waits at most before the start ends.
# A look is a lock and a clock read; shorter only spins, and at ten times a
# Stop feels unanswered.
START_CHECK_S = 0.25
# How often a queued job re-reads how many run at once on its account: a change
# saved under Services → Accounts is picked up within this many seconds. Shorter
# only spins; longer leaves a freed-up slot idle that long.
QUEUE_RECHECK_S = 5
# The longest one search_wait call waits before it answers with the searches'
# states. It must stay under the callers' own per-call MCP tool timeout, or the
# caller's client gives up first and the agent reads a bare timeout error
# instead of the states. Measured (a stand-in model calling a scratch HTTP MCP
# tool that never answers): Claude Code 2.1.325 (the shipped build) and 2.1.332
# both give up at 60 s ("The operation timed out."), pi 1.5.0 (the pin) and
# 1.6.1 at 60 s ("MCP request timed out after 60000ms", one try, no retry).
# RS sets neither MCP_TOOL_TIMEOUT nor a per-server timeout for a project's or
# a box's agents, so 60 s is what every caller has. The client's clock runs
# from its request to the reply, so the bound leaves room for building the
# reply after the wait (one docker volume inspect per listed search, tens of
# milliseconds each, bounded only by DOCKER_CALL_S on a hung daemon) and the
# gateway's hop: 15 s of margin. At half this a caller waiting out a long queue
# makes twice the calls (each a turn of its own); at ten times every long wait
# would end in the client's timeout instead of an answer.
WAIT_MAX_S = 45
# A question rides the search agent's environment, i.e. one argument of its
# `docker run`, which Linux caps at 128 KiB (MAX_ARG_STRLEN). 32k characters
# stay under that in any UTF-8 (at most 4 bytes each). A real question is a
# paragraph; a pasted document belongs in a file, not the question.
QUESTION_MAX_CHARS = 32 * 1024
# A review's request body (`admin review-submit`'s stdin): the diff, at most
# REVIEW_DIFF_MAX_BYTES (cli/rscore.py — MIRROR; the host refuses a longer
# one), of which the JSON takes at most 6 bytes per byte (a control character,
# or a byte that is no UTF-8, as one \u escape), plus a prompt of at most
# QUESTION_MAX_CHARS characters (it is one argument of the agent's command
# line, which has the same cap) at 12 bytes each, and the short fields (names
# and one title line, under a KiB).
REVIEW_DIFF_MAX_BYTES = 512 * 1024
REVIEW_BODY_MAX_BYTES = REVIEW_DIFF_MAX_BYTES * 6 + QUESTION_MAX_CHARS * 12 + 1024
# A reviewer's whole answer: a verdict of a few sentences and one sentence per
# finding, a few KB. This holds some 250 findings; at half a long list on a big
# diff could already be refused, at ten times one verdict is hundreds of KB in
# the host's record of reviews, which the page loads. A longer answer fails the
# review: a cut one is no verdict (cli/rscore.py _REVIEW_TEXT_MAX — MIRROR).
REVIEW_TEXT_MAX_CHARS = 64 * 1024
# What the service reads back from a search's volume (the agent can write
# anything there): the report is a summary with every source, normally tens
# of KB — 1 MiB is about forty times that and still nothing for the service's
# memory; the trace is one short line per tool call — 4 MiB is tens of
# thousands of calls, far past any search inside SEARCH_MAX_S.
REPORT_MAX_BYTES = 1024 * 1024
TRACE_MAX_BYTES = 4 * 1024 * 1024
# The search agent's last output lines read back at its end: Claude Code's
# final `result` event is the last stdout line, and the few lines before it
# carry a sign-in or start-up failure (pi's is on stderr; how a run of pi's
# ended is read live, AgentStream.pi_end). More only costs memory.
AGENT_LOG_TAIL_LINES = 200
# One result text quoted back (an error message of the agent): enough for a
# sentence or two of the agent's own words.
AGENT_TEXT_MAX_CHARS = 2000
# What the host hands over (put, and the account of a test): a settings record or
# a one-line token, both well under a KiB; the cap only bounds a broken writer.
DELIVERY_MAX_BYTES = 64 * 1024
# A file download is streamed in pieces of this size (a buffer, not a limit).
PIECE = 65536
# The admin client's own bound (inside the container): one local request. The
# longest is the sign-in test (SIGN_IN_TEST_S for the agent's answer plus its few
# docker calls, a second or two each); every other request answers in well
# under a second, but for `review-wait`, which gets its WAIT_MAX_S on top. The
# host's own deadline (25 s, cli/rscore.py MCP_INLINE_DEADLINE_S) is the shorter
# bound of the page's requests and ends the exec first.
ADMIN_CALL_S = 30
# The caps on what the trace hands back per tool call (_trace_summary and the
# operator's view): a tool, tier or outcome name is a short word of RS's own
# (the longest is under 20 characters); a target is a query, an identifier or
# an address, which the tool server cuts at 500 — 300 keeps every real query
# and DOI whole and the start of a long address.
TRACE_NAME_MAX_CHARS = 40
TRACE_TARGET_MAX_CHARS = 300

# --- the browser sidecars -----------------------------------------------------------

# How long a search waits for its sidecars' tool servers to answer before its
# agent starts. Measured: Playwright's tool server answers about a second
# after its container starts (Chromium starts later, at the first page; the
# stealth sidecar starts camoufox's browser at its first connection, so its
# tool server comes up as fast). Thirty times that leaves room for a host
# starting several searches at once (each start is a Node process loading the
# tool server); past it the sidecar is taken as not coming, its tier is
# reported unavailable and the search runs without it. Much shorter fails a
# healthy sidecar on a loaded host; much longer makes every search whose
# sidecar is broken wait that long before it starts.
SIDECAR_READY_S = 30
# Between two checks of a sidecar that has not answered yet: a check is one
# local HTTP request and one docker inspect (milliseconds); a quarter second
# adds at most that to a search's start.
SIDECAR_POLL_S = 0.25
# One readiness request's own bound: a tool server that is up answers its
# initialize in milliseconds; one that accepted the connection but does not
# answer is retried at the next poll until SIDECAR_READY_S.
SIDECAR_PROBE_S = 2
# How much of a readiness answer is read (the initialize reply is about a
# KiB; the sidecar will render hostile pages later, so nothing it sends is
# read unbounded).
SIDECAR_PROBE_MAX_BYTES = 64 * 1024
# The browser tiers' tool calls a search keeps one by one (for the work view
# and the outcome's failures; every call is counted either way). A call is at
# least one model turn, which takes seconds (about two for the shortest), so
# SEARCH_MAX_S holds under 2000 of them; past this a search's further calls
# are counted but not kept. One kept call is at most about a KiB (the trace's
# caps), so a search keeps at most about 2 MiB of them.
BROWSER_CALLS_MAX = 2000
# The first line of an error the browser tier's tool returned, as a work
# entry's detail (the trace's cap for a detail).
BROWSER_DETAIL_MAX_CHARS = TRACE_TARGET_MAX_CHARS
# A tool_result in the agent's stream that is longer than STREAM_LINE_MAX_BYTES
# is skipped unread; its calls' ids are taken from its first piece (the
# result's id comes before its content). A tool's error message is a few
# hundred bytes, so a result of that length is a page's content: its calls
# are recorded as ok.
_TOOL_USE_ID_RE = re.compile(rb'"tool_use_id"\s*:\s*"([A-Za-z0-9_-]{1,100})"')
# The same of pi's stream, whose line for a call that returned starts so (its
# ids are the provider's, of no fixed length or alphabet); its other lines
# that name a call come after that one.
_PI_CALL_END_RE = re.compile(rb'\{"type":"tool_execution_end","toolCallId":"([^"]+)"')
NO_RESULT = "the search ended before the call returned"
# Why a file in the files folder is not offered (FILE_NAME_RE refuses its
# name; the browser saves a download under the page's own name, made safe
# for a path but not always this rule's: an accented letter, a leading dash).
DROPPED_WHY = ("its name is not one the service offers for download (letters, digits, "
               "dots, dashes and underscores, starting with a letter or a digit), so "
               "it is not listed; it is removed with the search")

# --- the agent's live output and the operator's view ------------------------------

# One line of the search agent's output stream as it is read live. The lines
# wanted are Claude Code's `assistant` events and pi's assistant `message_end`
# (one model message: its text, thinking and tool calls — tens of KB, a few
# hundred at the largest output settings) and Claude Code's final `result`.
# Tool results ride `user` events, and pi's `tool_execution_end` (the plain
# tier's up to its REPLY_MAX_CHARS, 250k characters; a browser snapshot of a
# long page past 50,000 characters or 25,000 tokens Claude Code saves to a
# file, and past 250k pi's stays cut, agent/pi_tool_hooks.ts), of which only
# an error is needed; pi's last lines repeat the whole run, and nothing is
# read from them. A line past this cap is skipped as it streams, never held
# whole.
# At half, a long final answer could be skipped (the count then keeps the sum
# per message instead of the result's totals); at ten times one search's
# reader could hold 10 MiB at once.
STREAM_LINE_MAX_BYTES = 1024 * 1024
# The operator's view is a tail, for checking how a search goes and spotting
# what broke, not for auditing it: the newest entries (tool calls and the
# agent's texts together), and of a text only its end. One turn is a text and
# one to three tool calls, so 10 entries show the last few turns, enough to
# see a failing tool and the agent's reaction to it; at half one retry loop
# fills the view, at ten times it becomes the audit it is not meant to be.
VIEW_TAIL_ENTRIES = 10
# How much of one of the agent's texts the view shows, from its end: all of
# what the service keeps of it (AGENT_TEXT_MAX_CHARS), a paragraph or two of
# the box, so a check reads the agent's reasoning and not only its last
# sentence (the maintainer asked for more than the first 300). A longer text
# would need the service to keep more of it per message.
VIEW_TEXT_TAIL_CHARS = AGENT_TEXT_MAX_CHARS
# The question as the operator's list shows it: one row of a table (the full
# question is in the view). At half a one-sentence question is cut mid-way; at
# ten times a row becomes a paragraph and a long queue's list grows by
# kilobytes per search.
LIST_QUESTION_MAX_CHARS = 200
# How many ended searches the operator's "Recent searches" list keeps, from the
# delivered settings' `recent` (search.DEFAULT_RECENT / search.RECENT_MAX —
# MIRRORS); a missing or bad value reads as the default.
DEFAULT_RECENT = 20
RECENT_MAX = 100
# A recent search's reason as its row keeps it (the page shows it on hover).
# Every reason RS writes itself is shorter (the longest, START_FAILED's, is
# under 200 characters) except the refused sign-in's, whose first 200 still
# say that the stored token was refused; the agent's own words after it are in
# the caller's search_check and the work view while the search is in the
# table. At half the sign-in sentence is cut before its point; at ten times
# 100 rows outgrow the 64 KiB the broker keeps its replies to (the list rides
# every read of the live table).
RECENT_REASON_MAX_CHARS = 200
# Reasons the operator's stop leaves (the caller's search_check and
# search_collect show them, worded like the timeout's).
STOPPED_QUEUED = "the {kind} was stopped by the operator before it started"
STOPPED_WITH_REPORT = "the search was stopped by the operator after it wrote its report"
STOPPED_NO_REPORT = "the search was stopped by the operator before it wrote a report"
STOPPED_REVIEW = "the review was stopped by the operator"
# Why a search's start ended before its agent ran (start_failed): what
# happened first, then the likely cause and what to do, for the agent that
# asked and for the operator's list, which shows RECENT_REASON_MAX_CHARS of it.
START_FAILED = ("the search did not start: {what}, so nothing was searched. The machine or "
                "its disk is probably very busy: wait some minutes before asking again")
NO_SUCH_SEARCH = "no search with that id is waiting or running"

# --- the operator's asks and their conversations ------------------------------------

# The identity an ask from the Search page is recorded under. A project name
# starts with a letter or a digit (PROJECT_RE, the gateway's caller header is
# checked against it), so no caller of the MCP server can ever be this
# project: an ask is never found, checked, downloaded from or collected by an
# agent.
OPERATOR_PROJECT = "-operator-"
OPERATOR_CONSUMER = "webui"
# Where the conversations are kept: a named volume of the service container
# (search.CONVERSATIONS_VOLUME at search.SERVICE_CONVERSATIONS_DIR — MIRROR),
# kept at Turn off like its inner Docker's. Only this service writes there,
# and nothing of a search reaches it.
CONVERSATIONS_DIR = "/var/lib/rs-search-conversations"
CONVERSATIONS_NAME = "conversations.json"
CONVERSATIONS_VERSION = 1
# Every conversation is kept until the operator deletes it or clears them
# all: no count and no size is capped, here or when the file is read (the
# file is the operator's own questions and their answers, written only by
# this service).
# One ask's request body (`admin ask`'s stdin): the question of at most
# QUESTION_MAX_CHARS characters as JSON, where one character can take 12 bytes
# (a character outside the BMP written as two \u escapes), plus the
# conversation id and the include flag (well under a KiB).
ASK_BODY_MAX_BYTES = QUESTION_MAX_CHARS * 12 + 1024
NO_SUCH_CONVERSATION = "no conversation with that id is kept"
TOO_LONG_TO_INCLUDE = ("this conversation is too long to include; start a new one or "
                       "untick the box")
CONVERSATIONS_DAMAGED = ("the conversations kept by the runner cannot be read "
                         "({why}), so none is shown and no question is asked until they "
                         "are cleared; Clear conversations removes the file")
ASK_LOST = "the runner stopped before this question was answered"
ASK_NOT_ENDED = "it had not ended when this question was asked"
# A search's metrics (AgentStream.metrics) when none were seen: an ask that
# was lost, and what an ask's view saved before they existed reads as.
NO_METRICS = {"context": None, "compactions": 0, "cost_usd": None}

# --- what searches learn: the Agent KB -------------------------------------------------

# The store (the rules searchers suggested and wait for the operator's
# decision, the rules the operator approved, and each site's learned starts),
# one file on the conversations' volume beside them, written and read only by
# this service as the conversations are (fresh temp + rename; a damaged file
# is kept as it is and named). Nothing in it is capped by count.
KB_NAME = "agent-kb.json"
KB_VERSION = 1
KB_DAMAGED = ("the Agent KB kept by the runner cannot be read ({why}), so none of "
              "it is shown, changed or given to searches, and no suggestion is added to it")
# What a search finds in its volume: the knowledge file, written by the
# service into the volume's root (the service's own: the search reads it and
# cannot change it; the service never reads it back), and the suggestions its
# plain-tier server appends in its out folder, one JSON line each
# (agent/tools.py KNOWLEDGE_PATH / SUGGESTIONS_PATH — MIRRORS).
KNOWLEDGE_NAME = "knowledge.json"
SUGGESTIONS_NAME = "suggestions.jsonl"
# The kinds of search a start is learned for (kept apart: a site that refuses
# this installation's address may answer a VPN exit's, and the other way), and
# the tiers a start names (the plain tier and the browser tiers).
KB_KINDS = ("normal", "vpn")
START_TIERS = (PLAIN_TIER, *TIER_NAMES)
# The asker an operator's own question shows (its project, OPERATOR_PROJECT,
# is no caller's); an agent's question shows "<project> / <consumer>".
OPERATOR_ASKER = "Quick Search (operator)"
# The caps on a suggested rule's text (agent/tools.py — MIRRORS; the host's
# cli/rscore.py _SEARCH_KB_* — MIRRORS). A site is a host name, which DNS caps
# at 253 characters. A situation names the wall in a sentence or two ("a
# cookie banner hides the PDF link on article pages" is under 60): at half a
# precise one with its kind of page is cut, at ten times a situation becomes
# a page the operator reads in the inbox. What to do and the note are a
# paragraph each, a few steps with a long address in them: at half the steps
# of a two-step wall with its address are cut, at ten times one rule is pages
# that every later search on its site reads.
SUGGESTION_SITE_MAX_CHARS = 253
SITUATION_MAX_CHARS = 500
ACTION_MAX_CHARS = 2000
NOTE_MAX_CHARS = 2000
# The whole suggestions file of one search (the search read hostile pages and
# can write its volume): one suggestion at its caps is 4753 characters, under
# 19 KiB as UTF-8 with its keys, and a search that met a few walls suggests a
# handful. This holds thirteen at their caps and far more real ones; at half,
# a search that suggested several long rules loses them all; at ten times one
# search could put megabytes into the inbox the page loads whole. A file past
# it, or not JSON lines of the shape RS writes, is dropped whole and logged.
SUGGESTIONS_MAX_BYTES = 256 * 1024
# The question a suggestion carries, as the operator's list rows show it.
KB_QUESTION_MAX_CHARS = LIST_QUESTION_MAX_CHARS
# One Agent KB request's body (the `admin kb-…` stdin): the four text fields
# at their caps as JSON, where one character can take 12 bytes (a character
# outside the BMP written as two \u escapes), plus the id, the kind and the
# keys (well under a KiB).
KB_BODY_MAX_BYTES = (SUGGESTION_SITE_MAX_CHARS + SITUATION_MAX_CHARS + ACTION_MAX_CHARS
                     + NOTE_MAX_CHARS) * 12 + 1024
# A site as the store keys it: a host name, lower case, in dot-separated
# labels of letters, digits and dashes, at most 63 each (agent/tools.py
# HOST_LABEL_RE — MIRROR).
HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
# A time in the store and its answers: ISO 8601 UTC, to the second.
KB_TIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
NO_SUCH_SUGGESTION = "no suggestion with that id waits in the inbox"
NO_SUCH_RULE = "no rule with that id is kept"
NO_SUCH_SITE = "the Agent KB holds nothing about that site"

# --- the sign-in test -----------------------------------------------------------------

# Claude's cheapest model: the test proves that the stored token signs in, not
# what a model can do (measured: ~2 s and $0.0006 for the call below). pi's
# test calls the model the operator names: which models a key reaches is the
# provider's to say.
SIGN_IN_TEST_MODEL = "haiku"
SIGN_IN_TEST_PROMPT = "Reply with the single word ok."
# How long the test waits for the agent's answer. Measured: ~2 s signed in, a few
# seconds to its error with a refused token (Claude Code's own start included);
# pi, against a stand-in provider, 2 to 7 s for either.
# It must fit inside the host's 25 s inline deadline with the docker calls
# around it (network and container made and removed, the exec itself: a few
# seconds on a loaded host). At half a cold start of the agent on a busy machine
# could be cut off; much longer and the host gives up before the answer.
SIGN_IN_TEST_S = 15

# --- the search agent's model and the caller's view -----------------------------

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "rs-search", "version": "1"}
INSTRUCTIONS = (
    "RS's search service. A search finds: it returns the items relevant to "
    "your question, ranked, each with one line on why it fits, and a passage it "
    "located with its page when the question asks for something inside "
    "documents; it does not return the items' content. search_submit hands a "
    "question to a searcher and returns a search id at once, with its place in "
    "the queue; the search runs elsewhere, so go on with your work, and when you need the answer "
    "wait for it with search_wait (it returns as soon as one of the searches "
    "you list ends) rather than calling search_check in a loop. Every "
    "caller's searches on one account wait their turn together, so a burst of "
    "submits waits behind everyone's searches. When a search has ended, "
    "search_collect returns a short overview, the ranked sources, what was "
    "tried and the files the search hands over. Cite the passages in the "
    "report; a further passage is found by a new search, and so is a "
    "follow-up, such as the works a paper cites. Download a file only when "
    "getting it was the point of the search (the PDF of a paper, for example). "
    "A search hands over only the files its sources name as `saved_as`, of the "
    "kinds this installation allows, which its answer names; the other pages it "
    "read are not handed over. To download a listed file, send an HTTP "
    "GET to this server's own address followed by /files/<search id>/<file "
    "name>, with the same Authorization header as for this server, BEFORE "
    "collecting without keep: collecting ends the search and removes its "
    "files.")

ENDED = ("done", "failed")
# The start of an answer's `next` when files are listed.
DOWNLOAD_FIRST = ("download a listed file only if getting that file was the point of the "
                  "search")
# The file route's refusal of any name it does not hand over.
NOT_HANDED_OVER = ("this file is not handed over. A search hands over only a file its report "
                   "names as a source's saved_as, of the kinds this installation allows "
                   "({kinds}); the other pages the search read are not handed over. Cite the "
                   "passages in the report (a source's quote and where); to find a further "
                   "passage, submit a new search")


def log(msg: str) -> None:
    sys.stdout.write(time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + msg + "\n")
    sys.stdout.flush()


def start_failed(what: str) -> str:
    return START_FAILED.format(what=what)


class StartEnded(Exception):
    """A search's start that may not go on; its text is the outcome's reason."""


class Start:
    """One search's start, while it lasts (`with`): every command the thread
    runs in it (docker, in_netns) ends it, by StartEnded, when Docker does not
    answer, when SEARCH_START_MAX_S is over or when the operator stopped the
    search. over() ends it once the agent's container runs."""

    def __init__(self, stopped) -> None:
        self.stopped = stopped
        self.deadline = time.monotonic() + SEARCH_START_MAX_S
        # The containers a Stop removes (run_search).
        self.containers: list[str] = []

    def __enter__(self) -> Start:
        _thread.start = self
        return self

    def __exit__(self, *exc) -> None:
        self.over()

    def over(self) -> None:
        _thread.start = None

    def check(self) -> None:
        if self.stopped():
            raise StartEnded(STOPPED_NO_REPORT)
        if time.monotonic() >= self.deadline:
            raise StartEnded(start_failed(
                f"its start took longer than {SEARCH_START_MAX_S / 60:g} minutes"))


_thread = threading.local()


def current_start() -> Start | None:
    """The start this thread is in, if any."""
    return getattr(_thread, "start", None)


@contextlib.contextmanager
def taking(lock: threading.Lock):
    """Hold a lock that is held across docker calls: a start waits for it only
    while it may go on."""
    start = current_start()
    while not lock.acquire(timeout=START_CHECK_S if start else -1):
        start.check()
    try:
        yield
    finally:
        lock.release()


def _command(argv: list[str], timeout: float,
             input: bytes | None = None) -> subprocess.CompletedProcess:
    """Run one command and wait for its end, at most `timeout` seconds
    (TimeoutExpired past it, the command killed); within a start, only while
    the start may go on (StartEnded)."""
    start = current_start()
    if start is None:
        return subprocess.run(argv, capture_output=True, timeout=timeout, input=input)
    start.check()
    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, stdin=subprocess.PIPE if input is not None else None,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            while True:
                try:
                    out, err = proc.communicate(input, timeout=START_CHECK_S)
                    return subprocess.CompletedProcess(argv, proc.returncode, out, err)
                except subprocess.TimeoutExpired:
                    input = None            # communicate keeps what it was given
                    start.check()
                    if time.monotonic() >= deadline:
                        raise
        except BaseException:
            proc.kill()
            raise


def docker(*args: str, timeout: float = DOCKER_CALL_S,
           input: bytes | None = None) -> subprocess.CompletedProcess:
    """One inner docker call. Never raises for docker's own failure (the
    caller reads returncode); a call past its bound is reported as failed,
    and within a search's start ends the start (StartEnded)."""
    try:
        return _command(["docker", *args], timeout, input)
    except subprocess.TimeoutExpired:
        if current_start() is not None:
            raise StartEnded(start_failed("the runner's Docker did not answer")) from None
        return subprocess.CompletedProcess(args, 124, b"", b"the inner docker did not answer in time")
    except OSError as e:
        return subprocess.CompletedProcess(args, 127, b"", (e.strerror or "docker").encode())


def first_line(r: subprocess.CompletedProcess) -> str:
    text = (r.stderr or r.stdout or b"").decode("utf-8", "replace")
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines[0][:300] if lines else f"exit {r.returncode}"


# --- delivered files ---------------------------------------------------------------

def read_settings() -> dict | None:
    """The settings the host delivered, or None (not delivered, or unusable:
    the host writes only valid ones). `vpn`: whether the VPN version is
    ticked (an older host sends none: off); `tries_per_exit`: how often a VPN
    search tries one site through each exit (an older host sends none: the
    default); `file_kinds`: which FILE_KINDS a search hands over (an older host sends
    none: the default). The searcher's `agent` (an older host sends none:
    Claude), with `model` and `effort` Claude's and `pi_model` and
    `pi_thinking` pi's."""
    try:
        with open(SETTINGS_PATH, "rb") as f:
            data = json.loads(f.read(DELIVERY_MAX_BYTES + 1))
        s = data["searcher"]
        if not (isinstance(s["name"], str) and isinstance(s["model"], str)
                and isinstance(s["effort"], str)
                and isinstance(data["contact"], str)):
            return None
        if s.setdefault("agent", CLAUDE) not in AGENTS \
                or not isinstance(s.setdefault("pi_model", ""), str) \
                or s.setdefault("pi_thinking", "") not in PI_THINKING:
            return None
        if (s["pi_model"] or s["agent"] == PI) and not all(s["pi_model"].partition("/")):
            return None                         # not `provider/model`
        kind = s.setdefault("account_kind", "api" if s["agent"] == PI else "oauth")
        if not valid_kind(s["agent"], pi_provider(s["pi_model"]), kind):
            return None
        r = data.get("recent")
        if isinstance(r, bool) or not isinstance(r, int) or not 0 <= r <= RECENT_MAX:
            data["recent"] = DEFAULT_RECENT     # missing (an older host) or bad
        t = s.get("tiers")
        if t is None:
            s["tiers"] = dict(DEFAULT_TIERS)                # an older host
        elif not (isinstance(t, dict) and set(t) == set(TIER_NAMES)
                  and all(isinstance(t[n], bool) for n in TIER_NAMES)):
            return None
        if not isinstance(data.setdefault("vpn", False), bool):
            return None
        n = data.get("tries_per_exit")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            data["tries_per_exit"] = DEFAULT_TRIES_PER_EXIT  # missing (an older host) or bad
        k = data.get("file_kinds")
        if not (isinstance(k, dict) and set(k) == set(FILE_KINDS)
                and all(isinstance(v, bool) for v in k.values())):
            data["file_kinds"] = dict(DEFAULT_FILE_KINDS)    # missing (an older host) or bad
        return data
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None


def vpn_on() -> bool:
    """Whether VPN searches can be asked: the VPN version ticked and at least
    one exit delivered (whether a tunnel is up is checked when a search
    starts)."""
    settings = read_settings()
    return bool(settings and settings["vpn"]) and bool(read_vpn())


VPN_OFF = ("the VPN version of the search service is off: the operator turns it on and "
           "adds a VPN exit on the Search page")


PROVIDERS_UNREADABLE = ("the provider API keys the host handed the runner "
                        "cannot be read; the operator stores them again on the Search "
                        "page (Settings → Provider API keys)")


def keyed_providers() -> list | None:
    """The providers the host delivered a key for, as [(name, [host, …],
    [path, …], about)], in the host's order ([] when no key is delivered):
    paths is [] when the key goes to the whole host, about the provider's
    note for the searcher or None. None when the file is there but not the
    one line the host writes. Never returns a key."""
    try:
        with open(PROVIDERS_PATH, "rb") as f:
            raw = f.read(DELIVERY_MAX_BYTES + 1)
    except FileNotFoundError:
        return []
    except OSError:
        return None
    try:
        text = raw.decode("ascii")
        key, sep, value = text.rstrip("\n").partition("=")
        if key != PROVIDERS_ENV or not sep or "\n" in value:
            return None
        data = json.loads(value)
        if not (isinstance(data, dict) and data.get("version") == PROVIDERS_VERSION
                and not isinstance(data.get("version"), bool)
                and isinstance(data.get("providers"), list) and data["providers"]):
            return None
        out = []
        for p in data["providers"]:
            if not (isinstance(p, dict) and isinstance(p.get("name"), str) and p["name"]
                    and isinstance(p.get("hosts"), list) and p["hosts"]
                    and all(isinstance(h, str) and site_of(h) == h for h in p["hosts"])
                    and ("paths" not in p
                         or (isinstance(p["paths"], list) and p["paths"]
                             and all(isinstance(x, str) and len(x) > 1 and x.startswith("/")
                                     and x.endswith("/") for x in p["paths"])))
                    and ("about" not in p or (isinstance(p["about"], str) and p["about"]))):
                return None
            out.append((p["name"], list(p["hosts"]), list(p.get("paths") or []),
                        p.get("about")))
        return out
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


def keyed_addresses(providers: list, server: str) -> str:
    """The keyed providers' names and addresses, never a key, for every plain
    server and the agent's hook (agent/tools.py KEYED_ENV — MIRROR): `server`
    is the one plain server that asks them, "" when it did not come up."""
    return json.dumps({"server": server, "providers": [
        {"name": name, "hosts": hosts, "paths": paths} for name, hosts, paths, _ in providers]},
        separators=(",", ":"))


def keys_note(providers: list, server: str) -> str:
    """What the searcher is told about the providers with a key (by name and
    address only, never the key), each one's own note (its free plan), and how
    their limits are respected, appended to its instructions by run.sh.
    `server`: as keyed_addresses takes it."""
    def where(hosts, paths):
        return ", ".join(h + x for h in hosts for x in paths) if paths else ", ".join(hosts)
    names = "; ".join(f"{name} ({where(hosts, paths)})" for name, hosts, paths, _ in providers)
    abouts = "".join(f" {name}: {about}" for name, _, _, about in providers if about)
    head = ("Provider API keys: the operator stored an API key for each of these "
            "providers: " + names + ". ")
    if not server:
        return (head + "One exit alone asks them, and it did not come up, so this search does "
                "not ask them: the tools of every other exit and every browser refuse their "
                "addresses. Do not look for another way to them. Go on with other sources, and "
                "say in your report's `tiers` that they were not asked, and why.")
    return (head + f"Every https request the tools of `{server}` make "
            "to an address under these (the scholarly database tools and the page fetch) "
            "carries the key stored for it (RS adds it; you never see it or send it "
            "yourself), so they get the keyed budget instead of the small one shared by "
            f"every keyless caller. Prefer these providers, through `{server}`, where they "
            "serve the question. No other server asks them: "
            + ("every browser refuses their addresses. " if server == PLAIN_TIER else
               "the other exits' tools and every browser refuse their addresses. ")
            + "The web search leaves out the engines of these providers. "
            + "Their limits are respected, never gone round: when one answers HTTP 429 (too many "
            "requests), RS does not ask it again until the time it named, or for the rest of "
            "the search when it named none, and a call until then is refused and says until "
            "when. Do not try it another way ("
            + ("" if server == PLAIN_TIER else "another exit, ")
            + "a browser, an address without the key): go on with other sources. Name that "
            "provider's limit in your report's `tiers`, without `blocked_by_address`: another address does not lift it."
            + abouts)


def valid_kind(agent: str, provider: str, kind: str) -> bool:
    if agent == PI:
        return kind == "api" or (kind == "login" and provider == LOGIN_PROVIDER)
    return agent == CLAUDE and kind == "oauth"


def account_id(agent: str, provider: str = "", kind: str = "api") -> str:
    """The id of the operator's account an agent signs in with
    (cli/accounts.py account_id — MIRROR)."""
    return f"pi-{provider}-{kind}" if agent == PI else "claude-anthropic-oauth"


def account_label(agent: str, provider: str = "", kind: str = "api") -> str:
    """The name of that account (cli/accounts.py label — MIRROR)."""
    return f"pi/{provider} ({kind.upper()})" if agent == PI else "claude code (OAUTH)"


def no_account(agent: str, provider: str = "", kind: str = "api") -> str:
    """Why an agent without its account does not run."""
    return (f"the runner has no account {account_label(agent, provider, kind)}: the "
            "operator adds it under Services → Accounts")


def account_refused(agent: str, provider: str = "", kind: str = "api") -> str:
    """Why a job that waited on an account whose credential was refused ends."""
    if kind == "login":
        return LOGIN_AGAIN
    return ("the provider refused the credential of the account "
            f"{account_label(agent, provider, kind)}, so nothing starts on it: the operator replaces "
            "the credential, or tests it again, under Services → Accounts")


def limit_reached(agent: str, provider: str, said: str, kind: str = "api") -> str:
    """Why a run that met its account's limit failed."""
    return (f"the limit of the account {account_label(agent, provider, kind)} is reached. "
            f"{AGENT_SHOWN[agent]} said: {said or 'nothing'}")


def read_accounts() -> dict | None:
    """The accounts the host delivered ({id: {"at_once", "state", "limit"}}),
    or None (not delivered, or not as the host writes them)."""
    try:
        with open(ACCOUNTS_PATH, "rb") as f:
            data = json.loads(f.read(DELIVERY_MAX_BYTES + 1))
        accounts = data["accounts"]
        if data["version"] != ACCOUNTS_VERSION or not isinstance(accounts, dict):
            return None
        for a in accounts.values():
            n, limit = a["at_once"], a["limit"]
            if isinstance(n, bool) or not isinstance(n, int) or n < 1 \
                    or a["state"] not in ACCOUNT_STATES:
                return None
            if limit is not None and not (
                    isinstance(limit["text"], str)
                    and (limit["until"] is None or _is_count(limit["until"]))):
                return None
        return accounts
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None


def account_at_once(account: str) -> int | None:
    """How many jobs run at once on an account, read now: 1 while the accounts
    cannot be read, None for an account that is not among them."""
    accounts = read_accounts()
    if accounts is None:
        return 1
    return accounts[account]["at_once"] if account in accounts else None


def token_present() -> bool:
    try:
        return stat.S_ISREG(os.stat(TOKEN_PATH).st_mode)
    except OSError:
        return False


def pi_provider(model: str) -> str:
    """The provider of a pi model (`provider/model`)."""
    return model.partition("/")[0]


def pi_key(provider: str) -> tuple[str | None, str | None]:
    """(the API key stored for a provider of pi's, None), or (None, why there
    is none to use). A key is one line of visible ASCII (it goes through an
    env file) that does not start with `!` (pi would run it as a command)."""
    try:
        with open(PI_KEYS_PATH, "rb") as f:
            data = json.loads(f.read(DELIVERY_MAX_BYTES + 1))
        keys = data["keys"] if data["version"] == PI_KEYS_VERSION else None
        key = keys.get(provider)
        if key is not None and not re.fullmatch(r"(?!!)[!-~]+", key):
            raise ValueError
    except FileNotFoundError:
        key = None
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return None, ("the API keys for pi that the host handed the runner cannot "
                      "be read; the operator hands them over again with Replace on any "
                      "account under Services → Accounts")
    if key is None:
        return None, no_account(PI, provider)
    return key, None


def agent_dist_problem(agent: str) -> str | None:
    """Why an agent's download cannot be used, or None (it is there)."""
    launcher = os.path.join(AGENT_DIST[agent], AGENT_LAUNCHER[agent])
    if os.path.exists(launcher) or os.path.islink(launcher):
        return None
    return f"the {AGENT_SHOWN[agent]} download is missing on the host"


# --- pi's account sign-in and job sockets -----------------------------------------

LOGIN_PROVIDER = "openai-codex"
LOGIN_ACCOUNT = "pi-openai-codex-login"
LOGIN_BOX = "rs-pi-openai-codex"
LOGIN_DIR = os.path.join(RUN_DIR, "codex")
LOGIN_CONTROL = os.path.join(LOGIN_DIR, "control.sock")
LOGIN_UNAVAILABLE = "The runner could not start pi. Check the pi download under Host → Software."
LOGIN_AGAIN = "Sign in to OpenAI Codex again under Services → Accounts."
_login_lock = threading.Lock()


class _ProviderPipe(socketserver.BaseRequestHandler):
    """One fixed HTTPS destination per Unix socket. The sign-in box has no
    network; its SDK terminates TLS. Neither a job nor pi can supply a target."""

    def handle(self) -> None:
        try:
            address = socket.gethostbyname(self.server.provider_host)
            if not ipaddress.ip_address(address).is_global:
                return
            with socket.create_connection((address, 443)) as upstream:
                peers = {self.request: upstream, upstream: self.request}
                while True:
                    for source in select.select(list(peers), [], [])[0]:
                        piece = source.recv(PIECE)
                        if not piece:
                            return
                        peers[source].sendall(piece)
        except OSError:
            return  # the SDK sees a closed connection


def _login_pipes() -> None:
    # /run starts empty at every runner start. Only the box mounts this folder.
    os.makedirs(LOGIN_DIR, mode=0o700, exist_ok=True)
    os.chown(LOGIN_DIR, AGENT_UID, -1)
    for name, host in (("auth", "auth.openai.com"), ("model", "chatgpt.com")):
        path = os.path.join(LOGIN_DIR, name + ".sock")
        server = socketserver.ThreadingUnixStreamServer(path, _ProviderPipe)
        server.provider_host = host
        server.daemon_threads = True
        os.chown(path, AGENT_UID, -1)
        threading.Thread(target=server.serve_forever, daemon=True).start()


def _login_box() -> None:
    """Recreate on demand from the staged image. Only the named inner volume
    survives a runner restart or replacement, in its kept Docker store."""
    state, _ = container_state(LOGIN_BOX)
    if state == "running":
        return
    if state == "stopped":
        docker("rm", LOGIN_BOX)
    if not os.path.isdir(LOGIN_DIR):
        _login_pipes()
    with contextlib.suppress(FileNotFoundError):
        os.unlink(LOGIN_CONTROL)
    r = docker("run", "-d", "--name", LOGIN_BOX, "--pull", "never", "--network", "none",
               "--add-host", "auth.openai.com:127.0.0.2", "--add-host", "chatgpt.com:127.0.0.3",
               "--log-driver", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--user", RUN_AS, "-v", f"{AGENT_DIST[PI]}:/opt/pi:ro",
               "-v", f"{LOGIN_BOX}:/search", "-v", f"{LOGIN_DIR}:/relay",
               "--entrypoint", "/opt/pi/local/share/pi-agent/node/bin/node", AGENT_IMAGE,
               "/opt/rs-search-agent/pi_login.mjs")
    if r.returncode != 0:
        raise ToolRefusal(LOGIN_UNAVAILABLE)
    deadline = time.monotonic() + ADMIN_CALL_S
    while not os.path.exists(LOGIN_CONTROL):
        if time.monotonic() >= deadline or container_state(LOGIN_BOX)[0] != "running":
            raise ToolRefusal(LOGIN_UNAVAILABLE)
        time.sleep(START_CHECK_S)


def login_command(action: str, **fields) -> dict:
    """A runner-only request, never sent over a job's inference socket."""
    with taking(_login_lock):
        if action == "remove":
            for args in (("rm", "-f", LOGIN_BOX), ("volume", "rm", LOGIN_BOX)):
                r = docker(*args)
                if r.returncode and not _not_there(r):
                    raise ToolRefusal("The runner could not remove the sign-in. Try again.")
            return {"ok": True}
        try:
            if action != "close":
                _login_box()
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(ADMIN_CALL_S)
                sock.connect(LOGIN_CONTROL)
                client = http.client.HTTPConnection("localhost")
                client.sock = sock
                client.request("POST", "/", json.dumps({"action": action, **fields}))
                response = client.getresponse()
                if response.status == 200:
                    result = json.loads(response.read(DELIVERY_MAX_BYTES))
                    if isinstance(result, dict):
                        return result
        except (OSError, ValueError, RecursionError, http.client.HTTPException):
            pass
        raise ToolRefusal(LOGIN_UNAVAILABLE)


def login_job(sid: str, model: str, effort: str) -> None:
    if pi_provider(model) != LOGIN_PROVIDER or LOGIN_ACCOUNT not in (read_accounts() or {}):
        raise ToolRefusal(LOGIN_AGAIN)
    # The runner supplies all call options. As for review submission, allow
    # the whole escaped diff and prompt, even on a job with no tools.
    out = login_command("open", sid=sid, model=model.partition("/")[2], effort=effort,
                        maxBytes=REVIEW_BODY_MAX_BYTES)
    if out.get("ok") is not True:
        raise ToolRefusal(LOGIN_UNAVAILABLE)


def close_login_job(sid: str) -> None:
    with contextlib.suppress(ToolRefusal):
        login_command("close", sid=sid)


@contextlib.contextmanager
def agent_sign_in(sid: str, key: str | None, kind: str):
    """The docker arguments that hand a search's agent its sign-in, for the
    one docker call made inside the `with`: through an env file the docker
    client reads, never on a command line. Claude's (`key` None) is the token
    file the host delivered; pi's is written here for this search with the one
    key it gets (RUN_DIR: a tmpfs only root reads) and removed as soon as the
    call returned, also when it failed."""
    if kind == "login":
        yield ["--mount", f"type=bind,src={LOGIN_DIR}/{sid}.sock,dst=/run/pi.sock,readonly",
               "-e", "RS_SEARCH_LOGIN=1", "-e", "RS_SEARCH_PI_KEY=rs-login"]
        return
    if key is None:
        yield ["--env-file", TOKEN_PATH]
        return
    path = os.path.join(RUN_DIR, f"pi-key-{sid}.env")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(f"RS_SEARCH_PI_KEY={key}\n")
        yield ["--env-file", path]
    finally:
        os.unlink(path)


# --- reading a search's volume (untrusted: the agent writes it) --------------------

def volume_root(name: str) -> str | None:
    r = docker("volume", "inspect", "-f", "{{.Mountpoint}}", name)
    path = r.stdout.decode("utf-8", "replace").strip()
    return path if r.returncode == 0 and path.startswith("/") else None


def _open_dir(parent_fd: int, name: str) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)


def _open_file(dir_fd: int, name: str) -> tuple[int, os.stat_result]:
    """A regular file directly in dir_fd, never through a link and never
    blocking on a planted FIFO. OSError otherwise."""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(0, "not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def read_volume_file(root: str, folder: str, name: str, cap: int) -> bytes | None:
    """The bytes of <volume>/<folder>/<name>, or None when absent, not a
    regular file, or larger than `cap`."""
    try:
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        dfd = _open_dir(rfd, folder)
        try:
            fd, st = _open_file(dfd, name)
            try:
                if st.st_size > cap:
                    return None
                data = os.read(fd, cap + 1)
                return None if len(data) > cap else data
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
    except OSError:
        return None
    finally:
        os.close(rfd)


def kinds_allowed() -> set[str]:
    """The FILE_KINDS handed over now: read at each answer and download, so a
    changed setting holds at once, for ended searches too."""
    settings = read_settings()
    kinds = settings["file_kinds"] if settings else DEFAULT_FILE_KINDS
    return {k for k in FILE_KINDS if kinds[k]}


def kinds_text(kinds: set[str]) -> str:
    return ", ".join(FILE_KINDS[k] for k in FILE_KINDS if k in kinds) or "none"


def reported_files(outcome: dict | None) -> set[str]:
    """The files a search's report names as a source's `saved_as` (none
    before it ended). The agent wrote the report: it can be any JSON."""
    sources = (outcome or {}).get("sources")
    return {s["saved_as"] for s in (sources if isinstance(sources, list) else [])
            if isinstance(s, dict) and isinstance(s.get("saved_as"), str)}


def sources_handed_over(sources, names: set[str]):
    """A report's sources for the caller, without the `saved_as` of a file
    that is not handed over (`names`: those that are). The report itself is
    left whole: the operator's pages show it."""
    if not isinstance(sources, list):
        return sources
    return [{k: v for k, v in s.items() if k != "saved_as"}
            if isinstance(s, dict) and not (isinstance(s.get("saved_as"), str)
                                            and s["saved_as"] in names) else s
            for s in sources]


def file_kind(fd: int, name: str) -> str:
    """The FILE_KINDS name of an open file."""
    if os.pread(fd, len(PDF_START), 0) == PDF_START:
        return "pdf"
    return KIND_ENDINGS.get(os.path.splitext(name)[1].lower(), "other")


def open_handed_over(root: str, name: str, reported: set[str],
                     kinds: set[str]) -> tuple[int, os.stat_result]:
    """The one rule of what a caller gets, for the listing and the download: a
    file the report names (`reported`), its name as FILE_NAME_RE has it, a
    regular file directly in the volume's files folder with no other link to
    it, of a kind in `kinds`. Its open descriptor, which was judged; OSError
    otherwise."""
    if name not in reported or not FILE_NAME_RE.match(name):
        raise OSError(0, "not a file the report names")
    rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        dfd = _open_dir(rfd, FILES_DIR)
    finally:
        os.close(rfd)
    try:
        fd, st = _open_file(dfd, name)
    finally:
        os.close(dfd)
    try:
        if st.st_nlink != 1 or file_kind(fd, name) not in kinds:
            raise OSError(0, "not handed over")
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def list_volume_files(root: str, reported: set[str], kinds: set[str]) -> list[dict]:
    """The files a caller may download (open_handed_over)."""
    out = []
    for name in sorted(reported):
        try:
            fd, st = open_handed_over(root, name, reported, kinds)
        except OSError:
            continue
        os.close(fd)
        out.append({"name": name, "bytes": st.st_size})
    return out


# --- SearXNG ------------------------------------------------------------------------

# Engines measured from a shared address (literature queries, 2026-11): these
# answered reliably; google, google scholar, qwant, brave, arxiv (through
# SearXNG) and semantic scholar were blocked, suspended or degraded and are
# not kept. arXiv itself is a tool of the plain tier (its own API).
# Each engine takes its own name as its access token (searxng_settings), and
# SearXNG asks one, however a request selects it, only when the request names
# its token. The web search tool names them, except those whose provider has a
# stored API key: it knows each engine's address (agent/tools.py
# SEARXNG_ENGINES — MIRROR). An engine added here is asked by no search until
# it is added there with its address and its categories.
SEARXNG_ENGINES = ("duckduckgo", "google cse", "bing", "openalex", "crossref", "pubmed")
# bing, openalex and crossref are off in SearXNG's defaults.
SEARXNG_ENABLE = ("bing", "openalex", "crossref")
SEARXNG_PORT = 8080


def searxng_settings() -> str:
    """SearXNG's settings: JSON output on, the engines above only, each behind
    its token (its name: it guards no secret, it lets one request leave an
    engine out), no rate limiter (it is reached only by this service's own
    search agents), and a fresh secret at every (re)creation (it signs
    SearXNG's own cookies and image proxy; it guards nothing of RS)."""
    keep = "\n".join(f"      - {e}" for e in SEARXNG_ENGINES)
    engines = "\n".join(f"  - name: {e}\n    tokens: [\"{e}\"]"
                        + ("\n    disabled: false" if e in SEARXNG_ENABLE else "")
                        for e in SEARXNG_ENGINES)
    return ("use_default_settings:\n  engines:\n    keep_only:\n" + keep + "\n"
            "server:\n"
            f"  secret_key: \"{secrets.token_hex(32)}\"\n"
            "  limiter: false\n"
            "  image_proxy: false\n"
            "  public_instance: false\n"
            "search:\n  formats:\n    - html\n    - json\n"
            "engines:\n" + engines + "\n")


_searxng_lock = threading.Lock()


def image_present(image: str) -> bool:
    return bool(image) and docker("image", "inspect", image).returncode == 0


def stealth_browser() -> dict | None:
    """{version, sha256} of the stealth browser that is downloaded, or None when
    there is none or its download is not complete."""
    folder = os.path.join(STEALTH_BROWSER_DIR, STEALTH_FOLDER)
    if not (os.path.exists(os.path.join(folder, STEALTH_FLAG))
            and os.path.isdir(os.path.join(folder, FONTCONFIG_DIR))):
        return None
    try:
        with open(os.path.join(folder, "config.json"), "rb") as f:
            active = json.load(f)["active_version"]
        with open(os.path.join(folder, active, "version.json"), "rb") as f:
            found = json.load(f)
        return {"version": f"{found['version']}-{found['build']}", "sha256": found["sha256"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def stealth_browser_pin() -> dict:
    """{version, sha256} of the stealth browser the stealth image runs, as the
    image's environment names it."""
    r = docker("image", "inspect", "-f", "{{json .Config.Env}}", SIDECAR_IMAGES["stealth"])
    env = dict(e.partition("=")[::2] for e in json.loads(r.stdout)) if r.returncode == 0 else {}
    return {"version": env.get("CAMOUFOX_BROWSER_VERSION"),
            "sha256": env.get("CAMOUFOX_BROWSER_SHA256")}


def container_state(name: str) -> tuple[str, dict]:
    """(running | stopped | absent, labels)."""
    r = docker("container", "inspect", "-f", "{{.State.Running}} {{json .Config.Labels}}", name)
    if r.returncode != 0:
        return "absent", {}
    running, _, raw = r.stdout.decode("utf-8", "replace").strip().partition(" ")
    try:
        labels = json.loads(raw)
    except (ValueError, RecursionError):
        labels = {}
    return ("running" if running == "true" else "stopped"), (
        labels if isinstance(labels, dict) else {})


def ensure_searxng() -> str | None:
    """SearXNG running on the pinned image; None, or why it is not."""
    with taking(_searxng_lock):
        state, labels = container_state(SEARXNG_CONTAINER)
        if state == "running" and labels.get(SEARXNG_LABEL) == SEARXNG_IMAGE:
            return None
        if state != "absent":
            docker("rm", "-f", SEARXNG_CONTAINER)
        if not image_present(SEARXNG_IMAGE):
            return "the SearXNG image is not staged on the runner"
        if docker("network", "inspect", SEARXNG_NETWORK).returncode != 0:
            r = docker("network", "create", "--label", f"{SEARXNG_LABEL}=1", SEARXNG_NETWORK)
            if r.returncode != 0:
                return f"SearXNG's network could not be created ({first_line(r)})"
        os.makedirs(SEARXNG_DIR, mode=0o755, exist_ok=True)
        tmp = os.path.join(SEARXNG_DIR, f".settings.{secrets.token_hex(4)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(searxng_settings())
        os.replace(tmp, os.path.join(SEARXNG_DIR, "settings.yml"))
        # Every capability dropped (measured: it serves with none; its
        # entrypoint's chown of the read-only settings only warns), the
        # settings read-only, its cache a tmpfs (the image declares two
        # volumes, which would otherwise be left behind as anonymous ones).
        r = docker("run", "-d", "--name", SEARXNG_CONTAINER,
                   "--label", f"{SEARXNG_LABEL}={SEARXNG_IMAGE}",
                   "--network", SEARXNG_NETWORK, "--restart", "no",
                   "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                   "-v", f"{SEARXNG_DIR}:/etc/searxng:ro",
                   "--tmpfs", "/var/cache/searxng",
                   SEARXNG_IMAGE)
        if r.returncode != 0:
            return f"SearXNG could not be started ({first_line(r)})"
        log("searxng started")
        return None


# --- the VPN's gateways and the VPN's SearXNG ------------------------------------------

# Held while the gateways are brought in line, and for a moment by every look
# at one: never across a wait for a handshake.
_vpn_lock = threading.Lock()
# Why the delivered exits could not be used at all (None when they could).
_vpn_error: str | None = None
_WG_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")
# A port and a keepalive interval are 16-bit numbers in WireGuard.
_U16_MAX = 65535


class Tunnel:
    """One exit's tunnel as the service follows it: why its gateway's last
    setup failed, what was last applied to it, and its checks (status.sh's
    renew-and-wait). One check of it runs at a time (it holds run_lock for its
    whole wait); `lock` guards the fields below it and is held only for a
    moment, so a read never waits on a check. Each exit's checks are its own:
    another exit's change or check never touches them."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.error: str | None = None
        # A digest of the settings last applied to the gateway (in memory
        # only; None when none were): a change of another exit leaves an
        # unchanged one as it is.
        self.applied: str | None = None
        self.run_lock = threading.Lock()
        self.lock = threading.Lock()
        # The last finished check since the configuration was last applied
        # ({tunnel, handshake_s, error}, None when none finished) and when it
        # finished (time.monotonic()).
        self.result: dict | None = None
        self.at = 0.0
        # Bumped at every setup of the gateway: a check started before it
        # records nothing (it looked at a tunnel that is gone).
        self.gen = 0
        # Checks running or waiting to run, and whether the background one is out.
        self.running = 0
        self.background = False

    def forget(self) -> None:
        """The gateway was set up again (or removed): no check has finished
        on it, and a check that runs now records nothing."""
        with self.lock:
            self.result = None
            self.gen += 1


# The exits' tunnels by name (under _vpn_lock): one per exit delivered.
TUNNELS: dict[str, Tunnel] = {}


def _u16(v, low: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and low <= v <= _U16_MAX


def _exit_ok(d) -> bool:
    """One delivered exit as the host writes it (search.vpn_service_record)."""
    return (isinstance(d, dict)
            and exit_name_ok(d["name"])
            and all(isinstance(d[k], str) and _WG_KEY_RE.match(d[k])
                    for k in ("private_key", "public_key"))
            and (d["preshared_key"] is None
                 or (isinstance(d["preshared_key"], str)
                     and _WG_KEY_RE.match(d["preshared_key"]) is not None))
            and isinstance(d["addresses"], list) and bool(d["addresses"])
            and all(isinstance(a, str) and ipaddress.ip_interface(a).version == 4
                    and "/" in a for a in d["addresses"])
            and isinstance(d["dns"], list) and bool(d["dns"])
            and all(isinstance(x, str) and ipaddress.ip_address(x).version == 4
                    for x in d["dns"])
            and isinstance(d["allowed_ips"], list) and bool(d["allowed_ips"])
            and all(isinstance(n, str) and ipaddress.ip_network(n).version == 4
                    for n in d["allowed_ips"])
            and isinstance(d["endpoint_ip"], str)
            and ipaddress.ip_address(d["endpoint_ip"]).version == 4
            and _u16(d["endpoint_port"], 1)
            and (d["listen_port"] is None or _u16(d["listen_port"], 1))
            and (d["keepalive"] is None or _u16(d["keepalive"], 1))
            and (d["mtu"] is None or (isinstance(d["mtu"], int)
                                      and not isinstance(d["mtu"], bool) and d["mtu"] >= 1)))


def read_vpn() -> list | None:
    """The exits the host delivered, the first one first, or None (none
    delivered, or not the shape the host writes: search.vpn_service_record,
    the exits record with at least one exit, each name once)."""
    try:
        with open(VPN_PATH, "rb") as f:
            d = json.loads(f.read(DELIVERY_MAX_BYTES + 1))
        if not (isinstance(d, dict) and d.get("version") == 2
                and isinstance(d.get("exits"), list) and d["exits"]
                and all(_exit_ok(e) for e in d["exits"])):
            return None
        names = [e["name"] for e in d["exits"]]
        return d["exits"] if len(set(names)) == len(names) else None
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None


def exit_names() -> list[str]:
    """The delivered exits' names, in order ([] when none)."""
    return [e["name"] for e in read_vpn() or []]


def exit_name_ok(name) -> bool:
    """An exit's name as the host allows it: text, not empty, on one line
    (search.exit_name_problem — MIRROR)."""
    return (isinstance(name, str) and bool(name)
            and not any(unicodedata.category(c) in _EXIT_NAME_REFUSED for c in name))


def exit_fingerprint(name: str) -> str:
    """The exit as this service's names and command lines carry it: the
    SHA-256 of its name's UTF-8 bytes, in hex (search.exit_fingerprint —
    MIRROR)."""
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def gateway_name(exit_name: str) -> str:
    return VPN_GATEWAY_PREFIX + exit_fingerprint(exit_name)


def is_gateway(cname: str) -> bool:
    """Whether a container's name is one of an exit's gateways (named by its
    fingerprint, or after the exit's name by an earlier run), or the release
    before exits' one gateway."""
    rest = cname[len(VPN_GATEWAY_PREFIX):] if cname.startswith(VPN_GATEWAY_PREFIX) else None
    return cname == V1_GATEWAY or (rest is not None and (
        FINGERPRINT_RE.match(rest) is not None or OLD_EXIT_NAME_RE.match(rest) is not None))


def vpn_stdin(cfg: dict) -> bytes:
    """What a gateway's up.sh reads on its stdin: the header (addresses,
    resolvers, MTU, the server's address), then the tunnel's settings in
    WireGuard's format. Built only from values read_vpn checked."""
    lines = [f"ADDRESS={a}" for a in cfg["addresses"]]
    lines += [f"DNS={d}" for d in cfg["dns"]]
    if cfg["mtu"] is not None:
        lines.append(f"MTU={cfg['mtu']}")
    lines.append(f"ENDPOINT={cfg['endpoint_ip']}:{cfg['endpoint_port']}")
    lines += ["---", "[Interface]", f"PrivateKey = {cfg['private_key']}"]
    if cfg["listen_port"] is not None:
        lines.append(f"ListenPort = {cfg['listen_port']}")
    lines += ["[Peer]", f"PublicKey = {cfg['public_key']}"]
    if cfg["preshared_key"] is not None:
        lines.append(f"PresharedKey = {cfg['preshared_key']}")
    lines += [f"Endpoint = {cfg['endpoint_ip']}:{cfg['endpoint_port']}",
              f"AllowedIPs = {', '.join(cfg['allowed_ips'])}"]
    if cfg["keepalive"] is not None:
        lines.append(f"PersistentKeepalive = {cfg['keepalive']}")
    return ("\n".join(lines) + "\n").encode()


def container_ip(name: str, network: str) -> str | None:
    """A container's IPv4 address on one of its networks, or None."""
    r = docker("container", "inspect", "-f",
               "{{(index .NetworkSettings.Networks \"" + network + "\").IPAddress}}", name)
    ip = r.stdout.decode("utf-8", "replace").strip()
    return ip if r.returncode == 0 and re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip) else None


def in_netns(netns: str, *cmd: str) -> subprocess.CompletedProcess:
    """Run a command of this container in another network namespace, and in
    nothing else of the container it belongs to; bounded as a docker call. A
    failure is in the returncode, as docker()'s."""
    argv = ["nsenter", f"--net={netns}", *cmd]
    try:
        return _command(argv, DOCKER_CALL_S)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, b"", f"{cmd[0]} did not end in time".encode())
    except OSError as e:
        return subprocess.CompletedProcess(argv, 127, b"", (e.strerror or "nsenter").encode())


def route_through_gateway(target: str, gateway_ip: str, closed_ip: str | None = None) -> str | None:
    """Set a running container's default route through a VPN gateway, from
    here, in its network namespace (the container has no capability to do or
    undo it). The namespace is entered by the path Docker gives for it, never
    by a process id: a reused one could be this container's own. `closed_ip`:
    the target's address on a network it only calls out on (the plain tier's
    on its SearXNG network), where no new connection is let in, so nothing
    there reaches its tool server. None, or why it failed."""
    for ip, what in ((gateway_ip, "gateway"), (closed_ip, "closed")):
        if ip is not None and not re.fullmatch(r"[0-9.]+", ip):
            return f"the {what} address is not one RS sends"
    r = docker("container", "inspect", "-f", "{{.NetworkSettings.SandboxKey}}", target)
    if r.returncode != 0:
        return first_line(r)
    netns = r.stdout.decode("utf-8", "replace").strip()
    if not NETNS_RE.fullmatch(netns):
        return "Docker names no network namespace for it"
    r = in_netns(netns, "ip", "route", "replace", "default", "via", gateway_ip)
    if r.returncode != 0:
        return first_line(r)
    if closed_ip is None:
        return None
    r = in_netns(netns, "ip", "-o", "-4", "address", "show")
    if r.returncode != 0:
        return first_line(r)
    # `<index>: <interface> inet <address>/<prefix> …`
    rows = [line.split() for line in r.stdout.decode("utf-8", "replace").splitlines()]
    dev = next((w[1] for w in rows if len(w) > 3 and w[3].partition("/")[0] == closed_ip), None)
    if dev is None:
        return f"no interface holds {closed_ip}"
    r = in_netns(netns, "iptables", "-A", "INPUT", "-i", dev,
                 "-m", "conntrack", "--ctstate", "NEW", "-j", "DROP")
    return None if r.returncode == 0 else first_line(r)


def _vpn_network(name: str, internal: bool) -> str | None:
    if docker("network", "inspect", name).returncode == 0:
        return None
    r = docker("network", "create", *(["--internal"] if internal else []),
               "--label", f"{VPN_LABEL}=1", name)
    return None if r.returncode == 0 else f"the VPN's network could not be created ({first_line(r)})"


def gateways_present() -> tuple[list[str], list[str]]:
    """The exits' gateway containers there are (by their label): ([the exit
    name of each named as its exit's gateway], [the container name of each an
    earlier run named after its exit's name, OLD_EXIT_NAME_RE]). One labelled
    but named neither way is left alone (and logged). The name is the rest of
    the line as it is (it may begin or end with a space; it holds no line
    break)."""
    r = docker("ps", "-a", "--filter", f"label={VPN_LABEL}", "--filter", f"label={EXIT_LABEL}",
               "--format", "{{.Names}} {{.Label \"" + EXIT_LABEL + "\"}}")
    out: tuple[list[str], list[str]] = ([], [])
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        cname, _, name = line.partition(" ")
        if exit_name_ok(name) and cname == gateway_name(name):
            out[0].append(name)
        elif OLD_EXIT_NAME_RE.match(name) and cname == VPN_GATEWAY_PREFIX + name:
            out[1].append(cname)
        elif cname:
            log(f"vpn: {cname} carries an exit's label but is not named as its gateway; "
                "left alone")
    return out


def remove_old_gateways(cnames: list[str]) -> None:
    """The gateways an earlier run named after their exits' names, by name."""
    for cname in cnames:
        docker("rm", "-f", cname)
        log(f"vpn: the gateway {cname} of an earlier run removed")


def remove_gateway(name: str) -> None:
    """One exit's gateway, by its name, and its tunnel's record."""
    if container_state(gateway_name(name))[0] != "absent":
        docker("rm", "-f", gateway_name(name))
    t = TUNNELS.pop(name, None)
    if t is not None:
        t.forget()


def remove_vpn() -> None:
    """Every exit's gateway, the VPN's SearXNG and their two networks, by
    name (the release before exits' one gateway too)."""
    for c in (SEARXNG_VPN_CONTAINER, V1_GATEWAY):
        if container_state(c)[0] != "absent":
            docker("rm", "-f", c)
    present, old = gateways_present()
    remove_old_gateways(old)
    for name in present:
        remove_gateway(name)
    for t in list(TUNNELS.values()):
        t.forget()
    TUNNELS.clear()
    for net in (SEARXNG_VPN_NETWORK, VPN_WAN_NETWORK):
        if docker("network", "inspect", net).returncode == 0:
            docker("network", "rm", net)


def _image_id(image: str) -> str:
    r = docker("image", "inspect", "-f", "{{.Id}}", image)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def ensure_vpn(renew: str | None = None) -> str | None:
    """Bring the gateways in line with the delivered exits: none delivered,
    every gateway and the VPN's SearXNG go; else the gateway of an exit no
    longer delivered goes (by name), each delivered exit's gateway runs
    (re-created when its image changed) and is set up again when its
    configuration changed, its gateway is new or it is `renew` (the
    fingerprint of the exit the operator just saved, exit_fingerprint; every
    other unchanged exit is left as it is), then the VPN's SearXNG runs on
    the first exit's route, and a check of each tunnel set up again starts in
    the background. None, or why the exits could not be used at all (each
    exit's own failure is its status)."""
    global _vpn_error
    with _vpn_lock:
        exits = read_vpn()
        if exits is None:
            remove_vpn()
            _vpn_error = None
            if os.path.exists(VPN_PATH):
                _vpn_error = "the VPN exits the runner was handed are not usable"
            return _vpn_error
        _vpn_error = _ensure_vpn(exits, renew)
        if _vpn_error:
            log(f"vpn: {_vpn_error}")
        checks = [TUNNELS[e["name"]] for e in exits
                  if e["name"] in TUNNELS and TUNNELS[e["name"]].error is None]
    for t in checks:
        with t.lock:
            fresh = t.result is None
        if fresh:
            start_check(t)
    return _vpn_error


def _ensure_vpn(exits: list, renew: str | None) -> str | None:
    """Under _vpn_lock. None, or why no exit could be set up."""
    names = [e["name"] for e in exits]
    present, old = gateways_present()
    remove_old_gateways(old)
    for name in present:
        if name not in names:
            remove_gateway(name)
            log(f"vpn: the gateway of exit {name} removed")
    for name in list(TUNNELS):
        if name not in names:
            TUNNELS.pop(name).forget()
    for name in names:
        TUNNELS.setdefault(name, Tunnel(name))
    image_id = _image_id(VPN_IMAGE)
    problem = None if image_id else "the VPN gateway's image is not staged on the runner"
    for net, internal in ((VPN_WAN_NETWORK, False), (SEARXNG_VPN_NETWORK, True)):
        problem = problem or _vpn_network(net, internal)
    if problem:
        for name in names:
            TUNNELS[name].error = problem
            TUNNELS[name].applied = None
            TUNNELS[name].forget()
        return problem
    first_fresh = False
    for i, e in enumerate(exits):
        t = TUNNELS[e["name"]]
        fresh, t.error = _ensure_gateway(e, image_id, t, exit_fingerprint(e["name"]) == renew)
        if i == 0:
            first_fresh = fresh
        if t.error:
            log(f"vpn: exit {e['name']}: {t.error}")
    problem = ensure_searxng_vpn(exits[0], first_fresh)
    if problem:
        log(f"vpn: {problem}")
    return None


def _ensure_gateway(cfg: dict, image_id: str, t: Tunnel,
                    renew: bool) -> tuple[bool, str | None]:
    """One exit's gateway running and set up with its configuration (again
    only when it changed, the gateway is new or `renew`). (whether the
    gateway container is new, None or why it is not set up)."""
    cname = gateway_name(cfg["name"])
    state, labels = container_state(cname)
    fresh = False
    if state != "absent" and (state != "running" or labels.get(VPN_LABEL) != image_id
                              or labels.get(EXIT_LABEL) != cfg["name"]):
        docker("rm", "-f", cname)
        state = "absent"
    if state == "absent":
        # NET_ADMIN only (the tunnel, its routes and its firewall), IPv4
        # forwarding on, a read-only root and a tmpfs for the settings.
        r = docker("run", "-d", "--name", cname, "--label", f"{VPN_LABEL}={image_id}",
                   "--label", f"{EXIT_LABEL}={cfg['name']}",
                   "--network", VPN_WAN_NETWORK, "--restart", "no",
                   "--cap-drop", "ALL", "--cap-add", "NET_ADMIN",
                   "--security-opt", "no-new-privileges",
                   "--sysctl", "net.ipv4.ip_forward=1",
                   "--read-only", "--tmpfs", "/etc/wireguard:mode=0700",
                   VPN_IMAGE)
        if r.returncode != 0:
            t.applied = None
            t.forget()
            return False, f"the exit's VPN gateway could not be started ({first_line(r)})"
        fresh = True
        log(f"vpn gateway of exit {cfg['name']} started")
    stdin = vpn_stdin(cfg)
    digest = hashlib.sha256(stdin).hexdigest()
    if not fresh and not renew and t.error is None and t.applied == digest:
        return False, None
    r = docker("exec", "-i", cname, "/bin/sh", f"{VPN_SCRIPTS}/up.sh", input=stdin)
    t.forget()
    if r.returncode != 0:
        t.applied = None
        return fresh, f"the exit's VPN gateway could not set the tunnel up ({first_line(r)})"
    t.applied = digest
    log(f"vpn gateway of exit {cfg['name']} set up")
    return fresh, None


def ensure_searxng_vpn(first: dict, gateway_fresh: bool) -> str | None:
    """The VPN's SearXNG, on its route through the first exit's gateway and
    resolving through that tunnel: the other gateways leave its network;
    (re)created when it is not running, when its exit or resolvers changed or
    when that gateway is new or joined its network now; then joined again
    to the SearXNG network of every VPN search still running. None, or why
    not."""
    gw_name = gateway_name(first["name"])
    members = network_members(SEARXNG_VPN_NETWORK) or []
    for m in members:
        if is_gateway(m) and m != gw_name:
            docker("network", "disconnect", "-f", SEARXNG_VPN_NETWORK, m)
    joined = False
    if gw_name not in members:
        r = docker("network", "connect", SEARXNG_VPN_NETWORK, gw_name)
        if r.returncode != 0:
            return f"the first exit's gateway could not join the VPN's SearXNG's network ({first_line(r)})"
        joined = True
    want = f"{SEARXNG_IMAGE}|{','.join(first['dns'])}|{first['name']}"
    state, labels = container_state(SEARXNG_VPN_CONTAINER)
    if state == "running" and labels.get(VPN_LABEL) == want and not gateway_fresh \
            and not joined:
        return None
    if state != "absent":
        docker("rm", "-f", SEARXNG_VPN_CONTAINER)
    if not image_present(SEARXNG_IMAGE):
        return "the SearXNG image is not staged on the runner"
    gw = container_ip(gw_name, SEARXNG_VPN_NETWORK)
    if gw is None:
        return "the first exit's gateway has no address on the VPN's SearXNG's network"
    os.makedirs(SEARXNG_VPN_DIR, mode=0o755, exist_ok=True)
    tmp = os.path.join(SEARXNG_VPN_DIR, f".settings.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(searxng_settings())
    os.replace(tmp, os.path.join(SEARXNG_VPN_DIR, "settings.yml"))
    dns = [a for d in first["dns"] for a in ("--dns", d)]
    # Hardened as the other SearXNG; created on its internal network (no way
    # out until it is routed through the gateway), its names resolved
    # through the tunnel.
    r = docker("create", "--name", SEARXNG_VPN_CONTAINER, "--label", f"{VPN_LABEL}={want}",
               "--network", SEARXNG_VPN_NETWORK, "--restart", "no", *dns,
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "-v", f"{SEARXNG_VPN_DIR}:/etc/searxng:ro",
               "--tmpfs", "/var/cache/searxng", SEARXNG_IMAGE)
    if r.returncode == 0:
        r = docker("start", SEARXNG_VPN_CONTAINER)
    if r.returncode != 0:
        docker("rm", "-f", SEARXNG_VPN_CONTAINER)
        return f"the VPN's SearXNG could not be started ({first_line(r)})"
    problem = route_through_gateway(SEARXNG_VPN_CONTAINER, gw)
    if problem:
        docker("rm", "-f", SEARXNG_VPN_CONTAINER)
        return f"the VPN's SearXNG could not be routed through the gateway ({problem})"
    for net in SEARCHES.vpn_searxng_networks():
        docker("network", "connect", "--alias", SEARXNG_ALIAS, net, SEARXNG_VPN_CONTAINER)
    log(f"searxng (vpn) started, through exit {first['name']}")
    return None


def _vpn_look(name: str) -> tuple[dict | None, dict | None, str | None]:
    """(cfg, off-or-error reply, peek) of one exit: its delivered
    configuration; the reply when its tunnel cannot be checked (not
    delivered, its gateway not running, its setup failed), else None; and
    the tunnel's state from its current handshake alone (status.sh peek:
    nothing renewed or awaited), its age or None when it is not fresh or could
    not be read."""
    with _vpn_lock:
        cfg = next((e for e in read_vpn() or [] if e["name"] == name), None)
        t = TUNNELS.get(name)
        if cfg is None:
            return None, {"tunnel": "off", "handshake_s": None, "checking": False,
                          "error": "this exit is not stored (the operator adds exits "
                                   "under Search → Settings → VPN)"}, None
        if container_state(gateway_name(name))[0] != "running":
            return cfg, {"tunnel": "off", "handshake_s": None, "checking": False,
                         "error": (t.error if t else None) or _vpn_error
                         or "the exit's VPN gateway is not running"}, None
        if t is None or t.error:
            return cfg, {"tunnel": "down", "handshake_s": None, "checking": False,
                         "error": (t.error if t else None)
                         or "the exit's VPN gateway is not set up yet"}, None
        r = docker("exec", gateway_name(name), "/bin/sh", f"{VPN_SCRIPTS}/status.sh",
                   "peek", str(VPN_SESSION_MAX_AGE_S))
    words = r.stdout.decode("utf-8", "replace").split() if r.returncode == 0 else []
    up = len(words) == 2 and words[0] == "up" and words[1].isdigit()
    return cfg, None, (int(words[1]) if up else None)


def _tunnel_check(cfg: dict) -> dict:
    """One check of one exit: status.sh renews a handshake older than
    VPN_SESSION_MAX_AGE_S and awaits it up to VPN_HANDSHAKE_WAIT_S.
    {tunnel: up | down, handshake_s, error}."""
    r = docker("exec", gateway_name(cfg["name"]), "/bin/sh", f"{VPN_SCRIPTS}/status.sh",
               str(VPN_HANDSHAKE_WAIT_S), str(VPN_SESSION_MAX_AGE_S))
    words = r.stdout.decode("utf-8", "replace").split() if r.returncode == 0 else []
    server = f"{cfg['endpoint_ip']}:{cfg['endpoint_port']}"
    if len(words) == 2 and words[0] == "up" and words[1].isdigit():
        return {"tunnel": "up", "handshake_s": int(words[1]), "error": None}
    if words == ["down", "none"]:
        return {"tunnel": "down", "handshake_s": None,
                "error": f"the VPN server at {server} did not answer the tunnel's handshake "
                         f"within {VPN_HANDSHAKE_WAIT_S} seconds (check the configuration's "
                         "keys and endpoint, that the VPN account is active, and that the "
                         "network this host is on lets UDP to port "
                         f"{cfg['endpoint_port']} out)"}
    if len(words) == 3 and words[:2] == ["down", "stale"] and words[2].isdigit():
        return {"tunnel": "down", "handshake_s": int(words[2]),
                "error": f"the VPN server at {server} has not answered for {words[2]} seconds"}
    if words == ["down", "nolink"]:
        return {"tunnel": "down", "handshake_s": None, "error": "the tunnel is not set up"}
    return {"tunnel": "down", "handshake_s": None,
            "error": f"the exit's VPN gateway's state could not be read ({first_line(r)})"}


def _run_check(t: Tunnel) -> dict:
    """Run one check of an exit, after any check of it already running (at
    most one runs at a time per exit), and record its result as the last
    finished one unless the gateway was set up again meanwhile. A check that
    finished while this one waited for its turn answers for it. The result."""
    asked = time.monotonic()
    with t.lock:
        gen = t.gen
        t.running += 1
    try:
        with t.run_lock:
            with t.lock:
                if gen == t.gen and t.result is not None and t.at >= asked:
                    return dict(t.result)
            cfg, off, _peek = _vpn_look(t.name)
            res = off if off is not None else _tunnel_check(cfg)
            res = {k: res[k] for k in ("tunnel", "handshake_s", "error")}
            with t.lock:
                if gen == t.gen:
                    t.result, t.at = dict(res), time.monotonic()
            return res
    finally:
        with t.lock:
            t.running -= 1


def _background_check(t: Tunnel) -> None:
    while True:
        with t.lock:
            gen = t.gen
        try:
            _run_check(t)
        except Exception as e:      # the thread ends; the next read starts another
            log(f"vpn: exit {t.name}: the tunnel's check failed ({type(e).__name__})")
        with t.lock:
            if gen == t.gen:
                t.background = False
                return
        # The gateway was set up again while it ran: check the new tunnel.


def start_check(t: Tunnel) -> None:
    """Start a check of an exit's tunnel in the background, unless one is out."""
    with t.lock:
        if t.background:
            return
        t.background = True
    threading.Thread(target=_background_check, args=(t,), daemon=True).start()


def exit_status(name: str) -> dict:
    """One exit's tunnel as the operator's page reads it, at once (never
    awaiting a handshake): {tunnel: up | down | off | checking, handshake_s,
    error, checking}. off when the exit was not delivered or its gateway does
    not run; up when its handshake is younger than VPN_SESSION_MAX_AGE_S;
    else the last finished check's result (checking: no check has finished
    since its configuration was last applied), and a check starts in the
    background unless one runs or the last one found the tunnel down less
    than VPN_SESSION_MAX_AGE_S ago (a result is trusted as long as a
    handshake would be). `checking` (the field): a check runs now."""
    _cfg, off, peek = _vpn_look(name)
    if off is not None:
        return off
    with _vpn_lock:
        t = TUNNELS.get(name)
    if t is None:
        return {"tunnel": "off", "handshake_s": None, "error": "the exit's VPN gateway is not "
                "set up", "checking": False}
    with t.lock:
        busy = t.running > 0 or t.background
        if peek is not None:
            return {"tunnel": "up", "handshake_s": peek, "error": None, "checking": busy}
        last = None if t.result is None else dict(t.result)
        trusted = (last is not None and last["tunnel"] == "down"
                   and time.monotonic() - t.at < VPN_SESSION_MAX_AGE_S)
    if not busy and not trusted:
        start_check(t)
        busy = True
    if last is None:
        return {"tunnel": "checking", "handshake_s": None, "error": None, "checking": busy}
    return dict(last, checking=busy)


def vpn_status() -> dict:
    """Every delivered exit's tunnel, in order: {"exits": [{name, tunnel,
    handshake_s, error, checking}, …]} (exit_status each, at once)."""
    return {"exits": [dict(exit_status(n), name=n) for n in exit_names()]}


def vpn_wait_up(name: str) -> dict:
    """One exit's tunnel as a VPN search's start needs it: a fresh handshake
    as it is, else a check (renewed and awaited up to VPN_HANDSHAKE_WAIT_S),
    whose result is recorded as the last finished one. {tunnel, handshake_s,
    error}."""
    _cfg, off, peek = _vpn_look(name)
    if off is not None:
        return off
    if peek is not None:
        return {"tunnel": "up", "handshake_s": peek, "error": None}
    with _vpn_lock:
        t = TUNNELS.get(name)
    if t is None:
        return {"tunnel": "down", "handshake_s": None,
                "error": "the exit's VPN gateway is not set up"}
    return _run_check(t)


# --- the agent's output, followed live -----------------------------------------------

def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def usage_tokens(usage) -> int:
    """Tokens of one usage record: input + output + cache write + cache read."""
    if not isinstance(usage, dict):
        return 0
    return sum(_count(usage.get(k)) for k in ("input_tokens", "output_tokens",
                                                "cache_creation_input_tokens",
                                                "cache_read_input_tokens"))


def usage_prompt(usage) -> int:
    """The prompt of one usage record (one model round's context): input +
    cache write + cache read, output excluded."""
    if not isinstance(usage, dict):
        return 0
    return sum(_count(usage.get(k)) for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens"))


def pi_usage(usage) -> tuple[int, int]:
    """(tokens, prompt) of one usage record of pi's, counted as usage_tokens
    and usage_prompt count Claude Code's."""
    if not isinstance(usage, dict):
        return 0, 0
    prompt = sum(_count(usage.get(k)) for k in ("input", "cacheRead", "cacheWrite"))
    return prompt + _count(usage.get("output")), prompt


# A normal search's browser tiers' tool servers: {server name: (tier, exit)}.
BROWSER_SERVERS = {t: (t, None) for t in TIER_NAMES}


def server_name(tier: str, lane: int | None) -> str:
    """A tier's tool server as the agent's tool list names it: the tier, and
    in a VPN search the tier and the exit's position in the search
    (`plain_<n>`, `browser_<n>`, `stealth_<n>`; LANE_LABEL). An underscore: pi
    writes any other sign in a tool's name as one, and both agents get the
    same instructions."""
    return tier if lane is None else f"{tier}_{lane}"


def _browser_call(name, args, servers: dict) -> tuple[str, str | None, str, str] | None:
    """(tier, exit, tool, target) of a tool_use of a browser tier's server
    (`servers`: {server name: (tier, exit)}), or None. The target is the
    call's URL argument when it has one, else a short text of its
    arguments."""
    if not isinstance(name, str) or not name.startswith("mcp__"):
        return None
    server, sep, tool = name[len("mcp__"):].partition("__")
    if not sep or server not in servers:
        return None
    tier, exit_name = servers[server]
    args = args if isinstance(args, dict) else {}
    url = args.get("url")
    if isinstance(url, str):
        target = url
    else:
        try:
            target = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
        except (ValueError, TypeError, RecursionError):
            target = ""
    return (tier, exit_name, tool[:TRACE_NAME_MAX_CHARS], target[:TRACE_TARGET_MAX_CHARS])


def _result_first_line(content) -> str:
    """The first non-empty line of a tool_result's content (text or text
    blocks), past the "### Error" heading Playwright's tool server puts
    first."""
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content
                            if isinstance(b, dict) and isinstance(b.get("text"), str))
    if not isinstance(content, str):
        return ""
    for line in content.splitlines():
        if line.strip() and not line.startswith("### Error"):
            return line.strip()[:BROWSER_DETAIL_MAX_CHARS]
    return ""


class AgentStream:
    """What the operator sees of one search agent while it runs: the token
    count (the latest usage per message id, summed; the `result` event's
    totals once it arrives) and its text blocks, each with the time it was
    read (bounded: the newest VIEW_TAIL_ENTRIES, all the view shows).

    Its metrics (`metrics`): the context, the largest prompt of one model
    round (the latest usage per message id; None until a usage is seen); the
    compactions, one per `compact_boundary` system event; and the cost
    Claude Code reports in the `result` event's `total_cost_usd` (None
    without one).

    It also records the browser tiers' tool calls, which no RS code of the
    plain tier's kind traces: each `tool_use` of a browser tier's server
    (`servers`; in a VPN search one per tier and exit, and the entry names the
    exit) in an assistant event, completed by its `tool_result`'s error flag
    in a later user event, as a work entry of the trace's shape (kept up to
    BROWSER_CALLS_MAX; every call counted per tier, tool and outcome).
    `exits`: a VPN search's exits it ran on, in order (set at its start).

    It reads either agent's stream; the two share no event type. pi's gives
    the same: tokens, context, cost and texts of each assistant `message_end`
    (final, one per message; the cost, theirs summed), a compaction per
    `compaction_end` with a result (its own model call's tokens and cost
    counted too, its prompt not in the context), and the browser tiers' calls
    from `tool_execution_start` and `tool_execution_end`. pi says only there
    how a run ended (its exit code is 0 after a refused key too), so the end
    of the last assistant message is kept (`pi_end`): pi retries by itself,
    and an earlier message's error is not the run's."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.servers: dict = dict(BROWSER_SERVERS)
        self.exits: tuple = ()
        self.per_message: dict[str, int] = {}
        self.prompts: dict[str, int] = {}
        self.final: int | None = None
        self.compactions = 0
        self.cost_usd: float | None = None
        self.texts: collections.deque = collections.deque(maxlen=VIEW_TAIL_ENTRIES)
        self.dropped = 0
        self.pending: dict[str, tuple[str, str | None, str, str]] = {}
        self.seen: set = set()
        self.calls: list[dict] = []
        self.calls_dropped = 0
        self.counts: dict = {}
        self.last_pi: dict | None = None

    def set_exits(self, servers: dict, exits: list) -> None:
        """A VPN search's start: its browser tiers' servers and its exits."""
        with self.lock:
            self.servers = dict(servers)
            self.exits = tuple(exits)

    def exit_names(self) -> tuple:
        with self.lock:
            return self.exits

    def _complete(self, uid: str, error: bool, detail: str, now: float) -> None:
        """Under the lock: a pending call's result arrived (or never will)."""
        tier, exit_name, tool, target = self.pending.pop(uid)
        outcome = "error" if error else "ok"
        t = self.counts.setdefault(tier, {}).setdefault(tool, {})
        t[outcome] = t.get(outcome, 0) + 1
        if len(self.calls) >= BROWSER_CALLS_MAX:
            self.calls_dropped += 1
            return
        call = {"ts": now, "kind": "tool", "tool": tool, "tier": tier, "target": target,
                "outcome": outcome, "detail": detail if error else ""}
        if exit_name is not None:
            call["exit"] = exit_name
        self.calls.append(call)

    def work_calls(self) -> tuple[list[dict], bool]:
        with self.lock:
            return [dict(c) for c in self.calls[-VIEW_TAIL_ENTRIES:]], (
                self.calls_dropped > 0 or len(self.calls) > VIEW_TAIL_ENTRIES)

    def site_calls(self) -> list[dict]:
        """Every kept browser-tier call (what a search learns from them,
        site_calls)."""
        with self.lock:
            return [dict(c) for c in self.calls]

    def end_calls(self) -> None:
        """At the search's end: a call whose result never came failed."""
        now = time.time()
        with self.lock:
            for uid in list(self.pending):
                self._complete(uid, True, NO_RESULT, now)

    def tried_into(self, tried: dict) -> None:
        """Add the browser tiers' calls to the outcome's `tried` (the trace
        summary's shape: per tier and tool the outcomes, and the failures)."""
        with self.lock:
            for tier, tools in self.counts.items():
                for tool, outcomes in tools.items():
                    t = tried["tiers"].setdefault(tier, {}).setdefault(tool, {})
                    for k, n in outcomes.items():
                        t[k] = t.get(k, 0) + n
            tried["failures"] += [{k: c[k] for k in ("tier", "exit", "tool", "target",
                                                     "outcome", "detail") if k in c}
                                  for c in self.calls if c["outcome"] != "ok"]

    def feed_oversized(self, head: bytes) -> None:
        """A line past STREAM_LINE_MAX_BYTES, skipped: the calls whose ids its
        first piece names returned a result that long, so they succeeded."""
        now = time.time()
        pi = _PI_CALL_END_RE.match(head)
        with self.lock:
            for m in [pi] if pi else _TOOL_USE_ID_RE.finditer(head):
                uid = m.group(1).decode("utf-8", "replace")
                if uid in self.pending:
                    self._complete(uid, False, "", now)

    def _feed_results(self, msg: dict, now: float) -> None:
        """Under the lock: the tool_result blocks of a user event."""
        content = msg.get("content")
        for b in content if isinstance(content, list) else []:
            if isinstance(b, dict) and b.get("type") == "tool_result" \
                    and b.get("tool_use_id") in self.pending:
                error = b.get("is_error") is True
                self._complete(b["tool_use_id"], error,
                               _result_first_line(b.get("content")) if error else "", now)

    def _feed_uses(self, msg: dict) -> None:
        """Under the lock: the browser tiers' tool_use blocks of an assistant
        event (each id once; pending ones bounded like the kept calls)."""
        content = msg.get("content")
        for b in content if isinstance(content, list) else []:
            if (isinstance(b, dict) and b.get("type") == "tool_use"
                    and isinstance(b.get("id"), str) and b["id"] not in self.seen
                    and self._feed_use(b["id"], b.get("name"), b.get("input"))):
                self.seen.add(b["id"])

    def _feed_use(self, uid: str, name, args) -> bool:
        """Under the lock: one tool call the agent made; whether it is a
        browser tier's and kept as pending."""
        call = _browser_call(name, args, self.servers)
        if call is None or len(self.pending) >= BROWSER_CALLS_MAX:
            return False
        self.pending[uid] = call
        return True

    def _feed_texts(self, msg: dict, now: float) -> None:
        """Under the lock: the text blocks of an assistant message."""
        content = msg.get("content")
        for b in content if isinstance(content, list) else []:
            if not (isinstance(b, dict) and b.get("type") == "text"
                    and isinstance(b.get("text"), str) and b["text"].strip()):
                continue
            if len(self.texts) == self.texts.maxlen:
                self.dropped += 1
            self.texts.append({"ts": now, "kind": "text",
                               "text": b["text"][:AGENT_TEXT_MAX_CHARS]})

    def _feed_pi_usage(self, usage) -> str:
        """Under the lock: the tokens and cost of one of pi's model calls (none
        without a usage), under a number of its own, which it returns: pi's
        calls carry no id."""
        n = str(len(self.per_message))
        self.per_message[n] = pi_usage(usage)[0]
        cost = usage.get("cost") if isinstance(usage, dict) else None
        cost = cost.get("total") if isinstance(cost, dict) else None
        if _is_num(cost) and cost >= 0:
            self.cost_usd = (self.cost_usd or 0) + cost
        return n

    def _feed_pi(self, ev: dict, now: float) -> None:
        """Under the lock: one event of pi's stream (any other is ignored)."""
        kind, msg = ev.get("type"), ev.get("message")
        if kind == "tool_execution_start" and isinstance(ev.get("toolCallId"), str):
            self._feed_use(ev["toolCallId"], ev.get("toolName"), ev.get("args"))
        elif kind == "tool_execution_end" and isinstance(ev.get("toolCallId"), str) \
                and ev["toolCallId"] in self.pending:
            error, result = ev.get("isError") is True, ev.get("result")
            self._complete(ev["toolCallId"], error,
                           _result_first_line(result.get("content"))
                           if error and isinstance(result, dict) else "", now)
        elif kind == "compaction_end" and isinstance(ev.get("result"), dict):
            self.compactions += 1
            self._feed_pi_usage(ev["result"].get("usage"))
        elif kind == "message_end" and isinstance(msg, dict) and msg.get("role") == "assistant":
            if isinstance(msg.get("usage"), dict):
                n = self._feed_pi_usage(msg["usage"])
                self.prompts[n] = pi_usage(msg["usage"])[1]
            self._feed_texts(msg, now)
            error = msg.get("stopReason") in ("error", "aborted")
            texts = [b["text"] for b in msg.get("content") or [] if isinstance(b, dict)
                     and b.get("type") == "text" and isinstance(b.get("text"), str)]
            self.last_pi = {"is_error": error,
                            "text": str(msg.get("errorMessage") or msg["stopReason"] if error
                                        else "\n".join(texts))}

    def pi_end(self) -> dict | None:
        """How a run of pi's ended, by its last assistant message:
        {"is_error", "text"} (the provider's error, else the message's text);
        None when the model never answered."""
        with self.lock:
            return dict(self.last_pi) if self.last_pi is not None else None

    def tokens(self) -> int:
        with self.lock:
            return self.final if self.final is not None else sum(self.per_message.values())

    def metrics(self) -> dict:
        """The view's `context`, `compactions` and `cost_usd`."""
        with self.lock:
            return {"context": max(self.prompts.values()) if self.prompts else None,
                    "compactions": self.compactions, "cost_usd": self.cost_usd}

    def work_texts(self) -> tuple[list[dict], bool]:
        with self.lock:
            return list(self.texts), self.dropped > 0

    def feed(self, line: bytes) -> None:
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            return
        if not isinstance(ev, dict):
            return
        now = time.time()
        if ev.get("type") == "result":
            cost = ev.get("total_cost_usd")
            with self.lock:
                self.final = usage_tokens(ev.get("usage"))
                if _is_num(cost) and cost >= 0:
                    self.cost_usd = cost
            return
        if ev.get("type") == "system" and ev.get("subtype") == "compact_boundary":
            with self.lock:
                self.compactions += 1
            return
        if ev.get("type") == "user" and isinstance(ev.get("message"), dict):
            with self.lock:
                self._feed_results(ev["message"], now)
            return
        if ev.get("type") != "assistant" or not isinstance(ev.get("message"), dict):
            with self.lock:
                self._feed_pi(ev, now)
            return
        msg = ev["message"]
        with self.lock:
            self._feed_uses(msg)
            if isinstance(msg.get("id"), str) and isinstance(msg.get("usage"), dict):
                self.per_message[msg["id"]] = usage_tokens(msg["usage"])
                self.prompts[msg["id"]] = usage_prompt(msg["usage"])
            self._feed_texts(msg, now)


def follow(name: str, stream: AgentStream) -> tuple[threading.Thread, subprocess.Popen | None]:
    """Follow a started container's output (`docker logs -f`, which ends when
    the container does) in a thread feeding `stream`; every line is read at
    most STREAM_LINE_MAX_BYTES at a time and a longer one is skipped. Returns
    the thread and the process (None when docker could not be run)."""
    try:
        proc = subprocess.Popen(["docker", "logs", "-f", name], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError:
        proc = None

    def read() -> None:
        if proc is None:
            return
        skipping = False
        try:
            while True:
                piece = proc.stdout.readline(STREAM_LINE_MAX_BYTES)
                if not piece:
                    break
                whole = piece.endswith(b"\n")
                if skipping:
                    skipping = not whole        # inside a line past the cap, to its end
                    continue
                if not whole and len(piece) >= STREAM_LINE_MAX_BYTES:
                    skipping = True             # the start of a line past the cap
                    stream.feed_oversized(piece)
                    continue
                stream.feed(piece)
        finally:
            proc.stdout.close()
            proc.wait()

    t = threading.Thread(target=read, daemon=True)
    t.start()
    return t, proc


def end_follow(follower: tuple[threading.Thread, subprocess.Popen | None]) -> None:
    """After the container ended: let the follower read what is left (its
    `docker logs -f` ends with the container), killing it past one docker
    call's bound, and reap it."""
    thread, proc = follower
    thread.join(DOCKER_CALL_S)
    if thread.is_alive() and proc is not None:
        proc.kill()
        thread.join()


# --- searches -----------------------------------------------------------------------

class Searches:
    """Every job the service knows, in memory (a restart forgets them and its
    start removes what they left). A job has a kind ("search", or "review": a
    security review, which only the host asks for and gets) and the account it
    signs in with, and waits its turn behind the jobs of that account, of
    either kind. One lock guards the table, the queue, the accounts' states
    and the recent list; docker work happens outside it."""

    def __init__(self) -> None:
        self.lock = threading.Condition()
        self.table: dict[str, dict] = {}
        self.queue: collections.deque = collections.deque()
        # {account id: {"state", "limit"}} (_account_states).
        self.states: dict[str, dict] = {}
        # {account id: when the operator last set it ready} (account_ready).
        self.ready_at: dict[str, float] = {}
        # The searches that ended, newest first, one line each: they outlive
        # the caller's collect and the operator's clear (which remove the
        # search and its files, not this line).
        # Each line also keeps its search's work view as it ended (the dict
        # view() returned at that moment), opened from the page after the search
        # was collected too; the list read never carries it. What one costs at
        # most: the question (QUESTION_MAX_CHARS, 32k characters), the reason
        # (the agent's words are AGENT_TEXT_MAX_CHARS of it, the rest is RS's
        # own sentence) and VIEW_TAIL_ENTRIES entries of at most 3 x
        # TRACE_NAME_MAX_CHARS + 2 x TRACE_TARGET_MAX_CHARS (a tool call) or
        # VIEW_TEXT_TAIL_CHARS (a text), about 20k characters for the ten: some
        # 55k characters, 220 KB in memory when every one is a 4-byte character.
        # RECENT_MAX of them stay under 23 MB at worst; real questions are a
        # paragraph, so a full list is a few MB at most.
        # A line whose search ended with a report also keeps that report in
        # full (its summary, sources and tiers as the agent wrote them, as
        # compact JSON bytes), opened from the page's Report button; the list
        # read carries only `has_report`. What it costs: at most about
        # REPORT_MAX_BYTES per kept search (the report was read with that cap),
        # so RECENT_MAX x that, about 100 MB, when every search left a report at
        # the cap; real reports are a few KB, a full list well under a MB.
        self.recent: collections.deque = collections.deque()
        # The operator's conversations (load_conversations at start), the one
        # asked in last first; each ask in it keeps what its message shows once
        # it ended (its work view as it ended and its full report). `conv_error`
        # is the damaged-file text while the file on disk cannot be read as RS
        # wrote it: the file is then left as it is, the reads answer with the
        # text and every ask is refused, until Clear conversations.
        self.conversations: list[dict] = []
        self.conv_error: str | None = None

    # --- an account's jobs (under the lock) ---

    def _ahead(self, sid: str) -> int:
        """How many jobs of its account wait ahead of a job (0 when it does
        not wait)."""
        if sid not in self.queue:
            return 0
        waiting = [s for s in self.queue
                   if self.table[s]["account"] == self.table[sid]["account"]]
        return waiting.index(sid)

    def _running_on(self, account: str) -> int:
        return sum(r["account"] == account and r["state"] in ("starting", "running")
                   for r in self.table.values())

    @staticmethod
    def _held(rec: dict, states: dict) -> dict | None:
        """The limit a waiting job waits out ({"until"}, None when it is not
        known when it ends), or None (`states`: _account_states)."""
        a = states.get(rec["account"])
        return ({"until": a["limit"]["until"]}
                if rec["state"] == "queued" and a and a["state"] == "limit" else None)

    def _account_states(self) -> dict[str, dict]:
        """The delivered accounts' states. The delivery gives an account's first
        one; from then on it is what the runs and the operator made of it, until
        the account is no longer delivered. A limit whose time has passed is
        over."""
        delivered = read_accounts()
        if delivered is not None:
            self.states = {aid: self.states.get(aid) or {"state": a["state"], "limit": a["limit"]}
                           for aid, a in delivered.items()}
        for aid, a in self.states.items():
            if a["state"] == "limit" and a["limit"]["until"] is not None \
                    and a["limit"]["until"] <= time.time():
                self.states[aid] = {"state": "ready", "limit": None}
        return self.states

    # --- the accounts' states ---

    def account_states(self) -> dict[str, dict]:
        with self.lock:
            return dict(self._account_states())

    def set_account(self, aid: str, state: str, limit: dict | None = None,
                    run_started: float | None = None) -> bool:
        """What a run, a test or the operator made of an account; its waiting
        jobs look again. A run (`run_started`) from before the operator last
        set the account ready says nothing about it any more: it may have used
        the credential from before. False when nothing was set, for that or
        because the account is not among the delivered ones."""
        with self.lock:
            if aid not in self._account_states() or (
                    run_started is not None and run_started < self.ready_at.get(aid, 0)):
                return False
            self.states[aid] = {"state": state, "limit": limit}
            self.lock.notify_all()
        log(f"account {aid}: {state}")
        return True

    def account_ready(self, aid: str) -> bool:
        """The operator's word that an account can be used: its credential was
        stored again, or its limit is over."""
        with self.lock:
            if not self.set_account(aid, "ready"):
                return False
            self.ready_at[aid] = time.time()
        return True

    # --- the caller's four tools ---

    def submit(self, project: str, consumer: str, question: str, searcher: str,
               vpn: bool) -> dict:
        settings = self._submit_settings(question, searcher, vpn)
        sid = secrets.token_hex(8)
        with self.lock:
            self._enqueue_search(sid, project, consumer, question.strip(), question.strip(),
                                 settings, vpn, None)
            ahead = self._ahead(sid)
            account = self.table[sid]["account"]
            running = self._running_on(account)
        return {"search_id": sid, "searcher": settings["searcher"]["name"], "vpn": vpn,
                "state": "queued", "ahead_in_queue": ahead,
                "searches_at_once": account_at_once(account),
                "running_now": running,
                "next": ("go on with your work; search_wait returns when a search "
                         "of yours ends")}

    @staticmethod
    def _submit_settings(question, searcher: str, vpn: bool) -> dict:
        """The settings a new search runs with, after the checks every search
        passes (settings saved, the searcher named, a question of a size the
        agent's environment carries; a VPN search, the VPN version on).
        ToolRefusal otherwise."""
        settings = read_settings()
        if settings is None:
            raise ToolRefusal("the search service has no settings yet; the operator "
                              "saves the searcher on the Search page")
        s = settings["searcher"]
        if searcher and searcher != s["name"]:
            raise ToolRefusal(f"there is no searcher named {searcher}; the searchers "
                              f"are: {s['name']}")
        if vpn and not vpn_on():
            raise ToolRefusal(VPN_OFF)
        if not isinstance(question, str) or not question.strip():
            raise ToolRefusal("the question is empty")
        if len(question) > QUESTION_MAX_CHARS:
            raise ToolRefusal(f"the question is longer than {QUESTION_MAX_CHARS} "
                              "characters; put long material in a file the "
                              "question names instead")
        return settings

    def _enqueue(self, sid: str, kind: str, project: str, agent: str, model: str, effort: str,
                 account_kind: str, **job) -> None:
        """Under the lock: a new job in the table and at the end of the one
        queue, and its thread. `job` is what its kind adds; `question` (what
        the view shows it by), `prompt` (what its agent is asked),
        `searcher`, `vpn` and `conversation` are there for every kind."""
        self.table[sid] = {
            "id": sid, "kind": kind, "account": account_id(agent, pi_provider(model), account_kind),
            "account_kind": account_kind,
            "project": project, "agent": agent, "model": model, "effort": effort, **job,
            "state": "queued", "submitted_at": time.time(),
            "started_at": None, "finished_at": None, "outcome": None,
            "stream": AgentStream(), "stop": False}
        self.queue.append(sid)
        self.lock.notify_all()
        threading.Thread(target=self._run, args=(sid,), daemon=True).start()

    def _enqueue_search(self, sid: str, project: str, consumer: str, question: str, prompt: str,
                        settings: dict, vpn: bool, conversation: str | None) -> None:
        """Under the lock: queue a new search. `question` is what its rows
        show, `prompt` what its agent is asked (the same but for an ask that
        includes its conversation); `vpn` whether it is a VPN search;
        `conversation` is an ask's conversation id."""
        s = settings["searcher"]
        model, effort = ((s["pi_model"], s["pi_thinking"]) if s["agent"] == PI
                         else (s["model"], s["effort"]))
        self._enqueue(sid, "search", project, s["agent"], model, effort, s["account_kind"],
                      consumer=consumer,
                      question=question, prompt=prompt, conversation=conversation,
                      searcher=s["name"], tiers=dict(s["tiers"]), vpn=vpn,
                      contact=settings["contact"], tries_per_exit=settings["tries_per_exit"])
        log(f"submit {sid} for {project}/{consumer}")

    # --- the host's security reviews ---

    def review_submit(self, agent: str, model: str, effort: str, project: str, target: str,
                      title: str, prompt: str, diff: str, account_kind: str) -> dict:
        """Queue a review of `diff` for `project`; `target` and `title` say
        what it reviews."""
        sid = secrets.token_hex(8)
        with self.lock:
            self._enqueue(sid, "review", project, agent, model, effort, account_kind, target=target,
                          question=title, prompt=prompt, diff=diff, told_ahead=None,
                          searcher="", vpn=False, conversation=None)
        log(f"submit review {sid} for {project}")
        return {"id": sid}

    def review_wait(self, sid: str, seen: str) -> dict | None:
        """A review's state as soon as it is not `seen` or its place in the
        queue is not the one last told, or after WAIT_MAX_S. The answer that
        carries its end forgets it. None when there is no such review."""
        deadline = time.monotonic() + WAIT_MAX_S
        with self.lock:
            while True:
                rec = self.table.get(sid)
                if rec is None or rec["kind"] != "review":
                    return None
                if rec["state"] in ENDED:
                    del self.table[sid]
                    out = rec["outcome"]
                    return ({"state": "done", "text": out["text"]} if rec["state"] == "done"
                            else {"state": "failed", "reason": out["reason"],
                                  "log": out.get("log", "")})
                ahead, left = self._ahead(sid), deadline - time.monotonic()
                if rec["state"] != seen or ahead != rec["told_ahead"] or left <= 0:
                    rec["told_ahead"] = ahead
                    return {"state": rec["state"], "ahead": ahead,
                            "limit": self._held(rec, self._account_states())}
                self.lock.wait(left)

    # --- the operator's asks (the Search page's Quick Search) ---

    def ask(self, question, conversation, include: bool, vpn: bool) -> dict:
        """The operator's question: a search like any other (the same queue,
        searcher and sign-in) under OPERATOR_PROJECT, a VPN search when `vpn`,
        added to a conversation (a new one when `conversation` is None). With `include`
        the searcher is asked the conversation's earlier questions and
        answers too; the rows show only what the operator typed. The
        conversation is saved before the search is queued: a save that fails
        starts nothing."""
        settings = self._submit_settings(question, "", vpn)
        question = question.strip()
        with self.lock:
            if self.conv_error:
                raise ToolRefusal(self.conv_error)
            conv = None
            if conversation is not None:
                conv = next((c for c in self.conversations if c["id"] == conversation), None)
                if conv is None:
                    raise ToolRefusal(NO_SUCH_CONVERSATION)
            prompt = question
            if include and conv is not None:
                prompt = self._compose(conv, question)
                if len(prompt) > QUESTION_MAX_CHARS:
                    raise ToolRefusal(TOO_LONG_TO_INCLUDE)
            sid = secrets.token_hex(8)
            now = time.time()
            entry = {"id": sid, "question": question, "searcher": settings["searcher"]["name"],
                     "vpn": vpn, "submitted_at": now, "view": None, "report": None}
            if conv is None:
                cid = secrets.token_hex(8)
                conv = {"id": cid, "created_at": now, "updated_at": now, "asks": [entry]}
                kept = [conv] + self.conversations
            else:
                cid = conv["id"]
                conv = dict(conv, updated_at=now, asks=conv["asks"] + [entry])
                kept = [conv] + [c for c in self.conversations if c["id"] != cid]
            problem = self._save_conversations(kept)
            if problem:
                raise ToolRefusal(problem)
            self.conversations = kept
            self._enqueue_search(sid, OPERATOR_PROJECT, OPERATOR_CONSUMER, question, prompt,
                                 settings, vpn, cid)
        return {"conversation": cid, "ask": sid, "state": "queued"}

    @staticmethod
    def _compose(conv: dict, question: str) -> str:
        """What the searcher is asked when the conversation is included: every
        earlier question with its answer (the summary and the numbered
        sources, or why there is none), oldest first, then the new question."""
        lines = ["The earlier questions of this conversation and their answers, oldest "
                 "first:", ""]
        for n, a in enumerate(conv["asks"], 1):
            lines.append(f"Question {n}: {a['question']}")
            rep, view = a["report"], a["view"]
            if rep is not None:
                lines.append(f"Answer {n}: {_as_text(rep.get('summary'))}")
                sources = rep.get("sources")
                items = sources if isinstance(sources, list) else [sources]
                if items:
                    lines.append(f"Sources of answer {n}:")
                for i, s in enumerate(items, 1):
                    num = s.get("n") if isinstance(s, dict) else None
                    num = num if isinstance(num, int) and not isinstance(num, bool) else i
                    lines.append(f"[{num}] {_source_line(s)}")
            elif view is not None:
                lines.append(f"Answer {n}: (no answer: {view['reason']})")
            else:
                lines.append(f"Answer {n}: (no answer: {ASK_NOT_ENDED})")
            lines.append("")
        lines.append(f"The new question: {question}")
        return "\n".join(lines)

    def _ask_state(self, a: dict) -> str:
        """Under the lock: an ask's state (live while it is in the table)."""
        if a["view"] is not None:
            return a["view"]["state"]
        rec = self.table.get(a["id"])
        return rec["state"] if rec is not None else "failed"

    def conversations_list(self) -> dict:
        with self.lock:
            if self.conv_error:
                return {"conversations": [], "error": self.conv_error}
            return {"conversations": [
                {"id": c["id"], "title": c["asks"][0]["question"][:LIST_QUESTION_MAX_CHARS],
                 "updated_at": c["updated_at"], "asks": len(c["asks"]),
                 "last_state": self._ask_state(c["asks"][-1])}
                for c in self.conversations], "error": None}

    def conversation(self, cid: str) -> dict:
        """One conversation, its asks oldest first: an ended one as its entry
        keeps it, a waiting or running one live from the table (its place in
        the queue, its work so far). ToolRefusal when it is not kept (or the
        file is damaged)."""
        with self.lock:
            if self.conv_error:
                raise ToolRefusal(self.conv_error)
            conv = next((c for c in self.conversations if c["id"] == cid), None)
            if conv is None:
                raise ToolRefusal(NO_SUCH_CONVERSATION)
            live = {a["id"]: dict(self.table[a["id"]]) for a in conv["asks"]
                    if a["view"] is None and a["id"] in self.table}
            ahead = {sid: self._ahead(sid) for sid in live}
        asks = []
        for a in conv["asks"]:
            row = {"id": a["id"], "question": a["question"], "searcher": a["searcher"],
                   "vpn": a["vpn"], "ahead": None, "reason": None, "summary": None, "sources": [], "tiers": []}
            rec = live.get(a["id"])
            if a["view"] is not None:
                v, rep = a["view"], a["report"]
                row.update(state=v["state"], waited_s=v["waited_s"], ran_s=v["ran_s"],
                           tokens=v["tokens"], reason=v["reason"], work=v["work"],
                           **{k: v.get(k, d) for k, d in NO_METRICS.items()})
                if rep is not None:
                    # The summary as text, so null means "no report".
                    row.update(summary=_as_text(rep.get("summary")),
                               sources=rep.get("sources"), tiers=rep.get("tiers"))
            elif rec is not None:
                tools = (self._trace_tools(a["id"], rec["stream"].exit_names())
                         if rec["state"] != "queued" else [])
                v = self._build_view(rec, tools)
                row.update(state=v["state"], waited_s=v["waited_s"], ran_s=v["ran_s"],
                           tokens=v["tokens"], reason=v["reason"], work=v["work"],
                           **{k: v[k] for k in NO_METRICS})
                if rec["state"] == "queued":
                    row["ahead"] = ahead[a["id"]]
            else:
                row.update(state="failed", waited_s=0, ran_s=0, tokens=0, reason=ASK_LOST,
                           work=[], **NO_METRICS)
            asks.append(row)
        return {"id": cid, "title": conv["asks"][0]["question"][:LIST_QUESTION_MAX_CHARS],
                "asks": asks}

    def conversations_clear(self) -> dict:
        """Clear conversations: the file goes, by its name (a damaged one
        too), and the store is empty. An ask still running keeps running and
        is collected at its end as any ask is; it is no longer in any
        conversation."""
        with self.lock:
            n = len(self.conversations)
            try:
                os.unlink(os.path.join(CONVERSATIONS_DIR, CONVERSATIONS_NAME))
            except FileNotFoundError:
                pass
            except OSError as e:
                raise ToolRefusal("the conversations could not be removed "
                                  f"({e.strerror or 'remove failed'})")
            self.conversations = []
            self.conv_error = None
        log(f"conversations cleared ({n})")
        return {"cleared": n}

    def conversation_delete(self, cid: str) -> dict:
        """Delete one conversation: it goes from the store, which is saved
        (the file is written again; nothing is removed). An ask of it still
        running keeps running and is collected at its end as any ask is; it
        is no longer in any conversation. ToolRefusal when it is not kept, the
        file is damaged, or the save fails (the store is then unchanged)."""
        with self.lock:
            if self.conv_error:
                raise ToolRefusal(self.conv_error)
            kept = [c for c in self.conversations if c["id"] != cid]
            if len(kept) == len(self.conversations):
                raise ToolRefusal(NO_SUCH_CONVERSATION)
            problem = self._save_conversations(kept)
            if problem:
                raise ToolRefusal(problem)
            self.conversations = kept
        log(f"conversation {cid} deleted")
        return {"deleted": cid}

    def _find_ask(self, sid: str) -> dict | None:
        """Under the lock: an ended ask's entry in the conversations."""
        for c in self.conversations:
            for a in c["asks"]:
                if a["id"] == sid and a["view"] is not None:
                    return a
        return None

    def _ask_ended(self, rec: dict, line: dict) -> None:
        """Under the lock, once per ask, when it ends (any way), after its
        recent line: what its message shows from now on goes into its
        conversation entry, which is saved (a failed save is logged; the
        store keeps it, and the next save writes it)."""
        sid, cid = rec["id"], rec["conversation"]
        report = ({k: rec["outcome"][k] for k in ("summary", "sources", "tiers")}
                  if "summary" in rec["outcome"] else None)
        kept = []
        found = False
        for c in self.conversations:
            if c["id"] == cid:
                found = True
                c = dict(c, asks=[dict(a, view=line["view"], report=report) if a["id"] == sid
                                  else a for a in c["asks"]])
            kept.append(c)
        if not found:
            return                          # deleted or cleared meanwhile
        self.conversations = kept
        problem = self._save_conversations(kept)
        if problem:
            log(f"ask {sid}: {problem}")

    def _collect_ask(self, sid: str) -> None:
        """Outside the lock, after _ask_ended: no agent collects an ask, so the
        service does, at once: its container, network and volume (its files)
        by name, and its row in the table."""
        problems = remove_search(sid)
        with self.lock:
            self.table.pop(sid, None)
        log(f"collected ask {sid}" + (f" ({'; '.join(problems)})" if problems else ""))

    # --- the conversations file ---

    def load_conversations(self) -> None:
        """At start: the conversations file, or the damaged-file state (the
        file is left untouched). An ask that had not ended when the service
        stopped ends now, as failed, and the file is saved."""
        convs, why = _read_conversations()
        with self.lock:
            if why is not None:
                self.conv_error = CONVERSATIONS_DAMAGED.format(why=why)
                log(f"conversations: {why}; kept as they are until cleared")
                return
            lost = False
            for c in convs:
                for a in c["asks"]:
                    # An ask saved before VPN searches existed was a normal one.
                    a.setdefault("vpn", False)
                    if a["view"] is not None:
                        a["view"].setdefault("vpn", a["vpn"])
                    if a["view"] is None:
                        lost = True
                        a["view"] = {"id": a["id"], "state": "failed",
                                     "question": a["question"], "searcher": a["searcher"],
                                     "vpn": a["vpn"],
                                     "tokens": 0, **NO_METRICS, "waited_s": 0, "ran_s": 0,
                                     "reason": ASK_LOST, "work": [], "truncated": False}
            self.conversations = convs
            if lost:
                problem = self._save_conversations(convs)
                if problem:
                    log(f"conversations: {problem}")
        log(f"conversations: {len(convs)} kept")

    def _save_conversations(self, convs: list[dict]) -> str | None:
        """Under the lock: write the conversations, all of them
        (_write_own_file). None, or why it could not be written."""
        problem = _write_own_file(CONVERSATIONS_NAME, json.dumps(
            {"version": CONVERSATIONS_VERSION, "conversations": convs},
            ensure_ascii=False, separators=(",", ":")).encode())
        return problem and f"the conversations could not be saved ({problem})"

    def get(self, project: str, sid: str, vpn: bool) -> dict:
        """The caller's own search asked through this path (`vpn`: the
        search-vpn server's), or a not-found refusal (another project's search
        is not found either, nor any review, whatever project it is for). The
        caller's own search asked through the other server is refused with
        that server's name."""
        if not isinstance(sid, str) or not ID_RE.match(sid):
            raise ToolRefusal("no search with that id was found for this project")
        with self.lock:
            rec = self.table.get(sid)
            if rec is None or rec["kind"] != "search" or rec["project"] != project:
                raise ToolRefusal("no search with that id was found for this project")
            if rec["vpn"] != vpn:
                raise ToolRefusal(f"that search was asked through the {SERVER_NAMES[rec['vpn']]} "
                                  "MCP server; check and collect it there")
            return dict(rec)

    @staticmethod
    def _times(rec: dict) -> dict:
        """How long a search waited in the queue and has run (or ran)."""
        now = time.time()
        return {"waited_s": round((rec["started_at"] or rec["finished_at"] or now)
                                  - rec["submitted_at"]),
                "ran_s": (round((rec["finished_at"] or now) - rec["started_at"])
                          if rec["started_at"] else 0)}

    def check(self, project: str, sid: str, vpn: bool) -> dict:
        rec = self.get(project, sid, vpn)
        out = {"search_id": sid, "state": rec["state"], "searcher": rec["searcher"],
               "vpn": rec["vpn"], "question": rec["question"], **self._times(rec),
               "tokens": rec["stream"].tokens()}
        if rec["state"] == "queued":
            with self.lock:
                out["ahead_in_queue"] = self._ahead(sid)
        if rec["state"] in ("starting", "running"):
            act = self._activity(sid)
            if act:
                out["doing"] = act
        if rec["state"] in ENDED:
            out["outcome"] = rec["outcome"]["reason"]
            out.update(self._files(sid, rec["outcome"]))
            out["next"] = ((DOWNLOAD_FIRST + ", then " if out["files"] else "")
                           + "search_collect (it ends the search and removes its files)")
        return out

    @staticmethod
    def _files(sid: str, outcome: dict) -> dict:
        """An ended search's files as its caller's answers list them, and
        which kinds are handed over now."""
        root = volume_root(SEARCH_PREFIX + sid)
        kinds = kinds_allowed()
        return {"files": [dict(f, path=f"files/{sid}/{f['name']}")
                          for f in (list_volume_files(root, reported_files(outcome), kinds)
                                    if root else [])],
                "kinds_handed_over": kinds_text(kinds)}

    def wait(self, project: str, sids, wait_s, vpn: bool) -> dict:
        """Wait until any of the caller's listed searches has ended, or at most
        `wait_s` seconds (WAIT_MAX_S when omitted, and never longer), then each
        one's state as check() gives it; one that ended during the wait is
        marked. Each id is checked as check() checks it, before any wait. The
        wait is on the lock's condition, which every end notifies (_finish and
        the operator's stop of a queued search)."""
        if not isinstance(sids, list) or not sids or not all(isinstance(s, str) for s in sids):
            raise ToolRefusal("search_ids is a list of one or more search ids")
        if wait_s is None:
            bound = WAIT_MAX_S
        elif isinstance(wait_s, bool) or not isinstance(wait_s, (int, float)) \
                or not wait_s >= 0:
            raise ToolRefusal("wait_s is a number of seconds, 0 or more")
        else:
            bound = min(float(wait_s), WAIT_MAX_S)
        sids = list(dict.fromkeys(sids))
        ended_at_start = {sid for sid in sids
                          if self.get(project, sid, vpn)["state"] in ENDED}
        start = time.monotonic()
        deadline = start + bound

        def ended(sid: str) -> bool:
            rec = self.table.get(sid)
            return rec is None or rec["state"] in ENDED

        with self.lock:
            while not any(ended(sid) for sid in sids):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.lock.wait(left)
        searches = []
        for sid in sids:
            try:
                out = self.check(project, sid, vpn)
            except ToolRefusal as e:
                # Collected (or cleared) by someone else while this call waited.
                searches.append({"search_id": sid, "state": "gone", "reason": str(e)})
                continue
            if out["state"] in ENDED and sid not in ended_at_start:
                out["ended_while_waiting"] = True
            searches.append(out)
        any_ended = any(s["state"] in ENDED or s["state"] == "gone" for s in searches)
        return {"waited_s": round(time.monotonic() - start, 1),
                "returned_because": ("a search has ended" if any_ended
                                     else f"the wait reached its bound ({bound:g} s)"),
                "searches": searches,
                "next": ((DOWNLOAD_FIRST + ", then " if any(s.get("files") for s in searches)
                          else "") + "collect the ended searches"
                         if any_ended else
                         "none has ended yet: call search_wait again when you have "
                         "nothing else to do")}

    def collect(self, project: str, sid: str, keep: bool, vpn: bool) -> dict:
        rec = self.get(project, sid, vpn)
        if rec["state"] not in ENDED:
            return {"search_id": sid, "state": rec["state"],
                    "next": "the search has not ended yet; search_wait returns when it ends"}
        result = dict(rec["outcome"])
        result.update({"search_id": sid, "state": rec["state"],
                       "question": rec["question"], "searcher": rec["searcher"],
                       "model": rec["model"] + (f" {rec['effort']}" if rec["effort"] else ""),
                       "tokens": rec["stream"].tokens()})
        result.update(self._files(sid, rec["outcome"]))
        if "sources" in result:
            result["sources"] = sources_handed_over(result["sources"],
                                                    {f["name"] for f in result["files"]})
        if keep:
            result["kept"] = ("the search and its files stay until you collect "
                              "it without keep")
            return result
        problems = remove_search(sid)
        with self.lock:
            self.table.pop(sid, None)
        if problems:
            log(f"collect {sid}: {'; '.join(problems)}")
            result["cleanup"] = problems
        else:
            result["removed"] = "the search's container, network and files are gone"
        log(f"collected {sid} by {project}")
        return result

    # --- the operator's view ---

    def counts(self) -> dict:
        with self.lock:
            c = collections.Counter(r["state"] for r in self.table.values())
        return {"queued": c["queued"], "running": c["starting"] + c["running"],
                "ended": c["done"] + c["failed"]}

    def clear_ended(self) -> dict:
        """The operator's clear: every search that has ended and was not
        collected goes, by name, and every ended review whose end the host
        never fetched. Running and queued ones are left alone."""
        with self.lock:
            ids = [sid for sid, r in self.table.items() if r["state"] in ENDED]
        problems = []
        for sid in ids:
            problems += remove_search(sid)
            with self.lock:
                self.table.pop(sid, None)
        return {"cleared": len(ids), "problems": problems}

    def active(self) -> dict:
        """The operator's list: every waiting and running job, oldest first
        (`kind` says which: a review has its target and title where a search
        has its consumer, question and searcher), with its account's label
        and, while it waits on one whose limit is reached, when that ends
        (`limit`, _held), and the searches that ended, newest first (at most
        the setting's `recent`)."""
        def asked(r: dict) -> dict:
            question = r["question"][:LIST_QUESTION_MAX_CHARS]
            if r["kind"] == "review":
                return {"target": r["target"], "title": question}
            return {"consumer": r["consumer"], "question": question,
                    "searcher": r["searcher"], "vpn": r["vpn"]}
        with self.lock:
            recs = sorted((dict(r) for r in self.table.values() if r["state"] not in ENDED),
                          key=lambda r: r["submitted_at"])
            states = self._account_states()
            kept = self._trim_recent()
            recent = [{**{k: v for k, v in e.items() if k not in ("view", "report")},
                       "has_report": e["report"] is not None} for e in self.recent]
        return {"searches": [
            {"id": r["id"], "kind": r["kind"], "project": r["project"], **asked(r),
             "account": account_label(r["agent"], pi_provider(r["model"]), r["account_kind"]),
             "limit": self._held(r, states),
             "state": r["state"], **self._times(r), "tokens": r["stream"].tokens(),
             **r["stream"].metrics()}
            for r in recs], "recent": recent, "recent_kept": kept}

    def _trim_recent(self) -> int:
        """Under the lock: drop the oldest recent lines past the setting's
        `recent` (read now: a lowered value trims at once). Returns it."""
        settings = read_settings()
        kept = settings["recent"] if settings else DEFAULT_RECENT
        while len(self.recent) > kept:
            self.recent.pop()
        return kept

    def _keep_end(self, rec: dict, tools: list[dict]) -> None:
        """Under the lock, once per job, when it ends (any way): what stays of
        a search, its recent line and an ask's conversation entry. Nothing
        stays of a review: the host keeps its reviews."""
        if rec["kind"] != "search":
            return
        line = self._record_end(rec, tools)
        if rec["conversation"] is not None:
            self._ask_ended(rec, line)

    def _record_end(self, rec: dict, tools: list[dict]) -> dict:
        """Under the lock, once per search, when it ends (any way): its line
        in the recent list, with its work view as it ended (`tools`: its
        trace's tool calls, read outside the lock before it ended), and its
        report when it ended with one. Returns the line."""
        line = {
            "id": rec["id"], "view": self._build_view(rec, tools),
            "report": (json.dumps({k: rec["outcome"][k] for k in ("summary", "sources", "tiers")},
                                  ensure_ascii=False, separators=(",", ":")).encode()
                       if "summary" in rec["outcome"] else None),
            "project": rec["project"], "consumer": rec["consumer"],
            "question": rec["question"][:LIST_QUESTION_MAX_CHARS],
            "searcher": rec["searcher"], "vpn": rec["vpn"], "state": rec["state"],
            "reason": rec["outcome"]["reason"][:RECENT_REASON_MAX_CHARS],
            "ended_at": rec["finished_at"],
            "ran_s": (round(rec["finished_at"] - rec["started_at"])
                      if rec["started_at"] else 0),
            "tokens": rec["stream"].tokens(), **rec["stream"].metrics()}
        self.recent.appendleft(line)
        self._trim_recent()
        return line

    def view(self, sid: str) -> dict | None:
        """The operator's read-only view of one search: live while it is in
        the table (ended and not collected too), else as it ended, from its
        recent line or (an ask) its conversation entry. None when it is in
        none of them."""
        with self.lock:
            rec = self.table.get(sid)
            rec = dict(rec) if rec is not None else None
            if rec is None:
                self._trim_recent()
                for e in self.recent:
                    if e["id"] == sid:
                        return dict(e["view"])
                a = self._find_ask(sid)
                return {**NO_METRICS, **a["view"]} if a is not None else None
        tools = (self._trace_tools(sid, rec["stream"].exit_names())
                 if rec["state"] != "queued" else [])
        return self._build_view(rec, tools)

    def report(self, sid: str) -> dict | None:
        """The operator's read of one search's report, as the agent wrote it:
        from the table while it is there (ended with a report), else from its
        recent line or (an ask) its conversation entry. `has_report` is False
        for a search the service knows that has none (still running, or ended
        without one). None when it is in none of them."""
        with self.lock:
            rec = self.table.get(sid)
            if rec is not None:
                out = {"id": sid, "state": rec["state"], "question": rec["question"],
                       "searcher": rec["searcher"], "vpn": rec["vpn"]}
                o = rec.get("outcome") or {}
                if rec["state"] in ENDED and "summary" in o:
                    return {**out, "has_report": True,
                            **{k: o[k] for k in ("summary", "sources", "tiers")}}
                raw = None
            else:
                self._trim_recent()
                for e in self.recent:
                    if e["id"] == sid:
                        out = {"id": sid, "state": e["state"], "question": e["view"]["question"],
                               "searcher": e["searcher"], "vpn": e["vpn"]}
                        raw = e["report"]
                        break
                else:
                    a = self._find_ask(sid)
                    if a is None:
                        return None
                    out = {"id": sid, "state": a["view"]["state"], "question": a["question"],
                           "searcher": a["view"]["searcher"], "vpn": a["vpn"]}
                    if a["report"] is None:
                        return {**out, "has_report": False}
                    return {**out, "has_report": True,
                            **{k: a["report"][k] for k in ("summary", "sources", "tiers")}}
        if raw is None:
            return {**out, "has_report": False}
        return {**out, "has_report": True, **json.loads(raw)}

    @staticmethod
    def _trace_tools(sid: str, exits) -> list[dict]:
        """Outside the lock: the tool calls of a search's trace (none when it
        has no volume); `exits`: a VPN search's exits, which its entries may
        name."""
        root = volume_root(SEARCH_PREFIX + sid)
        return _trace_work(read_volume_file(root, OUT_DIR, TRACE_NAME, TRACE_MAX_BYTES)
                           if root else None, exits)

    def _build_view(self, rec: dict, tools: list[dict]) -> dict:
        """One search's view from its record and its trace's tool calls: the
        tool calls and the agent's text blocks, oldest first: the newest
        VIEW_TAIL_ENTRIES, a text cut to its end. No reads of the volume, so
        it may run under the lock."""
        texts, dropped = rec["stream"].work_texts()
        calls, calls_dropped = rec["stream"].work_calls()
        dropped = dropped or calls_dropped
        work = sorted(tools + calls + texts, key=lambda e: e["ts"])
        out = {"id": rec["id"], "state": rec["state"], "question": rec["question"],
               "searcher": rec["searcher"], "vpn": rec["vpn"],
               "tokens": rec["stream"].tokens(), **rec["stream"].metrics(), **self._times(rec),
               "reason": rec["outcome"]["reason"] if rec["state"] in ENDED else None,
               "work": [], "truncated": False}
        for entry in work[-VIEW_TAIL_ENTRIES:]:
            if entry["kind"] == "text" and len(entry["text"]) > VIEW_TEXT_TAIL_CHARS:
                entry = dict(entry, text="…" + entry["text"][-VIEW_TEXT_TAIL_CHARS:])
            out["work"].append(entry)
        out["truncated"] = dropped or len(work) > VIEW_TAIL_ENTRIES
        return out

    def stop(self, sid: str) -> dict | None:
        """The operator's stop. A queued job leaves the queue and ends at
        once (its waiting thread then exits without running); a starting or
        running one has its container killed, and its run ends it as stopped
        (a stop before its container exists is caught right after the
        container starts). None when no such job is waiting or running."""
        with self.lock:
            rec = self.table.get(sid)
            if rec is None or rec["state"] in ENDED:
                return None
            if rec["state"] == "queued":
                self._end_waiting(rec, STOPPED_QUEUED.format(kind=rec["kind"]))
                state = "failed"
            else:
                rec["stop"] = True
                state = rec["state"]
        if state == "failed":
            log(f"{rec['kind']} {sid} failed: {rec['outcome']['reason']}")
            if rec["conversation"] is not None:
                self._collect_ask(sid)
        else:
            docker("kill", SEARCH_PREFIX + sid)
            log(f"stop {sid} asked by the operator")
        return {"id": sid, "state": state, "stopped": True}

    def _end_waiting(self, rec: dict, reason: str) -> None:
        """Under the lock: a waiting job leaves the queue and ends as failed."""
        self.queue.remove(rec["id"])
        rec["state"] = "failed"
        rec["finished_at"] = time.time()
        rec["outcome"] = {"reason": reason}
        self._keep_end(rec, [])         # never started: no volume, no work
        self.lock.notify_all()

    def vpn_searxng_networks(self) -> list[str]:
        """The SearXNG networks of the VPN searches that are starting or
        running (the VPN's SearXNG joins them; a re-created one joins them
        again)."""
        with self.lock:
            return [searxng_net_name(r["id"]) for r in self.table.values()
                    if r["vpn"] and r["state"] in ("starting", "running")]

    def _stopped(self, sid: str) -> bool:
        with self.lock:
            return bool(self.table.get(sid, {}).get("stop"))

    # --- one job's run ---

    def _activity(self, sid: str) -> str | None:
        """What the agent is doing: its tool server's last trace line (one
        small read of the volume; nothing when it has not called a tool)."""
        root = volume_root(SEARCH_PREFIX + sid)
        data = read_volume_file(root, OUT_DIR, TRACE_NAME, TRACE_MAX_BYTES) if root else None
        if not data:
            return "starting the search agent"
        for line in reversed(data.decode("utf-8", "replace").splitlines()):
            try:
                ev = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(ev, dict) and isinstance(ev.get("tool"), str):
                return f"{ev['tool']}: {str(ev.get('target', ''))[:200]}"
        return None

    def _wait_turn(self, sid: str) -> bool:
        """Wait for this job's turn on its account and take a slot; False when
        it ended while it waited (it took no slot): the operator stopped it, or
        its account is gone or was refused. Nothing starts on an account whose
        limit is reached."""
        with self.lock:
            while True:
                if sid not in self.queue:
                    return False
                rec = self.table[sid]
                account = rec["account"]
                signs_in = rec["agent"], pi_provider(rec["model"]), rec["account_kind"]
                state = self._account_states().get(account, {}).get("state")
                at_once = account_at_once(account)
                if at_once is None or state in ("refused", "sign_in_again"):
                    reason = (no_account if at_once is None else account_refused)(*signs_in)
                    self._end_waiting(rec, reason)
                    break
                if (state != "limit" and self._ahead(sid) == 0
                        and self._running_on(account) < at_once):
                    self.queue.remove(sid)
                    rec["state"] = "starting"
                    rec["started_at"] = time.time()
                    self.lock.notify_all()
                    return True
                self.lock.wait(QUEUE_RECHECK_S)
        log(f"{rec['kind']} {sid} failed: {reason}")
        if rec["conversation"] is not None:
            self._collect_ask(sid)
        return False

    def _finish(self, rec: dict, state: str, outcome: dict) -> None:
        """A job that ran has ended (`rec`: its record as it started)."""
        # The trace is read before the search counts as ended: its container
        # is gone, so the trace is final, and no collect can remove the
        # volume yet. A search whose agent never ran has none: it ends, and
        # frees its slot, without a docker call.
        sid = rec["id"]
        with self.lock:
            ran = self.table[sid]["state"] == "running"
        tools = (self._trace_tools(sid, rec["stream"].exit_names())
                 if rec["kind"] == "search" and ran else [])
        with self.lock:
            rec = self.table[sid]
            rec["state"] = state
            rec["finished_at"] = time.time()
            rec["outcome"] = outcome
            self._keep_end(rec, tools)
            self.lock.notify_all()
        log(f"{rec['kind']} {sid} {state}: {outcome['reason']}")
        if rec["conversation"] is not None:
            self._collect_ask(sid)

    def _run(self, sid: str) -> None:
        if not self._wait_turn(sid):
            return
        with self.lock:
            rec = dict(self.table[sid])
        run = run_review if rec["kind"] == "review" else run_search
        try:
            if rec["account_kind"] == "login":
                login_job(sid, rec["model"], rec["effort"])
            state, outcome = run(rec, lambda: self._set_running(sid),
                                 lambda: self._stopped(sid))
        except ToolRefusal as e:
            state, outcome = "failed", {"reason": str(e)}
        except Exception as e:  # noqa: BLE001 — a job never takes the service down
            state, outcome = "failed", {"reason": f"the service failed to run the {rec['kind']} "
                                                  f"({type(e).__name__})"}
        finally:
            if rec["account_kind"] == "login":
                close_login_job(sid)
        self._finish(rec, state, outcome)

    def _set_running(self, sid: str) -> None:
        with self.lock:
            if sid in self.table:
                self.table[sid]["state"] = "running"
                self.lock.notify_all()


SEARCHES = Searches()


class ToolRefusal(Exception):
    """A tool error whose text the caller reads."""


def _as_text(value) -> str:
    """A value of a report as text: a string as it is, anything else as its
    JSON (the agent wrote it; any JSON value is possible)."""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (ValueError, TypeError, RecursionError):
        return ""


def _source_line(s) -> str:
    """One source of a report as one line: title · address · DOI · the
    located passage · its page or section (the keys the agent is told to use
    and their likely variants, as the host reads them; cli/rscore.py
    _SEARCH_SOURCE_FIELDS and _SEARCH_SOURCE_OPTIONAL), or the item as text
    when it is not an object."""
    if not isinstance(s, dict):
        return _as_text(s)
    parts = []
    for keys in (("title", "name"), ("url", "address", "link"), ("doi",), ("quote",),
                 ("where",)):
        key = next((k for k in keys if k in s), None)
        if key is not None and _as_text(s[key]).strip():
            parts.append(_as_text(s[key]).strip())
    return " · ".join(parts)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_count(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def _ask_shape_ok(a) -> bool:
    """One ask of the conversations file as the service writes it."""
    # `vpn` is absent from an ask saved before VPN searches existed.
    if not (isinstance(a, dict) and set(a) - {"vpn"} == {"id", "question", "searcher",
                                                         "submitted_at", "view", "report"}
            and isinstance(a.get("vpn", False), bool)
            and isinstance(a["id"], str) and ID_RE.match(a["id"])
            and isinstance(a["question"], str) and a["question"]
            and isinstance(a["searcher"], str) and _is_num(a["submitted_at"])):
        return False
    v, rep = a["view"], a["report"]
    if v is not None and not (
            isinstance(v, dict) and v.get("id") == a["id"] and v.get("state") in ENDED
            and isinstance(v.get("question"), str) and isinstance(v.get("searcher"), str)
            and isinstance(v.get("vpn", False), bool)
            and all(_is_count(v.get(k)) for k in ("tokens", "waited_s", "ran_s"))
            # The metrics are absent from a view saved before they existed.
            and (v.get("context") is None or _is_count(v["context"]))
            and _is_count(v.get("compactions", 0))
            and (v.get("cost_usd") is None or (_is_num(v["cost_usd"]) and v["cost_usd"] >= 0))
            and isinstance(v.get("reason"), str) and isinstance(v.get("truncated"), bool)
            and isinstance(v.get("work"), list)
            and all(isinstance(e, dict) and _is_num(e.get("ts"))
                    and e.get("kind") in ("tool", "text") for e in v["work"])):
        return False
    if rep is not None and not (isinstance(rep, dict) and set(rep) == {"summary", "sources",
                                                                       "tiers"}):
        return False
    return not (v is None and rep is not None)


def _conversations_shape(data) -> list | None:
    """The conversations of a parsed file, or None when it is not one the
    service writes (its version, keys, ids, counts and the fields every read
    uses)."""
    if not (isinstance(data, dict) and set(data) == {"version", "conversations"}
            and data["version"] == CONVERSATIONS_VERSION
            and not isinstance(data["version"], bool)
            and isinstance(data["conversations"], list)):
        return None
    seen: set = set()
    for c in data["conversations"]:
        if not (isinstance(c, dict) and set(c) == {"id", "created_at", "updated_at", "asks"}
                and isinstance(c["id"], str) and ID_RE.match(c["id"])
                and _is_num(c["created_at"]) and _is_num(c["updated_at"])
                and isinstance(c["asks"], list) and c["asks"]
                and all(_ask_shape_ok(a) for a in c["asks"])):
            return None
        ids = [c["id"]] + [a["id"] for a in c["asks"]]
        if seen & set(ids) or len(set(ids)) != len(ids):
            return None
        seen.update(ids)
    return data["conversations"]


def _write_own_file(name: str, data: bytes) -> str | None:
    """Write one of the service's own files on its conversations volume
    (CONVERSATIONS_DIR): a fresh temp file + rename in the folder, never
    opening an existing name. None, or why it could not be written."""
    tmp = os.path.join(CONVERSATIONS_DIR, f".{name}.{secrets.token_hex(4)}")
    try:
        os.makedirs(CONVERSATIONS_DIR, mode=0o700, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, os.path.join(CONVERSATIONS_DIR, name))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as e:
        return e.strerror or "write failed"
    return None


# What _read_own_file answers for a file that is not there (a file holding
# JSON null is a damaged one, not an absent one).
ABSENT = object()


def _read_own_file(name: str) -> tuple[object, str | None]:
    """(the parsed JSON of one of the service's own files, None), (ABSENT,
    None) when there is no file, or (None, why it is not one the service
    wrote).
    Opened without following a link and never blocking on a FIFO, read whole
    (the service writes it, with no size cap)."""
    try:
        dfd = os.open(CONVERSATIONS_DIR, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        return ABSENT, None
    except OSError as e:
        return None, f"its folder cannot be opened: {e.strerror or 'open failed'}"
    try:
        try:
            fd, st = _open_file(dfd, name)
        except FileNotFoundError:
            return ABSENT, None
        except OSError as e:
            if e.errno in (0, errno.ELOOP):
                return None, "the file is not a regular file"
            return None, f"the file cannot be read: {e.strerror or 'read failed'}"
        try:
            pieces = []
            while True:
                piece = os.read(fd, PIECE)
                if not piece:
                    break
                pieces.append(piece)
            raw = b"".join(pieces)
        finally:
            os.close(fd)
    except OSError as e:
        return None, f"the file cannot be read: {e.strerror or 'read failed'}"
    finally:
        os.close(dfd)
    try:
        return json.loads(raw), None
    except (ValueError, RecursionError):
        return None, "the file is not valid JSON"


def _read_conversations() -> tuple[list, str | None]:
    """(the kept conversations, None), or ([], why the file is not one the
    service wrote). No file is no conversations."""
    data, why = _read_own_file(CONVERSATIONS_NAME)
    if why is not None:
        return [], why.replace("its folder", "their folder")
    if data is ABSENT:
        return [], None
    convs = _conversations_shape(data)
    if convs is None:
        return [], "the file does not have the shape the service writes"
    return convs, None


# --- the Agent KB: the store ------------------------------------------------------------

def site_of(value) -> str | None:
    """The site of an address (or of a bare host name): its host, lower case,
    without a leading `www.`; None when that is not a host name
    (agent/tools.py site_of — MIRROR)."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    try:
        host = urllib.parse.urlsplit(v).hostname if "://" in v else v.lower()
    except ValueError:
        return None
    host = (host or "").rstrip(".")
    if host.startswith("www."):
        host = host[len("www."):]
    if not host or len(host) > SUGGESTION_SITE_MAX_CHARS \
            or not all(HOST_LABEL_RE.match(l) for l in host.split(".")):
        return None
    return host


def _url_site(value) -> str | None:
    """The site of an http(s) address only (a tool call's target, a source's
    address); None for anything else."""
    if not isinstance(value, str):
        return None
    try:
        if urllib.parse.urlsplit(value.strip()).scheme not in ("http", "https"):
            return None
    except ValueError:
        return None
    return site_of(value)


def kb_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _kb_text_problem(value, what: str, cap: int, required: bool) -> str | None:
    if not isinstance(value, str):
        return f"the {what} is text"
    if required and not value.strip():
        return f"the {what} is required"
    if len(value.strip()) > cap:
        return f"the {what} is longer than {cap} characters"
    return None


def kb_texts(body: dict, with_site: bool) -> dict:
    """A rule's text as the operator typed it (an edit, an approve's edit):
    every field checked (type, length; situation and action required, the
    note may be empty), each stripped. ToolRefusal otherwise."""
    out = {}
    if with_site:
        site = site_of(body.get("site"))
        if site is None:
            raise ToolRefusal("the site is a host name, such as example.org")
        out["site"] = site
    for key, what, cap, required in (("situation", "situation", SITUATION_MAX_CHARS, True),
                                     ("action", "what to do", ACTION_MAX_CHARS, True),
                                     ("note", "note", NOTE_MAX_CHARS, False)):
        problem = _kb_text_problem(body.get(key), what, cap, required)
        if problem:
            raise ToolRefusal(problem)
        out[key] = body[key].strip()
    return out


def _kb_rule_text_ok(item: dict) -> bool:
    return (site_of(item.get("site")) == item.get("site")
            and _kb_text_problem(item.get("situation"), "", SITUATION_MAX_CHARS, True) is None
            and _kb_text_problem(item.get("action"), "", ACTION_MAX_CHARS, True) is None
            and _kb_text_problem(item.get("note"), "", NOTE_MAX_CHARS, False) is None)


def _kb_from_ok(f) -> bool:
    return (isinstance(f, dict) and set(f) == {"question", "asker", "vpn"}
            and isinstance(f["question"], str) and isinstance(f["asker"], str)
            and isinstance(f["vpn"], bool))


def _kb_start_ok(st, kind: str) -> bool:
    if st is None:
        return True
    keys = {"tier", "at"} | ({"exit"} if kind == "vpn" else set())
    return (isinstance(st, dict) and set(st) == keys and st["tier"] in START_TIERS
            and isinstance(st["at"], str) and KB_TIME_RE.match(st["at"]) is not None
            and (kind != "vpn" or exit_name_ok(st["exit"])))


def _kb_shape_ok(data) -> bool:
    """The store as the service writes it: its version, keys, ids (unique
    across the inbox and the rules), times, sites and texts. A site's `hits`
    is absent from an entry written before hits were counted, and its
    `refused_429` from one written before those were (each reads as 0)."""
    if not (isinstance(data, dict) and set(data) == {"version", "inbox", "rules", "sites"}
            and data["version"] == KB_VERSION and not isinstance(data["version"], bool)
            and isinstance(data["inbox"], list) and isinstance(data["rules"], list)
            and isinstance(data["sites"], dict)):
        return False
    ids = []
    for item, stamp, extra in ([(i, "suggested_at", set()) for i in data["inbox"]]
                               + [(r, "approved_at", {"edited"}) for r in data["rules"]]):
        if not (isinstance(item, dict)
                and set(item) == {"id", "site", "situation", "action", "note", stamp,
                                  "from"} | extra
                and isinstance(item["id"], str) and ID_RE.match(item["id"])
                and isinstance(item[stamp], str) and KB_TIME_RE.match(item[stamp])
                and _kb_rule_text_ok(item) and _kb_from_ok(item["from"])
                and all(isinstance(item[k], bool) for k in extra)):
            return False
        ids.append(item["id"])
    if len(set(ids)) != len(ids):
        return False
    return all(site_of(site) == site and isinstance(e, dict)
               and set(e) - {"hits", "refused_429"} == {"normal", "vpn", "tried"}
               and isinstance(e["tried"], bool) and _is_count(e.get("hits", 0))
               and _is_count(e.get("refused_429", 0))
               and all(_kb_start_ok(e[k], k) for k in KB_KINDS)
               for site, e in data["sites"].items())


def _kb_empty() -> dict:
    return {"version": KB_VERSION, "inbox": [], "rules": [], "sites": {}}


class AgentKB:
    """The Agent KB, in memory (load at start), saved whole at every change.
    `error` is the damaged-file text while the file on disk cannot be read as
    the service wrote it: the file is then left as it is, the reads answer
    with the text, every change is refused with it, a search gets no
    knowledge file and what a search learned is not kept."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.data: dict = _kb_empty()
        self.error: str | None = None

    def load(self) -> None:
        data, why = _read_own_file(KB_NAME)
        if why is None and data is not ABSENT and not _kb_shape_ok(data):
            why = "the file does not have the shape the service writes"
        with self.lock:
            if why is not None:
                self.error = KB_DAMAGED.format(why=why)
                log(f"agent kb: {why}; kept as it is")
                return
            self.data = _kb_empty() if data is ABSENT else data
            log(f"agent kb: {len(self.data['inbox'])} suggestions, "
                f"{len(self.data['rules'])} rules, {len(self.data['sites'])} sites")

    def _save(self, data: dict) -> str | None:
        """Under the lock: write the store whole. None, or why not."""
        problem = _write_own_file(KB_NAME, json.dumps(data, ensure_ascii=False,
                                                      separators=(",", ":")).encode())
        return problem and f"the Agent KB could not be saved ({problem})"

    def _change(self, fn) -> dict:
        """Under the lock: `fn` changes a copy of the store (or raises
        ToolRefusal), which is saved and then kept. A refusal, a damaged
        file or a failed save leaves the store as it was."""
        with self.lock:
            if self.error:
                raise ToolRefusal(self.error)
            data = copy.deepcopy(self.data)
            fn(data)
            problem = self._save(data)
            if problem:
                raise ToolRefusal(problem)
            self.data = data
        return {"done": True}

    @staticmethod
    def _site_names(d: dict) -> set:
        return (set(d["sites"]) | {r["site"] for r in d["rules"]}
                | {i["site"] for i in d["inbox"]})

    @staticmethod
    def _starts(d: dict, site: str) -> dict:
        """A site's starts, whether it was tried, its hits (the searches
        that touched it) and how many searches it refused with HTTP 429 (each
        0 for a site known only from rules or the inbox, or an entry written
        before it was counted)."""
        e = d["sites"].get(site) or {"normal": None, "vpn": None, "tried": False}
        return {"normal": e["normal"], "vpn": e["vpn"], "tried": e["tried"],
                "hits": e.get("hits", 0), "refused_429": e.get("refused_429", 0)}

    def overview(self) -> dict:
        """search_kb: the inbox (newest first) and every site the store
        knows, with its counts (rules, pending, hits, refused_429) and starts."""
        with self.lock:
            if self.error:
                return {"inbox": [], "sites": [], "error": self.error}
            d = copy.deepcopy(self.data)
        sites = []
        for site in sorted(self._site_names(d)):
            sites.append({"site": site,
                          "rules": sum(1 for r in d["rules"] if r["site"] == site),
                          "pending": sum(1 for i in d["inbox"] if i["site"] == site),
                          **self._starts(d, site)})
        return {"inbox": d["inbox"], "sites": sites, "error": None}

    def site(self, name) -> dict:
        """search_kb_site: one site's approved rules, its pending count and
        its starts. ToolRefusal when the store knows nothing of it."""
        with self.lock:
            if self.error:
                raise ToolRefusal(self.error)
            d = copy.deepcopy(self.data)
        site = site_of(name)
        if site is None or site not in self._site_names(d):
            raise ToolRefusal(NO_SUCH_SITE)
        starts = self._starts(d, site)
        return {"site": site,
                "rules": [{k: r[k] for k in ("id", "situation", "action", "note",
                                             "approved_at", "edited", "from")}
                          for r in d["rules"] if r["site"] == site],
                "pending": sum(1 for i in d["inbox"] if i["site"] == site),
                "normal": starts["normal"], "vpn": starts["vpn"]}

    def approve(self, sid: str, edit: dict | None) -> dict:
        def fn(d):
            item = next((i for i in d["inbox"] if i["id"] == sid), None)
            if item is None:
                raise ToolRefusal(NO_SUCH_SUGGESTION)
            d["inbox"].remove(item)
            text = edit if edit is not None else {k: item[k] for k in ("site", "situation",
                                                                       "action", "note")}
            d["rules"].append({"id": item["id"], **text, "approved_at": kb_now(),
                               "edited": edit is not None, "from": item["from"]})
        out = self._change(fn)
        log(f"agent kb: suggestion {sid} approved" + (" with an edit" if edit else ""))
        return out

    def reject(self, sid: str) -> dict:
        def fn(d):
            kept = [i for i in d["inbox"] if i["id"] != sid]
            if len(kept) == len(d["inbox"]):
                raise ToolRefusal(NO_SUCH_SUGGESTION)
            d["inbox"] = kept
        out = self._change(fn)
        log(f"agent kb: suggestion {sid} rejected")
        return out

    def rule_edit(self, rid: str, text: dict) -> dict:
        def fn(d):
            rule = next((r for r in d["rules"] if r["id"] == rid), None)
            if rule is None:
                raise ToolRefusal(NO_SUCH_RULE)
            rule.update(text, edited=True)
        out = self._change(fn)
        log(f"agent kb: rule {rid} edited")
        return out

    def rule_remove(self, rid: str) -> dict:
        def fn(d):
            kept = [r for r in d["rules"] if r["id"] != rid]
            if len(kept) == len(d["rules"]):
                raise ToolRefusal(NO_SUCH_RULE)
            d["rules"] = kept
        out = self._change(fn)
        log(f"agent kb: rule {rid} removed")
        return out

    def forget(self, name, kind: str) -> dict:
        """Forget one of a site's starts: its next search of that kind starts
        on the plain tier again, and the next success sets it anew."""
        site = site_of(name)

        def fn(d):
            if site is None or site not in self._site_names(d):
                raise ToolRefusal(NO_SUCH_SITE)
            if site in d["sites"]:
                d["sites"][site][kind] = None
        out = self._change(fn)
        log(f"agent kb: the {kind} start of {site} forgotten")
        return out

    def clear(self) -> dict:
        """Clear the Agent KB: the file goes, by its name (a damaged one too:
        the one change that works while it is), and the store is empty and
        working."""
        with self.lock:
            try:
                os.unlink(os.path.join(CONVERSATIONS_DIR, KB_NAME))
            except FileNotFoundError:
                pass
            except OSError as e:
                raise ToolRefusal("the Agent KB could not be removed "
                                  f"({e.strerror or 'remove failed'})")
            self.data = _kb_empty()
            self.error = None
        log("agent kb: cleared")
        return {"done": True}

    def inbox_count(self) -> int | None:
        with self.lock:
            return None if self.error else len(self.data["inbox"])

    def knowledge(self, kind: str) -> bytes | None:
        """The knowledge file of a search of this kind: every approved rule
        (site, situation, what to do, note) and the starts of this kind, per
        site. None while the store is damaged."""
        with self.lock:
            if self.error:
                return None
            d = copy.deepcopy(self.data)
        sites: dict = {}
        for r in d["rules"]:
            sites.setdefault(r["site"], {"rules": [], "start": None})["rules"].append(
                {k: r[k] for k in ("situation", "action", "note")})
        for site, e in d["sites"].items():
            if e[kind] is not None:
                sites.setdefault(site, {"rules": [], "start": None})["start"] = e[kind]
        return json.dumps({"version": KB_VERSION, "kind": kind, "sites": sites},
                          ensure_ascii=False, separators=(",", ":")).encode()

    def learn(self, rec: dict, suggestions: list[dict], successes: dict, tried: set,
              touched: set, refused_429: set) -> None:
        """At a search's end: its suggestions into the inbox (newest first,
        each with the search's question, asker and whether it was a VPN
        search), its successes as the starts of its kind (clearing `tried`),
        the sites it tried without a source as tried (only those with no
        start of its kind), one hit on every site it touched, and one more
        search refused with HTTP 429 on every site in `refused_429`. A damaged
        store keeps nothing (logged); a failed save is logged, and the store
        keeps it for the next save."""
        if not (suggestions or successes or tried or touched or refused_429):
            return
        kind = "vpn" if rec["vpn"] else "normal"
        asker = (OPERATOR_ASKER if rec["project"] == OPERATOR_PROJECT
                 else f"{rec['project']} / {rec['consumer']}")
        frm = {"question": rec["question"][:KB_QUESTION_MAX_CHARS], "asker": asker,
               "vpn": bool(rec["vpn"])}
        with self.lock:
            if self.error:
                log(f"search {rec['id']}: what it learned is not kept: {self.error}")
                return
            d = copy.deepcopy(self.data)
            now = kb_now()
            for s in suggestions:
                d["inbox"].insert(0, {"id": secrets.token_hex(8), **s, "suggested_at": now,
                                      "from": dict(frm)})
            blank = {"normal": None, "vpn": None, "tried": False, "hits": 0, "refused_429": 0}
            for site in touched:
                e = d["sites"].setdefault(site, dict(blank))
                e["hits"] = e.get("hits", 0) + 1
            for site in refused_429:
                e = d["sites"].setdefault(site, dict(blank))
                e["refused_429"] = e.get("refused_429", 0) + 1
            for site, start in successes.items():
                e = d["sites"].setdefault(site, dict(blank))
                e[kind] = start
                e["tried"] = False
            for site in tried:
                if site in successes:
                    continue
                e = d["sites"].setdefault(site, dict(blank))
                if e[kind] is None:
                    e["tried"] = True
            self.data = d
            problem = self._save(d)
        if problem:
            log(f"search {rec['id']}: {problem}")
        log(f"search {rec['id']}: agent kb: {len(suggestions)} suggestions, "
            f"{len(successes)} starts, {len(tried - set(successes))} sites tried, "
            f"{len(touched)} sites hit, {len(refused_429)} refused with HTTP 429")


KB = AgentKB()


# --- the Agent KB: what a search leaves -------------------------------------------------

def _parse_suggestions(raw: bytes) -> tuple[list[dict], str | None]:
    """The suggestions of one search's file: every line a JSON object with
    exactly the four text fields, the site a host name, situation and what
    to do not empty; each text cut at its cap. ([], why) when any line is
    not that: the file is dropped whole."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return [], "it is not UTF-8 text"
    out = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            return [], "a line of it is not JSON"
        if not (isinstance(item, dict) and set(item) == {"site", "situation", "action", "note"}
                and all(isinstance(item[k], str) for k in item)):
            return [], "a line of it does not have the four text fields RS writes"
        site = site_of(item["site"])
        if site is None:
            return [], "a line of it names a site that is not a host name"
        if not (item["situation"].strip() and item["action"].strip()):
            return [], "a line of it has no situation or nothing to do"
        out.append({"site": site, "situation": item["situation"].strip()[:SITUATION_MAX_CHARS],
                    "action": item["action"].strip()[:ACTION_MAX_CHARS],
                    "note": item["note"].strip()[:NOTE_MAX_CHARS]})
    return out, None


def read_suggestions(root: str) -> tuple[list[dict], str | None]:
    """The rules a search suggested (its volume's out/SUGGESTIONS_NAME,
    written by its plain-tier server — the search can write anything there):
    a regular file, never through a link, never blocking on a FIFO, at most
    SUGGESTIONS_MAX_BYTES, then _parse_suggestions. ([], None) when there is
    none; ([], why) when the file is dropped."""
    try:
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return [], "the search's volume cannot be opened"
    try:
        try:
            dfd = _open_dir(rfd, OUT_DIR)
        except FileNotFoundError:
            return [], None
        try:
            try:
                fd, st = _open_file(dfd, SUGGESTIONS_NAME)
            except FileNotFoundError:
                return [], None
            try:
                if st.st_size > SUGGESTIONS_MAX_BYTES:
                    return [], f"it is larger than {SUGGESTIONS_MAX_BYTES} bytes"
                raw = os.read(fd, SUGGESTIONS_MAX_BYTES + 1)
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
    except OSError:
        return [], "it is not a regular file, or cannot be read"
    finally:
        os.close(rfd)
    if len(raw) > SUGGESTIONS_MAX_BYTES:
        return [], f"it is larger than {SUGGESTIONS_MAX_BYTES} bytes"
    return _parse_suggestions(raw)


def site_calls(trace_raw: bytes | None, stream_calls: list[dict], exits) -> list[tuple]:
    """Every site-touching call of a search, in time order, as (ts, tier,
    exit, target, outcome): the plain tier's page fetches from its trace (an
    `exit` kept only when it names one of the search's `exits`) and the
    browser tiers' calls with an address, from the agent's stream
    (AgentStream.site_calls, which names its exit itself). A fetch that was
    not sent touched no site."""
    calls = []
    for line in (trace_raw or b"").decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not (isinstance(ev, dict) and ev.get("tool") == "fetch_page"
                and _is_num(ev.get("ts")) and isinstance(ev.get("target"), str)
                and ev.get("outcome") != NOT_SENT):
            continue
        calls.append((ev["ts"], PLAIN_TIER, _trace_exit(ev, exits).get("exit"),
                      ev["target"], str(ev.get("outcome", ""))))
    for c in stream_calls:
        if c.get("tier") in TIER_NAMES and _url_site(c.get("target")):
            calls.append((c["ts"], c["tier"], c.get("exit"), c["target"], c["outcome"]))
    calls.sort(key=lambda c: c[0])
    return calls


# The trace's outcome of a call to a keyed provider that was not sent
# (agent/tools.py NOT_SENT — MIRROR).
NOT_SENT = "not_sent"
# The HTTP status of "too many requests": a site's refusal that a provider API
# key lifts when the site is one of cli/search.py PROVIDERS' hosts.
TOO_MANY_REQUESTS = 429
# RS's own plain-tier tools that call one site's API (agent/tools.py): a call's
# status counts under that API's site, as the trace names the tool and its
# query, not the host. By tool-name prefix, so every OpenAlex tool counts.
API_TOOL_SITES = (("openalex_", "api.openalex.org"),)


def refused_429_sites(trace_raw: bytes | None) -> set:
    """The sites that refused this search at least once with HTTP 429, from
    its trace: a page fetch's site, and API_TOOL_SITES' site for RS's own API
    tools. The trace is the agent's volume: every line is checked."""
    sites: set = set()
    for line in (trace_raw or b"").decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not (isinstance(ev, dict) and isinstance(ev.get("tool"), str)
                and not isinstance(ev.get("status"), bool)
                and ev.get("status") == TOO_MANY_REQUESTS):
            continue
        site = (_url_site(ev.get("target")) if ev["tool"] == "fetch_page"
                else next((s for prefix, s in API_TOOL_SITES
                           if ev["tool"].startswith(prefix)), None))
        if site:
            sites.add(site)
    return sites


def _address_key(url: str) -> str:
    """An address as calls and sources are matched on: as written, cut where
    the trace cuts a target, without a trailing slash."""
    return url.strip()[:TRACE_TARGET_MAX_CHARS].rstrip("/")


def learned(sources, calls: list[tuple], vpn: bool) -> tuple[dict, set, set]:
    """What a search showed about the sites it touched: ({site: its start},
    the sites it tried with no source from them, every site it touched). A
    source's start is the
    tier (in a VPN search, the tier and the exit) of the last call on the
    source's own address that succeeded (a block page or a failed call never
    counts, so the searcher cannot claim a success it did not have); with
    several sources on one site, the latest such call. Sites are host names
    (anything else is skipped)."""
    touched = {s for s in (_url_site(c[3]) for c in calls) if s}
    from_sources: set = set()
    best: dict = {}
    for src in sources if isinstance(sources, list) else []:
        if not isinstance(src, dict):
            continue
        url = next((src[k] for k in ("url", "address", "link") if isinstance(src.get(k), str)),
                   None)
        site = _url_site(url)
        if site is None:
            continue
        from_sources.add(site)
        key = _address_key(url)
        for ts, tier, ex, target, outcome in calls:
            if outcome != "ok" or _address_key(target) != key or (vpn and ex is None):
                continue
            if site not in best or ts >= best[site][0]:
                best[site] = (ts, tier, ex)
    now = kb_now()
    starts = {site: ({"tier": tier, "exit": ex, "at": now} if vpn else {"tier": tier, "at": now})
              for site, (_ts, tier, ex) in best.items()}
    return starts, touched - from_sources, touched


def sidecar_name(sid: str, tier: str, lane: int | None = None) -> str:
    """A search's sidecar of one tier (in a VPN search, of one tier and the
    exit's position in the search)."""
    return f"{SEARCH_PREFIX}{sid}-{tier}" + (f"-{lane}" if lane is not None else "")


def searxng_net_name(sid: str) -> str:
    return f"{SEARCH_PREFIX}{sid}{SEARXNG_NET_SUFFIX}"


def out_net_name(sid: str) -> str:
    return f"{SEARCH_PREFIX}{sid}{OUT_NET_SUFFIX}"


def exit_net_name(sid: str, lane: int) -> str:
    return f"{SEARCH_PREFIX}{sid}{EXIT_NET_INFIX}{lane}"


def route_helper_name(sid: str) -> str:
    return f"{SEARCH_PREFIX}{sid}{ROUTE_SUFFIX}"


# The containers of the service's own that a search's networks may hold
# besides the search's (and every exit's gateway, is_gateway): they are
# disconnected before a network is removed.
_NETWORK_PEERS = (SEARXNG_CONTAINER, SEARXNG_VPN_CONTAINER)


# `network inspect`'s format for the names of the containers on a network.
NETWORK_MEMBERS = "{{range .Containers}}{{.Name}} {{end}}"


def network_members(net: str) -> list[str] | None:
    r = docker("network", "inspect", "-f", NETWORK_MEMBERS, net)
    return r.stdout.decode("utf-8", "replace").split() if r.returncode == 0 else None


# Docker's words for a container, a network or a volume that does not exist.
# Any other failure says nothing about whether the thing is there.
_NOT_THERE_RE = re.compile(r"no such (?:container|volume)|network \S+ not found", re.IGNORECASE)


def _not_there(r: subprocess.CompletedProcess) -> bool:
    return _NOT_THERE_RE.search((r.stderr or b"").decode("utf-8", "replace")) is not None


def _search_exit_things(sid: str) -> tuple[list[str], list[str], list[str]]:
    """A VPN search's per-exit containers and networks there are (found by
    its ID_LABEL and LANE_LABEL), each only when it is named as that
    position's: (containers, networks, why either could not be looked up)."""
    found: tuple[list[str], list[str], list[str]] = ([], [], [])
    for kind, fmt, out in (("ps", "{{.Names}}", found[0]), ("network", "{{.Name}}", found[1])):
        args = (["ps", "-a"] if kind == "ps" else ["network", "ls"]) + [
            "--filter", f"label={ID_LABEL}={sid}", "--filter", f"label={LANE_LABEL}",
            "--format", fmt + " {{.Label \"" + LANE_LABEL + "\"}}"]
        r = docker(*args)
        if r.returncode != 0:
            found[2].append(f"any {'container' if kind == 'ps' else 'network'} of its exits: "
                            f"{first_line(r)}")
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            n, _, lane = line.strip().partition(" ")
            if not LANE_RE.match(lane):
                continue
            names = ({sidecar_name(sid, t, int(lane)) for t in (*TIER_NAMES, PLAIN_TIER)}
                     if kind == "ps" else {exit_net_name(sid, int(lane))})
            if n in names:
                out.append(n)
    return found


def remove_search(sid: str) -> list[str]:
    """Remove one search's containers (its agent, its sidecars — a VPN
    search's per exit — and an older version's route helper), networks (its own,
    the one it shares with a SearXNG, a VPN search's network of each exit and
    its agent's own way out; the service's SearXNGs and the exits' gateways
    are disconnected first) and volume, each by its name. Idempotent; returns
    what could not be removed, which is everything Docker did not say is
    gone."""
    name = SEARCH_PREFIX + sid
    exit_containers, exit_nets, problems = _search_exit_things(sid)
    for cname in (name, *(sidecar_name(sid, t) for t in (*TIER_NAMES, PLAIN_TIER)),
                  *exit_containers, route_helper_name(sid)):
        r = docker("container", "inspect", "-f", "{{.Id}}", cname)
        if r.returncode == 0:
            r = docker("rm", "-f", cname)
        if r.returncode != 0 and not _not_there(r):
            problems.append(f"container {cname}: {first_line(r)}")
    for net in (name, searxng_net_name(sid), out_net_name(sid), *exit_nets):
        r = docker("network", "inspect", "-f", NETWORK_MEMBERS, net)
        if r.returncode == 0:
            for peer in r.stdout.decode("utf-8", "replace").split():
                if peer in _NETWORK_PEERS or is_gateway(peer):
                    docker("network", "disconnect", "-f", net, peer)
            r = docker("network", "rm", net)
        if r.returncode != 0 and not _not_there(r):
            problems.append(f"network {net}: {first_line(r)}")
    r = docker("volume", "inspect", name)
    if r.returncode == 0:
        r = docker("volume", "rm", name)
    if r.returncode != 0 and not _not_there(r):
        problems.append(f"volume {name}: {first_line(r)}")
    return problems


# What follows a search's id in the name of one of its things: a sidecar
# (-<tier>, a VPN search's -<tier>-<n>), the SearXNG network (-sx), a VPN
# search's agent's network (-out) or network of one exit (-x-<n>), or an
# older version's route helper.
_THING_TAIL_RE = re.compile(r"^(?:-(?:browser|stealth|plain)(?:-[1-9][0-9]*)?|-sx|-out|-route"
                            r"|-x-[1-9][0-9]*)?$")


def remove_leftovers() -> None:
    """At start: everything an earlier run left (found by ID_LABEL), each
    removed by its name; a labelled thing whose name is not one of ours is
    reported, never removed."""
    found: set = set()
    for kind, fmt in (("ps", "{{.Names}}"), ("network", "{{.Name}}"), ("volume", "{{.Name}}")):
        args = (["ps", "-a"] if kind == "ps" else [kind, "ls"]) + [
            "--filter", f"label={ID_LABEL}", "--format", fmt]
        r = docker(*args)
        for n in r.stdout.decode("utf-8", "replace").split():
            rest = n[len(SEARCH_PREFIX):] if n.startswith(SEARCH_PREFIX) else ""
            sid, tail = rest[:16], rest[16:]
            if ID_RE.match(sid) and _THING_TAIL_RE.match(tail):
                found.add(sid)
            else:
                log(f"leftover {n} carries the search label but is not named as one "
                    "of the service's searches; left alone")
    for sid in sorted(found):
        problems = remove_search(sid)
        log(f"removed leftover search {sid}" + (f" ({'; '.join(problems)})" if problems else ""))


# The HTTP statuses with which Anthropic refuses a sign-in, as Claude Code
# reports them: a token that is wrong or expired (401), one that was revoked or
# whose organization does not allow it (403).
_SIGN_IN_REFUSED = (401, 403)
# Claude Code's own words for it in its result, when it sent no request.
_SIGN_IN_MARKERS = ("invalid api key", "oauth", "401", "authentication", "not logged in",
                    "please run /login", "unauthorized", "invalid bearer", "credential")
# A provider's refusal of the API key pi sent it, in pi's words for it (the
# HTTP status and the provider's own text; Google answers 400).
_PI_KEY_REFUSED_RE = re.compile(r"\b401\b|unauthorized|api key not valid|"
                                r"(?:invalid|incorrect) (?:x-)?api[ -]key", re.IGNORECASE)

# A provider's limit in pi's words for it (the HTTP status, then the provider's
# own text): too many requests (429), no credit left (402), or OpenRouter's
# used-up limit of one key (a 403). The text is mostly JSON with a `message`.
_PI_LIMIT_RE = re.compile(r"\A\s*(?:429|402)\b|key limit exceeded", re.IGNORECASE)
_PI_STATUS_RE = re.compile(r"\A\s*\d{3}:\s*")
# When it ends: OpenRouter's header, quoted in its text (epoch milliseconds,
# 13 digits), or OpenAI's words (`20s`, `1m2.5s`, `6h0m0s`, `350ms`; no real
# wait has a number of more than nine digits).
_PI_RESET_RE = re.compile(r'"X-RateLimit-Reset"\s*:\s*"?(\d{13})\b', re.IGNORECASE)
_PI_RETRY_RE = re.compile(r"try again in ((?:\d{1,9}(?:\.\d{1,9})?(?:ms|h|m|s))+)", re.IGNORECASE)
_DURATION_RE = re.compile(r"([\d.]+)(ms|h|m|s)", re.IGNORECASE)
_UNIT_S = {"ms": 0.001, "s": 1, "m": 60, "h": 3600}


def pi_limit(text: str) -> dict | None:
    """The limit an error of pi's names: {"text", "until"} (the provider's own
    message where there is one; epoch seconds, None when it names no time), or
    None when it is another error."""
    if not _PI_LIMIT_RE.search(text):
        return None
    until = None
    reset, retry = _PI_RESET_RE.search(text), _PI_RETRY_RE.search(text)
    if reset:
        until = math.ceil(int(reset.group(1)) / 1000)
    elif retry:
        until = math.ceil(time.time() + sum(float(n) * _UNIT_S[unit.lower()]
                                            for n, unit in _DURATION_RE.findall(retry.group(1))))
    try:
        said = json.loads(_PI_STATUS_RE.sub("", text))
    except (ValueError, RecursionError):
        said = None
    message = said.get("message") if isinstance(said, dict) else None
    if isinstance(message, str) and message.strip():
        text = message
    return {"text": text[:AGENT_TEXT_MAX_CHARS], "until": until}


def _pi_agent_end(name: str, stream: AgentStream, key: str, whole: bool = False) -> dict:
    """_agent_end for a run on pi: the end of its last assistant message,
    as its stream was read (pi's lines after that message repeat the whole run,
    so the tail of the output may not reach back to it). Without one, pi never
    got an answer and its reason is on stderr. A provider's or pi's error
    could quote the key it was sent, so the key is cut out of both. `limit`
    (pi_limit) is there when that error is a limit."""
    r = docker("logs", "--tail", str(AGENT_LOG_TAIL_LINES), name)
    lines = [l.strip().replace(key, "[the key]")[:AGENT_TEXT_MAX_CHARS]
             for l in r.stderr.decode("utf-8", "replace").splitlines() if l.strip()]
    out = stream.pi_end()
    if out is None:
        # pi's reason comes before its advice, and after any warning.
        out = {"is_error": True, "no_answer": True,
               "text": next((l for l in lines if not l.startswith("Warning:")), "")}
    text = out["text"].replace(key, "[the key]")
    limit = pi_limit(text) if out["is_error"] and not out.get("no_answer") else None
    if limit:
        out["limit"] = limit
    out["text"] = text if whole and not out["is_error"] else text[:AGENT_TEXT_MAX_CHARS]
    if lines:
        out["last_lines"] = lines[-5:]
    return out


def _agent_end(name: str, whole: bool = False) -> dict:
    """Claude Code's own account of how it ended: its final `result` event and
    the last error lines (bounded tail of its output). `api_error_status` is
    the HTTP status that ended it, None when it had none. `limit` ({"text",
    "until"}) is there when the account's limit ended it: a 429, and before it
    a rejected `rate_limit_event` that says which limit (`rateLimitType`). A
    429 without that is Anthropic limiting requests, not the account. With
    `whole` the text of a run that ended well is its answer, uncut."""
    r = docker("logs", "--tail", str(AGENT_LOG_TAIL_LINES), name)
    text = (r.stdout + b"\n" + r.stderr).decode("utf-8", "replace")
    result, rejected, other = None, None, []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            other.append(line)
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            result = ev
        info = ev.get("rate_limit_info") if isinstance(ev, dict) else None
        if isinstance(info, dict) and info.get("status") == "rejected" \
                and info.get("rateLimitType"):
            rejected = info
    out: dict = {}
    if result is not None:
        out["is_error"] = bool(result.get("is_error"))
        out["text"] = (str(result.get("result") or "") if whole and not out["is_error"] else
                       str(result.get("result") or result.get("subtype") or "")
                       [:AGENT_TEXT_MAX_CHARS])
        for k in ("num_turns", "total_cost_usd", "duration_ms"):
            if isinstance(result.get(k), (int, float)) and not isinstance(result.get(k), bool):
                out[k] = result[k]
        out["api_error_status"] = result.get("api_error_status")
        if out["is_error"] and out["api_error_status"] == 429 and rejected:
            until = rejected.get("resetsAt")
            out["limit"] = {"text": out["text"], "until": until if _is_count(until) else None}
    if other:
        out["last_lines"] = [l[:AGENT_TEXT_MAX_CHARS] for l in other[-5:]]
    return out


def _trace_exit(ev: dict, exits) -> dict:
    """{"exit": …} when a trace line names one of the search's exits (a VPN
    search's plain-tier sidecar writes its exit), else {}."""
    e = ev.get("exit")
    return {"exit": e} if isinstance(e, str) and e in exits else {}


def _trace_summary(raw: bytes | None, exits=()) -> dict:
    """What was tried, from the plain tier's trace (one line per tool call,
    written by RS's code, not by the model): per tier and tool the calls and
    their outcomes, the failures with their tiers and targets, and every
    engine SearXNG reported unresponsive with its reasons. The browser tiers'
    calls are added from the agent's stream (AgentStream.tried_into)."""
    tiers: dict = {}
    failures: list = []
    unresponsive: dict = {}
    for line in (raw or b"").decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(ev, dict):
            continue
        tier = str(ev.get("tier", "?"))[:TRACE_NAME_MAX_CHARS]
        tool = str(ev.get("tool", "?"))[:TRACE_NAME_MAX_CHARS]
        outcome = str(ev.get("outcome", "?"))[:TRACE_NAME_MAX_CHARS]
        t = tiers.setdefault(tier, {}).setdefault(tool, {})
        t[outcome] = t.get(outcome, 0) + 1
        if outcome not in ("ok", "empty"):
            failures.append({"tier": tier, **_trace_exit(ev, exits), "tool": tool,
                             "target": str(ev.get("target", ""))[:TRACE_TARGET_MAX_CHARS],
                             "outcome": outcome,
                             "detail": str(ev.get("detail", ""))[:TRACE_TARGET_MAX_CHARS]})
        for item in ev.get("unresponsive") or []:
            if isinstance(item, dict):
                eng = str(item.get("engine", "?"))[:60]
                why = str(item.get("reason", "?"))[:120]
                reasons = unresponsive.setdefault(eng, [])
                if why not in reasons:
                    reasons.append(why)
    return {"tiers": tiers, "failures": failures, "searxng_unresponsive": unresponsive}


def _trace_work(raw: bytes | None, exits=()) -> list[dict]:
    """The tool calls of a trace as the operator's view lists them: each with
    its time and every field a string, capped as _trace_summary caps them,
    and the exit when the line names one of `exits` (a VPN search's). A
    line without a usable time is not listed (RS's tool server always writes
    one; the agent can write the file, so its contents are untrusted)."""
    out = []
    for line in (raw or b"").decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(ev, dict):
            continue
        ts = ev.get("ts")
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts):
            continue
        out.append({"ts": ts, "kind": "tool",
                    "tool": str(ev.get("tool", "?"))[:TRACE_NAME_MAX_CHARS],
                    "tier": str(ev.get("tier", "?"))[:TRACE_NAME_MAX_CHARS],
                    **_trace_exit(ev, exits),
                    "target": str(ev.get("target", ""))[:TRACE_TARGET_MAX_CHARS],
                    "outcome": str(ev.get("outcome", "?"))[:TRACE_NAME_MAX_CHARS],
                    "detail": str(ev.get("detail", ""))[:TRACE_TARGET_MAX_CHARS]})
    return out


def prepare_volume(name: str, folders: tuple, files: dict[str, bytes]) -> str | None:
    """Fill a job's fresh volume before any container mounts it. `folders`
    (a search's FILES_DIR and OUT_DIR) are owned by the agent's user: a
    sidecar mounts the files folder alone, so it has to exist, and docker
    copies nothing into a volume that is not empty (its root stays the
    service's). `files` (a search's knowledge file, a review's prompt and
    diff) go into the volume's root, owned by the service and readable by all:
    in a folder only the service can write, the agent reads them and cannot
    change, replace or remove them (and the service never reads them back).
    Nothing but the service has touched the volume yet. None, or why it could
    not be done."""
    root = volume_root(name)
    if root is None:
        return "its folder could not be found"
    try:
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        return e.strerror or "open failed"
    try:
        for folder in folders:
            os.mkdir(folder, 0o755, dir_fd=rfd)
            os.chown(folder, AGENT_UID, AGENT_UID, dir_fd=rfd, follow_symlinks=False)
        for file_name, data in files.items():
            fd = os.open(file_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o644, dir_fd=rfd)
            with os.fdopen(fd, "wb") as f:
                os.fchmod(f.fileno(), 0o644)
                f.write(data)
    except OSError as e:
        return e.strerror or "mkdir failed"
    finally:
        os.close(rfd)
    return None


def _sidecar_answers(address: str) -> bool:
    """Whether a sidecar's tool server answers an MCP initialize (a request
    from the service to the sidecar: its answer comes back on the
    connection the service opened; the service's guard still drops every
    connection the other way). The answer is read bounded and not used."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL_VERSIONS[0], "capabilities": {},
        "clientInfo": {"name": "rs-search", "version": "1"}}}).encode()
    req = urllib.request.Request(f"http://{address}:{SIDECAR_PORT}{SIDECAR_PATH}", data=body,
                                 method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=SIDECAR_PROBE_S) as resp:
            resp.read(SIDECAR_PROBE_MAX_BYTES)
            session = resp.headers.get("Mcp-Session-Id")
            ok = resp.status == 200
    except (OSError, ValueError):
        return False
    if ok and session and re.fullmatch(r"[\x21-\x7e]{1,200}", session):
        # End the probe's session (best effort: a session holds no browser
        # until a tool is called).
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"http://{address}:{SIDECAR_PORT}{SIDECAR_PATH}", method="DELETE",
                headers={"Mcp-Session-Id": session}), timeout=SIDECAR_PROBE_S).close()
        except (OSError, ValueError):
            pass
    return ok


def start_sidecars(rec: dict, labels: list[str], lanes: list[dict],
                   keys_env: list[str]) -> tuple[dict, dict]:
    """Start the sidecars of one search, hardened as the agent (no
    capability, no privilege gain, its own user; the browsers run without
    their own sandbox, so the container is the boundary), the volume's files
    folder as a browser's output folder; then wait (all together, up to
    SIDECAR_READY_S) until each one's tool server answers. Returns ({server
    name: the agent's URL of its tool server}, {server name: why it is
    unavailable}); a sidecar that does not come up is removed and its server
    left out.

    `lanes`: where the sidecars go. A normal search has one lane ({"exit":
    None, "n": None, "net": the search's network}): a sidecar per browser
    tier the searcher has on. A VPN search has one lane per exit whose tunnel
    is up ({"exit": its name, "n": its position in the search, which names
    the lane's sidecars and servers, "net": the search's network of that
    exit, "gateway":
    the exit's gateway's address on it, "dns": the exit's resolvers, "env":
    the plain tier's settings, "web": whether its plain sidecar joins the
    search's SearXNG network, "keys": whether its plain sidecar gets the
    provider API keys}): each lane also has the plain tier as a sidecar
    (agent/tools.py over HTTP, the whole search volume at /search; on the one
    lane with "keys" the provider API keys through `keys_env`, run_search's
    `--env-file`), every
    sidecar of the lane is created on the lane's `--internal` network,
    resolves names through the exit's tunnel, and gets its default route
    through the exit's gateway (route_through_gateway) before anything uses it
    (a plain sidecar's SearXNG network takes no new connection in)."""
    up: dict = {}
    unavailable: dict = {}
    waiting: dict = {}          # server: (container, network)
    sid = rec["id"]
    for lane in lanes:
        ex, n = lane["exit"], lane["n"]
        tiers = [t for t in TIER_NAMES if rec["tiers"].get(t)]
        if ex is not None:
            tiers.insert(0, PLAIN_TIER)
        for tier in tiers:
            server = server_name(tier, n)
            cname = sidecar_name(sid, tier, n)
            image = AGENT_IMAGE if tier == PLAIN_TIER else SIDECAR_IMAGES[tier]
            if not image_present(image):
                unavailable[server] = (f"the {tier} sidecar's image is not staged on the "
                                       "runner; the operator restarts it (Restart under "
                                       "Services → Runner)")
                continue
            if tier == "stealth" and stealth_browser() != stealth_browser_pin():
                unavailable[server] = ("the stealth browser is not downloaded; the operator "
                                       "updates or restarts the runner (Update or Restart "
                                       "under Services → Runner)")
                continue
            common = ["--name", cname, *labels, "--label", f"{TIER_LABEL}={tier}",
                      *(["--label", f"{LANE_LABEL}={n}", "--label", f"{EXIT_LABEL}={ex}"]
                        if ex is not None else []),
                      "--network", lane["net"], "--restart", "no",
                      "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                      "--user", RUN_AS]
            if tier == PLAIN_TIER:
                mount = ["-v", f"{SEARCH_PREFIX}{sid}:{AGENT_VOLUME_MOUNT}",
                         *(a for k, v in lane["env"].items() for a in ("-e", f"{k}={v}")),
                         *(keys_env if lane["keys"] else []),
                         "--entrypoint", PLAIN_SIDECAR_CMD[0], image, *PLAIN_SIDECAR_CMD[1:]]
            else:
                mount = ["--mount", f"type=volume,src={SEARCH_PREFIX}{sid},"
                                    f"dst={SIDECAR_OUTPUT},volume-subpath={FILES_DIR}",
                         *(STEALTH_MOUNTS if tier == "stealth" else []), image]
            if ex is None:
                r = docker("run", "-d", *common, *mount)
            else:
                dns = [a for d in lane["dns"] for a in ("--dns", d)]
                web = tier == PLAIN_TIER and lane["web"]
                r = docker("create", *common, *dns, *mount)
                if r.returncode == 0 and web:
                    r = docker("network", "connect", searxng_net_name(sid), cname)
                if r.returncode == 0:
                    r = docker("start", cname)
                if r.returncode == 0:
                    closed = container_ip(cname, searxng_net_name(sid)) if web else None
                    problem = ("it has no address on the search's SearXNG network"
                               if web and closed is None else
                               route_through_gateway(cname, lane["gateway"], closed))
                    if problem:
                        unavailable[server] = (f"the {tier} sidecar could not be routed "
                                               f"through the exit {ex} ({problem})")
                        docker("rm", "-f", cname)
                        continue
            if r.returncode != 0:
                unavailable[server] = (f"the {tier} sidecar could not be started "
                                       f"({first_line(r)})")
                docker("rm", "-f", cname)
                continue
            waiting[server] = (cname, lane["net"])
    deadline = time.monotonic() + SIDECAR_READY_S
    addresses: dict = {}
    while waiting:
        for server, (cname, net) in list(waiting.items()):
            if container_state(cname)[0] != "running":
                unavailable[server] = f"the {server} sidecar stopped as it started"
                del waiting[server]
                continue
            if server not in addresses:
                ip = container_ip(cname, net)
                if ip:
                    addresses[server] = ip
            if server in addresses and _sidecar_answers(addresses[server]):
                up[server] = f"http://{cname}:{SIDECAR_PORT}{SIDECAR_PATH}"
                del waiting[server]
        if not waiting:
            break
        if time.monotonic() >= deadline:
            for server in waiting:
                unavailable[server] = (f"the {server} sidecar's tool server did not answer "
                                       f"within {SIDECAR_READY_S} seconds")
            break
        time.sleep(SIDECAR_POLL_S)
    for lane in lanes:
        for tier in (*TIER_NAMES, PLAIN_TIER):
            if server_name(tier, lane["n"]) in unavailable:
                cname = sidecar_name(sid, tier, lane["n"])
                if container_state(cname)[0] != "absent":
                    docker("rm", "-f", cname)
    for why in unavailable.values():
        log(f"search {sid}: {why}")
    return up, unavailable


def agent_tools(up: dict, vpn: bool) -> str:
    """The agent's tool list for this search (Claude Code's --mcp-config
    JSON; agent/run.sh writes pi's from it): each tool server that is up
    (`up`: {server name: its URL}), over HTTP at the sidecar's name on the
    search's network (of that exit, in a VPN search), and a normal search's
    plain tier over stdio in the agent's own container."""
    servers: dict = {} if vpn else {PLAIN_TIER: PLAIN_SERVER}
    for server, url in up.items():
        servers[server] = {"type": "http", "url": url}
    return json.dumps({"mcpServers": servers}, separators=(",", ":"))


def agent_settings(up: dict, lanes: list) -> str:
    """Claude Code's per-search settings (its --settings JSON, inline; pi's
    launch refuses the same tools by name on every server, agent/run.sh):
    a deny rule for each of BROWSER_DENIED_TOOLS on each browser tier's server
    in its tool list (`up`, as agent_tools takes it), whatever the server is
    named (`browser`, or `browser_<n>` in a VPN search). A deny rule binds in
    every permission mode, bypassPermissions included. It rides the agent's
    environment, not a file: the agent's volume is its own to rewrite, and a
    settings file is re-read when it changes."""
    servers = [server_name(tier, lane["n"]) for lane in lanes for tier in TIER_NAMES]
    deny = [f"mcp__{server}__{tool}" for server in servers if server in up
            for tool in BROWSER_DENIED_TOOLS]
    return json.dumps({"permissions": {"deny": deny}}, separators=(",", ":"))


def exit_text(name: str) -> str:
    """An exit's name as the searcher's instructions write it: a JSON string
    (its quotes and backslashes escaped), its backticks written as \\u0060, so
    no name can close or open a code span or a quote there (it holds no line
    break, exit_name_ok); the agent gives it back exactly as JSON reads it."""
    return json.dumps(name, ensure_ascii=False).replace("`", "\\u0060")


def exits_instructions(ran: list[dict], left_out: list[tuple[str, str]], tries: int,
                       start: int, web: bool, keyed: bool) -> str:
    """The part of a VPN search agent's instructions about its exits (the
    agent's run.sh appends it to RS's instructions, whose tool names it has
    renamed for the first exit): the exits it has, in order, each with its
    tool servers (named by its position in this search); the ones left out and
    why; and how to use them: every site starts on the exit this search starts
    with, a page refused by the search's address or by a rate limit is tried
    next through the next exit, at most `tries` times per exit on one site (by
    the page's host name), and every source names its exit (by its name, each
    written by exit_text). `ran`: [{"exit", "n", "servers"}] in order;
    `start`: which of them this search starts with (searches take turns, so
    that one exit does not meet every site first); `web`: the first exit's
    plain server has the web search; `keyed`: the operator stored a provider
    API key (keys_note, which follows, says how those providers are asked)."""
    first, first_n = exit_text(ran[0]["exit"]), ran[0]["n"]
    plain1 = server_name(PLAIN_TIER, first_n)
    order = ran[start:] + ran[:start]
    begin, begin_plain = exit_text(order[0]["exit"]), server_name(PLAIN_TIER, order[0]["n"])
    browsers = [t for t in TIER_NAMES
                if any(server_name(t, r["n"]) in r["servers"] for r in ran)]
    shown = {"browser": "the browser", "stealth": "the stealth browser"}
    lines = ["## The exits", "",
             "This search reaches every site through a VPN, from one of its exits, never "
             "from the address of the computer it runs on. Each exit has its own tool "
             "servers with the same tools; a tool is called by the exit's server's name, "
             "`mcp__<server>__` and the tool's own name. Each exit's name is written as a "
             "JSON string. The tools named above are the "
             f"first exit's ({first}). The exits, in their order:", ""]
    for i, r in enumerate(ran, 1):
        names = ", ".join(f"`{s}`" for s in r["servers"])
        plain = server_name(PLAIN_TIER, r["n"])
        lines.append(f"{i}. {exit_text(r['exit'])}" + (" (the first exit)" if i == 1 else "")
                     + f": its servers {names} (as in `mcp__{plain}__fetch_page`).")
    if left_out:
        lines += ["", "Left out of this search: "
                  + "; ".join(f"{exit_text(n)} ({why})" for n, why in left_out) + "."]
    lines += ["", "How to use them:", "",
              f"- Start every site on the exit {begin} (`mcp__{begin_plain}__fetch_page`), unless "
              "what RS adds at the site's "
              "first page names a start through another exit of this search: then open it on "
              "that exit's server of the start's tier (a start through an exit this search does "
              "not have is not used). A scholarly database is a site too: start it on the same "
              f"exit (as in `mcp__{begin_plain}__crossref_search`)."
              + (" The providers under Provider API keys, below, are the exception: they are "
                 "asked only as said there." if keyed else "")]
    if len(ran) > 1:
        lines.append("- The next exit is the next one in this order: "
                     + ", ".join(exit_text(r["exit"]) for r in order)
                     + "; after the last comes the first again. Open the other pages of a site "
                       "through the exit that last got through there.")
    lines += [f"- `site_notes` and `suggest_rule` are on the first exit's server only "
              f"(`mcp__{plain1}__site_notes`, `mcp__{plain1}__suggest_rule`); they answer for "
              "every exit.",
              "- Tell an address block and a rate limit from a bot check before you move. A "
              "page refused because of where the request comes from (the signs under Your "
              "report: a page or an error that names your address or your network, \"not "
              "available in your region\", a block that names the address) is an address block; "
              "HTTP 429, or a page that says too many requests, is a rate limit. In both "
              "cases another tier on the same exit leaves from the same address, so only "
              "another exit can help: "
              + ("call the same tool for the same page through the next exit, on that exit's "
                 "server." if len(ran) > 1 else "this search has no other exit."),
              "- A page that checks whether you are a person (a captcha, a \"Verifying…\" or "
              "\"checking your browser\" page, a page that stays empty without a browser) "
              "is a bot check: "
              + ("climb the tiers you have on the current exit first ("
                 + ", then ".join(shown[t] for t in browsers) + ")."
                 if browsers else "this search has no browser to open it with.")
              + ("" if len(ran) == 1 else
                 " When every tier there was refused, go on to the next exit, and open the "
                 "page there at once with the strongest browser that exit has"
                 + (" (the stealth browser, else the browser)" if len(browsers) > 1 else "")
                 + ": do not climb its tiers again." if browsers else
                 " Try it through the next exit."),
              "- A site that refuses you gets "
              + ("one try" if tries == 1 else f"at most {tries} tries")
              + " through each exit, counted by the host name in the page's address: a way "
                "through the tiers of one exit that ends in a refusal is one try. "
              + ("After a refusal, never go back to the same exit for that site. "
                 if tries == 1 else
                 "After a refusal, go on to the next exit, and come back to one only after the "
                 "others had their turn. " if len(ran) > 1 else "")
              + (f"You may use all {len(ran)} exits. When every exit was refused"
                 if len(ran) > 1 else "When it was refused that often")
              + ", stop trying the site and report it as blocked.",
              (f"- The web search runs only on the first exit (`mcp__{plain1}__web_search`); "
               "the other exits' "
               "`web_search` answers that it is unavailable." if web else
               "- The web search is not available in this search (its SearXNG goes out "
               "through the VPN's first exit, which this search does not have, or it is "
               "not running): `web_search` answers that it is unavailable."),
              "- Report which exit each source came from: give each source an `exit`, "
              "the NAME of the exit whose server fetched or opened it (the string listed "
              "above, exactly as JSON reads it; not its servers' number); and name the "
              "exit on every line of `tiers` you tried through one."]
    return "\n".join(lines) + "\n"


def list_dropped_files(root: str) -> list[dict]:
    """The files in the volume's files folder whose names FILE_NAME_RE
    refuses (a browser download keeps the page's own name), each with why it
    is not listed. The name is shown as text (cut, its undecodable bytes
    replaced); the file is never opened."""
    out = []
    try:
        rfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return out
    try:
        dfd = _open_dir(rfd, FILES_DIR)
    except OSError:
        os.close(rfd)
        return out
    try:
        for name in sorted(os.listdir(dfd)):
            if FILE_NAME_RE.match(name):
                continue
            shown = name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
            out.append({"name": shown[:TRACE_TARGET_MAX_CHARS], "why": DROPPED_WHY})
    finally:
        os.close(dfd)
        os.close(rfd)
    return out


def address_blocks(tiers) -> list[str]:
    """The sites a report's `tiers` lines say refused the search by its
    address (each line marked `"blocked_by_address": true` by the agent, as
    its instructions ask): the host of the line's address, or what it asked,
    each once, in order (the agent wrote them: cut like a trace's target)."""
    sites: list[str] = []
    for line in tiers if isinstance(tiers, list) else []:
        if not (isinstance(line, dict) and line.get("blocked_by_address") is True):
            continue
        asked = next((line[k] for k in ("asked", "url", "address", "query")
                      if isinstance(line.get(k), str) and line[k].strip()), "")
        try:
            host = urllib.parse.urlsplit(asked.strip()).hostname
        except ValueError:
            host = None
        site = (host or asked.strip() or "a site")[:TRACE_TARGET_MAX_CHARS]
        if site not in sites:
            sites.append(site)
    return sites


def address_block_note(n: int, vpn_search: bool) -> str:
    """One sentence for the asking agent: how many sites refused the search
    by its address and, for a search from this installation's address while
    the VPN version is on, that the search-vpn server reaches sites from
    another one."""
    head = f"{n} site{'s' if n != 1 else ''} refused this search by its address"
    if vpn_search:
        return head + " (the addresses of the VPN's exits it tried)"
    if vpn_on():
        return head + (f"; the {SERVER_NAMES[True]} MCP server reaches sites from the VPN's "
                       "address, if you have it")
    return head


def _exits_up(exits: list) -> list[tuple[dict, dict]]:
    """Each exit with its tunnel as a VPN search's start needs it
    (vpn_wait_up, the exits checked side by side, each within the start), in
    order."""
    results: dict = {}
    ended: list[StartEnded] = []
    start = current_start()

    def one(name: str) -> None:
        try:
            with start:
                results[name] = vpn_wait_up(name)
        except StartEnded as e:
            ended.append(e)
        except Exception as e:  # noqa: BLE001 — one exit's failure leaves it out
            results[name] = {"tunnel": "down", "handshake_s": None,
                             "error": f"its check failed ({type(e).__name__})"}
    threads = [threading.Thread(target=one, args=(e["name"],), daemon=True) for e in exits]
    for t in threads:
        t.start()
    for t in threads:
        while t.is_alive() and not ended:
            t.join(START_CHECK_S)
            start.check()
    if ended:
        raise ended[0]
    return [(e, results[e["name"]]) for e in exits]


def _source_exits(sources, exits) -> object:
    """A report's sources with each one's `exit` kept only when it names one
    of the search's exits (`exits`; none in a normal search, whose sources
    never carry one)."""
    if not isinstance(sources, list):
        return sources
    out = []
    for src in sources:
        if isinstance(src, dict) and "exit" in src and not (
                isinstance(src["exit"], str) and src["exit"] in exits):
            src = {k: v for k, v in src.items() if k != "exit"}
        out.append(src)
    return out


def learn_from(rec: dict, root: str | None, report, trace_raw: bytes | None,
               exits_ran: list) -> None:
    """At a search's end, beside its report: its suggestions (read_suggestions;
    a dropped file is logged) and its starts, tried and touched sites
    (learned, from the report's sources and the calls the service saw) into
    the Agent KB.
    Never fails the search: a failure here is logged."""
    try:
        suggestions, why = read_suggestions(root) if root else ([], None)
        if why:
            log(f"search {rec['id']}: its suggestions were dropped: {why}")
        sources = report.get("sources") if isinstance(report, dict) else None
        calls = site_calls(trace_raw, rec["stream"].site_calls(), exits_ran)
        starts, tried, touched = learned(sources, calls, bool(rec["vpn"]))
        KB.learn(rec, suggestions, starts, tried, touched, refused_429_sites(trace_raw))
    except Exception as e:  # noqa: BLE001 — learning never fails a search
        log(f"search {rec['id']}: what it learned could not be kept ({type(e).__name__})")


def pi_key_refused(agent: dict) -> bool:
    """Whether a failed run of pi's (_pi_agent_end) got an answer that refused
    the key."""
    return not agent.get("no_answer") and bool(_PI_KEY_REFUSED_RE.search(agent["text"]))


def token_refused(agent: dict) -> bool:
    """Whether a run of Claude Code's (_agent_end) failed because its sign-in
    was refused."""
    if not agent.get("is_error"):
        return False
    if agent["api_error_status"] is not None:
        return agent["api_error_status"] in _SIGN_IN_REFUSED
    return any(m in agent["text"].lower() for m in _SIGN_IN_MARKERS)


def pi_failure(agent: dict, model: str, kind: str) -> str:
    """Why a run of pi's failed (`agent`: _pi_agent_end), for the operator."""
    provider, said = pi_provider(model), agent["text"] or "nothing"
    if agent.get("no_answer"):
        return f"pi could not start on the model {model}. pi said: {said}"
    if agent.get("limit"):
        return limit_reached(PI, provider, agent["limit"]["text"], kind)
    if pi_key_refused(agent):
        if kind == "login":
            return LOGIN_AGAIN
        return (f"{provider} refused the API key of the account {account_label(PI, provider)} "
                f"(replace it under Services → Accounts). pi said: {said}")
    return f"the call to the model {model} ended with an error. pi said: {said}"


def agent_ready(rec: dict) -> tuple[str | None, str | None]:
    """What a job's agent needs to run, read now: (pi's key or placeholder, None for
    Claude Code; why the job cannot run, None when it can)."""
    key = None
    if rec["account_kind"] == "login":
        key = "rs-login"
    elif rec["agent"] == PI:
        key, problem = pi_key(pi_provider(rec["model"]))
        if problem:
            return None, problem
    elif not token_present():
        return None, no_account(CLAUDE)
    if not image_present(AGENT_IMAGE):
        return None, ("the search agent's image is not staged on the runner; the "
                      "operator restarts it (Restart under Services → Runner)")
    problem = agent_dist_problem(rec["agent"])
    if problem:
        return None, f"{problem}; the operator pulls it under Host → Software"
    return key, None


def run_agent(rec: dict, key: str | None, started, stopped,
              max_s: int) -> tuple[dict, bool, bool, bool]:
    """Follow a job's agent, whose container was just started, and wait for its
    end, at most `max_s` seconds. What the end says of the job's account (its
    limit reached, its credential refused) is the account's state from then
    on, unless the run was cut off. Returns (the agent's end as _agent_end
    reads it, whether the provider refused the credential, whether the
    operator stopped it, whether its time ran out)."""
    name, pi = SEARCH_PREFIX + rec["id"], rec["agent"] == PI
    whole = rec["kind"] == "review"
    follower = follow(name, rec["stream"])
    started()
    if stopped():
        docker("kill", name)        # the operator's stop came before the container existed
    w = docker("wait", name, timeout=max_s)
    timed_out = w.returncode == 124
    if timed_out:
        docker("kill", name)
        docker("wait", name)
    was_stopped = stopped()
    end_follow(follower)
    rec["stream"].end_calls()
    agent = _pi_agent_end(name, rec["stream"], key, whole) if pi else _agent_end(name, whole)
    limit = agent.get("limit")
    refused = not limit and (bool(agent.get("is_error")) and pi_key_refused(agent)
                             if pi else token_refused(agent))
    if (limit or refused) and not (was_stopped or timed_out):
        refusal = "sign_in_again" if rec["account_kind"] == "login" else "refused"
        SEARCHES.set_account(rec["account"], "limit" if limit else refusal, limit,
                             run_started=rec["started_at"])
    with contextlib.suppress(ValueError):
        agent["exit_code"] = int(w.stdout.decode().strip())
    return agent, refused, was_stopped, timed_out


def agent_failure(rec: dict, agent: dict, refused: bool, who: str) -> str | None:
    """Why a run that ended with an error did (`agent` and `refused`:
    run_agent), for the operator; None for a run that did not. `who`: the
    job's agent in the text."""
    if not agent.get("is_error"):
        return None
    if rec["agent"] == PI:
        return pi_failure(agent, rec["model"], rec["account_kind"])
    if agent.get("limit"):
        return limit_reached(CLAUDE, "", agent["limit"]["text"])
    if refused:
        return (f"{who} could not sign in to Claude: the token of the account "
                f"{account_label(CLAUDE)} was refused (mint a new one with `claude setup-token` "
                "and replace it under Services → Accounts). The agent said: "
                + (agent.get("text") or "nothing"))
    return f"{who} stopped with an error: " + agent.get("text", "")


def run_review(rec: dict, started, stopped) -> tuple[str, dict]:
    """One security review: its volume (the prompt and the diff), its network
    and its agent's container, all gone again before its end is told. Returns
    (state, outcome): a done review's `text` is the agent's whole answer, a
    failed one's `log` the last of what the agent wrote."""
    key, problem = agent_ready(rec)
    if problem:
        return "failed", {"reason": problem}
    try:
        return _run_review(rec, key, started, stopped)
    finally:
        problems = remove_search(rec["id"])
        if problems:
            log(f"review {rec['id']}: {'; '.join(problems)}")


def _run_review(rec: dict, key: str | None, started, stopped) -> tuple[str, dict]:
    sid, agent_id = rec["id"], rec["agent"]
    name = SEARCH_PREFIX + sid
    labels = ["--label", f"{ID_LABEL}={sid}", "--label", f"{PROJECT_LABEL}={rec['project']}"]
    login = rec["account_kind"] == "login"
    for what in (("volume",) if login else ("volume", "network")):
        r = docker(what, "create", *labels, name)
        if r.returncode != 0:
            return "failed", {"reason": f"the review's {what} could not be created "
                                        f"({first_line(r)})"}
    problem = prepare_volume(name, (), {REVIEW_PROMPT_NAME: rec["prompt"].encode(),
                                        REVIEW_DIFF_NAME: rec["diff"].encode()})
    if problem:
        return "failed", {"reason": f"the review's volume could not be prepared ({problem})"}
    if stopped():
        return "failed", {"reason": STOPPED_REVIEW}
    # A login reviewer needs only its job socket, no network.
    with agent_sign_in(sid, key, rec["account_kind"]) as sign_in:
        r = docker("run", "-d", "--name", name, *labels,
                   "--network", "none" if login else name, "--restart", "no",
                   "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                   "--user", RUN_AS,
                   *sign_in,
                   "-e", "RS_SEARCH_JOB=review",
                   "-e", f"RS_SEARCH_AGENT={agent_id}",
                   "-e", f"RS_SEARCH_MODEL={rec['model']}",
                   "-e", f"RS_SEARCH_EFFORT={rec['effort']}",
                   "-v", f"{name}:{REVIEW_VOLUME_MOUNT}:ro",
                   "-v", f"{REVIEW_MANAGED_SETTINGS}:{CLAUDE_MANAGED_SETTINGS}:ro",
                   "-v", f"{AGENT_DIST[agent_id]}:{AGENT_MOUNT[agent_id]}:ro",
                   AGENT_IMAGE)
    if r.returncode != 0:
        return "failed", {"reason": f"the reviewer could not be started ({first_line(r)})"}
    agent, refused, was_stopped, timed_out = run_agent(rec, key, started, stopped, REVIEW_MAX_S)
    text = agent.get("text", "")
    if was_stopped:
        reason = STOPPED_REVIEW
    elif timed_out:
        reason = f"the review ran past {REVIEW_MAX_S} seconds and was stopped"
    elif agent.get("is_error"):
        reason = agent_failure(rec, agent, refused, "the reviewer")
    elif not text.strip():
        reason = "the reviewer ended without an answer"
    elif len(text) > REVIEW_TEXT_MAX_CHARS:
        reason = f"the reviewer's answer is longer than {REVIEW_TEXT_MAX_CHARS} characters"
    else:
        return "done", {"reason": "the reviewer answered", "text": text}
    said = "\n".join([t["text"] for t in rec["stream"].work_texts()[0]]
                     + agent.get("last_lines", []))
    if key is not None:
        said = said.replace(key, "[the key]")
    return "failed", {"reason": reason, "log": said[-AGENT_TEXT_MAX_CHARS:]}


def run_search(rec: dict, started, stopped) -> tuple[str, dict]:
    """One search, its start within a Start. A start that ended for Docker or
    for its time returns at once and removes nothing (its collect does, by
    name); one the operator stopped removes the containers it had made, in one
    call. `stopped()` says whether the operator stopped it. Returns (state,
    outcome)."""
    with Start(stopped) as start:
        try:
            return _run_search(rec, start, started, stopped)
        except StartEnded as e:
            reason = str(e)
    if reason == STOPPED_NO_REPORT and start.containers:
        r = docker("rm", "-f", *start.containers)
        if r.returncode != 0:
            log(f"search {rec['id']}: its containers could not be removed ({first_line(r)})")
    return "failed", {"reason": reason}


def _run_search(rec: dict, start: Start, started, stopped) -> tuple[str, dict]:
    """Create the search's networks, volume and container, follow and wait for
    the agent, and read back its report."""
    sid = rec["id"]
    name = SEARCH_PREFIX + sid
    agent_id = rec["agent"]
    key, problem = agent_ready(rec)
    if problem:
        return "failed", {"reason": problem}
    # The provider API keys reach only the plain tier (a normal search's
    # agent container, where it runs over stdio; in a VPN search the plain
    # sidecar of the first exit that is up, alone, so that no key is used from
    # two addresses), through the env file the docker client reads; the
    # searcher is told the providers' names in its instructions
    # (RS_SEARCH_KEYS_NOTE).
    providers = keyed_providers()
    if providers is None:
        return "failed", {"reason": PROVIDERS_UNREADABLE}
    keys_env = ["--env-file", PROVIDERS_PATH] if providers else []
    vpn = bool(rec["vpn"])
    ups: list = []              # a VPN search's exits whose tunnel is up: [cfg]
    left_out: list = []         # the others: [(name, why)]
    stored_first = None
    if vpn:
        # A VPN search runs only through exits whose tunnel is up: never from
        # the host's address, and nothing is made for it when none is.
        exits = read_vpn() or []
        stored_first = exits[0]["name"] if exits else None
        for cfg, st in _exits_up(exits):
            if st["tunnel"] == "up":
                ups.append(cfg)
            else:
                left_out.append((cfg["name"], "its tunnel was not up when the search "
                                              "started: " + (st["error"] or "no handshake")))
        if not ups:
            return "failed", {"reason": VPN_NOT_UP + ("; ".join(f"{n}: {why}" for n, why
                                                                in left_out)
                                                      or "no exit is stored")}
        # The VPN's SearXNG goes out through the stored first exit: the web
        # search is there only when that exit is the search's first.
        web = ups[0]["name"] == stored_first
        searxng_problem = (None if web and container_state(SEARXNG_VPN_CONTAINER)[0] == "running"
                           else "the VPN's SearXNG is not running" if web
                           else "the VPN's first exit is not up, and the VPN's SearXNG "
                                "goes out through it")
        searxng = SEARXNG_VPN_CONTAINER
    else:
        searxng_problem = ensure_searxng()
        searxng = SEARXNG_CONTAINER
    labels = ["--label", f"{ID_LABEL}={sid}", "--label", f"{PROJECT_LABEL}={rec['project']}"]
    sx = searxng_net_name(sid)
    # A VPN search has one network per exit, each internal (its sidecars'
    # only way out is the exit's gateway they are routed through), and
    # its agent reaches its model provider by a network of its own; a normal
    # search has one network, its sidecars' and its agent's.
    if vpn:
        # Each exit up gets its position in this search (1, 2, …), which
        # names its network, sidecars and servers (LANE_LABEL).
        nets = [(["network", "create", "--internal", *labels,
                  "--label", f"{LANE_LABEL}={i}", "--label", f"{EXIT_LABEL}={cfg['name']}",
                  exit_net_name(sid, i)],
                 f"network of the exit {cfg['name']}") for i, cfg in enumerate(ups, 1)]
        nets.append((["network", "create", *labels, out_net_name(sid)], "agent's network"))
    else:
        nets = [(["network", "create", *labels, name], "network")]
    nets.append((["network", "create", "--internal", *labels, sx], "SearXNG network"))
    for args, what in ((["volume", "create", *labels, name], "volume"), *nets):
        r = docker(*args)
        if r.returncode != 0:
            return "failed", {"reason": f"the search's {what} could not be created "
                                        f"({first_line(r)})"}
    # What earlier searches learned, for this search's kind (none while the
    # store is damaged: its site_notes then says so).
    knowledge = KB.knowledge("vpn" if vpn else "normal")
    if knowledge is None:
        log(f"search {sid}: no site notes: {KB.error}")
    problem = prepare_volume(name, (FILES_DIR, OUT_DIR),
                             {KNOWLEDGE_NAME: knowledge} if knowledge is not None else {})
    if problem:
        return "failed", {"reason": f"the search's volume could not be prepared ({problem})"}
    if searxng_problem is None:
        r = docker("network", "connect", "--alias", SEARXNG_ALIAS, sx, searxng)
        if r.returncode != 0:
            searxng_problem = f"SearXNG could not join the search's network ({first_line(r)})"
    lanes = []
    if vpn:
        for i, cfg in enumerate(ups, 1):
            net = exit_net_name(sid, i)
            r = docker("network", "connect", net, gateway_name(cfg["name"]))
            gw = container_ip(gateway_name(cfg["name"]), net) if r.returncode == 0 else None
            if gw is None:
                left_out.append((cfg["name"], "its gateway could not join the search's "
                                              f"network ({first_line(r)})"))
                continue
            web_lane = i == 1 and searxng_problem is None
            lanes.append({"exit": cfg["name"], "n": i, "net": net, "gateway": gw, "dns": cfg["dns"],
                          "web": web_lane, "keys": i == 1,
                          "env": {"RS_SEARCH_CONTACT": rec["contact"],
                                  "RS_SEARCH_SEARXNG": "on" if web_lane else "",
                                  "RS_SEARCH_EXIT": cfg["name"],
                                  # The server's own name, which its tools'
                                  # texts call each other by (agent/tools.py
                                  # SERVER — MIRROR).
                                  "RS_SEARCH_SERVER": server_name(PLAIN_TIER, i),
                                  # site_notes and suggest_rule: the first
                                  # exit's plain server only.
                                  "RS_SEARCH_KB": "on" if i == 1 else "",
                                  **({"RS_SEARCH_KEYED": keyed_addresses(
                                      providers, server_name(PLAIN_TIER, 1))}
                                     if providers else {})}})
        if not lanes:
            return "failed", {"reason": VPN_NOT_UP + "; ".join(f"{n}: {why}"
                                                               for n, why in left_out)}
    else:
        lanes.append({"exit": None, "n": None, "net": name})
    start.containers = [name] + [sidecar_name(sid, t, lane["n"]) for lane in lanes
                                 for t in (PLAIN_TIER, *TIER_NAMES)]
    # The sidecars, before the agent (its tool servers have to answer when
    # its session starts).
    up, unavailable = start_sidecars(rec, labels, lanes, keys_env)
    # A VPN search's exits it runs on, in order: [{"exit", "n", "servers"}].
    ran: list = []
    if vpn:
        for lane in lanes:
            ex, n = lane["exit"], lane["n"]
            tiers = [t for t in (PLAIN_TIER, *TIER_NAMES) if server_name(t, n) in up]
            if PLAIN_TIER not in tiers:
                # An exit without its plain tier has no way to fetch or report.
                for t in tiers:
                    docker("rm", "-f", sidecar_name(sid, t, n))
                    del up[server_name(t, n)]
                left_out.append((ex, "its plain tier did not come up ("
                                 + unavailable.get(server_name(PLAIN_TIER, n),
                                                   "it did not answer") + ")"))
                continue
            ran.append({"exit": ex, "n": n, "servers": [server_name(t, n) for t in tiers]})
        # Which exit each server is: the view's calls and the report's
        # sources name the exit, never its position.
        rec["stream"].set_exits({server_name(t, r["n"]): (t, r["exit"])
                                 for r in ran for t in TIER_NAMES},
                                [r["exit"] for r in ran])

    def drop_sidecars() -> None:
        for lane in lanes:
            for tier in (PLAIN_TIER, *TIER_NAMES):
                if server_name(tier, lane["n"]) in up:
                    docker("rm", "-f", sidecar_name(sid, tier, lane["n"]))
    if vpn and not ran:
        drop_sidecars()
        return "failed", {"reason": "the plain tier could not run on any VPN exit's route ("
                                    + "; ".join(f"{n}: {why}" for n, why in left_out) + ")"}
    first_n = ran[0]["n"] if vpn else None
    tiers_up = [t for t in TIER_NAMES if server_name(t, first_n) in up]
    env_vpn = []
    if vpn:
        note = exits_instructions(ran, left_out, rec["tries_per_exit"],
                                  start=next(VPN_TURNS) % len(ran),
                                  web=ran[0]["exit"] == stored_first and searxng_problem is None,
                                  keyed=bool(providers))
        env_vpn = ["-e", f"RS_SEARCH_SERVER_SUFFIX=_{first_n}", "-e",
                   f"RS_SEARCH_EXITS_NOTE={note}",
                   # Each exit's position in this search, which names its
                   # servers (agent/kb_hook.py LANES — MIRROR).
                   "-e", "RS_SEARCH_LANES=" + json.dumps({r["exit"]: r["n"] for r in ran},
                                                         ensure_ascii=False)]
    note_env = []
    if providers:
        # The plain server that has the keys: none when that exit is not among
        # the ones this search runs on.
        keyed = (PLAIN_TIER if not vpn else
                 server_name(PLAIN_TIER, 1) if first_n == 1 else "")
        note_env = ["-e", f"RS_SEARCH_KEYS_NOTE={keys_note(providers, keyed)}",
                    "-e", f"RS_SEARCH_KEYED={keyed_addresses(providers, keyed)}"]
    # No capability at all, no privilege gain, the agent's own user; its
    # networks reach the internet and its own sidecars (the search's network,
    # its default route) and SearXNG (the internal one, which has no route
    # out), nothing else (the service's guard drops everything from an inner
    # network toward the service and toward any private address). Created,
    # joined to the SearXNG network, then started, so SearXNG answers from its
    # first call. A VPN search's agent is on its exits' internal networks
    # (their sidecars) and its own network instead of SearXNG's: its default
    # route, to its model provider. Its sign-in (agent_sign_in) and, for a
    # normal search, whose plain tier runs in this container, the provider API
    # keys reach it through env files read by the docker client here, never on
    # this command line.
    agent_nets = ([exit_net_name(sid, r["n"]) for r in ran] + [out_net_name(sid)] if vpn
                  else [name, sx])
    with agent_sign_in(sid, key, rec["account_kind"]) as sign_in:
        r = docker("create", "--name", name, *labels,
                   "--network", agent_nets[0], "--restart", "no",
                   "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                   "--user", RUN_AS,
                   *sign_in,
                   *([] if vpn else keys_env),
                   *note_env,
                   "-e", f"RS_SEARCH_ID={sid}",
                   "-e", f"RS_SEARCH_AGENT={agent_id}",
                   "-e", f"RS_SEARCH_MODEL={rec['model']}",
                   "-e", f"RS_SEARCH_EFFORT={rec['effort']}",
                   "-e", f"RS_SEARCH_CONTACT={rec['contact']}",
                   "-e", f"RS_SEARCH_SEARXNG={'' if searxng_problem else 'on'}",
                   "-e", f"RS_SEARCH_KB={'' if vpn else 'on'}",
                   "-e", f"RS_SEARCH_QUESTION={rec['prompt']}",
                   "-e", f"RS_SEARCH_MCP_CONFIG={agent_tools(up, vpn)}",
                   "-e", f"RS_SEARCH_SETTINGS={agent_settings(up, lanes)}",
                   "-e", f"RS_SEARCH_TIERS={' '.join(tiers_up)}",
                   *env_vpn,
                   "-v", f"{name}:{AGENT_VOLUME_MOUNT}",
                   "-v", f"{AGENT_DIST[agent_id]}:{AGENT_MOUNT[agent_id]}:ro",
                   AGENT_IMAGE)
    # A normal search's agent calls SearXNG itself; a VPN search's agent
    # only reaches its sidecars and, by its own network, its model.
    for net in agent_nets[1:]:
        if r.returncode == 0:
            r = docker("network", "connect", net, name)
    if r.returncode == 0:
        r = docker("start", name)
    if r.returncode != 0:
        drop_sidecars()
        docker("rm", "-f", name)
        return "failed", {"reason": f"the search agent could not be started ({first_line(r)})"}
    start.over()
    agent, refused, was_stopped, timed_out = run_agent(rec, key, started, stopped, SEARCH_MAX_S)
    # The sidecars go as soon as the agent has ended (the collect removes
    # them too, by name, when this fails).
    drop_sidecars()
    root = volume_root(name)
    report_raw = read_volume_file(root, OUT_DIR, REPORT_NAME, REPORT_MAX_BYTES) if root else None
    exits_ran = [r["exit"] for r in ran]
    trace_raw = read_volume_file(root, OUT_DIR, TRACE_NAME, TRACE_MAX_BYTES) if root else None
    tried = _trace_summary(trace_raw, exits_ran)
    if searxng_problem:
        tried["searxng"] = searxng_problem
    rec["stream"].tried_into(tried)
    if unavailable:
        tried["unavailable"] = unavailable
    if vpn:
        tried["exits"] = exits_ran
        if left_out:
            tried["exits_left_out"] = {n: why for n, why in left_out}
    report = None
    if report_raw is not None:
        try:
            report = json.loads(report_raw)
        except (ValueError, RecursionError):
            report = None
    learn_from(rec, root, report, trace_raw, exits_ran)
    outcome: dict = {"tried": tried, "agent": {
        k: v for k, v in agent.items() if k not in ("limit", "api_error_status")}}
    dropped = list_dropped_files(root) if root else []
    if dropped:
        outcome["dropped_files"] = dropped
    if isinstance(report, dict):
        outcome["summary"] = report.get("summary", "")
        outcome["sources"] = _source_exits(report.get("sources", []), exits_ran)
        outcome["tiers"] = report.get("tiers", [])
        if was_stopped:
            outcome["reason"] = STOPPED_WITH_REPORT
        elif timed_out:
            outcome["reason"] = (f"the search ran past {SEARCH_MAX_S} seconds and was "
                                 "stopped after it wrote its report")
        else:
            outcome["reason"] = "the search agent wrote its report"
        sites = address_blocks(outcome["tiers"])
        if sites:
            note = address_block_note(len(sites), rec["vpn"])
            outcome["blocked_by_address"] = {"sites": sites, "next": note}
            outcome["reason"] += "; " + note
        return "done", outcome
    if was_stopped:
        outcome["reason"] = STOPPED_NO_REPORT
    elif timed_out:
        outcome["reason"] = (f"the search ran past {SEARCH_MAX_S} seconds and was stopped "
                             "before it wrote a report")
    elif agent.get("is_error"):
        outcome["reason"] = agent_failure(rec, agent, refused, "the search agent")
    else:
        outcome["reason"] = ("the search agent ended without writing a report"
                             + (f": {agent['text']}" if agent.get("text") else ""))
    return "failed", outcome


def sign_in_test(agent_id: str, model: str, kind: str) -> dict:
    """The operator's Test of one account: one throwaway agent container makes
    one minimal call, hardened like a search's and on a network of its own,
    both named and labelled as a search (so a crash leaves nothing
    remove_leftovers misses) and removed afterwards. It never enters the
    searches table. Claude Code calls its cheapest model with the token; pi
    calls `model` with the selected key or login. In the answer, `refused`: the
    provider did not accept the credential; `limit`: the account's limit is
    reached ({"text", "until"}, else None)."""
    shown = AGENT_SHOWN[agent_id]

    def failed(text: str, *, refused: bool = False, limit: dict | None = None) -> dict:
        return {"ok": False, "refused": refused, "limit": limit, "text": text}
    key = None
    if kind == "login":
        key = "rs-login"
    elif agent_id == PI:
        key, problem = pi_key(pi_provider(model))
        if problem:
            log("sign-in test: no API key to use for pi's provider")
            return failed(problem)
    elif not token_present():
        log("sign-in test: no token is stored")
        return failed(no_account(CLAUDE))
    if not image_present(AGENT_IMAGE):
        log("sign-in test: the search agent's image is not staged")
        return failed("the search agent's image is not staged on the runner; "
                      "Restart under Services → Runner stages it")
    problem = agent_dist_problem(agent_id)
    if problem:
        log(f"sign-in test: the {shown} download is missing")
        return failed(f"{problem}; pull it under Host → Software")
    sid = secrets.token_hex(8)
    name = SEARCH_PREFIX + sid
    labels = ["--label", f"{ID_LABEL}={sid}"]
    if agent_id == PI:
        # The image's launcher signs pi in and makes the one call (run.sh).
        launch = ["-e", f"RS_SEARCH_AGENT={PI}", "-e", f"RS_SEARCH_MODEL={model}",
                  "-e", f"RS_SEARCH_SIGN_IN_TEST={SIGN_IN_TEST_PROMPT}", AGENT_IMAGE]
    else:
        # Claude itself is the entrypoint (the image's launcher needs a question).
        launch = ["--entrypoint", f"{AGENT_MOUNT[CLAUDE]}/{AGENT_LAUNCHER[CLAUDE]}",
                  AGENT_IMAGE,
                  "-p", SIGN_IN_TEST_PROMPT, "--model", SIGN_IN_TEST_MODEL,
                  "--tools", "", "--strict-mcp-config",
                  "--output-format", "stream-json", "--verbose"]
    try:
        if kind != "login":
            r = docker("network", "create", *labels, name)
            if r.returncode != 0:
                log("sign-in test: its network could not be created")
                return failed(f"the test's network could not be created ({first_line(r)})")
        else:
            try:
                login_job(sid, model, "off")
            except ToolRefusal as e:
                return failed(str(e))
        with agent_sign_in(sid, key, kind) as sign_in:
            r = docker("run", "-d", "--name", name, *labels,
                       "--network", "none" if kind == "login" else name, "--restart", "no",
                       "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                       "--user", RUN_AS,
                       *sign_in,
                       "-v", f"{AGENT_DIST[agent_id]}:{AGENT_MOUNT[agent_id]}:ro",
                       *launch)
        if r.returncode != 0:
            # Docker's own words are in the reply; the log keeps the outcome.
            log("sign-in test: the test agent could not be started")
            return failed(f"the test agent could not be started ({first_line(r)})")
        stream = AgentStream()
        follower = follow(name, stream) if agent_id == PI else None
        w = docker("wait", name, timeout=SIGN_IN_TEST_S)
        if w.returncode == 124:
            docker("kill", name)
        if follower is not None:
            end_follow(follower)
        agent = _pi_agent_end(name, stream, key) if agent_id == PI else _agent_end(name)
        # pi tries again for about as long as the test waits when it meets a
        # limit: its last answer by then says so.
        if w.returncode == 124 and not agent.get("limit"):
            log(f"sign-in test: {shown} did not answer in time")
            who = f"{pi_provider(model)} (through pi)" if agent_id == PI else shown
            return failed(f"{who} did not answer within {SIGN_IN_TEST_S} seconds, so the "
                          "sign-in could not be tested; testing again retries")
    finally:
        if kind == "login":
            close_login_job(sid)
        problems = remove_search(sid)
        if problems:
            log(f"sign-in test {sid}: {'; '.join(problems)}")
    said = (agent.get("text") or " ".join(agent.get("last_lines", []))
            or "nothing")[:AGENT_TEXT_MAX_CHARS]
    if "is_error" in agent and not agent["is_error"]:
        log("sign-in test: the sign-in works")
        return {"ok": True, "refused": False, "limit": None,
                "text": (f"the sign-in to {pi_provider(model)} works"
                         if agent_id == PI else "the sign-in works")}
    if agent.get("limit"):
        log("sign-in test: the account's limit is reached")
        return failed(limit_reached(agent_id, pi_provider(model), agent["limit"]["text"], kind),
                      limit=agent["limit"])
    if agent_id == PI:
        log("sign-in test: the test call on pi ended with an error")
        return failed(pi_failure(agent, model, kind), refused=pi_key_refused(agent))
    if token_refused(agent):
        log("sign-in test: the token was refused")
        return failed("the stored token was refused: Claude did not accept it as a sign-in "
                      "(mint a new one with `claude setup-token` and replace it under "
                      "Services → Accounts). Claude said: " + said, refused=True)
    if agent.get("is_error"):
        log("sign-in test: the test call ended with an error")
        return failed("the test call ended with an error: " + said)
    log("sign-in test: the test call ended without an answer")
    return failed("the test call ended without an answer: " + said)


# --- MCP (streamable HTTP, JSON replies) ----------------------------------------------

TOOLS = [
    {"name": "search_submit",
     "description": ("Hand a question to a searcher. Returns a search id at once, "
                     "with the search's place in the queue (how many wait ahead of "
                     "it on the account it runs on), how many run at once on that "
                     "account and how many run there now; the "
                     "search runs on its own (minutes), so go on with your work and, "
                     "when you need the answer, wait for it with search_wait rather "
                     "than calling search_check in a loop. Every caller's searches "
                     "on one account wait their turn together, so a burst of submits "
                     "waits behind everyone's searches. "
                     "Ask one clear question with "
                     "what you need back (papers on X since 2020, the dataset behind "
                     "Y, the PDF of Z, the passage of a paper that gives W). The "
                     "searcher finds the relevant items, each with a reason; it does "
                     "not read them for you. When you need a file itself, ask for it: "
                     "a file is downloaded only when getting it was the point of the "
                     "search. A follow-up, such as a paper's references or a further "
                     "passage, is a new search."),
     "inputSchema": {"type": "object",
                     "properties": {"question": {"type": "string"},
                                    "searcher": {"type": "string",
                                                 "description": "the searcher's name; "
                                                                "the only one when omitted"}},
                     "required": ["question"]}},
    {"name": "search_check",
     "description": ("How a search goes, answered at once: queued (with how many wait "
                     "ahead of it), running (and what it is doing), or ended (done or "
                     "failed) with the files it hands over, their paths and the kinds "
                     "of file this installation hands over. To wait for a "
                     "search to end, use search_wait, not this in a loop."),
     "inputSchema": {"type": "object",
                     "properties": {"search_id": {"type": "string"}},
                     "required": ["search_id"]}},
    {"name": "search_wait",
     "description": ("Wait for your searches: returns as soon as any of the listed "
                     "searches has ended (done, failed or stopped), or after wait_s "
                     f"seconds (at most {WAIT_MAX_S}, the default), with each one's "
                     "state as search_check gives it; one that ended during the wait "
                     "carries ended_while_waiting. Call it again while none has "
                     "ended. Every caller's searches on one account wait their turn "
                     "together, so a queued one can take a while to start."),
     "inputSchema": {"type": "object",
                     "properties": {"search_ids": {"type": "array",
                                                   "items": {"type": "string"}},
                                    "wait_s": {"type": "number",
                                               "description": "the longest wait in seconds; "
                                                              f"at most {WAIT_MAX_S}"}},
                     "required": ["search_ids"]}},
    {"name": "search_collect",
     "description": ("The result of an ended search: a short overview, the relevant "
                     "items ranked (each with why it fits as `contributed`, its file "
                     "as `saved_as` when that file is handed over, and, when the "
                     "searcher located one, a passage as `quote` with its page or "
                     "section as `where`), which ways of searching were tried and what "
                     "each hit (including the web search engines that did not answer), "
                     "the files handed over and the kinds this installation hands "
                     "over. It carries no item's content: cite the passages, and find a "
                     "further one with a new search. Only when getting a file was the "
                     "point of the search, download it first (GET this server's address "
                     "+ /files/<search id>/<name>, same Authorization). Collecting ends "
                     "the search and removes its files, unless keep is true."),
     "inputSchema": {"type": "object",
                     "properties": {"search_id": {"type": "string"},
                                    "keep": {"type": "boolean"}},
                     "required": ["search_id"]}},
]


def tools_listed(vpn: bool) -> list[dict]:
    """The tools as a caller lists them on one path. On search-vpn's,
    search_submit's description says that its searches reach sites from the
    VPN's address; on search's, while the VPN version is on, that the
    search-vpn server does."""
    if vpn:
        extra = (" This server's searches reach every site from the VPN's exits' addresses "
                 "(another exit for a page refused by its address or by a rate limit), "
                 "never this installation's; its tools see only the searches asked through "
                 "it.")
    elif vpn_on():
        extra = (f" The {SERVER_NAMES[True]} MCP server, if you have it, runs the same "
                 "searches reaching every site from the VPN's address instead of this "
                 "installation's: use it when a search's outcome says sites refused it by "
                 "its address.")
    else:
        return TOOLS
    return [dict(TOOLS[0], description=TOOLS[0]["description"] + extra), *TOOLS[1:]]


def _rpc_error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def _tool_result(data, is_error: bool = False) -> dict:
    text = data if isinstance(data, str) else json.dumps(data, indent=1, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def call_tool(caller: tuple[str, str] | None, name: str, args: dict, vpn: bool) -> dict:
    if caller is None:
        return _tool_result("this server is reached through RS's MCP gateway only", True)
    project, consumer = caller
    try:
        if name == "search_submit":
            return _tool_result(SEARCHES.submit(project, consumer, args.get("question"),
                                                args.get("searcher") or "", vpn))
        if name == "search_check":
            return _tool_result(SEARCHES.check(project, args.get("search_id"), vpn))
        if name == "search_wait":
            return _tool_result(SEARCHES.wait(project, args.get("search_ids"),
                                              args.get("wait_s"), vpn))
        if name == "search_collect":
            return _tool_result(SEARCHES.collect(project, args.get("search_id"),
                                                 args.get("keep") is True, vpn))
    except ToolRefusal as e:
        return _tool_result(str(e), True)
    return _tool_result(f"no tool named {name}", True)


def handle_rpc(msg, caller, vpn: bool) -> dict | None:
    """One JSON-RPC message on a caller-facing path (`vpn`: search-vpn's)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" \
            or not isinstance(msg.get("method"), str):
        return _rpc_error(msg.get("id") if isinstance(msg, dict) else None,
                          -32600, "invalid request")
    rid, method = msg.get("id"), msg["method"]
    if "id" not in msg:
        return None                                   # a notification
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools_listed(vpn)}}
    if method == "tools/call":
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        return {"jsonrpc": "2.0", "id": rid,
                "result": call_tool(caller, str(params.get("name")), args, vpn)}
    # Claude Code's `server/discover` and anything else this server does not know.
    return _rpc_error(rid, -32601, f"method not found: {method}")


def parse_caller(value: str | None) -> tuple[str, str] | None:
    """`<project>/<consumer>` as the gateway sets it, or None."""
    if not value:
        return None
    project, sep, consumer = value.partition("/")
    if not sep or not PROJECT_RE.match(project) or not consumer \
            or any(ord(c) < 0x21 or ord(c) > 0x7e for c in consumer):
        return None
    return project, consumer


class Handler(BaseHTTPRequestHandler):
    server_version = "rs-search/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: bytes = b"", ctype: str = "application/json",
              extra: dict | None = None) -> None:
        self.send_response(status)
        if body or status != 202:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj) -> None:
        self._send(status, (json.dumps(obj) + "\n").encode())

    def _local(self) -> bool:
        return self.client_address[0] == "127.0.0.1"

    def _body(self) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return None
        if length < 0:
            return None
        return self.rfile.read(length)

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/admin/"):
            return self._admin(path, post=True)
        vpn = MCP_PATHS.get(path.rstrip("/"))
        if vpn is None:
            return self._json(404, {"error": "not found"})
        raw = self._body()
        try:
            msg = json.loads(raw or b"")
        except (ValueError, RecursionError):
            return self._json(400, _rpc_error(None, -32700, "parse error"))
        caller = parse_caller(self.headers.get(CALLER_HEADER))
        if isinstance(msg, list):
            replies = [r for r in (handle_rpc(m, caller, vpn) for m in msg) if r is not None]
            return self._json(200, replies) if replies else self._send(202)
        reply = handle_rpc(msg, caller, vpn)
        if reply is None:
            return self._send(202)
        return self._json(200, reply)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/admin/"):
            return self._admin(path, post=False)
        for mcp_path, vpn in MCP_PATHS.items():
            if path.startswith(mcp_path + FILES_SUFFIX):
                return self._file(path[len(mcp_path + FILES_SUFFIX):], vpn)
            if path.rstrip("/") == mcp_path:
                # No server-initiated stream: every reply is the POST's own.
                return self._send(405, b"", extra={"Allow": "POST"})
        return self._json(404, {"error": "not found"})

    do_HEAD = do_GET

    def do_DELETE(self):
        return self._send(405, b"", extra={"Allow": "POST"})

    def _file(self, rest: str, vpn: bool) -> None:
        """A search's file, under the path the search was asked through. For
        the caller's own search every name that is not handed over gets the
        same refusal, whether or not such a file exists."""
        caller = parse_caller(self.headers.get(CALLER_HEADER))
        sid, _, fname = urllib.parse.unquote(rest).partition("/")
        missing = {"error": "no such file for this project"}
        if caller is None or not ID_RE.match(sid):
            return self._json(404, missing)
        try:
            rec = SEARCHES.get(caller[0], sid, vpn)
        except ToolRefusal:
            return self._json(404, missing)
        kinds = kinds_allowed()
        refused = {"error": NOT_HANDED_OVER.format(kinds=kinds_text(kinds))}
        root = volume_root(SEARCH_PREFIX + sid)
        if root is None:
            return self._json(403, refused)
        try:
            fd, st = open_handed_over(root, fname, reported_files(rec["outcome"]), kinds)
        except OSError:
            return self._json(403, refused)
        with os.fdopen(fd, "rb") as f:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(st.st_size))
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.end_headers()
            if self.command == "HEAD":
                return
            left = st.st_size
            while left > 0:
                piece = f.read(min(PIECE, left))
                if not piece:
                    break
                self.wfile.write(piece)
                left -= len(piece)

    def _ask(self) -> None:
        """POST /admin/ask: {"question", "conversation" (an id or null),
        "include", "vpn"} as the host sends it (an older host sends no vpn: a
        normal search). A refusal is 422 with its text."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if not 0 <= length <= ASK_BODY_MAX_BYTES:
            return self._json(422, {"error": f"the question is longer than "
                                              f"{QUESTION_MAX_CHARS} characters"})
        try:
            body = json.loads(self.rfile.read(length) or b"")
        except (ValueError, RecursionError):
            body = None
        if isinstance(body, dict) and "vpn" not in body:
            body["vpn"] = False
        if not (isinstance(body, dict)
                and set(body) == {"question", "conversation", "include", "vpn"}
                and isinstance(body["vpn"], bool)
                and isinstance(body["question"], str) and isinstance(body["include"], bool)
                and (body["conversation"] is None
                     or (isinstance(body["conversation"], str)
                         and ID_RE.match(body["conversation"])))):
            return self._json(422, {"error": "the question did not arrive as RS sends it"})
        try:
            return self._json(200, SEARCHES.ask(body["question"], body["conversation"],
                                                body["include"], body["vpn"]))
        except ToolRefusal as e:
            return self._json(422, {"error": str(e)})

    def _login(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
            data = json.loads(self.rfile.read(length)) if 0 < length <= DELIVERY_MAX_BYTES else None
            if not isinstance(data, dict):
                raise ValueError
            action, attempt = data.get("action"), data.get("attempt")
            if (action not in ("start", "status", "cancel", "commit", "remove")
                    or not isinstance(attempt, str)):
                raise ValueError
            if action == "start":
                attempt = secrets.token_hex(16)
            elif action != "remove" and not re.fullmatch(r"[a-f0-9]{32}", attempt):
                raise ValueError
            out = login_command(action, attempt=attempt)
        except (ValueError, RecursionError):
            return self._json(422, {"error": "Invalid sign-in request."})
        except ToolRefusal as e:
            return self._json(422, {"error": str(e)})
        return self._json(200, out)

    def _test(self) -> None:
        """POST /admin/test: {"harness", "provider", "model", "account_kind"} as the host sends
        it: one of the operator's accounts, and for pi a model of its provider
        ("" for Claude Code). What it shows is the account's state from then on.
        A refusal is 422 with its text."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        try:
            body = (json.loads(self.rfile.read(length))
                    if 0 <= length <= DELIVERY_MAX_BYTES else None)
        except (ValueError, RecursionError):
            body = None
        if not (isinstance(body, dict) and set(body) == {"harness", "provider", "model", "account_kind"}
                and all(isinstance(v, str) for v in body.values())
                and valid_kind(body["harness"], body["provider"], body["account_kind"])
                and (pi_provider(body["model"]) == body["provider"]
                     if body["harness"] == PI else not body["model"])):
            return self._json(422, {"error": "the request did not arrive as RS sends it"})
        kind = body["account_kind"]
        out = sign_in_test(body["harness"], body["model"], kind)
        refusal = "sign_in_again" if kind == "login" else "refused"
        state = ("ready" if out["ok"] else refusal if out["refused"]
                 else "limit" if out["limit"] else None)
        if state:
            SEARCHES.set_account(account_id(body["harness"], body["provider"], kind), state,
                                 out["limit"])
        return self._json(200, out)

    def _review(self, what: str) -> None:
        """POST /admin/review/submit: {"harness", "provider", "model",
        "effort", "project", "target", "title", "prompt", "diff"} as the host
        sends it: one review, on one of the operator's accounts. POST
        /admin/review/wait: {"id", "seen"} (review_wait). A refusal is 404 (no
        such review) or 422, with its text."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        cap = REVIEW_BODY_MAX_BYTES if what == "submit" else DELIVERY_MAX_BYTES
        try:
            body = json.loads(self.rfile.read(length)) if 0 <= length <= cap else None
        except (ValueError, RecursionError):
            body = None
        fields = ({"harness", "provider", "model", "effort", "project", "target", "title",
                   "prompt", "diff", "account_kind"} if what == "submit" else {"id", "seen"})
        ok = (isinstance(body, dict) and set(body) == fields
              and all(isinstance(v, str) for v in body.values()))
        if ok and what == "submit":
            ok = (valid_kind(body["harness"], body["provider"], body["account_kind"])
                  and bool(body["model"])
                  and (body["harness"] != PI or (pi_provider(body["model"]) == body["provider"]
                                                 and body["effort"] in PI_THINKING)))
        elif ok:
            ok = body["seen"] in ("", "queued", "starting", "running")
        if not ok:
            return self._json(422, {"error": "the request did not arrive as RS sends it"})
        if what == "wait":
            out = SEARCHES.review_wait(body["id"], body["seen"])
            if out is None:
                return self._json(404, {"error": NO_SUCH_SEARCH})
            return self._json(200, out)
        if len(body["prompt"]) > QUESTION_MAX_CHARS:
            return self._json(422, {"error": "the review's prompt is longer than "
                                             f"{QUESTION_MAX_CHARS} characters"})
        return self._json(200, SEARCHES.review_submit(
            body["harness"], body["model"], body["effort"], body["project"], body["target"],
            body["title"], body["prompt"], body["diff"], body["account_kind"]))

    def _kb(self, what: str) -> None:
        """POST /admin/kb/<what>: one Agent KB request, its body as the host
        sends it (every field's type and length checked here). A refusal is
        404 (no such suggestion, rule or site) or 422, with its text."""
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = -1
        if not 0 <= length <= KB_BODY_MAX_BYTES:
            return self._json(422, {"error": "the request did not arrive as RS sends it"})
        try:
            body = json.loads(self.rfile.read(length) or b"")
        except (ValueError, RecursionError):
            body = None
        shapes = {"site": ({"site"},), "approve": ({"id"}, {"id", "edit"}),
                  "reject": ({"id"},), "rule-edit": ({"id", "situation", "action", "note"},),
                  "rule-remove": ({"id"},), "forget": ({"site", "kind"},)}
        if what not in shapes:
            return self._json(404, {"error": "not found"})
        if not (isinstance(body, dict) and set(body) in shapes[what]
                and ("id" not in body or (isinstance(body["id"], str)
                                          and ID_RE.match(body["id"])))):
            return self._json(422, {"error": "the request did not arrive as RS sends it"})
        try:
            if what == "site":
                return self._json(200, KB.site(body["site"]))
            if what == "approve":
                edit = body.get("edit")
                if edit is not None and not (isinstance(edit, dict) and set(edit) == {
                        "site", "situation", "action", "note"}):
                    raise ToolRefusal("an edit is the site, the situation, what to do and "
                                      "the note")
                return self._json(200, KB.approve(body["id"], None if edit is None
                                                  else kb_texts(edit, with_site=True)))
            if what == "reject":
                return self._json(200, KB.reject(body["id"]))
            if what == "rule-edit":
                return self._json(200, KB.rule_edit(body["id"], kb_texts(body, with_site=False)))
            if what == "rule-remove":
                return self._json(200, KB.rule_remove(body["id"]))
            if body["kind"] not in KB_KINDS:
                raise ToolRefusal("a start is the normal searches' or the VPN searches'")
            return self._json(200, KB.forget(body["site"], body["kind"]))
        except ToolRefusal as e:
            missing = str(e) in (NO_SUCH_SUGGESTION, NO_SUCH_RULE, NO_SUCH_SITE)
            return self._json(404 if missing else 422, {"error": str(e)})

    def _admin(self, path: str, post: bool) -> None:
        if not self._local():
            return self._json(404, {"error": "not found"})
        if path == "/admin/login" and post:
            return self._login()
        if path == "/admin/status":
            st, _labels = container_state(SEARXNG_CONTAINER)
            return self._json(200, {
                "searches": SEARCHES.counts(),
                "searxng": st,
                "images": {"agent": image_present(AGENT_IMAGE),
                           "searxng": image_present(SEARXNG_IMAGE),
                           **{t: image_present(SIDECAR_IMAGES[t]) for t in TIER_NAMES},
                           "vpn": image_present(VPN_IMAGE)},
                "settings": read_settings() is not None,
                "agents": list(AGENTS),
                "token": token_present(),
                "accounts": SEARCHES.account_states(),
                "stealth_browser": stealth_browser(),
                "kb_inbox": KB.inbox_count()})
        if path == "/admin/ensure" and post:
            return self._json(200, {"searxng": ensure_searxng() or "running",
                                    "vpn": ensure_vpn() or "ok"})
        if path == "/admin/vpn" and not post:
            return self._json(200, vpn_status())
        if path == "/admin/vpn/apply" and post:
            ensure_vpn()                # the gateways in line; checks start
            return self._json(200, vpn_status())
        if path.startswith("/admin/vpn/apply/") and post:
            # The exit by its fingerprint (exit_fingerprint): no name in a route.
            fingerprint = path[len("/admin/vpn/apply/"):]
            if not FINGERPRINT_RE.match(fingerprint):
                return self._json(404, {"error": "not found"})
            ensure_vpn(renew=fingerprint)   # that exit set up again; a check of it starts
            return self._json(200, vpn_status())
        if path == "/admin/clear" and post:
            return self._json(200, SEARCHES.clear_ended())
        if path == "/admin/list" and not post:
            return self._json(200, SEARCHES.active())
        if path == "/admin/test" and post:
            return self._test()
        if path in ("/admin/review/submit", "/admin/review/wait") and post:
            return self._review(path[len("/admin/review/"):])
        if path.startswith("/admin/account-ready/") and post:
            aid = path[len("/admin/account-ready/"):]
            if not ACCOUNT_ID_RE.match(aid) or not SEARCHES.account_ready(aid):
                return self._json(404, {"error": NO_SUCH_ACCOUNT})
            return self._json(200, {"id": aid, "state": "ready"})
        if path == "/admin/ask" and post:
            return self._ask()
        if path == "/admin/kb" and not post:
            return self._json(200, KB.overview())
        if path == "/admin/kb/clear" and post:
            try:
                return self._json(200, KB.clear())
            except ToolRefusal as e:
                return self._json(422, {"error": str(e)})
        if path.startswith("/admin/kb/") and post:
            return self._kb(path[len("/admin/kb/"):])
        if path == "/admin/conversations" and not post:
            return self._json(200, SEARCHES.conversations_list())
        if path == "/admin/conversations/clear" and post:
            try:
                return self._json(200, SEARCHES.conversations_clear())
            except ToolRefusal as e:
                return self._json(422, {"error": str(e)})
        if (path.startswith("/admin/conversation/") and path.endswith("/delete")
                and post):
            cid = path[len("/admin/conversation/"):-len("/delete")]
            if not ID_RE.match(cid):
                return self._json(404, {"error": NO_SUCH_CONVERSATION})
            try:
                return self._json(200, SEARCHES.conversation_delete(cid))
            except ToolRefusal as e:
                return self._json(404 if str(e) == NO_SUCH_CONVERSATION else 422,
                                  {"error": str(e)})
        if path.startswith("/admin/conversation/") and not post:
            cid = path[len("/admin/conversation/"):]
            if not ID_RE.match(cid):
                return self._json(404, {"error": NO_SUCH_CONVERSATION})
            try:
                return self._json(200, SEARCHES.conversation(cid))
            except ToolRefusal as e:
                return self._json(404 if str(e) == NO_SUCH_CONVERSATION else 422,
                                  {"error": str(e)})
        for prefix, is_post, act in (("/admin/view/", False, SEARCHES.view),
                                     ("/admin/report/", False, SEARCHES.report),
                                     ("/admin/stop/", True, SEARCHES.stop)):
            if path.startswith(prefix) and post == is_post:
                sid = path[len(prefix):]
                found = act(sid) if ID_RE.match(sid) else None
                if found is None:
                    return self._json(404, {"error": NO_SUCH_SEARCH})
                return self._json(200, found)
        return self._json(404, {"error": "not found"})


def serve() -> None:
    os.makedirs(STATE_DIR, mode=0o755, exist_ok=True)
    SEARCHES.load_conversations()
    KB.load()
    remove_leftovers()
    if container_state(LOGIN_BOX)[0] != "absent":
        docker("rm", "-f", LOGIN_BOX)  # its sockets and agent image belong to the previous boot
    state, _labels = container_state(SEARXNG_CONTAINER)
    if state != "absent":
        docker("rm", "-f", SEARXNG_CONTAINER)        # a fresh one, fresh settings
    # The VPN gateway and its SearXNG, left by an earlier run: removed; the
    # host hands the VPN configuration over again and the ensure that follows
    # sets them up afresh (their settings live only in tmpfs).
    remove_vpn()
    if image_present(SEARXNG_IMAGE):
        problem = ensure_searxng()
        if problem:
            log(f"searxng: {problem}")
    httpd = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    httpd.daemon_threads = True
    log(f"listening on {PORT}")
    httpd.serve_forever()


# --- the host's side doors (docker exec) ------------------------------------------------

def put(name: str) -> int:
    if name not in DELIVERED:
        sys.stderr.write("unknown file\n")
        return 2
    data = sys.stdin.buffer.read(DELIVERY_MAX_BYTES + 1)
    if len(data) > DELIVERY_MAX_BYTES:
        sys.stderr.write("too large\n")
        return 2
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    tmp = os.path.join(RUN_DIR, f".{name}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, os.path.join(RUN_DIR, name))
    return 0


def drop(name: str) -> int:
    if name not in DELIVERED:
        sys.stderr.write("unknown file\n")
        return 2
    try:
        os.unlink(os.path.join(RUN_DIR, name))
    except FileNotFoundError:
        pass
    return 0


# The exit code of `admin` when the service answered with a refusal (its JSON
# error on stdout): no such search for view / report / stop / review-wait, no
# such conversation, or an ask, a review, a delete, a clear or an Agent KB
# request refused (its text in `error`).
ADMIN_REFUSED_EXIT = 3
# Each admin request: its route and whether it is a GET. Those in
# _ADMIN_BODY_MAX send their stdin as the body.
_ADMIN_ROUTES = {"status": ("status", True), "ensure": ("ensure", False),
                 "vpn": ("vpn", True), "vpn-apply": ("vpn/apply", False),
                 "vpn-renew": ("vpn/apply", False),
                 "clear": ("clear", False), "list": ("list", True), "test": ("test", False),
                 "login": ("login", False), "account-ready": ("account-ready", False),
                 "review-submit": ("review/submit", False), "review-wait": ("review/wait", False),
                 "view": ("view", True), "report": ("report", True), "stop": ("stop", False),
                 "ask": ("ask", False), "conversations": ("conversations", True),
                 "conversations-clear": ("conversations/clear", False),
                 "conversation": ("conversation", True),
                 "conversation-delete": ("conversation", False),
                 "kb": ("kb", True), "kb-site": ("kb/site", False),
                 "kb-approve": ("kb/approve", False), "kb-reject": ("kb/reject", False),
                 "kb-rule-edit": ("kb/rule-edit", False),
                 "kb-rule-remove": ("kb/rule-remove", False),
                 "kb-forget": ("kb/forget", False), "kb-clear": ("kb/clear", False)}
# The requests whose body arrives on stdin, with its bound: no site name, id
# or rule text ever rides this command line.
_ADMIN_BODY_MAX = {"login": DELIVERY_MAX_BYTES, "ask": ASK_BODY_MAX_BYTES, "test": DELIVERY_MAX_BYTES,
                   "review-submit": REVIEW_BODY_MAX_BYTES, "review-wait": DELIVERY_MAX_BYTES,
                   **{w: KB_BODY_MAX_BYTES for w in ("kb-site", "kb-approve", "kb-reject",
                                                     "kb-rule-edit", "kb-rule-remove",
                                                     "kb-forget")}}
_ADMIN_WITH_ID = ("view", "report", "stop", "conversation", "conversation-delete")
# What follows the id in a request's route (none for the others).
_ADMIN_ID_SUFFIX = {"conversation-delete": "/delete"}


def admin(what: str, sid: str | None = None) -> int:
    # `vpn-renew` takes an exit's fingerprint (exit_fingerprint: never its
    # name, on this command line) and `account-ready` an account's id where the
    # others take a search's id.
    other = {"vpn-renew": FINGERPRINT_RE, "account-ready": ACCOUNT_ID_RE}
    takes = _ADMIN_WITH_ID + tuple(other)
    if what not in _ADMIN_ROUTES or (what in takes) != (sid is not None) \
            or (sid is not None and not other.get(what, ID_RE).match(sid)):
        sys.stderr.write("unknown admin request\n")
        return 2
    route, get = _ADMIN_ROUTES[what]
    body = b""
    if what in _ADMIN_BODY_MAX:
        cap = _ADMIN_BODY_MAX[what]
        body = sys.stdin.buffer.read(cap + 1)
        if len(body) > cap:
            sys.stderr.write("too large\n")
            return 2
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/admin/{route}"
                                 + (f"/{sid}" if sid else "")
                                 + _ADMIN_ID_SUFFIX.get(what, ""),
                                 method="GET" if get else "POST",
                                 data=None if get else body,
                                 headers={} if get else {"Content-Type": "application/json"})
    timeout = ADMIN_CALL_S + (WAIT_MAX_S if what == "review-wait" else 0)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            sys.stdout.write(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code not in (404, 422):
            sys.stderr.write(f"the search service refused the request (HTTP {e.code})\n")
            return 1
        sys.stdout.write(e.read().decode("utf-8", "replace"))
        return ADMIN_REFUSED_EXIT
    except OSError as e:
        sys.stderr.write(f"the search service does not answer ({type(e).__name__})\n")
        return 1
    return 0


def main(argv: list) -> int:
    if argv == ["serve"]:
        serve()
        return 0
    if len(argv) == 2 and argv[0] == "put":
        return put(argv[1])
    if len(argv) == 2 and argv[0] == "drop":
        return drop(argv[1])
    if argv == ["stealth-browser"]:
        # What the host asks in a container of its own (rscore._search_stealth_held).
        print(json.dumps({"browser": stealth_browser(),
                          "empty": not os.listdir(STEALTH_BROWSER_DIR)}))
        return 0
    if len(argv) in (2, 3) and argv[0] == "admin":
        return admin(*argv[1:])
    sys.stderr.write("usage: service.py serve | put NAME | drop NAME | stealth-browser | admin "
                     "status|ensure|vpn|vpn-apply|clear|list|conversations|"
                     "conversations-clear | admin vpn-renew FINGERPRINT | "
                     "admin account-ready ACCOUNT | "
                     "admin ask|test|review-submit|review-wait|kb-site|kb-approve|kb-reject|"
                     "kb-rule-edit|kb-rule-remove|kb-forget (the body on stdin) | admin kb|kb-clear | "
                     "admin view|report|stop|conversation|conversation-delete ID\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
