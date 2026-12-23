---
title: MCP servers
parent: Architecture
nav_order: 4
---
# MCP servers

An MCP server gives an agent extra tools (a reference library, a database, a search service). RS keeps one list of them, Services → MCP. It sits behind a shared gateway and is managed and wired in the browser. An agent, a box or a research project's analysis workers reach a server only when it is ticked for them. A new project's agent gets the servers ticked in the New Project window, which opens with the ones marked **Add to new projects** already ticked.

## The list (Services → MCP)

A server on this list is one of two kinds, each with optional secret request headers such as an API key:

- **An address** (`http://` or `https://`) of a server that already runs somewhere.
- **A server RS runs** from a container image, or from an npm or PyPI package at an exact version: RS starts it in a container of its own on the host, beside the gateway, and gives it its settings. Its address is made from its name, so nothing on the consumer side changes.

The page adds, edits, tests and removes servers. `research mcp list | add | edit | remove | test | reset` does the same from the host, and `research mcp start | stop | restart | logs | update` acts on a server RS runs; each command calls the same function as the page's control, so the two cannot drift apart.

On the page, each server on the list, of either kind, has two controls for projects as a whole:

- **Add to all** switches the server on in every project's own row of the [Wiring](#wiring) table: its agent or, in a research project, its analysis workers. Boxes are never included. It works as if each badge had been clicked: the saves go one after another, a refused one shows its reason in its row and the rest go on. Rows that have the server, and rows that cannot be wired yet, are skipped. The button is greyed out when no row is left to switch on.
- **Add to new projects** is a tick, off by default and saved at once. While it is on, the New Project window opens with the server ticked, and the user can untick it there. Existing projects are not touched. It does nothing for a research (legacy) project, whose window has no server list, nor for a project created on the command line, which gets no server until it is wired. The tick is kept with the server, so it goes when the server leaves the list: turning search off removes the search servers and their tick, while Restart keeps both.

## Servers RS runs

