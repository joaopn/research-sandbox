#!/usr/bin/env bash
# entrypoint.sandbox-box.sh — disposable sandbox box boot (STAGE_SANDBOX_PROJECT,
# preset-driven since STAGE_BOX_EXT_UX).
#
# An isolated box for running un-vetted code / scoped agent work. Deliberately
# clean: NO artifact-contract (no published/ or internal/ dirs, no manifest verb,
# no Stop-hook gate), NO credentials. The PI drives the box from the webui tab /
# `project attach`. The stable MCP source (.mcp-proxy.json, empty) is pre-staged into
# /workspace and the box's skills into the read-only /opt/rs-box-skills by the
# project's `rs-sandbox` BEFORE boot (RS's instructions go into the home once
# the box runs); this entrypoint deploys the agent/editor, copies the skills into
# the agents' homes, optionally clones a BYO repo, and regenerates
# /workspace/.mcp.json from the MCP sources (+ pi's home MCP settings). RS
# writes nothing into /workspace/.claude/ or /workspace/.pi/: they are the user's.
#
# Environment:
#   HOST_UID, HOST_GID   — the ids the box's user gets: the project's user's own.
#   RS_SANDBOX_NAME      — box name (e.g. box-1); used for the role marker + logs.
#   RS_BOX_AGENT         — claude | none (default none): `claude` means agent-bearing —
#                          every agent the project carries arrives in the one deploy.
#   RS_SERVICE_CODE_SERVER — enabled | disabled: the box's OWN editor toggle.
#   RS_BOX_CLONE_REPO/REF/SETUP — (byo preset) repo to clone + ref + setup cmd.

set -euo pipefail

# --- Root step: the container starts as root, gives `worker` the operator's ids
#     (HOST_UID, HOST_GID) and runs this script again as that user ---
if [[ "$(id -u)" == 0 ]]; then
    exec /usr/local/lib/rs/rs-boot-user worker "$0" /etc/worker-skel /opt/pi-templates
fi

: "${RS_SANDBOX_NAME:?RS_SANDBOX_NAME must be set}"

# Restore home from skel on first boot (the volume mount hides image contents).
if [[ ! -f ~/.bashrc ]]; then
    cp -a /etc/worker-skel/. ~/
fi

# Preset input fields (~/.rs-box.env, staged 0600 by the host BEFORE first
# start via create→cp→start). Sourced HERE — above the agent deploy and the
# editor spawn — so every child of this entrypoint (the code-server stub, its
# integrated terminals, the preset setup below) inherits the values; login
# shells get them via the .bashrc source line added further down. On these
# boxes the skel restore above never fires (image-resident home), which is
# what makes the pre-start docker cp safe from being clobbered.
if [[ -f ~/.rs-box.env ]]; then
    . ~/.rs-box.env
fi

# Deploy the agent (claude) from the dist staged in the project's container into our
# OWN writable ~/.local (no bake; STAGE_AGENT_DIST slice 2) — ONLY when the box
# was created with an agent (RS_BOX_AGENT=claude). Blank by default (unset/none
# → no agent binary at all). Even with claude the box is auth-free (run `claude`
# + /login inside). Absence-guarded so a restart preserves an autoupdater bump.
if [[ "${RS_BOX_AGENT:-none}" == "claude" && -d /opt/agent-dist && ! -e ~/.local/bin/claude ]]; then
    mkdir -p ~/.local
    cp -a /opt/agent-dist/local/. ~/.local/
fi
# Bundled bypass settings (no hooks) — no-clobber, only when claude is deployed
# (STAGE_AGENT_DIST_SETTINGS; the dist is a fixed tree {local/, claude/}).
if [[ "${RS_BOX_AGENT:-none}" == "claude" && -f /opt/agent-dist/claude/settings.json && ! -e ~/.claude/settings.json ]]; then
    mkdir -p ~/.claude
    cp /opt/agent-dist/claude/settings.json ~/.claude/settings.json
fi
if ! grep -q '\.local/bin' ~/.bashrc 2>/dev/null; then
    echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
fi
# pi is never baked: it arrives with the dist above, or not at all. Whether its
# launcher landed decides every piece of pi wiring the MCP render below adds
# (pi's home MCP settings, the `exposure` key, the trust record) and whether
# pi's home gets the box's skills — a box without pi gets none of it. The agent
# dir is pi's own env, else the launcher's default.
RS_PI_AGENT_DIR=""
if [[ -x ~/.local/bin/pi ]]; then
    RS_PI_AGENT_DIR="${PI_CODING_AGENT_DIR:-$HOME/.local/share/pi-agent/agent}"
