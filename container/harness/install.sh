#!/bin/sh
# RS's working-mode suite installer — one text for every container that runs
# an agent RS deploys on Docker-in-Docker (the project container and its boxes).
#
# What it writes, every run (RS owns exactly these names and regenerates them;
# temp file + rename, so a reader never sees half a file):
#   Claude Code (claude in RS_HARNESS_AGENTS):
#     ~/.claude/agents/doer.md, ~/.claude/agents/checker.md — in the LEAN form
#       (the role starts without the session's instruction files and is handed
#       its own part of RS's text plus the project's instruction files as
#       preloaded skills) when the deployed Claude Code honours that and RS's
#       instruction writer has laid the role's part; else as before
#     ~/.claude/agents/analyst.md, ~/.claude/agents/surveyor.md — the same way,
#       only when RS_HARNESS_SUBAGENTS is 1; with RS_HARNESS_BLOCK_WEB 1 as
#       well, the analyst is also denied Claude's web search and page fetch and
#       its text gains the search service's line (agents/analyst-search.md, or
#       agents/analyst-search-none.md when the agent is wired to neither search
#       server), and the surveyor is not written and an earlier one is removed,
#       by name
#     ~/.claude/settings.json's permissions.deny — with RS_HARNESS_BLOCK_WEB 1
#       it holds WebSearch and WebFetch: those RS added are named in
#       ~/.claude/rs/web-deny.json, and only those are removed again (with the
#       record) once the block is off
#     ~/.claude/settings.json's PreToolUse hook on `Agent`, `Workflow`,
#       `Skill`, `CronCreate` and `ScheduleWakeup` — with
#       RS_HARNESS_BLOCK_HANDMADE 1, it runs
#       ~/.claude/rs/handmade-hook.sh (handmade-hook.sh), which refuses a
#       subagent that an agent file RS did not install defines, or that a
#       plugin brings, started now or by a scheduled prompt; the script reads
#       the files RS installed from ~/.claude/rs/handmade-block (their paths,
#       one a line). Without the block the three are removed, by the hook's
#       exact command and the files' names
#     ~/.claude/settings.json's env.CLAUDE_CODE_SUBAGENT_MODEL — the model of
#       every subagent whose launch and definition name none, so that a model
#       picked in a session stays that session's — and one PreToolUse hook on
#       `Agent` that names it for Explore and Plan, which ignore the variable.
#       The model is the Doer's, else the Agent's recorded one; with neither,
#       only what RS wrote is removed (~/.claude/rs/subagent-model is the
#       record: the value RS wrote, empty when it was there before)
#     ~/.claude/agents/source-checker.md and
#       ~/.claude/skills/paper-check/{SKILL.md,bibpass.py} — only when
#       RS_HARNESS_PAPER_CHECK is 1, noted in ~/.claude/rs/skills like a skill
#       of the collection and removed again without it, a role or folder of the
#       user's left alone (paper_check_state) (the role is never lean: its text is
#       self-contained); with RS_HARNESS_BLOCK_WEB 1 its web tools are the
#       four of each wired search server instead of Claude's own, and its text
#       gains agents/source-checker-search.md; wired to neither, it has no web
#       tools and gains agents/source-checker-search-none.md; the skill gains
#       skill-paper-check/SKILL-search.md (no bibliography lookup) either way
#     ~/.claude/skills/rs-<role>-rules/SKILL.md — a link, made for a lean role;
#     ~/.claude/skills/rs-project-instructions/SKILL.md and
#       rs-workspace-instructions/SKILL.md — links, made when a role can be lean
#     ~/.claude/skills/harness/{SKILL.md,modes/<mode>.md for every staged mode}
#       — where RS_HARNESS_SUBAGENTS is 1 its SKILL.md is the research one
#       (skill-research/SKILL.md: /rs-mode switches the session's subagents
#       and checks instead of its working mode), or with RS_HARNESS_TRACKING
#       1 as well the lab one (skill-lab/SKILL.md: the session's helpers)
#     ~/.claude/skills/rs-test/{SKILL.md,policies/<policy>.md for every staged
#       test policy} — the test-policy switch
#     ~/.claude/skills/rs-style/{SKILL.md,styles/<style>.md for every staged
#       writing style} — the writing-style switch
#     ~/.claude/skills/<id>/ — each skill of the collection that is on
#       (RS_HARNESS_SKILLS), with the files skills/LIST gives it, or SKILL.md
#       alone for one of the user's own (kit_skill_files). A folder of
#       that name RS did not write is left alone and reported (skill_fault).
#       ~/.claude/rs/skills is the record: a line a skill RS installed here, its
#       id and then its files; without one there is no record
#     ~/.claude/skills/rs-plan/SKILL.md, ~/.claude/skills/rs-work/SKILL.md —
#       the session roles of a researcher project (the planning
#       session, a work session on one package), with the role's model and
#       effort in their frontmatter, and ~/.local/bin/claude-plan,
#       ~/.local/bin/claude-work — the shortcuts that start Claude Code on
#       the role's model with the role's skill as the first prompt; all four
#       only when RS_HARNESS_SUBAGENTS is 1, whatever the project's planner
#       (the skills say so and stop when it is off)
#     With RS_HARNESS_TRACKING 1 as well (a lab project), for both agents, the
#       lab type's own texts take the researcher's place: the analyst's text
#       (agents/analyst-lab.md, its search line agents/analyst-search-lab.md)
#       and description, the role skills' texts (skill-roles/rs-plan-lab.md,
#       rs-work-lab.md), the shortcuts' body (skill-roles/shortcut-lab.sh) and
#       the rs-search rule (rules/search-lab.md); the names written are the
#       same. The surveyor is the same for both types.
#   pi (pi in RS_HARNESS_AGENTS), under pi's agent dir:
#     agents/doer.md, agents/checker.md, skills/harness/{…same…},
#     skills/rs-test/{…same…}, skills/rs-style/{…same…}, the collection's
#     skills/<id>/ as for Claude (its record: rs-skills); agents/analyst.md
#     only when RS_HARNESS_SUBAGENTS is 1 (pi has no surveyor of its own yet), with the
#     search service's line under RS_HARNESS_BLOCK_WEB 1 as for Claude;
#     agents/source-checker.md and skills/paper-check/{SKILL.md,bibpass.py}
#     only when RS_HARNESS_PAPER_CHECK is 1, noted (rs-skills) and removed as
#     for Claude (the role names each wired search
#     server beside pi's file reader and shell, with or without the web block;
#     with RS_HARNESS_BLOCK_WEB 1 its text and the skill's gain what Claude's
#     do);
#     skills/rs-plan/SKILL.md, skills/rs-work/SKILL.md (pi's skills take no
#     model) and ~/.local/bin/pi-plan, ~/.local/bin/pi-work (they carry pi's
#     model and thinking level of the role) only when RS_HARNESS_SUBAGENTS is 1
#     settings.json's subagents.defaultModel — pi's model for every subagent
#       without one, as for Claude (its record: rs-subagent-model beside it)
#     and beside RS's rules extension, ~/.local/share/pi-agent/rs/roles/<role>.md
#       — a link to the role's part, which the extension reads for that child,
#       and, with RS_HARNESS_BLOCK_HANDMADE 1, ~/.local/share/pi-agent/rs/handmade-block
#       — the agent files RS installed (their paths, one a line): while it is
#       there, the extension refuses every other agent but pi's built-in ones.
#       Without the block it is removed, by name;
#     and there too, with RS_HARNESS_ASK_USER 1,
#       ~/.local/share/pi-agent/rs/ask-user — an empty file: while it is there,
#       the extension gives pi its question picker. Otherwise it is removed, by
#       name;
#     and there too, with RS_HARNESS_BLOCK_WEB 1,
#       ~/.local/share/pi-agent/rs/web-block — an empty file: while it is there,
#       the extension gives pi no web search. Without the block it is removed,
#       by name
#   A doer, checker, analyst or surveyor with a chosen agent
#     (RS_HARNESS_<ROLE>_AGENT) runs on that agent whichever one the session
#     runs on: that agent's role file is as above, and
#     ~/.local/bin/rs-role (rs-role.py, with the choices in it) launches the
#     role there. Chosen claude: pi's agents/<role>.md is an external command,
#     rs-role. Chosen pi: Claude Code has no such thing, so its
#     agents/<role>.md is not written and an earlier one is removed, by name.
#     The agent that was not chosen keeps its own definition of the role where
#     only rs-role reads it, for a run there that the user agreed to
#     (rs-role --on): ~/.claude/rs/role-agents/<role>.json (Claude Code's
#     --agents), ~/.local/share/pi-agent/rs/role-agents/<role>.md. In a
#     container with both agents, a paragraph on the launch and on what to do
#     when it fails follows each mode's text that uses the role (rs-harness.md
#     and the switch skill's modes/<mode>.md); for the analyst and the surveyor
#     the researcher's and the lab's instructions say it. The surveyor's only
#     choice is claude, which gives a pi session one. With no choice, an earlier
#     rs-role, kept definition and surveyor of pi's are removed, by name.
#   either (any agent): ~/.claude/rules/rs-harness.md — the standing mode, and
#     ~/.claude/rules/rs-tests.md — the standing test policy, written for a
#     policy other than light whatever the mode, ~/.claude/rules/rs-style.md —
#     the standing writing style, written for a style other than none whatever
#     the mode, and ~/.claude/rules/rs-search.md — with RS_HARNESS_BLOCK_WEB 1
#     the strict rule, the web through the search service only: rules/search.md
#     with RS_HARNESS_SUBAGENTS 1 (the lab's, below, with RS_HARNESS_TRACKING),
#     else rules/search-only.md, or rules/search-none.md for an agent wired to
#     neither search server; without the block, for an
#     agent wired to `search` and/or `search-vpn` (RS_HARNESS_SEARCH_SERVERS),
#     the search service as the default route for a search: a heading and a
#     line naming the wired servers, then rules/search-default.md. With a style
#     other than none, the analyst's text (both agents) also ends with that
#     style. And ~/.claude/rules/rs-aldine.md, for an agent wired to Aldine
#     (RS_HARNESS_ALDINE 1): the links its tools return open for no one.
#     Claude Code loads every ~/.claude/rules/*.md at session start; pi loads
#     the same folder through RS's rules extension (rs-rules). Mode none removes
#     rs-harness.md, the light test policy removes rs-tests.md, the style none
#     rs-style.md, an agent not wired to Aldine rs-aldine.md and, without the
#     web block, an agent wired to neither search server rs-search.md, each
#     that one file, by name; beside them only the surveyor, a role file and
#     rs-role, RS's own deny entries, hooks, handmade-block files, ask-user
#     and web-block above, the subagents' model RS wrote and a collection skill are
#     ever removed. A skill that is no longer on goes in three steps: the files
#     its record lists, by name, then the sub-folders those paths name, then the
#     skill's folder, each folder only when it is empty (a file the kit no
#     longer has for a skill that stays on goes the same way, with its
#     sub-folders). No other folder is ever removed.
#
# Inputs (environment; each re-checked here against the charset the host
# validated — a value that fails is dropped with a warning, never used):
#   RS_HARNESS_AGENTS                 the agents this container runs ("claude pi",
#                                     space or comma separated) — told by the
#                                     caller, never guessed from ~/.local/bin (a
#                                     box may still be copying its agent)
#   RS_HARNESS_MODE                   none, or a mode this staged suite carries
#                                     (modes/<mode>.md; the host generated them
#                                     from RS's catalog, modes.json) — else none
#   RS_HARNESS_TEST_POLICY            light, or a test policy this staged suite
#                                     carries (policies/<policy>.md, from RS's
#                                     catalog, test-policies.json) — else light
#   RS_HARNESS_STYLE                  none, or a writing style this staged suite
#                                     carries (styles/<style>.md, from RS's
#                                     catalog, styles.json) — else none
#   RS_HARNESS_SKILLS                 the skills of the collection that are on,
#                                     RS's and the user's own (ids, space
#                                     separated; each one this staged suite
#                                     carries, kit_skill_files). Unset or
#                                     empty: none
#   RS_HARNESS_AGENT_MODEL            the Agent's recorded Claude model (empty:
#                                     none recorded; UNSET: the caller cannot
#                                     say, so without a Doer model the subagents'
#                                     model is left as it is)
#   RS_HARNESS_PI_AGENT_MODEL         the same for pi: provider/model
#   RS_HARNESS_DOER_MODEL             Claude tier for doer, and for every subagent
#                                     without a model (empty: the Agent's)
#   RS_HARNESS_CHECKER_MODEL          Claude tier for checker (empty: the
#                                     subagents' model)
#   RS_HARNESS_PI_DOER_MODEL          pi provider/model for doer, and for every
#                                     subagent without a model (empty: the Agent's)
#   RS_HARNESS_PI_DOER_THINKING       pi thinking level for doer
#   RS_HARNESS_PI_CHECKER_MODEL       pi provider/model for checker
#   RS_HARNESS_PI_CHECKER_THINKING    pi thinking level for checker
#   RS_HARNESS_DOER_AGENT             claude or pi, switched for the other agent,
#                                     empty for the session's own
#   RS_HARNESS_CHECKER_AGENT          the same for the checker
#   RS_HARNESS_ANALYST_AGENT          the same for the analyst (read with
#                                     RS_HARNESS_SUBAGENTS only)
#   RS_HARNESS_SURVEYOR_AGENT         the same for the surveyor: claude only, and
#                                     not read under RS_HARNESS_BLOCK_WEB 1,
#                                     where there is no surveyor
#   RS_HARNESS_SUBAGENTS              1: also write the analyst and surveyor
#                                     helper roles (the project's record asks
#                                     for them), and the research rs-mode
#                                     skill; anything else: neither
#   RS_HARNESS_TRACKING               1: the project is a lab project (its record
#                                     keeps the research record): the lab type's
#                                     texts above in place of the researcher's
#                                     (read with RS_HARNESS_SUBAGENTS only)
#   RS_HARNESS_PAPER_CHECK            1: also write the paper-check skill and its
#                                     source-checker helper role; anything else:
#                                     neither, and what RS wrote of them is removed
#   RS_HARNESS_PAPER_CHECK_BY_TYPE    whether a paper-check folder that the record
#                                     does not name is RS's own (1: from before
#                                     the record held it) or the user's (0).
#                                     Unset: RS's exactly when RS_HARNESS_PAPER_CHECK
#                                     is 1 (a research project, a zotero box)
#   RS_HARNESS_ASK_USER               1: pi gets its question picker (the own
#                                     agent of a researcher, companion or lab
#                                     project); anything else: it does not
#   RS_HARNESS_ANALYST_MODEL          Claude tier for the analyst (empty: the
#                                     subagents' model)
#   RS_HARNESS_ANALYST_EFFORT         Claude effort level for the analyst (empty: none)
#   RS_HARNESS_SURVEYOR_MODEL         Claude tier for the surveyor (and the
#                                     source-checker)
#   RS_HARNESS_SURVEYOR_EFFORT        Claude effort level for the surveyor (and
#                                     the source-checker)
#   RS_HARNESS_PI_ANALYST_MODEL       pi provider/model for pi's analyst (empty:
#                                     the subagents' model)
#   RS_HARNESS_PI_ANALYST_THINKING    pi thinking level for pi's analyst
#                                     (these six: the project's record, read
#                                     with RS_HARNESS_SUBAGENTS only)
#   RS_HARNESS_PLANNER_MODEL          Claude tier for the planning session
#                                     (empty: none named, the session's own)
#   RS_HARNESS_PLANNER_EFFORT         Claude effort level for it (empty: none)
#   RS_HARNESS_WORK_MODEL             Claude tier for a work session
#   RS_HARNESS_WORK_EFFORT            Claude effort level for it
#   RS_HARNESS_PI_PLANNER_MODEL       pi provider/model for the planning
#                                     session (empty: pi's Agent model)
#   RS_HARNESS_PI_PLANNER_THINKING    pi thinking level for it
#   RS_HARNESS_PI_WORK_MODEL          pi provider/model for a work session
#   RS_HARNESS_PI_WORK_THINKING       pi thinking level for it
#                                     (these eight: the project's record, read
#                                     with RS_HARNESS_SUBAGENTS only)
#   RS_HARNESS_BLOCK_WEB              1: the project blocks the agents' own web
#                                     (its record), whatever they are wired to;
#                                     anything else: it does not
#   RS_HARNESS_BLOCK_HANDMADE         1: the project blocks handmade subagents
#                                     (its record); anything else: it does not
#   RS_HARNESS_SEARCH_SERVERS         RS's search servers this agent is wired
#                                     to (`search`, `search-vpn`, space
#                                     separated; any other name is dropped):
#                                     what the web block's texts and tools name,
#                                     and without the block the general search
#                                     rule; pi's source-checker names them
#                                     either way
#   RS_HARNESS_ALDINE                 1: this agent is wired to Aldine, the
#                                     shared LaTeX editor (its rule); anything
#                                     else: it is not
#   RS_HARNESS_ANALYST_MCP            the MCP servers the project's own agents
#                                     are wired to (space separated), which pi's
#                                     analyst names (pi gives a child no MCP
#                                     server it does not name; Claude's analyst
#                                     inherits them)
#   PI_CODING_AGENT_DIR               pi's agent dir (default ~/.local/share/pi-agent/agent)
#
# Never fatal: it always exits 0. A file it could not write prints the line
# RS_HARNESS_INSTALL_FAILED on stdout, which the host turns into a warning.
# RS_HARNESS_CLAUDE_OLD / RS_HARNESS_PI_OLD say that the deployed Claude Code /
# RS rules extension for pi is present but too old for the lean roles (the
# roles keep working as before); an agent that is not deployed yet prints
# neither. RS_HARNESS_PI_ANALYST_OLD says the same of pi's analyst alone.
# RS_HARNESS_PI_LAB_OLD (RS_HARNESS_TRACKING only) says the deployed RS rules
# extension for pi is older than a lab project's helpers need.
# A collection skill that could not be brought to its switch prints one line,
# `RS_HARNESS_SKILL <kind> <id> [<folder>]` (skill_fault), which the host turns
# into a sentence of its own: the line above is for everything else.
set -u

