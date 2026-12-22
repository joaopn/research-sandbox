#!/usr/bin/env bash
# entrypoint.supervisor.sh — Research Sandbox supervisor container entrypoint.
#
# Expected environment variables:
#   PROJECT          — project name (used for labels / byobu title)
#   SSH_PASSWORD     — password for the `research` user's SSH
#   HOST_GID         — host user's GID, for shared bind-mount access (optional)
#   DOCKER_DIND      — set to "true" when sysbox or --privileged is providing DIND
#
# Per-service env vars (RS_SERVICE_<ID>):
#   `research project create|update --enable/--disable <ids>` flips both
#   `research.service.<id>` labels (read by the webui) and `RS_SERVICE_<ID>`
#   env vars (read here) in lockstep. Conditional service start blocks
#   wrap themselves in:
#       if [[ "${RS_SERVICE_FOO:-enabled}" == "enabled" ]]; then
#           ...start foo...
#       fi
#   `supervisor` (sshd + byobu, formerly named `xterm`) is implicit
#   always-on — it's the substrate for `research project ssh` — and is
#   NOT gated by an env var. The first toggleable service is code-
#   server; conditional `if [[ "${RS_SERVICE_CODE_SERVER:-enabled}" ==
#   "enabled" ]]` block lives further down in this file.
#
# Startup order:
#   1. GID remap (for bind mounts from host).
#   2. Home-skel restore (volume hides image contents on first boot).
#   3. Stage .orchestrator/ and the project tree if this is a fresh volume;
#      RS's instructions and /log into the agent's home.
#   4. dockerd (DIND) in the background, wait for socket.
#   5. sshd.
#   6. Claude Code settings (bypassPermissions).
#   7. Byobu session template.
#   8. sleep infinity (tini reaps zombies for us).

set -euo pipefail

echo "=== Supervisor starting${PROJECT:+ for project '${PROJECT}'} ==="

# --- GID remap so host user (shared GID) can rw bind-mounted files ---
if [[ -n "${HOST_GID:-}" ]]; then
    sudo groupmod -o -g "${HOST_GID}" research 2>/dev/null || true
fi

# --- Restore home from skel on first boot (volume mount hides image contents) ---
sudo chown research:research /home/research
umask 002
if [[ ! -f ~/.bashrc ]]; then
    cp -a /etc/research-skel/. ~/
fi
if ! grep -q 'umask 002' ~/.bashrc 2>/dev/null; then
    echo 'umask 002' >> ~/.bashrc
fi

# Role marker for the byobu status-bar plugin (~/.byobu/bin/60_rolename).
# Written every boot to survive image swaps; SSH login sessions strip the
# container's env, so a file is the lowest-common-denominator carrier.
echo supervisor > ~/.rs-role

# --- Restore Claude credentials stashed by a project's Update
#     (which copies ~research/.claude into the workspace bind-mount before
#     making the new container, so the creds survive the swap without
#     ever touching the host outside the project's own workspace dir).
#     The stash is purely internal to the recreate machinery —
#     it's NOT populated by any host-side flow; each project's credentials
#     are owned by its own supervisor and never cross project boundaries.
#
#     Two stash points, restored independently:
#       /workspace/.creds-stash/        → ~/.claude/  (dir contents)
#       /workspace/.creds-stash-home.json → ~/.claude.json  (sibling file)
#
#     `.claude.json` is a $HOME-root dotfile, NOT under .claude/. It
#     carries the `oauthAccount` claim; without it, interactive claude
#     treats the user as logged-out even when .credentials.json is
#     valid.  ---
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
# pi's relocated agent dir (auth.json + sessions + trust + the PI's own mcp.json
# and extensions) — the third stash point (STAGE_PI_AGENT). The WHOLE dir moved
# and is restored WHOLE: everything in it is the operator's now — the settings
# (the dist ships its canonical copy beside local/ and the post-start deploy
# installs it only where none exists), the npm/ tree of packages added with
# `pi install`, mcp.json (`pi mcp add`, `/mcp` toggles), extensions/ and the
# fd/rg pi fetched into bin/. Nothing is dropped: pi 0.x dists shipped a package
# there, which is why an earlier restore deleted npm/ and settings.json. Leaf
# only: never rm the parent share/.
if [[ -d /workspace/.creds-stash-pi ]]; then
    sudo mkdir -p /home/research/.local/share/pi-agent
    sudo rm -rf /home/research/.local/share/pi-agent/agent
    sudo mv /workspace/.creds-stash-pi /home/research/.local/share/pi-agent/agent
    sudo chown -R research:research /home/research/.local
    echo "restored pi auth from /workspace/.creds-stash-pi"
