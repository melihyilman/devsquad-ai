"""Optional Model Context Protocol (MCP) adapter kept distinct from native function tools (Section 5)."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool


class OptionalMCPToolBridge:
    """Loads read-only external MCP server tools when `langchain-mcp-adapters` is installed and configured."""

    def __init__(self, server_configs: dict[str, dict[str, Any]] | None = None) -> None:
        self.server_configs = server_configs or {}

    async def load_read_only_tools(self, allowed_tool_names: set[str] | None = None) -> list[BaseTool]:
        if not self.server_configs:
            return []
        try:
            from langchain_mcp_adapters.client import MultiServerMCPClient
        except ImportError:
            return []

        client = MultiServerMCPClient(self.server_configs)
        tools: list[BaseTool] = await client.get_tools()
        if allowed_tool_names is not None:
            return [t for t in tools if t.name in allowed_tool_names]
        return tools
