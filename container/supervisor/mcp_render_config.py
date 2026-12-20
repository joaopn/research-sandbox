"""mcp_render_config — translate the project's worker services (role-MCP
registry) into the proxy's config.json, then exit. Called by mcp-reload at
every boot of a research (legacy) project and after `research project worker
enable/disable`.

Stdlib only. Reads:
    /workspace/.orchestrator/role-mcps.json
        — the per-project role-MCP registry (object keyed by role name,
          values {ip, port, image, ...}). Each entry becomes a proxy route
          so a worker calling `mcp-proxy:8888/<role>/mcp` reaches the
          role-MCP container at the role's pinned inner-bridge IP.
        Lives inside the workspace (a directory bind-mount) so atomic-
        rename writes by research.py on the host are visible to the
        supervisor immediately.

Writes:
    /workspace/.orchestrator/mcp-proxy/config.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROLE_MCPS = Path(os.environ.get(
    "ROLE_MCPS", "/workspace/.orchestrator/role-mcps.json",
))
OUT = Path(os.environ.get(
    "MCP_PROXY_CONFIG_OUT",
    "/workspace/.orchestrator/mcp-proxy/config.json",
))


def _load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        print(f"warning: {path} invalid JSON ({e}); treating as empty",
              file=sys.stderr)
        return None


def render() -> int:
    cfg: dict = {}

    # ---- role-MCPs (project-internal orchestration containers) ----
    role_entries = _load_json(ROLE_MCPS) or {}
    if not isinstance(role_entries, dict):
        print(f"warning: {ROLE_MCPS} root must be an object; ignoring",
              file=sys.stderr)
        role_entries = {}
    for name, e in role_entries.items():
        if not isinstance(name, str) or not isinstance(e, dict):
            continue
        ip = e.get("ip")
        port = e.get("port")
        if not isinstance(ip, str) or not isinstance(port, int):
            continue
        cfg[name] = {"ip": ip, "port": port}

    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, sort_keys=True) + "\n")
    tmp.replace(OUT)
    print(f"mcp-proxy config: {len(cfg)} route(s) -> {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(render())