fi

# --- Git auth restore: the GitHub SSH key + the git commit identity ---
#     Inert on the research flavor TODAY (the light path that stages git auth
#     runs on the docker box and the sandbox-dind supervisor, not here) — but
#     _stash_git_auth_for_rebuild is called from _recreate_supervisor, which
#     serves EVERY dind flavor. A stash with no matching restore would strand
#     the key in the workspace on host disk permanently; the asymmetry is the
#     bug, so this block stays even where it never fires.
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

# --- Workspace first-boot staging ---
# Under host bind-mount, /workspace is owned by the host user. Under sysbox's
# user namespace the chown may fail (host uid outside the ns-uid range); under
# named volumes it lands root-owned and must be reclaimed. Either way: try
# once, ignore failure, rely on HOST_GID + setgid bit for shared access.
if [[ "$(stat -c %U /workspace)" != "research" ]]; then
    sudo chown research:research /workspace 2>/dev/null || true
fi
mkdir -p /workspace/.orchestrator/logs \
         /workspace/plan /workspace/plan/draft /workspace/plan/archive \
         /workspace/logbook/supervisor /workspace/logbook/pi \
         /workspace/shared /workspace/workers \
         /workspace/.workers /workspace/staging /workspace/results
# /workspace/mnt is the parent of the project's mounted folders (`--mount
# PATHS` / the create dialog's "Add folders": one RO bind per host path at
# /workspace/mnt/<basename>/). Docker auto-creates it root-owned when any
# such mount lands; mkdir it here when none did, so the worker and role-MCP
# binds of the whole mnt/ tree never trip over a missing path.
[[ -d /workspace/mnt ]] || mkdir -p /workspace/mnt
# Same reclaim as /workspace above, for both parents a mount or the host-side
# pre-create can leave root-owned before the entrypoint runs (a root-owned
# shared/ breaks role-MCP enable, which mkdirs /workspace/shared/<role>/ as
# the research user). Idempotent.
for d in /workspace/mnt /workspace/shared; do
    if [[ "$(stat -c %U "$d")" != "research" ]]; then
        sudo chown research:research "$d" 2>/dev/null || true
    fi
done
# The project agent's own mailbox (/workspace/shared/<name>/ is the one folder
# each worker and this agent writes for the others, shared/.boxes/<box>/ each
# box created sharing files; every worker sees all of shared/ read-only, a
# sharing box only shared/.boxes/ and shared/agent/). The research user owns
# it: this runs as research. Nothing in /workspace/.claude/ or /workspace/.pi/:
# they are the user's (RS's files go into the agent's home).
mkdir -p /workspace/shared/agent

# --- The agents' session logs → /workspace/.rs/logs (agent/rs-logs-link), after
#     the saved home is back and before an agent can start. It prints its own
#     warning and never stops the boot.
/usr/local/lib/rs/rs-logs-link || :