fi
export RS_PI_AGENT_DIR
# pi's canonical settings ride beside local/ in the staged dist (pi/settings.json):
# install them NO-CLOBBER into pi's agent dir, only when pi landed, so what the
# operator changes in pi is never reset. A download from before that layout has
# no such file: then there is nothing to install. Never fatal, like the rest of
# the box's pi wiring: a failed copy leaves pi without RS's settings, not a box
# that cannot boot.
if [[ -n "$RS_PI_AGENT_DIR" && -f /opt/agent-dist/pi/settings.json && ! -e "$RS_PI_AGENT_DIR/settings.json" ]]; then
    { mkdir -p "$RS_PI_AGENT_DIR" && cp /opt/agent-dist/pi/settings.json "$RS_PI_AGENT_DIR/settings.json"; } \
        || echo "warning: could not install pi's settings into $RS_PI_AGENT_DIR" >&2
fi
# The agents' session logs → /workspace/.rs/logs (agent/rs-logs-link), before an
# agent or the editor can start: a box's home is thrown away at every re-run, its
# workspace is not. It prints its own warning and never stops the boot.
if [[ "${RS_BOX_AGENT:-none}" != "none" ]]; then
    /usr/local/lib/rs/rs-logs-link || :
fi
# Login shells (byobu tabs, the agent, its MCP servers) inherit the preset
# field values too — the agent expands ${FIELD} references in .mcp.json from
# its own environment, which these lines populate. TWO homes, deliberately:
# ~/.bashrc covers interactive non-login bash, while ~/.profile covers every
# LOGIN shell — sh-family AND non-interactive `bash -lc`/`sh -lc` scripts,
# which never reach ~/.bashrc (Debian's early-return + bash-only sourcing;
# the same shell-family gap the /etc/profile.d PATH fix exists for).
if ! grep -q 'rs-box\.env' ~/.bashrc 2>/dev/null; then
    echo '[ -f "$HOME/.rs-box.env" ] && . "$HOME/.rs-box.env"' >> ~/.bashrc
fi
if ! grep -q 'rs-box\.env' ~/.profile 2>/dev/null; then
    echo '[ -f "$HOME/.rs-box.env" ] && . "$HOME/.rs-box.env"' >> ~/.profile
fi

# --- code-server editor (dist) — STAGE_EDITOR_DIST. Deploy + lazy-launch from
#     /opt/editor-dist when this box opted in (RS_SERVICE_CODE_SERVER=enabled —
#     the box-level toggle, default off since STAGE_BOX_EXT_UX), the mount is
#     populated, and no system bake exists. ONE shared script; non-fatal.
if [[ "${RS_SERVICE_CODE_SERVER:-disabled}" == "enabled" ]] \
   && [[ -e /opt/editor-dist/.local/bin/code-server ]] \
   && [[ ! -e /usr/bin/code-server ]]; then
    bash /opt/editor-dist/tools/code-server-deploy.sh || true
fi

# Role marker for the byobu status-bar plugin (~/.byobu/bin/60_rolename).
echo "${RS_SANDBOX_NAME}" > ~/.rs-role

