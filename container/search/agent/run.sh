#!/bin/sh
# run.sh — one search: the searcher's agent headless (RS_SEARCH_AGENT: Claude
# Code, `claude`, or pi, `pi`), its only tools those of the tool servers the
# service lists for this search in RS_SEARCH_MCP_CONFIG (the plain tier's,
# always, and the browser sidecars that came up), its instructions RS's with
# only the tiers named in RS_SEARCH_TIERS (space-separated: browser, stealth)
# kept (and the parts marked `exits` in a search with exits). In a search
# through the VPN, every tool server is one exit's, named by
# the exit's position in the search: RS_SEARCH_SERVER_SUFFIX (`_<the first
# exit's position>`) renames the servers the instructions name to the first
# exit's, and RS_SEARCH_EXITS_NOTE (the service's text: the exits in order,
# each with its servers, which one this search starts with, and how to go from
# one to the next) follows them.
# RS_SEARCH_KEYS_NOTE (the service's text, when the operator stored provider
# API keys: those providers by name and host, never a key, which server asks
# them, and their limits) follows the instructions too. RS_SEARCH_KEYED holds
# the same providers' addresses for the tool servers and the hook (tools.py).
# The question arrives in RS_SEARCH_QUESTION; model and
# effort (pi: its thinking level) come from the searcher. Both agents get the
# same instructions and tool servers; their JSON output is the container's
# log, which the service follows.
#
# Claude Code signs in with the service's long-lived token
# (CLAUDE_CODE_OAUTH_TOKEN, from the env file the service hands docker).
# RS_SEARCH_SETTINGS is the service's per-search settings for it (inline JSON:
# the browser tools denied on every browser server it lists, whatever the
# server is named), handed over as they are.
#
# pi gets an API key from an env file, or a placeholder for a login job
# (RS_SEARCH_PI_KEY), written into pi's own folder and taken out of the
# environment before pi starts, so that no tool server inherits it. With
# RS_SEARCH_SIGN_IN_TEST set (the service's Test: a prompt), pi makes that one
# call, without tools, and no search runs. With RS_SEARCH_JOB=review the job is
# a security review: once pi is signed in, review.sh runs it.
set -eu

AGENT_DIR=/opt/rs-search-agent
CLAUDE=/opt/claude/local/bin/claude
PI=/opt/pi/local/bin/pi
# The browser tools no search gets, on every tool server (service.py
# BROWSER_DENIED_TOOLS — MIRROR), as pi's --exclude-tools takes them.
PI_DENIED='mcp__*__browser_install,mcp__*__browser_file_upload,mcp__*__browser_drop,mcp__*__browser_run_code_unsafe'

: "${RS_SEARCH_MODEL:?}"

case "${RS_SEARCH_AGENT:-claude}" in
    claude)
        if [ ! -x "$CLAUDE" ]; then
            echo "rs-search-agent: Claude Code is not mounted at /opt/claude" >&2
            exit 3
        fi ;;
    pi)
        if [ ! -x "$PI" ]; then
            echo "rs-search-agent: pi is not mounted at /opt/pi" >&2
            exit 3
        fi
        : "${RS_SEARCH_PI_KEY:?}"
        # pi's own folder (the download is read-only): its sign-in, and the
        # mark that RS's launcher has nothing to add to its settings (it
        # would add the subagents package, once per folder).
        export PI_CODING_AGENT_DIR="$HOME/pi-agent"
        mkdir -p "$PI_CODING_AGENT_DIR/.rs-heal"
        : > "$PI_CODING_AGENT_DIR/.rs-heal/pi-subagents-package"
        # A `$` in a stored key would name an environment variable; `$$` is
        # pi's way to write the character itself.
        python3 -I -c '
