"""0.7.47: the host-safe playback MCP server (``automation mcp --playback-only``).

It must never take the database writer lease, run migrations or startup recovery, open the
database for writing, or offer any operation but the four playback ones.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

import pytest
from mcp import Client
from sqlalchemy import text

import beatneat.db.engine as engine_module
from beatneat.application import transaction_recovery
from beatneat.audio.playback import PlaybackError
from beatneat.automation import playback_operations
from beatneat.automation.playback_server import (
    PLAYBACK_ONLY_TOOLS,
    PlaybackOnlyService,
    ReadOnlySessionFactory,
    create_playback_mcp_server,
    load_settings,
    read_only_database_engine,
)
from beatneat.automation.service import AutomationService
from beatneat.cli import main
from beatneat.config import AppPaths, UserSettings
from beatneat.db import sqlite_library, writer_lease
from beatneat.db.models import AppSettingModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.settings_repository import USER_SETTINGS_KEY, UserSettingsRepository
from beatneat.installation_guard import (
    InstallationChangedError,
    InstallationGuard,
    installed_code_protected,
)

pytestmark = pytest.mark.allow_loopback


class RecordingEngine:
    def __init__(self) -> None:
        self.external: list[Path] = []
        self.closed = False

    def status(self) -> dict[str, Any]:
        return {"player": "builtin", "state": "idle"}

    def stop(self) -> dict[str, Any]:
        return {"player": "builtin", "state": "stopped"}

    def note_external_open(self, path: Path) -> None:
        self.external.append(path)

    def needs_decoder(self, path: Path) -> bool:
        return False

    def play(self, request: Any) -> dict[str, Any]:
        return {"player": "builtin", "state": "playing", "path": str(request.path)}

    def close(self) -> None:
        self.closed = True


def _forbidden(*_args: object, **_kwargs: object) -> NoReturn:
    raise AssertionError("The playback-only server must not do this.")


@pytest.fixture
def prepared(tmp_path: Path) -> Iterator[tuple[AppPaths, Path]]:
    """A database written by the normal service (root, settings, one track), then closed."""

    paths = AppPaths.from_base(tmp_path / "app")
    music = tmp_path / "Music"
    music.mkdir()
    track = music / "Song.mp3"
    track.write_bytes(b"synthetic-audio")
    service = AutomationService.open(paths)
    try:
        service.add_root(music)
        identity = track.stat()
        with service.session_factory.begin() as session:
            InventoryRepository(session).upsert_discovered_file(
                path=track,
                size_bytes=identity.st_size,
                modified_time_ns=identity.st_mtime_ns,
                status="ok",
            )
            UserSettingsRepository(session).save(UserSettings(ffmpeg_executable="ffmpeg"))
    finally:
        service.close()
    yield paths, track


@pytest.fixture
def guarded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every writer-side entry point fails the test if the playback server reaches it."""

    monkeypatch.setattr(writer_lease.WriterLease, "__init__", _forbidden)
    monkeypatch.setattr(writer_lease.WriterLease, "start", _forbidden)
    monkeypatch.setattr(engine_module, "create_database", _forbidden)
    monkeypatch.setattr(engine_module, "upgrade_database_to_head", _forbidden)
    monkeypatch.setattr(AutomationService, "open", _forbidden)
    monkeypatch.setattr(transaction_recovery, "recover_media_transactions", _forbidden)
    monkeypatch.setattr(transaction_recovery, "recover_interrupted_jobs", _forbidden)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_read_only_engine_reads_and_refuses_every_write(prepared: Any) -> None:
    paths, _track = prepared
    before = _digest(paths.database_path)
    engine = read_only_database_engine(paths.database_path)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM scan_roots")).scalar_one() == 1
            assert connection.execute(text("PRAGMA query_only")).scalar_one() == 1
            with pytest.raises(Exception, match=r"readonly|read-only|query_only"):
                connection.execute(
                    text("INSERT INTO app_settings (key, value, updated_at) VALUES ('x', '1', '')")
                )
    finally:
        engine.dispose()
    assert _digest(paths.database_path) == before
    with pytest.raises(ValueError, match="does not exist"):
        read_only_database_engine(paths.data_dir / "missing.sqlite3")


