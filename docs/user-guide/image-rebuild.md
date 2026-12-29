---
title: Image rebuild rules
parent: User guide
nav_order: 21
---
# Image rebuild rules

Edits to `research.py` take effect at the next command (it runs on the host with your Python).

Edits to anything else of RS's code, `cli/` and `webui/` included, take effect after `python research.py start --rebuild`. After rebuilding, *existing* projects keep the version they have, across a stop and start too, until their **Update** (⚙ → Project, or `python research.py project update <name>`), which gives them a new container from the rebuilt images.

| Edited path | Rebuild | Reach existing projects |
|---|---|---|
| `container/project/inner-guard.sh`, `inner-fence.sh` | substrate-base | Update |
| `container/dev/*` | sandbox-dind, sandbox-box | Update |
| `container/researcher/rs-memory*` | sandbox-dind | Update |
| `container/track/*` | sandbox-dind, research-viewer | Update |
| `container/pi/*.ts`, `settings-heal.mjs` | pi's download | Update |
| `container/project/reader-*`, `code-server-*` | the Reader's or the editor's download | Update |
| `agent/entrypoint.sandbox-dind.sh` | sandbox-dind | Update |
| `agent/entrypoint.minimal.sh` | minimal | Update |
| `agent/entrypoint.sandbox-box.sh` | sandbox-box | Update |

Rebuild command is the same in all cases:

```bash
python research.py start --rebuild
```

It builds the images, then pulls again each [download](after-updating.md) that is stale. **Rebuild all** in the browser (Host → Software) does not bring an edit: it builds from the code RS was last rebuilt with.

## Building images without starting RS

```bash
python research.py images build                      # all 18
python research.py images build rs-broker rs-router  # only these
```

This builds and does nothing else: no container is started, restarted or updated, and no download is renewed. It covers the images Rebuild all leaves out: the router's (`rs-router`), the browser UI's (`rs-webui`), the runner's (`rs-search` and the four beside it) and that of RS's own container (`rs-broker`). It needs no `.env` and no data folder, so it also works on a fresh clone. After it builds `rs-broker`, the next `start` restarts RS's container. Build `rs-broker` too when you build an edited `rs-router`, `rs-mcpgw`, `rs-mcp-runner` or `rs-search` image: `start` builds these again from the code in `rs-broker`, so an image built without it is replaced. A changed router gets a new container at that `start`, which cuts the open connections of running projects once.

It uses the versions in `versions.env`. Versions you changed on this installation with **Refresh** are left out, so on an installation with such changes use `start --rebuild` for the images in the table above. `python research.py images list` prints the names; [Images](../architecture/Images.md) says what each is for.
