"""search — RS's search service: names, pins, settings and pure helpers.

Stdlib only, and it imports nothing from RS (rscore and mcp_servers import it;
the reverse would be circular). RS runs ONE search service for the whole
installation, which the browser shows as the runner (Services → Runner):
security reviews run in it too. It is made of:

  - ``rs-search``, a container of the inner-Docker image projects use
    (rs-sandbox-dind) plus the service program (container/search/). Its inner
    Docker keeps its images on ``rs-search-docker`` (a named volume or a
    folder: places), so the search images are staged into it once (at Turn
    on, and again only when the host's image changes) and survive a restart
    and a re-create; the operator's Quick Search conversations live on
    ``rs-search-conversations`` and the stealth browser, once downloaded, on
    ``rs-search-stealth-browser``, both kept the same way;
  - on ``rs-search-net``, its own ``--internal`` network with RS's router on
    it: the route out is injected after every start and the router holds a
    locked project's rules for its range (TCP 80/443, DNS to the configured
    resolvers) — the fail-closed egress shape of the servers RS runs. Made
    through rscore.network_create_args like theirs (its egress goes through
    the router, so the operator's `rsn` host rule applies to it);
  - on ``rs-search-front``, an ``--internal`` network shared ONLY with the
    MCP gateway (rs-mcpgw), which reaches the service there by name. Made by
    name, like Aldine's networks. Never on rs-sandbox: the service has no
    login of its own, and it believes the caller identity the gateway hands
    it.

Each search runs inside the service's inner Docker in containers made for it
alone (container/search/service.py). The service is offered to agents as the
MCP gateway server ``search`` and, while the VPN version is on and at least
one VPN exit is stored, as a second server ``search-vpn`` (the same tools at
a second path, whose searches reach sites only through the VPN's exits, the
first one first), both only while search is switched on; each is wired
to projects on its own. The gateway passes the caller's project and consumer
on to these two (CALLER_HEADER) and to no other server.

Host state lives in ``services/search/`` of the data folder (never mounted into a
container): the "on" record, the searcher's settings, the operator's
provider API keys for the scholarly databases (0600) and the VPN's exits
(0600, an ordered list of named WireGuard configurations: they hold the
tunnels' private keys). What a search agent signs in with, the Claude token
and pi's API keys, comes from the operator's accounts (cli/accounts.py). The
settings, the token, both kinds of keys and (while the VPN version is on) the
exits reach the service over a `docker exec` stdin, into a tmpfs only root in
the service reads, at every start and at every change; each exit's
configuration goes on from there only to that exit's VPN gateway, over stdin
again. A pi login stays in a separate container on the runner; its agents
get only a private socket for model calls.

The lifecycle (on / off / status / resume at `research start`) lives in
rscore; this module decides names, the container's exact shape, and the
contents of the files.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import paths
import places

# --- names -------------------------------------------------------------------

SERVICE_CONTAINER = "rs-search"
# Built from this tree on rs-sandbox-dind (container/search/Dockerfile.service)
# at Turn on and at every `research start` (cached: seconds): the host's wiring
# code and the service program are one version.
SERVICE_IMAGE = "rs-search:latest"
# The search agent's image (container/search/Dockerfile.agent), built on the
# host beside the service image and staged into the service's inner Docker.
AGENT_IMAGE = "rs-search-agent:latest"
# The two browser tiers' sidecar images (container/search/Dockerfile.browser,
# Dockerfile.stealth), built and staged the same way: a search whose searcher
# has a tier on runs one container of that image beside its agent.
BROWSER_IMAGE = "rs-search-browser:latest"
STEALTH_IMAGE = "rs-search-stealth:latest"
# The stealth image holds no browser: this program in it downloads the pinned one
# into the folder mounted at STEALTH_CACHE_DIR (Dockerfile.stealth
# XDG_CACHE_HOME, service.py SIDECAR_BROWSER — MIRRORS). RS runs it once, in a
# container of this name on the host's Docker.
STEALTH_FETCH = "/opt/rs-search-stealth/fetch-browser.py"
STEALTH_CACHE_DIR = "/opt/camoufox-cache"
STEALTH_FETCH_CONTAINER = "rs-search-stealth-fetch"
# What the operator is told the download's size is: 158.0.1-beta.41 is
# 1,303,577,033 bytes to fetch. A new CAMOUFOX_BROWSER_VERSION of another size
# changes it.
STEALTH_BROWSER_SIZE = "1.3 GB"
# The VPN gateway's image (container/search/Dockerfile.vpn: WireGuard's tools,
# iproute2 and iptables on Alpine), built and staged the same way. The service
# runs one container of it per stored exit while the VPN version is on (the
# gateways VPN searches route through).
VPN_IMAGE = "rs-search-vpn:latest"
# Every search image the host builds from this tree, in build order (their
# Dockerfiles are in rs-images.json); the service image is first (the others
# are staged into it).
SEARCH_IMAGES = (SERVICE_IMAGE, AGENT_IMAGE, BROWSER_IMAGE, STEALTH_IMAGE, VPN_IMAGE)
# The built images staged into the service's inner Docker under the same names.
STAGED_BUILT_IMAGES = (AGENT_IMAGE, BROWSER_IMAGE, STEALTH_IMAGE, VPN_IMAGE)
# The service's inner Docker store (images, search volumes): kept at Turn off,
# so turning the service on again does not stage the images again.
DOCKER_VOLUME = "rs-search-docker"
SERVICE_DOCKER_DIR = "/var/lib/docker"
# The operator's conversations (the Search page's Quick Search), one file the
# service alone writes, on a volume of their own mounted at this path in the
# service container (container/search/service.py CONVERSATIONS_DIR — MIRROR).
# Made by RS with OWNER_LABEL before the container that mounts it, and kept at
# Turn off like DOCKER_VOLUME, so the conversations outlive a restart and a
# re-create of the service.
CONVERSATIONS_VOLUME = "rs-search-conversations"
SERVICE_CONVERSATIONS_DIR = "/var/lib/rs-search-conversations"
# The stealth browser's download, mounted read-only at this path in the service
# container (container/search/service.py STEALTH_BROWSER_DIR — MIRROR), which
# gives it to each stealth sidecar. Made like CONVERSATIONS_VOLUME and kept at
# Turn off; it can be downloaded again, so no backup holds it.
STEALTH_BROWSER_VOLUME = "rs-search-stealth-browser"
SERVICE_STEALTH_BROWSER_DIR = "/var/lib/rs-search-stealth-browser"
EGRESS_NETWORK = "rs-search-net"
FRONT_NETWORK = "rs-search-front"
# Every network and the container carry this label; a thing of one of these
# names without it is not RS's and is refused, never used or removed.
OWNER_LABEL = "research.search"
OWNER_VALUE = "1"
# What the running container was made from (a container whose labels differ
# from the installation's is re-created at the next Turn on or start).
SEARXNG_LABEL = "research.search.searxng"
IMAGE_LABEL = "research.search.image"          # the service image's content identity

# The caller-facing server (the MCP endpoint and the file route below it):
# normal searches at MCP_PATH, VPN searches at MCP_VPN_PATH (service.py —
# MIRRORS).
SERVICE_PORT = 8080
MCP_PATH = "/mcp"
MCP_VPN_PATH = "/mcp-vpn"

# The MCP gateway entry RS keeps for it (an ordinary entry of the server list;
# RS recognises its own by the address, as it does Aldine's).
MCP_SERVER_NAME = "search"
MCP_URL = f"http://{SERVICE_CONTAINER}:{SERVICE_PORT}{MCP_PATH}"
MCP_DESCRIPTION = ("RS's search service: hand over a question, collect a "
                   "written answer with its sources and files")
# The VPN version's entry: listed while search is switched on (MCP_SERVER_NAME
# is on the list), the VPN version is
# ticked and at least one exit is stored; taken off when any of the three
# stops holding.
MCP_VPN_SERVER_NAME = "search-vpn"
MCP_VPN_URL = f"http://{SERVICE_CONTAINER}:{SERVICE_PORT}{MCP_VPN_PATH}"
MCP_VPN_DESCRIPTION = ("RS's search service through a VPN: the same as search, with "
                       "every site reached from the VPN's address")
# RS's own entries, each at exactly its address.
RS_ENTRIES = {MCP_SERVER_NAME: (MCP_URL, MCP_DESCRIPTION),
              MCP_VPN_SERVER_NAME: (MCP_VPN_URL, MCP_VPN_DESCRIPTION)}
# The gateway sets this header (`<project>/<consumer>`) on requests to an
# entry the rendered list marks with PASS_CALLER_KEY, strips it from every
# caller's request to every server, and sends it to no other server. MIRROR
# of container/mcp-gateway/gateway.py CALLER_HEADER / PASS_CALLER_KEY (the
# gateway image carries no cli/).
CALLER_HEADER = "X-RS-Caller"
PASS_CALLER_KEY = "pass_caller"

# Where the service container reads what the host hands it (a tmpfs only root
# reads; see container/search/service.py RUN_DIR — MIRROR).
SERVICE_RUN_DIR = "/run/rs-search"
SETTINGS_FILE_NAME = "settings.json"
# The operator's accounts as the service is handed them, without a credential
# (service.py ACCOUNTS_PATH — MIRROR): accounts.service_record.
ACCOUNTS_FILE_NAME = "accounts.json"
# The long-lived Claude token as the service is handed it (service.py
# TOKEN_PATH — MIRROR): an env file of one line (token_line), which reaches
# each search agent through `docker run --env-file`, never a command line.
TOKEN_FILE_NAME = "claude.env"
# The VPN's exits as the service is handed them (service.py VPN_PATH —
# MIRROR): over stdin into the same tmpfs, and from there each exit's
# configuration only to its own gateway container, over stdin again.
VPN_FILE_NAME = "vpn.json"
# The provider API keys as the service is handed them (service.py
# PROVIDERS_PATH — MIRROR): an env file of one line, PROVIDERS_ENV, which the
# service gives each search's plain tier through `docker run --env-file`.
PROVIDERS_FILE_NAME = "provider-keys.env"
# The API keys of pi's model providers as the service is handed them
# (service.py PI_KEYS_PATH — MIRROR): pi_keys_record.
PI_KEYS_FILE_NAME = "pi-keys.json"
# The host's agent bundles, read-only, so each search agent runs the Claude
# Code or pi the operator pulled (a MIRROR of service.py AGENT_DIST).
SERVICE_AGENT_DIST = "/opt/agent-dist"

# The inner image names the service runs (handed to it in its environment).
INNER_SEARXNG_REPO = "rs-search-searxng"

# --- SearXNG pins ----------------------------------------------------------------

SEARXNG_REPO = "searxng/searxng"
SEARXNG_VERSION_KEY = "SEARXNG_VERSION"
SEARXNG_DIGEST_KEY = "SEARXNG_DIGEST"
# SearXNG versions are a date and a commit (2026.11.23-a7163d091): the value
# becomes an image tag and a container label.
_SEARXNG_VERSION_RE = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}-[0-9a-f]{7,40}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# --- the browser sidecars' pins ------------------------------------------------------
# Build args of Dockerfile.browser and Dockerfile.stealth (the keys are their
# ARG names). Each value goes into a package specifier or a download name, so
# it is exactly a version: digits and dots, and for camoufox's browser build
# its release suffix (158.0.1-beta.41) and its download's sha256.
_DOTTED_RE = re.compile(r"^\d+(\.\d+){1,3}$")
_CAMOUFOX_BROWSER_RE = re.compile(r"^\d+(\.\d+){1,3}-[a-z]+\.\d+$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
# An Alpine package's version with its release (1.0.20210914-r4): the VPN
# gateway's packages are installed as `name=version`.
_APK_VERSION_RE = re.compile(r"^\d+(\.\d+){1,3}-r\d+$")
SIDECAR_PIN_KEYS = (
    ("NODE_VERSION", _DOTTED_RE, "not a Node version"),
    ("SEARCH_PLAYWRIGHT_MCP_VERSION", _DOTTED_RE, "not a Playwright tool server version"),
    ("SEARCH_PLAYWRIGHT_PY_VERSION", _DOTTED_RE, "not a Playwright version"),
    ("CAMOUFOX_VERSION", _DOTTED_RE, "not a camoufox version"),
    ("CAMOUFOX_BROWSER_VERSION", _CAMOUFOX_BROWSER_RE, "not a camoufox browser version"),
    ("CAMOUFOX_BROWSER_SHA256", _SHA256_HEX_RE, "not a sha256 checksum"),
    # The VPN gateway (Dockerfile.vpn): its Alpine base and its three packages.
    ("SEARCH_VPN_ALPINE_VERSION", _DOTTED_RE, "not an Alpine version"),
    ("SEARCH_VPN_WIREGUARD_TOOLS_VERSION", _APK_VERSION_RE, "not an Alpine package version"),
    ("SEARCH_VPN_IPROUTE2_VERSION", _APK_VERSION_RE, "not an Alpine package version"),
    ("SEARCH_VPN_IPTABLES_VERSION", _APK_VERSION_RE, "not an Alpine package version"),
)
_PIN_BAD = ("the runner's version setting ({key}) is {what}; under "
            "Host → Software, Use repo version on its row puts the value this "
            "installation ships back")

# --- host state ----------------------------------------------------------------

# paths.search_on_file: present = the operator turned the service on.
# `research start` resumes it only then — never creates it on its own.
# paths.search_vpn_file: the VPN's exits, an ordered list of named WireGuard
# configurations, each normalized by RS from the provider's file or the fields
# typed by hand, with its VPN server's address resolved once at save (0600: they
# hold the tunnels' private keys). Handed to the service over stdin, never
# mounted, never on a command line.
# paths.search_provider_keys_file: the operator's provider API keys ({"version",
# "keys": {provider id: key}}, 0600): handed to the service over stdin, never
# mounted, never on a command line, never in an answer.

# --- the searcher ------------------------------------------------------------------

SETTINGS_VERSION = 1
# A searcher's name: what a caller names in its submit. The server-name rule
# (a lowercase letter, then lowercase letters, digits and dashes).
SEARCHER_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
DEFAULT_SEARCHER_NAME = "general"
# The account searches sign in with, by its id (accounts.account_id — MIRROR);
# its harness is the agent they run on.
DEFAULT_ACCOUNT = "claude-anthropic-oauth"
# The agents a searcher can run on (service.py AGENTS — MIRROR), and the one of
# a searcher saved before it named any.
AGENTS = ("claude", "pi")
DEFAULT_AGENT = "claude"
# Sonnet at high effort: the setting RS's other helper that searches the web
# (the surveyor) ships with, measured adequate for a literature survey and
# several times cheaper than Opus at the same effort.
DEFAULT_MODEL = "sonnet"
DEFAULT_EFFORT = "high"
# How many searches run at once on a new account (the rest wait their turn, in
# order).
#   - The searches of an account share its rate limit, and every search
#     leaves from the host's one address, where SearXNG's engines suspend a
#     caller that asks too often (measured: arXiv answered "too many requests"
#     from the first query; Semantic Scholar degraded after six).
#   - At 1 a single long search (a deep literature question at high effort
#     runs for many minutes) holds every other caller's question back, and
#     two agents of one project asking at once wait on each other.
#   - At 20 (ten times 2) the engines' suspensions and the account's rate
#     limit become what every search hits, and each search agent is a Claude
#     Code process (hundreds of MB) on the operator's machine.
# Two lets two callers' questions run side by side; the operator raises it on
# Services → Accounts for a busier installation.
DEFAULT_AT_ONCE = 2
# The highest value the page accepts. Each running search holds one network
# of the service's inner Docker, whose address pool has 256 (the inner
# daemon's 10.201.0.0/16 in /24 slices); past a few dozen at once the shared
# rate limit and the engines' suspensions bound the work anyway. 32 keeps
# well inside the pool with every search of the queue holding its network.
MAX_AT_ONCE = 32
# How many ended searches the Search page's "Recent searches" list keeps. The
# list lives in the search service's memory only (a restart of the service
# clears it), newest first; 0 keeps none.
#   - 20 is a few days of a small lab's questions, or one busy afternoon: enough
#     to see what was asked lately and how each search ended, short enough to
#     read without scrolling far under the live table.
#   - The list rides every 5-second read of the live table, so its size is paid
#     on every read: one row (project, consumer, the question cut at 200
#     characters, searcher, state, the reason cut at 200, ended_at, ran_s,
#     tokens) is about 500 bytes, and 100 rows (RECENT_MAX) are about 50 KB,
#     which stays inside the 64 KiB the broker keeps its own replies to. Ten
#     times that would make every read of the page a half-megabyte transfer for
#     rows nobody scrolls to.
DEFAULT_RECENT = 20
RECENT_MAX = 100
# How often a VPN search tries one site (counted by the page's host name)
# through each of its exits before it reports the site blocked. The exits are
# there to get past the limits a site keeps per address, so a repeated try goes
# through another exit; the maintainer's default: one try on each. It is said
# to the searcher in its instructions only (prose: nothing counts or refuses
# in the service), and has no upper bound.
DEFAULT_TRIES_PER_EXIT = 1
# Unpaywall requires an email address and Crossref's polite pool asks for
# one. When the operator leaves the contact empty, the requests carry this
# generic address (a reserved documentation domain: no person behind it).
GENERIC_CONTACT = "user@example.org"
_CONTACT_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
# The browser tiers a searcher may use, each on or off: the headless browser
# (Playwright's tool server with Chromium) and the stealth browser (camoufox).
# The searcher tries them only after the plain tier failed. The stealth browser
# is off by default, because switching it on downloads it
# (STEALTH_BROWSER_SIZE). A settings file saved before the setting existed
# reads as the defaults (service.py DEFAULT_TIERS — MIRROR).
TIER_NAMES = ("browser", "stealth")
# The kinds of file a search may hand over to the agent that asked, each on or
# off (service.py FILE_KINDS — MIRROR). A kind that is on is handed over
# exactly as the network returned it. PDF only by default, the maintainer's
# choice; a settings file saved before the setting existed reads as that.
FILE_KINDS = ("pdf", "html", "text", "json", "xml", "csv", "other")


class SearchError(Exception):
    """A refusal whose text is safe to show in the browser: it names a setting
    or a page, never a host path, a host command or a secret."""


# --- pins ----------------------------------------------------------------------

def pins_from(versions: dict[str, str]) -> dict[str, str]:
    """{searxng_version, searxng_digest} and, under their own key names, the
    browser sidecars' build pins (SIDECAR_PIN_KEYS), from the effective
    version pins, each checked. SearchError naming the key on a missing or
    malformed one."""
    out = {}
    for key, field_name, rx, what in (
            (SEARXNG_VERSION_KEY, "searxng_version", _SEARXNG_VERSION_RE,
             "not a SearXNG version"),
            (SEARXNG_DIGEST_KEY, "searxng_digest", _DIGEST_RE, "not an image digest"),
            *((k, k, rx_, w) for k, rx_, w in SIDECAR_PIN_KEYS)):
        value = versions.get(key, "")
        if not value:
            raise SearchError(_PIN_BAD.format(key=key, what="missing"))
        if not rx.match(value):
            raise SearchError(_PIN_BAD.format(key=key, what=what))
        out[field_name] = value
    return out


def searxng_image(pins: dict[str, str]) -> str:
    """The SearXNG image by digest: a re-pointed tag is never used."""
    return f"{SEARXNG_REPO}@{pins['searxng_digest']}"


def inner_searxng_image(pins: dict[str, str]) -> str:
    """The name the service's inner Docker knows the pinned SearXNG by."""
    return f"{INNER_SEARXNG_REPO}:{pins['searxng_version']}"


