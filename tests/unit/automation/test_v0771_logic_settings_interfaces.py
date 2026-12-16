"""0.7.71 (part A): the new settings on every interface, and the retired one refused.

``settings.get`` / ``settings.update`` carry every ``UserSettings`` field, so the logic settings
need no new operation; this checks that the HTTP API, MCP and the generic call (``mp3-cleaner
automation call`` runs ``AutomationService.invoke``) read and write them against one real
service, and refuse 0.7.70's ``reviewer_decision_stale_holds`` naming its replacement.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.settings_profile import V0771A_PROFILE_FIELDS
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService

pytestmark = pytest.mark.allow_loopback

TOKEN = "logic-settings-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0771-interfaces")
    opened = AutomationService.open(seeded.app_paths)
    try:
        yield opened
    finally:
        opened.close()


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(call())


def test_every_interface_reads_and_writes_the_logic_settings(service: AutomationService) -> None:
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        current = client.get("/v1/settings", headers=HEADERS)
        assert current.status_code == 200
        assert set(current.json()) >= V0771A_PROFILE_FIELDS
        assert "reviewer_decision_stale_holds" not in current.json()
        assert current.json()["reviewer_decision_stale_route"] == "ordinary"
        assert current.json()["full_auto_store_graphic_cover"] == "keep_current"

        patched = client.patch(
            "/v1/settings",
            json={
                "changes": {
                    "full_auto_store_graphic_cover": "hold",
                    "artwork_discogs_single_countries": "uk,  Canada",
                }
            },
            headers=HEADERS,
        )
        assert patched.status_code == 200, patched.text
        assert patched.json()["full_auto_store_graphic_cover"] == "hold"
        assert patched.json()["artwork_discogs_single_countries"] == "uk, Canada"

        retired = client.patch(
            "/v1/settings",
            json={"changes": {"reviewer_decision_stale_holds": True}},
            headers=HEADERS,
        )
        assert retired.status_code == 400
        assert "reviewer_decision_stale_route" in retired.json()["detail"]
        invalid = client.patch(
            "/v1/settings",
            json={"changes": {"artwork_discogs_single_requests": 9}},
            headers=HEADERS,
        )
        assert invalid.status_code == 400

    server = create_mcp_server(service)
    updated = _mcp(
        server, "settings_update", {"changes": {"reviewer_decision_stale_route": "hold"}}
    )
    assert not updated.is_error, updated
    refused = _mcp(server, "settings_update", {"changes": {"reviewer_decision_stale_holds": False}})
    assert refused.is_error

    generic = service.invoke(
        "settings.update", {"changes": {"plex_merge_sync_album_splits": False}}
    )
    assert generic["plex_merge_sync_album_splits"] is False
    with pytest.raises(ValueError, match="reviewer_decision_stale_route"):
        service.invoke("settings.update", {"changes": {"reviewer_decision_stale_holds": True}})
    settings = service.invoke("settings.get", {})
    assert (
        settings["full_auto_store_graphic_cover"],
        settings["reviewer_decision_stale_route"],
        settings["plex_merge_sync_album_splits"],
    ) == ("hold", "hold", False)
