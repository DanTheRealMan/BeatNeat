"""Refuse new MCP work after its package changes."""

from __future__ import annotations

import json
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError

from beatneat.automation.activity import ActivityRegistry
from beatneat.installation_guard import InstallationChangedError


def installation_tool_error(name: str, error: InstallationChangedError) -> ToolError:
    detail = {"status": 503, "error": error.code, "message": str(error)}
    return ToolError(f"Error executing tool {name}: {json.dumps(detail)}")


def track_read_only_tools(server: MCPServer, registry: ActivityRegistry) -> None:
    """Keep a playback-only connection fenced without loading the writer service."""
    manager: Any = server._tool_manager
    original = manager.call_tool

    async def tracked(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            with registry.track(name, transport="mcp"):
                return await original(name, arguments, *args, **kwargs)
        except InstallationChangedError as exc:
            raise installation_tool_error(name, exc) from exc
        except UnexpectedToolError as exc:
            if isinstance(exc.__cause__, InstallationChangedError):
                raise installation_tool_error(name, exc.__cause__) from exc
            raise

    manager.call_tool = tracked