# --- docker argv ----------------------------------------------------------

def owner_labels() -> list[str]:
    return ["--label", f"{OWNER_LABEL}={OWNER_VALUE}"]


def egress_network_create_argv(base: list[str]) -> list[str]:
    """`base` is rscore.network_create_args(EGRESS_NETWORK) (the RS bridge
    naming). `--internal`: no route out at all until RS injects one through
    the router, so a service that (re)started before RS did reaches nothing."""
    assert base[:3] == ["docker", "network", "create"] and base[-1] == EGRESS_NETWORK
    return base[:3] + ["--internal"] + owner_labels() + base[3:]


def front_network_create_argv() -> list[str]:
    """The gateway's way in. `--internal` (nothing leaves by it), by name."""
    return ["docker", "network", "create", "--internal"] + owner_labels() + [FRONT_NETWORK]


def service_run_argv(*, dind_mode: str, dns: list[str], pins: dict[str, str],
                     image_content: str, agent_dist_dir: Path, pids_limit: int) -> list[str]:
    """The service container. Its inner Docker runs privileged where the host
    has no sysbox (as a project's does); its store is kept (places); the
    entrypoint of the dind image needs a /workspace, which is a tmpfs here
    (nothing of the service lives there). Restart policy `no` on purpose:
    `research start` brings it back and re-injects its route, so it can never
    come up with a route nobody set. The token and the settings are NOT on
    this command line: they arrive later over stdin."""
    argv = ["docker", "run", "-d",
            "--name", SERVICE_CONTAINER,
            "--hostname", SERVICE_CONTAINER,
            "--network", EGRESS_NETWORK,
            "--network", FRONT_NETWORK,
            "--restart", "no"]
    argv += owner_labels()
    argv += ["--label", f"{SEARXNG_LABEL}={pins['searxng_version']}",
             "--label", f"{IMAGE_LABEL}={image_content}"]
    if dind_mode == "sysbox":
        argv += ["--runtime=sysbox-runc"]
    else:
        # Its own cgroup namespace, as a project's: the dind entrypoint moves
        # the processes of the root cgroup it sees, never the host's.
        argv += ["--privileged", "--cgroupns", "private"]
    argv += [*places.mount(DOCKER_VOLUME, SERVICE_DOCKER_DIR),
             *places.mount(CONVERSATIONS_VOLUME, SERVICE_CONVERSATIONS_DIR),
             *places.mount(STEALTH_BROWSER_VOLUME, SERVICE_STEALTH_BROWSER_DIR,
                           read_only=True),
             "--tmpfs", "/workspace",
             # A fresh /run at every boot: a stop kills the inner Docker
             # without a clean shutdown, and a pid file it left there can
             # name a process of the next boot, which stops the daemon from
             # starting after a `docker start`.
             "--tmpfs", "/run:rw,exec,mode=755",
             "--tmpfs", f"{SERVICE_RUN_DIR}:mode=0700",
             "-v", f"{agent_dist_dir}:{SERVICE_AGENT_DIST}:ro",
             "-e", "DOCKER_DIND=true",
             "-e", f"RS_SEARCH_AGENT_IMAGE={AGENT_IMAGE}",
             "-e", f"RS_SEARCH_BROWSER_IMAGE={BROWSER_IMAGE}",
             "-e", f"RS_SEARCH_STEALTH_IMAGE={STEALTH_IMAGE}",
             "-e", f"RS_SEARCH_VPN_IMAGE={VPN_IMAGE}",
             "-e", f"RS_SEARCH_SEARXNG_IMAGE={inner_searxng_image(pins)}",
             f"--pids-limit={pids_limit}"]
    for s in dns:
        argv += ["--dns", s]
    if dns:
        # Not the host's search domain, which Docker copies in otherwise.
        argv += ["--dns-search", "."]
        # The inner daemon resolves through the same resolvers (the dind
        # entrypoint starts `dockerd --dns <each>` from this), the only ones
        # the locked router rules admit.
        argv += ["-e", f"RS_SANDBOX_DNS={','.join(dns)}"]
    argv.append(SERVICE_IMAGE)
    return argv


