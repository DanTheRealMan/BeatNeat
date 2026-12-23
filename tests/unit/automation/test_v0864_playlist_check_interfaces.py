"""0.8.64: Check for new playlists and Playlists to catch up on every interface, and the
server's background checks.

The generic call, HTTP and MCP run the same ``library.playlists.check.*`` and
``library.playlists.catch_up.*`` operations; the server's checks run only while it is quiet,
hold on Pause, and stop with the server.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from beatneat.application.playlist_check import START_UP_SETTLE_SECONDS
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.playlist_check_operations import PLAYLIST_CHECK_CATALOG
from beatneat.automation.playlist_check_server import ServerPlaylistChecks
from beatneat.automation.service import _CAPABILITIES, AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.domain.scope import ScanRoot

pytestmark = pytest.mark.allow_loopback

TOKEN = "playlist-check-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
CATALOG = {item.name: item for item in _CAPABILITIES}


def _mcp(server: Any, name: str, arguments: dict[str, Any]) -> Any:
    async def call() -> Any:
        async with Client(server) as client:
            result = await client.call_tool(name, arguments)
        return json.loads("".join(getattr(item, "text", "") for item in result.content))

    return asyncio.run(call())


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    forget_playlist_indexes()
    opened = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        yield opened
    finally:
        opened.close()
        forget_playlist_indexes()


def test_the_catalog_rows_say_what_each_operation_changes() -> None:
    names = {name for name, _summary, _flags in PLAYLIST_CHECK_CATALOG}
    assert names <= set(CATALOG)
    for name in ("library.playlists.check.status", "library.playlists.catch_up.list"):
        item = CATALOG[name]
        assert not (item.mutates_media or item.mutates_database or item.controls_server)
    assert not CATALOG["library.playlists.catch_up.preview"].mutates_media
    for name in (
        "library.playlists.check.start",
        "library.playlists.check.pause",
        "library.playlists.check.continue",
        "library.playlists.check.cancel",
    ):
        assert CATALOG[name].controls_server, name
    apply = CATALOG["library.playlists.catch_up.apply"]
    assert apply.mutates_media and apply.mutates_database and apply.confirmation == "preview_id"
    assert CATALOG["library.playlists.catch_up.leave"].mutates_database
    undo = CATALOG["library.playlists.catch_up.undo"]
    assert undo.mutates_media and undo.mutates_database and undo.confirmation == "operation_id"
    for name in names:
        summary = CATALOG[name].summary
        assert "index" not in summary.split("Safety")[0].casefold().replace("playlist index", "")


def test_status_start_and_the_catch_up_on_every_interface(
    service: AutomationService, tmp_path: Path
) -> None:
    library = tmp_path / "Library"
    album = library / "Artist" / "Album"
    album.mkdir(parents=True)
    lists = library / "Lists"
    lists.mkdir()
    old, new = album / "Old Song.mp3", album / "New Song.mp3"
    new.write_bytes(b"audio")
    service.update_settings(
        {
            "playlist_files_follow_changes": True,
            "playlist_index_enabled": True,
            "playlist_index_check_mode": "background",
            "backup_directory": str(tmp_path / "Recovery"),
        }
    )
    with service.session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(library), available=True)
        session.add(
            InventoryRecordModel(
                id=1,
                path=str(new),
                normalized_path=normalize_path(new),
                filename=new.name,
                size_bytes=5,
                modified_time_ns=1,
                status="ok",
                discovered_at=datetime.now(UTC),
            )
        )
    status = service.invoke("library.playlists.check.status", {})
    assert status["mode"] == "background" and status["mode_label"] == "In the background"
    assert status["last_checked"] == "Playlists not checked yet"
    assert status["check"]["state"] == "idle"

    # Without the server's checks the check runs before the call returns.
    started = service.invoke("library.playlists.check.start", {})
    assert started["last_checked"] == "Playlists last checked just now"
    assert started["check"]["last_check"]["state"] == "done"

    with service.session_factory.begin() as session:
        record_path_left(session, inventory_record_id=1, path=str(old), reason="apply")
    late = lists / "Late.m3u8"
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    service.invoke("library.playlists.check.start", {})

    server = create_mcp_server(service)
    with TestClient(create_api_app(service, api_token=TOKEN)) as client:
        by_call = service.invoke("library.playlists.catch_up.list", {})
        assert by_call["count"] == 1
        listed = client.get("/v1/library/playlists/catch-up/list", headers=HEADERS)
        assert listed.status_code == 200 and listed.json()["playlists"] == by_call["playlists"]
        assert _mcp(server, "library_playlists_catch_up_list", {})["count"] == 1
        response = client.get("/v1/library/playlists/check/status", headers=HEADERS)
        assert response.status_code == 200
        assert response.json()["playlists_to_catch_up"] == 1

        preview = client.post(
            "/v1/library/playlists/catch-up/preview", json={}, headers=HEADERS
        ).json()
        assert preview["executable"] and preview["playlists"][0]["path"] == str(late)
        assert _mcp(server, "library_playlists_catch_up_preview", {}) == preview
        refused = client.post(
            "/v1/library/playlists/catch-up/apply",
            json={"confirmation_id": "stale"},
            headers=HEADERS,
        )
        assert refused.status_code == 400
        unknown = client.post(
            "/v1/library/playlists/catch-up/apply",
            json={"confirmation_id": "x", "everything": True},
            headers=HEADERS,
        )
        assert unknown.status_code == 422
        applied = client.post(
            "/v1/library/playlists/catch-up/apply",
            json={"confirmation_id": preview["confirmation_id"]},
            headers=HEADERS,
        ).json()
        assert applied["changed"] == [str(late)] and applied["stopped"] is False
        assert "New Song.mp3" in late.read_text(encoding="utf-8")
        assert (
            client.get("/v1/library/playlists/catch-up/list", headers=HEADERS).json()["count"] == 0
        )
        left = client.post(
            "/v1/library/playlists/catch-up/leave", json={"paths": [str(late)]}, headers=HEADERS
        )
        assert left.status_code == 200 and left.json() == {"left": 0}
        # Undo puts the playlist back from its copy, once.
        undone = client.post(
            "/v1/library/playlists/catch-up/undo",
            json={"operation_id": applied["operation_id"]},
            headers=HEADERS,
        )
        assert undone.status_code == 200 and undone.json()["restored"] == [str(late)]
        assert "Old Song.mp3" in late.read_text(encoding="utf-8")
        again = client.post(
            "/v1/library/playlists/catch-up/undo",
            json={"operation_id": applied["operation_id"]},
            headers=HEADERS,
        )
        assert again.status_code == 400 and "undone already" in again.text
        with pytest.raises(ValueError, match="undone already"):
            service.invoke(
                "library.playlists.catch_up.undo", {"operation_id": applied["operation_id"]}
            )
        # The Apply previews say when the playlists were last checked (not Before each Apply).
        assert service._playlists_last_checked() == "Playlists last checked just now"
        service.update_settings({"playlist_index_check_mode": "each_apply"})
        assert service._playlists_last_checked() is None
        paused = client.post("/v1/library/playlists/check/pause", headers=HEADERS).json()
        assert paused["check"]["state"] == "idle"


class _FakeService:
    def __init__(self, tmp_path: Path, settings: UserSettings) -> None:
        self.session_factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
        library = tmp_path / "Library"
        (library / "Album").mkdir(parents=True)
        with self.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(library), available=True)
        self.settings = settings
        self.writes = 0
        self.runs = 0
        # 0.9.7: the check asks without the background tag read (include_background=False).
        self.activity = SimpleNamespace(writes_in_flight=lambda **_options: self.writes)
        self.operation_runs = SimpleNamespace(live_run_count=lambda **_options: self.runs)
        self.writer_readiness = SimpleNamespace(draining=False)
        self.paths = SimpleNamespace(data_dir=tmp_path / "data")

    def _settings(self) -> UserSettings:
        return self.settings


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_servers_checks_run_only_while_it_is_quiet_and_hold_on_pause(tmp_path: Path) -> None:
    forget_playlist_indexes()
    settings = UserSettings(playlist_files_follow_changes=True, playlist_index_enabled=True)
    fake = _FakeService(tmp_path, settings)
    clock = _Clock()
    checks = ServerPlaylistChecks(fake, clock=clock)
    try:
        # During start-up nothing is due.
        assert checks.look() is None
        clock.now += START_UP_SETTLE_SECONDS + 1
        # A write in flight, or a run: the check waits.
        fake.writes = 1
        assert checks.look() is None
        fake.writes, fake.runs = 0, 1
        assert checks.look() is None
        fake.runs = 0
        assert checks.look() == "start-up"
        assert checks.state()["last_check"]["state"] == "done"
        assert checks.look() is None  # fresh: not due for 6 hours
        # Check now: at the next quiet look.
        assert checks.check_now()["state"] == "waiting"
        assert checks.look() == "asked"
        # Pause holds: nothing starts until Continue.
        assert checks.pause()["state"] == "paused"
        checks.check_now()
        assert checks.state()["state"] == "waiting"
        checks.pause()
        assert checks.look() is None
        assert checks.continue_()["state"] == "waiting"
        assert checks.look() == "asked"
        # Cancel while nothing runs: the next scheduled check waits a whole interval.
        checks.cancel()
        assert checks.schedule.not_before is not None
        # The setting chooses: never in the manual modes, nothing with checks off.
        fake.settings = UserSettings(
            playlist_files_follow_changes=True,
            playlist_index_enabled=True,
            playlist_index_check_mode="manual",
        )
        clock.now += 10 * 24 * 3600
        assert checks.look() is None
        fake.settings = UserSettings(playlist_index_enabled=False)
        checks.check_now()
        assert checks.look() is None
        # Closing stops them for good.
        checks.close()
        assert checks.state()["state"] == "stopped"
        fake.settings = settings
        assert checks.look() is None
        for document in (checks.state(), checks.state().get("last_check") or {}):
            for value in document.values():
                assert "_" not in str(value) or str(value).startswith("20"), value
    finally:
        checks.close()
        forget_playlist_indexes()


def test_the_server_starts_and_stops_its_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    from beatneat import cli

    started: list[Any] = []

    class Recorder:
        def __init__(self, service: Any) -> None:
            self.service = service

        def start(self) -> None:
            started.append(self)

    monkeypatch.setattr("beatneat.automation.playlist_check_server.ServerPlaylistChecks", Recorder)
    service = SimpleNamespace()
    checks = cli._start_playlist_checks(service)
    assert started == [checks] and service.playlist_checks is checks
