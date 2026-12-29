---
title: Install without a checkout
parent: User guide
nav_order: 4.5
---
# Install without a checkout

On a machine with [Docker](prerequisites.md), one compose file installs RS from its published images, with no clone of the repository and no Python. The images are for 64-bit Intel and AMD machines (amd64) only. The other way is to [run RS from a checkout](install.md).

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

Set `RS_DATA` to an absolute path. A folder that does not exist is made. To open RS from another machine, set `WEBUI_BIND` to this machine's address on that network. The other [settings](install.md) go under `environment:` too. A folder outside the data folder that one of them names also needs a line under `volumes:`, with the same path on both sides, such as `- /mnt/disk/rs-cache:/mnt/disk/rs-cache`.

**2. The first start.** Deploy the stack, or run this in the folder:

```bash
docker compose up -d
```

The first start takes about 20 minutes and downloads about 2 GB of images. The browser UI answers when it has finished, though `rs-broker` reads "healthy" before that; `docker logs -f rs-broker` shows how far it is.

**3. The password.** Choose the master password, once:

```bash
docker exec -it rs-broker research broker passwd
```

In Portainer, open the console of the `rs-broker` container and type `research broker passwd`.

Then open `https://localhost:7777`, accept the self-signed certificate, and set the same master password in the browser. See [The browser UI](browser-ui.md).

## Updating

Change the version in the file's `image:` line and deploy it again. This ends the jobs RS is running, such as a create, an Update or a review, so wait until they have finished. When the browser UI is back, press **Pull** on each row under Host → Software that reads "stale — re-pull", then **Update** on each project (⚙ → General). [After updating RS](after-updating.md) says what an Update does.

## What is different

- A command that these pages write as `python research.py …` is `docker exec -it rs-broker research …`, except after a changed setting: deploy the file again instead of running `start`.
- `docker exec -it rs-broker research stop` leaves RS's own container running. Stop it too, with `docker stop rs-broker`.
- There is no certificate from Tailscale: `webui cert-tailscale` needs a checkout.