# --- the MCP gateway entry (pure) --------------------------------------------------

CONFLICT_TEXT = (
    "the MCP server list already has a server named {name} at another address, "
    "so the search service cannot be added under that name; rename or remove "
    "that server under Services → MCP and switch search on again "
    "under Services → Search")
CONFLICT_VPN_TEXT = (
    "the MCP server list already has a server named {name} at another address, "
    "so the VPN version of the search service cannot be added under that name; "
    "rename or remove that server under Services → MCP and try again")


def conflict_text(name: str) -> str:
    return (CONFLICT_VPN_TEXT if name == MCP_VPN_SERVER_NAME else CONFLICT_TEXT).format(
        name=name)


def is_rs_entry(name: str, entry: Any) -> bool:
    """Whether (name, entry) of the server list is one of RS's own search
    entries: `search` or `search-vpn`, an address entry (not a server RS
    runs) at exactly that name's address."""
    return (name in RS_ENTRIES and isinstance(entry, dict)
            and "run" not in entry and entry.get("url") == RS_ENTRIES[name][0])


def gateway_entry_conflict(data: dict[str, Any], name: str = MCP_SERVER_NAME) -> bool:
    """True when the list holds an entry of that name (`search` or
    `search-vpn`) that is not RS's."""
    entry = data["servers"].get(name)
    return entry is not None and not is_rs_entry(name, entry)


