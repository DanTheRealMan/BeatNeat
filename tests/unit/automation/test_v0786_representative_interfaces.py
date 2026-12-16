"""0.7.86: representative covers and the cover-upgrade path on every interface.

``artwork.discover_representative`` (HTTP ``POST /v1/artwork/discover-representative``, MCP
``artwork_discover_representative``), ``artwork.cover_upgrades.list`` / ``.check`` (``POST
/v1/artwork/cover-upgrades/list`` / ``check``, MCP ``artwork_cover_upgrades_list`` / ``_check``),
``automation call``, and ``artwork.cover_only.preview``'s ``representative_kind`` and
``allow_small``. The service is a mock here; the behaviour is tested in
test_v0786_representative_covers.py and test_v0786_cover_size_rule.py.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.cli import build_parser

_HEADERS = {"Authorization": "Bearer test-token"}
_TEXTS = {"title": "Wedding March", "album": "Wedding March, Processional"}


def _service() -> Any:
    service = Mock(spec=AutomationService)
    service.discover_representative_artwork.return_value = {"representative": True}
    service.list_cover_upgrades.return_value = {"entries": [], "count": 0}
    service.check_cover_upgrades.return_value = {"items": [], "checked": 0}
    service.preview_cover_only.return_value = {"confirmation_id": "c" * 64}
    return service


def test_the_catalog_declares_the_operations_read_only() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    discover = catalog["artwork.discover_representative"]
    listing = catalog["artwork.cover_upgrades.list"]
    check = catalog["artwork.cover_upgrades.check"]
    for capability in (discover, listing, check):
        assert not (capability.mutates_media or capability.mutates_database)
        assert capability.confirmation == "none"
    assert discover.uses_network and check.uses_network and not listing.uses_network
    assert "representative: true" in discover.summary
    assert "cover_marker" in listing.summary


def test_the_capabilities_name_the_new_settings_and_operations() -> None:
    service = AutomationService.__new__(AutomationService)
    document = AutomationService.capabilities(service)
    names = {item["name"] for item in document["operations"]}
    assert {
        "artwork.discover_representative",
        "artwork.cover_upgrades.list",
        "artwork.cover_upgrades.check",
    } <= names


@pytest.mark.allow_loopback
def test_http_forwards_the_discovery_and_the_upgrade_path() -> None:
    service = _service()
    client = TestClient(create_api_app(service, api_token="test-token"))

    found = client.post(
        "/v1/artwork/discover-representative",
        json={"path": "track.mp3", "reviewer_values": _TEXTS, "kinds": ["keyword_image"]},
        headers=_HEADERS,
    )
    assert found.status_code == 200
    call = service.discover_representative_artwork.call_args
    assert call.args == (Path("track.mp3"),)
    assert call.kwargs == {
        "reviewer_values": _TEXTS,
        "kinds": ["keyword_image"],
        "generated_text": None,  # 0.7.90 (part B)
        "keywords": None,  # 0.7.96 (part B)
        "content_class": None,
    }
    texts_only = client.post(
        "/v1/artwork/discover-representative",
        json={"reviewer_values": {"artist": "Justin Webb"}},
        headers=_HEADERS,
    )
    assert texts_only.status_code == 200
    assert service.discover_representative_artwork.call_args.args == (None,)
    assert (
        client.post("/v1/artwork/discover-representative", json={}, headers=_HEADERS).status_code
        == 400
    )
    assert (
        client.post(
            "/v1/artwork/discover-representative",
            json={"path": "track.mp3", "kinds": ["poster"]},
            headers=_HEADERS,
        ).status_code
        == 422
    )
    listed = client.post("/v1/artwork/cover-upgrades/list", json={"limit": 10}, headers=_HEADERS)
    assert listed.status_code == 200
    assert service.list_cover_upgrades.call_args.kwargs == {"limit": 10}
    checked = client.post(
        "/v1/artwork/cover-upgrades/check",
        json={"paths": ["a.mp3"], "limit": 3},
        headers=_HEADERS,
    )
    assert checked.status_code == 200
    assert service.check_cover_upgrades.call_args.args == ([Path("a.mp3")],)
    assert (
        client.post(
            "/v1/artwork/cover-upgrades/check", json={"limit": 65}, headers=_HEADERS
        ).status_code
        == 422
    )
    preview = client.post(
        "/v1/artwork/cover-only/preview",
        json={
            "path": "track.mp3",
            "image_url": "mp3gen:text-cover/v1/x",
            "sha256": "a" * 64,
            "representative_kind": "generated_text_cover",
            "allow_small": True,
        },
        headers=_HEADERS,
    )
    assert preview.status_code == 200
    kwargs = service.preview_cover_only.call_args.kwargs
    assert kwargs["representative_kind"] == "generated_text_cover"
    assert kwargs["allow_small"] is True
    poster = client.post(
        "/v1/artwork/discover-representative",
        json={"path": "track.mp3", "kinds": ["show_poster", "artist_album"]},
        headers=_HEADERS,
    )
    assert poster.status_code == 200
    assert service.discover_representative_artwork.call_args.kwargs["kinds"] == [
        "show_poster",
        "artist_album",
    ]
    preview = client.post(
        "/v1/artwork/cover-only/preview",
        json={
            "path": "track.mp3",
            "provider_key": "wikimedia",
            "image_id": 7,
            "sha256": "d" * 64,
            "representative_kind": "show_poster",
        },
        headers=_HEADERS,
    )
    assert preview.status_code == 200
    assert service.preview_cover_only.call_args.kwargs["representative_kind"] == "show_poster"


@pytest.mark.allow_loopback
def test_mcp_reaches_the_new_tools() -> None:
    service = _service()
    server = create_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as mcp:
            await mcp.call_tool(
                "artwork_discover_representative",
                {"path": "track.mp3", "reviewer_values": _TEXTS, "kinds": ["show_poster"]},
            )
            await mcp.call_tool("artwork_cover_upgrades_list", {"limit": 5})
            await mcp.call_tool("artwork_cover_upgrades_check", {"paths": ["a.mp3"]})
            await mcp.call_tool(
                "artwork_cover_only_preview",
                {
                    "path": "track.mp3",
                    "provider_key": "wikimedia",
                    "image_id": 7,
                    "representative_kind": "keyword_image",
                    "allow_small": True,
                },
            )

    asyncio.run(exercise())
    assert service.discover_representative_artwork.call_args.kwargs["reviewer_values"] == _TEXTS
    assert service.discover_representative_artwork.call_args.kwargs["kinds"] == ["show_poster"]
    assert service.list_cover_upgrades.call_args.kwargs == {"limit": 5}
    assert service.check_cover_upgrades.call_args.args == ([Path("a.mp3")],)
    assert service.check_cover_upgrades.call_args.kwargs == {"limit": 32}
    preview = service.preview_cover_only.call_args.kwargs
    assert preview["representative_kind"] == "keyword_image" and preview["allow_small"] is True


def test_the_generic_call_and_the_terminal_reach_them(tmp_path: Path) -> None:
    calls: list[tuple[str, Any, dict[str, Any]]] = []

    class _Service(AutomationService):
        def __init__(self) -> None:  # no database: only the dispatch is exercised
            self.writer_readiness = None

        def discover_representative_artwork(
            self, path: Any = None, **kwargs: Any
        ) -> dict[str, Any]:
            calls.append(("discover", path, kwargs))
            return {}

        def list_cover_upgrades(self, paths: Any = None, **kwargs: Any) -> dict[str, Any]:
            calls.append(("list", paths, kwargs))
            return {}

        def check_cover_upgrades(self, paths: Any = None, **kwargs: Any) -> dict[str, Any]:
            calls.append(("check", paths, kwargs))
            return {}

    service = _Service()
    track = tmp_path / "track.mp3"
    service.invoke(
        "artwork.discover_representative",
        {"path": str(track), "reviewer_values": _TEXTS, "kinds": ["show_poster"]},
    )
    service.invoke("artwork.discover_representative", {"reviewer_values": _TEXTS})
    service.invoke("artwork.cover_upgrades.list", {"limit": 7})
    service.invoke("artwork.cover_upgrades.check", {"paths": [str(track)]})

    assert calls[0][0] == "discover" and calls[0][1] == track.absolute()
    assert calls[0][2] == {
        "reviewer_values": _TEXTS,
        "kinds": ["show_poster"],
        "generated_text": None,  # 0.7.90 (part B)
        "keywords": None,  # 0.7.96 (part B)
        "content_class": None,
    }
    assert calls[1][1] is None
    assert calls[2] == ("list", None, {"limit": 7})
    assert calls[3][0] == "check" and calls[3][2] == {"limit": 32}
    parsed = build_parser().parse_args(
        ["automation", "call", "artwork.discover_representative", "--input", "{}"]
    )
    assert parsed.automation_command == "call"
