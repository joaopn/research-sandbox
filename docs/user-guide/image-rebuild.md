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
| `cli/rs_worker.py` | supervisor | Update |
| `container/supervisor/*` | supervisor | Update |
| `container/analysis/*` | supervisor (stages worker template) | Update |
| `agent/Dockerfile.supervisor` | supervisor | Update |
| `agent/Dockerfile.analysis-base` | analysis-base | Update (it replaces the worker image in the project's inner Docker) |
| `agent/Dockerfile.mcp-proxy` | mcp-proxy (research projects only) | Update |
| `agent/entrypoint.supervisor.sh` | supervisor | Update |
| `agent/entrypoint.worker.sh` | analysis-base | Update |

Rebuild command is the same in all cases:

```bash
python research.py start --rebuild
```
