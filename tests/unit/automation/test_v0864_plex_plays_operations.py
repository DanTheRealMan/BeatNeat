"""0.8.64: ``plex.plays.read`` and ``plex.plays.status`` on the generic call, HTTP and MCP, and
whose plays ``analytics.genres.owned_played`` and ``played_by_year`` count.

A fake Plex server (no network) and a fresh sandbox; account names are generic.
"""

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
from tests.unit.application.genre_history_support import TRACKS, add_tracks
from tests.unit.application.plex_plays_support import (
    FakeHistory,
    FakePlex,
    FakeTrack,
    name_token_account,
)

from beatneat.application.genre_history.cube import CUBES
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.plex_plays import PlexPlaysSetup
from beatneat.automation import plex_plays_operations
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths

pytestmark = pytest.mark.allow_loopback

TOKEN = "plex-plays-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
PLEX_ROOT = "/share/Music"
Y2021 = int(datetime(2021, 6, 15, 12, tzinfo=UTC).timestamp())


# Each open service's fake Plex server (see the ``plex`` fixture); ``service`` stays importable
# on its own by other test modules.
_SERVERS: dict[int, FakePlex] = {}


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AutomationService]:
    CUBES.clear()
    root = tmp_path / "sandbox"
    paths = AppPaths(
        data_dir=root / "data",
        cache_dir=root / "cache",
        log_dir=root / "logs",
        database_path=root / "data" / "inventory.sqlite3",
    )
    opened = AutomationService.open(paths)
    music = tmp_path / "Music"
    add_tracks(opened.session_factory, music)
    plex = FakePlex(
        tracks=[
            FakeTrack("1", [f"{PLEX_ROOT}/000 {TRACKS[0].title}.mp3"], plays=4),
            FakeTrack("2", [f"{PLEX_ROOT}/002 {TRACKS[2].title}.mp3"], plays=1),
        ],
        history=[FakeHistory(1, 2, "1", Y2021), FakeHistory(2, 2, "2", Y2021)],
    )
    _SERVERS[id(opened)] = plex

    def setup(_service: Any) -> PlexPlaysSetup:
        return PlexPlaysSetup("config-1", "7", plex.client(), PlexPathMapper(str(music), PLEX_ROOT))

    monkeypatch.setattr(plex_plays_operations, "plays_setup", setup)
    monkeypatch.setattr(plex_plays_operations, "configuration_of", lambda _service: "config-1")
    monkeypatch.setattr(
        "beatneat.application.genre_history.reads.default_plays_sources",
        _sources(paths.data_dir),
    )
    try:
        yield opened
    finally:
        plex_plays_operations.keeper(opened).wait(60)
        _SERVERS.pop(id(opened), None)
        opened.close()
        CUBES.clear()


@pytest.fixture
def plex(service: AutomationService) -> FakePlex:
    """The fake Plex server ``service`` reads."""

    return _SERVERS[id(service)]


def _sources(data_dir: Path) -> Any:
    from beatneat.application.genre_history.plays import PlexPlays

    def sources(_factory: Any, folder: Any, account: str | None = None) -> tuple[Any, ...]:
        assert folder == data_dir
        return (PlexPlays(folder, "config-1", account or ""),)

    return sources


def _mcp(server: Any, name: str, arguments: dict[str, Any] | None = None) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            return await client.call_tool(name, arguments or {})

    result = asyncio.run(call())
    return json.loads("".join(getattr(item, "text", "") for item in result.content))


def test_the_catalog_marks_the_read_as_networked_and_the_status_as_local() -> None:
    catalog = {item.name: item for item in _CAPABILITIES}
    read, status = catalog["plex.plays.read"], catalog["plex.plays.status"]
    # Review T1011e: it writes the plays cache (Read all plays again may drop plays).
    assert read.uses_network and read.mutates_database and not read.mutates_media
    assert not status.uses_network and not status.mutates_database
    assert (
        "read-only" in status.summary.casefold() and "read-only for plex" in read.summary.casefold()
    )


