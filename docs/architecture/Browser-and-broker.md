---
title: Browser and broker
parent: Architecture
nav_order: 6
---
# Browser and broker

The researcher runs RS from a browser. The **web interface** (webui) is a container that serves the pages and relays each project's terminals, editors and apps. The **broker** carries out every lifecycle step the browser asks for, and it accepts only verbs from a fixed list. It runs in **RS's own container**, which holds all of RS's control code and creates every other container. The webui has no Docker access of its own, so every change on the host goes through the broker.

## Parts

```mermaid
flowchart TD
  browser["Browser"] -->|"HTTPS: pages, terminals, tabs"| webui["Web interface (container)"]
  front["research.py, on the machine"] -->|"starts and stops it, passes commands in"| commands
  subgraph control["RS's own container"]
    commands["research commands"]
    broker["Broker"]
  end
  webui -->|"verbs over a local socket"| broker
  control -->|"makes them, over Docker's socket"| shared["Router, web interface, shared services"]
  control -->|"makes them, over Docker's socket"| projects["Project containers"]
  webui -->|"SSH and HTTP on each project network"| projects
  webui -->|"Gitea pages"| gitea["Shared Gitea"]
```

The **webui** runs as the container `rs-webui`, connected to every project's network so it can reach each project container by name. It has no Docker socket. It reads the projects folder read-only for status figures, and sees one broker folder holding the broker's socket and the progress logs meant for display.

**RS's own container** is `rs-broker`. Its image holds RS's code and what RS's images are built from. It is built from the checkout and described by `compose.yaml` at the root of the repository, or it is a published image in [a compose file of the user's](../user-guide/install-without-checkout.md). It has the machine's Docker socket, the machine's network, the data folder mounted under its own path, and every setting (from `.env`, or from that compose file) as its environment. It starts as root, drops to the operator's user and group ids for good, and only then runs RS's code. It refuses a data folder that belongs to another user.

**`research.py`** on the machine, in a checkout, is a small front. It starts and stops `rs-broker`, builds images, and asks Tailscale for a certificate, since these need the machine itself. Every other command it passes on to run in the container.

The **broker** runs in `rs-broker` as the operator's user. It listens on a unix socket only that user can open, has no network listener, and accepts connections only from processes of the same user, which is why the webui container runs under the operator's uid. Each request names one verb from a closed list, and every argument is checked before it reaches a Docker command; no verb accepts a raw Docker argument, a host path or an environment variable.

## What starts what

| Event | RS's own container | The web interface | Router, projects |
|---|---|---|---|
| `research start` | Made when missing; restarted only when its image or a setting changed, and never while an operation runs | Created, or re-created when its image or settings changed | The router and the shared services come up; the router is re-created only when it changed |
| `research start --rebuild` | Its image is built from the checkout, and it restarts when that changed | Its image is built again | Every other image is built again; projects follow at their Update |
| The machine boots | Docker starts it, and it starts RS by itself | Comes up with it | The router comes back; projects stay stopped until their Start |
| `rs-broker` stops or restarts | | Stops with it, and is back once it is up again, about 10 seconds for a restart. Open terminals and editor tabs are cut meanwhile | Keep running |
| `research stop` | Stopped last | Stopped | The router and the shared services stop; projects keep running |
| `research webui stop` | Keeps running | Removed until RS next starts | Keep running |

A start that fails, on a busy web interface port for example, leaves the container running and marked unhealthy. `research start` prints the error and ends with a failure, and when that start made or restarted the container, the error is also the last line of `docker logs rs-broker`.

## Reaching the web interface

The webui is published on one host address and port, by default `127.0.0.1:7777` (`WEBUI_BIND`, `WEBUI_PORT` in `.env`). To use it from another machine, the operator binds one specific host address, such as a LAN or tailnet address. RS refuses a bind on every address (`0.0.0.0`), because every project could then reach the webui at its network gateway.

All traffic is HTTPS. By default the webui generates a self-signed certificate covering `localhost` and the bind address, and regenerates it when the bind changes or when it has less than 30 days left, which a running webui checks once a day. A certificate issued by Tailscale can replace it; only a newer one from Tailscale replaces that. A running webui loads a new certificate in place: new connections get it, and open terminals and tabs stay open.

The webui also publishes two port ranges on the same address. The **origin range** (default 10100–10199) gives each web surface inside a project its own port; the **pass-through range** (default 10200–10299) carries raw TCP. Behind a firewall, both ranges must be open. Before 0.11 the origin range ended at 10164, so a firewall opened for it needs the rest.

A change in `.env`, to the address, a port or a folder for example, takes effect at the next `research start`, which re-creates the webui with the new values. When the webui cannot use one of them, everything else starts and the command ends with an error that names it.

## The installable app and the offline library

RS can be installed as an app (Chrome on Android: **Install app**), because the page links a web app manifest and registers a service worker. Both are static product files served at the root without a sign-in, as the browser fetches the manifest without cookies and an installed app must start with no network:

