"""0.7.70 (part B): the cover-only write and the values discovery on every interface.

``artwork.cover_only.preview`` / ``.execute`` (HTTP ``POST /v1/artwork/cover-only/preview`` and
``/execute``, MCP ``artwork_cover_only_preview`` / ``_execute``, ``automation call``) and
``artwork.discover`` with ``reviewer_values`` (HTTP, MCP, terminal). The service is a mock here;
the behaviour is tested in test_v0770_cover_only_writes.py.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService

_VALUES = {"album": "Values Album", "album_artist": "Values Artist", "date": "1964"}
_HEADERS = {"Authorization": "Bearer test-token"}


def _service() -> Any:
    service = Mock(spec=AutomationService)
    service.preview_cover_only.return_value = {"confirmation_id": "c" * 64, "cover_only": True}
    service.execute_cover_only.return_value = {"cover_only": True, "receipts": []}
    service.discover_artwork.return_value = {"candidates": [], "context_id": "reviewer-values:x"}
    return service


def test_the_catalog_declares_the_cover_only_operations() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    preview = catalog["artwork.cover_only.preview"]
    execute = catalog["artwork.cover_only.execute"]

    assert not (preview.mutates_media or preview.mutates_database) and preview.uses_network
    assert execute.mutates_media and execute.mutates_database
    assert execute.confirmation == "artwork_plan_id"
    assert "reviewer_values" in catalog["artwork.discover"].summary
    assert "reviewer_values" in catalog["artwork.discover_many"].summary


@pytest.mark.allow_loopback
def test_http_forwards_the_cover_only_preview_and_execute() -> None:
    service = _service()
    client = TestClient(create_api_app(service, api_token="test-token"))

    preview = client.post(
        "/v1/artwork/cover-only/preview",
        json={
            "path": "track.mp3",
            "provider_key": "coverartarchive",
            "image_id": 7,
            "reviewer_values": _VALUES,
            "scope": "cohort",
        },
        headers=_HEADERS,
    )
    assert preview.status_code == 200
    kwargs = service.preview_cover_only.call_args.kwargs
    assert (kwargs["provider_key"], kwargs["image_id"], kwargs["scope"]) == (
        "coverartarchive",
        7,
        "cohort",
    )
    assert kwargs["reviewer_values"] == _VALUES
    # The preview takes no confirmation; an unknown field is refused.
    refused = client.post(
        "/v1/artwork/cover-only/preview",
        json={"path": "track.mp3", "sha256": "a" * 64, "confirmation_id": "x"},
        headers=_HEADERS,
    )
    assert refused.status_code == 422
    missing = client.post(
        "/v1/artwork/cover-only/execute", json={"path": "track.mp3"}, headers=_HEADERS
    )
    assert missing.status_code == 400
    executed = client.post(
        "/v1/artwork/cover-only/execute",
        json={"path": "track.mp3", "confirmation_id": "c" * 64, "synchronize_plex": False},
        headers=_HEADERS,
    )
    assert executed.status_code == 200
    assert service.execute_cover_only.call_args.kwargs == {
        "confirmation_id": "c" * 64,
        "synchronize_plex": False,
    }
    service.preview_cover_only.side_effect = ValueError("Name the cover.")
    assert (
        client.post(
            "/v1/artwork/cover-only/preview", json={"path": "track.mp3"}, headers=_HEADERS
        ).status_code
        == 400
    )


@pytest.mark.allow_loopback
def test_http_discovers_reviewer_values_instead_of_a_candidate() -> None:
    service = _service()
    client = TestClient(create_api_app(service, api_token="test-token"))

    response = client.post(
        "/v1/artwork/discover",
        json={"path": "track.mp3", "reviewer_values": _VALUES},
        headers=_HEADERS,
    )
    assert response.status_code == 200
    call = service.discover_artwork.call_args
    assert call.args[1] is None and call.kwargs["reviewer_values"] == _VALUES
    neither = client.post("/v1/artwork/discover", json={"path": "track.mp3"}, headers=_HEADERS)
    assert neither.status_code == 400
    bad_date = client.post(
        "/v1/artwork/discover",
        json={"path": "track.mp3", "reviewer_values": {"album": "A", "date": "64"}},
        headers=_HEADERS,
    )
    assert bad_date.status_code == 422


@pytest.mark.allow_loopback
def test_mcp_reaches_the_cover_only_tools_and_the_values_discovery() -> None:
    service = _service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool(
                "artwork_cover_only_preview",
                {"path": "track.mp3", "image_url": "https://i.discogs.com/x.jpeg"},
            )
            await mcp.call_tool(
                "artwork_cover_only_execute",
                {"path": "track.mp3", "confirmation_id": "c" * 64},
            )
            await mcp.call_tool(
                "artwork_discover", {"path": "track.mp3", "reviewer_values": _VALUES}
            )

    asyncio.run(exercise())
    preview = service.preview_cover_only.call_args
    assert preview.args == (Path("track.mp3"),)
    assert preview.kwargs["image_url"] == "https://i.discogs.com/x.jpeg"
    assert preview.kwargs["scope"] == "exact"
    assert service.execute_cover_only.call_args.kwargs["synchronize_plex"] is True
    assert service.discover_artwork.call_args.kwargs["reviewer_values"] == _VALUES


def test_the_generic_call_reads_the_cover_only_arguments(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class _Service(AutomationService):
        def __init__(self) -> None:  # no database: only the dispatch is exercised
            self.writer_readiness = None

        def preview_cover_only(self, path: Path, **kwargs: Any) -> dict[str, Any]:
            calls.append(("preview", {"path": path, **kwargs}))
            return {}

        def execute_cover_only(self, path: Path, **kwargs: Any) -> dict[str, Any]:
            calls.append(("execute", {"path": path, **kwargs}))
            return {}

    service = _Service()
    track = tmp_path / "track.mp3"
    service.invoke(
        "artwork.cover_only.preview",
        {"path": str(track), "sha256": "a" * 64, "reviewer_values": _VALUES},
    )
    service.invoke("artwork.cover_only.execute", {"path": str(track), "confirmation_id": "c" * 64})
    with pytest.raises(ValueError, match="confirmation_id"):
        service.invoke("artwork.cover_only.execute", {"path": str(track)})

    (preview_name, preview), (execute_name, execute) = calls
    assert preview_name == "preview" and preview["sha256"] == "a" * 64
    assert preview["reviewer_values"] == _VALUES and preview["scope"] is None
    assert execute_name == "execute" and execute["synchronize_plex"] is True
    assert json.loads(json.dumps(execute["confirmation_id"])) == "c" * 64
