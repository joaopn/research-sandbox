---
title: Runner
parent: Architecture
nav_order: 11
---
# Runner

The runner is one service for the whole installation. It runs RS's own throwaway agents, each in a container made for one job and removed after it. Today there are two kinds of job: a search of the [search service](Search.md) and a [security review](Dev-lane.md#reviews).

It is off until the operator turns it on, under Services → Runner. That page has a bar with the runner's state, its waiting and running jobs and its buttons. Under the bar it lists what runs on the runner: Search, with its switch, and Security review, with the account and model it uses or the reason no review can start.

On the host it is the container `rs-search`. That name, and the names of its networks and volumes, date from when it ran only searches.

```mermaid
flowchart TD
  agents["Agents in projects and boxes"] -->|"searches"| gateway["MCP gateway"]
  operator["Operator, in the browser"] -->|"Quick Search, reviews, settings"| broker["Broker"]
  subgraph runner["Runner"]
    queue["Queue, per account"] --> job["One throwaway container per job"]
  end
  gateway --> queue
  broker --> queue
  job --> router["Router, locked rules"]
  router --> provider["Model provider of the account"]
  router -->|"ports 80 and 443"| web["The web"]
```

## On, off, restart, update

| Action | Waiting and running jobs | Projects connected to search |
|---|---|---|
| **Turn on** | None yet | Not changed. The first time, and after a Turn off, search is off until the operator [switches it on](#searchs-switch) |
| **Restart** | End | Stay connected; calls fail until the runner answers again |
| **Update**, shown when the runner is not on this installation's version | End | Stay connected |
| **Turn off** | End. No review or search can start | All disconnected: search is switched off with it |
| `research start` | End if the runner is on another version | Stay connected. It never starts a runner that was not turned on |
| `research stop` | End | Stay connected; calls fail until the next `research start` |

The first Turn on builds the runner's images and copies them into it, which takes minutes. [Without a checkout](Images.md#how-an-install-without-a-checkout-gets-them) they were downloaded, and it only copies them. Restart builds them too, while the old runner still answers, and then brings it back on this installation's version. After an update of RS, `research start --rebuild` brings the runner to it with the rest ([After updating RS](../user-guide/after-updating.md)).

Turn on, Update and Restart also download the search service's [stealth browser](Search.md#the-browser-tiers), about 1.3 GB, when its switch is on in the searcher's settings and it is not there yet. It is their last step, so the runner already works, and searches run without that browser until it has finished. Turn on and Update ask first only in that case; Restart always asks, and then names the download too. If the download fails, the job ends as failed and the runner stays up without that browser. `research start` never downloads it.

| Kept, also through Turn off | Lost whenever the runner stops |
|---|---|
| The searcher's settings, the VPN exits, the provider API keys and the [accounts](Accounts.md) | Waiting and running jobs |
| Quick Search's conversations and the Agent KB | The results of ended searches nobody collected |
| The images | The list of recent searches |
| The stealth browser, once downloaded | |

Finished reviews are not affected, because the host keeps them.

`research runner on | off` turns it on and off from the host, and `research search status` shows its state.

## Search's switch

Search has a switch of its own, on the Runner page and in Services → Search → Settings. It decides only whether projects can reach search. On puts `search` on the [MCP gateway](MCP-servers.md)'s list, and `search-vpn` when the [VPN version](Search.md#the-vpn-version) is enabled and an exit is stored. Off takes both off the list.

| | Search switched off | Runner turned off |
|---|---|---|
| Projects and boxes | Disconnected from search | Disconnected from search |
| Waiting and running searches | Go on | End |
| Quick Search, Activity, Agent KB | Work | Not available |
| Security reviews | Go on | End, and none can start |
| To undo it | Switch search on, then tick it again for each project and box under Services → MCP | Turn the runner on, then the same |

Search cannot be switched on while the runner is off.

## The queue

Every job signs in with one [account](Accounts.md) and waits in that account's queue. Searches and reviews share it, whoever asked. A job starts when it is the first one waiting on its account and fewer jobs run there than the account's **runs at once** says.

| What happens | The jobs of that account |
|---|---|
| The provider's limit is reached | The job that met it fails. The waiting ones stay, and start when the limit ends or the operator presses **Resume** |
| The provider refuses the token, key or sign-in | The waiting ones fail, with the reason |
| The operator presses **Stop** on a job, under Services → Search → Activity | That job ends, waiting or running |
| The runner restarts or is turned off | All end. The queue is kept in memory only |

Other accounts are not affected, and no job moves to another account. The states and how they change are on [Accounts](Accounts.md#the-queue-and-the-state-of-an-account).

## What a job's container gets

| | Search | Review |
|---|---|---|
| Containers | The agent's, and one for each browser tier switched on | The agent's |
| Network | Its own, with its browsers and the web search engine; out through the router. A [VPN search](Search.md#the-vpn-exits) reaches sites through the exits only | No network for a Codex reviewer. Otherwise its own; out through the router. It needs only the model provider, but the router does not limit it to that: web ports are open to any public address |
| Credential | Its account's, and the [provider API keys](Search.md#provider-api-keys) of scholarly databases | Its account's |
| Files | An empty folder for what it saves, and the Agent KB's approved rules and starts, read-only | The prompt and the diff, read-only |
| Tools | The search tools and its browsers; none of the agent's own | Claude Code: reading files. pi: none |
| Time limit | One hour | 15 minutes |
| Removed | When its result is collected or cleared | When it ends |

For OpenAI Codex the job gets a socket for its model calls instead of a credential. A separate box runs pi's SDK and renews the sign-in. Its only connections out are through the runner to fixed provider destinations. See [Accounts](Accounts.md#where-credentials-are-kept-and-where-they-go).

Both run as an ordinary user, with no capabilities and no way to gain privileges. Neither can reach a private address, the runner itself or another job. The time limit counts from the job's start, not from when it was asked.

## Backup and restore

The [backup of the services](../user-guide/browser-ui.md#backup) holds everything in the "Kept" column above except the Codex sign-in, the images, which a restore builds or downloads again, and the stealth browser, which the next Update or Restart of the runner downloads again when its switch is on. The sign-in stays in the runner's inner Docker store. Sign in again after restore if needed. Copying it stops the runner for a moment, so searches end; a backup asked for in the browser does not start while a review waits or runs. A restore of all services brings the runner back on or off, and search switched on or off, as the backup had them.

## Design decisions

**One runner for searches and reviews.** Both are one throwaway agent on one of the operator's accounts. One service starts both, so an account's number of runs at once holds for them together. The cost is that a review needs the runner on, and that restarting it ends searches and reviews alike.

**Search's switch is the gateway's list, and nothing else.** Search is on while `search` is on the list of MCP servers; RS keeps no second record of it. So the switch leaves reviews and Quick Search alone, and an installation that had search on before the runner had its own page stayed connected. The cost is a second step after Turn on.

**A restart never disconnects a project.** The maintainer's rule: "A stop-start should never unwire MCPs, they should fail instead." Turning on, restarting and updating leave the gateway's list and every connection alone, and calls fail while the runner is down. Turn off and Search's switch do disconnect, and each says so first.

**Reviews wait on the runner; their results stay on the host.** The host fetches the diff, hands the review over, and reads and stores the verdict. The runner needs no Gitea token and keeps nothing of a review. The cost is that a review cut off by a restart has to be started again.

**The runner has its own Docker.** Everything a job starts lives inside the runner's container, not in the host's Docker, and the images survive a restart. The cost: on hosts without Sysbox that inner Docker is privileged, so an agent that broke out of its container would meet no extra layer before the host.
