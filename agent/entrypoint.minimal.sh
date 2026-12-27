#!/usr/bin/env bash
# entrypoint.minimal.sh — the `docker` containment substrate (rs-minimal leaf,
# WORKFLOW_TAXONOMY_S1.md).
#
# A single runc container: ssh + byobu + code-server, NO inner dockerd. It
# cannot spawn containers and runs no agent of its own (agents are dist-
# delivered per-project, STAGE_AGENT_DIST.md). Egress is routed through
# rs-router by the host (inject_route), defaulting locked for this substrate.
# Authority-without-agency does not apply here — there is simply nothing to
# manage and no agent to hijack.
#
# Expected env: PROJECT, SSH_PASSWORD, HOST_UID, HOST_GID, RS_SERVICE_CODE_SERVER;
# RS_BOX_WEB_START/RS_BOX_WEB_PORT for a workflow with a web app.

set -euo pipefail

# --- Root step: the container starts as root, gives `research` the operator's ids
#     (HOST_UID, HOST_GID) and runs this script again as that user ---
if [[ "$(id -u)" == 0 ]]; then
    exec /usr/local/lib/rs/rs-boot-user research "$0" /etc/research-skel
fi

echo "=== Minimal (docker) substrate starting${PROJECT:+ for project '${PROJECT}'} ==="

# --- Restore home from skel on first boot (volume hides image contents) ---
sudo chown research:research /home/research
umask 002
if [[ ! -f ~/.bashrc ]]; then
    cp -a /etc/research-skel/. ~/
fi

# --- Restore the agents' state stashed by a re-creation ---
# This box keeps its filesystem across a plain docker stop/start, but
# _recreate_docker_substrate (an Update, the editor switch) makes a new one.
# _stash_creds_for_rebuild copies Claude's ~/.claude, ~/.claude.json and pi's
# agent dir from the old one into the workspace; restore them here, BEFORE the agent-dist loop below, so the restored settings win
# its no-clobber installs (and the create-time model merges, which ride only
# those installs, do not fire over them). The three blocks are the same as
# entrypoint.sandbox-dind.sh's (pinned). ~/.rs-role, written after the loop,
# is the host's signal that this restore is done (it waits for it before
# writing into the home). The image carries LABEL research.home-restore=1.
if [[ -d /workspace/.creds-stash ]]; then
    sudo rm -rf /home/research/.claude
    sudo mv /workspace/.creds-stash /home/research/.claude
    sudo chown -R research:research /home/research/.claude
    echo "restored Claude creds from /workspace/.creds-stash"
fi
if [[ -f /workspace/.creds-stash-home.json ]]; then
    sudo mv /workspace/.creds-stash-home.json /home/research/.claude.json
    sudo chown research:research /home/research/.claude.json
    sudo chmod 600 /home/research/.claude.json
    echo "restored ~/.claude.json from /workspace/.creds-stash-home.json"
fi
# pi's agent dir is restored WHOLE (auth.json, settings, sessions, trust,
# mcp.json, `pi install` packages). Leaf only: never rm the parent share/.
if [[ -d /workspace/.creds-stash-pi ]]; then
    sudo mkdir -p /home/research/.local/share/pi-agent
    sudo rm -rf /home/research/.local/share/pi-agent/agent
    sudo mv /workspace/.creds-stash-pi /home/research/.local/share/pi-agent/agent
    sudo chown -R research:research /home/research/.local
    echo "restored pi auth from /workspace/.creds-stash-pi"
fi

# --- Git auth restore: the GitHub SSH key + the git commit identity ---
#     Same re-creation survival as the agents' state above: staging git auth
#     is create-time only, and _stash_git_auth_for_rebuild copies these from
#     the old container into the workspace; restore them here, before anything
#     that might want to use git.
#
#     Modes are re-asserted because a bind-mount round-trip can drift them and
#     ssh refuses BOTH a group/other-readable key AND a group/other-writable
#     config — the config error names the config, not the key, which sends you
#     debugging the wrong file. `find -type f` rather than a glob: under
#     `set -euo pipefail` a non-matching `chmod 600 ~/.ssh/*` hands the literal
#     pattern to chmod, which errors and kills the entrypoint.
if [[ -d /workspace/.ssh-stash ]]; then
    sudo rm -rf /home/research/.ssh
    sudo mv /workspace/.ssh-stash /home/research/.ssh
    sudo chown -R research:research /home/research/.ssh
    sudo chmod 700 /home/research/.ssh
    sudo find /home/research/.ssh -type f -exec chmod 600 {} +
    echo "restored git ssh auth from /workspace/.ssh-stash"
fi
if [[ -f /workspace/.gitconfig-stash ]]; then
    sudo mv /workspace/.gitconfig-stash /home/research/.gitconfig
    sudo chown research:research /home/research/.gitconfig
    echo "restored git identity from /workspace/.gitconfig-stash"