def test_play_through_the_playback_only_service_never_writes(
    prepared: Any, guarded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths, track = prepared
    before = _digest(paths.database_path)
    opened: list[str] = []
    monkeypatch.setattr(playback_operations, "_startfile", opened.append)
    engine = RecordingEngine()
    service = PlaybackOnlyService(paths, engine=engine)  # type: ignore[arg-type]
    try:
        result = service.play_library_track(path=str(track))
        assert result["player"] == "default_app" and opened == [str(track)]
        assert engine.external == [track]
        builtin = service.play_library_track(path=str(track), player="builtin")
        assert builtin["state"] == "playing"
        assert service.playback_status()["default_player"] == "default_app"
        with pytest.raises(PlaybackError, match="outside the saved library roots"):
            service.play_library_track(path=str(paths.database_path.with_suffix(".mp3")))
        with pytest.raises(ValueError, match="Enable Plex integration"):
            service.plex_track_links(rating_keys=["1"])
    finally:
        service.close()
    assert engine.closed
    assert _digest(paths.database_path) == before


def test_library_roots_play_a_path_without_opening_the_database(
    tmp_path: Path, guarded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = AppPaths.from_base(tmp_path / "no-database")
    music = tmp_path / "Music"
    music.mkdir()
    track = music / "a.flac"
    track.write_bytes(b"audio")
    opened: list[str] = []
    monkeypatch.setattr(playback_operations, "_startfile", opened.append)
    service = PlaybackOnlyService(
        paths,
        library_roots=[music],
        engine=RecordingEngine(),  # type: ignore[arg-type]
    )
    try:
        service.play_library_track(path=str(track))
        assert opened == [str(track)]
        assert service.session_factory.opened is False
        assert not paths.database_path.exists()
        with pytest.raises(PlaybackError, match="outside"):
            service.play_library_track(path=str(tmp_path / "x.mp3"))
    finally:
        service.close()
    with pytest.raises(ValueError, match="not a folder"):
        PlaybackOnlyService(paths, library_roots=[tmp_path / "missing"])


def test_the_mcp_server_offers_exactly_the_four_playback_tools(
    prepared: Any, guarded: None
) -> None:
    paths, _track = prepared
    service = PlaybackOnlyService(paths, engine=RecordingEngine())  # type: ignore[arg-type]
    server = create_playback_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert set(tools) == set(PLAYBACK_ONLY_TOOLS)
            assert tools["library_play_status"].annotations.read_only_hint is True
            assert tools["plex_track_links"].annotations.read_only_hint is True
            play = tools["library_play"].annotations
            assert play.read_only_hint is False and play.destructive_hint is False
            status = await client.call_tool("library_play_status", {})
            assert status.is_error is False
            assert status.structured_content["default_player"] == "default_app"
            for name in ("review_apply_execute", "operation_call", "library_delete_execute"):
                refused = await client.call_tool(name, {})
                assert refused.is_error is True
                assert name in " ".join(getattr(item, "text", "") for item in refused.content)

    try:
        asyncio.run(exercise())
        with pytest.raises(ValueError, match=r"only library\.play"):
            service.invoke("review.apply.execute", {"manifest_id": "x"})
        assert service.invoke("library.play.status")["state"] == "idle"
    finally:
        service.close()


def test_playback_only_mcp_refuses_new_tools_after_a_package_change(
    prepared: Any, guarded: None, tmp_path: Path
) -> None:
    paths, _track = prepared
    root = tmp_path / "synthetic_source"
    root.mkdir()
    initializer = root / "__init__.py"
    initializer.write_text('__version__ = "1.0"\n', encoding="utf-8")
    guard = InstallationGuard.capture(root, version="1.0")
    service = PlaybackOnlyService(paths, engine=RecordingEngine())  # type: ignore[arg-type]
    server = create_playback_mcp_server(service)

    async def exercise() -> None:
        async with Client(server) as client:
            assert not (await client.call_tool("library_play_status", {})).is_error
            initializer.write_text('__version__ = "2.0"\n', encoding="utf-8")
            with pytest.raises(InstallationChangedError):
                guard.check()
            refused = await client.call_tool("library_play_status", {})
            assert refused.is_error
            assert any(
                "installation_changed" in getattr(item, "text", "") for item in refused.content
            )
            assert not service.session_factory.opened

    try:
        with installed_code_protected(guard):
            asyncio.run(exercise())
    finally:
        service.close()


def test_cli_playback_only_mode_starts_no_writer(
    tmp_path: Path, guarded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        AppPaths, "from_platform", classmethod(lambda cls: AppPaths.from_base(tmp_path / "app"))
    )
    runs: list[dict[str, Any]] = []
    created: list[PlaybackOnlyService] = []

    class StubServer:
        def run(self, **kwargs: Any) -> None:
            runs.append(kwargs)

    def stub(service: PlaybackOnlyService) -> StubServer:
        created.append(service)
        return StubServer()

    monkeypatch.setattr("beatneat.automation.playback_server.create_playback_mcp_server", stub)

    assert main(["automation", "mcp", "--playback-only"]) == 0
    assert runs == [{"transport": "stdio"}]
    assert created[0].default_player == "default_app"
    assert created[0].session_factory.opened is False

    assert main(["automation", "mcp", "--playback-only", "--player", "builtin"]) == 0
    assert created[1].default_player == "builtin"
    assert main(["automation", "mcp", "--player", "builtin"]) == 2
    assert (
        main(["automation", "mcp", "--playback-only", "--library-root", str(tmp_path / "x")]) == 2
    )
    assert (
        main(
            [
                "automation",
                "mcp",
                "--playback-only",
                "--transport",
                "streamable-http",
                "--host",
                "0.0.0.0",
            ]
        )
        == 2
    )


def test_the_playback_server_module_starts_without_the_service_or_qt() -> None:
    probe = (
        "import json, sys\n"
        "import beatneat.automation.playback_server\n"
        "print(json.dumps(sorted(name for name in sys.modules if name in {"
        "'beatneat.automation.service', 'beatneat.db.writer_lease', "
        "'beatneat.application.transaction_recovery', 'PySide6.QtMultimedia', "
        "'PySide6.QtCore'})))\n"
    )
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONPATH", "PYTHONHOME", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"}
    }
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        env=environment,
        timeout=120,
    )
    assert json.loads(completed.stdout.strip().splitlines()[-1]) == []


def test_settings_from_a_newer_version_still_load(prepared: Any) -> None:
    paths, _track = prepared
    copy = paths.data_dir / "newer.sqlite3"
    with (
        sqlite_library.connect(paths.database_path) as source,
        sqlite_library.connect(copy) as target,
    ):
        source.backup(target)
    with sqlite_library.connect(copy) as connection:
        raw = connection.execute(
            "SELECT value FROM app_settings WHERE key = ?", (USER_SETTINGS_KEY,)
        ).fetchone()[0]
        document = json.loads(raw)
        document["setting_from_the_future"] = True
        connection.execute(
            "UPDATE app_settings SET value = ? WHERE key = ?",
            (json.dumps(document), USER_SETTINGS_KEY),
        )
    factory = ReadOnlySessionFactory(copy)
    try:
        with factory() as session:
            assert load_settings(session).ffmpeg_executable == "ffmpeg"
            assert session.get(AppSettingModel, USER_SETTINGS_KEY) is not None
    finally:
        factory.dispose()
