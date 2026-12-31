---
title: CLI reference
parent: User guide
nav_order: 23
---
# CLI reference

The complete `research.py` surface. Every subcommand also has `--help`; this is the map, not a substitute for it.

`start`, `stop`, `images list`, `images build` and `webui cert-tailscale` run on the machine. Every other command runs in RS's container, `rs-broker`, so RS has to be running; `docker exec -it rs-broker research …` is the same command without Python on the machine.

Every command needs `RS_DATA` in `.env` ([Install](install.md)) and stops with an error without it, except `images list` and `images build`. `<data>` below stands for that folder. Settings go in `.env`: of those given in the shell, only `RS_GITHUB_PAT` and `RS_GITHUB_SSH_KEY_FILE` reach a command, and an `RS_DATA` exported there wins over the one in `.env` at `start`.

A file or folder given to a command has to be in RS's data, cache or datasets folder, named by its absolute path.

### Infrastructure

```
start [--rebuild]                  Build images (if missing) + start RS's container and the shared fleet (router,
                                   registry, gitea, enabled MCPs, webui) + cache agent/editor dists. Applies a
                                   changed .env; restarts RS's container only when something changed, and refuses
                                   to while a job runs, naming the jobs
                                   --rebuild builds every image again from the checkout, then pulls again each
                                   download that is stale; one that fails keeps its old copy, and the command then
                                   ends with an error once RS is up
stop                               Stop the whole shared fleet: webui, shared MCPs, gitea, registry, router, then
                                   RS's container. Projects, images and volumes untouched. Non-zero exit if
                                   anything survives
images list                        Print the images RS builds, in build order: name, Dockerfile, build folder
images build [<image>...]          Build the named images, or all of them, in that order; stops at the first that
                                   fails. Starts no container; needs no .env and no data folder. Uses the versions
                                   in versions.env, not the ones changed on this installation
images versions                    Print current image version pins: versions.env, with the versions changed on this
                                   installation applied
images outdated                    Look up the newest release of each pin and print it beside the current one; for a
                                   pin it cannot look up, print where to check. Changes nothing
```

### Project lifecycle

```
project create <name> [opts]       Create a project (options below)
project attach <name>              docker exec + byobu attach (sign in to Claude here)
project ssh <name>                 Print SSH connection info (host port + password)
project list                       Show all projects
project status <name>              Detailed state + the containers inside the project
project stop  <name|--all>         Stop the project's container without destroying
project start <name|--all>         Start a stopped project's container as it was left; brings nothing new from RS
project update <name> [--rebuild] [--fresh] [--enable IDS] [--disable IDS]
               [--egress open|locked|allowlist]
               [--[no-]block-own-web] [--[no-]block-handmade-subagents]
                                   With no option: bring RS's current images, agents and instructions
                                   into the project, running or stopped (it runs afterwards);
                                   --fresh leaves what was installed outside /workspace behind;
                                   --rebuild first builds RS's images again and renews the stale downloads
project update-agent <name>        Deploy the cached agents into a running project + its running boxes (live)
project destroy <name|--all>       Remove container + workspace + network + creds (multiple names ok)
```

**`project create` options:**