fi

# Deploy each enabled agent dist into our OWN writable ~/.local (STAGE_MULTI_AGENT).
# create() RO-mounts one copy-source per enabled agent at /opt/agent-dist/<agent>,
# so the mounts ARE the enabled set — loop over the mounted subdirs (empty set => no
# mount => /opt/agent-dist absent => this no-ops, a lean box). Guard on the per-agent
# LAUNCHER'S ABSENCE, NOT ~/.bashrc/first-boot: rs-minimal's /home/research is
# image-resident (not a volume), so ~/.bashrc always exists and the first-boot block
# above never fires here. The per-agent absence guard deploys each exactly once — a
# later docker-start restart finds the launchers present and skips, so an autoupdater
# bump is never clobbered. The mounts are inert RO copy-sources; the box runs from
# its own copies.
if [[ -d /opt/agent-dist ]]; then
    mkdir -p ~/.local
    for agent_src in /opt/agent-dist/*/; do
        [[ -d "$agent_src" ]] || continue          # no match => the glob stays literal
        agent_name="$(basename "$agent_src")"
        if [[ ! -e ~/.local/bin/"$agent_name" ]]; then
            cp -a "$agent_src"local/. ~/.local/
        fi
        # Bundled bypass settings (no hooks) — no-clobber; first agent wins
        # (STAGE_AGENT_DIST_SETTINGS). The dist is a fixed tree {local/, claude/}.
        if [[ -f "$agent_src"claude/settings.json && ! -e ~/.claude/settings.json ]]; then
            mkdir -p ~/.claude
            cp "$agent_src"claude/settings.json ~/.claude/settings.json
            # The project's chosen Claude model + effort (RS_CLAUDE_* set at
            # docker run from the project's record), merged into the settings
            # just installed and nowhere else: a later choice made inside
            # Claude (/model, /effort) is never reset. jq reads the values as
            # arguments, never shell text; a failed merge leaves Claude on its
            # own default. Mirrors rscore's CLAUDE_SETTINGS_JQ (pinned).
            claude_model="${RS_CLAUDE_MODEL:-}"
            claude_effort="${RS_CLAUDE_EFFORT:-}"
            if [[ -n "$claude_model$claude_effort" ]]; then
                cmo=keep; [[ -n "$claude_model" ]] && cmo=set
                ceo=keep; [[ -n "$claude_effort" ]] && ceo=set
                { jq --arg mo "$cmo" --arg m "$claude_model" --arg eo "$ceo" --arg e "$claude_effort" \
                     '(.model // "") as $old | (if $mo == "set" then $m else $old end) as $k | if $mo == "set" then .model = $m elif $mo == "clear" then del(.model) else . end | if $mo == "keep" then . else .env = ((.env // {}) + {"ANTHROPIC_MODEL": ""}) end | if $eo == "set" or $eo == "clear" then (if (.modelSettings | type) == "object" then .modelSettings |= with_entries(if (.value | type) == "object" then .value |= del(.effortLevel) else . end) else . end) | del(.effortLevel) | .env = ((.env // {}) + {"CLAUDE_CODE_EFFORT_LEVEL": (if $eo == "set" and $e == "max" then "max" else "" end)}) | if $eo == "set" and $e != "max" then .effortLevel = $e | .modelSettings = (reduce (["fable","opus","sonnet"] + (if $k == "" then [] else [$k] end))[] as $t ((if (.modelSettings | type) == "object" then .modelSettings else {} end); .[$t] = ((if (.[$t] | type) == "object" then .[$t] else {} end) + {"effortLevel": $e}))) else . end else . end' \
                     ~/.claude/settings.json > ~/.claude/settings.json.rs-tmp \
                  && mv ~/.claude/settings.json.rs-tmp ~/.claude/settings.json; } \
                    || { rm -f ~/.claude/settings.json.rs-tmp
                         echo "warning: could not write Claude's chosen model into its settings; Claude starts on its own default" >&2; }
            fi
        fi
        # pi's canonical settings ride beside local/ (pi/settings.json) — no-clobber
        # into its agent dir, so what the operator changes in pi is never reset.
        # Absent in a download from before that layout: then nothing to install.
        # Never fatal: a failed copy leaves pi without RS's settings, not a box
        # that cannot boot.
        if [[ -f "$agent_src"pi/settings.json ]]; then
            pi_dir="${PI_CODING_AGENT_DIR:-$HOME/.local/share/pi-agent/agent}"
            if [[ ! -e "$pi_dir/settings.json" ]]; then
                { mkdir -p "$pi_dir" && cp "$agent_src"pi/settings.json "$pi_dir/settings.json"; } \
                    || echo "warning: could not install pi's settings into $pi_dir" >&2
                # The project's chosen starting model + thinking level (the
                # create dialog's pi tab, RS_PI_* set at docker run), merged into
                # the settings just installed and nowhere else (this branch runs
                # only when there were none): a later choice made inside pi is
                # never reset. jq reads the values from the environment (never a
                # shell line); a failed merge leaves pi on its own default.
                # Mirrors rscore's PI_DEFAULTS_JQ (pinned).
                # (Read through ${VAR:-} only: this boot runs under set -u, and a
                # thinking level chosen without a model leaves RS_PI_MODEL unset.)
                pi_model="${RS_PI_MODEL:-}"
                if [[ -e "$pi_dir/settings.json" && -n "$pi_model${RS_PI_THINKING:-}" ]]; then
                    { jq --arg p "${pi_model%%/*}" --arg m "${pi_model#*/}" \
                         --arg t "${RS_PI_THINKING:-}" \
                         'if $p == "" then . else .defaultProvider = $p | .defaultModel = $m end | if $t == "" then . else .defaultThinkingLevel = $t end' \
                         "$pi_dir/settings.json" > "$pi_dir/settings.json.rs-tmp" \
                      && mv "$pi_dir/settings.json.rs-tmp" "$pi_dir/settings.json"; } \
                        || { rm -f "$pi_dir/settings.json.rs-tmp"
                             echo "warning: could not write pi's chosen model into its settings; pi starts on its own default" >&2; }
                fi
            fi
        fi
    done
