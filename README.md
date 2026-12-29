<p align="center"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/d-window-dark.svg">
  <img src="docs/assets/d-window-light.svg" alt="The web interface: five projects in the sidebar, a lab project's Research tab with its two packages, their findings and one open decision, and Claude Code at work in the terminal at the right" width="100%">
</picture></p>

<h1 align="center">Research Sandbox</h1>

<p align="center">
  <b>AI agents for research and code, each in a <kbd>container</kbd></b><br>
  Claude Code or pi on your own machine. You follow their work in the browser.
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL--3.0-2f6f86" alt="License: AGPL-3.0"></a>
  <img src="https://img.shields.io/badge/agents-Claude_Code_%7C_pi-d97757" alt="Agents: Claude Code and pi">
</p>

<p align="center">
  <a href="https://joaopn.github.io/research-sandbox/">Tour</a> · <a href="#install">Install</a> · <a href="https://joaopn.github.io/research-sandbox/docs/">Docs</a> · <a href="https://joaopn.github.io/research-sandbox/docs/SECURITY.html">Security</a>
</p>

<table><tr><td width="33%" valign="top"><p><img src="docs/assets/pillar-lab.svg" alt="A question, its findings with their checks, and a decision that waits for you"></p>

**The lab**<br>
One agent on your data, for weeks.<br>
A record of what it found.<br>
Decisions put to you with their cost.

</td><td width="33%" valign="top"><p><img src="docs/assets/d-pillar-services.svg" alt="Git, search and security review, shared by all projects"></p>

**Services inside**<br>
Git with pull requests.<br>
Search with quoted sources.<br>
Security review on request.

</td><td width="33%" valign="top"><p><img src="docs/assets/d-pillar-yolo.svg" alt="Commands that run without a prompt inside the project's container"></p>

**Yolo inside, walls outside**<br>
The agent runs any command without asking.<br>
[Its container holds it.](#what-holds-the-agent)

</td></tr></table>

<table><tr><td width="60%" valign="top"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/d-decision-dark.svg"><img src="docs/assets/d-decision-light.svg" alt="A decision's page: the question, two options with their cost, the recommended one marked, and a Choose button under each"></picture></td><td width="40%" valign="top">

### The lab

An agent works on your data over many sessions and records its questions, its findings and how each was checked. When a choice is yours it asks, with the cost of each option, and you answer in the browser. [Lab guide](https://joaopn.github.io/research-sandbox/docs/user-guide/lab.html)

</td></tr></table>

<table><tr><td width="40%" valign="top">

### Agents on your repository

The agent of a dev project works on its own fork of your GitHub repository, in a Gitea that RS runs, and opens pull requests there. You review them, with a security review by a second agent on request, and push the accepted work to GitHub yourself. [Dev lane](https://joaopn.github.io/research-sandbox/docs/architecture/Dev-lane.html)

</td><td width="60%" valign="top"><p><img src="docs/assets/d-gitea.svg" alt="Gitea in the project's GIT tab: an open pull request on the agent's fork, with the agent's description and a comment"></p><p><img src="docs/assets/d-pull-requests.svg" alt="The repository's open pull requests in short, each with its review verdict"></p></td></tr></table>

<table><tr><td width="60%" valign="top"><p><img src="docs/assets/d-search-call.svg" alt="Claude Code submits a question to the search service, continues with an analysis and collects the result"></p><p><img src="docs/assets/d-search-activity.svg" alt="Services, Search, Activity: one search running for station-logs and two recent ones for other projects"></p><p><img src="docs/assets/d-search-report.svg" alt="A search's report: a summary and two ranked sources, each with why it fits and a quoted passage"></p></td><td width="40%" valign="top">

### Search

Agents send questions to a search service and collect ranked sources, each with the reason it fits and, when asked for, the passage and its page. The searches of all projects are listed under **Services**. [Search](https://joaopn.github.io/research-sandbox/docs/architecture/Search.html)

</td></tr></table>

<table><tr><td width="60%" valign="top"><img src="docs/assets/d-new-project.svg" alt="The New Project window: cards for companion, lab, researcher, dev, sandbox and sandbox-dind"></td><td width="40%" valign="top">

### Kinds of project

You choose one of eleven workflows when you create a project, among them a lab, a dev project, a notes base and a plain sandbox. [Workflows](https://joaopn.github.io/research-sandbox/docs/user-guide/workflows.html)

</td></tr></table>

<table>
  <tr><th colspan="5" align="left">Integrated services</th></tr>
  <tr>
    <td width="20%" valign="top"><img src="docs/assets/d-mark-aldine.svg" alt="" width="40"><br><b><a href="https://joaopn.github.io/research-sandbox/docs/architecture/Aldine.html">Aldine</a></b><br>A shared LaTeX editor under Services. You write in the browser, agents through its MCP server.</td>
    <td width="20%" valign="top"><img src="docs/assets/d-mark-openknowledge.svg" alt="" width="40"><br><b><a href="https://joaopn.github.io/research-sandbox/docs/architecture/Boxes.html">OpenKnowledge</a></b><br>A notes base in its own tab, as a project or a box. Gitea can keep its history.</td>
    <td width="20%" valign="top"><img src="docs/assets/d-mark-gitea.svg" alt="" width="40"><br><b><a href="https://joaopn.github.io/research-sandbox/docs/architecture/Dev-lane.html">Gitea</a></b><br>The git host of RS: a mirror of your GitHub repository, a fork per agent, pull requests.</td>
    <td width="20%" valign="top"><img src="docs/assets/d-mark-zotero.svg" alt="" width="40"><br><b><a href="https://joaopn.github.io/research-sandbox/docs/architecture/Boxes.html">Zotero</a></b><br>A box that gives an agent your Zotero library through its MCP server.</td>
    <td width="20%" valign="top"><img src="docs/assets/d-mark-paperorchestra.svg" alt="" width="40"><br><b><a href="https://joaopn.github.io/research-sandbox/docs/architecture/Boxes.html">PaperOrchestra</a></b><br>A box with the PaperOrchestra repository, cloned when the box starts.</td>
  </tr>
</table>

## What holds the agent

- **Container.** One per project. None of your machine's credentials is mounted in it.
- **Docker.** The agent builds and runs containers in a Docker of its own.
- **Network.** Your LAN, your tailnet and your machine's services are blocked. The internet is limited to web ports (the default), to the hosts you list, or open.
- **Data.** Your data folders are mounted read-only.

On Linux this needs [Sysbox](https://github.com/nestybox/sysbox#installation) 0.7.2 or newer: without Sysbox, projects with their own Docker run privileged, and their root is equivalent to root on your machine. [Security](https://joaopn.github.io/research-sandbox/docs/SECURITY.html) lists what is enforced and what is not.

## Install

You need Docker 29 or newer with Compose 2.33.1 or newer, Python 3.9 or newer, an ordinary user account that may use Docker (not root), and a Claude account or an API key for pi.

```sh
git clone https://github.com/joaopn/research-sandbox && cd research-sandbox
python research.py start            # builds the images, starts RS and its web interface
python research.py broker passwd    # sets the master password, once
```

Open https://localhost:7777. The [install guide](https://joaopn.github.io/research-sandbox/docs/user-guide/install.html) covers settings and updates. RS can also be [installed without a checkout](https://joaopn.github.io/research-sandbox/docs/user-guide/install-without-checkout.html), from its published images.

## License

[AGPL-3.0](LICENSE).