def apply_gateway_entry(data: dict[str, Any], name: str = MCP_SERVER_NAME) -> None:
    """Put RS's entry of that name into a loaded server list (in place). RS's
    own entry is kept as it is; any other of that name is a conflict
    (SearchError) and the list is left untouched."""
    if gateway_entry_conflict(data, name):
        raise SearchError(conflict_text(name))
    url, description = RS_ENTRIES[name]
    data["servers"].setdefault(name, {"url": url, "description": description})


# --- settings (pure) -----------------------------------------------------------------

def default_tiers() -> dict[str, bool]:
    return {t: t == "browser" for t in TIER_NAMES}


def default_file_kinds() -> dict[str, bool]:
    return {k: k == "pdf" for k in FILE_KINDS}


def default_settings() -> dict[str, Any]:
    return {"version": SETTINGS_VERSION,
            "searcher": {"name": DEFAULT_SEARCHER_NAME, "account": DEFAULT_ACCOUNT,
                         "model": DEFAULT_MODEL, "effort": DEFAULT_EFFORT,
                         "tiers": default_tiers()},
            "contact": "", "recent": DEFAULT_RECENT, "sidebar": False, "vpn": False,
            "tries_per_exit": DEFAULT_TRIES_PER_EXIT,
            "file_kinds": default_file_kinds()}


def tiers_problem(value: Any) -> str | None:
    if not isinstance(value, dict) or set(value) != set(TIER_NAMES) \
            or not all(isinstance(value[t], bool) for t in TIER_NAMES):
        return ("the searcher's browser tiers are two switches, browser and "
                "stealth, each on or off, and nothing else")
    return None


def file_kinds_problem(value: Any) -> str | None:
    if not isinstance(value, dict) or set(value) != set(FILE_KINDS) \
            or not all(isinstance(value[k], bool) for k in FILE_KINDS):
        return ("the kinds of file handed to agents are the switches "
                f"{', '.join(FILE_KINDS)}, each on or off, and nothing else")
    return None


def searcher_name_problem(name: Any) -> str | None:
    if not isinstance(name, str) or not SEARCHER_NAME_RE.match(name):
        return ("a searcher's name starts with a lowercase letter and holds only "
                "lowercase letters, digits and dashes")
    return None


