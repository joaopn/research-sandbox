---
title: Debugging
parent: User guide
nav_order: 16
---
# Debugging

### RS does not start

`python research.py start` prints the error and ends with a non-zero exit code. When that start made or restarted RS's container, the error is also the last line of `docker logs rs-broker`. Correct what it names, then run `start` again.

### MCP not reachable

A server under Services → MCP: run its Test on the MCP tab (or `python research.py mcp test <name>`), then check that its row in the wiring table is on for that project or box, and read the row's line if it shows one. `python research.py mcp wiring` shows the same from the host.

### "RS_DATA is not set"

`.env` has no `RS_DATA` line. Set it to the folder RS keeps its data in, an absolute path: `RS_DATA=${HOME}/.research-sandbox` is what `.env.example` ships.

### The project itself

```bash
python research.py project attach <proj>     # interactive byobu
docker logs rs-project-<proj>                # entrypoint output
docker exec rs-project-<proj> cat /tmp/dockerd.log    # inner daemon log
```

### A command in a project or box from the host

A `docker exec` that names no user runs as root in a project or a box. Root has its own home, without the agent's sign-in and settings, and the files it makes in `/workspace` belong to root. Name the user to work as the agent does: `research` in a project, `worker` in a box.

```bash
docker exec -it -u research rs-project-<proj> bash
docker exec -it -u research rs-project-<proj> docker exec -it -u worker rs-box-<box> bash
```

A project that was not updated since RS works this way still runs such a command as its user; naming the user is right there too.