```
--workflow <name>          The project's workflow (required: a create without it is refused). See `workflow list`.
--mount <paths>            Comma-separated folders inside RS's folders (repeatable), each RO at
                           /workspace/mnt/<basename>/
--egress {open,locked,allowlist}   Egress policy (default: locked);
                           allowlist: only the hosts on the Allowlist (`settings allowlist`)
--enable / --disable <ids> Services to turn on or off at create (code-server, reader, node)
--memory / --cpus <limit>  Docker resource limits (e.g. 16g / 4)
--dind {auto,sysbox,privileged}   Container runtime (default: auto)
--ssh-port <port>          Explicit SSH host port
--agent / --agents <a[,b]> agent dist(s) to deploy at boot (docker boxes: the full set; a sandbox-dind or dev project's container: exactly the set, with claude still offered to its boxes)
--repo URL --ref SHA       clone repo@ref into /workspace/<name> at create (docker boxes and sandbox-dind projects)
--setup-script <snippet>   Shell snippet run once after checkout (RS_GITHUB_PAT for a private clone)
--git-user-name / --git-user-email   git commit identity configured in the box at create
--harness-mode <mode>      Working mode a dev project's agent starts in (none, direct, doer-checker, checker-doer, planner-doer-checker)
--doer-agent / --checker-agent <agent>   The agent that runs the doer / the checker of a dev project with both agents:
                           switched (the other agent), claude or pi (default: the session's own).
                           `project update` takes them too, and
                           `project update --reset doer_agent` goes back to the default
--analyst-agent <agent>    The same choice for the analysts of a researcher or lab project with both agents
--surveyor-agent claude    Give pi's sessions a surveyor too, in a researcher or lab project with both agents: it runs on
                           Claude Code, since pi has none (default: Claude Code's sessions only)
--referee-agent <agent>    The same choice for the referee of a researcher or lab project with both agents
--editor-agent <agent>     The same choice for the editor of a lab project with both agents
--test-policy <policy>     Test policy a dev project starts on: light (default) or full
--style <style>            Writing style the project's agent starts on: none (default), academic, direct, terse, stop-slop, humanizer or one of your own (`style list`)
--skills <ids>             The skills of RS's collection the project starts with, comma-separated (`skill list`); "" for none
                           (default: those of the project's type). Only for a workflow with its own inner Docker
--[no-]block-own-web       (dev, researcher, companion, lab) Turn off the agent's own web search and page fetch, for
                           the session and every subagent (default: on when search is switched on; refused while
                           it is off). Connect the agent to the service with `mcp wire <name> --set search`, or it
                           has no web. `project update` takes it too, alone or with the one below
--[no-]block-handmade-subagents   (dev, researcher, companion, lab) Refuse a subagent that RS did not install and that
                           is not built into Claude Code or pi (default: off). `project update` takes it too, like the one above
--import-from PROJECT      (lab workflow) Start from a stopped researcher project's research: its workspace copied
                           into the new one, every file at its old place, its research imported into the record. The new project
                           starts signed out; entries the import could not place are finished by running
                           bash finish-import.sh in its terminal after signing in. PROJECT is not changed and must
                           stay stopped while it is copied
```

`project create` and `project update` accept repeated `--context AGENT:MODEL=TOKENS` options. For example, `--context pi:openai-codex/gpt-6.3-astra=872000 --context claude:opus=1000000` sets pi's context window and Claude Code's auto-compact window. Use `--context claude:opus=` to reset just that model. A change applies to new sessions, at the next start if stopped. A larger window can cost more and cannot raise the provider's limit.

Inside a project with Docker, `rs-sandbox create` and `rs-sandbox settings` take the same `--context` option for the box's own agent. For a pi box, `--pi-model provider/model` and `--pi-thinking high` choose its startup settings. An empty value on `settings` resets that field.

#### Authenticating the clone

Two mutually exclusive options; supplying both is refused.

| | PAT | SSH key |
|---|---|---|
| Supplied as | `RS_GITHUB_PAT=<token>` | `RS_GITHUB_SSH_KEY_FILE=<path to private key>` |
| Clone transport | https | ssh, via `ssh.github.com:443` |
| Stored in the box | the clone's remote URL, i.e. `.git/config` under `/workspace` — **which is a host bind-mount** | `~/.ssh/github` (0600), in the container layer only |
| Later pushes | work (token is in the remote) | work, if the key has write access |
| Scope | can be fine-grained per-repo | account-wide unless you use a per-repo deploy key |

Neither is ever a CLI flag, and the SSH key is a **file path**, never an env value —
key material must not reach `ps` or `/proc/<pid>/environ`. The key is delivered into
the container over `docker exec` stdin, so it never appears in `docker inspect`.

The SSH option requires a `github.com` repo (it writes a GitHub-specific
`~/.ssh/config`) and uses port 443 because the locked-egress router drops port 22.
GitHub's host keys are pinned, so there is no trust-on-first-use step.

Pair either with `--git-user-name` / `--git-user-email` — without a commit identity
git refuses to commit. Both the key and the identity survive `project stop`/`start`.

