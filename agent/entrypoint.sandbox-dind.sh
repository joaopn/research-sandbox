#!/usr/bin/env bash
# entrypoint.sandbox-dind.sh — substrate for a --workflow sandbox-dind project: the
# sandbox flavor PLUS inner Docker (DIND) (STAGE_SANDBOX_DIND_AGENT).
#
# This boots the inner dockerd + the rs-inner bridge, ssh, and
# (when enabled) the editor. The agents and the rs-sandbox box harness are NOT
# baked into this image — they're staged post-start by the host: _stage_agent_dist
# populates /opt/agent-dist for any boxes (the ticked agents plus claude) and, when
# the project has agents, deploys the ones it runs into ~/.local (exactly the
# ticked ones); _stage_rs_sandbox installs /usr/local/bin/rs-sandbox (the box harness is
# a standing dind utility now — STAGE_DIND_UNIFY). So this entrypoint has NO agent-cp
# block — it mirrors the research supervisor, which also relies on the post-start
# staging. There is no MCP proxy in these projects: boxes reach the MCP servers
# ticked for them under Services → MCP through the shared gateway.
#
# Expected env: PROJECT, SSH_PASSWORD, HOST_GID, DOCKER_DIND, RS_SERVICE_CODE_SERVER.

set -euo pipefail

echo "=== Sandbox-dind substrate starting${PROJECT:+ for project '${PROJECT}'} ==="

# --- GID remap so host user (shared GID) can rw bind-mounted files ---
if [[ -n "${HOST_GID:-}" ]]; then
    sudo groupmod -o -g "${HOST_GID}" research 2>/dev/null || true
fi

# --- Restore home from skel on first boot (volume hides image contents) ---
sudo chown research:research /home/research
umask 002
if [[ ! -f ~/.bashrc ]]; then
    cp -a /etc/research-skel/. ~/
fi
if ! grep -q 'umask 002' ~/.bashrc 2>/dev/null; then
    echo 'umask 002' >> ~/.bashrc
fi
echo sandbox-dind > ~/.rs-role

# --- Restore Claude creds stashed by a recreate (project update) ---
# The sandbox-dind supervisor now RUNS an agent (STAGE_SANDBOX_DIND_AGENT), so its
# creds must survive an Update's new container the same way the research
# supervisor's do: _recreate_supervisor copies ~/.claude into the workspace before
# it makes the new container; restore it here (before dockerd / the host's post-start
# _stage_agent_dist, so a restored settings.json wins the dist's no-clobber install).
# First create boots un-authed (the PI runs `claude` + /login in the tab); this only
# fires on a recreate that had creds.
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
#     Same recreate-survival mechanism as the Claude creds above:
#     _stash_git_auth_for_rebuild copies these into the workspace before the new
#     container is made, and staging them is create-time only — so without this
#     restore an Update would silently disarm the box's git auth.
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

# --- Workspace: the orchestrator dir (extensions.json + project.json), the
#     parent of the mounted folders (--mount lands at /workspace/mnt/<name>/;
#     docker auto-creates the parent root-owned when a mount lands, so reclaim
#     it like /workspace), the mailboxes' parent shared/ (a box created
#     sharing files sees shared/.boxes/ and shared/agent/ read-only and its
#     own shared/.boxes/<box>/ read-write; a box that does not share sees
#     none of it; the project agent's mailbox is shared/agent/). Nothing in
#     /workspace/.claude/ or /workspace/.pi/: they are the user's (RS's skills
#     go into the agent's home). No plan/logbook/workers tree — there are no
#     workers; the agent, when one is selected, keeps its templates elsewhere.
if [[ "$(stat -c %U /workspace)" != "research" ]]; then
    sudo chown research:research /workspace 2>/dev/null || true
fi
mkdir -p /workspace/.orchestrator/logs
[[ -d /workspace/mnt ]] || mkdir -p /workspace/mnt
[[ -d /workspace/shared ]] || mkdir -p /workspace/shared
for d in /workspace/mnt /workspace/shared; do
    if [[ "$(stat -c %U "$d")" != "research" ]]; then
        sudo chown research:research "$d" 2>/dev/null || true
    fi
done
mkdir -p /workspace/shared/agent

# --- The agents' session logs → /workspace/.rs/logs (agent/rs-logs-link), after
#     the saved home is back and before an agent can start. It prints its own
#     warning and never stops the boot.
/usr/local/lib/rs/rs-logs-link || :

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