SRC=$(cd "$(dirname "$0")" && pwd) || { echo RS_HARNESS_INSTALL_FAILED; exit 0; }
FAILED=0

warn() { echo "rs-harness: $*" >&2; }

# put DEST [MODE] — write stdin to DEST through a temp file beside it, with
# MODE (chmod's) set on the temp file before the rename when given. Returns
# non-zero on failure and never sets state itself: it often runs at the end of
# a pipeline, i.e. in a subshell, so every caller writes `put … || FAILED=1`.
put() {
    # A directory (or a link to one) on the destination would make `mv` move the
    # temp file INTO it and report success: refuse it as a failed write instead.
    # The temp name carries this run's pid: a box can run two installers at
    # once (its boot waiter and an Update's refresh), and a shared name would
    # let one truncate the file the other is renaming into place.
    if [ ! -d "$1" ] && mkdir -p "$(dirname "$1")" && cat > "$1.rs-tmp.$$" \
            && { [ -z "${2:-}" ] || chmod "$2" "$1.rs-tmp.$$"; } && mv -f "$1.rs-tmp.$$" "$1"; then
        return 0
    fi
    rm -f "$1.rs-tmp.$$"
    warn "could not write $1"
    return 1
}

# link DEST TARGET — make DEST a link to TARGET through a temp name beside it
# (the same refusal of a real directory as put; an existing file or link is
# replaced, never followed — a link is tested as a link, so one whose target is
# a folder is replaced too). TARGET may be absent: the agents then load nothing
# from it.
link() {
    if { [ -L "$1" ] || [ ! -d "$1" ]; } && mkdir -p "$(dirname "$1")" && ln -s "$2" "$1.rs-tmp.$$" \
            && mv -fT "$1.rs-tmp.$$" "$1"; then
        return 0
    fi
    rm -f "$1.rs-tmp.$$"
    warn "could not link $1"
    return 1
}

# ver_ok VALUE — a dotted run of numbers and nothing else.
ver_ok() {
    case "$1" in ''|*[!0-9.]*|.*|*.|*..*) return 1 ;; esac
    return 0
}
# ver_ge A B — A is at least B in version order.
ver_ge() {
    [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | head -n 1)" = "$2" ]
}

# The oldest Claude Code on which a role with `omitClaudeMd: true` starts
# without the session's instruction files: 2.1.322, the lowest build measured
# to honour it (2.1.258 ignores the key and would hand a lean role everything
# twice). The first RS rules extension for pi that builds a lean child's
# section: 0.8.0.
CLAUDE_LEAN_FLOOR=2.1.322
PI_LEAN_FLOOR=0.8.0
# The first RS rules extension for pi that also builds the analyst's lean
# section (an older one hands the analyst the session's whole text, memory
# rules included).
PI_ANALYST_LEAN_FLOOR=0.9.0
# The first RS rules extension for pi that holds a lab project's analyst
# through the tracking service (an older one runs rs-memory, which a lab
# project does not have, and loses the hold silently).
PI_LAB_FLOOR=0.11.0
# pi's analyst runs in the background with the longest deadline pi accepts: pi
# takes only a positive whole number of milliseconds up to 2147483647 (about
# 24.8 days; 0 and "none" are refused) and otherwise ends a background child
# after 30 minutes. RS has no reason to cut an analysis short, so the deadline
# is pi's own bound, not a number of RS's. A role with a chosen agent is a
# background child of pi too, on either agent, and takes the same deadline.
PI_ANALYST_TIMEOUT_MS=2147483647
# pi's default tools (its settings' `defaultTools` default). Naming an MCP
# server in a child's `tools:` makes that list strict, so the analyst's list
# names these too, to keep what a doer has.
PI_ANALYST_BUILTINS="read, bash, edit, write"
ROLES_DIR="$HOME/.claude/rs/roles"

# The charsets the host validates (rscore: the model catalog's aliases and
# effort levels, PI_MODEL_RE, PI_THINKING_LEVELS). `case` patterns, so a value
# can never smuggle a newline.
# The values are written double-quoted into the frontmatter (YAML 1.1 readers
# take a bare `off` as false); none of these charsets admits a quote or a
# backslash, so the quoting cannot be broken out of.
claude_tier_ok() {
    case "$1" in ''|*[!A-Za-z0-9._-]*) return 1 ;; esac
    return 0
}
# MIRROR of rscore.CLAUDE_MODEL_RE: the Agent's model may also be a full id or
# carry a suffix (`opus[1m]`).
claude_model_ok() {
    case "$1" in [!A-Za-z0-9]*|*[!][A-Za-z0-9._-]*) return 1 ;; esac
    return 0
}
pi_model_ok() {
    case "$1" in */*) ;; *) return 1 ;; esac
    case "${1%%/*}" in ''|*[!A-Za-z0-9._-]*) return 1 ;; esac
    case "${1#*/}" in ''|*[!A-Za-z0-9._:~@+/-]*) return 1 ;; esac
    return 0
}
pi_thinking_ok() {
    case "$1" in off|minimal|low|medium|high|xhigh|max) return 0 ;; esac
    return 1
}
# MIRROR of the model catalog's effort levels (models/catalog.json `efforts`).
claude_effort_ok() {
    case "$1" in low|medium|high|xhigh|max) return 0 ;; esac
    return 1
}

# MIRROR of rscore.HARNESS_SKILL_ID_RE and HARNESS_SKILL_ID_MAX (pi's rule for
# a skill's name).
skill_id_ok() {
    case "$1" in ''|*[!a-z0-9-]*|-*|*-|*--*) return 1 ;; esac
    [ "${#1}" -le 64 ]
}

