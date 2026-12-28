---
title: Install without a checkout
parent: User guide
nav_order: 4.5
---
# Install without a checkout

On a machine with [Docker](prerequisites.md), one compose file installs RS from its published images, with no clone of the repository and no Python. The other way is to [run RS from a checkout](install.md).

**1. The file.** Paste it as a stack in Portainer, or save it as `compose.yaml` in an empty folder:

```yaml
name: rs-control

services:
  broker:
    image: ghcr.io/joaopn/rs-broker:v0.11.0
    container_name: rs-broker
    network_mode: host
    init: true
    restart: unless-stopped
    stop_grace_period: 30s
    environment:
      RS_DATA: &data /srv/research-sandbox  # the folder RS keeps its data in
      WEBUI_BIND: 127.0.0.1                 # one address of this machine
      WEBUI_PORT: 7777
      # The user and group that own the data folder, when they are not 1000:
      # RS_UID: 1001
      # RS_GID: 1001
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - {type: bind, source: *data, target: *data, bind: {create_host_path: true}}
```

Set `RS_DATA` to an absolute path. A folder that does not exist is made. To open RS from another machine, set `WEBUI_BIND` to this machine's address on that network. The other [settings](install.md) go under `environment:` too.

**2. The first start.** Deploy the stack, or run this in the folder:

```bash
docker compose up -d
```

The first start downloads about 2 GB. The browser UI answers when it has finished; `docker logs -f rs-broker` shows how far it is.

**3. The password.** Choose the master password, once:

```bash
docker exec -it rs-broker research broker passwd
```

In Portainer, open the console of the `rs-broker` container and type `research broker passwd`.

Then open `https://localhost:7777`, accept the self-signed certificate, and set the same master password in the browser. See [The browser UI](browser-ui.md).

## Updating

Change the version in the file's `image:` line and deploy it again. When the browser UI is back, press **Update** on each project (⚙ → Project). [After updating RS](after-updating.md) says what an Update does.

## What is different

- A command that these pages write as `python research.py …` is `docker exec -it rs-broker research …`.
- There is no certificate from Tailscale: `webui cert-tailscale` needs a checkout.