# --- RS's research instructions → ~/.claude/rules/rs-instructions.md, at every
#     boot, after the saved home is back and before dockerd. Claude Code (and
#     RS's pi extension) load every rule file in that folder in every session
#     and subagent. Never the workspace: /workspace/.claude/ is the user's own.
#     ONE `&&` chain with ONE failure branch: on the left of `||` the shell
#     ignores `set -e`, so a `;`-list would install a cut-short file and carry
#     on; every command in the failure branch ends `|| :` so nothing there can
#     abort the boot. The byte count is computed INSIDE the chain (a missing
#     template must not abort the boot either). RS's OLD layout — the link
#     /workspace/CLAUDE.md -> .claude/CLAUDE.md — blocks the write: the agent
#     would read two copies; the host's start reports the error.
RS_INSTR_NOTICE=/opt/claude-templates/rs-instructions-notice.md
RS_INSTR_TEXT=/opt/claude-templates/CLAUDE.md
RS_INSTR_DIR=/home/research/.claude/rules
if [ -L /workspace/CLAUDE.md ] && [ "$(readlink /workspace/CLAUDE.md)" = .claude/CLAUDE.md ]; then
    echo "error: /workspace/CLAUDE.md is RS's old link to .claude/CLAUDE.md; RS's instructions were not written (remove the link, then stop the project and start it again)" >&2 || :
else
    tmp=; want=; mkdir -p "$RS_INSTR_DIR" && want=$({ cat "$RS_INSTR_NOTICE" && printf '\n' && cat "$RS_INSTR_TEXT"; } | wc -c) && tmp=$(mktemp "$RS_INSTR_DIR/.rs-instructions.XXXXXX") && { cat "$RS_INSTR_NOTICE" && printf '\n' && cat "$RS_INSTR_TEXT"; } >"$tmp" && [ "$(wc -c <"$tmp")" -eq "$want" ] && chmod 0444 "$tmp" && mv -fT "$tmp" "$RS_INSTR_DIR/rs-instructions.md" || { [ -z "$tmp" ] || rm -f "$tmp" || :; echo "warning: RS's instructions could not be written into the agent's home; the next start writes them again" >&2 || :; }
fi

# --- The supervisor's /log command → ~/.claude/commands/log.md (a user-level
#     command, every folder), at every boot from the image's copy, after the
#     saved home is back. The logbook templates it names are read from the
#     image (/opt/claude-templates/), never copied. RS's OLD copy,
#     /workspace/.claude/commands/log.md, blocks the write while the project
#     record's old_files_cleared flag is unset (the host's start then reports
#     it): RS writes no new copy while an old one is there; once the flag is
#     set, a log.md there is the user's own and never stops this one. The
#     flag is read in an `if` (exempt from set -e); the write is ONE `&&` chain
#     with ONE failure branch, a temp name that does not end in `.md`, and
#     `mv -T`; nothing here can abort the boot.
RS_LOG_SRC=/opt/claude-templates/commands/log.md
RS_LOG_DIR=/home/research/.claude/commands
if python3 -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("old_files_cleared") is True else 1)' /workspace/.orchestrator/project.json 2>/dev/null \
   || { [ ! -L /workspace/.claude/commands/log.md ] && [ ! -e /workspace/.claude/commands/log.md ]; }; then
    tmp=; mkdir -p "$RS_LOG_DIR" && tmp=$(mktemp "$RS_LOG_DIR/.log.md.XXXXXX") && cp "$RS_LOG_SRC" "$tmp" && chmod 0644 "$tmp" && mv -fT "$tmp" "$RS_LOG_DIR/log.md" || { [ -z "$tmp" ] || rm -f "$tmp" || :; echo "warning: RS's /log command could not be written into the agent's home; the next start writes it again" >&2 || :; }
else
    echo "error: /workspace/.claude/commands/log.md is RS's old copy of the /log command; RS's new one was not written (remove or rename it, then stop the project and start it again)" >&2 || :
fi