# checked NAME VALUE TEST — VALUE when empty or valid, else "" plus a warning.
checked() {
    if [ -z "$2" ] || "$3" "$2"; then
        printf '%s' "$2"
    else
        warn "ignoring $1: not a valid value"
    fi
}

# Every source must be readable before anything is written: a missing one would
# otherwise leave a frontmatter-only agent file that reads as a success. A
# mode's own rule body, a test policy's and a writing style's, is checked when
# it is chosen, below.
for f in rs-role.py handmade-hook.sh agents/doer.md agents/checker.md agents/analyst.md agents/surveyor.md skill/SKILL.md modes/LIST skill-test/SKILL.md policies/LIST \
        skill-style/SKILL.md styles/LIST skills/LIST \
        skill-research/SKILL.md agents/source-checker.md skill-paper-check/SKILL.md skill-paper-check/SKILL-search.md skill-paper-check/bibpass.py \
        skill-roles/rs-plan.md skill-roles/rs-work.md skill-roles/shortcut.sh \
        agents/analyst-search.md agents/source-checker-search.md rules/search.md rules/search-default.md \
        agents/analyst-search-none.md agents/source-checker-search-none.md rules/search-only.md rules/search-none.md \
        agents/analyst-lab.md agents/analyst-search-lab.md rules/search-lab.md skill-lab/SKILL.md \
        skill-roles/rs-plan-lab.md skill-roles/rs-work-lab.md skill-roles/shortcut-lab.sh; do
    if [ ! -r "$SRC/$f" ]; then
        warn "the shipped file $f is missing; nothing installed"
        echo RS_HARNESS_INSTALL_FAILED
        exit 0
    fi
done

# The mode: none, or one whose rule body this suite carries. Its characters
# first (MIRROR of rscore.HARNESS_MODE_ID_RE: lowercase words joined by single
# hyphens), since the value becomes a path below and a newline must never
# reach it; then the file.
MODE=${RS_HARNESS_MODE:-none}
case "$MODE" in
    none) ;;
    [a-z]*[!a-z0-9-]*|*--*|*-|[!a-z]*) warn "unknown working mode; using none"; MODE=none ;;
    *) [ -r "$SRC/modes/$MODE.md" ] || { warn "unknown working mode; using none"; MODE=none; } ;;
esac
# The test policy: light (the default: no rule), or one whose rule body this
# suite carries — checked the same way as the mode, characters first.
POLICY=${RS_HARNESS_TEST_POLICY:-light}
case "$POLICY" in
    light) ;;
    [a-z]*[!a-z0-9-]*|*--*|*-|[!a-z]*) warn "unknown test policy; using light"; POLICY=light ;;
    *) [ -r "$SRC/policies/$POLICY.md" ] || { warn "unknown test policy; using light"; POLICY=light; } ;;
esac
# The writing style: none (the default: no rule), or one whose text this suite
# carries — checked the same way as the mode, characters first.
STYLE=${RS_HARNESS_STYLE:-none}
case "$STYLE" in
    none) ;;
    [a-z]*[!a-z0-9-]*|*--*|*-|[!a-z]*) warn "unknown writing style; using none"; STYLE=none ;;
    *) [ -r "$SRC/styles/$STYLE.md" ] || { warn "unknown writing style; using none"; STYLE=none; } ;;
esac
DOER_MODEL=$(checked RS_HARNESS_DOER_MODEL "${RS_HARNESS_DOER_MODEL:-}" claude_tier_ok)
CHECKER_MODEL=$(checked RS_HARNESS_CHECKER_MODEL "${RS_HARNESS_CHECKER_MODEL:-}" claude_tier_ok)
PI_DOER_MODEL=$(checked RS_HARNESS_PI_DOER_MODEL "${RS_HARNESS_PI_DOER_MODEL:-}" pi_model_ok)
PI_DOER_THINKING=$(checked RS_HARNESS_PI_DOER_THINKING "${RS_HARNESS_PI_DOER_THINKING:-}" pi_thinking_ok)
PI_CHECKER_MODEL=$(checked RS_HARNESS_PI_CHECKER_MODEL "${RS_HARNESS_PI_CHECKER_MODEL:-}" pi_model_ok)
PI_CHECKER_THINKING=$(checked RS_HARNESS_PI_CHECKER_THINKING "${RS_HARNESS_PI_CHECKER_THINKING:-}" pi_thinking_ok)

# The subagents' model per agent: the Doer's, else the Agent's recorded one.
AGENT_MODEL=$(checked RS_HARNESS_AGENT_MODEL "${RS_HARNESS_AGENT_MODEL:-}" claude_model_ok)
PI_AGENT_MODEL=$(checked RS_HARNESS_PI_AGENT_MODEL "${RS_HARNESS_PI_AGENT_MODEL:-}" pi_model_ok)
SUBAGENT_MODEL=${DOER_MODEL:-$AGENT_MODEL}
PI_SUBAGENT_MODEL=${PI_DOER_MODEL:-$PI_AGENT_MODEL}

# The helper roles: only when the host says the project's record asks for
# them (a box, and every other project, never gets them).
SUBAGENTS=0
[ "${RS_HARNESS_SUBAGENTS:-}" = 1 ] && SUBAGENTS=1
# The project's two blocks: the agents' own web, and handmade subagents.
BLOCK_WEB=0
[ "${RS_HARNESS_BLOCK_WEB:-}" = 1 ] && BLOCK_WEB=1
BLOCK_HANDMADE=0
[ "${RS_HARNESS_BLOCK_HANDMADE:-}" = 1 ] && BLOCK_HANDMADE=1
# The lab type's own texts in place of the researcher's: only beside the
# helper roles (a lab project's record carries both).
TRACKING=0
[ "$SUBAGENTS" = 1 ] && [ "${RS_HARNESS_TRACKING:-}" = 1 ] && TRACKING=1
# Their models (the project's record; unset: the subagents' model above).
ANALYST_MODEL=$(checked RS_HARNESS_ANALYST_MODEL "${RS_HARNESS_ANALYST_MODEL:-}" claude_tier_ok)
ANALYST_EFFORT=$(checked RS_HARNESS_ANALYST_EFFORT "${RS_HARNESS_ANALYST_EFFORT:-}" claude_effort_ok)
SURVEYOR_MODEL=$(checked RS_HARNESS_SURVEYOR_MODEL "${RS_HARNESS_SURVEYOR_MODEL:-}" claude_tier_ok)
SURVEYOR_EFFORT=$(checked RS_HARNESS_SURVEYOR_EFFORT "${RS_HARNESS_SURVEYOR_EFFORT:-}" claude_effort_ok)
PI_ANALYST_MODEL=$(checked RS_HARNESS_PI_ANALYST_MODEL "${RS_HARNESS_PI_ANALYST_MODEL:-}" pi_model_ok)
PI_ANALYST_THINKING=$(checked RS_HARNESS_PI_ANALYST_THINKING "${RS_HARNESS_PI_ANALYST_THINKING:-}" pi_thinking_ok)
# The session roles' models (the project's record; unset: the role's skill
# and shortcut name no model, so the agent starts on its own).
PLANNER_MODEL=$(checked RS_HARNESS_PLANNER_MODEL "${RS_HARNESS_PLANNER_MODEL:-}" claude_tier_ok)
PLANNER_EFFORT=$(checked RS_HARNESS_PLANNER_EFFORT "${RS_HARNESS_PLANNER_EFFORT:-}" claude_effort_ok)
WORK_MODEL=$(checked RS_HARNESS_WORK_MODEL "${RS_HARNESS_WORK_MODEL:-}" claude_tier_ok)
WORK_EFFORT=$(checked RS_HARNESS_WORK_EFFORT "${RS_HARNESS_WORK_EFFORT:-}" claude_effort_ok)
PI_PLANNER_MODEL=$(checked RS_HARNESS_PI_PLANNER_MODEL "${RS_HARNESS_PI_PLANNER_MODEL:-}" pi_model_ok)
PI_PLANNER_THINKING=$(checked RS_HARNESS_PI_PLANNER_THINKING "${RS_HARNESS_PI_PLANNER_THINKING:-}" pi_thinking_ok)
PI_WORK_MODEL=$(checked RS_HARNESS_PI_WORK_MODEL "${RS_HARNESS_PI_WORK_MODEL:-}" pi_model_ok)
PI_WORK_THINKING=$(checked RS_HARNESS_PI_WORK_THINKING "${RS_HARNESS_PI_WORK_THINKING:-}" pi_thinking_ok)
# The paper check (its skill and the source-checker role): only when the host
# says this agent gets it.
PAPER_CHECK=0
[ "${RS_HARNESS_PAPER_CHECK:-}" = 1 ] && PAPER_CHECK=1
PAPER_CHECK_BY_TYPE=${RS_HARNESS_PAPER_CHECK_BY_TYPE:-$PAPER_CHECK}
# The servers pi's analyst names, each re-checked against the server-name
# charset the host validates (MIRROR of mcp_servers.NAME_RE: a lowercase
# letter, then lowercase letters, digits and hyphens).
# The list is split on blanks with filename expansion off (a `*` stays a word,
# which the check refuses).
ANALYST_MCP=
set -f
for s in ${RS_HARNESS_ANALYST_MCP:-}; do
    case "$s" in
        [a-z]*[!a-z0-9-]*|[!a-z]*) warn "ignoring an MCP server name in RS_HARNESS_ANALYST_MCP: not a valid name" ;;
        *) ANALYST_MCP="$ANALYST_MCP, mcp:$s" ;;
    esac
done
set +f
# RS's search servers this agent is wired to, for the search rules, the web
# block's texts and tools and pi's source-checker: only the two names count
# (MIRROR of search.MCP_SERVER_NAME and search.MCP_VPN_SERVER_NAME), anything
# else is dropped with a warning. Split the same way as the list above; the
# rule names them in a fixed order.
SEARCH_ON=0
SEARCH_VPN_ON=0
set -f
for s in ${RS_HARNESS_SEARCH_SERVERS:-}; do
    case "$s" in
        search) SEARCH_ON=1 ;;
        search-vpn) SEARCH_VPN_ON=1 ;;
        *) warn "ignoring a name in RS_HARNESS_SEARCH_SERVERS: not one of RS's search servers" ;;
    esac
done
set +f
SEARCH_NAMES=
if [ "$SEARCH_ON" = 1 ] && [ "$SEARCH_VPN_ON" = 1 ]; then
    SEARCH_NAMES='`search` and `search-vpn`'
elif [ "$SEARCH_ON" = 1 ]; then
    SEARCH_NAMES='`search`'
elif [ "$SEARCH_VPN_ON" = 1 ]; then
    SEARCH_NAMES='`search-vpn`'
fi
# The search service's tools as Claude Code names those of the user-scope MCP
# servers (measured on 2.1.325: mcp__<server>__<tool>).
SEARCH_TOOLS=
[ "$SEARCH_ON" != 1 ] || SEARCH_TOOLS="mcp__search__search_submit, mcp__search__search_check, mcp__search__search_wait, mcp__search__search_collect"
[ "$SEARCH_VPN_ON" != 1 ] || SEARCH_TOOLS="$SEARCH_TOOLS${SEARCH_TOOLS:+, }mcp__search-vpn__search_submit, mcp__search-vpn__search_check, mcp__search-vpn__search_wait, mcp__search-vpn__search_collect"
CLAUDE_ROLES="doer checker"
PI_ROLES="doer checker"
if [ "$SUBAGENTS" = 1 ]; then
    CLAUDE_ROLES="$CLAUDE_ROLES analyst"
    [ "$BLOCK_WEB" = 1 ] || CLAUDE_ROLES="$CLAUDE_ROLES surveyor"
    PI_ROLES="$PI_ROLES analyst"
fi

HAS_CLAUDE=0
HAS_PI=0
for a in $(printf '%s' "${RS_HARNESS_AGENTS:-}" | tr ',' ' '); do
    case "$a" in
        claude) HAS_CLAUDE=1 ;;
        pi) HAS_PI=1 ;;
    esac
