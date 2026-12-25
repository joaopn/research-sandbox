---
title: Prerequisites
parent: User guide
nav_order: 3
---
# Prerequisites

- [Docker](https://www.docker.com/) Engine 29.0 or newer, with Compose v2 (`docker compose`, 2.33.1 or newer); `research start` refuses older versions and says which it found
- [Python](https://www.python.org/) 3.9+ (host CLI is stdlib-only — conda, pyenv, system Python, anything works)
- An ordinary user account that may use Docker. RS does not run as root, and `research start` refuses it, with `sudo` too. The user inside every project and box gets your user and group ids, so the files a project writes are yours on the host
- For Claude Code: an [Anthropic Claude](https://www.anthropic.com/) subscription (Pro/Team or API access). For pi: an API key from [OpenRouter](https://openrouter.ai/) or another provider — no Claude subscription needed. Either way you sign in *inside* the project; there are no host-side API keys

> [!TIP]
> Strongly recommended: [Sysbox](https://github.com/nestybox/sysbox#installation). It's the cleanest way to run a Docker daemon inside a container, giving user-namespace isolation without `--privileged`. Without it the CLI falls back to `--privileged` mode, which works but is less isolated. Linux only.
>
> Sysbox has to be 0.7.2 or newer. With an older one, or one whose version RS cannot read, creating, starting and updating a project with its own Docker is refused until you update Sysbox, and so are turning on the runner and building an image from a repository; RS does not fall back to `--privileged` then. A project that runs `--privileged` is not affected. Updating Sysbox can remove the containers of the projects you already have: read [Updating Sysbox](after-updating.md#updating-sysbox) first.