# --- RS's skills for this box's agents → their HOME skills folders. Staged by
#     the project's rs-sandbox at /opt/rs-box-skills/<agent>/<skill>/SKILL.md
#     (read-only); copied here after ~/.rs-role, so the agent copy above is done
#     and a live write the project makes into this running box (it waits for
#     ~/.rs-role) cannot meet a half-made home. File by file: a temp name unique
#     to this boot, then a rename (`-T`: a folder at the target fails instead of
#     receiving the file); only SKILL.md is copied, a dot-named folder skipped.
#     Never fatal (a function called on the left of `||` runs without set -e):
#     a skill that cannot be copied is a warning in this log. Nothing while the
#     project marks this box's folder as still holding RS's old files.
rs_copy_skills() {  # $1 = staged agent folder, $2 = that agent's home skills folder
    local src n d tmp
    for src in "$1"/*/SKILL.md; do
        [ -f "$src" ] || continue
        n=$(basename "$(dirname "$src")")
        case "$n" in .*) continue ;; esac
        d="$2/$n"
        tmp=
        mkdir -p "$d" && tmp="$d/.SKILL.md.$$.tmp" && cp "$src" "$tmp" \
            && mv -fT "$tmp" "$d/SKILL.md" \
            || { [ -z "$tmp" ] || rm -f "$tmp" || :; echo "warning: RS's /$n skill could not be copied into $2" >&2 || :; }
    done
}
if [[ -d /opt/rs-box-skills && ! -e /opt/rs-box-skills/.old-files ]]; then
    rs_copy_skills /opt/rs-box-skills/claude "$HOME/.claude/skills" || :
    if [[ -n "$RS_PI_AGENT_DIR" ]]; then
        rs_copy_skills /opt/rs-box-skills/pi "$RS_PI_AGENT_DIR/skills" || :
    fi
fi

# bypassPermissions so an in-box `claude` doesn't prompt (the container is the
# security boundary). NO `hooks` key. The `attribution` block switches git/PR
# attribution OFF (co-author trailer, PR footer, AND the private session link —
# three keys) and `remoteControlAtStartup: false` keeps the Remote Control bridge
# (/rc) OFF by default (an absent key falls to the rollout default, which
# auto-starts it), and `feedbackDrafts: "off"` keeps Claude-drafted feedback OFF
# by default (rationale for all three at rscore._AGENT_SETTINGS_JSON). This
# printf and that constant (bundled into the agent download, deployed wherever no
# settings.json exists) are the two writers, a mirror, pytest-pinned; keep
# the JSON on ONE line (the pin json-loads it off this line).
mkdir -p ~/.claude
if [[ ! -f ~/.claude/settings.json ]]; then
    printf '%s\n' '{"permissions": {"defaultMode": "bypassPermissions"}, "theme": "dark", "env": {"CLAUDE_CODE_DISABLE_MOUSE_CLICKS": "1"}, "attribution": {"commit": "", "pr": "", "sessionUrl": false}, "remoteControlAtStartup": false, "feedbackDrafts": "off"}' \
        > ~/.claude/settings.json
fi

# --- Dev clone (dev preset): authed fork clone via the shared gitea --------
# GITEA_URL/TOKEN/USER + REPO_NAME are set only for a dev box (rs-sandbox's dev
# lane; mutually exclusive with RS_BOX_CLONE_* — the catalog forces clone:false
# on dev presets). credential-helper-store so later push/pull authenticate;
# origin = the agent's fork, upstream = the read-only mirror. Clone-if-absent
# idempotent, like the byo block below. FAILURE POSTURE = byo parity: a clone
# failure (gitea down, stale staged IP) exits non-zero and the box crash-loops
# under --restart unless-stopped until the designed heal (host re-stage →
# `rs-sandbox restart`) re-runs it with fresh wiring — deliberate, not a bug.
if [[ -n "${GITEA_TOKEN:-}" && -n "${GITEA_URL:-}" && -n "${REPO_NAME:-}" ]]; then
    ( umask 077 && printf '%s\n' \
        "${GITEA_URL//:\/\//:\/\/${GITEA_USER}:${GITEA_TOKEN}@}" > ~/.git-credentials )
    git config --global credential.helper store
    # The clone carries TWO remotes (origin=fork, upstream=mirror) holding the
    # same branch names, which makes `git checkout <branch>` ambiguous for every
    # branch but the cloned one ("matched multiple (2) remote tracking
    # branches"). defaultRemote restores the DWIM against the fork. --global is
    # correct: one repo per container is a structural invariant.
    git config --global checkout.defaultRemote origin
    DEV_REPO_DIR="/workspace/${REPO_NAME}"
    if [[ ! -d "${DEV_REPO_DIR}/.git" ]]; then
        echo "sandbox-box[${RS_SANDBOX_NAME}]: cloning fork ${GITEA_USER}/${REPO_NAME}"
        rm -rf "${DEV_REPO_DIR}"
        # Base branch at FIRST clone only — never re-asserted on a later boot
        # (the agent owns its fork and may be on any branch by then). The `:-`
        # form matches this block's own guard above: a bare deref would be an
        # unbound-variable death on a box created before this field existed.
        if [[ -n "${GITEA_BRANCH:-}" ]]; then
            git clone --branch "${GITEA_BRANCH}" \
                "${GITEA_URL}/${GITEA_USER}/${REPO_NAME}.git" "${DEV_REPO_DIR}"
        else
            git clone "${GITEA_URL}/${GITEA_USER}/${REPO_NAME}.git" "${DEV_REPO_DIR}"
        fi
    fi
    if ! git -C "${DEV_REPO_DIR}" remote get-url upstream >/dev/null 2>&1; then
        git -C "${DEV_REPO_DIR}" remote add upstream \
            "${GITEA_URL}/sandbox-admin/${REPO_NAME}.git"
    fi
    # The agent's git identity, pinned repo-LOCAL in the fork clone (B36): the
    # consumer's gitea account name + that account's email. Every boot,
    # idempotent (same values). LOCAL, not --global: it scopes the identity to
    # this clone and its worktrees (they share .git/config), and the clone
    # lives on the box's workspace volume, so a re-run keeps it with no heal.
    # The `@rs.invalid` literal MIRRORS cli/gitea.py's EMAIL_DOMAIN (this
    # script cannot import it) — a pytest pins the two together.
    git -C "${DEV_REPO_DIR}" config user.name "${GITEA_USER}"
    git -C "${DEV_REPO_DIR}" config user.email "${GITEA_USER}@rs.invalid"
    git -C "${DEV_REPO_DIR}" fetch upstream --quiet || true
fi

# --- Setup shell prelude (both setup runners below) ------------------------
# Every box setup runs in a PLAIN `bash -c`, NEVER a login shell: a login shell
# rebuilds PATH from /etc/profile and LOSES the image's ENV PATH /opt/conda/bin
# (pip → exit 127, python3 → the system one; B56 — and this box lineage forks
# off BEFORE minimal-base's profile.d ~/.local/bin drop-in, so a login shell here
# has neither conda nor ~/.local/bin). This entrypoint already sourced
# ~/.rs-box.env above, so a setup inherits the field values AND the full image
# environment. The prelude, run in the SAME shell as the setup, gives back what a
# login shell legitimately added: conda's `conda` function (sourced FIRST — a
# function is not inherited by a child shell, and conda.sh prepends condabin
# when CONDA_SHLVL is unset) so `conda activate <env>` works, then ~/.local/bin
# first on PATH so a setup can run a dist launcher or the console script it just
# installed (pip install --user X && X --init). Its last command always
# succeeds, so the setup's exit status is its own (set -e below still fails the
# boot on a failing setup). Single-quoted: $HOME/$PATH expand in the child.
# MIRRORS rscore.SETUP_SHELL_PRELUDE (the light-path setup harness) byte for
# byte — a pytest pins the two together.
_SETUP_PRELUDE='if [ -f /etc/profile.d/conda.sh ]; then . /etc/profile.d/conda.sh; fi; export PATH="$HOME/.local/bin:$PATH"'

# --- BYO clone (byo preset): clone repo@ref + run setup --------------------
# RS_BOX_CLONE_REPO/REF/SETUP are set only for a `byo` box: clone VISIBLY to
# /workspace/<repo-name>, pin REF (no drift), run SETUP in the clone (every boot —
# the container ~ resets on recreate; expected idempotent + cheap). SETUP runs in
# THIS box shell (the value arrived as host -e argv, never via a host shell),
# behind the setup shell prelude above (plain shell, not a login shell).
if [[ -n "${RS_BOX_CLONE_REPO:-}" ]]; then
    REPO_DIR="/workspace/$(basename "${RS_BOX_CLONE_REPO%.git}")"
    if [[ ! -d "${REPO_DIR}/.git" ]]; then
        echo "sandbox-box[${RS_SANDBOX_NAME}]: cloning ${RS_BOX_CLONE_REPO} → ${REPO_DIR}"
        rm -rf "${REPO_DIR}"
        git clone "${RS_BOX_CLONE_REPO}" "${REPO_DIR}"
    fi
    if [[ -n "${RS_BOX_CLONE_REF:-}" ]]; then
        echo "sandbox-box[${RS_SANDBOX_NAME}]: checkout ${RS_BOX_CLONE_REF}"
        git -C "${REPO_DIR}" fetch --depth 1 origin "${RS_BOX_CLONE_REF}" 2>/dev/null || true
        git -C "${REPO_DIR}" checkout --quiet "${RS_BOX_CLONE_REF}"
    fi
    if [[ -n "${RS_BOX_CLONE_SETUP:-}" ]]; then
        echo "sandbox-box[${RS_SANDBOX_NAME}]: running setup"
        ( cd "${REPO_DIR}" && bash -c "${_SETUP_PRELUDE}"$'\n'"${RS_BOX_CLONE_SETUP}" )
    fi
fi

# --- Preset setup (RS_BOX_SETUP): run ONCE per container filesystem --------
# Sentinel semantics, deliberately unlike the byo clone setup above: a preset
# setup installs software (e.g. a pinned pip package), so re-running every
# boot would put the network on the RESTART path — the sentinel keeps plain
# docker stop/start offline-safe. A re-run/recreate wipes the fs → the
# sentinel is gone → setup re-runs (the install must land on the fresh fs).
# Runs AFTER the env source above (a setup may rely on the field values) and
# with set -e in force: a failure kills the boot and the box crash-loops under
# --restart unless-stopped until healed (byo parity — deliberate, not a bug).
if [[ -n "${RS_BOX_SETUP:-}" && ! -f ~/.rs-box-setup-done ]]; then
    echo "sandbox-box[${RS_SANDBOX_NAME}]: running preset setup"
    # Plain bash -c behind the setup shell prelude (defined above the byo
    # block): never a login shell, conda function + ~/.local/bin restored.
    ( cd /workspace && bash -c "${_SETUP_PRELUDE}"$'\n'"${RS_BOX_SETUP}" )
    touch ~/.rs-box-setup-done
fi

# --- Render /workspace/.mcp.json from three sources (STAGE_BOX_EXT_UX) -----
# Regenerated WHOLESALE every boot — idempotent across reboots (NOT a blind
# append into an already-merged file, which would re-collide on the second boot).
#   source-1 = /workspace/.mcp-proxy.json  — the stable source the host writes
#              at create/restart, empty (a box's Services → MCP servers live in
#              its agents' own user lists).
#   source-2 = /opt/sandbox-box/extra-mcps.json — image-baked stdio MCPs (the
#              browser box's Playwright); base boxes don't carry the file.
# A name collision between the two is a hard error (refuse to start) so no other
# server can silently shadow the baked browser tooling.
# In a box that deploys pi (RS_PI_AGENT_DIR, set after the dist deploy above),
# pi reads the SAME servers from its HOME MCP settings (<agent dir>/mcp.json,
# read in every folder, no trust needed): RS merges its entries there by name,
# each marked `"rsManaged": true`, and leaves every other entry alone. Every RS
# entry carries `"exposure": "direct"` (pi declares the tools to the model by
# name, as claude does; pi's default hides them behind its scripting tool). In a
# RESTRICTED browser box (the default) the image's denied Playwright tools
# (/opt/sandbox-box/denied-tools.json, the same list claude's managed settings
# deny) are marked `hidden` in pi's per-tool exposure on that server's entry; a
# TRUSTED one (RS_BOX_BROWSER=trusted on an image with the trusted declaration)
# hides nothing and uses the unwrapped server declaration. The same keys stay on
# the /workspace/.mcp.json entries (claude ignores them), so an old
# /workspace/.pi/mcp.json link still in place carries the deny to pi too.
# Without pi: none of the pi wiring. Nothing goes into /workspace/.pi/.
# The render lives in agent/box-render-mcp.py (baked at this path): the host also
# streams it into a RUNNING box when an agent change gives the box pi, so one
# source serves the boot and the live wiring. A collision exits 1 = the boot stops.
python3 /usr/local/lib/rs-box/box-render-mcp.py

# --- Preset web app (RS_BOX_WEB_START): keep it running in the background ---
# rs-web-loop starts the app once the webui has told this box the address its
# tab is opened at (/workspace/.rs-web-address) and restarts it when that
# changes. Home is image-resident, so a plain stop/start keeps the last boot's
# loop pid and any unconsumed restart request: remove both, by name, first.
if [[ -n "${RS_BOX_WEB_START:-}" ]]; then
    rm -f ~/.rs-web-loop.pid ~/.rs-web-restart
    /usr/local/lib/rs/rs-web-loop >/dev/null 2>&1 &
fi

echo "sandbox-box[${RS_SANDBOX_NAME}]: ready (workspace at /workspace)"

# Idle. byobu sessions are created on first webui-tab / attach connect.
exec tail -f /dev/null