done

# role_agent NAME VALUE — the agent chosen for a role when empty or one this
# container runs, else "" plus a warning.
role_agent() {
    case "$HAS_CLAUDE:$HAS_PI:$2" in
        ?:?:) ;;
        1:?:claude|?:1:pi|1:1:switched) printf '%s' "$2" ;;
        ?:?:claude|?:?:pi) warn "ignoring $1: $2 is not one of this container's agents" ;;
        *) warn "ignoring $1: not a valid value" ;;
    esac
}
DOER_AGENT=$(role_agent RS_HARNESS_DOER_AGENT "${RS_HARNESS_DOER_AGENT:-}")
CHECKER_AGENT=$(role_agent RS_HARNESS_CHECKER_AGENT "${RS_HARNESS_CHECKER_AGENT:-}")
ANALYST_AGENT=
SURVEYOR_AGENT=
if [ "$SUBAGENTS" = 1 ]; then
    ANALYST_AGENT=$(role_agent RS_HARNESS_ANALYST_AGENT "${RS_HARNESS_ANALYST_AGENT:-}")
    [ "$BLOCK_WEB" = 1 ] || SURVEYOR_AGENT=$(role_agent RS_HARNESS_SURVEYOR_AGENT "${RS_HARNESS_SURVEYOR_AGENT:-}")
    if [ -n "$SURVEYOR_AGENT" ] && [ "$SURVEYOR_AGENT" != claude ]; then
        warn "ignoring RS_HARNESS_SURVEYOR_AGENT: pi has no surveyor"
        SURVEYOR_AGENT=
    fi
fi
RS_ROLE_CMD="$HOME/.local/bin/rs-role"
# Where rs-role finds an agent's own definition of a role that runs on the other
# one (MIRROR of rs-role.py's CLAUDE_KEPT_ROLES and PI_KEPT_ROLES).
CLAUDE_KEPT_ROLES="$HOME/.claude/rs/role-agents"
PI_KEPT_ROLES="$HOME/.local/share/pi-agent/rs/role-agents"

DOER_DESC="Implements one unit of work from a self-contained brief (shipped by RS)."
CHECKER_DESC="Reviews a change or a plan read-only - verifies against the code, asserts defects, flags forks (shipped by RS)."
CHECKER_TOOLS="Read, Grep, Glob"        # Claude Code's

ANALYST_DESC="Carries out one analysis from a self-contained brief, in the background, and reports its result files (shipped by RS)."
SURVEYOR_DESC="Answers one survey question from the web, in the background, with a written summary and its sources (shipped by RS)."
SOURCE_CHECKER_DESC="Checks one cited source against the sentences that cite it, or finds references for one uncited sentence, in the background (shipped by RS)."

# The sources that differ by project type: the researcher's, or under
# RS_HARNESS_TRACKING the lab type's (its analyst records into the project's
# research record, its session roles and rs-mode skill use rs-track).
ANALYST_SRC=agents/analyst.md
ANALYST_SEARCH_SRC=agents/analyst-search.md
SEARCH_RULE_SRC=rules/search-only.md
[ "$SUBAGENTS" != 1 ] || SEARCH_RULE_SRC=rules/search.md
ROLE_SKILL_SUFFIX=
SHORTCUT_SRC=skill-roles/shortcut.sh
SWITCH_SKILL_SRC=skill-research/SKILL.md
if [ "$TRACKING" = 1 ]; then
    ANALYST_DESC="Carries out one analysis from a self-contained brief, in the background, and records what it finds in the project's research record (shipped by RS)."
    ANALYST_SRC=agents/analyst-lab.md
    ANALYST_SEARCH_SRC=agents/analyst-search-lab.md
    SEARCH_RULE_SRC=rules/search-lab.md
    ROLE_SKILL_SUFFIX=-lab
    SHORTCUT_SRC=skill-roles/shortcut-lab.sh
    SWITCH_SKILL_SRC=skill-lab/SKILL.md
fi
SC_SEARCH_SRC=agents/source-checker-search.md
# The web block with neither search server wired: no text names its tools.
if [ -z "$SEARCH_NAMES" ]; then
    ANALYST_SEARCH_SRC=agents/analyst-search-none.md
    SEARCH_RULE_SRC=rules/search-none.md
    SC_SEARCH_SRC=agents/source-checker-search-none.md
fi

# search_text FILE — one of the suite's search texts, with the wired search
# servers named where it has their marker.
search_text() {
    sed "s/{{RS_SEARCH_SERVERS}}/$SEARCH_NAMES/g" "$SRC/$1"
}

# remove FILE — one file of RS's, by name, when it is there.
remove() {
    if [ -e "$1" ] && ! rm -f "$1"; then
        warn "could not remove $1"
        FAILED=1
    fi
}

# skill_files FILE ID — the files FILE (skills/LIST or an agent's record: a line
# a skill, its id and then its files) gives the skill ID; nothing when it does
# not name it.
skill_files() {
    [ ! -f "$1" ] || sed -n "s/^$2 //p" "$1"
}

# kit_skill_files ID — the files this suite has for the skill ID: those
# skills/LIST gives it (RS's own), or SKILL.md for one of the user's, whose text
# is skills/<id>/SKILL.md and which has no line there, so that the host can add
# one to a suite already in a project; nothing when it has neither. The host
# looks for this function's name before it does (rscore.KIT_TAKES_USER_SKILLS).
kit_skill_files() {
    KS_FILES=$(skill_files "$SRC/skills/LIST" "$1")
    [ -n "$KS_FILES" ] || [ ! -r "$SRC/skills/$1/SKILL.md" ] || KS_FILES=SKILL.md
    [ -z "$KS_FILES" ] || printf '%s\n' "$KS_FILES"
}

# skill_fault KIND ID [FOLDER] — one collection skill's fault, for the host
# (parsed by rscore._harness_skill_faults): `foreign`, FOLDER (or the paper
# check's role file) has the skill's name and RS did not write it; `left`, the skill was taken away and FOLDER holds files
# RS did not write; `missing`, this suite does not carry the skill.
skill_fault() {
    echo "RS_HARNESS_SKILL $*"
}

# The collection's skills that are on, split the same way as the lists of
# servers above. One this suite does not carry is reported here, once, and
# stays in the list: an installed copy of it is not removed.
SKILLS_ON=
set -f
for s in ${RS_HARNESS_SKILLS:-}; do
    if ! skill_id_ok "$s"; then
        warn "ignoring a skill name in RS_HARNESS_SKILLS: not a valid name"
        continue
    fi
    SKILLS_ON="$SKILLS_ON $s"
    if [ -z "$(kit_skill_files "$s")" ]; then
        warn "this project's copy of RS does not hold the skill $s, so it was not installed"
        skill_fault missing "$s"
    fi
done
set +f

# skill_clear DIR FILE... — remove the named files from a skill's folder, then
# each sub-folder their paths name, deepest first, when it is empty.
skill_clear() {
    SC_DIR=$1
    shift
    for f in "$@"; do
        remove "$SC_DIR/$f"
    done
    for f in "$@"; do
        while [ "${f%/*}" != "$f" ]; do
            f=${f%/*}
            rmdir "$SC_DIR/$f" 2>/dev/null
        done
    done
}

# paper_check_state DIR RECORD ROLE — what this run does with the paper check
# for one agent, before its role file ROLE and its folder under DIR are written:
# PC_HERE is 1 when the agent gets it. Given, with a folder or a role of the
# user's in its place: a fault, and nothing is written. RECORD names it before
# any of its files is written, and names a folder of RS's from before RECORD
# held it (PAPER_CHECK_BY_TYPE), so skill_collection treats it like any other
# skill. Not given: RS's role is removed here, the folder by skill_collection.
paper_check_state() {
    PC_HERE=0
    PC_DIR=$1/paper-check
    PC_NOTED=$(skill_files "$2" paper-check)
    if [ "$PAPER_CHECK" = 1 ] && [ -z "$PC_NOTED" ] && [ "$PAPER_CHECK_BY_TYPE" != 1 ]; then
        for f in "$PC_DIR" "$3"; do
            [ -e "$f" ] || [ -L "$f" ] || continue
            warn "the paper check was not installed: RS did not write $f, which has its name. Rename or remove it and switch the skill on again"
            skill_fault foreign paper-check "$f"
            return 0
        done
    fi
    if [ -z "$PC_NOTED" ] && { [ "$PAPER_CHECK" = 1 ] || { [ "$PAPER_CHECK_BY_TYPE" = 1 ] \
            && { [ -e "$PC_DIR/SKILL.md" ] || [ -e "$PC_DIR/bibpass.py" ]; }; }; }; then
        PC_RECORD=$([ ! -f "$2" ] || cat "$2")
        if ! printf '%s\n' ${PC_RECORD:+"$PC_RECORD"} \
                "paper-check $(skill_files "$SRC/skills/LIST" paper-check)" | put "$2"; then
            FAILED=1
            return 0
        fi
    fi
    if [ "$PAPER_CHECK" = 1 ]; then
        PC_HERE=1
    elif [ -n "$PC_NOTED" ] || [ "$PAPER_CHECK_BY_TYPE" = 1 ]; then
        remove "$3"
    fi
}

# skill_collection DIR RECORD — the collection's skills in an agent's skills
# folder DIR, the paper check among them when PC_HERE is 1 (paper_check_state):
# those RECORD names that are no longer on are removed, then those
# that are on are written. The new record is written whole before any skill's
# files, and a skill's folder is looked at before the record is read, so neither
# a run that was cut off nor one running beside this one leaves a folder of RS's
# that the record does not name.
skill_collection() {
    set -f
    CO_ON=$SKILLS_ON
    [ "$PC_HERE" != 1 ] || CO_ON="$CO_ON paper-check"
    CO_RECORD=
    CO_PUT=
    if [ -f "$2" ]; then
        while read -r id files; do
            case " $CO_ON " in *" $id "*) continue ;; esac
            skill_clear "$1/$id" $files
            [ -d "$1/$id" ] || continue
            rmdir "$1/$id" 2>/dev/null && continue
            if [ -n "$(ls -A "$1/$id")" ]; then
                warn "the skill $id was taken away, but its folder $1/$id holds files RS did not write, so it was left in place"
                skill_fault left "$id" "$1/$id"
            else
                warn "could not remove $1/$id"
                FAILED=1
            fi
        done < "$2"
    fi
    for id in $CO_ON; do
        if { [ -e "$1/$id" ] || [ -L "$1/$id" ]; } && [ -z "$(skill_files "$2" "$id")" ]; then
            warn "the skill $id was not installed: RS did not write the folder $1/$id, which has its name. Rename or remove that folder and switch the skill on again"
            skill_fault foreign "$id" "$1/$id"
            continue
        fi
        old=$(skill_files "$2" "$id")
        files=$(kit_skill_files "$id")
        if [ -n "$files" ]; then
            CO_PUT="$CO_PUT $id"
            for f in $old; do
                case " $files " in *" $f "*) ;; *) skill_clear "$1/$id" "$f" ;; esac
            done
        else
            files=$old
        fi
        [ -z "$files" ] || CO_RECORD="$CO_RECORD$id $files
"
    done
    if [ -z "$CO_RECORD" ]; then
        remove "$2"
    elif ! printf '%s' "$CO_RECORD" | put "$2"; then
        FAILED=1
        CO_PUT=
    fi
    for id in $CO_PUT; do
        if [ "$id" = paper-check ]; then
            skill_paper_check "$1/$id"
            continue
        fi
        for f in $(kit_skill_files "$id"); do
            put "$1/$id/$f" < "$SRC/skills/$id/$f" || FAILED=1
        done
    done
    set +f
}

# mode_text FILE — a staged mode's rule body; after it, in a container with both
# agents, when the mode uses a role with a chosen agent, how a session of either
# agent launches it and what it does when that fails (one text: both agents load
# the same file). What a mode uses is its subagents line (MIRROR of
# rscore.harness_subagents_line), which every staged mode's text carries.
mode_text() {
    cat "$1"
    [ "$HAS_CLAUDE:$HAS_PI" = 1:1 ] || return 0
    MT_USES=$(grep "^This mode's subagents: " "$1")
    MT_PI=
    MT_CLAUDE=
    MT_SWITCHED=
    for role in doer checker; do
        case "$MT_USES" in *"\`$role\`"*) ;; *) continue ;; esac
        case "$role:$DOER_AGENT:$CHECKER_AGENT" in
            doer:switched:*|checker:*:switched) MT_SWITCHED="$MT_SWITCHED${MT_SWITCHED:+ and }\`$role\`" ;;
            doer:pi:*|checker:*:pi) MT_PI="$MT_PI${MT_PI:+ and }\`$role\`" ;;
            doer:claude:*|checker:*:claude) MT_CLAUDE="$MT_CLAUDE${MT_CLAUDE:+ and }\`$role\`" ;;
        esac
    done
    [ -n "$MT_PI$MT_CLAUDE$MT_SWITCHED" ] || return 0
    [ -z "$MT_SWITCHED" ] || printf '%s\n' '' "**Launching $MT_SWITCHED: Switched.** In Claude Code, write the brief to a file and run \`rs-role <role> <file>\` as a background command: pi runs the role and the command prints its report. In pi, launch the subagent as always: it runs on Claude Code."
    [ -z "$MT_PI" ] || printf '%s\n' '' "**Launching $MT_PI: on pi.** The user chose pi for this, whichever agent this session runs on. In pi, launch the subagent as always. In Claude Code there is no subagent of that name: write the brief to a file and run \`rs-role <role> <file>\` as a background command; what it prints is the report."
    [ -z "$MT_CLAUDE" ] || printf '%s\n' '' "**Launching $MT_CLAUDE: on Claude Code.** The user chose Claude Code for this, whichever agent this session runs on. Launch the subagent as always, in Claude Code and in pi."
    printf '%s\n' '' "A role that runs on the other agent than this session cannot be sent a follow-up message, so a fix goes in a fresh launch." \
        '' "**If the launch of a role with a chosen agent fails,** tell the user the error and ask whether to run the role once on the other agent. Only on the user's yes, which covers that one run, write the brief to a file and run \`rs-role --on <agent> <role> <file>\` (in Claude Code as a background command; in pi leave out the bash tool's \`timeout\`, which would end the role), where \`<agent>\` is \`claude\` for a role on pi and \`pi\` for a role on Claude Code; what it prints is the report. Without a yes, never replace the role with another agent or do its work yourself."
}

# skill DIR — the mode-switch skill (named rs-mode; its folder keeps the name
# harness, so nothing is ever removed) with its own copy of every staged mode's
# rule body. A researcher project's rs-mode is the research one: it
# switches the session's subagents and checks, and carries their text itself;
# a lab project's is the lab one (its helpers, through rs-track).
skill() {
    SKILL_SRC=skill/SKILL.md
    if [ "$SUBAGENTS" = 1 ]; then
        SKILL_SRC=$SWITCH_SKILL_SRC
    fi
    put "$1/SKILL.md" < "$SRC/$SKILL_SRC" || FAILED=1
    for m in "$SRC"/modes/*.md; do
        [ -r "$m" ] || continue
        mode_text "$m" | put "$1/modes/${m##*/}" || FAILED=1
    done
}