> **Prefer a per-repo deploy key.** The agent running in the box can read
> `~/.ssh/github`, and RS cannot scope the key for you. See `docs/SECURITY.md`.

### Dists (host-cached, cp-deployed at boot — not baked)

```
agent  show | pull | refresh [--agent claude|pi]   Manage the agent dists (Claude Code, pi)
editor show | pull | refresh                      Manage the code-server (editor) dist
```

With the hold on new releases on (`settings release-min-age`, below), `refresh` takes the newest release at least that many days old instead of upstream's newest, and says which newer release it held back.

pi reads `.claude/rules/` (path-scoped rules), `.claude/CLAUDE.md`, `CLAUDE.local.md`, a subdirectory's `CLAUDE.md` and your own `~/.claude/CLAUDE.md` like Claude Code does, through the RS-owned `rs-rules` extension the pi dist carries (`/rules` inside pi lists what it found and the extension's version, the one RS ships); it also refuses an edit of a file that was not read first, as Claude Code does, and refuses a single-child subagent launch the agent makes without a brief (an empty or missing `task`) before the child starts: Claude Code's Task tool requires its prompt, and a child started on an empty task may invent one. Every subagent pi itself runs through pi-subagents (in the foreground or the background) loads the same extension, so a child sees the project's `.claude/CLAUDE.md` and rules as the parent does, except RS's own `doer`, `checker` and `analyst`, which get their part of RS's instructions and the workspace's `.claude/CLAUDE.md` and `CLAUDE.md` in place of the session's other rules and instruction files, and the paper check's `source-checker`, which gets its own text only (path-scoped rules still load as they read files); agents on pi-subagents' external-CLI runners (such as `claude-code`) are other programs and load nothing of pi's, and a launch whose capability ceiling denies extensions is refused. The same extension gives pi Claude Code's shell directory: a `cd` in one shell command carries over to the next as long as it stays inside the folder pi was started in (a command that leaves it is answered with "Shell cwd was reset to …" and the next one starts there again), and relative paths given to pi's file tools resolve against that same directory. In a researcher, companion or lab project it also gives pi a question picker like Claude Code's, with which the agent asks you a few questions in the terminal, each with options to choose from or an answer to type; other projects and every box go without it, and an existing project gets it after pi's download is pulled (Host → Software) and the project is updated. The extension also gives pi a [web search](../architecture/Search.md#pis-own-web-search), unless the project blocks its agent's own web.

pi also carries subagents: the pi dist ships the `pi-subagents` extension package at the `PI_SUBAGENTS_VERSION` pin (the pi row under Host → Software shows it as `subagents`), named in pi's settings. A project whose pi settings predate it gets the entry added once, the first time pi starts after the project's pi download is redeployed (a dev or sandbox-dind project: its next Update or agent Add; a docker project: its next Update or editor toggle; a box: an Update or Add while it runs, or its re-creation); a hand-installed `npm:pi-subagents` entry is replaced by the shipped copy. Removing the entry afterwards sticks on a dev or sandbox-dind project (across an Update too); a box or a docker project that is re-created starts from the shipped settings again, entry included.

The pi download also carries `fd` and `rg` (pins `FD_VERSION` and `RIPGREP_VERSION`), which pi's find and grep tools use, so pi needs no GitHub access for them.

### Browser UI + broker

```
broker passwd                      Set/replace the master password (the same one the browser uses)
webui  start [--rebuild]           Bring the HTTPS browser UI back after webui stop
webui  stop                        Remove it until RS next starts
webui  status | import | cert-tailscale
```

The browser UI and the broker come up with `research start`. The address and port are `WEBUI_BIND` and `WEBUI_PORT` in `.env`. With `WEBUI=off` there, `start` leaves the browser UI out, and removes one that is running; `webui start` still brings it up, until the next `start`. With that setting, a certificate from Tailscale is not renewed.

`cert-tailscale` stages a Tailscale certificate for the browser UI. From then on `research start`, and `cert-tailscale` itself when it is run again, ask Tailscale for a newer certificate and install it; open terminals and tabs stay open. If RS runs for months without a start, run `cert-tailscale` now and then, for example monthly from the machine's own scheduler: it changes nothing when no newer certificate is due.

