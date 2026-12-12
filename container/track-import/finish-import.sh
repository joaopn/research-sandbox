#!/usr/bin/env bash
# finish-import.sh: finish the import of a researcher project's research into this lab project.
#
# The import placed everything it could; a few entries wait for a decision (a finding that names no question, an
# evidence file found nowhere). This script starts the project's agent in this terminal, interactively, with one first
# message: run `rs-track import brief` and follow what it prints. The agent lists what waits with `rs-track import
# flags`, drafts one mapping of the entries with no question onto questions, shows it to you as one table, and applies
# it on your OK with `rs-track import resolve --map <file>` (or a mapping file you prepared beforehand, when you name
# it); it decides the other flags with `rs-track import resolve` and asks you when one is unclear. When the agent ends,
# the script says whether anything still waits.
#
# Run it in the project's terminal, once the project's agent is signed in:
#   bash finish-import.sh          Claude Code when it is installed here, else pi
#   bash finish-import.sh pi       pi (or claude: Claude Code)
#
# When nothing waits any more, it removes itself (only the file at the workspace's top, and only when that is the file
# that runs). The tracking service removes it too once the last decision is made, when it is still unchanged.
set -u

WORKSPACE="$(cd -- "$(dirname -- "$0")" && pwd -P)"     # the script sits at the workspace's top
SELF="$WORKSPACE/finish-import.sh"
BRIEF="$WORKSPACE/.rs/track/import/brief.md"
FIRST="Run the command rs-track import brief and follow what it prints: it tells you what to do in this session."

# How the import stands: "complete", "<n>" (decisions wait), or "stopped"; nothing when the service did not answer.
waiting() {
    local out
    out="$(rs-track import status)" || return 1
    if [ "$out" = "{}" ]; then
        echo complete
    elif [[ "$out" =~ \"state\":\ \"pending\" ]] && [[ "$out" =~ \"left\":\ ([0-9]+) ]]; then
        echo "${BASH_REMATCH[1]}"
    else
        echo stopped
    fi
}

# Remove this script: its own name at the workspace's top, only when that is a regular file and the one that runs.
remove_self() {
    if [ -f "$SELF" ] && [ ! -L "$SELF" ] && [ "$0" -ef "$SELF" ]; then
        rm -f -- "$SELF"
    fi
}

decisions() {
    if [ "$1" = 1 ]; then echo "1 decision"; else echo "$1 decisions"; fi
}

case "${1:-}" in
    claude|pi) AGENT="$1" ;;
    "")
        if command -v claude >/dev/null 2>&1; then AGENT=claude; else AGENT=pi; fi ;;
    *)
        echo "finish-import.sh takes the agent to start, claude or pi, or nothing (Claude Code when it is installed here, else pi)." >&2
        exit 2 ;;
esac

state="$(waiting)" || { echo "The tracking service of this project did not answer, so the import's state is not known. Try again in a moment." >&2; exit 1; }
if [ "$state" = complete ]; then
    echo "The import is complete: nothing waits for a decision."
    remove_self
    exit 0
fi
if [ "$state" = stopped ]; then
    echo "The import stopped, so its decisions cannot be made now. The Research tab says why." >&2
    exit 1
fi
if [ ! -f "$BRIEF" ]; then
    echo "The import's brief is not at $BRIEF: run this script from the project's workspace, where the import put it." >&2
    exit 1
fi
if ! command -v "$AGENT" >/dev/null 2>&1; then
    echo "$AGENT is not installed in this terminal, so it cannot make the import's decisions." >&2
    exit 1
fi

echo "$(decisions "$state") of the import wait. Starting $AGENT: it reads the import's brief, decides each one, and asks you when an entry is unclear."
"$AGENT" "$FIRST"

state="$(waiting)" || { echo "The tracking service of this project did not answer, so the import's state is not known. Run this script again to see it." >&2; exit 1; }
if [ "$state" = complete ]; then
    echo "The import is complete: every decision is made."
    remove_self
    exit 0
fi
if [ "$state" = stopped ]; then
    echo "The import stopped, so its decisions cannot be made now. The Research tab says why." >&2
    exit 1
fi
echo "$(decisions "$state") of the import still wait. Run bash finish-import.sh again to go on."
exit 1