# skill_test DIR — the test-policy switch skill (rs-test) with its own copy of
# every staged test policy's rule body.
skill_test() {
    put "$1/SKILL.md" < "$SRC/skill-test/SKILL.md" || FAILED=1
    for p in "$SRC"/policies/*.md; do
        [ -r "$p" ] || continue
        put "$1/policies/${p##*/}" < "$p" || FAILED=1
    done
}

# skill_style DIR — the writing-style switch skill (rs-style) with its own copy
# of every staged writing style's text.
skill_style() {
    put "$1/SKILL.md" < "$SRC/skill-style/SKILL.md" || FAILED=1
    for s in "$SRC"/styles/*.md; do
        [ -r "$s" ] || continue
        put "$1/styles/${s##*/}" < "$s" || FAILED=1
    done
}

# skill_paper_check DIR — the paper-check skill with its bibliography pass; under
# the web block the skill's text also says not to run that pass.
skill_paper_check() {
    {
        cat "$SRC/skill-paper-check/SKILL.md"
        [ "$BLOCK_WEB" != 1 ] || cat "$SRC/skill-paper-check/SKILL-search.md"
    } | put "$1/SKILL.md" || FAILED=1
    put "$1/bibpass.py" < "$SRC/skill-paper-check/bibpass.py" || FAILED=1
}

# analyst_text — the analyst's text, with the search service's line under the
# web block, and the writing style's section when one other than
# none is set: the analyst starts without the session's rules, so the style's
# rule never reaches it, and the user reads what it writes up or records.
analyst_text() {
    cat "$SRC/$ANALYST_SRC"
    [ "$BLOCK_WEB" != 1 ] || search_text "$ANALYST_SEARCH_SRC"
    if [ "$STYLE" != none ]; then
        printf '%s\n' '' "## Writing style: $STYLE" '' \
            'The user reads what you write up or record directly, so write its prose in the style below. The style changes how that text is written, never what your instructions above ask a write-up or a record entry to contain; it does not apply to your code, your commands or your final answer to the session that launched you.' ''
        cat "$SRC/styles/$STYLE.md"
    fi
}