# --- Start dockerd (DIND) in the background (hosts the inner boxes) ---
if [[ "${DOCKER_DIND:-}" == "true" ]] && command -v dockerd >/dev/null 2>&1; then
    echo "Starting dockerd..."
    sudo rm -f /var/run/docker.pid /var/run/docker.sock
    # cgroup v2 nesting (the upstream docker-in-docker boot dance): a cgroup
    # with processes cannot enable subtree controllers; without delegation
    # --privileged inner containers run with NO resource limits. Move the
    # root's processes into /init and delegate; a process entering the root
    # after the move (a host `docker exec`) fails the write busy, so the pass
    # repeats while the root's process list changes (read with a builtin: a
    # forked reader would sit in the root). Never fatal (`|| :`); redundant
    # under sysbox; the host checks the outcome. MIRROR block — byte-identical
    # in entrypoint.supervisor.sh; pytest-pinned.
    if [[ -f /sys/fs/cgroup/cgroup.controllers ]]; then
        sudo sh -c 'mkdir -p /sys/fs/cgroup/init || :; p=-; while :; do xargs -rn1 < /sys/fs/cgroup/cgroup.procs > /sys/fs/cgroup/init/cgroup.procs || :; sed -e "s/ / +/g" -e "s/^/+/" < /sys/fs/cgroup/cgroup.controllers > /sys/fs/cgroup/cgroup.subtree_control && break; q=; while read -r x; do q="$q $x"; done < /sys/fs/cgroup/cgroup.procs || break; [ "$q" != "$p" ] || break; p=$q; done' || :
    fi
    sudo sh -c "dockerd $DNS_FLAGS > /tmp/dockerd.log 2>&1 &"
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

    # The rs-inner bridge the boxes join (rs-sandbox pins them at
    # 192.168.99.14-25). Docker's own allocation is confined to
    # 192.168.99.128/25 so a container joined without --ip never takes a pinned
    # address; the gateway is named because docker otherwise takes the first
    # address of the ip-range for it. LOCKSTEP: container/supervisor/mcp-reload.sh
    # creates the same network in a research (legacy) project.
    if docker info >/dev/null 2>&1; then
        docker network inspect rs-inner >/dev/null 2>&1 \
            || docker network create --subnet 192.168.99.0/24 --gateway 192.168.99.1 \
                --ip-range 192.168.99.128/25 rs-inner >/dev/null \
            || echo "WARNING: could not create the rs-inner network" >&2
    fi

    # Inner-bridge guard (always on): boxes must not reach the project
    # container, the registry or any other neighbour on the project's network;
    # they keep the internet, gitea's HTTP port and the shared MCP gateway. Mirrors entrypoint.supervisor.sh.
    /usr/local/lib/rs/rs-inner-guard || \
        echo "WARNING: inner guard failed to apply" >&2
fi

# --- SSH ---
if [[ -n "${SSH_PASSWORD:-}" ]]; then
    echo "research:${SSH_PASSWORD}" | sudo chpasswd
fi
# /run is new at every boot and hides the image's /run/sshd, without which sshd
# refuses to start.
sudo mkdir -p /run/sshd
sudo /usr/sbin/sshd

# --- code-server editor (dist) — STAGE_EDITOR_DIST. The bake is gone (slice 2);
#     the editor (artifact-management surface) is a host-cached dist. Like the
#     research supervisor, this block is effectively a no-op at first boot (the
#     entrypoint runs BEFORE the post-start `_stage_editor_dist`, so
#     /opt/editor-dist is empty here) — the management box's OWN editor is brought
#     up by that staging's deploy_local. Kept for parity + a populated-mount boot;
#     coexistence + populated-mount guards keep it safe.
if [[ "${RS_SERVICE_CODE_SERVER:-enabled}" == "enabled" ]] \
   && [[ -e /opt/editor-dist/.local/bin/code-server ]] \
   && [[ ! -e /usr/bin/code-server ]]; then
    bash /opt/editor-dist/tools/code-server-deploy.sh || true
fi

# --- reader (dist) — STAGE_READER. Default OFF; same first-boot no-op shape as
#     the editor block (deploy runs post-start via _stage_reader_dist deploy_local;
#     this block covers a restart with an already-populated mount). Reader surfaces
#     mostly-empty listings on sandbox-dind (few research artifact roots) — that's
#     the deferred-tailoring degradation, not a bug.
if [[ "${RS_SERVICE_READER:-disabled}" == "enabled" ]] \
   && [[ -e /opt/reader-dist/.local/bin/jupyter-nbconvert ]]; then
    bash /opt/reader-dist/tools/reader-deploy.sh || true
fi

# --- tracking service: the host sets RS_TRACKING=1 from the project's record
#     for a project of a type that keeps a research record; without it nothing
#     is started. It is not one of the operator's switchable services (no
#     RS_SERVICE_* variable). The loop runs as this script's user (the agents'
#     user) and restarts the service whenever it ends; its output goes beside
#     the Reader's log. Started in the background, so nothing in it can abort
#     this boot.
if [[ "${RS_TRACKING:-}" == "1" ]]; then
    nohup /usr/local/lib/rs/track/rs-track-loop >> /tmp/rs-track.log 2>&1 < /dev/null &
fi

echo "=== Sandbox-dind ready ==="
echo "Workspace:    /workspace"
echo "Agent:        run \`claude\` or \`pi\` in this tab, whichever this project carries (locked egress; inner Docker available)"
echo "Boxes:        rs-sandbox   (box harness staged at create)"

# tini is PID 1 (ENTRYPOINT) and reaps zombies. sleep infinity keeps PID 1 alive.
exec sleep infinity
