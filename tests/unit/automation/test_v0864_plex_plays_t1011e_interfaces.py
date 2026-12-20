"""0.8.64 (review T1011e): ``plex.plays.read`` writes the plays cache (Read all plays again may
drop stored plays), so its catalog entry says it writes, as other cache-writing operations do,
and its MCP tool is not read-only. ``plex.plays.status`` stays read-only.

A fake Plex server (no network) and a fresh sandbox.
"""

from __future__ import annotations

import asyncio

import pytest
from mcp import Client
from tests.unit.automation.test_v0864_plex_plays_operations import service  # noqa: F401

from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService


def test_the_read_says_it_writes_the_cache_and_the_status_reads_only() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    read, status = catalog["plex.plays.read"], catalog["plex.plays.status"]
    assert read.mutates_database and read.uses_network and not read.mutates_media
    assert not status.mutates_database and not status.uses_network


@pytest.mark.allow_loopback  # the in-process MCP client's event loop only
def test_the_mcp_read_tool_is_not_read_only(service: AutomationService) -> None:  # noqa: F811
    server = create_mcp_server(service)

    async def tools() -> dict[str, object]:
        async with Client(server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    found = asyncio.run(tools())
    read = found["plex_plays_read"].annotations  # type: ignore[attr-defined]
    status = found["plex_plays_status"].annotations  # type: ignore[attr-defined]
    assert read.read_only_hint is False and read.destructive_hint is True
    assert status.read_only_hint is True
