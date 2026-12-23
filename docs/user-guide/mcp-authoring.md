---
title: Authoring an MCP server
parent: User guide
nav_order: 15
---
# Authoring an MCP server

## An image RS runs (Services → MCP)

A server RS runs from a container image (Add server → a server RS runs) is reached by the MCP gateway at `http://rs-mcpsrv-<name>:<port><path>`. Its image's contract:

1. **Serve streamable HTTP** (JSON-RPC over POST) on the port and path you give at Add (default path `/mcp`), listening on all addresses of the container.
2. **Accept its own container name as `Host`.** Requests arrive with `Host: rs-mcpsrv-<name>:<port>`; a server with DNS-rebinding protection lists that value (for the Python SDK, `mcp.settings.transport_security.allowed_hosts`).
3. **Read its settings from the environment.** Each setting is an environment value, read literally (no `$` expansion). A secret that only works on the command line or from a file is not supported.
4. **Work without extra privileges.** The container runs with every capability dropped, no privilege escalation, no published port and no host folder of your choosing. A data folder you name at Add is kept across restarts, in a Docker volume or in the folder the operator set for MCP servers ([The services' data in a folder](on-disk.md#the-services-data-in-a-folder)). Either way it starts with what your image has at that path, with its owners.
5. **Expect a narrow way out.** It reaches ports 80 and 443 on the internet and DNS; any other host and port only when you name it as a destination (`host:port`).

From the host:

```bash
printf '%s\n' "$API_KEY" | python research.py mcp add myserver --image ghcr.io/owner/server:1.2 \
    --port 8080 --path /mcp --setting LIBRARY_ID=123 --secret-stdin API_KEY \
    --destination db.lab.example:5432
```

## A package RS runs (Services → MCP)

A server RS runs from an npm or PyPI package is installed once at one exact version and run by RS behind its own bridge. The package's contract:

1. **Install a command that speaks MCP over stdio.** RS runs the command you name (with your arguments) and talks JSON-RPC to it on its standard input and output; anything the server prints for people goes to its standard error, which is what Logs shows.
2. **Read its settings from the environment.** Each setting is an environment value, read literally. A secret that only works on the command line or from a file is not supported.
3. **Need nothing at install time but the package itself.** The install gets no setting and no secret; a package whose install needs a key cannot be run.
4. **Fetch nothing when it starts.** Everything it needs must be installed with the package: a start runs offline as far as the package is concerned (its own calls to its service go out on ports 80 and 443, or to a destination you name).
5. **Expect a process per session.** Each MCP session gets its own process, started on its first call and ended with the session or after ten idle minutes; keep state that must outlive a session in the data folder.

From the host:

```bash
printf '%s\n' "$ZOTERO_API_KEY" | python research.py mcp add zotero \
    --package pypi:zotero-mcp-server==0.9.0 --command zotero-mcp --arg serve \
    --setting ZOTERO_LIBRARY_ID=123 --setting ZOTERO_LIBRARY_TYPE=user \
    --setting ZOTERO_LOCAL=false --secret-stdin ZOTERO_API_KEY
```

An argument that starts with `-` is written `--arg=--flag`.

## A server at an address (Services → MCP)

A server that already runs somewhere (on this machine, on the LAN or on the internet) is added by its address (Add server → an address). The MCP gateway calls it from its own container beside the router, never from inside a project. Its contract:

1. **Serve streamable HTTP** (JSON-RPC over POST) at the address you give, `http://` or `https://`, path included (`https://mcp.example.org/mcp`).
2. **Accept its own address as `Host`.** The gateway sends the host and port of the address you gave; a server with DNS-rebinding protection lists that value.
3. **Take its credential as a request header.** A header you give at Add (an API key, `Authorization: Bearer …`) is kept on the host and added by the gateway to every call; it is never shown again and never reaches a project.

From the host:

```bash
printf '%s\n' "Bearer $API_TOKEN" | python research.py mcp add api \
    --url https://mcp.example.org/mcp --header-stdin Authorization
python research.py mcp test api
```

Then tick it for what should use it on the MCP tab, or `python research.py mcp wire myproj --set api` (`--box NAME` for a box). A server is reached only by what it is ticked for; mark it **Add to new projects** there and the New Project window opens with it ticked.

RS no longer has the older host list of MCP servers (that list had its own `research mcp add` and `research project mcp allow`; today's `research mcp add` adds to the list under Services → MCP); see [Updating from the older MCP list](capabilities.md#updating-from-the-older-mcp-list).
