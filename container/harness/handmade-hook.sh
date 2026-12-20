#!/bin/sh
# RS's block on handmade subagents for Claude Code: a PreToolUse hook on the
# tools that start a subagent by type (`Agent`, `Workflow`, `Skill`) and on
# those that schedule a prompt (`CronCreate`, `ScheduleWakeup`). RS's installer
# lays it at ~/.claude/rs/handmade-hook.sh while the project blocks them, and
# names it in ~/.claude/settings.json.
#
# An agent type passes when no agent file defines it (a built-in), or when only
# files RS installed do: the lines of ~/.claude/rs/handmade-block. A file that
# takes the name of an RS role or of a built-in is handmade, and so is a
# plugin's agent (`plugin:agent`; a built-in's name has no colon).
#   Agent     the launch's type.
#   Workflow  every `agentType` of the script it runs (`scriptPath`, `name`,
#             `script`: each one given is read), of a workflow that one nests,
#             and of its `args`; without one, its agents are the built-in
#             default.
#   Skill     the `agent` of a skill or command file with `context: fork`. A
#             saved workflow run as a skill reaches the Workflow tool.
#   CronCreate, ScheduleWakeup
#             the skill or command a prompt runs when it fires, as for Skill.
#             A built-in command passes; what `/loop` then runs or schedules
#             reaches these tools.
# What cannot be read or judged is refused, and so is any failure: the settings
# entry turns one into exit 2, which blocks the call.
# Limit: scripts are read as text, so a key or a call put together from pieces,
# or `workflow` called under another name, is not seen.
# Limit: a skill made to fork only after its prompt was scheduled is not seen.

LIST="$HOME/.claude/rs/handmade-block"
export LC_ALL=C
NL='
'

# no WHY — refuse the call.
no() {
    jq -cn --arg r "$1 The user blocked handmade subagents for this project: only the ones RS installs and the ones built into Claude Code run. Use one of those, or do the work in this session; do not work around the block. If the work needs this one, tell the user: the block is in the project's settings." \
        '{hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: $r}}' \
        || { echo "$1" >&2; exit 2; }
    exit 0
}

# input FILTER — a string field of the call ("" when absent).
input() {
    printf '%s' "$CALL" | jq -er "$1"' // "" | if type == "string" then . else error end'
}

# folders KIND — where Claude Code reads agents, skills, commands or workflows,
# one a line (measured on 2.1.325 and 2.1.353): the home's folder, each folder
# from the session's start up to the repository's root, and the main clone's for
# a worktree without one.
folders() {
    d=$CLAUDE_PROJECT_DIR
    set -- "$1" "$HOME/.claude/$1"
    while [ "${d#/}" != "$d" ]; do
        set -- "$@" "$d/.claude/$1"
        [ -e "$d/.git" ] && break
        d=${d%/*}
    done
    [ -d "$d/.claude/$1" ] || {
        c=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) && set -- "$@" "$c/../.claude/$1"
    }
    shift
    for p do [ ! -e "$p" ] || printf '%s\n' "$p"; done
}

# headers FOLDERS — the .md files under these folders (one a line), one line
# each: the `name`, `context` and `agent` of its header, then its path, between
# tabs. `-` is a key it does not have, `?` a value that is not plain text on the
# key's own line.
headers() {
    [ -n "$1" ] || return 0
    set -f; IFS=$NL; set -- $1; set +f; unset IFS
    find -L "$@" -type f -name '*.md' -exec awk '
        function value(s) {
            sub(/^[^:]*:[ \t]*/, "", s); sub(/(^|[ \t]+)#.*/, "", s); gsub(/["\047]|[ \t\r]+$/, "", s)
            return (s == "" || s ~ /[\\>|&*!}{\[\]\t]/) ? "?" : s
        }
        function line() { if (file != "") print v["name"] "\t" v["context"] "\t" v["agent"] "\t" file }
        FNR == 1 {
            line(); file = FILENAME; v["name"] = v["context"] = v["agent"] = "-"
            sub(/^\357\273\277/, ""); head = /^---/; next
        }
        head && /^---/ { head = 0 }
        head && /^["\047]?(name|context|agent)["\047]?[ \t]*:/ {
            key = $0; sub(/[ \t]*:.*/, "", key); gsub(/["\047]/, "", key); v[key] = value($0)
        }
        END { line() }' {} + 2>/dev/null
}

# judge TYPE [FOLDER] — refuse unless the agent type passes; FOLDER holds agent
# files beside the ones Claude Code always reads (a plugin's). Names are
# compared without case and separators. DEFINED: the files that define it.
judge() {
    case $1 in *:*) no "The subagent \"$1\" comes from a plugin." ;; esac
    more=
    if [ -n "${2:-}" ] && [ -d "$2" ]; then
        more=$(headers "$2") || no "RS could not read the agent files in $2."
    fi
    DEFINED=$(printf '%s\n' "$AGENTS" "$more" | want="$1" awk -F '\t' '
        function plain(n) { n = tolower(n); gsub(/[ _-]/, "", n); return n }
        NF < 4 { next }
        plain($1) == plain(ENVIRON["want"]) { print $4; next }
        $1 == "?" { print "?" $4 }') || no "RS could not read this project's agent files."
    [ -n "$DEFINED" ] || return 0
    other=$(printf '%s\n' "$DEFINED" | grep -vxF -f "$LIST")
    case $? in 1) return 0 ;; 0) ;; *) no "RS could not read which subagents it installed here." ;; esac
    case $other in
        *"?"*) no "RS could not tell which subagents these files define: $other." ;;
        *) no "The subagent \"$1\" is handmade, defined in $other." ;;
    esac
}