def recent_problem(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 0 <= value <= RECENT_MAX:
        return f"recent searches kept is a whole number from 0 to {RECENT_MAX}"
    return None


def sidebar_problem(value: Any) -> str | None:
    if not isinstance(value, bool):
        return "showing Search in the sidebar is either on or off"
    return None


def vpn_problem(value: Any) -> str | None:
    if not isinstance(value, bool):
        return "the VPN version of the search service is either on or off"
    return None


def tries_per_exit_problem(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return "the tries per exit on one site is a whole number of at least 1"
    return None


# The characters an exit's name never holds: the controls (C0, DEL and C1, a
# line break and a tab among them) and Unicode's line and paragraph
# separators, which would break the one-line places the name is written in (a
# log line, a docker label read back line by line, the searcher's
# instructions). The search service's record reader applies the same rule
# (service.py _EXIT_NAME_REFUSED, which holds the lone surrogate as well —
# MIRROR).
_EXIT_NAME_REFUSED = ("Cc", "Zl", "Zp")


def exit_name_problem(name: Any) -> str | None:
    """An exit's name is any text the operator chooses (the exit is known by
    it, exactly as given), not empty and on one line. Nothing on the search
    service is named after it: exit_fingerprint names its gateway."""
    if not isinstance(name, str) or not name:
        return "an exit needs a name"
    if any(unicodedata.category(c) in _EXIT_NAME_REFUSED for c in name):
        return ("an exit's name holds no line break, tab or other control "
                "character")
    # A lone surrogate (JSON can carry one) is no character: it has no UTF-8
    # form to fingerprint or to write.
    if any(unicodedata.category(c) == "Cs" for c in name):
        return "an exit's name holds a character that is not text"
    return None


def exit_fingerprint(name: str) -> str:
    """The exit's name as the search service's names and command lines carry
    it: the SHA-256 of its UTF-8 bytes, in hex (service.py exit_fingerprint —
    MIRROR)."""
    return hashlib.sha256(name.encode("utf-8")).hexdigest()


def contact_problem(value: Any) -> str | None:
    if not isinstance(value, str):
        return "the contact address must be text"
    if value and not _CONTACT_RE.match(value):
        return ("the contact address must be one email address (or empty, for "
                "RS's generic one)")
    return None


def _with_account(s: Any, account_for) -> Any:
    """A searcher saved by an earlier RS as the one it means now: without the
    number of searches at once it held (an account has its own), and, saved
    before it named an account (it names an agent, with a model and level for
    each), with that account. Any other unchanged."""
    if not isinstance(s, dict):
        return s
    s = {k: v for k, v in s.items() if k != "at_once"}
    if set(s) - {"tiers", "agent", "pi_model", "pi_thinking"} != {"name", "model", "effort"} \
            or s.get("agent", DEFAULT_AGENT) not in AGENTS \
            or not isinstance(s.get("pi_model", ""), str):
        return s
    agent = s.get("agent", DEFAULT_AGENT)
    model, effort = ((s.get("pi_model", ""), s.get("pi_thinking", "")) if agent == "pi"
                     else (s["model"], s["effort"]))
    return {**{k: s[k] for k in ("name", "tiers") if k in s},
            "account": account_for(agent, model), "model": model, "effort": effort}


def settings_problem(data: Any, choice_problem) -> str | None:
    """Why `data` is not a valid settings record, or None.
    `choice_problem(account, model, effort)` is the rule of a setting that names
    an account (rscore passes it in: this module imports neither the catalog nor
    the accounts). A record without `recent`, `sidebar`, `vpn`,
    `tries_per_exit` or `file_kinds`, or a searcher without `tiers`, is valid:
    it was saved before that setting existed (read_settings fills the
    default)."""
    if not isinstance(data, dict) \
            or set(data) - {"recent", "sidebar", "vpn", "tries_per_exit", "file_kinds"} \
            != {"version", "searcher", "contact"}:
        return "it does not have the expected shape"
    if data["version"] != SETTINGS_VERSION or isinstance(data["version"], bool):
        return "it was written by another version of RS"
    s = data["searcher"]
    if not isinstance(s, dict) or set(s) - {"tiers"} \
            != {"name", "account", "model", "effort"}:
        return "its searcher does not have the expected shape"
    for problem in (searcher_name_problem(s["name"]),
                    tiers_problem(s["tiers"]) if "tiers" in s else None,
                    contact_problem(data["contact"]),
                    recent_problem(data["recent"]) if "recent" in data else None,
                    sidebar_problem(data["sidebar"]) if "sidebar" in data else None,
                    vpn_problem(data["vpn"]) if "vpn" in data else None,
                    tries_per_exit_problem(data["tries_per_exit"])
                    if "tries_per_exit" in data else None,
                    file_kinds_problem(data["file_kinds"]) if "file_kinds" in data else None):
        if problem:
            return problem
    return choice_problem(s["account"], s["model"], s["effort"])


SETTINGS_DAMAGED = ("the search settings kept on the host cannot be used ({why}); "
                    "save the searcher again on the Search page to replace them")


def read_settings(choice_problem, account_for, path: Path | None = None) -> dict[str, Any]:
    """The settings (the defaults when none were saved); `choice_problem` as in
    settings_problem, and `account_for(agent, model)` the id of the account a
    searcher saved before it named one signs in with. SearchError when the file
    is there but unreadable or not one RS wrote."""
    path = paths.search_settings_file() if path is None else path
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return default_settings()
    except OSError as e:
        raise SearchError(SETTINGS_DAMAGED.format(
            why=f"it cannot be read: {e.strerror or 'read failed'}")) from None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise SearchError(SETTINGS_DAMAGED.format(why="it is not valid JSON")) from None
    if isinstance(data, dict) and "searcher" in data:
        data["searcher"] = _with_account(data["searcher"], account_for)
        # What an earlier RS saved in place of the tries per exit: how many
        # exits a search tried on one site. It says nothing about the tries.
        data.pop("exits_per_site", None)
    problem = settings_problem(data, choice_problem)
    if problem:
        raise SearchError(SETTINGS_DAMAGED.format(why=problem))
    data.setdefault("recent", DEFAULT_RECENT)       # saved before the setting existed
    data.setdefault("sidebar", False)               # likewise
    data.setdefault("vpn", False)                   # likewise
    data.setdefault("tries_per_exit", DEFAULT_TRIES_PER_EXIT)     # likewise
    data.setdefault("file_kinds", default_file_kinds())           # likewise
    data["searcher"].setdefault("tiers", default_tiers())     # likewise
    return data


def service_settings(data: dict[str, Any], agent: str) -> dict[str, Any]:
    """What the service is handed: the settings with the contact filled, whether
    the VPN version is on, how often a VPN search tries one site through each exit
    and which kinds of file a search hands over. The searcher goes in the form the
    service reads: the `agent` (the harness of its account), with `model` and
    `effort` Claude's and `pi_model` and `pi_thinking` pi's, the other agent's
    empty."""
    s = data["searcher"]
    chosen, none = (s["model"], s["effort"]), ("", "")
    model, effort = none if agent == "pi" else chosen
    pi_model, pi_thinking = chosen if agent == "pi" else none
    return {"version": SETTINGS_VERSION,
            "searcher": {"name": s["name"], "agent": agent, "model": model, "effort": effort,
                         "pi_model": pi_model, "pi_thinking": pi_thinking,
                         "account_kind": s["account"].rpartition("-")[2],
                         "tiers": dict(s["tiers"])},
            "contact": data["contact"] or GENERIC_CONTACT, "recent": data["recent"],
            "vpn": data["vpn"], "tries_per_exit": data["tries_per_exit"],
            "file_kinds": dict(data["file_kinds"])}


# --- host files ------------------------------------------------------------------

def _write_atomic(target: Path, text: str) -> None:
    """Write through a fresh 0600 temp + rename (never opens an existing name)."""
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_settings(data: dict[str, Any], path: Path | None = None) -> None:
    """Raises OSError (the caller words it)."""
    _write_atomic(paths.search_settings_file() if path is None else path,
                  json.dumps(data, indent=2, sort_keys=True) + "\n")


TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"


def token_line(token: str) -> str:
    """The Claude token as the service is handed it."""
    return f"{TOKEN_ENV}={token}\n"


# --- provider API keys ---------------------------------------------------------------
# The scholarly APIs a search's plain tier calls (or fetches pages from) that
# give ANY user a free key at once, with no affiliation, subscription or
# review: a key lifts the small budget a provider shares between every
# keyless caller on one address. THE ONE LIST: the host hands the parts the
# plain tier needs (hosts, where the key goes, the name) to the service with
# the keys (provider_keys_env), so service.py and agent/tools.py carry no
# copy of it. Each provider: its id (what the CLI and the page name), its
# display name, the hosts it serves (the key goes to these only, over https
# only), where its key goes ("query": a query parameter; "header": a request
# header) and that parameter's or header's name, and the page where a user
# gets a key. `paths`, when set, limits the key to addresses whose path starts
# with one of them: Springer Nature serves several APIs from one host and
# issues a separate key for each, so each Springer row's `paths` limits its
# key to its own API. `about`, when set, is what the searcher is told of the
# provider beyond its name and addresses (service.py keys_note): what its
# free plan allows. Measured 2026-11-30: OpenAlex and NCBI document the query
# parameter `api_key`; Springer Nature's Meta and Open Access APIs refuse a
# key sent as a header (the refusal asks for "a valid API key ... included in
# the request URL"), so their keys go in the URL. `check` is the address a key
# is tried on before it is stored (check_provider_key: one GET with the key
# added where `where`/`field` say; measured 2026-12-01: 200 with a valid key,
# 400/401 with a wrong one, under 1 s).
PROVIDERS = (
    {"id": "openalex", "name": "OpenAlex", "hosts": ("api.openalex.org",),
     "where": "query", "field": "api_key",
     "check": "https://api.openalex.org/works?per_page=1&select=id",
     "key_page": "https://help.openalex.org/api/authentication/"},
    {"id": "ncbi", "name": "NCBI E-utilities (PubMed)", "hosts": ("eutils.ncbi.nlm.nih.gov",),
     "where": "query", "field": "api_key",
     "check": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/einfo.fcgi?db=pubmed&retmode=json",
     "key_page": "https://account.ncbi.nlm.nih.gov/settings/"},
    {"id": "springer-meta", "name": "Springer Nature Meta API",
     "hosts": ("api.springernature.com",), "paths": ("/meta/", "/metadata/"),
     "where": "query", "field": "api_key", "key_page": "https://dev.springernature.com",
     "check": "https://api.springernature.com/meta/v2/json?q=organoid&p=1",
     "about": ("`GET https://api.springernature.com/meta/v2/json?q=<query>&p=<results>"
               "&s=<first result, from 1>` returns metadata with abstracts for Springer "
               "Nature articles, chapters and protocols (it has abstracts for many "
               "Springer items OpenAlex lacks them for). On this free key, q takes plain "
               "words, keyword:, type:, onlinedatefrom: (a date, YYYY-MM-DD) and doi: "
               "(several DOIs joined with OR in one call), and p is at most 25. year:, "
               "subject:, openaccess:, title:, sort: and p above 25 are premium: an HTTP "
               "403 whose message says \"premium feature\" means drop that filter and ask "
               "again, not that the site blocks you. The free plan allows about 100 calls "
               "a minute and 500 a day.")},
    {"id": "springer-openaccess", "name": "Springer Nature Open Access API",
     "hosts": ("api.springernature.com",), "paths": ("/openaccess/",),
     "where": "query", "field": "api_key", "key_page": "https://dev.springernature.com",
     "check": "https://api.springernature.com/openaccess/json?q=organoid&p=1",
     "about": ("`GET https://api.springernature.com/openaccess/json?q=<query>&p=<results>"
               "&s=<first result, from 1>` returns Springer Nature's open-access items with "
               "abstracts, and `GET https://api.springernature.com/openaccess/jats?q=doi:<doi>` "
               "an item's full text as JATS XML (large: about 190 KB for one book chapter). "
               "On this free key, q takes plain words, keyword:, type:, onlinedatefrom: and "
               "doi:; year: and subject: are premium: an HTTP 403 whose message says "
               "\"premium feature\" means drop that filter and ask again, not that the "
               "site blocks you.")},
)
PROVIDER_IDS = tuple(p["id"] for p in PROVIDERS)
# The one env line the plain tier reads (agent/tools.py PROVIDERS_ENV — MIRROR).
PROVIDERS_ENV = "RS_SEARCH_PROVIDERS"
PROVIDER_KEYS_VERSION = 1
# A key is URL-unreserved characters only (letters, digits, `.`, `_`, `~`,
# `-`; agent/tools.py PROVIDER_KEY_RE — MIRROR): it then goes into a query
# parameter or a header as it is, and an env file carries it literally. The
# providers' keys are letters and digits (NCBI and Springer Nature: hex); no
# length is checked (a wrong key is refused by its provider at the first
# call, which the search's trace shows).
_PROVIDER_KEY_RE = re.compile(r"^[A-Za-z0-9._~-]+$")
PROVIDER_KEY_BAD = ("that is not an API key as the providers issue them (one line of "
                    "letters, digits, ., _, ~ and -); nothing was stored")
PROVIDER_KEYS_DAMAGED = ("the provider API keys kept on the host are not a record RS "
                         "wrote, so none of them is used; Clear on any provider's row "
                         "(Search → Settings → Provider API keys) removes them all, then "
                         "store each key again")


def provider(pid: str) -> dict:
    return next(p for p in PROVIDERS if p["id"] == pid)


def provider_problem(pid: Any) -> str | None:
    if not isinstance(pid, str) or pid not in PROVIDER_IDS:
        return f"the provider must be one of {', '.join(PROVIDER_IDS)}"
    return None


def provider_key_problem(key: Any) -> str | None:
    if not isinstance(key, str) or not _PROVIDER_KEY_RE.match(key.strip()):
        return PROVIDER_KEY_BAD
    return None


# How long the key check waits on its provider (each connect and each read;
# name resolution is the system's own). The measured answers took 0.3-0.8 s.
# The check runs inside the broker verb that stores the key, whose whole inline
# deadline (rscore MCP_INLINE_DEADLINE_S, 25 s; the relay gives up at 30 s) also
# covers storing the key and handing it to a running service: 10 s is over ten
# times the slowest measured answer and leaves 15 s for the rest. Half of it
# would still be six times the slowest answer, but a provider having a slow
# moment would fail Saves that wait a little longer would pass; much more
# would starve the delivery of its share of the deadline.
PROVIDER_KEY_CHECK_TIMEOUT_S = 10
# Statuses that mean the provider refused the key (measured 2026-12-01: OpenAlex
# and Springer Nature answer 401, NCBI 400; 403 is the usual refusal elsewhere).
_KEY_REFUSED_STATUSES = (400, 401, 403)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer to report, never followed (the key is in the
    address and would go wherever the redirect points)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _check_failure_reason(e: BaseException) -> str:
    """A short reason for a failed connection, from the exception's type and
    `.reason` only: its text could carry the address, and so the key."""
    reason = getattr(e, "reason", None)
    if isinstance(e, socket.timeout) or isinstance(reason, socket.timeout):
        return f"no answer within {PROVIDER_KEY_CHECK_TIMEOUT_S} s"
    if isinstance(reason, str):
        return reason
    inner = reason if isinstance(reason, BaseException) else e
    return (getattr(inner, "reason", None) or getattr(inner, "strerror", None)
            or type(inner).__name__)


def check_provider_key(pid: str, key: str) -> None:
    """Try `key` on its provider with one GET to the provider's `check`
    address. Returns when the provider accepts it (HTTP 200); raises
    SearchError otherwise: refused (400/401/403), any other answer, or no
    answer. No message carries the key or the provider's answer body (NCBI
    echoes the key in it)."""
    p = provider(pid)
    name = p["name"]
    url = p["check"]
    assert urllib.parse.urlsplit(url).scheme == "https", url
    headers = {}
    if p["where"] == "query":
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode({p["field"]: key})
    else:
        headers[p["field"]] = key
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=headers),
                         timeout=PROVIDER_KEY_CHECK_TIMEOUT_S) as resp:
            status = resp.status
    except urllib.error.HTTPError as e:
        status = e.code
        e.close()
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
        msg = (f"{name} could not be reached to check the key ({_check_failure_reason(e)}); "
               "nothing was stored. Save again later.")
        raise SearchError(msg.replace(key, "")) from None
    if status == 200:
        return
    if status in _KEY_REFUSED_STATUSES:
        msg = f"{name} refused this key (HTTP {status}); nothing was stored"
        if pid.startswith("springer-"):
            msg += ("; each Springer Nature key works only on its own API, so this must be "
                    f"the key issued for the {name}")
    else:
        msg = (f"{name} answered HTTP {status} to a check of the key, so it could not be "
               "checked; nothing was stored. Save again later.")
    raise SearchError(msg.replace(key, ""))