# web_deny — Claude's own web search and page fetch in the user settings'
# permissions.deny under the web block. The names
# RS added (never one that was there before) are recorded first, so that a
# failed settings write leaves nothing unrecorded; once the block is
# off, only the recorded names (and only these two) are removed, then the
# record. A settings file whose permissions or deny is not of the shape Claude
# Code reads fails (jq), and is left as it was. No settings file: nothing to
# do while Claude Code is not deployed here yet (an Update that adds it runs
# this first), a failure once it is.
WEB_TOOLS='["WebSearch","WebFetch"]'
WEB_DENY_RECORD="$HOME/.claude/rs/web-deny.json"
web_deny() {
    CS="$HOME/.claude/settings.json"
    if [ "$BLOCK_WEB" = 1 ]; then
        if [ ! -f "$CS" ]; then
            [ -L "$HOME/.local/bin/claude" ] || [ -e "$HOME/.local/bin/claude" ] || return 0
            warn "no $CS to deny Claude's web tools in"
            return 1
        fi
        WD_OLD='[]'
        if [ -f "$WEB_DENY_RECORD" ]; then
            WD_OLD=$(cat "$WEB_DENY_RECORD") || return 1
        fi
        WD_ADD=$(jq -c --argjson t "$WEB_TOOLS" '$t - ((.permissions // {}).deny // [])' "$CS") || return 1
        WD_REC=$(jq -cn --argjson a "$WD_OLD" --argjson b "$WD_ADD" --argjson t "$WEB_TOOLS" \
            '($a + $b) | map(select(. as $n | $t | index($n) != null)) | unique') || return 1
        printf '%s\n' "$WD_REC" | put "$WEB_DENY_RECORD" || return 1
        [ "$WD_ADD" != '[]' ] || return 0
        WD_NEW=$(jq --argjson a "$WD_ADD" '.permissions.deny = ((.permissions.deny // []) + $a)' "$CS") || return 1
        printf '%s\n' "$WD_NEW" | put "$CS"
        return
    fi
    [ -f "$WEB_DENY_RECORD" ] || return 0
    if [ -f "$CS" ]; then
        WD_OLD=$(cat "$WEB_DENY_RECORD") || return 1
        WD_NEW=$(jq --argjson r "$WD_OLD" --argjson t "$WEB_TOOLS" \
            '($r | map(select(. as $n | $t | index($n) != null))) as $r
             | if (.permissions.deny // null) == null then .
               else .permissions.deny -= $r
                    | if .permissions.deny == [] then del(.permissions.deny) else . end end' "$CS") \
            || return 1
        printf '%s\n' "$WD_NEW" | put "$CS" || return 1
    fi
    rm -f "$WEB_DENY_RECORD" || { warn "could not remove $WEB_DENY_RECORD"; return 1; }
}

# The hook on Claude's Agent tool: the model for Explore and Plan, which ignore
# CLAUDE_CODE_SUBAGENT_MODEL, when the launch names none. The text is constant
# (the model comes from that variable, which a hook sees), so RS finds its hook
# by its exact command. The tool takes a tier's name only and refuses the launch
# for anything else, so a full id or `opus[1m]` gives its tier, and a model of
# no known tier gives nothing. An agent file of the user's that defines the name
# replaces the built-in one and keeps its own model (without one, the variable
# gives it), so there the hook does nothing: $own lists the names defined where
# Claude Code reads agents (measured on 2.1.325: the home's folder, each folder
# from the session's start up to the repository's root, and the main clone's for
# a worktree without one; a file counts with a name and a description in its
# header). It prints nothing and succeeds on any failure.
SUBAGENT_HOOK=$(cat <<'EOF'
{ d=$CLAUDE_PROJECT_DIR
set -- "$HOME/.claude/agents"
while [ "${d#/}" != "$d" ]; do set -- "$@" "$d/.claude/agents"; [ -e "$d/.git" ] && break; d=${d%/*}; done
[ -d "$d/.claude/agents" ] || set -- "$@" "$(git -C "$d" rev-parse --path-format=absolute --git-common-dir)/../.claude/agents"
own=$(find -L "$@" -type f -name '*.md' -exec awk '
  FNR == 1 { head = /^---/; name = said = ""; next }
  head && /^---/ { if (said) print name; head = 0 }
  head && /^description:/ { said = 1 }
  head && sub(/^name:[ \t]*/, "") { gsub(/["\047]|[ \t\r]+$/, ""); name = $0 }' {} +)
jq -c --arg m "$CLAUDE_CODE_SUBAGENT_MODEL" --arg own "$own" 'first(("opus", "sonnet", "haiku", "fable") as $t | select($m | contains($t)) | $t) as $t | .tool_input as $i | select(($i.subagent_type | IN("Explore", "Plan")) and ($i.model // "") == "" and ($own | split("\n") | index($i.subagent_type) | not)) | {hookSpecificOutput: {hookEventName: "PreToolUse", permissionDecision: "allow", updatedInput: ($i + {model: $t})}}'
} 2>/dev/null || :
EOF
)
SUBAGENT_HOOK_ADD='if any(.hooks.PreToolUse[]?; .matcher == "Agent" and any(.hooks[]?; .command == $c)) then .
    else .hooks.PreToolUse += [{matcher: "Agent", hooks: [{type: "command", command: $c}]}] end'
SUBAGENT_HOOK_DROP='if any(.hooks.PreToolUse[]?.hooks[]?; .command == $c) then
    .hooks.PreToolUse |= map(if any(.hooks[]?; .command == $c)
        then .hooks |= map(select(.command != $c)) | select(.hooks != []) else . end)
    | if .hooks.PreToolUse == [] then del(.hooks.PreToolUse) else . end
    | if .hooks == {} then del(.hooks) else . end else . end'

# The handmade block's hook on the tools of Claude's that start a subagent by
# type or schedule a prompt that can: the script handmade-hook.sh, laid beside
# the list of RS's agent files it reads (HANDMADE_LIST). A script that is
# missing or fails blocks the call (exit 2). The entry's text is constant, so RS
# finds it by its exact command.
HANDMADE_LIST="$HOME/.claude/rs/handmade-block"
HANDMADE_SCRIPT="$HOME/.claude/rs/handmade-hook.sh"
HANDMADE_HOOK='h="$HOME/.claude/rs/handmade-hook.sh"; [ -r "$h" ] && sh "$h" || { echo "RS could not check this call against the block on handmade subagents." >&2; exit 2; }'
HANDMADE_HOOK_ADD='if any(.hooks.PreToolUse[]?.hooks[]?; .command == $c) then .
    else .hooks.PreToolUse += [{matcher: "Agent|Workflow|Skill|CronCreate|ScheduleWakeup", hooks: [{type: "command", command: $c}]}] end'

# handmade_block — the handmade block in Claude's settings: the list of RS's
# agent files (the roles written, HANDMADE_ROLES) and the script first, then the
# hook; off, the hook first. No settings file: as web_deny.
handmade_block() {
    CS="$HOME/.claude/settings.json"
    if [ "$BLOCK_HANDMADE" = 1 ]; then
        for role in $HANDMADE_ROLES; do
            printf '%s\n' "$HOME/.claude/agents/$role.md"
        done | put "$HANDMADE_LIST" || return 1
        put "$HANDMADE_SCRIPT" < "$SRC/handmade-hook.sh" || return 1
        if [ ! -f "$CS" ]; then
            [ -L "$HOME/.local/bin/claude" ] || [ -e "$HOME/.local/bin/claude" ] || return 0
            warn "no $CS to write the block on handmade subagents in"
            return 1
        fi
        HB_PROG=$HANDMADE_HOOK_ADD
    else
        [ -f "$HANDMADE_LIST" ] || [ -f "$HANDMADE_SCRIPT" ] || return 0
        HB_PROG=$SUBAGENT_HOOK_DROP
    fi
    if [ -f "$CS" ]; then
        HB_NOW=$(jq . "$CS") || return 1
        HB_NEW=$(jq --arg c "$HANDMADE_HOOK" "$HB_PROG" "$CS") || return 1
        if [ "$HB_NEW" != "$HB_NOW" ]; then
            printf '%s\n' "$HB_NEW" | put "$CS" || return 1
        fi
    fi
    [ "$BLOCK_HANDMADE" = 1 ] || rm -f "$HANDMADE_LIST" "$HANDMADE_SCRIPT" \
        || { warn "could not remove $HANDMADE_LIST or $HANDMADE_SCRIPT"; return 1; }
}

# subagent_model AGENT FILE RECORD KEY MODEL ADD DROP — MODEL at KEY (a jq path)
# in the agent's settings FILE, with the jq programs ADD and DROP for what goes
# with it. The value RS writes is recorded first (empty when it was there
# before). No MODEL: only a value that is still the recorded one is removed,
# then the record. No settings file: as web_deny. A file jq cannot read or
# change fails and is left as it was; one that already says it is not written.
subagent_model() {
    if [ ! -f "$2" ]; then
        if [ -n "$5" ] && { [ -L "$HOME/.local/bin/$1" ] || [ -e "$HOME/.local/bin/$1" ]; }; then
            warn "no $2 to write the subagents' model in"
            return 1
        fi
        return 0
    fi
    if [ -n "$5" ]; then
        SM_OLD=$(jq -r --argjson k "$4" 'getpath($k) // ""' "$2") || return 1
        if [ "$SM_OLD" != "$5" ]; then
            printf '%s\n' "$5" | put "$3" || return 1
        elif [ ! -f "$3" ]; then
            printf '\n' | put "$3" || return 1
        fi
        SM_PROG="setpath(\$k; \$m) | $6"
    else
        [ -f "$3" ] || return 0
        SM_OLD=$(cat "$3") || return 1
        SM_PROG="(if \$m != \"\" and getpath(\$k) == \$m then delpaths([\$k])
            | if getpath(\$k[:1]) == {} then delpaths([\$k[:1]]) else . end else . end) | $7"
    fi
    SM_NOW=$(jq . "$2") || return 1
    SM_NEW=$(jq --argjson k "$4" --arg m "${5:-$SM_OLD}" --arg c "$SUBAGENT_HOOK" "$SM_PROG" "$2") || return 1
    if [ "$SM_NEW" != "$SM_NOW" ]; then
        printf '%s\n' "$SM_NEW" | put "$2" || return 1
    fi
    [ -n "$5" ] || rm -f "$3" || { warn "could not remove $3"; return 1; }
}

PLAN_DESC="Make this session the project's planning session - define the task with the user and split it into work packages with charters. Use when the user asks for the planning role, or after a compaction to reload this session's planning role."
WORK_DESC="Make this session a work session on one work package - take the package and work only inside its charter. Use when the user asks to work in a package, or after a compaction to reload this session's work role."

# role_skill AGENT DIR ROLE MODEL SECOND — a session role's skill (ROLE plan
# or work, named rs-ROLE) into DIR/SKILL.md: its frontmatter, then its text.
# Claude's carries the role's model and effort (SECOND), and is invoked by the
# model too (no disable-model-invocation: a session loads its role again
# after a compaction); pi's skills take no model, so pi's carries neither.
role_skill() {
    if [ "$3" = plan ]; then DESC=$PLAN_DESC; else DESC=$WORK_DESC; fi
    {
        printf '%s\n' '---' "name: rs-$3" "description: $DESC"
        if [ "$1" = claude ]; then
            [ "$3" != work ] || printf '%s\n' 'argument-hint: "<package>"'
            [ -z "$4" ] || printf '%s\n' "model: \"$4\""
            [ -z "$5" ] || printf '%s\n' "effort: \"$5\""
        fi
        printf '%s\n' '---' ''
        cat "$SRC/skill-roles/rs-$3$ROLE_SKILL_SUFFIX.md"
    } | put "$2/SKILL.md" || FAILED=1
}

# role_shortcut AGENT ROLE MODEL SECOND — the shortcut AGENT-ROLE into
# ~/.local/bin (beside the agents' launchers, on the terminal's PATH): the
# role's settings as shell assignments (every value passed one of the
# charsets above, none of which admits a quote, a `$` or a backslash), then
# the shared body. SECOND is Claude's effort or pi's thinking level.
role_shortcut() {
    {
        printf '%s\n' '#!/bin/sh' "# $1-$2 — written by RS (its harness installer); rewritten at every RS start and settings change." \
            "RS_ROLE_AGENT=$1" "RS_ROLE=$2" "RS_ROLE_MODEL=\"$3\""
        if [ "$1" = claude ]; then
            printf '%s\n' "RS_ROLE_EFFORT=\"$4\"" 'RS_ROLE_THINKING='
        else
            printf '%s\n' 'RS_ROLE_EFFORT=' "RS_ROLE_THINKING=\"$4\""
        fi
        cat "$SRC/$SHORTCUT_SRC"
    } | put "$HOME/.local/bin/$1-$2" 755 || FAILED=1
}

# has_part ROLE — RS's instruction writer laid ROLE's part here: a regular,
# non-empty file (a folder or anything else at that name is not a part).
has_part() {
    [ -f "$ROLES_DIR/$1.md" ] && [ -s "$ROLES_DIR/$1.md" ]
}

# lean_lines ROLE — the frontmatter lines of the lean form when ROLE is in
# LEAN_ROLES (set below, once the role's links exist); nothing otherwise.
lean_lines() {
    case " $LEAN_ROLES " in *" $1 "*) ;; *) return 0 ;; esac
    printf '%s\n' 'omitClaudeMd: true' 'skills:' "  - rs-$1-rules" \
        '  - rs-project-instructions' '  - rs-workspace-instructions'
}

# pi_external ROLE DESC — pi's agent file of a role that runs on Claude Code:
# an external command, rs-role, which gets the brief on stdin and prints the
# report. The role's name is its alias, by which a session launches it as
# always: pi takes an agent's very name before an alias, so in rs-role's own
# session pi's definition of the role, kept in PI_KEPT_ROLES, goes first.
# The file has no text of its own, since pi would put it before the
# brief. pi runs such a command in the background only. `acceptanceRole:
# read-only`, for the doer too, only keeps pi from adding its own report form
# to the brief; it takes no right away.
pi_external() {
    printf '%s\n' '---' "name: $1-on-claude" "aliases: $1" "description: $2" 'runner:' '  type: external-cli' \
        "  command: \"$RS_ROLE_CMD\"" "  args: [\"$1\", \"-\"]" '  promptDelivery: stdin' \
        'async: true' "timeoutMs: $PI_ANALYST_TIMEOUT_MS" 'acceptanceRole: read-only' \
        'systemPromptMode: replace' 'inheritProjectContext: false' 'inheritSkills: false' '---' \
        | put "$PI_DIR/agents/$1.md" || FAILED=1
}

# claude_kept ROLE DESC TEXT MODEL EFFORT TOOLS DENY — Claude Code's own
# definition of a role that runs on pi, in the form its --agents takes: what
# its agent file would say (an empty one of the last four: not named).
claude_kept() {
    CK_NEW=$(jq -n --arg role "$1" --arg desc "$2" --arg text "$3" --arg model "$4" \
        --arg effort "$5" --arg tools "$6" --arg deny "$7" --arg lean "$(lean_lines "$1")" \
        '{($role): ({description: $desc, prompt: $text}
            + if $model == "" then {} else {model: $model} end
            + if $effort == "" then {} else {effort: $effort} end
            + if $tools == "" then {} else {tools: ($tools | split(", "))} end
            + if $deny == "" then {} else {disallowedTools: ($deny | split(", "))} end
            + if $lean == "" then {} else
                {omitClaudeMd: true, skills: [$lean | scan("  - (.*)")[0]]} end)}') \
        && printf '%s\n' "$CK_NEW" | put "$CLAUDE_KEPT_ROLES/$1.json" || FAILED=1
}

if [ "$HAS_CLAUDE" = 1 ]; then
    # The deployed Claude Code's version, from its launcher (a link whose
    # target ends versions/<version>). No launcher: the agent is not deployed
    # here yet (an Update that adds it runs this before the deploy), so the
    # roles stay as before and nothing is reported. A launcher below the floor
    # or with an unreadable version: as before, and reported.
    CLAUDE_LEAN=0
    if [ -L "$HOME/.local/bin/claude" ] || [ -e "$HOME/.local/bin/claude" ]; then
        CLAUDE_VER=$(basename "$(readlink "$HOME/.local/bin/claude" 2>/dev/null)" 2>/dev/null)
        if ver_ok "$CLAUDE_VER" && ver_ge "$CLAUDE_VER" "$CLAUDE_LEAN_FLOOR"; then
            CLAUDE_LEAN=1
        else
            echo RS_HARNESS_CLAUDE_OLD
        fi
    fi
    # The links first, the lean form only for a role whose links exist: a role
    # written lean without them would start with nothing of RS's or the
    # project's. The two project links (where RS's notice says the project's
    # own instruction files live; an absent file loads nothing) are shared, so
    # a failure there keeps both roles as before.
    LEAN_ROLES=
    ANY_PART=0
    for role in $CLAUDE_ROLES; do
        has_part "$role" && ANY_PART=1
    done
    if [ "$CLAUDE_LEAN" = 1 ] && [ "$ANY_PART" = 1 ]; then
        if link "$HOME/.claude/skills/rs-project-instructions/SKILL.md" /workspace/.claude/CLAUDE.md \
                && link "$HOME/.claude/skills/rs-workspace-instructions/SKILL.md" /workspace/CLAUDE.md; then
            for role in $CLAUDE_ROLES; do
                has_part "$role" || continue
                if link "$HOME/.claude/skills/rs-$role-rules/SKILL.md" "$ROLES_DIR/$role.md"; then
                    LEAN_ROLES="$LEAN_ROLES $role"
                else
                    FAILED=1
                fi
            done
        else
            FAILED=1
        fi
    fi
    if [ -n "$SUBAGENT_MODEL" ] || [ -n "${RS_HARNESS_AGENT_MODEL+said}" ]; then
        subagent_model claude "$HOME/.claude/settings.json" "$HOME/.claude/rs/subagent-model" \
            '["env","CLAUDE_CODE_SUBAGENT_MODEL"]' "$SUBAGENT_MODEL" \
            "$SUBAGENT_HOOK_ADD" "$SUBAGENT_HOOK_DROP" || FAILED=1
    fi
    if [ "$DOER_AGENT" = pi ] || [ "$DOER_AGENT" = switched ]; then
        remove "$HOME/.claude/agents/doer.md"
        claude_kept doer "$DOER_DESC" "$(cat "$SRC/agents/doer.md")" "$DOER_MODEL" '' '' ''
    else
        remove "$CLAUDE_KEPT_ROLES/doer.json"
        {
            printf '%s\n' '---' 'name: doer' "description: $DOER_DESC"
            [ -z "$DOER_MODEL" ] || printf '%s\n' "model: \"$DOER_MODEL\""
            lean_lines doer
            printf '%s\n' '---' ''
            cat "$SRC/agents/doer.md"
        } | put "$HOME/.claude/agents/doer.md" || FAILED=1
    fi
    if [ "$CHECKER_AGENT" = pi ] || [ "$CHECKER_AGENT" = switched ]; then
        remove "$HOME/.claude/agents/checker.md"
        claude_kept checker "$CHECKER_DESC" "$(cat "$SRC/agents/checker.md")" "$CHECKER_MODEL" '' "$CHECKER_TOOLS" ''
    else
        remove "$CLAUDE_KEPT_ROLES/checker.json"
        {
            printf '%s\n' '---' 'name: checker' "description: $CHECKER_DESC"
            [ -z "$CHECKER_MODEL" ] || printf '%s\n' "model: \"$CHECKER_MODEL\""
            printf '%s\n' "tools: $CHECKER_TOOLS"
            lean_lines checker
            printf '%s\n' '---' ''
            cat "$SRC/agents/checker.md"
        } | put "$HOME/.claude/agents/checker.md" || FAILED=1
    fi
    if [ "$SUBAGENTS" = 1 ]; then
        # The analyst keeps every tool of the session (the project's MCP
        # servers included, which a fixed list would drop) except the one
        # that launches a subagent: an analyst does not delegate further.
        # Under the web block, Claude's own web search and page fetch go
        # too.
        ANALYST_DENY=Agent
        [ "$BLOCK_WEB" != 1 ] || ANALYST_DENY="Agent, WebSearch, WebFetch"
        if [ "$ANALYST_AGENT" = pi ] || [ "$ANALYST_AGENT" = switched ]; then
            remove "$HOME/.claude/agents/analyst.md"
            claude_kept analyst "$ANALYST_DESC" "$(analyst_text)" "$ANALYST_MODEL" "$ANALYST_EFFORT" '' "$ANALYST_DENY"
        else
            remove "$CLAUDE_KEPT_ROLES/analyst.json"
            {
                printf '%s\n' '---' 'name: analyst' "description: $ANALYST_DESC"
                [ -z "$ANALYST_MODEL" ] || printf '%s\n' "model: \"$ANALYST_MODEL\""
                [ -z "$ANALYST_EFFORT" ] || printf '%s\n' "effort: \"$ANALYST_EFFORT\""
                printf '%s\n' "disallowedTools: $ANALYST_DENY"
                lean_lines analyst
                printf '%s\n' '---' ''
                analyst_text
            } | put "$HOME/.claude/agents/analyst.md" || FAILED=1
        fi
        if [ "$BLOCK_WEB" = 1 ]; then
            # No surveyor under the web block: an earlier one is removed,
            # that one file, by name.
            if [ -e "$HOME/.claude/agents/surveyor.md" ] && ! rm -f "$HOME/.claude/agents/surveyor.md"; then
                warn "could not remove $HOME/.claude/agents/surveyor.md"
                FAILED=1
            fi
        else
            # The surveyor has Claude's own web search and page fetch and
            # nothing else (no shell, no files), and always runs in the
            # background.
            {
                printf '%s\n' '---' 'name: surveyor' "description: $SURVEYOR_DESC"
                [ -z "$SURVEYOR_MODEL" ] || printf '%s\n' "model: \"$SURVEYOR_MODEL\""
                [ -z "$SURVEYOR_EFFORT" ] || printf '%s\n' "effort: \"$SURVEYOR_EFFORT\""
                printf '%s\n' 'tools: WebSearch, WebFetch' 'background: true'
                lean_lines surveyor
                printf '%s\n' '---' ''
                cat "$SRC/agents/surveyor.md"
            } | put "$HOME/.claude/agents/surveyor.md" || FAILED=1
        fi
    fi
    web_deny || FAILED=1
    paper_check_state "$HOME/.claude/skills" "$HOME/.claude/rs/skills" "$HOME/.claude/agents/source-checker.md"
    if [ "$PC_HERE" = 1 ]; then
        # The source-checker reads the web and the shell, always in the
        # background, and starts without the session's instruction files
        # where the deployed Claude Code honours that: its text is all it
        # needs (no preloaded skills). Under the web block it reads the web
        # through the wired search servers' tools instead of Claude's own, or
        # not at all when none is wired, and its text says so.
        SC_WEB="WebSearch, WebFetch"
        [ "$BLOCK_WEB" != 1 ] || SC_WEB=$SEARCH_TOOLS
        {
            printf '%s\n' '---' 'name: source-checker' "description: $SOURCE_CHECKER_DESC"
            [ -z "$SURVEYOR_MODEL" ] || printf '%s\n' "model: \"$SURVEYOR_MODEL\""
            [ -z "$SURVEYOR_EFFORT" ] || printf '%s\n' "effort: \"$SURVEYOR_EFFORT\""
            printf '%s\n' "tools: $SC_WEB${SC_WEB:+, }Bash, Read" 'background: true'
            [ "$CLAUDE_LEAN" != 1 ] || printf '%s\n' 'omitClaudeMd: true'
            printf '%s\n' '---' ''
            cat "$SRC/agents/source-checker.md"
            [ "$BLOCK_WEB" != 1 ] || search_text "$SC_SEARCH_SRC"
        } | put "$HOME/.claude/agents/source-checker.md" || FAILED=1
    fi
    # The roles written above are the ones the handmade block lets pass.
    HANDMADE_ROLES=
    for role in $CLAUDE_ROLES; do
        case "$role:$DOER_AGENT:$CHECKER_AGENT:$ANALYST_AGENT" in
            doer:pi:*|checker:*:pi:*|analyst:*:pi|doer:switched:*|checker:*:switched:*|analyst:*:switched) ;;
            *) HANDMADE_ROLES="$HANDMADE_ROLES $role" ;;
        esac
    done
    [ "$PC_HERE" != 1 ] || HANDMADE_ROLES="$HANDMADE_ROLES source-checker"
    handmade_block || FAILED=1
    if [ "$SUBAGENTS" = 1 ]; then
        role_skill claude "$HOME/.claude/skills/rs-plan" plan "$PLANNER_MODEL" "$PLANNER_EFFORT"
        role_skill claude "$HOME/.claude/skills/rs-work" work "$WORK_MODEL" "$WORK_EFFORT"
        role_shortcut claude plan "$PLANNER_MODEL" "$PLANNER_EFFORT"
        role_shortcut claude work "$WORK_MODEL" "$WORK_EFFORT"
    fi
    skill "$HOME/.claude/skills/harness"
    skill_test "$HOME/.claude/skills/rs-test"
    skill_style "$HOME/.claude/skills/rs-style"
    skill_collection "$HOME/.claude/skills" "$HOME/.claude/rs/skills"