# The jq side of reading a script: a plain string (quotes or backquotes, no
# escape and no ${}), every one that follows a pattern, and the number of times
# a pattern is there.
JQ_TEXT='
    def str: "(?:\"(?<a>[^\"\\\\\n]*)\"|\u0027(?<b>[^\u0027\\\\\n]*)\u0027|`(?<c>[^`\\\\$\n]*)`)";
    def strs(before; after): [capture("(?<![\\w$])" + before + str + after; "g") | .a // .b // .c];
    def count(re): [match("(?<![\\w$])" + re; "g")] | length;'

# script TEXT WHAT NESTED — judge every agent type in a script's text; NESTED 1:
# the workflows it runs too (a nested one can run none), no: not looked for.
script() {
    found=$(printf '%s' "$1" | jq -Rsr --arg nested "$3" "$JQ_TEXT"'
        strs("agentType[\"\u0027]?\\s*:\\s*"; "\\s*(?=[,}])") as $types
        | strs("workflow\\s*\\(\\s*"; "\\s*(?=[,)])") as $names
        | strs("workflow\\s*\\(\\s*\\{\\s*[\"\u0027]?scriptPath[\"\u0027]?\\s*:\\s*"; "\\s*,?\\s*\\}\\s*(?=[,)])") as $paths
        | if ($types | length) != count("agentType(?![\\w$])") then "?type"
          elif $nested == "1" and ($names + $paths | length) != count("workflow\\s*\\(") then "?workflow"
          else ($types[] | "type " + .), (if $nested == "1" then ($names[] | "name " + .), ($paths[] | "path " + .) else empty end)
          end') || no "RS could not read $2."
    set -f; IFS=$NL
    for ref in $found; do
        set +f; unset IFS
        case $ref in
            "?type") no "RS cannot tell which subagents this workflow launches: write each \`agentType\` out as a plain string, as in \`agent(prompt, {agentType: \"general-purpose\"})\`, and nowhere else in the script or its \`args\`." ;;
            "?workflow") no "RS cannot tell which workflow this one runs: write it out as a plain string, as in \`workflow(\"name\")\` or \`workflow({scriptPath: \"/path\"})\`." ;;
            "type "?*) judge "${ref#type }" ;;
            "name "?*) saved "${ref#name }" 0 ;;
            "path "?*) script_file "${ref#path }" 0 ;;
            *) no "RS cannot tell which subagents this workflow launches." ;;
        esac
    done
    set +f; unset IFS
}