The operator gives an image reference, the port and path it serves MCP on (streamable HTTP), and optionally its arguments, a data folder kept across restarts, its settings (environment values, each secret or not), per-request secret headers, and named destinations (`host:port`) it may reach, on any host and port. A destination is reached over TCP; one written `host:port/udp` (a WireGuard VPN's endpoint, for instance) is reached over UDP only.

```mermaid
flowchart LR
    subgraph N["rs-mcpsrv-NAME network (internal: no route out of its own)"]
        S[rs-mcpsrv-NAME<br/>the server's container]
    end
    G[MCP gateway rs-mcpgw] -->|calls by name| S
    S -->|default route RS injects| R[rs-router<br/>locked rules + named destinations]
    R -->|80, 443, DNS to the resolvers| I[Internet]
    R -->|only the named host:port| D[A named destination: any host:port]
    F[Settings file on the host, 0600] -.->|docker run --env-file| S
    P[Projects, boxes, workers] -->|token| G
```

- The image is pinned by content digest at Add; the container never runs the floating tag. Update fetches the reference again, shows the old and the new digest, and re-creates the server on the new one. An image that exists only on this host is pinned by its image id.
- The settings reach only the server's container, through a settings file on the host that only the operator can read. A secret setting is never shown again; the page shows its name. Edit replaces or removes a secret explicitly; a secret not mentioned keeps its value.
- The server's own network is shared only with the gateway and the router. It is created without a route out; RS gives the server its route through the router each time it starts it. Docker never restarts a server by itself, so one that crashed, or that was running when the host restarted, shows as stopped with the reason until Start, Restart or the next RS start.
- Its outbound traffic follows the rules of a locked project: ports 80 and 443 on the internet and DNS to the configured resolvers, nothing on the local network or this machine, plus each named destination, whatever its host and port. A destination's name is resolved once, when it is added or edited.
- The container runs with every capability dropped and no privilege escalation, publishes no port and mounts no host folder; its only storage is a docker volume RS makes for its data folder.
- On the page, Add server first asks which kind: an address, or a server RS runs. Add, Edit, Start, Restart and Update run in the background and show their log until they end; Stop, Logs and Remove answer at once. In Edit a secret setting's field starts empty: left empty, the setting keeps its value; its remove box takes it off.
- Each row shows running, stopped or failed (with the reason), and Logs shows the server's last lines of output. A server may print its own secrets there; Logs is shown only to the signed-in operator.
- Remove deletes the container, the router's rules, the network, the data volume and the settings file, each by its name.
- What RS made for a server whose name is no longer on the list (after a damaged list was replaced, for instance) shows as a leftover row; Remove on that row clears it, and Add of the same name refuses until then.

## Servers RS runs from a package

Instead of an image, the operator can give a package: the registry (npm or PyPI), the package name, one exact version (npm `1.2.3`, PyPI `1.2.3`; never a range, a tag such as `latest` or a wildcard), the command the package installs, and optionally its arguments. Settings, secret headers, destinations and the data folder are as for an image server; there is no port or path, because RS serves the package itself. On the page, Add server → a server RS runs → comes from a package; in Edit the registry and the package are shown but cannot be changed, and a new version is installed again. From the host: `research mcp add NAME --package npm:NAME@VERSION | pypi:NAME==VERSION --command CMD [--arg A]...`.

```mermaid
flowchart LR
    subgraph N["rs-mcpsrv-NAME network (internal)"]
        I[rs-mcpsrv-NAME_install<br/>one-shot, no settings] -->|installs into| V[(package volume<br/>rs-mcpsrv-NAME-pkg-N)]
        S[rs-mcpsrv-NAME<br/>bridge + one server process per session]
        V -.->|read-only| S
    end
    I -->|443 via the router| REG[npm or PyPI]
    G[MCP gateway] -->|streamable HTTP| S
    F[Settings file on the host, 0600] -.->|docker run --env-file| S
```

- **The install runs once, in its own container, without the settings.** At Add, at an Edit of the version and at Update, RS starts a one-shot container of its own image `rs-mcp-runner` on the server's network (registries are reached on port 443 through the router), installs that exact version into a fresh package volume of the server's own, and removes the container. That container is given no setting and no secret header: a package's install scripts run there and never see the server's configuration. The install's output is shown in the operation's log.
- **A start installs and fetches nothing.** The server's container runs the command already in the package volume, mounted read-only, through RS's bridge (`supergateway`, baked into the image at a pinned version). A start after the network is cut still works.
- **One server process per session.** The bridge serves streamable HTTP on RS's own port and path (`http://rs-mcpsrv-<name>:8000/mcp`). A client's first call starts a server process for its session; the session's later calls go to that process; the client ending the session, ten idle minutes, or the process exiting ends it. Each process gets the container's environment, which holds the server's settings. Claude Code never ends its sessions itself, so the idle limit is what frees them; a call after it simply starts a new session.
- **Update installs the same version again; Edit of the version installs the new one.** Both install into a fresh volume first and move the server to it only when the install succeeded, then remove the old volume. A failed install (a version that does not exist, a registry that cannot be reached) leaves the server running as it was.
- **The runner image is recorded.** A package server records what the `rs-mcp-runner` image held when the package was installed (a digest of its layers and configuration; not the image's Id, which Docker renews at every build even when nothing changed). That image is built at `research start` (cached) and by Rebuild all, and by the first package Add when it is missing. When its content has changed, Start and Restart refuse and say that Update installs the package again on the current one.
- Remove deletes every package volume of the server too, and a package volume left over from an earlier server of that name shows as a leftover row.

## Pasting a server's configuration

A server's README usually says how to configure it in one of a few shapes: a one-liner (`npx -y <package>`, `uvx <package>`, `docker run … <image>`, `claude mcp add …`, `pip install <package>`), or an mcp.json block (`mcpServers` for Claude Desktop and Claude Code, `servers` for VS Code, `context_servers` for Zed, `mcp` for opencode, or one bare entry). The operator can paste that text, and RS returns a filled-in draft of the Add form for each server in it, to review and save as usual.

- **What is read.** The text is read as JSON (comments and trailing commas allowed, as VS Code writes them) or as command lines. An npm or PyPI runner becomes a package server, a `docker run` line an image server, an address an address server; a block with several servers gives one draft each, named after its key.
- **Nothing is run and nothing is saved.** The text is only parsed: no command in it is run and no address in it is fetched. A draft is saved only when the operator saves it through Add, which checks it like any other.
- **Versions are looked up and pinned.** When the paste names no version (or `latest`), RS asks the registry for the current one and fills it in, with the npm command from that version's own record (the program named like the package, or its only one). A version the paste gives is kept as written; Add refuses it unless it is one exact version. A lookup that fails or runs out of time leaves the field empty with a note.
- **Settings are secret by default.** Every setting the paste names starts as secret; a value that is a placeholder (`${input:…}`, `<your-token>`, `YOUR_API_KEY`, `$VAR`, …) is left empty to fill in.
- **A docker line needs an HTTP image.** RS runs an image only when it serves MCP over HTTP; one that speaks only stdio does not run that way. Its port and path are left to fill in, and a host folder it mounts is left out.
- **What could not be mapped is a note** on the draft: an unknown option, a path on the operator's machine (a server RS runs sees only its own data folder), a program installed on the operator's machine, a failed lookup.
- **From the host.** `research mcp draft` reads the text from stdin and prints, for each draft, the `research mcp add` command that saves it, with its notes. Secret values are never printed: the command takes each secret header and setting from stdin (`--header-stdin`, `--secret-stdin`), and the output lists what to type, in the order `add` reads it. A field the draft left empty stays empty in the command, shown as `<version>`, `<port>` and so on.
- **On the page.** Add server opens with a **Paste a config** box. **Fill** opens the form filled from a single draft, with its notes above the fields, or lists several drafts, each with its own Fill. The drafts stay listed, in the open page only and never saved, until the box is cleared or another paste replaces them; a saved draft leaves the list, so a block's servers are added one by one.

Two credentials for the same kind of server (a lab's account and a personal one) are two servers with their own names.

When the shared [Aldine](Aldine.md) LaTeX editor is turned on, RS keeps a server named `aldine` on this list; it is wired like any other server. Turn off removes it again and disconnects every project and box from it; Restart keeps every connection.

Test asks the server to introduce itself and reports one of four results.

| Result | Meaning |
|---|---|
| Answers as an MCP server | Usable |
| Refuses the credentials | Reachable; the secret header is missing or wrong |
| Does not speak MCP | Something answers at the address, but not an MCP server |
| Not reachable | No answer, with the reason |

## Wiring

Wiring gives one consumer a set of servers. A consumer is a project's own agent, one of its boxes, or a research project's analysis workers. On the page, a table has one row per project, with a row under it for each of its boxes, and every server on the list as a badge in each row. A highlighted badge is on. Clicking one switches that server for that row and saves at once; it is dimmed until the save is confirmed, and goes back, with the reason in the row, when it is refused. Saves are sent one after another, so several clicks in a row are all kept. A research project's own row is for its analysis workers. From the host: `research mcp wire <project> [--box NAME | --workers] --set a,b`, and `research mcp wiring`, which shows the same rows as the table: what each consumer has, and every project, box and research project's workers that can be given servers.

The New Project window is a second place to choose, for a new project's own agent. Its **Extensions & MCPs** box lists every server on this list, each with its description. Ticked when the window opens are the servers marked **Add to new projects** on the list and, where the project blocks its agent's own web, the search servers ([Search service](Search.md#blocking-the-agents-own-web)): dev, researcher, companion and lab projects do that by default while search is on. Any of them can be unticked. A server needs an agent, so with none on nothing can be ticked. The research (legacy) window has no such list, since that project's own agent is not wired. RS checks the choice before it makes anything: the create is refused when a ticked server has left the list or the gateway was never started. The agent has the servers from its first session. If connecting them fails after the project was made, the project stays and the result names the servers to click on this page. On the host, `research mcp wire` connects them after the create.

A project's ⚙ window has a further place, its **MCP** section: the project's own rows of the table, for its agent (in a research project, its analysis workers) and each of its boxes, with the same badges, clicks and lines, whether the project is stopped, running or opened. When nothing can be wired there yet, it shows one line instead: no server on the list, the gateway never started, the Management sign-in ended, or the wiring table cannot be read (the page offers the remedy for that one).

The box window is a third place, when a box is added. It lists the servers the project's own agent has, or in a research project its analysis workers, with their descriptions and none ticked. Only those can be given there. RS checks the choice before it makes anything: the add is refused for a server that is not offered, a name the box type already uses for a server of its own, a box without an agent, a project made before boxes could be wired, or a gateway that was never started. Once the box has started, RS wires it as a click on the page does. If that fails, or the gateway is stopped, the box stays and the add ends with a line saying what is missing. Later changes are made on the page, where a box can be given any server on the list.

The agent sees a change in its next session, in Claude Code and pi alike. A worker spawned after the change can be given the new servers; a running worker keeps what it has until it is spawned again. A research project's wrangler has its workers' servers: when they change (a click, or a server removed from the list), a running wrangler starts again with them, unless it is in the middle of a call; it then gets them at its next start, and after a click the row says so. A parked wrangler stays parked. Nothing else restarts. When the change is saved but the agent's rules on the search service and Aldine or its helper roles could not be brought in line with it, the row says that after the click too, with what to do. Switching a server off takes effect at once at the gateway; when the gateway did not take the change, the row says so.

| Consumer | Wirable |
|---|---|
| A plain or Docker-in-Docker project's agent | Yes |
| A dev project's agent | Yes |
| A box, dev boxes included | Yes; a project made before wiring needs one Update first |
| A research project's analysis workers | Yes; each worker gets only the servers the supervisor names when it spawns it, and the project's wrangler gets them all; a project made before this needs Rebuild all, then an Update |
| A research project's own agent | No; it plans and delegates to its workers |

```mermaid
flowchart TD
    P[Services → MCP tab] --> B[Broker on the host]
    N[Box window, when a box is added] --> B
    C[research mcp ...] --> L
    B --> L[Server list and wiring table on the host]
    L --> G[MCP gateway container]
    B --> T[Tool staged in the project]
    T --> A[Agent's own server list]
    T --> X[Box agent's own server list]
    B --> W[Workers' servers staged in a research project]
    W --> V[Supervisor spawns a worker with the servers it names]
    A -->|token| G
    X -->|token, via the inner guard| G
    V -->|token from the worker's environment, via the inner guard| G
    G -->|server's secret headers| S[MCP servers: internet, this machine, LAN]
```

The gateway forwards a call only when three things hold: the token is known, the call arrives from that token's own project network, and the server is on that consumer's list. It replaces the token with the server's own secret headers. A caller's `X-RS-Caller` header never reaches a server; for RS's own [search service](Search.md), and for no other server, the gateway sets that header itself to the caller's project and consumer, so the service can keep each project's searches to that project.

A row of the table shows a line of text only when something needs attention:

| Line | Meaning |
|---|---|
| Applied when the project or box next starts | It is stopped or still starting |
| Still being applied | The container has not finished the change |
| No agent is deployed there yet | Nothing in the container can use the servers |
| Not applied yet, or could not be applied | The container has not made the change |
| NOT added | That agent already has a server of that name; it is left as it is |
| Could not be changed | That agent's server list could not be changed |
| Reaches the project's workers when it next starts | A research project was stopped when its workers' servers were changed |
| The wrangler service gets the change at its next start | Its wrangler was in the middle of a call, or could not be started again |
| Update it first | The project was made before its boxes, or its workers, could be wired; their badges are greyed out until then |
| The choice is saved, but the MCP gateway did not take it | The gateway still uses the earlier wiring; the line says what to do |
| Couldn't save | The last save was refused, with the reason; or a server was switched off and saved, but the gateway did not take it and may go on serving it |

## What starts and stops the gateway and the servers RS runs

| Event | Effect |
|---|---|
| `research start` | Builds the gateway image (cached), starts the gateway, attaches it to every project; a failure warns and does not stop the start |
| `research start` (servers RS runs) | Starts every server RS runs that the operator did not stop, gives it its route out again and attaches the gateway to its network; a failure warns and does not stop the start |
| `research stop` | Stops the gateway and every server RS runs (they come back at the next start) |
| Stop on a server's row | Stops it; `research start` leaves it stopped until its Start |
| Start, Restart on a server's row | Starts it (Restart re-creates it on its saved settings) |
| Edit, Update on a server's row | Re-creates a running server on the change; a stopped one runs it at its next Start (a package server's Update, or an Edit of its version, installs the package into a fresh volume first) |
| Start on the page, or `research mcp gateway start` | Starts it; builds the image first if missing; attaches it to every project |
| `research start` (package servers' image) | Builds `rs-mcp-runner` (cached); a failure warns and does not stop the start |
| Software → Rebuild all | Rebuilds the gateway image and moves a running gateway onto it, and rebuilds `rs-mcp-runner`; servers RS runs are not touched (their images are pinned; a package server moves to a changed runner at its Update) |
| A change to the list or the wiring | A running gateway re-reads both; a stopped one stays stopped and reads them when it starts. When a running gateway does not take the change, the change stays saved: an addition or an edit succeeds with a warning, and a removal ends with an error, since the gateway may go on serving what was removed. Both say what to do so that RS tells the gateway again |
| A project starts, or a box starts | Its agents get their wired servers again |

## Design decisions

- **One list of MCP servers.** Every server any agent, box or worker can reach is on Services → MCP and reaches it only when ticked for it. Nothing is granted to a project unseen: a server marked **Add to new projects** shows as a tick in the New Project window, which the user can take off. The only proxy inside a project is a research (legacy) project's, and it routes its workers to its own worker services, never to a server of this list.
- **One shared gateway, not one proxy per project.** Server addresses and secrets live in one place outside every project, so wiring is a table entry and needs no restart.
- **Secrets never enter a project and are never shown again.** They are stored on the host in a file only the operator can read. The page shows header names only.
- **A consumer holds a token, never a server's secret.** The token is useless outside its own project's network.
- **A new box is offered what the project's agent has, none ticked.** The box window follows a choice the operator already made for the project, and a box gets a server only when the operator ticks it for that box. The gateway enforces it: a server left unticked is refused, not just unlisted.
- **A new project is offered every server on the list, ticked only where the operator asked for it.** There is no earlier choice to follow, as a box has its project's, so a server starts ticked only when it is marked **Add to new projects**. The one exception is the search servers, ticked with the block on the agent's own web, since the agent would have no web without them. The user can untick any of them.
- **What is done for all projects leaves boxes out.** A box gets a server only when the operator ticks it for that box, so neither Add to all nor Add to new projects reaches one.
- **One fixed gateway address per project.** It is the last address of the project's network, so nothing is re-configured when the gateway is re-created. This needs Docker 29.0, which is RS's minimum.
- **RS adds to the agent's own server list and marks its entries.** It never rewrites that list and never touches an entry it did not add. A name already in use is an error, not a replacement.
- **Each project applies its own wiring.** RS stages a small tool into the project; the tool records what it did for the page.
- **A worker gets only the servers its supervisor names.** Switching servers on for analysis workers makes them available to the supervisor, not to every worker; the supervisor grants each worker the servers its task needs.
- **A worker's token is never written to a file.** It reaches the worker, and the wrangler, through its environment, and their server lists refer to it by name. The webui reads every project folder, so a token there would be readable outside the project.
- **A removed server is refused at once.** Agents' leftover entries are tidied at the next start or wiring change; a box drops it at its own next start.
- **A server sees its own address as the Host.** The gateway follows no redirect and passes no packets between project networks.
- **A damaged list or wiring table is an error with one explicit remedy.** A file written by a newer RS is never offered for discarding.
- **The gateway never blocks the fleet.** If it cannot be built or started, `research start` continues with a warning.
- **A server RS runs lives on the host beside the gateway, never inside a project.** Its secrets stay out of every project.
- **One network per server, shared only with the gateway and the router.** A compromised server reaches neither a project nor another server.
- **Fail-closed by construction.** The server's network has no route out of its own; the only way out is the route RS injects through the router, under a locked project's rules plus the destinations the operator named.
- **Settings are values handed over in a private file, never on a command line.** Values only for now; a server that needs a secret file cannot be run yet.
- **Images are pinned by digest.** Update is explicit and shows what changed.
- **One credential per server.** Everyone wired to a server acts with its one credential.
- **Anything of a server's name that RS did not make is an error.** RS never adopts, renames or deletes it.
- **Removal is by name.** RS deletes what it made for that server, one named thing at a time.
- **A package is pinned to one exact version.** A range or a tag is refused, not resolved: what Add installed is what every Update installs again.
- **A package's install never sees a secret.** It runs in its own container with no settings; only the server's container gets them.
- **Nothing is fetched when a server starts.** The package is installed once into a volume; a start runs what is there.
- **The bridge is a pinned upstream one.** It gives each session its own server process and ends it with the session; RS owns only the small launcher in front of it.
- **A pasted configuration is read, never run.** It only fills the Add form; the one outside call is the registry lookup of a version, by package name.