def read_provider_keys(path: Path | None = None) -> dict[str, str]:
    """The stored keys ({provider id: key}; {} when none is stored).
    SearchError when the file is there but not one RS wrote."""
    path = paths.search_provider_keys_file() if path is None else path
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        raise SearchError(PROVIDER_KEYS_DAMAGED) from None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise SearchError(PROVIDER_KEYS_DAMAGED) from None
    if not (isinstance(data, dict) and set(data) == {"version", "keys"}
            and not isinstance(data["version"], bool)
            and data["version"] == PROVIDER_KEYS_VERSION
            and isinstance(data["keys"], dict) and data["keys"]
            and all(provider_problem(k) is None and isinstance(v, str)
                    and _PROVIDER_KEY_RE.match(v) for k, v in data["keys"].items())):
        raise SearchError(PROVIDER_KEYS_DAMAGED)
    return dict(data["keys"])


def write_provider_keys(keys: dict[str, str], path: Path | None = None) -> None:
    """Store the keys; none left removes the file. Raises OSError (the
    caller words it). 0600, through a fresh temp."""
    path = paths.search_provider_keys_file() if path is None else path
    if not keys:
        clear_provider_keys(path)
        return
    _write_atomic(path, json.dumps({"version": PROVIDER_KEYS_VERSION, "keys": keys},
                                   indent=2, sort_keys=True) + "\n")


def clear_provider_keys(path: Path | None = None) -> None:
    path = paths.search_provider_keys_file() if path is None else path
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def providers_public(keys: dict[str, str] | None) -> list[dict[str, Any]]:
    """What may be shown of the providers: each one's id, name, hosts and key
    page, and whether a key is stored ("set" / "absent"; "damaged" for every
    one when `keys` is None, the stored file unusable) — never a key."""
    return [{"id": p["id"], "name": p["name"], "hosts": list(p["hosts"]),
             "key_page": p["key_page"],
             "key": "damaged" if keys is None else ("set" if p["id"] in keys else "absent")}
            for p in PROVIDERS]


def provider_keys_env(keys: dict[str, str]) -> str | None:
    """What the service is handed (service.py keyed_providers and
    agent/tools.py read_providers — MIRRORS): the env file's one line, the
    providers that have a key with what the plain tier needs to add it; None
    when no key is stored."""
    if not keys:
        return None
    record = {"version": PROVIDER_KEYS_VERSION, "providers": [
        {"name": p["name"], "hosts": list(p["hosts"]), "where": p["where"],
         "field": p["field"], "key": keys[p["id"]],
         **({"paths": list(p["paths"])} if p.get("paths") else {}),
         **({"about": p["about"]} if p.get("about") else {})}
        for p in PROVIDERS if p["id"] in keys]}
    return f"{PROVIDERS_ENV}={json.dumps(record, separators=(',', ':'))}\n"


# --- the API keys of pi's model providers ----------------------------------------------
# What a search on pi signs in with: one key per model provider, from the
# operator's accounts. Not the scholarly databases' keys above.
PI_KEYS_VERSION = 1


def pi_provider(model: str) -> str:
    """The provider of a pi model: the part before its first `/`."""
    return model.partition("/")[0]


def pi_keys_record(keys: dict[str, str]) -> str:
    """The keys ({provider: key}) as the service is handed them (service.py
    pi_key — MIRROR)."""
    return json.dumps({"version": PI_KEYS_VERSION, "keys": keys},
                      indent=2, sort_keys=True) + "\n"


def is_on(path: Path | None = None) -> bool:
    return (paths.search_on_file() if path is None else path).exists()


def set_on(on: bool, path: Path | None = None) -> None:
    path = paths.search_on_file() if path is None else path
    if on:
        if not path.exists():
            _write_atomic(path, "")
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


# --- the VPN configuration (WireGuard) ---------------------------------------------
# The operator pastes the configuration file their VPN provider gives, or
# types its fields by hand; both become ONE normalized configuration, checked
# here (pure), which is one exit of the VPN: a name and that configuration.
# The host resolves the VPN server's name once, at save (rscore), and stores
# the exits, in their order, in paths.search_vpn_file (0600). What RS applies is IPv4 only
# (the service's networks are IPv4): an IPv6 address, resolver or allowed
# range is kept out and the status says so.

# The record RS writes: {"version": EXITS_RECORD_VERSION, "exits": [{"name",
# <the configuration's keys>}, …]}, the first exit first, never empty (the
# last exit's removal removes the file). The one-configuration record of the
# release before exits ({"version": VPN_RECORD_V1, <the configuration's
# keys>}) reads as one exit named V1_EXIT_NAME, and is left as it is until
# the operator next changes the exits.
VPN_RECORD_V1 = 1
EXITS_RECORD_VERSION = 2
V1_EXIT_NAME = "vpn-1"
# A normalized configuration's keys, as stored (its server's address
# resolved: endpoint_ip).
_VPN_CONFIG_KEYS = frozenset({"private_key", "addresses", "dns", "listen_port", "mtu",
                              "public_key", "preshared_key", "endpoint_host", "endpoint_port",
                              "allowed_ips", "keepalive", "ipv6_ignored", "endpoint_ip"})
# The lines of a configuration file RS reads, per section (WireGuard reads
# key names without regard to case), and the ones that may repeat (their
# values add up, as wg-quick reads them).
_VPN_INTERFACE_KEYS = {"privatekey": "PrivateKey", "address": "Address", "dns": "DNS",
                       "listenport": "ListenPort", "mtu": "MTU"}
_VPN_PEER_KEYS = {"publickey": "PublicKey", "endpoint": "Endpoint", "allowedips": "AllowedIPs",
                  "presharedkey": "PresharedKey", "persistentkeepalive": "PersistentKeepalive"}
