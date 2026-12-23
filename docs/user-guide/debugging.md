---
title: Debugging
parent: User guide
nav_order: 16
---
# Debugging

### Worker mid-run

Inside the supervisor:

```bash
rs-worker tail <name> -f       # stream-json log live
rs-worker attach <name>        # byobu exec into the worker for poking around
rs-worker status <name>        # JSON: container + registry + log tail
```

The host can also browse `projects/<proj>/workspace/workers/<name>/work/` in the [data folder](on-disk.md#the-data-folder) directly — `outputs/`, `research_log.md`, `log.jsonl` are all plain files.

### Worker crashed

Container is `exited`, no `/workspace/DONE` sentinel. Look at the tail of `log.jsonl` — Claude Code's stream-json includes the assistant message that came right before the failure, and any error events. Re-spawn under a new name (`*_v2`) with an amended plan; the original name is now reserved.

### MCP not reachable

A server under Services → MCP: run its Test on the MCP tab (or `python research.py mcp test <name>`), then check that its row in the wiring table is on for that project, box or the research project's workers, and read the row's line if it shows one. `python research.py mcp wiring` shows the same from the host. A worker gets a ticked server only when the supervisor names it with `rs-worker spawn --mcps`.

A role service (websearcher, wrangler) in a research (legacy) project is reached through the project's MCP proxy:

```bash
# (supervisor) is the proxy config rendered correctly? (one route per worker service)
docker exec rs-project-<proj> cat /workspace/.orchestrator/mcp-proxy/config.json

# (supervisor) audit log — what does the proxy see?
docker exec rs-project-<proj> tail /workspace/.orchestrator/logs/mcp-proxy.jsonl
```

If the proxy isn't logging the request at all, the worker isn't reaching it (check `.mcp.json` URL). If the proxy logs a 404, the name is not a worker service of the project (`python research.py project worker list <proj>`).

### "RS_DATA is not set"

`.env` has no `RS_DATA` line. Set it to the folder RS keeps its data in, an absolute path: `RS_DATA=${HOME}/.research-sandbox` is what `.env.example` ships.

### Supervisor itself

```bash
python research.py project attach <proj>     # interactive byobu
docker logs rs-project-<proj>                # entrypoint output
docker exec rs-project-<proj> sudo cat /tmp/dockerd.log    # inner daemon log
```
