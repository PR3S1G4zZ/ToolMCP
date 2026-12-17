"""Minimal template for adding a new domain-specific MCPServer to ToolMCP.

Steps to create a new server:
1. Copy `src/toolmcp/servers/_template/` to `src/toolmcp/servers/<your_server>/`.
2. Reuse `toolmcp.shared` helpers (RunStore, security, web, office, export).
3. Register the CLI entrypoint under `[project.scripts]` in `pyproject.toml`.
4. Add a handshake + functional test in `tests/`.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

from mcp.server.mcpserver import MCPServer

from toolmcp.shared.run_store import RunStore

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stderr,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def create_server(store: RunStore | None = None) -> MCPServer:
    """Create and configure a new ToolMCP MCPServer instance."""
    run_store = store or RunStore()
    mcp = MCPServer("toolmcp-template")

    @mcp.tool()
    def health_check() -> dict[str, Any]:
        """Verify server availability and active ToolMCP data directory."""
        return {
            "status": "ok",
            "data_dir": str(run_store.base_dir),
        }

    return mcp


def main() -> None:
    """Run the MCP server over stdio."""
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
