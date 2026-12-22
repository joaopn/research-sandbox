---
title: Accounts
parent: Architecture
nav_order: 10
---
# Accounts

RS runs throwaway agents of its own for two services: the [security review](Dev-lane.md#reviews) and the [search service](Search.md). An **account** is what such an agent signs in with. The operator enters each one once, under Services → Accounts, and both services use the same list.

Projects and boxes do not use these accounts. Their agents are signed in inside their own container ([Projects](Projects.md)).

## The accounts there can be

| Agent | What is entered | Label | How many |
|---|---|---|---|
| Claude Code | The long-lived token that `claude setup-token` prints, run in a terminal tab of any project | `claude code (OAUTH)` | One |
| pi | An API key of a model provider | `pi/<provider> (API)`, for example `pi/openrouter (API)` | One per provider |

The provider is the part of a pi model before the first `/`. The label is the account's name on every page, in every message and in the terminal.

pi takes an API key only, not a sign-in with a subscription. A key is one line of letters, digits and `. _ ~ + / = -`. Anything else is refused, because pi would run a key that starts with `!` as a command.

## What uses them

```mermaid
flowchart TD
  operator["Operator"] -->|"token or API key, once"| page["Services → Accounts"]
  page --> broker["Broker (host)"]
  broker --> store["Accounts on the host"]
  store -->|"every account"| service["Search service"]
  service -->|"one account"| agent["Search agent"]
  service -->|"one account"| review["Review container"]
```

Each service names one account, with a model and an effort (Claude Code) or a thinking level (pi):

| Service | Where it is chosen |
|---|---|
| Security review | **Reviewer**, at the top of Services → Security review |
| Searches | **Searcher**, under Services → Search → Settings |

The account decides which agent runs. For an account of pi's, the model must be one of its provider.

When the chosen account is not there, no review or search starts. The refusal names the account and says to add it under Services → Accounts. The search service runs the reviews too, so a review also needs that service on.

## The Accounts page

Each account has a row:

| On the row | What it does |
|---|---|
| State | See below |
| **runs at once** | How many searches and reviews together run on the account at the same time, from 1 to 32; 2 for a new account. The rest wait their turn |
| **Resume** | Shown while the account is at a limit whose end is not known. It makes the account ready again, and its waiting searches and reviews start |
| **Test** | Signs in with the account and makes one tiny model call: Claude's cheapest model, or for pi the model named beside the button |
| **Replace** | Stores a new token or key over the old one. The account is ready again; its number of runs at once stays |
| **Remove** | Deletes the account and its token or key, after a confirmation |

**Add an account** is under the list. An account that is already there is not overwritten from it; its row has Replace. Saving does not try the token or key on the provider: Test does.

The search service makes the test, for the review's account too, so Test needs that service on. Its outcome goes into the service's log, without the token, the key or what the model said.

`research accounts list | set | at-once | resume | remove | test | delete-earlier` does the same from the host ([CLI reference](../user-guide/cli-reference.md#accounts-services--accounts)).

## The queue and the state of an account

Searches and reviews wait per account. Every caller's searches and all reviews on one account share one queue. They run in the order they were asked, as many at a time as the account's number of runs at once says. A changed number applies within seconds; a lower one ends nothing that runs. A search or review keeps the account it was submitted on.

The account's state says whether a search or review can start on it:

| State | Meaning | Searches and reviews that wait on it |
|---|---|---|
| ready | Nothing is known against it | Start in their turn |
| refused | The provider did not accept the token or key | End as failed, with the reason. A new one does too |
| limit reached | The provider's limit is reached. The row shows the provider's words and, when it is known, the time the limit ends | Wait. They start by themselves at that time; without a time, they wait until **Resume** |

A state holds for its own account only: searches and reviews on another account go on. The one that met the refusal or the limit fails with the reason, and the ones already running are not stopped.

What a provider's answer means depends on the agent:

| Agent | refused | limit reached |
|---|---|---|
| Claude Code | HTTP 401 or 403 | The subscription's usage limit. Claude Code normally names when it ends |
| pi | The provider does not accept the key | HTTP 429 (too many requests), HTTP 402 (no credit left), or the used-up limit of an OpenRouter key. The end is known when the provider's answer names it |

Any other error, such as an overloaded provider, fails that one search or review and leaves the state as it is. For Claude Code that includes a short "too many requests" that is not the usage limit. For pi, a short per-minute limit counts as a limit too, so when the answer names no time its searches and reviews wait until Resume.

These change the state:

| What happens | The state becomes |
|---|---|
| A search, a review or a Test meets a refusal or a limit | refused, or limit reached |
| A Test works | ready |
| The account is added or replaced, or Resume is pressed | ready |
| The time a limit ends has passed | ready |

A search or review that started before the credential was replaced or Resume was pressed does not change the state: what it met says nothing about the account as it is now.

**Who holds the state.** While the search service runs, it holds the states, and the Accounts page shows them from there. The host's list keeps the last ones RS read, and stands for them while the service is off. RS reads them when the page is opened, and before the service is turned off or restarted. It does not read them before `research stop` or a backup of the services, so a state that changed since the last read can be lost there. The next search or review on that account then meets the refusal or the limit again.

## Where credentials are kept and where they go

| Place | What is there |
|---|---|
| The host, `~/.research-sandbox/accounts/` | A list without credentials, and one file per account with its token or key. Not encrypted; only the operator's user can read them. The folder is not mounted into any container |
| The web interface | A token or key passes through it once, when it is saved. The page empties the field at every try and never shows a stored one |
| The search service | The list and the tokens and keys of every account, in memory only. It gets them when it starts, and at once when an account is added, replaced or removed or its number of runs at once changes |
| A search agent's container | The Claude token, or the API key of its model's provider. Never both, and no other provider's key |
| A review's container | The credential of the review's account, and no other. The search service hands it over |

RS never puts a credential on a command line, in an answer or in a log.

Replacing or removing an account reaches the reviews and searches that start afterwards. One that is already running keeps what it started with. A search or review still waiting on a removed account ends as failed. Removing an account deletes the copy RS has; a leaked token or key is revoked at its provider.

When the list or a credential file on the host is damaged, it is not used, and the page says what is wrong and how to replace it. While one is damaged, the search service cannot be turned on or restarted.

## Tokens and keys from before accounts

An earlier RS kept a token and API keys for each service, in files of their own. RS does not read them, and does not turn them into accounts: each is entered once more under Services → Accounts.

While such files are on the host, the Accounts page names them, and **Delete these files** removes them. The accounts are not touched.

The choice of agent and model made before accounts is kept. It is read as the account it means, so reviews and searches run again once that account is added.

## In the backup

The [backup of the services](../user-guide/browser-ui.md#backup) holds the accounts, with their tokens and keys, as a part of the search service.

| Restore | What happens to the accounts |
|---|---|
| A backup that holds accounts | They come back with it |
| A backup from before accounts | Its tokens and keys are left out, and the restore says so. The accounts are added again afterwards, also those that were on the machine when the restore replaced its search service |
| Gitea alone (`--only gitea`) | The accounts on the machine stay as they are. The choice of reviewer comes from the backup, and its account may have to be added |
| A backup with accounts, on an RS from before accounts | Refused: that RS has to be updated first |

An account counts as service data. A machine that has one no longer offers the restore in the browser, so on a new machine the restore comes first.

## Design decisions

**One list for every service.** A token or key is entered, tested, replaced and removed in one place, and each service only names the account it uses. The cost is that reviews and searches on the same account share its provider's limits.

**One Claude account, and one account per provider for pi.** The agent, the provider and the kind of sign-in are the account's identity, so its label is enough to name it everywhere. The cost is that two keys of one provider cannot be kept side by side.

**A missing account refuses the run; no other account takes its place.** A silent replacement would hide which agent did the work, and it would decide which company sees the code or the questions. The cost is that work stops until the operator adds the account or chooses another.

**The queue is per account.** A provider's limit belongs to the account, so a limit or a refused credential stops the searches and reviews of that account and no others. The cost is one number to set per account, and none for the whole installation. Reviews and searches share the queue, so many reviews started together hold up the searches asked after them.

**Nothing switches to another account.** Searches and reviews on an account at its limit wait for it. The operator chooses which provider sees the questions and the code, also when another account is free. The cost is waiting until the limit ends or, when its end is not known, until the operator presses Resume.

**The running search service is the authority on the states.** It sees every search and review end, so it knows first. The host's list stands for it only while it is off. The cost is that a stop which does not read the states can lose the latest one.

**A run gets one account's credential.** A review and a search both read untrusted text. Whatever that text makes an agent do, it can leak the credential of its own account at most. The search service itself holds all of them, because it starts the agents.

**Credentials are stored unencrypted, readable by the operator only.** RS has to use them with nobody at the keyboard. Whoever can read the operator's files on the host can read them.

**The earlier files are not taken over.** RS names them and deletes them when asked, instead of guessing which of two tokens should become the account. The cost is entering each credential once more.