import json, os
d = os.environ["PI_CODING_AGENT_DIR"]
key = os.environ["RS_SEARCH_PI_KEY"].replace("$", "$$")
provider = os.environ["RS_SEARCH_MODEL"].partition("/")[0]
fd = os.open(os.path.join(d, "auth.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump({provider: {"type": "api_key", "key": key}}, f)'
        unset RS_SEARCH_PI_KEY
        # No start-up network call but the model's, and no telemetry.
        export PI_OFFLINE=1 PI_TELEMETRY=0
        # Only login jobs have the runner's private model socket. The key
        # above is then a placeholder, never a provider credential.
        set --
        if [ -n "${RS_SEARCH_LOGIN:-}" ]; then
            set -- -e "$AGENT_DIR/pi_relay.ts"
        fi
        if [ -n "${RS_SEARCH_SIGN_IN_TEST:-}" ]; then
            exec "$PI" --mode json -p "$RS_SEARCH_SIGN_IN_TEST" \
                --model "$RS_SEARCH_MODEL" --thinking off \
                --no-session --no-tools --no-extensions "$@" --no-skills \
                --no-prompt-templates --no-context-files --no-approve \
                < /dev/null
        fi ;;
    *)
        echo "rs-search-agent: the agent is not one RS names" >&2
        exit 3 ;;
esac

if [ "${RS_SEARCH_JOB:-}" = review ]; then
    exec /bin/sh "$AGENT_DIR/review.sh" "$@"
fi

: "${RS_SEARCH_QUESTION:?}"
: "${RS_SEARCH_MCP_CONFIG:?}"

mkdir -p /search/files /search/out

# The instructions with each `<!-- tier: NAME -->` … `<!-- end tier -->`
# block kept only when NAME is one of this search's tiers (a tier that is off
# or did not come up is not mentioned to the agent); `exits` is one of them
# when the search has exits.
SUFFIX=${RS_SEARCH_SERVER_SUFFIX:-}
case "$SUFFIX" in
    '') ;;
    _[1-9]*) case "${SUFFIX#_}" in *[!0-9]*) SUFFIX=bad ;; esac ;;
    *) SUFFIX=bad ;;
esac
if [ "$SUFFIX" = bad ]; then
    echo "rs-search-agent: the tool servers' exit is not one RS names" >&2
    exit 3
fi
INSTRUCTIONS=$(awk -v tiers=" ${RS_SEARCH_TIERS:-}${RS_SEARCH_EXITS_NOTE:+ exits} " '
    /^<!-- tier: [a-z]+ -->$/ { skip = index(tiers, " " $3 " ") == 0; next }
    /^<!-- end tier -->$/ { skip = 0; next }
    !skip' "$AGENT_DIR/instructions.md" \
    | sed -e "s/mcp__\(plain\|browser\|stealth\)__/mcp__\1${SUFFIX}__/g" \
          -e "s/The tool server \`\(plain\|browser\|stealth\)\`/The tool server \`\1${SUFFIX}\`/g")
if [ -n "${RS_SEARCH_EXITS_NOTE:-}" ]; then
    INSTRUCTIONS="$INSTRUCTIONS

$RS_SEARCH_EXITS_NOTE"
fi
if [ -n "${RS_SEARCH_KEYS_NOTE:-}" ]; then
    INSTRUCTIONS="$INSTRUCTIONS

$RS_SEARCH_KEYS_NOTE"
fi

PROMPT="The question to search for:

$RS_SEARCH_QUESTION"

if [ "${RS_SEARCH_AGENT:-claude}" = pi ]; then
    # The same tool servers, each one's tools declared to the model directly
    # (pi's default offers them through a tool of its own).
    python3 -I -c '
import json, os
servers = json.loads(os.environ["RS_SEARCH_MCP_CONFIG"])["mcpServers"]
for s in servers.values():
    s["exposure"] = "direct"
with open(os.path.join(os.environ["PI_CODING_AGENT_DIR"], "mcp.json"), "x") as f:
    json.dump({"mcpServers": servers}, f)'
    if [ -n "${RS_SEARCH_EFFORT:-}" ]; then
        set -- "$@" --thinking "$RS_SEARCH_EFFORT"
    fi
    # No tool, extension, skill or context file but RS's: the tool servers'
    # client (pi's own) and RS's hooks around their calls.
    exec "$PI" --mode json -p "$PROMPT" \
        --model "$RS_SEARCH_MODEL" "$@" \
        --no-session --no-builtin-tools \
        --no-extensions -e builtin:mcp -e "$AGENT_DIR/pi_tool_hooks.ts" \
        --no-skills --no-prompt-templates --no-context-files --no-approve \
        --exclude-tools "$PI_DENIED" \
        --system-prompt "$INSTRUCTIONS" \
        < /dev/null
fi

: "${RS_SEARCH_SETTINGS:?}"
if [ -n "${RS_SEARCH_EFFORT:-}" ]; then
    set -- --effort "$RS_SEARCH_EFFORT"
else
    set --
fi

exec "$CLAUDE" -p "$PROMPT" \
    --output-format stream-json --verbose \
    --permission-mode bypassPermissions \
    --model "$RS_SEARCH_MODEL" "$@" \
    --tools "" \
    --strict-mcp-config --mcp-config "$RS_SEARCH_MCP_CONFIG" \
    --settings "$RS_SEARCH_SETTINGS" \
    --system-prompt "$INSTRUCTIONS" \
    < /dev/null
