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
flowchart LR
  operator["Operator"] -->|"token or API key, once"| page["Services → Accounts"]
  page --> broker["Broker (host)"]
  broker --> store["Accounts on the host"]
  store -->|"every account"| service["Search service"]
  service -->|"one account"| agent["Search agent"]
  store -->|"one account"| review["Review container"]
```

Each service names one account, with a model and an effort (Claude Code) or a thinking level (pi):

| Service | Where it is chosen |
|---|---|
| Security review | **Reviewer**, at the top of Services → Security review |
| Searches | **Searcher**, under Services → Search → Settings |

The account decides which agent runs. For an account of pi's, the model must be one of its provider.

When the chosen account is not there, no review or search starts. The refusal names the account and says to add it under Services → Accounts.

## The Accounts page

Each account has a row:

| On the row | What it does |
|---|---|
| State | See below |
| **runs at once** | A number from 1 to 32, 2 for a new account. It is stored and shown, and nothing applies it: searches follow **searches at once** under Search → Settings, and reviews are not limited |
| **Test** | Signs in with the account and makes one tiny model call: Claude's cheapest model, or for pi the model named beside the button |
| **Replace** | Stores a new token or key over the old one. The number of runs at once stays |
| **Remove** | Deletes the account and its token or key, after a confirmation |

**Add an account** is under the list. An account that is already there is not overwritten from it; its row has Replace. Saving does not try the token or key on the provider: Test does.

The search service makes the test, for the review's account too, so Test needs that service on. Its outcome goes into the service's log, without the token, the key or what the model said.

| State | Meaning |
|---|---|
| ready | Added or replaced, or the last Test worked |
| refused | At the last Test the provider did not accept the token or key |

Only Test, Add and Replace change the state. It informs the operator and does not stop a run. A run whose credential is refused fails.

`research accounts list | set | at-once | remove | test | delete-earlier` does the same from the host ([CLI reference](../user-guide/cli-reference.md#accounts-services--accounts)).

## Where credentials are kept and where they go

| Place | What is there |
|---|---|
| The host, `~/.research-sandbox/accounts/` | A list without credentials, and one file per account with its token or key. Not encrypted; only the operator's user can read them. The folder is not mounted into any container |
| The web interface | A token or key passes through it once, when it is saved. The page empties the field at every try and never shows a stored one |
| The search service | The tokens and keys of every account, in memory only. It gets them when it starts, and at once when an account is added, replaced or removed |
| A search agent's container | The Claude token, or the API key of its model's provider. Never both, and no other provider's key |
| A review's container | The credential of the review's account, and no other |

RS never puts a credential on a command line, in an answer or in a log.

Replacing or removing an account reaches the reviews and searches that start afterwards. One that is already running keeps what it started with. Removing an account deletes the copy RS has; a leaked token or key is revoked at its provider.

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

**A run gets one account's credential.** A review and a search both read untrusted text. Whatever that text makes an agent do, it can leak the credential of its own account at most. The search service itself holds all of them, because it starts the agents.

**Credentials are stored unencrypted, readable by the operator only.** RS has to use them with nobody at the keyboard. Whoever can read the operator's files on the host can read them.

**The earlier files are not taken over.** RS names them and deletes them when asked, instead of guessing which of two tokens should become the account. The cost is entering each credential once more.