| Address | What it is |
|---|---|
| `/manifest.webmanifest` | Name "Research Sandbox", short name "RS", start and scope `/`, standalone display, the logo's dark tile as theme and background colour, two icons |
| `/icons/rs-192.png`, `/icons/rs-512.png` | The RS logo as PNG icons; no other name is served |
| `/sw.js` | The service worker, served from the root so that its scope is the whole site, always revalidated (`Cache-Control: no-cache`) so a new RS replaces it |
| `/offline.html`, `/offline.js`, `/offline.css` | The offline library's page, with a policy that lets it load only its own files and talk only to the web interface |

The page registers the worker when it starts; a browser that refuses it (RS's self-signed certificate, for instance) goes on without, silently. The worker answers only same-origin GET requests of three kinds: the library page's files, the manifest and the icons, from the network first and from its shell cache when the network fails; a library entry (`/offline-library/<project>`), from the library cache only; and a navigation to `/` that fails on the network, which gets the library page, so an installed app started with no network opens there. It never answers anything else: not the web interface's page or its `/static/` files, not `/broker/`, `/ws/`, `/session/`, `/projects/` or `/services/`, no other method and no other origin. Those requests go to the network exactly as with no worker, so nothing live is cached or served stale. Its two caches: a shell cache whose name carries the worker's version (an activating worker deletes the older shell caches) and the library, `rs-offline-library`, which the worker never deletes.

The library holds one entry per project, keyed `/offline-library/<project>`. When the worker controls the page, ⚙ → General → Save for offline puts the copy it downloads there as well; the library page's Refresh asks for a new copy the same way (for a lab project, the reader first, `POST /broker/research/reader`, whose refusal for a running project means the record is read live and the copy is asked for next) and replaces the entry. The project's name, the time of the save, the copy's kind (`lab` or `pages`) and its size ride on the cached answer as headers. The first copy kept asks the browser to keep the site's storage (`navigator.storage.persist()`, best effort).

The worker serves a library entry with `Content-Security-Policy: sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; form-action 'none'; base-uri 'none'` and `X-Content-Type-Options: nosniff`. Without `allow-same-origin`, the copy runs in an opaque origin: its scripts (a lab copy is the Research page and runs scripts) and the text an agent wrote cannot read the web interface's cookies or storage, and cannot send it a signed-in request. The Research page already falls back when its storage throws, so a lab copy draws there as in the downloaded file and only forgets its view settings.

## Pages

The left rail lists the projects, with New Project, Services, Host and Settings at its bottom. The service entries ticked in Settings → Sidebar sit between New Project and Services.

| Page | Opens as | What it does |
|---|---|---|
| Projects rail | Always shown | Lists projects and opens their tabs; host CPU and memory, which open Host when clicked |
| New Project | Floating window | Workflow cards to create a project; connect to an existing one |
| Gitea, Aldine, Search, Research, Security review | One view each; Search with tabs Quick Search, Activity, Agent KB, Settings. Each only when ticked in Settings → Sidebar | What that service's tab on Services shows; Services keeps every tab |
| Services | Tabs: Gitea, Repos, Fetch, Security review, MCP, Aldine, Accounts, Runner, Search, Research | The [Dev lane](Dev-lane.md): Gitea with its Enable, upgrade and admin password controls, repositories with the image builds of each, fetch commands, every commit with its [review](Dev-lane.md#reviews), and the choice of the account and model reviews run on; the [MCP servers](MCP-servers.md) behind the shared gateway and their wiring; the shared [Aldine](Aldine.md) editor; the [accounts](Accounts.md) the security review and the search service sign in with; the [runner](Runner.md) both run on, turned on, off and restarted there; the shared [search service](Search.md), with its switch and the choice of the account and model its searches run on; the [Research view](Lab-workflow.md) of any lab project. While Gitea is not running, Repos and Fetch are hidden and Security review says Gitea is off (its past reviews still show). The **Backup** button after the tabs opens the dialog of the [backup of the services](#backup-of-the-services) |
| Host | Tabs: Projects, Usage, Software, Writing styles, Skills, Ports, Defaults | Project table; the tokens and dollars of each project's agents; agent, editor, reader and node downloads, the OpenKnowledge download, image builds and version pins; the library of writing styles; the skill collection, with the projects that have each skill and the project types that start with it, and the user's own skills; pass-through ports; the default models of a new researcher or lab project's referee, analyst, surveyor, planning session and work session and of a new lab project's editor, the task limit of each project container, and the hold on new releases |
| Settings | Floating window | Interface settings kept in the browser, in the sections Appearance, Terminal, Sidebar and General, and Offline library in a browser that can keep one; Reset layout… |

Services and Host each reopen on the tab last used. The Host → Projects table is the host's inventory: each project's workflow, state, SSH address and (on request) size. It acts only where nothing else can: Attach puts a running project back in the sidebar, and a stopped project removed from the sidebar in this browser back in its Stopped fold (forgetting the removal, starting nothing); a project with no sidebar row (its container gone, or stuck in another state than running or stopped) has Destroy. Each project's gear in the sidebar opens its ⚙ window: a floating window in the middle of the screen that lists the sections General, Agents, Agent Settings, Skills, Workflow (researcher and lab projects only), Sharing & MCP and Ports down the left and shows one at a time. Under the list, the project's extensions are badges that show on or off: the Editor, the Reader, and a status bar for the project's container and for each box that runs an agent. A click switches one, whichever section shows; only the editor of a project without inner Docker asks first, because it gives the project a new container. The sections are the same whether the project is stopped, running or opened: a part that needs the project started or opened first says so in its place. It keeps one size, its corner drags, and it closes when a change made from a section's dialog finishes; it stays open when a badge's switch or an Update of the agents finishes. Agents, Agent Settings and Workflow each save through one Apply that counts the section's changes. Agents sends them as one update. The server takes the writing style and the test policy together, the two blocks on what the agents may do together, and each of Claude Code's two blocks alone, so Agent Settings sends up to four updates, one after the other in one progress box; it stops at the first that fails and says what was saved. Its General section holds which tabs show, the project's alerts, Egress (the current mode, the Open, Locked and Allowlist badges, which the New Project window's Security box also shows, and Change), Update, Destroy, and Remove from sidebar. Update works on a running and on a stopped project, and leaves it running; see [After updating RS](../user-guide/after-updating.md) for what it brings. A removal of a project this sandbox runs, running or stopped, is remembered in the browser's vault (beside the sidebar's order), so the project stays out of the sidebar at every later page load until Attach under Host → Projects brings it back or it is destroyed in that browser; a bookmark entered by hand is simply deleted. A lab, researcher or companion project's General section, running or stopped, also holds Save for offline: the webui builds one self-contained HTML file (`GET /broker/offline/<project>`, a Management-session read) with a content security policy that lets the file load nothing. For a lab project it is the project's Research page, from the Research viewer's files and the project's record and figures read as the Research tab reads them (its tracking service, or its stopped record's reader); see [Lab workflow](Lab-workflow.md#offline-copies). For a researcher or a companion it is the project's pages rendered from their markdown, read from the project's folder on the webui's read-only projects mount, with no script at all; see [Researcher: memory and pages](Researcher-workflow.md#offline-copies).

[The skill collection](Projects.md#the-skill-collection) shows in three places: the ⚙ window's Skills section and the New Project window's Skills box as cards, and Host → Skills as a list. All three read `GET /broker/skills`. A switch in the ⚙ window and a project's badge on Host → Skills save through one queue per project, one save at a time, each carrying the project's whole list, so two quick clicks never undo each other; a refused save puts the switch back and shows why. A project type's badge on Host → Skills sets which new projects start with the skill.

[The user's own skills](Projects.md#the-users-own-skills) are changed on Host → Skills by two routes, which only a signed-in browser can use. `POST /broker/skills/save` adds a skill or replaces it whole, from its name, group, description, instructions and whether only the user starts it. `POST /broker/skills/remove` takes the name. Both answer with the whole collection, from which the page draws itself again, or with a refusal that the open dialog shows. When a stored skill of the user's is damaged, the read still lists RS's skills, says what is wrong, and names the skill if it can be removed, so the page can offer that.

A skill that [waits for an MCP server](Projects.md#the-skill-collection) is amber on a project's card and in its badge on Host → Skills, and the count there says in its tooltip how many projects wait. The read names the skills that wait, and so does the answer to a save, so a click needs no second read. A change of the project's MCP servers saved in the same page has the open views read that project's skills again. In the New Project window a skill waits while the server it needs is not among the ones ticked there.

The sidebar lists every project, except the ones removed from it in this browser. Running ones sit in the order and groups the operator dragged them into; each row ends with a Stop button and a ⚙ button. Stopped ones sit in a "Stopped (n)" fold below the list, each with its workflow badge (dimmed with the row), Start and ⚙. Stop and Start ask inside the row first, then run the action on the broker's lifecycle lane, as Update from the ⚙ window does. The row moving is the feedback: a stopped project moves into the fold, a started one returns to its old place with its tabs. A corner notice appears only when a sidebar action fails, is interrupted, finishes with warnings (a network that had to be made again, for one; clicking the notice replays the action's progress, warnings included), or the sign-in expires.

## Project tabs

An open project shows its tabs in the top strip. Each web surface inside a project is served on its own port from the origin range, so each editor or app keeps its own browser storage.

| Tab | Served by | Reached through |
|---|---|---|
| Shell (CLI) | byobu in the project container | SSH to the project container |
| `<box> (CLI)` | A shell in the [box](Boxes.md) | SSH to the project, then into the box |
| Editor, box editor | code-server | HTTP relay on an origin port |
| Reader (opt-in) | Viewer of the workspace, which also saves files the user uploads, and renames, deletes and downloads (a folder as a zip) what its tree shows | HTTP relay on an origin port |
| Research (lab projects) | The project's [tracking service](Lab-workflow.md) | HTTP relay on an origin port |
| App tabs | A web app inside the project, registered or detected | HTTP relay on an origin port |
| Pass-through tabs | An app that needs raw TCP | Forwarded unchanged; no webui sign-in |
| `<name> (GIT)` | That agent's fork in the shared Gitea | HTTP relay on the Gitea origin |
| Aldine | The shared [Aldine](Aldine.md) LaTeX editor, when a consumer of the project is wired to it | HTTP relay on the Aldine origin |

A pass-through port is forwarded below the webui sign-in, so the app's own login is the only check on it. The browser sends every cookie of the RS host to every port, so a program behind a pass-through port can receive the operator's sign-in cookies.

The list of a project's registered app tabs and pass-through ports is `exported-ports.json` in the project's folder on the host, beside `workspace/`. Only `workspace/` is mounted in the project, so nothing inside it can read or change the list. The broker's port and box actions write it, and the webui reads it on its read-only projects mount.

An earlier RS kept the list inside the workspace. Each such project is taken over once, by `research start`, `research webui start`, or the first start, port or box action of any project. An entry is kept when it passes the checks of a new port. The tabs of apps RS runs itself are made again from the project's workflow and its boxes. A host port claimed twice is kept for neither. Every entry left out is named in a warning, and the old file stays where it is, unused.

**The web interface answers nothing from inside a project.** It is attached to every project's network but listens only on its address in the router network and on loopback. A project whose root changes its own routes could still reach that address over its own network, so every port (the login page, the origin ports, the pass-through ports) also checks each connection: it is served only when the web interface would answer it from its router-network address or from loopback, which is where the operator's browser arrives, whatever address the operator uses. Any other caller gets a 403 with no sign-in looked at, and a pass-through port closes the connection without a byte. What a project can reach on the way out is in [Networking and egress](Networking-and-egress.md).

## Activity and alerts

Each project row in the rail shows small coloured boxes after its type badge, counting the interactive agent sessions in the project's own container and its boxes. Claude Code and pi are counted alike; headless runs (`claude -p`) are not. The boxes are hidden while the project is down or starting, and OpenKnowledge projects show none. Hovering a box lists where each number comes from.

| Box | Counts |
|---|---|
| Green | Sessions working on a turn, or between turns with subagents or background commands still running |
| Amber | Sessions waiting for the user (handed back, nothing still running) |
| Blue | Subagents running |

```mermaid
flowchart TD
    A[Claude Code hooks / pi extension] --> R[Recorder in the container]
    R --> S[Summary file in the project workspace]
    S --> W[webui: login-gated read, bounded]
    W --> B[Sidebar boxes]
    W --> P{Project armed, or every project?}
    P -- yes, a new hand-back --> N[Corner notice, tab-title dot, browser notification]
```

A project armed in the ⚙ window's Alerts section shows a bell on its row; with Settings → General → **Alert me for every project** on, every project counts as armed, ones created later included, and each project's own choice comes back when it is turned off. When one of its sessions hands back, the page raises one corner notice per project (its count grows in place), marks the tab title while the tab is in the background, and sends a browser notification where the browser allows it. Clicking either opens the project. With **Play a sound with each alert** on, each notice also plays a short tone. Opening the page or arming a project never alerts for older hand-backs; locking the vault closes the notifications.

## Usage

Host → Usage has one row per project, stopped ones included, with the tokens and dollars of its Claude Code and pi sessions; a click on a row opens its models. The numbers come from files in the project's workspace: the project's own, one per box, and the sums of the boxes removed with their folder. Each is written inside its container when an agent's turn or session ends.

`GET /broker/usage` reads them, a login-gated read like the activity one: it follows no link, caps what it reads for each file and each project, checks every field, and adds the files up into all-time sums and the sums of the last 30 days. A file that fails the check is left out and its project is marked. The read opens every project's folder, so the page asks only when the tab opens and on Refresh, never on a timer. The files are described in [What you get on disk](../user-guide/on-disk.md#what-the-agents-used).

## Sign-in

One **master password** covers the browser side. It is chosen when the browser's vault is created and must match the broker's operator password, set once on the host.

The browser derives two independent values from it. The **vault key** encrypts the vault (saved project bookmarks and per-project interface settings in the browser's local storage) and never leaves the browser. The **login proof** is what the browser sends to sign in; the broker stores only a hash of it. Neither the webui nor the broker ever receives the password, so neither can decrypt the vault.

Unlocking the vault signs in to the broker, which issues an eight-hour session token. The webui keeps the token in memory and gives the browser only an opaque cookie for the management routes. Locking the vault signs out; restarting the broker ends every session; ten failed sign-ins within a minute block sign-in for a minute.

Once signed in, the browser fetches each running project's SSH credentials from the broker and keeps them in memory only. Terminal tabs log in over SSH with them. An image pasted into a terminal goes over the same connection: the page sends it to the webui, which saves it as a new file under `/tmp` in that project or box, readable by the container's user only and gone when the container is recreated, and the page then pastes the file's path into the terminal. Claude Code turns the path into `[Image #1]`; pi keeps the path. The page reads the clipboard only when you paste. For web tabs, the webui checks the credentials with an SSH login to the project's own container and issues an eight-hour cookie valid on all of that project's origin ports. Gitea and Aldine get the same kind of cookie for their shared tabs, from the Management session, and so does Services → Research for a project's view. The browser sends that cookie, and every other sign-in cookie of the host, on every port, so the webui removes its own sign-in cookies and the shared Gitea's from every request it relays on an origin port (the Gitea tab keeps Gitea's), and drops any response header that would set one of them or clear the site's cookies. An app's cookie that page scripts cannot read (`HttpOnly`, the usual kind for a sign-in) is stored in the browser under a name that carries its owner: the project whose tab set it, or Gitea or Aldine for their shared tabs, and the webui's port. The webui hands it back under its original name only on that owner's tabs and drops it on every other tab, so another project's app never receives it and cannot set a cookie under that name. A cookie the app later clears with a plain `Set-Cookie` of the same name is cleared under the owner's name too. When a request carries both the owner's copy and an older one of the same name set before RS stored it this way, only the owner's goes on. Every other cookie of an app passes both ways unchanged.

**Tab sessions survive a restart and are renewed while the page is open.** The webui keeps every tab session (the web tabs' cookies, Gitea's, Aldine's) in its state volume as `sessions.json`: one entry per session with the SHA-256 of its token, never the token, the project it admits and its expiry, rewritten at every new session with expired entries dropped and readable by the webui only. So a copy of the file opens nothing, and a restart of the webui (an update of it, a certificate change) leaves every open tab working: an editor reconnects as after a network drop. Each new session's answer tells the page how long it lasts. When half of that has passed, the page asks for the session again in the same way, but only while a framed tab that uses it is still open, and again when the page is shown after being hidden (a laptop waking up); a renewal that fails is tried again when half of the time left has passed, and changes nothing on screen. A session that cannot be renewed (the project stopped, the password changed) ends at its expiry, and its tabs then need their refresh button, as before. The Management session is not kept: a webui restart still ends it, and unlocking signs in again.

| Verb tier | Examples | Gate |
|---|---|---|
| Open reads | list, status | None at the socket; the webui still requires a session |
| Session verbs | create, start, stop, update, attach, boxes, ports, builds, reviews | Live session token |
| Step-up verbs | destroy, box remove, repository remove, identity purge, Gitea password, upgrade and rollback, the removal of a deleted Gitea's keys, a backup of the services, its download and its discard, the restore of an uploaded backup | Session token plus the master password typed again |
| Not offered | Restoring a backup over existing services; anything not on the list | Unreachable from the browser |

A step-up verb carries a fresh login proof derived from the password typed again, so a stolen cookie is not enough. Destroy also asks for the project name. The broker writes one audit line on the host for every sign-in and every write.

## Long operations

The broker handles one request at a time, and reads run inside that loop. Work that can take more than a moment runs in a separate background process, a **lane**, so the broker keeps answering.

| Lane | Runs | Concurrency |
|---|---|---|
| Lifecycle | Project start, stop, update | One at a time; others queue; refused for a project being created or destroyed |
| Create | Project create and destroy | One at a time, shared with the lifecycle lane; refused, not queued, while another project action runs |
| Build | Agent, editor, reader, node and OpenKnowledge downloads; Rebuild all, which also renews the stale downloads; starting the MCP gateway; adding, editing, starting, restarting and updating an MCP server RS runs; turning Aldine or the runner on, and restarting either; downloading the search service's [stealth browser](Search.md#the-browser-tiers); the [backup of the services](#backup-of-the-services), the copy for its download, and the restore of an uploaded one | One at a time; others queue, except the backup and the restore, which are refused while anything on this lane runs or waits |
| Review | Review of a pull request or commit | Parallel; the [runner](Runner.md) runs them, as many at a time as [the account's number](Accounts.md#the-queue-and-the-state-of-an-account) says |
| Dev | Dev box and dev project setup; image builds of repositories; Gitea upgrade and rollback | Parallel; one image build per repository; Gitea actions refused during an upgrade, while a backup copies Gitea and during a restore |

These processes run in RS's own container, so a restart of it ends them. `research start` therefore refuses to restart it while one runs, and names what runs.

Every write operation produces two logs. The **view log** holds milestones and is what the browser shows, as a checklist of the verb's stages; the **full log** holds raw output and stays on the host, because it contains host paths. A build's full output can be read through an authenticated verb. A long operation (a build, a project create, start, stop, update or destroy, a review) can be sent to the background; when it ends, a corner notice says so, or for a review or a successful sidebar action, the cell or row itself updates (a sidebar action that finished with warnings posts a notice too). While it runs, its row, its "waiting…" or "reviewing…" cell or the project's spinning power button opens the progress box again, from the start of the log. After a page reload the browser asks the broker which operations are still running, and those can be opened the same way. It asks for the reviews when Security review is opened; until then, the Fetch tab shows a review that is still running with a plain **Review** button.

```mermaid
sequenceDiagram
  participant B as Browser
  participant W as Web interface
  participant K as Broker
  participant D as Docker (host)
  B->>W: Create (form fields)
  W->>K: create (session token, fields)
  K->>K: check token, keep allowed fields
  K-->>W: started (in a background process)
  W-->>B: operation id
  K->>D: network, container, images
  K-->>W: milestones in the view log
  W-->>B: checklist ticks, then done
  B->>W: attach
  W-->>B: project row and tabs
```

## Backup of the services

One backup covers everything the projects share: Gitea, Aldine, the [runner](Runner.md#backup-and-restore) and the MCP servers RS runs. What is in the file and what is not: [Backup](../user-guide/browser-ui.md#backup).

The backup copies one service at a time. The service stops, its data is copied to a temporary Docker volume, and it starts again. The file is then encrypted from the copies (gpg, AES-256) and opened once as a check. Only after that does it replace the kept file, so a backup that fails leaves the earlier one as it was. The passphrase reaches the background process on its standard input; it is in no log, lock file or command line.

A backup asked for in the browser is refused while a project is being created, destroyed, started, stopped or updated, while a dev box or dev project is being set up, while an image build runs, while a review waits or runs, and while a Gitea upgrade is running or unfinished. From its start until Gitea's data is copied and the projects are connected to Gitea again, every action that uses Gitea is refused, the start and stop of a project included. Those actions work again while the other services are copied. Turning Aldine or the runner off, and stopping or removing an MCP server, is refused until the whole backup ends.

### The file to and from the browser

The folder the backups are kept in is not mounted into the webui. The encrypted file travels through one Docker volume that the webui does have, `rs-services-transfer`, which holds at most one file, for one download or one upload. On the host's side only a helper container without a network opens that volume, and it refuses anything at the file's name that is not a plain file.

- **Download.** After the master password, the build lane copies the kept file into the volume, and the webui sends the copy to the browser as a file. The link works once and only in the session that asked for it. The copy is removed when the sending ends, is cancelled or fails; a copy nobody fetched goes with the session that asked for it, or at the next transfer.
- **Upload and restore.** Offered only on a machine without service data. The broker first checks the master password, that there is no service data and that nothing else is running, and the webui that the file fits on the disk. The browser then sends the file, and the build lane restores it and removes it.

The restore looks for service data again, immediately before its first change, and refuses on any: a data volume of Gitea, Aldine, the runner or an MCP server, or a record of theirs that holds something. The MCP server list stays behind, empty, when its last entry is removed, and counts as nothing then. The uploaded file is checked like any backup, and every value in RS's records in it is held to the rule of the action that writes it: names of projects, boxes, repositories, accounts and branches, Dockerfile paths, reviews, MCP servers, VPN addresses. The host command does not ask that of its file, so a record an earlier RS wrote differently can still be backed up and restored there. A file taken by RS 0.10 or earlier is refused by every restore, the host command's too. A restore that fails part way removes what it had put in place.

A restore that is killed, or loses power, cannot do that. So it writes down, before its first change, which volumes and records it is about to make, and removes that note once all of them are in place. A note that is still there while no restore runs belongs to one that was cut off. What it names does not count as service data, so the browser offers the restore again. It is removed at the start of the next backup or restore, and before Gitea, Aldine, the runner, search, the MCP gateway or an MCP server is turned on or an MCP server is added, so nothing starts on half-restored data. If a container uses one of the volumes, nothing is removed and the action is refused with that container's name. A record that changed since, such as an account added in the meantime, is kept.

While a restore runs, everything that uses Gitea and every change to Aldine, the runner, search or the MCP servers is refused.

## After updating RS

RS's code is in its images, so an update to it (a pull, or agent work collected with rs-fetch) changes nothing that runs until two steps are done.

| Part of RS | Brought live by |
|---|---|
| RS itself: its commands, the broker, the web interface, the [runner](Runner.md), the container images, and the downloads RS copies into projects (the agents, the editor, the Reader, Node, OpenKnowledge) | `research start --rebuild` |
| What a project gets from RS: its container's image, its instructions, the working-mode and test-policy files, the box tool, the downloads | Update the project (⚙ → General), after the rebuild |
| One download alone | Pull on its row under Host → Software, then Update each project that uses it |

Rebuild all, under Host → Software, builds from the tree inside `rs-broker`, so it renews the images and downloads of the version that runs and does not bring an update.

A project that was not updated since keeps working as before, a stop and start included. An action that needs the new version there is refused with a message.

## What stays on the command line

Every normal operation is done in the browser. These host steps are not:

| Step | Command | Why |
|---|---|---|
| Start RS; apply a changed setting or an update | `research start`, with `--rebuild` for an update | It restarts the container that serves the browser's actions |
| Give the webui a Tailscale certificate | `research webui cert-tailscale` | Tailscale runs on the machine |
| Set the operator password | `research broker passwd` | With mismatched passwords there is no session to fix it through |
| Restore the services, or Gitea alone, from a backup | `research services restore <file>`, with `--only gitea` for Gitea alone | It replaces the services that are there, so it is confirmed at the host. Onto a machine without service data the browser restores too |

The browser names one of these commands only where it applies: when the passwords do not match, and in the backup dialog (the Backup button on the Services page). When the broker does not answer, it names the container to restart. Broker error messages follow the same rule, since they reach the browser unchanged.

## Design decisions

**One container holds the control code and makes every other one.** The commands and the broker are one body of code with one set of locks and records, so they run in one place. Only this container is described for the operator to start; the router, the web interface, the shared services and the projects are made by it, since which of them exist depends on what the operator turned on.

**RS's own container uses the machine's network.** It checks which ports of the machine are free and reaches services RS publishes on the loopback address, both of which a network of its own would hide. It opens no listener: the broker answers on a unix socket only.

**The code is in the image.** What runs is one build of the checkout, so an edit or a pull half done never reaches a running RS. The cost is that every change of RS's code needs a rebuild and a restart.

**Settings reach the container as its environment.** `.env` is read once, when the container is made, and RS does not write to it. The cost is that a changed setting needs a `research start`.

**The container starts as root and becomes the operator before RS runs.** An image cannot know the operator's ids, and a data folder Docker has just made has to be handed over. Nothing RS runs there can become root again. The container does hold Docker's socket, which is as good as root on the machine, so whoever owns the data folder controls both; see [Security](../SECURITY.md).

**Stopping RS's own container stops the web interface and leaves the router.** The web interface can do nothing without the broker, and a page that looks alive while every action fails is worse than one that is gone. The router carries the projects' connections, so it stays, and work in the projects goes on. The cost is that open terminals and editor tabs are cut at each restart.

**Pages are grouped by what they hold.** Services holds what runs once on the host and every project shares: Gitea and what flows through it, the MCP gateway, Aldine, the runner, the search service, the accounts reviews and searches sign in with; and the Research view, which shows any lab project's record in one place. Host holds the machine itself: the projects on it, the software, the writing styles, the ports and the defaults new projects start with. Anything done to one project sits on its sidebar row or in its ⚙ window, and Host → Projects acts only on a project the sidebar cannot show. The cost is that the project table is no longer a control panel: a stopped project is started from the sidebar's Stopped fold.

**A project's settings window has the same sections in every state.** A part that needs the project started or opened says so in its place instead of disappearing. The cost is that a stopped project's window shows controls that cannot be used yet.

**The sidebar never drops a project because of the project list.** An Update re-creates a project's container, so for a moment the list reports it stopped or half-made. A running row therefore leaves the sidebar only when the page sees its own stop finish, or an Update that failed and left the project stopped, and the list only fills the Stopped fold with cleanly stopped projects. The cost is that a project stopped from another tab or the host shell keeps a grey row until the next page load.

**One project's record cannot blank the others' badges.** The workflow badges of every project, running or stopped, come from one batched read of the project records. A record that is damaged or holds values of the wrong type reads as a plain project, and every other project keeps its badge. The cost is that a damaged project shows a plain badge rather than an error.

**The browser is the main way to operate RS.** Every normal operation gets a browser path from the start; the command line stays complete for scripting and debugging. The cost is that server-side refusals must never send the operator to a shell.

**The broker is the only path to the host, over a closed list of verbs.** The webui is reachable over the network, so giving it a Docker socket would turn any compromise of it into root on the host. With fixed verbs and checked fields, a compromised webui can do no more than a signed-in browser. Every new browser capability needs a deliberate broker change.

**New verbs and fields start closed.** A new verb requires a session unless explicitly opened, and a new field is ignored until it is added to the verb's allowed fields. Fields that act on the host, such as host paths and host ports, are never opened.

**Tab sessions are kept as hashes and renewed by the page.** A frozen tab after a webui restart or after eight hours is a failure the operator cannot see coming, so the sessions are saved and renewed rather than made longer. Saving only each token's hash keeps a backup or copy of the state volume from holding working cookies. Renewing at half the lifetime leaves the other half for a failed renewal to be tried again. The cost is that a renewal repeats the project's SSH check, and that a project's sessions outlive a restart for up to their eight hours.

**Only cookies that scripts cannot read are kept per owner.** Every tab is a port of one host name, and the browser keeps one cookie jar for all of them, so an app's cookie would otherwise reach every project's tabs. A cookie that page scripts can read is already open to a script in any tab through that shared jar, so storing it under another name would protect nothing, and it would break apps whose pages read their own cookies (Jupyter's `_xsrf`). An `HttpOnly` cookie is out of reach of scripts, so the webui is the only path it travels, and keeping it per owner there keeps it within its project. The cost is that readable cookies stay shared between all tabs; only a separate host name per tab would keep them apart.

**One password, never sent.** The vault key and the login proof are derived separately, so the webui and the broker can verify a sign-in but cannot decrypt the vault. There is no recovery: a forgotten password means re-adding saved projects and setting the broker password again on the host.

**Slow work runs in background lanes.** Handling one request at a time keeps the broker simple and its output capture free of races, but minutes of work inside that loop would freeze every page. Create and destroy run in a lane too. They are refused rather than queued while another project action runs, and a destroy's password is checked before its process starts. The cost is that a create started while another project is starting must be retried.

**A rebuild renews every stale download, and only those.** Some downloads carry RS's own files, so a rebuild of the images alone left the old Reader in every project, with nothing on the page to say so. The agents, the editor and the Reader are therefore compared by RS's own files too, not by versions alone; a stale row names what differs, and every rebuild pulls the stale ones again once the images are built. It uses the versions already set and never looks for newer releases; a download this installation never pulled stays absent. One that fails keeps its old copy and stops nothing else, and the rebuild ends with an error that names it. The cost is a longer rebuild that needs the network, and that an Update of a project's agents alone is refused while Rebuild all runs.

**One backup covers every shared service.** The services refer to each other: RS's record of which project works on which repository is useless without the Gitea that holds the repositories, and the MCP server list names Aldine and the search service. One file restores a state in which they fit together. The cost is that a backup pauses every service once, and that its file and passphrase together give every key of the services.

**The browser restores only onto a machine without service data; the host command replaces.** Replacing running services is destructive enough to be confirmed at the host. On a new machine there is nothing to lose, and a restore that needed a shell would be the one step of a move that does. A file from a browser can be made by whoever controls the browser, so it may set nothing that a browser's own actions could not. The cost is that one leftover volume or record makes the browser refuse.

**Activity is counted inside each container and read, never pushed.** Each agent records its own sessions in a file in the project's workspace; the webui reads those files with the same link-refusing, size-capped reads it uses for any project-written file. No new channel from the containers to the host is opened, and one project's bad file never affects another's row. The counts go no further than the browser: no agent context, no extra tokens.

**Usage is added up inside each project when its agents work; the browser only reads the sums.** Reading every project's session logs each time the page opens would take long and would lose what was used in a log deleted since. A tally kept beside the logs has neither problem, and it is there for a stopped project too. The cost is that the numbers are as fresh as the last finished turn, and that a project's agents can write the files: the page shows what a project says about itself, which is no bill.

**Alerts are per browser and opt-in.** Arming lives in the browser's own settings, one switch per project; only a hand-back seen after the page loaded counts. A session paused on a question still counts as working, and Esc in Claude Code reports nothing, so an interrupted session reads as working until its next turn ends.

**Settings are per browser.** Everything in the Settings box (themes, terminal, sidebar entries, where projects and the page open, the alert sound, the idle lock) lives in this browser. The switch that alerts for every project and the last project open live in the browser's encrypted vault with the other per-project choices, such as each project's alert arming and tab layout. The cost: nothing follows to another browser, so each browser is set up on its own.

**The installable app's worker touches only what works offline.** RS's pages and every request behind the sign-in are live; a worker that cached them would show stale state or keep signed-in answers on the device. So the worker answers only the library, the library page's own files and a start with no network, and everything else goes to the network as if it were not there. The cost is that the app does nothing but read the library while RS is out of reach.

**A library copy opens in a sandbox.** A copy holds text a project's agent wrote, and a lab copy runs scripts; served from RS's own origin, a script in it would run with the Management sign-in and could drive the broker. The worker therefore serves each copy with a `sandbox` policy that gives it an opaque origin. The cost is that a copy keeps no settings between openings.

**The vault locks itself only when asked.** The idle lock is off by default; when a time is chosen, a key, click, wheel or touch in the page counts as use, and so does an editor tab holding the keyboard, because the page cannot see the keys typed inside an editor. The cost: a browser left with the cursor in an editor never locks.

**A session with subagents running has not handed back.** Claude Code and pi wake a session again when its background subagent finishes, so a turn that ends while subagents run counts as working and raises no notice; the hand-back is the end of the turn after the last one finishes. One notice per real hand-back, at the cost of a brief amber moment between a subagent's end and the re-wake.

**A session with a background command running has not handed back either.** Claude Code also wakes a session when a command or monitor it left running in the background ends, so such a session counts as working and raises no notice until that later turn ends. A command that never ends, such as a dev server, keeps its session green and silent until it stops. A turn that ends in an API error always counts as a hand-back, and a command stopped from Claude Code's task list leaves the session green until its next turn.

**Each web surface gets its own origin.** Browser storage is separate per origin, so each editor and app has its own port and keeps its own state. The cost is a range of host ports held open while the webui runs.

**A project cannot write its own list of ports.** A pass-through port belongs to the whole host, so one project's list decides about the others: a claim written by hand for a neighbour's port made the webui refuse both, and a very wide one stopped `research start`. The list therefore sits outside the workspace, and only RS's own actions change it. The cost: an agent cannot register a tab for its app by editing a file; the user adds the port in the browser, or opens the app RS detected.

**The web interface refuses every connection from inside a project.** A sign-in cookie can reach a program inside a project, because the browser sends the host's cookies to every port, pass-through ports included, and only a separate host name per tab would stop that. So the cookie is made useless there instead: the web interface serves only callers it would answer over the router network or loopback. Nothing inside a project uses the web interface. The cost is that a web interface reached through the internet (a public address and a project with open egress) arrives like the operator's browser and is not covered.

**A tab takes changes only from its own page.** One sign-in covers every tab of a project, so the sign-in alone does not say which page sent a request. The webui therefore passes a WebSocket, or any request that is not a plain read (GET, HEAD, OPTIONS), on to a tab only when the browser says it came from that tab's own address; anything else gets a 403. Two tabs of the same project are separate in this too. The cost: an app split over two app tabs cannot have one tab's page open a live connection or send a form to the other. Serve both parts on one port, or use pass-through tabs, which the webui relays untouched.
