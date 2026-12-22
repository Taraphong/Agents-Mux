"""Model Context Protocol (MCP) client support.

The package is split so the settings layer can import ``core.mcp.config``
without loading the network, subprocess or settings modules:

* ``config`` validates and normalizes server configuration and masks secrets.
* ``protocol`` holds JSON-RPC envelopes and result normalization.
* ``client`` speaks stdio and Streamable HTTP to one server.
* ``manager`` owns connections, tool discovery, caching and call dispatch.

Import the manager or facade directly when needed so ``core.settings`` can use
``core.mcp.config`` without creating an import cycle.
"""

from typing import Any


def __getattr__(name: str) -> Any:
    """Load the shared manager lazily when a caller asks for it."""
    if name == "mcp_manager":
        from core.mcp.manager import mcp_manager

        return mcp_manager
    raise AttributeError(name)


__all__ = ["mcp_manager"]
