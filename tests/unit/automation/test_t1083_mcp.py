"""Only the current names work for both discovery and direct calls."""

import asyncio
import json
from unittest.mock import Mock

import pytest
from mcp import Client, MCPError

from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.playback_bridge import TOOLS, handle_message, run_tool
from beatneat.automation.playback_server import create_playback_mcp_server
from beatneat.automation.service import AutomationService


@pytest.mark.allow_loopback
def test_retired_addresses_receive_the_standard_unknown_resource_error() -> None:
    service = Mock(spec=AutomationService)
    service.system_status.return_value = {"status": "ok"}
    service.capabilities.return_value = {"capabilities": "ok"}

    async def exercise() -> None:
        async with Client(create_mcp_server(service)) as client:
            assert client.server_info.name == "beatneat"
            assert {str(item.uri) for item in (await client.list_resources()).resources} == {
                "beatneat://status",
                "beatneat://capabilities",
            }
            for key in ("status", "capabilities"):
                result = await client.read_resource(f"beatneat://{key}")
                assert json.loads(result.contents[0].text) == {key: "ok"}
                with pytest.raises(MCPError) as unknown:
                    await client.read_resource(f"unknown://{key}")
                with pytest.raises(MCPError) as retired:
                    await client.read_resource(f"mp3-cleaner://{key}")
                assert retired.value.error.code == unknown.value.error.code
            service.system_status.assert_called_once()
            service.capabilities.assert_called_once()
        async with Client(create_playback_mcp_server(Mock())) as client:
            assert client.server_info.name == "beatneat-playback"

    asyncio.run(exercise())


def test_bridge_only_advertises_current_name_and_preserves_read_only_dispatch() -> None:
    client = Mock()
    names = [item["name"] for item in TOOLS]
    assert names.count("beatneat_readiness") == 1
    assert "mp3_cleaner_readiness" not in names
    response = handle_message(client, {"id": 1, "method": "initialize"})
    assert response["result"]["serverInfo"]["name"] == "beatneat-playback-bridge"
    with pytest.raises(ValueError, match="method"):
        run_tool(client, "beatneat_readiness", {"method": "POST"})
    client.call.assert_not_called()
    run_tool(client, "beatneat_readiness", {})
    with pytest.raises(ValueError, match="Unknown tool"):
        run_tool(client, "mp3_cleaner_readiness", {})
    client.call.assert_called_once_with("GET", "/v1/status/busy")
