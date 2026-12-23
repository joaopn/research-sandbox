---
title: Debugging
parent: User guide
nav_order: 16
---
# Debugging

### MCP not reachable

A server under Services → MCP: run its Test on the MCP tab (or `python research.py mcp test <name>`), then check that its row in the wiring table is on for that project or box, and read the row's line if it shows one. `python research.py mcp wiring` shows the same from the host.

### "RS_DATA is not set"

`.env` has no `RS_DATA` line. Set it to the folder RS keeps its data in, an absolute path: `RS_DATA=${HOME}/.research-sandbox` is what `.env.example` ships.

### The project itself

```bash
python research.py project attach <proj>     # interactive byobu
docker logs rs-project-<proj>                # entrypoint output
docker exec rs-project-<proj> sudo cat /tmp/dockerd.log    # inner daemon log
```
