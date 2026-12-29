---
title: Prerequisites
parent: User guide
nav_order: 3
---
# Prerequisites

- [Docker](https://www.docker.com/) Engine 29.0 or newer, with Compose v2 (`docker compose`, 2.33.1 or newer). `research start` refuses an older Engine and says which it found; it does not check the machine's Compose
- To [install without a checkout](install-without-checkout.md): a 64-bit Intel or AMD machine (amd64), the only kind the published images are for
- [Python](https://www.python.org/) 3.9+ (`research.py` is stdlib-only — conda, pyenv, system Python, anything works)
- An ordinary user account that may use Docker. RS does not run as root, and `research start` refuses it, with `sudo` too. The user inside every project and box gets your user and group ids, so the files a project writes are yours on the host
- For Claude Code: an [Anthropic Claude](https://www.anthropic.com/) subscription (Pro/Team or API access). For pi: an API key from [OpenRouter](https://openrouter.ai/) or another provider — no Claude subscription needed. Either way you sign in *inside* the project; there are no host-side API keys

> [!TIP]
> Strongly recommended: [Sysbox](https://github.com/nestybox/sysbox#installation). It's the cleanest way to run a Docker daemon inside a container, giving user-namespace isolation without `--privileged`. Without it the CLI falls back to `--privileged` mode, which works but is less isolated. Linux only.
>
> Sysbox has to be 0.7.2 or newer: older versions have published security holes that let root in a project take over the machine. RS does not check the version. Updating Sysbox can remove the containers of the projects you already have: read [Updating Sysbox](after-updating.md#updating-sysbox) first.