# script_file PATH NESTED — judge the script in a file (from the session's
# folder when relative).
script_file() {
    case $1 in /*) f=$1 ;; *) f=$(input .cwd)/$1 ;; esac
    text=$(cat "$f" 2>/dev/null) || no "RS could not read the workflow script $f."
    script "$text" "the workflow script $f" "$2"
}

# saved NAME NESTED — judge the saved workflows whose script gives itself this
# name, plugins' included. None: one built into Claude Code, unless the name is
# a plugin's.
saved() {
    files=$(
        where=$(folders workflows) || exit 1
        set -f; IFS=$NL; set -- $where; set +f; unset IFS
        [ $# = 0 ] || find -L "$@" -type f -name '*.js' 2>/dev/null || exit 1
        [ ! -d "$HOME/.claude/plugins" ] || find -L "$HOME/.claude/plugins" -type f -path '*/workflows/*' -name '*.js' 2>/dev/null
    ) || no "RS could not read this project's saved workflows."
    hit=
    set -f; IFS=$NL
    for f in $files; do
        set +f; unset IFS
        jq -Rse --arg n "${1##*:}" "$JQ_TEXT"'strs("name[\"\u0027]?\\s*:\\s*"; "") | any(. == $n)' "$f" >/dev/null 2>&1
        case $? in 0) script_file "$f" "$2"; hit=1 ;; 1) ;; *) no "RS could not read the saved workflow $f." ;; esac
    done
    set +f; unset IFS
    case $hit:$1 in :*:*) no "RS cannot tell which subagents the plugin workflow \"$1\" launches." ;; esac
}

# skill NAME — judge the agent a skill or command forks into. Claude Code finds
# one by its folder's or file's name or by its header's, with or without the
# part before the colon; a subfolder's are loaded once the session worked there,
# which its transcripts record.
skill() {
    name=${1#/}
    all=$(
        folders skills && folders commands || exit 1
        [ ! -d "$HOME/.claude/plugins" ] || printf '%s\n' "$HOME/.claude/plugins"
        t=$(input .transcript_path) || exit 1
        [ -n "$t" ] || exit 0
        set -- "$t"; [ ! -d "${t%.jsonl}" ] || set -- "$@" "${t%.jsonl}"
        lines=$(grep -rhF '"dynamic_skill"' "$@"); [ $? -le 1 ] || exit 1
        lines=$(printf '%s\n' "$lines" | jq -r '.attachment? | select(.type? == "dynamic_skill") | .skillDir') || exit 1
        printf '%s\n' "$lines" | sort -u | while IFS= read -r p; do [ ! -d "$p" ] || printf '%s\n' "$p"; done
    ) || no "RS could not tell where this session's skills are."
    all=$(headers "$all") || no "RS could not read this session's skill files."
    hits=$(printf '%s\n' "$all" | want="${name##*:}" awk -F '\t' '
        NF < 4 { next }
        {
            n = split($4, part, "/"); own = part[n]; sub(/\.md$/, "", own)
            if (part[n] == "SKILL.md") own = part[n - 1]
            if (own == ENVIRON["want"] || part[n] == "SKILL.md" && ($1 == ENVIRON["want"] || $1 == "?" && $2 != "-")) print $2 "\t" $3 "\t" $4
        }') || no "RS could not read this session's skill files."
    if [ -z "$hits" ]; then
        case $name in *:*) no "RS cannot tell whether the skill \"$name\" runs in a plugin's subagent." ;; esac
        return 0
    fi
    set -f; IFS=$NL
    for hit in $hits; do
        set +f; unset IFS
        context=${hit%%"$TAB"*}; hit=${hit#*"$TAB"}
        agent=${hit%%"$TAB"*}; f=${hit#*"$TAB"}
        case $context:$agent in
            "?":*|fork:"?") no "RS cannot tell whether the skill in $f runs in a handmade subagent: write its \`context\` and \`agent\` as plain words." ;;
            fork:*) ;;
            *) continue ;;
        esac
        # A plugin's skill may name an agent of that plugin.
        root=
        case $f in "$HOME/.claude/plugins/"*) root=${f%/skills/*}; [ "$root" != "$f" ] || root=${f%/commands/*} ;; esac
        # Without an agent, or with one it does not know, Claude Code forks
        # into general-purpose.
        DEFINED=
        [ "$agent" = - ] || judge "$agent" "${root:+$root/agents}"
        [ -n "$DEFINED" ] || judge general-purpose
    done
    set +f; unset IFS
}

# scheduled — the skill or command the call's prompt runs when it fires, ""
# for a prompt that is only text (measured on 2.1.353): the prompt's very first
# character is `/`, and the name goes up to the first blank of any kind. A name
# with a `/` in it is a path, unless what stands before its last colon is a
# folder with skills of its own (`apps/web:deploy`).
scheduled() {
    command=$(printf '%s' "$CALL" | jq -er '.tool_input.prompt // "" | if type == "string" then . else error end
        | if startswith("/") then .[1:] | match("^[^\\s\ufeff]*").string else "" end') || return 1
    case $command in
        *:) return 0 ;;
        */*:*) ;;
        */*) return 0 ;;
        *) printf '%s' "$command"; return 0 ;;
    esac
    d=$CLAUDE_PROJECT_DIR
    while [ "${d#/}" != "$d" ]; do
        [ ! -d "$d/${command%:*}/.claude" ] || { printf '%s' "$command"; return 0; }
        d=${d%/*}
    done
}

TAB=$(printf '\t')
CALL=$(cat)
tool=$(input .tool_name) || no "RS could not read this call."
case $tool in
    CronCreate|ScheduleWakeup)
        name=$(scheduled) || no "RS could not read which prompt this call schedules."
        [ -n "$name" ] || exit 0
        ;;
esac
[ -r "$LIST" ] || no "RS could not read which subagents it installed here."
[ "${CLAUDE_PROJECT_DIR#/}" != "$CLAUDE_PROJECT_DIR" ] || no "RS could not tell where this project's agent files are."
AGENTS=$(headers "$(folders agents)") || no "RS could not read this project's agent files."
case $tool in
    Agent)
        type=$(input .tool_input.subagent_type) || no "RS could not read which subagent this launch names."
        judge "${type:-general-purpose}"
        ;;
    Workflow)
        text=$(input .tool_input.script) && path=$(input .tool_input.scriptPath) && name=$(input .tool_input.name) \
            && args=$(printf '%s' "$CALL" | jq -c '.tool_input.args') || no "RS could not read which workflow this call runs."
        [ -n "$text$path$name" ] || no "RS could not read which workflow this call runs."
        [ -z "$text" ] || script "$text" "this workflow's script" 1
        [ -z "$path" ] || script_file "$path" 1
        [ -z "$name" ] || saved "$name" 1
        script "$args" "this workflow's \`args\`" no
        ;;
    Skill)
        name=$(input .tool_input.skill) || no "RS could not read which skill this call runs."
        skill "$name"
        ;;
    CronCreate|ScheduleWakeup) skill "$name" ;;
    *) no "RS does not know the tool \"$tool\"." ;;
esac