### Accounts (Services → Accounts)

```
accounts list [--json]             The accounts the security review and the search service sign in with: label, state (with
                                   the provider's words on a limit), runs at once and id; also the files with tokens and
                                   keys from before accounts
accounts set claude                Add the Claude account, or replace its token (from `claude setup-token`)
accounts set pi <provider>         Add or replace a key for a provider that the pi download offers for API keys
accounts login openai-codex        Sign in or sign in again with pi. Open the link and enter the code; Ctrl+C cancels.
                                   The runner must be on. Account id: pi-openai-codex-login
accounts at-once <id> <N>          Change how many searches and reviews together run at once on an account (1 to 32)
accounts resume <id>               Make an account whose limit was reached ready again; its waiting searches and reviews start
accounts test <id> [--model provider/model]
                                   Sign in with an account, by one tiny model call; the runner has to be on. An
                                   account of pi's needs --model
accounts remove <id>               Remove an account and its credential (turn the runner on to remove a Codex sign-in)
accounts delete-earlier            Delete the files with tokens and keys from before accounts, which RS does not read
```

`accounts set` asks for the token or key without showing it, or reads one line when piped; it is never typed on the command line. `search settings --account <id> --model <model> [--effort <level>]` chooses the account searches run on; the review's is chosen under Services → Security review. See [Accounts](../architecture/Accounts.md).

### Runner and search (Services → Runner, Services → Search)

```
runner on | off                    Turn the runner on (builds its images; minutes the first time) or off. Off ends every
                                   search and review and switches search off. `research start` brings a runner that is
                                   on back on the installed version. With the stealth browser switched on and not
                                   there yet, on also downloads it (about 1.3 GB); `research start` does not
search on | off                    Switch search on or off: put it on the MCP gateway's list or take it off, which
                                   disconnects every project and box. On needs the runner on; off leaves it running
search status [--json]             The runner (on or off, container, images, searches) and search (its switch, account and
                                   settings)
```

See [Runner](../architecture/Runner.md).

### Backup of the services

```
services backup                    Write one encrypted backup of Gitea, Aldine, the runner and the MCP servers to
                                   <data>/backups/services.gpg, replacing the earlier one. Asks for a
                                   passphrase (reads one line when piped)
services restore <file> [--only gitea]
                                   Replace the services by what the backup holds, after backing up what is there to
                                   <data>/backups/pre-restore/. --only gitea restores Gitea alone
dev board import <file> [--no-safety-export]
                                   Restore a backup of Gitea alone (gitea-instance.gpg), taken by an earlier RS
dev board discard                  Remove the kept backup of Gitea alone
```

The file to restore has to be in RS's data, cache or datasets folder. The browser restores a backup only on a machine without service data ([Restoring](browser-ui.md#restoring)). Both refuse a backup of the services taken by RS 0.10 or earlier; RS 0.10 reads it. `dev board import` still restores a backup of Gitea alone, such as the one an upgrade of Gitea takes first.

`services backup` does not wait for a security review: a review that is running ends when the runner is stopped for its copy.

