"""The two reads the Assistant added to the catalogue: the Library search text of
``library.inventory.list`` and ``library.albums.list``, through every interface. The UAT sandbox
only."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

pytestmark = pytest.mark.allow_loopback

TOKEN = "assistant-reads-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-Assistant-reads")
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


def _text(result: Any) -> str:
    return "".join(getattr(item, "text", "") for item in result.content)


def _add_tracks(service: AutomationService, rows: list[dict[str, Any]]) -> None:
    """Copies of the seeded row with other tags (database rows only; no media is written)."""

    with service.session_factory() as session:
        template = session.query(InventoryRecordModel).one()
        root = Path(template.path).parent
        for index, values in enumerate(rows):
            copy = InventoryRecordModel(
                **{
                    column.name: getattr(template, column.name)
                    for column in InventoryRecordModel.__table__.columns
                    if column.name != "id"
                }
            )
            name = f"Added {index}.mp3"
            copy.path = str(root / name)
            copy.normalized_path = normalize_path(copy.path)
            copy.filename = name
            copy.current_fingerprint_id = None
            for key, value in values.items():
                setattr(copy, key, value)
            if "genre" in values and "genres" not in values:
                # 0.8.36 part LM: the template's genres belong to its own genre.
                copy.genres = None
            session.add(copy)
        session.commit()


def test_the_inventory_search_text_filters_every_interface(service: AutomationService) -> None:
    _add_tracks(service, [{"title": "Other Song", "album": "Elsewhere", "artist": "Band"}])

    generic = service.invoke("library.inventory.list", {"text": "elsewhere"})
    assert generic["total"] == 1 and generic["items"][0]["title"] == "Other Song"
    assert generic["text"] == "elsewhere"
    assert service.invoke("library.inventory.list", {})["total"] == 2
    with pytest.raises(ValueError):
        service.invoke("library.inventory.list", {"text": "x" * 201})
    with pytest.raises(ValueError):
        service.invoke("library.inventory.list", {"text": 5})

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        found = client.get("/v1/library/inventory", params={"text": "synthetic"}, headers=HEADERS)
        assert found.status_code == 200, found.text
        assert found.json()["total"] == 1
        assert client.get(
            "/v1/library/inventory", params={"text": "x" * 201}, headers=HEADERS
        ).status_code in {400, 422}

    server = create_mcp_server(service)
    result = _mcp(server, "library_list_inventory", {"text": "elsewhere"})
    assert not result.is_error
    assert '"Other Song"' in _text(result)


def test_inventory_views_facets_and_needs_use_the_same_contract(service: AutomationService) -> None:
    _add_tracks(
        service,
        [
            {"title": "No cover track", "genre": "City Pop", "year": 2002, "artwork_count": 0},
            {"title": "Cover track", "genre": "City Pop", "year": 2002, "artwork_count": 1},
        ],
    )
    filters = {
        "view": "no_cover",
        "quality": "lossy",
        "genre": "city pop",
        "year": 2002,
        "include_needs": True,
        "include_view_counts": True,
    }
    generic = service.invoke("library.inventory.list", filters)
    assert generic["total"] == 1
    assert generic["items"][0]["title"] == "No cover track"
    assert generic["items"][0]["needs"] == ["no_cover"]
    # A view counts within the filters that are on: both songs of this genre and year.
    assert generic["view_counts"]["all"] == 2
    assert generic["recent_changes_days"] == 30
    assert generic["recent_changes_include_outside"] is False
    with pytest.raises(ValueError, match='"year" must be a whole number'):
        service.invoke("library.inventory.list", {"year": True})

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        result = client.get("/v1/library/inventory", params=filters, headers=HEADERS)
        assert result.status_code == 200, result.text
        assert result.json() == generic
    result = _mcp(create_mcp_server(service), "library_list_inventory", filters)
    assert not result.is_error
    assert '"No cover track"' in _text(result)

    no_cache = service.invoke("library.inventory.list", {"plex": "played"})
    assert no_cache["total"] == 0
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        typed = client.get("/v1/library/inventory", params={"plex": "played"}, headers=HEADERS)
        assert typed.status_code == 200 and typed.json() == no_cache
    result = _mcp(create_mcp_server(service), "library_list_inventory", {"plex": "played"})
    assert not result.is_error and '"total":0' in _text(result).replace(" ", "")


def test_advanced_inventory_needs_share_the_transport_contract(
    service: AutomationService, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.config import AppPaths

    _add_tracks(
        service,
        [
            {"album": "Example Album", "track_number": 1, "track_total": 2},
            {"album": "Example Album", "track_number": 1, "track_total": 2},
        ],
    )
    with service.session_factory() as session:
        fingerprints = IdentificationWorkRepository(session)
        for row in session.query(InventoryRecordModel).filter_by(album="Example Album"):
            fingerprints.attach_fingerprint(
                inventory_record_id=row.id,
                fingerprint_payload="synthetic-transport-pair",
                duration_seconds=123,
                generated_at=datetime.now(UTC),
            )
        session.commit()

    filters = {
        "need": "similar_audio",
        "include_needs": True,
        "recent_changes_include_outside": True,
    }
    expected = service.invoke("library.inventory.list", filters)
    assert expected["total"] == 2
    assert expected["recent_changes_include_outside"] is True
    for item in expected["items"]:
        assert set(item["needs"]) >= {"similar_audio", "incomplete_album"}
        assert item["similar_tracks"] == 1
    assert "similar_tracks" not in service.list_inventory(need="similar_audio")["items"][0]

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.get("/v1/library/inventory", params=filters, headers=HEADERS)
        assert response.status_code == 200 and response.json() == expected
    result = _mcp(create_mcp_server(service), "library_list_inventory", filters)
    assert not result.is_error and json.loads(_text(result)) == expected

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    assert (
        main(["automation", "call", "library.inventory.list", "--input", json.dumps(filters)]) == 0
    )
    assert json.loads(capsys.readouterr().out) == expected


def test_albums_group_tracks_and_find_missing_covers(service: AutomationService) -> None:
    _add_tracks(
        service,
        [
            {"title": "One", "album": "No Art", "album_artist": "Band", "artwork_count": 0},
            {"title": "Two", "album": "no art", "album_artist": "band", "artwork_count": 0},
            {"title": "Three", "album": "Half", "album_artist": "Band", "artwork_count": 1},
            {"title": "Four", "album": "Half", "album_artist": "Band", "artwork_count": 0},
            {"title": "Loose", "album": "  ", "album_artist": "Band"},
        ],
    )

    every = service.invoke("library.albums.list", {})
    assert every["total"] == 3
    by_title = {album["album"].casefold(): album for album in every["albums"]}
    assert by_title["no art"]["tracks"] == 2
    assert by_title["no art"]["tracks_with_cover"] == 0
    assert by_title["half"]["tracks_with_cover"] == 1
    assert by_title["synthetic source album"]["formats"] == ["mp3"]
    assert "paths" not in by_title["half"]

    missing = service.invoke("library.albums.list", {"covers": "missing", "include_paths": True})
    assert [album["album"].casefold() for album in missing["albums"]] == ["no art"]
    assert len(missing["albums"][0]["paths"]) == 2
    partial = service.invoke("library.albums.list", {"covers": "partial"})
    assert [album["album"] for album in partial["albums"]] == ["Half"]
    page = service.invoke("library.albums.list", {"limit": 1, "offset": 1})
    assert page["count"] == 1 and page["total"] == 3
    assert service.invoke("library.albums.list", {"text": "half"})["total"] == 1
    for bad in ({"covers": "some"}, {"limit": 0}, {"limit": 501}, {"offset": -1}):
        with pytest.raises(ValueError):
            service.invoke("library.albums.list", bad)

    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        response = client.post(
            "/v1/library/albums/list", json={"covers": "missing"}, headers=HEADERS
        )
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 1
        refused = client.post("/v1/library/albums/list", json={"covers": "x"}, headers=HEADERS)
        assert refused.status_code == 422

    server = create_mcp_server(service)
    result = _mcp(server, "library_albums_list", {"covers": "partial"})
    assert not result.is_error
    assert '"Half"' in _text(result)


def test_the_terminal_lists_albums(
    service: AutomationService, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.config import AppPaths

    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: service.paths))
    assert main(["automation", "call", "library.albums.list"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["total"] == 1