fi

if [ "$HAS_PI" = 1 ]; then
    PI_DIR=${PI_CODING_AGENT_DIR:-$HOME/.local/share/pi-agent/agent}
    case "$PI_DIR" in
        "~") PI_DIR=$HOME ;;
        "~/"*) PI_DIR=$HOME/${PI_DIR#\~/} ;;
    esac
    if [ -n "$PI_SUBAGENT_MODEL" ] || [ -n "${RS_HARNESS_PI_AGENT_MODEL+said}" ]; then
        subagent_model pi "$PI_DIR/settings.json" "$PI_DIR/rs-subagent-model" \
            '["subagents","defaultModel"]' "$PI_SUBAGENT_MODEL" . . || FAILED=1
    fi
    if [ "$DOER_AGENT" = claude ] || [ "$DOER_AGENT" = switched ]; then
        pi_external doer "$DOER_DESC"
        PI_ROLE=$PI_KEPT_ROLES/doer.md
    else
        PI_ROLE=$PI_DIR/agents/doer.md
        remove "$PI_KEPT_ROLES/doer.md"
    fi
    {
        printf '%s\n' '---' 'name: doer' "description: $DOER_DESC" 'inheritProjectContext: true' 'acceptanceRole: writer'
        [ -z "$PI_DOER_MODEL" ] || printf '%s\n' "model: \"$PI_DOER_MODEL\""
        [ -z "$PI_DOER_THINKING" ] || printf '%s\n' "thinking: \"$PI_DOER_THINKING\""
        [ -z "$DOER_AGENT" ] || printf '%s\n' "timeoutMs: $PI_ANALYST_TIMEOUT_MS"
        printf '%s\n' '---' ''
        cat "$SRC/agents/doer.md"
    } | put "$PI_ROLE" || FAILED=1
    if [ "$CHECKER_AGENT" = claude ] || [ "$CHECKER_AGENT" = switched ]; then
        pi_external checker "$CHECKER_DESC"
        PI_ROLE=$PI_KEPT_ROLES/checker.md
    else
        PI_ROLE=$PI_DIR/agents/checker.md
        remove "$PI_KEPT_ROLES/checker.md"
    fi
    {
        printf '%s\n' '---' 'name: checker' "description: $CHECKER_DESC" 'tools: read, grep, find, ls' \
            'inheritProjectContext: true' 'acceptanceRole: read-only'
        [ -z "$PI_CHECKER_MODEL" ] || printf '%s\n' "model: \"$PI_CHECKER_MODEL\""
        [ -z "$PI_CHECKER_THINKING" ] || printf '%s\n' "thinking: \"$PI_CHECKER_THINKING\""
        [ -z "$CHECKER_AGENT" ] || printf '%s\n' "timeoutMs: $PI_ANALYST_TIMEOUT_MS"
        printf '%s\n' '---' ''
        cat "$SRC/agents/checker.md"
    } | put "$PI_ROLE" || FAILED=1
    if [ "$SUBAGENTS" = 1 ]; then
        # The analyst runs in the background by default, with pi's longest
        # deadline; it names the project's MCP servers, with pi's default
        # tools beside them (no server: pi's default tools, as a doer).
        if [ "$ANALYST_AGENT" = claude ] || [ "$ANALYST_AGENT" = switched ]; then
            pi_external analyst "$ANALYST_DESC"
            PI_ROLE=$PI_KEPT_ROLES/analyst.md
        else
            PI_ROLE=$PI_DIR/agents/analyst.md
            remove "$PI_KEPT_ROLES/analyst.md"
        fi
        {
            printf '%s\n' '---' 'name: analyst' "description: $ANALYST_DESC" 'inheritProjectContext: true' \
                'acceptanceRole: writer' 'async: true' "timeoutMs: $PI_ANALYST_TIMEOUT_MS"
            [ -z "$ANALYST_MCP" ] || printf '%s\n' "tools: $PI_ANALYST_BUILTINS$ANALYST_MCP"
            [ -z "$PI_ANALYST_MODEL" ] || printf '%s\n' "model: \"$PI_ANALYST_MODEL\""
            [ -z "$PI_ANALYST_THINKING" ] || printf '%s\n' "thinking: \"$PI_ANALYST_THINKING\""
            printf '%s\n' '---' ''
            analyst_text
        } | put "$PI_ROLE" || FAILED=1
        # A surveyor of the user's own, from before the choice, is theirs.
        if [ "$SURVEYOR_AGENT" = claude ]; then
            pi_external surveyor "$SURVEYOR_DESC"
        elif grep -qxF "  command: \"$RS_ROLE_CMD\"" "$PI_DIR/agents/surveyor.md" 2>/dev/null; then
            remove "$PI_DIR/agents/surveyor.md"
        fi
    fi
    paper_check_state "$PI_DIR/skills" "$PI_DIR/rs-skills" "$PI_DIR/agents/source-checker.md"
    if [ "$PC_HERE" = 1 ]; then
        # pi's source-checker: pi's file reader and shell, and the wired
        # search servers (pi gives a child no tool and no MCP server it does
        # not name), in the background, with pi's own
        # project context off: its text is all it needs, and RS's rules
        # extension hands a child of this name none of the session's rules.
        PI_SC_MCP=
        [ "$SEARCH_ON" != 1 ] || PI_SC_MCP=", mcp:search"
        [ "$SEARCH_VPN_ON" != 1 ] || PI_SC_MCP="$PI_SC_MCP, mcp:search-vpn"
        {
            printf '%s\n' '---' 'name: source-checker' "description: $SOURCE_CHECKER_DESC" \
                "tools: read, bash$PI_SC_MCP" 'inheritProjectContext: false' 'async: true' '---' ''
            cat "$SRC/agents/source-checker.md"
            [ "$BLOCK_WEB" != 1 ] || search_text "$SC_SEARCH_SRC"
        } | put "$PI_DIR/agents/source-checker.md" || FAILED=1
    fi
    if [ "$SUBAGENTS" = 1 ]; then
        role_skill pi "$PI_DIR/skills/rs-plan" plan
        role_skill pi "$PI_DIR/skills/rs-work" work
        role_shortcut pi plan "$PI_PLANNER_MODEL" "$PI_PLANNER_THINKING"
        role_shortcut pi work "$PI_WORK_MODEL" "$PI_WORK_THINKING"
    fi
    skill "$PI_DIR/skills/harness"
    skill_test "$PI_DIR/skills/rs-test"
    skill_style "$PI_DIR/skills/rs-style"
    skill_collection "$PI_DIR/skills" "$PI_DIR/rs-skills"
    # The role parts for RS's rules extension, beside it (a folder pi never
    # scans). The extension builds a doer's, checker's or analyst's section
    # from the link when it reads as a non-empty file, so the link is made only
    # where the writer laid the part.
    PI_RS_DIR="$HOME/.local/share/pi-agent/rs"
    for role in $PI_ROLES; do
        if has_part "$role"; then
            link "$PI_RS_DIR/roles/$role.md" "$ROLES_DIR/$role.md" || FAILED=1
        fi
    done
    # The handmade block, for the extension: RS's agent files, one path a line.
    if [ "$BLOCK_HANDMADE" = 1 ]; then
        {
            for role in $PI_ROLES; do
                printf '%s\n' "$PI_DIR/agents/$role.md"
            done
            [ -z "$SURVEYOR_AGENT" ] || printf '%s\n' "$PI_DIR/agents/surveyor.md"
            [ "$PC_HERE" != 1 ] || printf '%s\n' "$PI_DIR/agents/source-checker.md"
        } | put "$PI_RS_DIR/handmade-block" || FAILED=1
    else
        remove "$PI_RS_DIR/handmade-block"
    fi
    # The question picker, for the extension: the file's presence turns it on.
    if [ "${RS_HARNESS_ASK_USER:-}" = 1 ]; then
        put "$PI_RS_DIR/ask-user" </dev/null || FAILED=1
    else
        remove "$PI_RS_DIR/ask-user"
    fi
    # The web block, for the extension: the file's presence turns pi's web search off.
    if [ "$BLOCK_WEB" = 1 ]; then
        put "$PI_RS_DIR/web-block" </dev/null || FAILED=1
    else
        remove "$PI_RS_DIR/web-block"
    fi
    # The deployed extension's version is its first line (`// rs-rules v<ver>`).
    # Absent: pi is not deployed here yet, nothing is reported.
    if [ -e "$PI_RS_DIR/rs-rules.ts" ]; then
        PI_RULES_VER=$(sed -n '1s#^// rs-rules v##p' "$PI_RS_DIR/rs-rules.ts" 2>/dev/null)
        if ! ver_ok "$PI_RULES_VER" || ! ver_ge "$PI_RULES_VER" "$PI_LEAN_FLOOR"; then
            echo RS_HARNESS_PI_OLD
        fi
        if [ "$SUBAGENTS" = 1 ] && { ! ver_ok "$PI_RULES_VER" || ! ver_ge "$PI_RULES_VER" "$PI_ANALYST_LEAN_FLOOR"; }; then
            echo RS_HARNESS_PI_ANALYST_OLD
        fi
        if [ "$TRACKING" = 1 ] && { ! ver_ok "$PI_RULES_VER" || ! ver_ge "$PI_RULES_VER" "$PI_LAB_FLOOR"; }; then
            echo RS_HARNESS_PI_LAB_OLD
        fi
    fi
fi

if [ "$HAS_CLAUDE" = 1 ] || [ "$HAS_PI" = 1 ]; then
    if [ -n "$DOER_AGENT$CHECKER_AGENT$ANALYST_AGENT$SURVEYOR_AGENT" ]; then
        RR_AGENTS="\"doer\": \"$DOER_AGENT\", \"checker\": \"$CHECKER_AGENT\""
        RR_MODELS="\"doer\": \"$DOER_MODEL\", \"checker\": \"$CHECKER_MODEL\""
        # The helpers this project has.
        if [ "$SUBAGENTS" = 1 ]; then
            RR_AGENTS="$RR_AGENTS, \"analyst\": \"$ANALYST_AGENT\""
            RR_MODELS="$RR_MODELS, \"analyst\": \"$ANALYST_MODEL\""
            if [ "$BLOCK_WEB" != 1 ]; then
                RR_AGENTS="$RR_AGENTS, \"surveyor\": \"$SURVEYOR_AGENT\""
                RR_MODELS="$RR_MODELS, \"surveyor\": \"$SURVEYOR_MODEL\""
            fi
        fi
        {
            printf '%s\n' '#!/usr/bin/env -S python3 -I' \
                '# rs-role — written by RS (its harness installer); rewritten at every RS start and settings change.' \
                "ROLE_AGENTS = {$RR_AGENTS}" \
                "ROLE_CLAUDE_MODELS = {$RR_MODELS}" \
                "TRACKING = $TRACKING"
            cat "$SRC/rs-role.py"
        } | put "$RS_ROLE_CMD" 755 || FAILED=1
    else
        remove "$RS_ROLE_CMD"
    fi
    # The header's list of modes, as the host joined it (one line).
    MODE_LIST=$(head -n 1 "$SRC/modes/LIST")
    RULE="$HOME/.claude/rules/rs-harness.md"
    if [ "$MODE" = none ]; then
        if [ -e "$RULE" ] && ! rm -f "$RULE"; then
            warn "could not remove $RULE"
            FAILED=1
        fi
    else
        {
            printf '%s\n' "# Working mode: $MODE (set by RS for this project)" '' \
                'This sets how the session that talks with the user works. If you were launched as a subagent - `doer`, `checker` or any other child agent - ignore this file and do the task in your brief.' '' \
                "Where the project's own instructions prescribe a different way of working, the project's instructions win. When such a difference decides something in the work in front of you and the project's instructions do not record the user's ruling on that difference, raise it with the user as a question; until they answer, do everything that does not depend on it and hold the part that does. The user can switch this session's mode with the \`rs-mode\` skill: \`/rs-mode <mode>\` in Claude Code, \`/skill:rs-mode <mode>\` in pi ($MODE_LIST)." ''
            mode_text "$SRC/modes/$MODE.md"
        } | put "$RULE" || FAILED=1
    fi
    # The test policy's rule, whatever the mode: light removes that one file,
    # by name; any other policy writes it.
    POLICY_LIST=$(head -n 1 "$SRC/policies/LIST")
    TEST_RULE="$HOME/.claude/rules/rs-tests.md"
    if [ "$POLICY" = light ]; then
        if [ -e "$TEST_RULE" ] && ! rm -f "$TEST_RULE"; then
            warn "could not remove $TEST_RULE"
            FAILED=1
        fi
    else
        {
            printf '%s\n' "# Test policy: $POLICY (set by RS for this project)" '' \
                'This sets how much testing the session that talks with the user owes for every change. If you were launched as a subagent - `doer`, `checker` or any other child agent - ignore this file: your brief says what to test.' '' \
                "Where the project's own instructions prescribe a different way of working, the project's instructions win. When such a difference decides something in the work in front of you and the project's instructions do not record the user's ruling on that difference, raise it with the user as a question; until they answer, do everything that does not depend on it and hold the part that does. The user can switch this session's test policy with the \`rs-test\` skill: \`/rs-test <policy>\` in Claude Code, \`/skill:rs-test <policy>\` in pi ($POLICY_LIST)." ''
            cat "$SRC/policies/$POLICY.md"
        } | put "$TEST_RULE" || FAILED=1
    fi
    # The writing style's rule, whatever the mode: none removes that one file,
    # by name; any other style writes it.
    STYLE_LIST=$(head -n 1 "$SRC/styles/LIST")
    STYLE_RULE="$HOME/.claude/rules/rs-style.md"
    if [ "$STYLE" = none ]; then
        if [ -e "$STYLE_RULE" ] && ! rm -f "$STYLE_RULE"; then
            warn "could not remove $STYLE_RULE"
            FAILED=1
        fi
    else
        {
            printf '%s\n' "# Writing style: $STYLE (set by RS for this project)" '' \
                'This sets how you write what the user reads: your replies, reports, write-ups and notes. It does not constrain your reasoning, your code, or text whose shape something else prescribes, such as a commit message, an issue template or a file format. If you were launched as a subagent - `doer`, `checker` or any other child agent - ignore this file: your own instructions say how you write.' '' \
                "Where the project's own instructions prescribe a way of writing, the project's instructions win. The user can switch this session's style with the \`rs-style\` skill: \`/rs-style <style>\` in Claude Code, \`/skill:rs-style <style>\` in pi ($STYLE_LIST)." ''
            cat "$SRC/styles/$STYLE.md"
        } | put "$STYLE_RULE" || FAILED=1
    fi
    # The web through the search service: its strict rule under the web block;
    # else, for an agent wired to either search server, the general rule (the
    # service is the default route for a search); else that one file is
    # removed, by name.
    SEARCH_RULE="$HOME/.claude/rules/rs-search.md"
    if [ "$BLOCK_WEB" = 1 ]; then
        {
            search_text "$SEARCH_RULE_SRC"
            # What the other researcher and lab rules say of their type's text.
            [ "$SUBAGENTS" != 1 ] || [ -n "$SEARCH_NAMES" ] || printf '%s\n' \
                '- This replaces the section "The web" of the session'"'"'s instructions: there is no `surveyor` here.'
        } | put "$SEARCH_RULE" || FAILED=1
    elif [ -n "$SEARCH_NAMES" ]; then
        {
            printf '%s\n' '# Searching: the search service (set by RS for this project)' '' \
                "This container is wired to RS's search service ($SEARCH_NAMES)." ''
            cat "$SRC/rules/search-default.md"
        } | put "$SEARCH_RULE" || FAILED=1
    elif [ -e "$SEARCH_RULE" ] && ! rm -f "$SEARCH_RULE"; then
        warn "could not remove $SEARCH_RULE"
        FAILED=1
    fi
    # Aldine's links: Aldine knows only its address on RS's own network, so no
    # link its tools return opens in a browser. An agent not wired to it: that
    # one file is removed, by name.
    ALDINE_RULE="$HOME/.claude/rules/rs-aldine.md"
    if [ "${RS_HARNESS_ALDINE:-}" = 1 ]; then
        printf '%s\n' '# Aldine: name the paper, pass on no link (set by RS for this project)' '' \
            "This container is wired to Aldine, the user's LaTeX editor. The links its tools return (\`http://rs-aldine:3000/…\`) open neither for the user nor from here. Name the paper and tell the user to open it in the Aldine tab; pass on no link." \
            | put "$ALDINE_RULE" || FAILED=1
    else
        remove "$ALDINE_RULE"
    fi
fi

[ "$FAILED" = 0 ] || echo RS_HARNESS_INSTALL_FAILED
exit 0