What a backup holds: [Backup](browser-ui.md#backup).

### Workflows

```
workflow list                      List available workflows (built-in + BYO)
```

### Host settings (Host → Defaults)

```
settings                           Show the host settings
settings pids-limit <N|default>    The task limit (threads + processes) of every project container
settings release-min-age <DAYS|default>
                                   The hold on new releases (off by default): only releases at least DAYS days old
settings allowlist <LINE ...|default>
                                   The Allowlist: what every project on the allowlist egress reaches. Each line is a host
                                   name, *.domain or a pinned host:port; the list replaces the saved one (the default
                                   values included); default returns to the default values. A change reaches every
                                   allowlist project at once and names any that did not get it
```

While the hold is on, every Refresh (`agent`, `editor`, `reader`, `app refresh`, and Refresh under Host → Software) moves a download only to the newest release published at least that many days ago, never to a pre-release, and names the newer release it held back; the pi, OpenKnowledge and reader downloads also take only dependencies at least that old at every Pull and Refresh, and their Pull stops with an error when the version set for them is younger than the hold. A damaged settings file makes them refuse until **Back to default** (or `settings … default`) replaces it.

### Writing styles (your own, beside RS's)

```
style list                         List every writing style: RS's own, then yours
style set <name> --description TEXT --file PATH
                                   Add one of your own styles, or replace it; its text is read from PATH (- reads stdin)
style remove <name>                Remove one of your own styles (refused while a project or box is set to it)
```

Your styles are kept in `<data>/node/styles/`, one `<name>.json` per style. A change reaches each project, and its boxes, at the project's next start.

### Skills (RS's collection)

```
skill list                         The skills, what each needs, the project types that start with it and the projects that have it on,
                                   with those where it waits for what it needs; then the skills RS installs by a project's type
skill set <project> [<id> ...]     Which skills the project has on: its whole list (no id: none)
skill default <id> [<type> ...]    The project types whose new projects start with the skill on (no type: none)
skill add <name> --group GROUP --description TEXT [--user-only] --file PATH
                                   Add one of your own skills, or replace it; its instructions are read from PATH (- reads stdin)
skill remove <name>                Remove one of your own skills (refused while a project has it on)
```

`skill set` applies to a running project at once, for the sessions started from then on, and to a stopped one at its next start. It says which of the project's skills wait for what they need. The changed defaults are kept in `<data>/node/skill-defaults.json`; a skill without an entry there has RS's own.

Your own skills are kept in `<data>/node/skills/`, one `<name>.json` per skill, and `skill list` marks them `(yours)`. The group is `development`, `research` or `general`. RS writes the skill's front matter from the name, the description and `--user-only` (only you start it, by typing its command), so the file holds the instructions alone. A new skill is on in no project and for no project type. A changed one reaches a project that has it on at the project's next start, or at its next change of skills.

What the skills are: [The skill collection](../architecture/Projects.md#the-skill-collection).

### `mcp` — the MCP servers of Services → MCP (the one list, behind the shared gateway)

```
mcp list [--json]                  The servers (secrets by name only)
mcp add <name> --url URL | --image REF | --package npm:NAME@VERSION|pypi:NAME==VERSION --command CMD
mcp edit | remove <name>
mcp test [<name>]                  Ask one server, or every server, to introduce itself
mcp start | stop | restart | update | logs <name>   A server RS runs
mcp wire <proj> [--box NAME] --set a,b   The servers a project's agent or one of its boxes has
mcp wiring [<proj>] [--json]       Who is wired to which server, and who can be given servers
mcp draft < CONFIG                 Print the `mcp add` command for each server in a pasted configuration; adds nothing
mcp gateway start                  Build the gateway's image when it is missing, then start the gateway
mcp reset                          Replace a DAMAGED server list by an empty one
mcp wiring-reset                   Discard the wiring of each project whose wiring is DAMAGED; the others keep theirs
```

Each command does what the same control on the MCP tab does, through the same code. `mcp draft` reads the configuration a server's README gives (a one-liner such as `npx -y <package>`, or an `mcpServers` block) from stdin and prints the `mcp add` command for each server in it, with its notes. A secret header or setting is never printed: the command takes it with `--header-stdin` or `--secret-stdin`, and the output lists the lines to type, in the order `mcp add` reads them. A field the paste left open (a version the registry did not give, an image's port) is shown as `<version>`, `<port>` and so on, to fill in before running the command.

A server reaches an agent or a box only when it is wired to it; a project created on the command line gets none by itself. The older host list of MCP servers (its `mcp add`, `mcp enable` and `mcp disable`, `project mcp allow`, `project create --mcp`) is gone; `mcp add` now adds to the list above. The update procedure is in [Capabilities](capabilities.md#updating-from-the-older-mcp-list).

### In-project CLI

The project's agent uses it; you rarely call it directly.

- **`rs-sandbox`** — (DIND projects) box lifecycle: `create [name] --preset <type> [--agent claude|pi|none] [--editor] [--repo URL --ref SHA --setup CMD]`, `list [--json]`, `stop`, `start`, `restart`, `discard [--keep-workspace]`. `<type>` is any box type in the catalog: the eight built-in ones (see [Capabilities](capabilities.md#boxes)) or one the operator registered; default `empty`.