_VPN_LIST_KEYS = ("Address", "DNS", "AllowedIPs")
# wg-quick's lines that run commands or change the host's routing or files:
# RS runs none of them, and refuses a configuration that has one rather than
# quietly leaving it out.
_VPN_REFUSED_KEYS = {"preup": "PreUp", "postup": "PostUp", "predown": "PreDown",
                     "postdown": "PostDown", "table": "Table", "saveconfig": "SaveConfig"}
# The manual form's fields, each to the configuration file's line it fills;
# the last two may be left empty.
VPN_MANUAL_FIELDS = {"private_key": "PrivateKey", "address": "Address", "dns": "DNS",
                     "public_key": "PublicKey", "endpoint": "Endpoint",
                     "allowed_ips": "AllowedIPs", "preshared_key": "PresharedKey",
                     "keepalive": "PersistentKeepalive"}
VPN_MANUAL_OPTIONAL = ("preshared_key", "keepalive")
# What the operator sees each field called.
_VPN_SHOWN = {"PrivateKey": "the private key", "Address": "the address", "DNS": "the DNS",
              "PublicKey": "the server's public key", "Endpoint": "the endpoint",
              "AllowedIPs": "the allowed addresses", "PresharedKey": "the preshared key",
              "PersistentKeepalive": "the keepalive", "ListenPort": "the listen port",
              "MTU": "the MTU", "EndpointPort": "the endpoint's port"}
# A port and a keepalive interval are 16-bit numbers in WireGuard (the
# kernel's own bounds); an MTU is any positive number the kernel takes (it
# refuses one out of its range when the tunnel is set up, and the status
# says so).
_PORT_MAX = 65535
_KEEPALIVE_MAX = 65535
# A WireGuard key: base64 of exactly 32 bytes.
_WG_KEY_BYTES = 32
_WG_KEY_RE = re.compile(r"^[A-Za-z0-9+/]{43}=$")
# The VPN server's name: DNS labels (letters, digits, dashes), or an IPv4
# address.
_ENDPOINT_HOST_RE = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
                               r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
# A line's name as WireGuard spells one (quoted back in a refusal only then).
_VPN_LINE_NAME_RE = re.compile(r"^[A-Za-z]{1,40}$")
VPN_IPV6_NOTE = ("the configuration's IPv6 parts ({parts}) are not used: the runner's "
                 "networks are IPv4 only")
VPN_NO_DNS = ("the configuration names no IPv4 DNS server; a VPN search resolves names "
              "only through the tunnel, so RS needs one (the DNS line your VPN provider "
              "gives)")
VPN_DAMAGED = ("the VPN's exits kept on the host are not a record RS wrote, so none "
               "was used; add an exit again under VPN (it replaces them)")


def _vpn_key_problem(field: str, value: str) -> str | None:
    if not _WG_KEY_RE.match(value):
        return (f"{_VPN_SHOWN[field]} is not a WireGuard key (44 characters of base64 "
                "that stand for 32 bytes)")
    try:
        if len(base64.b64decode(value, validate=True)) != _WG_KEY_BYTES:
            raise ValueError
    except ValueError:
        return (f"{_VPN_SHOWN[field]} is not a WireGuard key (44 characters of base64 "
                "that stand for 32 bytes)")
    return None


