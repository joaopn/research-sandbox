#!/usr/bin/env bash
# finish-import.sh: finish the import of a researcher project's research into this lab project.
#
# The import placed everything it could; a few entries may wait for a decision (a finding that names no question, an
# evidence file found nowhere), and the past sessions that recorded something wait for their report. This script starts
# the project's agent in this terminal, interactively, with one first message: run `rs-track import brief` and follow
# what it prints. The agent lists what waits with `rs-track import flags`, drafts one mapping of the entries with no
# question onto questions, shows it to you as one table, and applies it on your OK with `rs-track import resolve --map
# <file>` (or a mapping file you prepared beforehand, when you name it); it decides the other flags with `rs-track
# import resolve` and asks you when one is unclear. Then it lists the past sessions with `rs-track import sessions`,
# drafts the report of each one that needs one from that session's own material, shows you every draft together, and
# records them on your OK with one `rs-track import report --file <file>`. When the agent ends, the script says whether
# anything still waits.
#
# Run it in the project's terminal, once the project's agent is signed in:
#   bash finish-import.sh          Claude Code when it is installed here, else pi
#   bash finish-import.sh pi       pi (or claude: Claude Code)
#
# When nothing waits any more, it removes itself (only the file at the workspace's top, and only when that is the file
# that runs). The tracking service removes it too once the last decision is made and the last report written, when it
# is still unchanged.
set -u

WORKSPACE="$(cd -- "$(dirname -- "$0")" && pwd -P)"     # the script sits at the workspace's top
SELF="$WORKSPACE/finish-import.sh"
BRIEF="$WORKSPACE/.rs/track/import/brief.md"
FIRST="Run the command rs-track import brief and follow what it prints: it tells you what to do in this session."

# How the import stands: "complete", "<decisions> <reports>" (what waits), or "stopped"; nothing when the service did
# not answer.
waiting() {
    local out left
    out="$(rs-track import status)" || return 1
    if [ "$out" = "{}" ]; then
        echo complete
    elif [[ "$out" =~ \"state\":\ \"pending\" ]] && [[ "$out" =~ \"left\":\ ([0-9]+) ]]; then
        left="${BASH_REMATCH[1]}"
        if [[ "$out" =~ \"reports\":\ ([0-9]+) ]]; then
            echo "$left ${BASH_REMATCH[1]}"
        else
            echo stopped
        fi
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

# What waits, in words, from "<decisions> <reports>": "1 decision and 9 reports wait" (only the part that waits).
what_waits() {
    local left="${1% *}" reports="${1#* }" words=""
    if [ "$left" != 0 ]; then
        if [ "$left" = 1 ]; then words="1 decision"; else words="$left decisions"; fi
    fi
    if [ "$reports" != 0 ]; then
        [ -n "$words" ] && words="$words and "
        if [ "$reports" = 1 ]; then words="${words}1 report"; else words="$words$reports reports"; fi
    fi
    if [ $((left + reports)) = 1 ]; then echo "$words of the import waits"; else echo "$words of the import wait"; fi
}

# What the agent does with what waits, in words.
what_it_does() {
    local left="${1% *}" reports="${1#* }"
    if [ "$left" != 0 ] && [ "$reports" != 0 ]; then
        echo "it reads the import's brief, decides the held entries with you, then drafts the past sessions' reports and shows them to you before it records them"
    elif [ "$left" != 0 ]; then
        echo "it reads the import's brief, decides each held entry, and asks you when one is unclear"
    else
        echo "it reads the import's brief, drafts the past sessions' reports and shows them to you before it records them"
    fi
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
    echo "The import is complete: no decision and no report waits."
    remove_self
    exit 0
fi
if [ "$state" = stopped ]; then
    echo "The import stopped, so it cannot be finished now. The Research tab says why." >&2
    exit 1
fi
if [ ! -f "$BRIEF" ]; then
    echo "The import's brief is not at $BRIEF: run this script from the project's workspace, where the import put it." >&2
    exit 1
fi
if ! command -v "$AGENT" >/dev/null 2>&1; then
    echo "$AGENT is not installed in this terminal, so it cannot finish the import." >&2
    exit 1
fi

echo "$(what_waits "$state"). Starting $AGENT: $(what_it_does "$state")."
"$AGENT" "$FIRST"

state="$(waiting)" || { echo "The tracking service of this project did not answer, so the import's state is not known. Run this script again to see it." >&2; exit 1; }
if [ "$state" = complete ]; then
    echo "The import is complete: every decision is made and every report written."
    remove_self
    exit 0
fi
if [ "$state" = stopped ]; then
    echo "The import stopped, so it cannot be finished now. The Research tab says why." >&2
    exit 1
fi
echo "Still, $(what_waits "$state"). Run bash finish-import.sh again to go on."
exit 1