# --- Claude Code settings (bypassPermissions + the rs-audit-stop Stop hook).
#     setup.sh is a template from the image, copied+run once per fresh home.
#     MUST run BEFORE dockerd starts: the host blocks on dockerd-ready before it
#     stages the agent dist, whose no-clobber settings install would otherwise
#     race this write and could drop the hook (STAGE_AGENT_DIST_SETTINGS S1-D2).
#     Placement window: after the creds-stash restore (so a restored settings.json
#     wins), before dockerd — do NOT hoist above the skel restore (it would
#     pre-create ~/.bashrc and skip the home restore). ---
if [[ -f /opt/claude-templates/setup.sh ]]; then
    # shellcheck source=/dev/null
    source /opt/claude-templates/setup.sh
fi

# --- The inner daemon's resolvers: the project's own, handed over by the host
#     as RS_SANDBOX_DNS (comma-separated, validated public IPv4 literals). Every
#     inner container — the default bridge included, which would otherwise fall
#     back to Google's resolvers — then resolves through the resolvers the
#     locked router rules admit. Rendered here, outside the mirrored cgroup
#     block below. ---
DNS_FLAGS=""
for _dns in $(echo "${RS_SANDBOX_DNS:-}" | tr ',' ' '); do
    DNS_FLAGS="$DNS_FLAGS --dns $_dns"
done

# --- The inner fence: nothing in the inner daemon reaches anything until the
#     host has put the egress route in and seen the inner guard in place; it
#     lifts the fence then. Up before dockerd, which restarts kept containers
#     as it starts. Only in a container made with RS_INNER_FENCE=1 (a project).
#     A fence that cannot go up leaves dockerd off and a marker for the host
#     (LOCKSTEP: rscore.INNER_FENCE_FAILED_MARKER). MIRROR block: the same text
#     in entrypoint.sandbox-dind.sh and entrypoint.supervisor.sh. ---
if [[ "${RS_INNER_FENCE:-}" == "1" ]] && ! /usr/local/lib/rs/rs-inner-fence up; then
    echo "ERROR: the inner fence could not be put up; dockerd is not started" >&2
    touch /dev/shm/rs-inner-fence-failed
    DOCKER_DIND=false
fi

# --- Start dockerd (DIND) in the background ---
if [[ "${DOCKER_DIND:-}" == "true" ]] && command -v dockerd >/dev/null 2>&1; then
    echo "Starting dockerd..."
    # Clean up stale PID/socket files from a previous run (container restart).
    sudo rm -f /var/run/docker.pid /var/run/docker.sock
    # cgroup v2 nesting (the upstream docker-in-docker boot dance): a cgroup
    # with processes cannot enable subtree controllers; without delegation
    # --privileged inner containers run with NO resource limits. Move the
    # root's processes into /init and delegate; a process entering the root
    # after the move (a host `docker exec`) fails the write busy, so the pass
    # repeats while the root's process list changes (read with a builtin: a
    # forked reader would sit in the root). Never fatal (`|| :`); redundant
    # under sysbox; the host checks the outcome. MIRROR block — byte-identical
    # in entrypoint.sandbox-dind.sh; pytest-pinned.
    if [[ -f /sys/fs/cgroup/cgroup.controllers ]]; then
        sudo sh -c 'mkdir -p /sys/fs/cgroup/init || :; p=-; while :; do xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs || :; sed -e "s/ / +/g" -e "s/^/+/" < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control && break; q=; while read -r x; do q="$q $x"; done < /sys/fs/cgroup/cgroup.procs || break; [ "$q" != "$p" ] || break; p=$q; done' || :
    fi
    sudo sh -c "dockerd $DNS_FLAGS > /tmp/dockerd.log 2>&1 &"
    # Wait up to 30s for the socket.
    for _ in $(seq 1 30); do
        if docker info >/dev/null 2>&1; then
            echo "dockerd ready."
            break
        fi
        sleep 1
    done
    if ! docker info >/dev/null 2>&1; then
        echo "WARNING: dockerd did not become ready; see /tmp/dockerd.log" >&2
    fi
fi

