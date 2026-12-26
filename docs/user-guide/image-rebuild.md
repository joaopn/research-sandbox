---
title: Image rebuild rules
parent: User guide
nav_order: 21
---
# Image rebuild rules

Edits to `research.py` take effect immediately (it runs on the host with your Python).

Edits to anything in `cli/`, `container/`, or `agent/` require an image rebuild. After rebuilding, *existing* projects keep the version they have, across a stop and start too, until their **Update** (⚙ → Project, or `python research.py project update <name>`), which gives them a new container from the rebuilt images.

| Edited path | Rebuild | Reach existing projects |
|---|---|---|
| `container/supervisor/inner-guard.sh`, `inner-fence.sh` | substrate-base | Update |
| `container/dev/*` | sandbox-dind, sandbox-box | Update |
| `container/researcher/rs-memory*` | sandbox-dind | Update |
| `container/track/*` | sandbox-dind, research-viewer | Update |
| `container/pi/*.ts`, `settings-heal.mjs` | pi's download | Update |
| `container/supervisor/reader-*`, `code-server-*` | the Reader's or the editor's download | Update |
| `agent/entrypoint.sandbox-dind.sh` | sandbox-dind | Update |
| `agent/entrypoint.minimal.sh` | minimal | Update |
| `agent/entrypoint.sandbox-box.sh` | sandbox-box | Update |

Rebuild command is the same in all cases:

```bash
python research.py start --rebuild
```

It builds the images, then pulls again each [download](after-updating.md) that is stale.