fi
if ! grep -q 'umask 002' ~/.bashrc 2>/dev/null; then
    echo 'umask 002' >> ~/.bashrc
fi
# ~/.local/bin on PATH (where the agent launcher lands) — unconditional +
# idempotent (self-heals), like the umask line; rs-minimal-base doesn't export it.
if ! grep -q '\.local/bin' ~/.bashrc 2>/dev/null; then
    echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
fi

# --- Workspace: only the orchestrator dir (project.json marker). ---
if [[ "$(stat -c %U /workspace)" != "research" ]]; then
    sudo chown research:research /workspace 2>/dev/null || true
fi
mkdir -p /workspace/.orchestrator/logs

# --- The agents' session logs → /workspace/.rs/logs (agent/rs-logs-link), after
#     the saved home is back and before an agent can start. It prints its own
#     warning and never stops the boot.
/usr/local/lib/rs/rs-logs-link || :

# Written only now: the host waits for it before it writes into the home.
echo minimal > ~/.rs-role

# --- SSH ---
if [[ -n "${SSH_PASSWORD:-}" ]]; then
    echo "research:${SSH_PASSWORD}" | sudo chpasswd
fi
# The image holds no SSH host key: make the missing ones, so the container's
# first start makes its own and a later start keeps them.
sudo ssh-keygen -A
sudo /usr/sbin/sshd

# --- code-server editor (dist) — STAGE_EDITOR_DIST. The bake is gone (slice 2);
#     the editor is a host-cached dist. For the docker box this block is the ACTIVE
#     deploy: when this project enabled the editor, create() RO-mounts the host
#     editor cache at /opt/editor-dist (a populated mount), and this cp's it into
#     the box's own ~/.local + launches the stub. The box defaults editor-OFF (the
#     `sandbox` workflow declares code-server off), so by default RS_SERVICE is
#     disabled AND no mount is present → double no-op (lean box); `--enable
#     code-server` flips both on. Coexistence + populated-mount guards.
if [[ "${RS_SERVICE_CODE_SERVER:-disabled}" == "enabled" ]] \
   && [[ -e /opt/editor-dist/.local/bin/code-server ]] \
   && [[ ! -e /usr/bin/code-server ]]; then
    bash /opt/editor-dist/tools/code-server-deploy.sh || true
fi

# --- Workflow web app (RS_BOX_WEB_START): keep it running in the background ---
# The env names are the box's (the same rs-web-loop serves both), so the loop
# and its helpers stay one set of scripts. rs-web-loop starts the app once the
# host has run the workflow's setup (~/.rs-box-setup-done) and the webui has
# told this container the address its tab is opened at. Home is image-resident,
# so a plain stop/start keeps the last boot's loop pid and any unconsumed
# restart request: remove both, by name, first. A project without a web app
# boots exactly as before.
if [[ -n "${RS_BOX_WEB_START:-}" ]]; then
    rm -f ~/.rs-web-loop.pid ~/.rs-web-restart
    /usr/local/lib/rs/rs-web-loop >/dev/null 2>&1 &
fi

echo "=== Minimal substrate ready ==="
echo "Workspace: /workspace"

# tini is PID 1 (ENTRYPOINT) and reaps zombies. sleep infinity keeps PID 1 alive.
exec sleep infinity