# --- MCP proxy: rs-inner bridge + proxy container in the inner dockerd ----
# Workers spawned by `rs-worker spawn --mcps ...` join rs-inner and resolve
# the proxy by DNS as `mcp-proxy:8888`, which routes to the project's worker
# services. mcp-reload is idempotent: it renders config, ensures rs-inner
# exists, and either SIGHUPs a running proxy or spawns one. The host runs the
# same script after a worker service is enabled or disabled.
/usr/local/lib/rs/mcp-reload || echo "WARNING: mcp-reload failed at boot" >&2

# --- Inner-bridge guard (always on) ---------------------------------------
# Boxes, workers and role services must not reach the project container, the
# registry or any other neighbour on the project's network; they keep the
# internet, gitea's HTTP port and the shared MCP gateway.
# Re-run by the host after dev wiring.
/usr/local/lib/rs/rs-inner-guard || \
    echo "WARNING: inner guard failed to apply" >&2

# Boxes are PI-owned: they boot un-authed and the PI authenticates in-tab
# (/login). There is no automatic supervisor→box credential propagation — no
# watcher to launch here.

# --- SSH ---
if [[ -n "${SSH_PASSWORD:-}" ]]; then
    echo "research:${SSH_PASSWORD}" | sudo chpasswd
fi
# /run is new at every boot and hides the image's /run/sshd, without which sshd
# refuses to start.
sudo mkdir -p /run/sshd
sudo /usr/sbin/sshd

# --- code-server editor (dist) — STAGE_EDITOR_DIST. The minimal-lineage bake is
#     gone (slice 2); the editor is a host-cached dist. For the SUPERVISOR this
#     block is effectively a no-op at first boot: the entrypoint runs at
#     container-start, BEFORE the post-start `_stage_editor_dist`, so
#     /opt/editor-dist is empty here. The supervisor's OWN editor is brought up by
#     that staging's deploy_local (a post-start `docker exec` of this same deploy
#     script). The block stays for parity with the interactive leaves and to cover
#     a boot where the mount is already populated. Coexistence + populated-mount
#     guards keep it safe (no system bake exists now → the `! -e` guard passes).
if [[ "${RS_SERVICE_CODE_SERVER:-enabled}" == "enabled" ]] \
   && [[ -e /opt/editor-dist/.local/bin/code-server ]] \
   && [[ ! -e /usr/bin/code-server ]]; then
    bash /opt/editor-dist/tools/code-server-deploy.sh || true
fi

# --- reader (dist) — STAGE_READER. The mobile artifact reader, default OFF
#     (RS_SERVICE_READER defaults to disabled, mirroring the service's create-time
#     default). Same first-boot no-op shape as the editor block above: the mount is
#     empty at container-start, so the supervisor's OWN reader is brought up by the
#     post-start `_stage_reader_dist` deploy_local (a `docker exec` of this same
#     deploy script). The block stays for parity + to cover a host/daemon-reboot
#     restart where the staged mount persists in the container fs. Populated-mount
#     guard keeps it safe.
if [[ "${RS_SERVICE_READER:-disabled}" == "enabled" ]] \
   && [[ -e /opt/reader-dist/.local/bin/jupyter-nbconvert ]]; then
    bash /opt/reader-dist/tools/reader-deploy.sh || true
fi

# Byobu is NOT pre-started here. `research project attach` creates the "main"
# session lazily if needed. Pre-starting would freeze a bash process that
# predates `usermod -aG docker research` (docker-ce is installed at project
# create time), so the attached shell would lack the docker group.

echo "=== Supervisor ready ==="
echo "Workspace: /workspace"
echo "Attach:    docker exec -it <container> byobu attach -t main"
echo "SSH:       $( [[ -n "${SSH_PASSWORD:-}" ]] && echo "research@<host>:<published-port>" || echo "not configured" )"

# tini is PID 1 (ENTRYPOINT) and reaps zombies. sleep infinity keeps PID 1 alive.
exec sleep infinity
