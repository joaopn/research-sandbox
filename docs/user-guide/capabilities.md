---
title: "Capabilities: MCPs, workers, boxes"
parent: User guide
nav_order: 7
---
# Capabilities: MCPs, workers, boxes

One list of MCP servers, the worker services of a research (legacy) project, and the disposable-box surface. The mental model: **MCP servers = tools, `worker` = pipeline agents, boxes = your interactive containers.**

### MCP servers — Services → MCP

If an agent, a box or a worker needs more than your local data — search arxiv, query a DB, hit a private tool — add an [MCP server](https://modelcontextprotocol.io/) under Services → MCP and tick it for what should use it. This is the one list of MCP servers: an agent, a box or a worker reaches a server only when it is ticked for it. A new project's agent gets the ones ticked in the New Project window. To write a server of your own, see [Authoring an MCP server](mcp-authoring.md).

**The MCP tab (Services → MCP).** It holds MCP servers by address (`http://` or `https://`), or servers RS runs itself from an image or a package, with optional secret request headers, behind one shared gateway container. The tab adds, edits, tests and removes them, and wires them in a table: one row per project, for its agent or, in a research project, its analysis workers, and one under it per box. Every server is a badge in each row: click it to switch the server on or off there, which saves at once; a project's ⚙ window has the same switches for that project's agent (or workers) and boxes, under **MCP**. A new project's servers can also be ticked in the New Project window, under **Extensions & MCPs** (not for research (legacy)), and a new box's in the box window. Two controls on each server's row act on projects as a whole, never on boxes: **Add to all** switches the server on for every project in the table, and the **Add to new projects** tick makes the New Project window open with it already ticked (you can untick it there; a project created on the command line gets none, and research (legacy) has no such list). Both are handy for the search servers, though in a dev, researcher, companion or lab project the window ticks those anyway while search is on. Turning search off takes its servers off the list and their tick with them. The agent sees a wired server in its next session, in Claude Code and pi alike; nothing restarts, except a research project's wrangler, which starts again with its workers' servers (or at its next start, when it is in the middle of a call). From the host: `research mcp list | add | edit | remove | test | draft`, `research mcp wire <project> [--box NAME | --workers] --set a,b` and `research mcp wiring` ([CLI reference](cli-reference.md)). A research project's own agent is not wired; its analysis workers and its boxes are. Each worker gets only the servers the supervisor names when it spawns it, from this tab or the project's worker services.

**Aldine, the shared LaTeX editor.** Turned on under Services → Aldine (or `research aldine on`), it appears on the MCP tab as the server `aldine`; switch it on for an agent, a box or a research project's workers like any server. A project with something wired to it also gets an **Aldine** tab. There is one Aldine and one set of papers for the whole installation. See [Aldine](../architecture/Aldine.md).

**The search service.** Turn the [runner](../architecture/Runner.md) on under Services → Runner, then switch search on, there or under Services → Search → Settings (or `research runner on`, then `research search on`). It then appears on the MCP tab as the server `search`. Its searches sign in with one account: add it once under Services → Accounts, with the Claude token that `claude setup-token` prints in any project's terminal tab, or with an API key of a provider for pi (see [Accounts](../architecture/Accounts.md)). Then choose that account under **Searcher** on the Search tab's **Settings**; Claude Code is the default. With an account of pi's, the model is written `provider/model`, and questions and the pages searches read go to that provider. The same sub-tab sets the searcher's model and effort, an optional contact address for the scholarly databases, and how many ended searches Activity lists; how many searches and security reviews together run at once is the account's number **runs at once**, under Services → Accounts; a sidebar entry for Search is ticked in Settings → Sidebar, in each browser. The two switches **Browser** and **Stealth browser** (both on by default) let a search go on, when the plain tier (scholarly APIs, a page fetch, a web search) is not enough, to a headless Chromium and then to camoufox, a browser that looks like a person's; switched off, a tier is never used. Each search gets its own browsers on its own network, removed with it, and the browser inside starts only at the first page; a file a browser downloads arrives as a file of the search. The cost: about 4.8 GB more images at the runner's first Turn on, and the memory of each running search's browsers. The ticks under **files handed to agents** say which kinds of file an agent may download from its search: only PDF by default, and a ticked kind is handed over exactly as the network returned it ([which files an agent gets](../architecture/Search.md#the-files-an-agent-gets)). The box **Enable the VPN version** adds a second MCP server, `search-vpn`, with the same settings: its searches reach sites from the addresses of the WireGuard VPN exits you store in the VPN section the box shows (paste each provider's configuration file or type its fields; the keys stay on the host and are never shown again), while their model traffic stays on this machine's. Every VPN search starts on the first exit and moves down the list when a site blocks it, trying at most **Exits tried per site** exits (2 by default, in the searcher's settings) on one site; a source or tool call that came through an exit names it, and nothing falls back to this machine's address. Then switch on `search`, `search-vpn` or both for an agent, a box or a research project's workers on the MCP tab; each is wired on its own, and an agent wired to both chooses per question. Wired to an agent, the service becomes its default route for a search, in every project type and in boxes, under Claude Code and pi alike: asked to search, look something up or spawn searches, the agent hands the question to the service, and uses its own web search, a page fetch or a subagent that searches the web only when the request asks for them. A dev, researcher, companion or lab project can also block its agent's own web search and page fetch, and does so by default when it is created while search is switched on: every web question then goes to the service, and the block stays when search is switched off ([how it works](../architecture/Search.md#blocking-the-agents-own-web)). The agent can submit a question and go on working (the answer says how many searches and security reviews, whoever asked for them, wait ahead of it on the same account), wait for its searches to end, check how a search goes, download a file it asked for (a paper's PDF) and collect what it found: a short overview over the relevant items, ranked, each with one line on why it fits and, when the question asks for something inside documents, the passage located with its page, and what was tried. A search finds and does not read for the agent: the agent cites the passages, and a further passage or a follow-up, such as a paper's references, is a new search. Each search runs in containers made for it alone, removed once it is collected. The Search tab's **Activity** lists the searches and security reviews that are waiting or running, shows each one's work so far, and can stop one; its **Quick Search** lets you ask the searcher yourself, one search per message, through the VPN when you tick **Through the VPN**. See [Search service](../architecture/Search.md).

**Checking a paper's citations.** The agent of a `researcher`, `companion` or `lab` project, or of a zotero box, can check a paper's citations once it is ticked for Aldine. Ask it with `/paper-check <paper>` in Claude Code, `/skill:paper-check <paper>` in pi, or in plain words. It leaves one review comment per problem on the paper, read in the Aldine tab, and lists every citation with its verdict in `/workspace/paper-check/<paper>/checks.md`. See [Checking a paper's citations](../architecture/Aldine.md#checking-a-papers-citations).

#### Updating from the older MCP list

RS used to keep a second list of MCP servers on the host (its own `research mcp add`, `research project mcp allow`), granted automatically to new projects when enabled. It is gone, with its commands; the `research mcp list`, `research mcp add` and other `research mcp` commands of today act on the list under Services → MCP. Before updating from a version that still has the older list, on that version (the one you are updating from):

1. Run `python research.py mcp list` there: on that version it shows the older list.
2. Add anything still needed under Services → MCP, and tick it for the agents, boxes or research workers that need it.
3. Run `python research.py mcp disable <name>` there for each server on the older list: it closes that server's opening in every project (and stops the server's container when RS ran it).

Afterwards the old commands are gone, and an opening the older list left in the router stays until that project is destroyed. To get the change, run `python research.py start --rebuild`, then `python research.py webui start --rebuild`, then **Update** each project. A box that was given servers of the older list loses them at its next start, for Claude Code and pi alike; a restore of a services backup that holds the older list leaves it out and says so.

### Worker services — `worker`

Pipeline-side agents a research (legacy) project's analysis workers call through the project's MCP proxy (`research worker list`):

| Service | Purpose |
|---|---|
| **`websearcher`** | image-baked browser (Playwright + Chromium) for web research. **Default-on** in new projects. |
| **`wrangler`** | data-wrangling helper; it has the servers ticked for the project's analysis workers under Services → MCP, and is inert without them. |
| **`echo-mcp`** | a no-op fixture used for substrate testing. |

(Plus the **analysis** worker itself — spawned per question by the supervisor via `rs-worker`, not pre-registered.) A host-level *enabled* flag auto-applies a service to every new project at `create`; only `websearcher` is default-on. `--disable websearcher` overrules per project.

### Boxes

A project with its own inner Docker (`research`, `researcher`, `companion`, `lab`, `sandbox-dind`, `dev`, `dev-local`, and the `social-data-pipeline` store workflow) can hold **boxes**: isolated sub-containers, each with its own workspace and no credentials. Add one from the **+** button on the project's tab strip, or with the `rs-sandbox` CLI in the project's terminal; the ✕ on the box's terminal tab removes it. A single-container project (`sandbox` and the other store workflows) cannot hold boxes.

Each box comes from a **box type** over two images (base, or browser with Playwright + Chromium):

| Type | Image | Agent default | What it is |
|---|---|---|---|
| **`empty`** | base | off | a blank box, no instructions |
| **`byo`** | base | on | bring your own: clones a repo at a ref and runs a setup command at boot |
| **`dev`** | base | on, editor on | works a GitHub repo through its own fork in the shared Gitea, delivering through pull requests; it takes a GitHub address in a `dev-local` project too |
| **`zotero`** | base | on | a Zotero library through the zotero MCP server; asks for a Zotero API key and library ID; its agent can check a paper's citations in Aldine |
| **`open-knowledge`** | base | on | an OpenKnowledge knowledge base in its own tab; Share files on by default, notes' history optionally on Gitea |
| **`paper-orchestra`** | base | on, editor on | the PaperOrchestra repo, cloned at boot |
| **`websearcher`** | browser | on | web research with Playwright and headless Chromium |
| **`data-wrangler`** | base | on | schemas, queries and extracts through the project's database MCPs |

The box window (or `rs-sandbox create`) sets per-box options over the type's defaults: the agent (`--agent claude|pi|none`; an agent-bearing box receives every agent the project carries), `--editor`, and `--repo/--ref/--setup` for the `byo` type; the box window also sets its MCP servers. Under **MCP tools** the window lists the servers of the MCP tab that the project's own agent has (in a research project, its analysis workers), with their descriptions and none ticked. The box gets the ones you tick, on any type that has an agent, dev boxes included; the gateway refuses it every other server. Change them later on the MCP tab; `rs-sandbox create` inside the project gives a box no MCP server. A box boots signed out and reaches an LLM, pip and apt through the project's egress — the containment is router + no credentials + container isolation.

**Agents in a box.** Sign in inside the box: `claude` then `/login`, or `pi` then `/login` with an API key (OpenRouter or another provider). pi reads a repo's `.claude/rules/`, `.claude/CLAUDE.md` and nested `CLAUDE.md` files as Claude Code does, and carries subagents. It runs like a stock install: `pi update` updates it in place (restaging or re-creating the project or box returns it to the pinned version) and `pi install` / `pi remove` manage its packages. Details are in the [CLI reference](cli-reference.md).

### Publishing a dev repo's image

RS builds a pushed tag or branch of a mirrored dev repo into a Docker image from the Services page's **Repos** tab (each repo's Image column), and keeps one built image per repo. `rs-publish`, in any fetch-enabled project or box terminal, uploads it to a public registry under each git tag on its commit (or the full commit id when it has none) and moves `latest`. RS itself never holds the registry credential. When the repo has a built image, its card on the Services page's Fetch tab and its row on the Repos tab each have a 📋 rs-publish button that copies the command.

1. On GitHub, create a classic token with `write:packages`.
2. In the fetch terminal, write `/workspace/.rs-publish.env` and `chmod 600` it:

   ```
   RS_PUBLISH_REGISTRY=ghcr.io/<owner>
   RS_PUBLISH_USER=<owner>
   RS_PUBLISH_TOKEN=<the token>
   ```

3. Tag and push the collected commit, build it on the Repos tab, then:

   ```bash
   rs-publish <repo>           # shows what it would do; uploads nothing
   rs-publish <repo> --apply   # publishes
   ```

`--no-latest` leaves `latest` alone; `--latest <tag> --apply` moves `latest` to a tag already published. A version tag that already holds other content is never moved: the run stops before uploading anything.

Like `rs-sync`'s settings, the file sits in the project's `/workspace`, where an agent working in the same project can read it: keep the fetch terminal in a project without an agent if that matters.

GitHub keeps a newly published package **private**: `rs-publish` says so after the first publish. Make it public once in the package's settings on GitHub (this cannot be undone). If the package page is not linked to the repository, link it there too ("Connect repository").