def _vpn_items(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _vpn_int(field: str, value: str, low: int, high: int | None) -> int:
    if not value.isascii() or not value.isdigit() or str(int(value)) != value \
            or int(value) < low or (high is not None and int(value) > high):
        bound = f"from {low} to {high}" if high is not None else f"of at least {low}"
        raise SearchError(f"{_VPN_SHOWN[field]} must be a whole number {bound}")
    return int(value)


def _vpn_normalize(fields: dict[str, str]) -> dict[str, Any]:
    """The one normalized configuration from the configuration file's values
    (each a string; a repeated line's values joined by commas). SearchError
    in plain words on the first problem."""
    if not fields.get("DNS"):
        raise SearchError(VPN_NO_DNS)
    missing = [_VPN_SHOWN[k] for k in ("PrivateKey", "Address", "PublicKey",
                                        "Endpoint", "AllowedIPs") if not fields.get(k)]
    if missing:
        raise SearchError("the VPN configuration needs " + ", ".join(missing))
    for k in ("PrivateKey", "PublicKey", "PresharedKey"):
        if fields.get(k):
            problem = _vpn_key_problem(k, fields[k])
            if problem:
                raise SearchError(problem)
    ipv6: list[str] = []
    addresses = []
    for a in _vpn_items(fields["Address"]):
        try:
            iface = ipaddress.ip_interface(a)
        except ValueError:
            raise SearchError(f"the address {a} is not an IP address with its prefix "
                              "(as in 10.64.0.2/32)") from None
        if iface.version == 6:
            ipv6.append(a)
        else:
            addresses.append(str(iface))
    if not addresses:
        raise SearchError("the configuration has no IPv4 address for the tunnel; the "
                          "runner's networks are IPv4 only")
    dns = []
    for d in _vpn_items(fields["DNS"]):
        try:
            ip = ipaddress.ip_address(d)
        except ValueError:
            raise SearchError(f"the DNS entry {d} is not an IP address (RS uses only "
                              "the DNS servers, no search domains)") from None
        if ip.version == 6:
            ipv6.append(d)
        elif str(ip) not in dns:
            dns.append(str(ip))
    if not dns:
        raise SearchError(VPN_NO_DNS)
    allowed = []
    for n in _vpn_items(fields["AllowedIPs"]):
        try:
            net = ipaddress.ip_network(n, strict=False)
        except ValueError:
            raise SearchError(f"the allowed address {n} is not an address range (as in "
                              "0.0.0.0/0)") from None
        if net.version == 6:
            ipv6.append(n)
        elif str(net) not in allowed:
            allowed.append(str(net))
    if not allowed:
        raise SearchError("the allowed addresses hold no IPv4 range, so no search could "
                          "pass the tunnel")
    for d in dns:
        if not any(ipaddress.ip_address(d) in ipaddress.ip_network(n) for n in allowed):
            raise SearchError(f"the DNS server {d} is outside the allowed addresses, so "
                              "it cannot be reached through the tunnel")
    endpoint = fields["Endpoint"]
    if endpoint.startswith("["):
        raise SearchError("the endpoint is an IPv6 address; RS reaches the VPN server "
                          "over IPv4 only (its name or its IPv4 address)")
    host, sep, port = endpoint.rpartition(":")
    if not sep or not _ENDPOINT_HOST_RE.match(host):
        raise SearchError("the endpoint is the VPN server's name or IPv4 address and its "
                          "port, as in vpn.example.net:51820")
    port_n = _vpn_int("EndpointPort", port, 1, _PORT_MAX)
    keepalive = None
    ka = fields.get("PersistentKeepalive", "")
    if ka and ka.lower() != "off":
        keepalive = _vpn_int("PersistentKeepalive", ka, 0, _KEEPALIVE_MAX) or None
    listen = fields.get("ListenPort")
    mtu = fields.get("MTU")
    return {"private_key": fields["PrivateKey"], "addresses": addresses, "dns": dns,
            "listen_port": _vpn_int("ListenPort", listen, 1, _PORT_MAX) if listen else None,
            "mtu": _vpn_int("MTU", mtu, 1, None) if mtu else None,
            "public_key": fields["PublicKey"], "preshared_key": fields.get("PresharedKey") or None,
            "endpoint_host": host.lower(), "endpoint_port": port_n,
            "allowed_ips": allowed, "keepalive": keepalive, "ipv6_ignored": ipv6}


def parse_vpn_file(text: Any) -> dict[str, Any]:
    """A WireGuard configuration file, as a VPN provider gives it, as the one
    normalized configuration (without the resolved endpoint address).
    SearchError in plain words."""
    if not isinstance(text, str) or not text.strip():
        raise SearchError("the configuration file is empty")
    section = None
    seen: dict[str, int] = {}
    iface: dict[str, list[str]] = {}
    peer: dict[str, list[str]] = {}
    refused: list[str] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section not in ("interface", "peer"):
                raise SearchError("the configuration has a section other than [Interface] "
                                  "and [Peer]")
            seen[section] = seen.get(section, 0) + 1
            if seen[section] > 1:
                raise SearchError("RS uses one VPN server: the configuration needs exactly "
                                  "one [Peer] section" if section == "peer" else
                                  "the configuration needs exactly one [Interface] section")
            continue
        key, eq, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not eq or not key:
            # The line itself is never quoted: it could hold a key.
            raise SearchError("the configuration has a line that is neither a setting "
                              "(name = value) nor a section")
        lk = key.lower()
        if lk in _VPN_REFUSED_KEYS:
            if _VPN_REFUSED_KEYS[lk] not in refused:
                refused.append(_VPN_REFUSED_KEYS[lk])
            continue
        if section is None:
            raise SearchError("the configuration has settings before its [Interface] section")
        known = _VPN_INTERFACE_KEYS if section == "interface" else _VPN_PEER_KEYS
        if lk not in known:
            # The name is quoted only when it is a name: a key line that lost
            # its `=` splits at the key's own padding.
            raise SearchError(f"the configuration's [{section.capitalize()}] section has a "
                              "line RS does not use"
                              + (f" ({key}); remove it" if _VPN_LINE_NAME_RE.match(key)
                                 else "; remove it"))
        name = known[lk]
        target = iface if section == "interface" else peer
        if name in target and name not in _VPN_LIST_KEYS:
            raise SearchError(f"the configuration has the {name} line twice")
        target.setdefault(name, []).append(value)
    if refused:
        raise SearchError("RS does not run commands from a VPN configuration: remove the "
                          + ", ".join(refused) + (" lines" if len(refused) > 1 else " line"))
    if seen.get("interface", 0) != 1:
        raise SearchError("the configuration needs exactly one [Interface] section")
    if seen.get("peer", 0) != 1:
        raise SearchError("RS uses one VPN server: the configuration needs exactly one "
                          "[Peer] section")
    fields = {k: ", ".join(v) for k, v in {**iface, **peer}.items()}
    return _vpn_normalize(fields)


def parse_vpn_manual(value: Any) -> dict[str, Any]:
    """The manual form's fields (VPN_MANUAL_FIELDS; each a text, the address,
    DNS and allowed addresses also a list of texts, the keepalive also a
    number) as the one normalized configuration. SearchError in plain words."""
    if not isinstance(value, dict):
        raise SearchError("the VPN fields did not arrive as RS sends them")
    unknown = sorted(set(value) - set(VPN_MANUAL_FIELDS))
    if unknown:
        raise SearchError(f"the VPN fields have one RS does not use ({unknown[0]})")
    fields: dict[str, str] = {}
    for key, line in VPN_MANUAL_FIELDS.items():
        v = value.get(key)
        if v is None or v == "":
            if key in VPN_MANUAL_OPTIONAL or key not in value:
                continue
            v = ""
        if key == "keepalive" and isinstance(v, int) and not isinstance(v, bool):
            v = str(v)
        if isinstance(v, list) and line in _VPN_LIST_KEYS \
                and all(isinstance(x, str) for x in v):
            v = ", ".join(v)
        if not isinstance(v, str):
            raise SearchError(f"{_VPN_SHOWN[line]} must be text")
        if "\n" in v or "\r" in v:
            raise SearchError(f"{_VPN_SHOWN[line]} must be one line")
        if v.strip():
            fields[line] = v.strip()
    return _vpn_normalize(fields)


def _vpn_config_problem(data: Any) -> str | None:
    """Why `data` is not one exit's configuration as RS stores it (the
    normalized configuration with its resolved `endpoint_ip`), or None."""
    if not isinstance(data, dict) or set(data) != _VPN_CONFIG_KEYS:
        return "it does not have the expected shape"
    try:
        fields = {"PrivateKey": data["private_key"], "PublicKey": data["public_key"],
                  "Address": ", ".join(data["addresses"]), "DNS": ", ".join(data["dns"]),
                  "AllowedIPs": ", ".join(data["allowed_ips"]),
                  "Endpoint": f"{data['endpoint_host']}:{data['endpoint_port']}"}
        for k, line in (("preshared_key", "PresharedKey"), ("keepalive", "PersistentKeepalive"),
                        ("listen_port", "ListenPort"), ("mtu", "MTU")):
            if data[k] is not None:
                fields[line] = str(data[k])
        again = _vpn_normalize(fields)
        ipaddress.IPv4Address(data["endpoint_ip"])
    except (SearchError, TypeError, ValueError, AttributeError):
        return "its values are not ones RS checked"
    if not (isinstance(data["ipv6_ignored"], list)
            and all(isinstance(x, str) for x in data["ipv6_ignored"])):
        return "it does not have the expected shape"
    if {k: v for k, v in again.items() if k != "ipv6_ignored"} != \
            {k: v for k, v in data.items() if k not in ("ipv6_ignored", "endpoint_ip")}:
        return "its values are not ones RS checked"
    return None


def exits_from_record(data: Any) -> list[dict[str, Any]] | None:
    """The exits a stored record holds, in order ({"name", <configuration>}
    each), or None when it is not a record RS wrote: the exits record, or
    the one-configuration record of the release before exits (one exit,
    V1_EXIT_NAME)."""
    if not isinstance(data, dict) or isinstance(data.get("version"), bool):
        return None
    if data.get("version") == VPN_RECORD_V1:
        config = {k: v for k, v in data.items() if k != "version"}
        return None if _vpn_config_problem(config) else [dict(config, name=V1_EXIT_NAME)]
    if data.get("version") != EXITS_RECORD_VERSION or set(data) != {"version", "exits"} \
            or not isinstance(data["exits"], list) or not data["exits"]:
        return None
    names: set = set()
    for e in data["exits"]:
        if not isinstance(e, dict) or exit_name_problem(e.get("name")) or e["name"] in names \
                or _vpn_config_problem({k: v for k, v in e.items() if k != "name"}):
            return None
        names.add(e["name"])
    return [dict(e) for e in data["exits"]]


def read_exits_file(path: Path | None = None) -> list[dict[str, Any]]:
    """The stored exits, the first one first ([] when none is stored).
    SearchError when the file is there but not one RS wrote."""
    path = paths.search_vpn_file() if path is None else path
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError:
        raise SearchError(VPN_DAMAGED) from None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise SearchError(VPN_DAMAGED) from None
    exits = exits_from_record(data)
    if exits is None:
        raise SearchError(VPN_DAMAGED)
    return exits


def write_exits_file(exits: list[dict[str, Any]], path: Path | None = None) -> None:
    """Store the exits in their order (the exits record); none left removes
    the file. Raises OSError (the caller words it). 0600, through a fresh
    temp."""
    path = paths.search_vpn_file() if path is None else path
    if not exits:
        clear_exits_file(path)
        return
    _write_atomic(path, json.dumps({"version": EXITS_RECORD_VERSION, "exits": exits},
                                   indent=2, sort_keys=True) + "\n")


def clear_exits_file(path: Path | None = None) -> None:
    path = paths.search_vpn_file() if path is None else path
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def vpn_destination(exit_: dict[str, Any]) -> tuple[str, int]:
    """An exit's router destination for its tunnel: (address, UDP port)."""
    return exit_["endpoint_ip"], exit_["endpoint_port"]


def vpn_public(exit_: dict[str, Any]) -> dict[str, Any]:
    """What may be shown of a stored exit (never a key)."""
    return {"name": exit_["name"], "configured": True,
            "endpoint": f"{exit_['endpoint_host']}:{exit_['endpoint_port']}",
            "endpoint_ip": exit_["endpoint_ip"], "address": ", ".join(exit_["addresses"]),
            "dns": list(exit_["dns"]),
            "note": (VPN_IPV6_NOTE.format(parts=", ".join(exit_["ipv6_ignored"]))
                     if exit_["ipv6_ignored"] else None)}


# The keys of an exit the service is handed: what its gateway applies (the
# server by its resolved address; IPv4 parts only).
_VPN_SERVICE_KEYS = ("name", "private_key", "addresses", "dns", "listen_port", "mtu",
                     "public_key", "preshared_key", "endpoint_ip", "endpoint_port",
                     "allowed_ips", "keepalive")


def vpn_service_record(exits: list[dict[str, Any]]) -> dict[str, Any]:
    """What the service is handed: the exits in their order (service.py
    read_vpn — MIRROR)."""
    return {"version": EXITS_RECORD_VERSION,
            "exits": [{k: e[k] for k in _VPN_SERVICE_KEYS} for e in exits]}