def test_a_read_and_its_status_on_every_interface(service: AutomationService) -> None:
    before = service.invoke("plex.plays.status", {})
    assert before["configured"] and before["read_at"] is None and before["due"]
    assert before["read_ago"] == "never" and before["default_account"] == ""
    started = service.invoke("plex.plays.read", {})
    assert started["status"] in {"started", "running"}
    assert plex_plays_operations.keeper(service).wait(60)
    after = service.invoke("plex.plays.status", {})
    assert after["read_at"] is not None and not after["due"] and after["tracks"] == 2
    assert after["your_play_count"] == 5 and after["history_plays"] == 2
    assert [item["name"] for item in after["accounts"]] == ["Listener A", "Listener B"]
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        by_http = client.get("/v1/plex/plays/status", headers=HEADERS)
        assert by_http.status_code == 200 and by_http.json()["tracks"] == 2
        assert client.get("/v1/plex/plays/status").status_code == 401
        by_mcp = _mcp(server, "plex_plays_status")
        assert by_mcp["tracks"] == 2
        again = client.post("/v1/plex/plays/read", headers=HEADERS)
        assert again.status_code == 200 and again.json()["status"] in {"started", "running"}
    assert plex_plays_operations.keeper(service).wait(60)


def test_read_all_plays_again_on_every_interface(
    service: AutomationService, plex: FakePlex
) -> None:
    # 0.8.64 (review T1011d): a read only adds plays; Read all plays again drops a play Plex
    # no longer lists once two full lists agree.
    keeper = plex_plays_operations.keeper(service)
    service.invoke("plex.plays.read", {})
    assert keeper.wait(60)
    plex.history = plex.history[:1]
    service.invoke("plex.plays.read", {})
    assert keeper.wait(60)
    status = service.invoke("plex.plays.status", {})
    assert status["history_plays"] == 2 and status["plays_dropped"] == 0
    with pytest.raises(ValueError, match='"again" must be true or false'):
        service.invoke("plex.plays.read", {"again": "yes"})
    started = service.invoke("plex.plays.read", {"again": True})
    assert started["status"] in {"started", "running"}
    assert keeper.wait(60)
    status = service.invoke("plex.plays.status", {})
    assert status["history_plays"] == 1 and status["plays_dropped"] == 1
    assert status["last_attempt"]["status"] == "read" and status["last_attempt"]["again"]
    plex.history = [*plex.history, FakeHistory(3, 2, "2", Y2021)]
    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        by_http = client.post("/v1/plex/plays/read", headers=HEADERS, json={"again": True})
        assert by_http.status_code == 200 and by_http.json()["status"] in {"started", "running"}
        assert keeper.wait(60)
        assert (
            client.post(
                "/v1/plex/plays/read", headers=HEADERS, json={"again": True, "other": 1}
            ).status_code
            == 422
        )
    assert service.invoke("plex.plays.status", {})["history_plays"] == 2
    plex.history = plex.history[:1]
    by_mcp = _mcp(server, "plex_plays_read", {"again": True})
    assert by_mcp["status"] in {"started", "running"}
    assert keeper.wait(60)
    assert service.invoke("plex.plays.status", {})["history_plays"] == 1


