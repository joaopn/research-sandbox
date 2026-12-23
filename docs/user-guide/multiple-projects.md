---
title: Multiple projects
parent: User guide
nav_order: 18
---
# Multiple projects

Projects are fully independent. They share:
- Supervisor / worker / proxy *images* (built once per `research.py start`)
- The router (`rs-router`) and `rs-sandbox` network
- The MCP servers under Services → MCP and their shared gateway

They don't share:
- Networks (each project has its own `rs-net-<proj>`)
- Workspaces (each in `projects/<proj>/` of the [data folder](on-disk.md#the-data-folder))
- Credentials (each does its own OAuth)
- MCP wiring (each project, box and research project's workers is ticked for its own servers)

You can run as many concurrent projects as your host can handle. SSH ports are auto-assigned.