def test_whose_plays_the_figures_count(service: AutomationService) -> None:
    service.invoke("plex.plays.read", {})
    assert plex_plays_operations.keeper(service).wait(60)
    # Two tracks are too few for the plays to name the token's account: each track counts the
    # larger of its play count and its history plays (4 and 1).
    unknown = service.invoke("analytics.genres.owned_played", {"account": ""})
    assert unknown["plays"] == 5.0
    assert "couldn't tell" in unknown["sources"][0]["note"]
    assert not service.invoke("plex.plays.status", {})["your_account_found"]
    name_token_account(service.paths.data_dir, 1)
    CUBES.clear()
    everyone = service.invoke("analytics.genres.owned_played", {"account": ""})
    assert everyone["plays"] == 7.0  # yours: 4 and 1; Listener B: 1 and 1 (history only)
    assert "everyone in your Plex Home" in everyone["sources"][0]["note"]
    other = service.invoke("analytics.genres.owned_played", {"account": "Listener B"})
    assert other["plays"] == 2.0
    years = service.invoke(
        "analytics.genres.owned_played", {"basis": "played", "account": "Listener B"}
    )["by_year"]
    assert years["years"] == [2021] and years["undated"] == 0
    # Each bar has a played mark and says how many tracks it counted; the ids stay home.
    cells = years["cells"]
    assert cells and all("track_ids" not in cell for cell in cells)
    assert sum(cell["tracks"] for cell in cells) == 2
    assert {cell["mark"]["kind"] for cell in cells} == {"played"}
    assert {cell["mark"]["account"] for cell in cells} == {"Listener B"}
    assert all("undated_ids" not in row and row["undated_tracks"] == 0 for row in years["rows"])
    chosen = service.invoke("analytics.genres.select", {"marks": [cells[0]["mark"]]})
    assert chosen["total"] == cells[0]["tracks"]
    everyone_years = service.invoke(
        "analytics.genres.owned_played", {"basis": "played", "account": ""}
    )["by_year"]
    assert everyone_years["undated"] == 5.0  # your plays from before the history
    with pytest.raises(ValueError, match="account must be"):
        service.invoke("analytics.genres.owned_played", {"account": "x" * 201})


def test_one_inventory_list_counts_and_pages_one_plex_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.8.64 (review T1011c): a Plex read published between the count and the page of
    ``library.inventory.list`` does not mix into its answer (the desktop pins it the same way)."""

    from tests.unit.db.test_library_plex_facet import _publish

    from beatneat.automation import duplicate_plex_refresh
    from beatneat.db.inventory_scope import normalize_path
    from beatneat.db.plex_plays import PlexPlaysItem
    from beatneat.db.repositories import InventoryRepository
    from beatneat.domain.library import LibraryPlexSource

    root = tmp_path / "sandbox"
    paths = AppPaths(
        data_dir=root / "data",
        cache_dir=root / "cache",
        log_dir=root / "logs",
        database_path=root / "data" / "inventory.sqlite3",
    )
    first, second = (tmp_path / "Music" / name for name in ("a.mp3", "b.mp3"))
    opened = AutomationService.open(paths)
    try:
        with opened.session_factory.begin() as session:
            for path in (first, second):
                InventoryRepository(session).upsert_discovered_file(
                    path=path, size_bytes=100, modified_time_ns=10, status="ok"
                )
        monkeypatch.setattr(
            duplicate_plex_refresh,
            "library_plex_source",
            lambda _settings, cache: LibraryPlexSource(cache, "known"),
        )
        one, two = (
            PlexPlaysItem(key, 0, normalize_path(path), 1)
            for key, path in (("1", first), ("2", second))
        )
        _publish(paths.data_dir, [one], [])
        count = InventoryRepository.count
        published: list[bool] = []

        def count_then_publish(repository: Any, *args: Any, **keywords: Any) -> int:
            total = count(repository, *args, **keywords)
            if not published:
                published.append(True)
                _publish(paths.data_dir, [one, two], [])  # a new read meanwhile
            return total

        monkeypatch.setattr(InventoryRepository, "count", count_then_publish)
        result = opened.invoke("library.inventory.list", {"plex": "played", "limit": 10})
        assert published and result["total"] == result["count"] == 1
    finally:
        opened.close()


def test_the_desktop_control_reads_all_plays_again_but_not_in_safe_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from beatneat.ui.plex_plays_freshness import DesktopPlexPlays

    asked: list[bool] = []

    def read_now(_service: Any, *, again: bool = False) -> dict[str, Any]:
        asked.append(again)
        return {"status": "started"}

    monkeypatch.setattr(plex_plays_operations, "read_now", read_now)
    monkeypatch.setattr(plex_plays_operations, "status", lambda _service: {})
    window = SimpleNamespace(_automation_service_for_window=object, _safe_mode=False)
    control = DesktopPlexPlays(window)
    assert control.read_all_again()["status"] == "started"
    assert control.read_now()["status"] == "started"
    assert asked == [True, False]
    window._safe_mode = True
    assert control.read_all_again()["status"] == "not_configured" and asked == [True, False]
