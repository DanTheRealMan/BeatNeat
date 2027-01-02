"""Observe the track menus with an authenticated local API writer."""

from __future__ import annotations

import json
import os
import socket
import threading
from collections.abc import Iterator, Sequence
from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn
from PIL import Image
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
)
from sqlalchemy import event, update
from tests.ui.measuring_pages import settle
from tests.ui.test_main_window import _seed_review_candidate
from tests.ui.test_v0771c_cover_only_dialog import _picker
from tests.ui.undo_support import undo_ended
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_v0711_truncated_frame_repair import _mp3
from tests.unit.audio import duration_header_fixtures as repair_fixtures
from tests.unit.automation.test_plex_playlist_recipes import LocalPlex
from tests.unit.automation.test_v0757_comment_frames import _written

from beatneat.application.activity_feed import read_activity
from beatneat.application.media_server_refresh import (
    MediaChange,
    MediaServerRefresh,
    RefreshResult,
)
from beatneat.application.media_server_settings import (
    MediaServerConnection,
    MediaServerPathMapping,
)
from beatneat.application.plex_integration import PlexPathMapper
from beatneat.application.uat_seed import UatSeedResult
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.audio.media import (
    inspect_media,
    media_audio_payload_digest,
    read_media_embedded_front_cover,
)
from beatneat.audio.musical_tags import read_musical_tags
from beatneat.audio.tempo_signal import TempoKeyMeasurement
from beatneat.automation import desktop_server, tempo_key_batch
from beatneat.automation.access import ApiTokens, publish_api_access
from beatneat.automation.api import create_api_app
from beatneat.automation.desktop_server import API_SERVER_KIND
from beatneat.automation.service import AutomationService
from beatneat.automation.writer_readiness import WriterReadiness
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.media_server_receipts import media_changes_for_operation
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.writer_lease import WriterLease
from beatneat.domain.sound_chain import StepKind
from beatneat.ui import tempo_key_workbench
from beatneat.ui.appearance import apply_appearance
from beatneat.ui.desktop_writer import DESKTOP_WRITER_KIND, DesktopWriter
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.job_choices import answer_with
from beatneat.ui.leveling_workbench import LevelingWorkbench
from beatneat.ui.main_window import MainWindow
from beatneat.ui.measuring_page import MeasuringPage
from beatneat.ui.mood_page import MoodPage
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.playlists_page import BUILD, PlaylistsPage
from beatneat.ui.plex_playlists_dialog import PlexPlaylistsDialog
from beatneat.ui.reviewer_decisions import RecordDecisionDialog, RevokeDecisionDialog
from beatneat.ui.saved_views_dialog import SavedViewsDialog
from beatneat.ui.sound_steps import SoundSteps
from beatneat.ui.tempo_key_workbench import TempoKeyWorkbench
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.track_context_menu import menu_action
from beatneat.ui.write_confirmation import WriteConfirmationSpec

_TEST_ACCESS = "synthetic-track-menu-access"
_LEVELING_SOURCE = "Synthetic for leveling.flac"


@pytest.fixture
def operation_timeouts(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[float]]:
    calls: dict[str, list[float]] = {}
    exchange = desktop_server._local_exchange

    def record(endpoint, access, method, path, body, *, timeout, binding):
        if method == "POST" and path.startswith("/v1/operations/"):
            calls.setdefault(path.removeprefix("/v1/operations/"), []).append(timeout)
        return exchange(endpoint, access, method, path, body, timeout=timeout, binding=binding)

    monkeypatch.setattr(desktop_server, "_local_exchange", record)
    return calls


@pytest.fixture
def selected_fingerprints() -> list[tuple[Path, ...]]:
    return []


@pytest.fixture
def playlist_models() -> list[tuple[LocalPlex, Path]]:
    return []


@pytest.fixture
def media_refreshes() -> list[tuple[MediaChange, ...]]:
    return []


class _ReadOnlyPlex:
    """Only the server that holds writing may change Plex; the desktop reads."""

    def __init__(self, plex: LocalPlex) -> None:
        self._plex = plex

    def __getattr__(self, name: str) -> Any:
        assert name.startswith(("list_", "status", "server_", "playlist_", "read_")), name
        return getattr(self._plex, name)


def _seed_menu_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[AutomationService, UatSeedResult, Path]:
    service, seed, target = _written(tmp_path, monkeypatch, valid_mpeg=True, name="track-menus")
    for index in range(2):
        proposal = seed.media_directory / f"Proposal {index + 1}.mp3"
        proposal.write_bytes(target.read_bytes())
        _seed_review_candidate(
            service.session_factory, proposal, title=f"Synthetic proposal {index + 1}"
        )
        identity = proposal.stat()
        with service.session_factory.begin() as session:
            session.execute(
                update(InventoryRecordModel)
                .where(InventoryRecordModel.normalized_path == normalize_path(proposal))
                .values(size_bytes=identity.st_size, modified_time_ns=identity.st_mtime_ns)
            )
            inventory = InventoryRepository(session)
            inventory.mark_inspected(path=proposal, **inspect_media(proposal).to_record())
    service.update_settings(
        {
            "automation_token_file": str(tmp_path / "synthetic-menu-access.txt"),
            "automation_playback_token_enabled": False,
            "plex_enabled": True,
            "plex_sync_mode": "manual",
            "plex_music_nfo_enabled": True,
            "plex_server_url": "http://127.0.0.1:32855",
            "plex_library_key": "1",
            "plex_windows_root": str(seed.media_directory),
            "plex_server_root": "/synthetic/music",
            "backup_strategy": "full_file",
            "local_removal_destination": "managed_recovery",
            "path_update_mode": "standardized",
            "naming_template": "{title} by {artist}.mp3",
        }
    )
    return service, seed, target


@pytest.fixture
def full_auto_signals() -> tuple[threading.Event, threading.Event]:
    return threading.Event(), threading.Event()


@pytest.fixture
def verified_menu_window(
    request: pytest.FixtureRequest,
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    selected_fingerprints: list[tuple[Path, ...]],
    playlist_models: list[tuple[LocalPlex, Path]],
    media_refreshes: list[tuple[MediaChange, ...]],
    full_auto_signals: tuple[threading.Event, threading.Event],
) -> Iterator[MainWindow]:
    connect = socket.socket.connect
    permitted_ports: set[int] = set()

    def loopback_only(sock: socket.socket, address: tuple[str, int]) -> None:
        assert address[0] == "127.0.0.1" and address[1] in permitted_ports
        connect(sock, address)

    service, seed, target = _seed_menu_library(tmp_path, monkeypatch)
    full_auto_mode = getattr(request, "param", None)
    if full_auto_mode == "mixed_as_is":
        service.update_settings({"path_update_mode": "keep_current"})
        same = seed.media_directory / "Already correct.mp3"
        same.write_bytes(target.read_bytes())
        media = inspect_media(same)
        assert media.metadata.title and media.metadata.artists
        _seed_review_candidate(
            service.session_factory,
            same,
            title=media.metadata.title,
            artist="; ".join(media.metadata.artists),
            album=media.metadata.album,
        )
        with service.session_factory.begin() as session:
            InventoryRepository(session).mark_inspected(path=same, **media.to_record())
    if full_auto_mode in {"lengths_agree", "mixed_as_is"}:
        # Several at once take only songs without a warning. The seeded songs' lengths give one.
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(duration_seconds=180.0))
    if full_auto_mode in {"full_auto_companions", "full_auto_durable"}:
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "confirm_full_auto_processing": False,
                "online_lookup_enabled": True,
                "embed_artwork": True,
                "plex_enabled": False,
            }
        )
        count = 2 if full_auto_mode == "full_auto_durable" else 1
        approved_by_path = {}
        for index in range(1, count + 1):
            source = seed.media_directory / f"Proposal {index}.mp3"
            source.with_suffix(".lrc").write_bytes(f"Synthetic lyric companion {index}".encode())
            review = service._review_queue_item(source)
            assert review is not None and review.top_candidate_id is not None
            service.approve(source, review.top_candidate_id, lock_album=True)
            approved_by_path[source] = replace(
                review,
                proposed_album=review.current_album,
                current_artwork_count=1,
                review_state="approved",
            )

        entered, release = full_auto_signals

        def review_selection(path: Path):
            if full_auto_mode == "full_auto_durable" and not entered.is_set():
                entered.set()
                assert release.wait(8)
            return approved_by_path[path], True

        monkeypatch.setattr(service, "process_library", lambda *_a, **_k: {"requested": 1})
        monkeypatch.setattr(service, "discover_artwork", lambda *_a, **_k: {})
        monkeypatch.setattr(service, "_full_auto_review_selection", review_selection)
    if getattr(request, "param", None) == "mood_tools":
        from beatneat.automation import mood_batch, mood_operations
        from beatneat.domain.mood_measurements import AxisReading, MoodReading
        from beatneat.ui import mood_page

        monkeypatch.setattr(mood_page, "mood_addon_available", lambda: True)
        monkeypatch.setattr(mood_operations, "mood_addon_available", lambda: True)
        reading = MoodReading(
            AxisReading(0.2, "High", 0.94), AxisReading(0.3, None, 0.62), "Upbeat", 0.87
        )

        def load_mood(settings: UserSettings) -> tuple[SimpleNamespace, str]:
            assert settings.mood_model_directory == str(seed.media_directory)
            return SimpleNamespace(estimate=lambda _pcm: reading), "fixture-ffmpeg"

        monkeypatch.setattr(mood_operations, "load_mood", load_mood)
        monkeypatch.setattr(mood_batch, "load_mood", mood_operations.load_mood)
        # One track at a time, in this process, with the fixture detector.
        monkeypatch.setattr(mood_batch, "mood_processes", lambda *_args, **_kwargs: 1)
        with service.session_factory.begin() as session:
            session.execute(update(InventoryRecordModel).values(duration_seconds=12.0))
        service.update_settings({"mood_model_directory": str(seed.media_directory)})
    if getattr(request, "param", None) == "audio_tools":
        codec = FfmpegCodec()
        if not codec.availability().available:
            service.engine.dispose()
            pytest.skip("FFmpeg and FFprobe are required for synthetic audio leveling.")
        waveform = tmp_path / "leveling-input.wav"
        write_wav(waveform, sample_count=88_200)
        source = seed.media_directory / _LEVELING_SOURCE
        codec.encode_flac(waveform, source, sample_bits=16, compression_level=5, comments={})
        service.scan(selected_files=[source])
        service.update_settings({"audio_leveling_method": "mp3"})
    if full_auto_mode in {"duration_header", "flac_rebuild", "final_frames"}:
        if full_auto_mode != "final_frames" and not repair_fixtures.has_ffmpeg():
            service.engine.dispose()
            pytest.skip("FFmpeg is required for this synthetic repair.")
        if full_auto_mode == "flac_rebuild":
            target = repair_fixtures.stray_padding_flac(target.with_suffix(".flac"))
        elif full_auto_mode == "duration_header":
            _, damaged = repair_fixtures.protected_cbr()
            target.write_bytes(repair_fixtures.tag_bytes() + damaged + repair_fixtures.id3v1())
        else:
            target.write_bytes(_mp3())
        service.scan(selected_files=[target])
    if getattr(request, "param", None) == "media_servers":
        service.update_settings(
            {
                "media_server_emby": MediaServerConnection(
                    enabled=True,
                    url="https://emby.example.test",
                    mappings=(
                        MediaServerPathMapping(
                            local_root=str(seed.media_directory), server_root="/synthetic"
                        ),
                    ),
                )
            }
        )
        owner = service.media_server_operations._refresh

        def refresh(
            client: MediaServerRefresh, changes: Sequence[MediaChange]
        ) -> dict[str, RefreshResult]:
            assert client is owner, "Only the verified HTTP writer may refresh."
            media_refreshes.append(tuple(changes))
            return {"emby": {"status": "accepted", "requested": len(changes)}}

        monkeypatch.setattr(MediaServerRefresh, "refresh_changes", refresh)
    mapper = PlexPathMapper(str(seed.media_directory), "/synthetic/music")
    plex = LocalPlex(mapper, [target])
    playlist_models.append((plex, target))
    settings = service._settings()
    monkeypatch.setattr(service, "_configured_plex", lambda: (settings, plex, mapper))
    own_service = MainWindow._create_ui_automation_service

    def reads_plex(window: MainWindow) -> AutomationService:
        # 0.9.9: the playlist preview reads the same Plex with the window's own service.
        local = own_service(window)
        reader = _ReadOnlyPlex(plex)
        monkeypatch.setattr(local, "_configured_plex", lambda: (settings, reader, mapper))
        return local

    monkeypatch.setattr(MainWindow, "_create_ui_automation_service", reads_plex)
    monkeypatch.setattr(
        service,
        "_plex_folder_rescan",
        lambda: SimpleNamespace(run=lambda *_args, **_kwargs: {"verified": True}),
    )

    lease = WriterLease(service.engine, kind=API_SERVER_KIND)
    ready = WriterReadiness(recover=lambda: {}, writes_in_flight=service.activity.writes_in_flight)
    ready.attach(lease)
    service.writer_lease, service.writer_readiness = lease, ready
    service.activity.write_gate = ready.admit_operation
    assert lease.start() and ready.writes_accepted
    service.operation_runs.background = True

    def fingerprint(paths: list[Path]) -> dict[str, int]:
        selected_fingerprints.append(tuple(paths))
        return {"fingerprinted_count": len(paths)}

    monkeypatch.setattr(service, "fingerprint", fingerprint)
    desktop_engine = create_database(seed.app_paths.database_path)
    writer = DesktopWriter(
        WriterLease(desktop_engine, kind=DESKTOP_WRITER_KIND), recover=lambda: {}
    )
    assert not writer.start()

    desktop_mutations: list[str] = []

    @event.listens_for(desktop_engine, "before_cursor_execute")
    def capture_desktop_mutations(_conn, _cursor, statement, _params, _context, _many):
        verb = statement.lstrip().partition(" ")[0].upper()
        if verb in {"INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER"}:
            desktop_mutations.append(statement.partition("WHERE")[0].strip())

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert port not in {5000, 8765}
        permitted_ports.add(port)
        publication = publish_api_access(
            service._settings(),
            ApiTokens(full=_TEST_ACCESS, full_source="argument"),
            host="127.0.0.1",
            port=port,
        )
        assert publication.connection_file is not None
        assert publication.token_file is not None
        server = uvicorn.Server(
            uvicorn.Config(
                create_api_app(service, api_token=_TEST_ACCESS),
                host="127.0.0.1",
                port=port,
                log_level="error",
                ws="none",
            )
        )
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        window = None
        try:
            qtbot.waitUntil(lambda: server.started, timeout=8000)
            monkeypatch.setattr(socket.socket, "connect", loopback_only)
            window = MainWindow(
                create_session_factory(desktop_engine), cache_dir=seed.app_paths.cache_dir
            )
            qtbot.addWidget(window)
            window.attach_database_writer(writer)
            controller = window.writer_lease_controller
            assert controller.connect_tool_server() is not None
            qtbot.waitUntil(controller.tool_server_connected, timeout=8000)
            assert window.database_writer_state == "read_only"
            monkeypatch.setattr(window.plex_sync_controller, "plex_setup_blocker", lambda: None)
            window.library_actions_controller.update_library_actions()
            yield window
            assert window.database_writer_state == "read_only"
            assert not desktop_mutations
            assert writer.holder_record is not None
            assert writer.holder_record.holder == lease.holder
        finally:
            if window is not None:
                window.close()
            server.should_exit = True
            thread.join(10)
            service.operation_runs.stop()
            writer.stop()
            lease.stop()
            desktop_engine.dispose()
            service.engine.dispose()
    assert not thread.is_alive()


@pytest.mark.allow_loopback
def test_a_read_only_desktop_saves_and_removes_views_on_its_verified_writer(
    qtbot: Any, verified_menu_window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    window.library_workspace.saved_views_button.click()
    dialog = window.findChild(SavedViewsDialog)
    picker = dialog.findChild(QComboBox, "savedViewPicker")
    name = dialog.findChild(QLineEdit, "savedViewName")
    qtbot.waitUntil(name.isEnabled, timeout=10_000)
    name.setText("Saved by the writer")
    save = dialog.findChild(QPushButton, "saveNamedViewButton")
    assert save.isEnabled()
    save.click()
    qtbot.waitUntil(
        lambda: picker.isEnabled() and picker.currentText() == name.text(), timeout=10_000
    )
    assert picker.currentText() == "Saved by the writer"
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    remove = dialog.findChild(QPushButton, "removeSavedViewButton")
    assert remove.isEnabled()
    remove.click()
    qtbot.waitUntil(lambda: picker.isEnabled() and picker.count() == 1, timeout=10_000)
    dialog.close()


def _entries(menu: QMenu) -> list[dict[str, Any]]:
    return [
        {
            "id": action.objectName().removeprefix("trackMenu_"),
            "label": action.text(),
            "enabled": action.isEnabled(),
            "changes": action.property("changes"),
            "reason": action.toolTip(),
            "children": _entries(submenu) if (submenu := action.menu()) is not None else [],
        }
        for action in menu.actions()
        if not action.isSeparator()
    ]


@pytest.mark.parametrize("writer_kind", ("desktop", "other"))
def test_track_menus_across_selections_with_writable_or_unrelated_holder(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, writer_kind: str
) -> None:
    service, seed, _target = _seed_menu_library(tmp_path, monkeypatch)
    desktop_engine = create_database(seed.app_paths.database_path)
    writer = DesktopWriter(
        WriterLease(desktop_engine, kind=DESKTOP_WRITER_KIND), recover=lambda: {}
    )
    holder = WriterLease(service.engine, kind="other test writer")
    read_only = writer_kind == "other"
    window = None
    try:
        if read_only:
            assert holder.start()
        assert writer.start() is not read_only
        window = MainWindow(
            create_session_factory(desktop_engine), cache_dir=seed.app_paths.cache_dir
        )
        qtbot.addWidget(window)
        window.resize(1366, 900)
        window.show()
        window.attach_database_writer(writer)
        assert window.database_writer_state == ("read_only" if read_only else "ready")
        monkeypatch.setattr(window.plex_sync_controller, "plex_setup_blocker", lambda: None)
        window.library_actions_controller.update_library_actions()
        audit = {}
        clickable = 0
        for name, workspace, table in (
            ("library", Workspace.LIBRARY, window.library_page.inventory_table),
            ("review", Workspace.REVIEW, window.review_page.review_table),
        ):
            window.navigation.setCurrentRow(workspace)
            qtbot.waitUntil(lambda view=table: view.model().rowCount() >= 2, timeout=12000)
            installer = window.track_menu_controller.installers[name]
            for count, select in (
                ("one", partial(table.selectRow, 0)),
                ("many", table.selectAll),
                ("none", table.clearSelection),
            ):
                select()
                menu = installer.build()
                assert menu is not None
                rows = _entries(menu)
                audit[f"{name}-{count}"] = rows
                copy = menu_action(menu, "copy_path")
                assert copy is not None and copy.isEnabled() is (count != "none")
                for row in rows:
                    if count == "none" and row["id"] == "toggle_evidence":
                        assert name == "review" and row["enabled"]
                        assert row["changes"] == "nothing"
                    elif count == "none" and row["id"] == "stop":
                        stop = window.library_workspace.stop_playback_button
                        assert not stop.isHidden() and row["enabled"] == stop.isEnabled()
                        assert row["changes"] == "nothing"
                    elif count == "none" and row["id"] == "review_research" and name == "review":
                        assert row["enabled"]
                        for item in row["children"]:
                            if item["id"] == "toggle_evidence":
                                assert item["enabled"] and item["changes"] == "nothing"
                            else:
                                assert not item["enabled"] and item["reason"] == (
                                    "Select at least one track."
                                )
                        assert any(item["id"] == "toggle_evidence" for item in row["children"])
                    elif count == "none" and row["id"] == "more" and name == "review":
                        assert row["enabled"]
                        assert any(
                            item["id"] == "plex_playlists" and item["enabled"]
                            for item in row["children"]
                        )
                    elif count == "none" and row["id"] != "plex_playlists":
                        assert not row["enabled"] and row["reason"] == "Select at least one track."
                    elif read_only and row["changes"] in {"records", "files"}:
                        assert (
                            "Try again when the other process finishes." in row["reason"]
                            or row["reason"] == "Select one track for this."
                        )
                        # 0.9.7 (owner ruling): blocked only because this window is
                        # read-only, an item stays clickable; its click asks to switch.
                        if row["reason"] == "Select one track for this.":
                            assert not row["enabled"]
                        clickable += row["enabled"]
                    elif count == "none":
                        assert row["enabled"]
                        assert (
                            row["reason"]
                            == f"Use the current {name.title()} filter as playlist rules."
                        )
        assert clickable > 0 or not read_only
        if output := os.environ.get("MP3_TEST_TRACK_MENU_CAPTURE_DIR"):
            capture = Path(output)
            capture.mkdir(parents=True, exist_ok=True)
            (capture / f"{writer_kind}-writer-menu-audit.json").write_text(
                json.dumps(audit, indent=2), encoding="utf-8"
            )
    finally:
        if window is not None:
            window.close()
        writer.stop()
        if read_only:
            holder.stop()
        service.close()
        desktop_engine.dispose()


@pytest.mark.allow_loopback
def test_verified_writer_track_menus_are_observable(qtbot: Any, verified_menu_window: MainWindow):
    window = verified_menu_window
    audit: dict[str, list[dict[str, Any]]] = {}
    path = os.environ.get("MP3_TEST_TRACK_MENU_CAPTURE_DIR")
    capture = Path(path) if path else None
    if capture is not None:
        capture.mkdir(parents=True, exist_ok=True)
        assert "IBM Plex Sans" in register_bundled_fonts().families
    window.resize(1366, 900)
    window.show()

    for name, workspace, table in (
        ("library", Workspace.LIBRARY, window.library_page.inventory_table),
        ("review", Workspace.REVIEW, window.review_page.review_table),
    ):
        window.navigation.setCurrentRow(workspace)
        qtbot.waitUntil(lambda view=table: view.model().rowCount() >= 2, timeout=12000)
        installer = window.track_menu_controller.installers[name]
        for count, select in (("none", table.clearSelection), ("many", table.selectAll)):
            select()
            menu = installer.build()
            audit[f"{name}-{count}"] = _entries(menu) if menu is not None else []
        table.selectRow(0)
        menu = installer.build()
        assert menu is not None
        assert menu_action(menu, "copy_path").isEnabled()
        if name == "review":
            for key in ("approve", "approve_values", "keep_as_is"):
                action = menu_action(menu, key)
                assert action is not None and action.isEnabled()
                assert "Take over writing" not in action.toolTip()
        audit[f"{name}-one"] = _entries(menu)
        if capture is not None:
            app = QApplication.instance()
            assert isinstance(app, QApplication)
            for theme in ("light", "midnight"):
                apply_appearance(app, theme, "medium")
                for width in (1366, 1920):
                    window.resize(width, 900)
                    opened = installer.open_from_keyboard()
                    assert opened is not None
                    QApplication.processEvents()
                    assert opened.grab().save(str(capture / f"{name}-{theme}-{width}.png"))
                    opened.close()
    if capture is not None:
        (capture / "verified-writer-menu-audit.json").write_text(
            json.dumps(audit, indent=2), encoding="utf-8"
        )


@pytest.mark.allow_loopback
@pytest.mark.parametrize("apply", (False, True))
def test_review_menu_approves_one_exact_proposal_on_the_verified_writer(
    qtbot: Any, verified_menu_window: MainWindow, monkeypatch: pytest.MonkeyPatch, apply: bool
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() >= 2, timeout=12000)
    installer = window.track_menu_controller.installers["review"]
    table.selectAll()
    many = installer.build()
    assert many is not None
    many_action = menu_action(many, "approve")
    assert many_action is not None and not many_action.isEnabled()
    assert "several together" in many_action.toolTip()

    table.selectRow(0)
    window.review_page.lock_filename_field_checkbox.setChecked(True)
    targets = window.review_approvals_controller.selected_review_targets()
    assert len(targets) == 1
    target = targets[0]
    expected_album = inspect_media(target.path).metadata.album
    menu = installer.build()
    assert menu is not None
    approve = menu_action(menu, "approve")
    assert approve is not None and approve.isEnabled()
    approve.trigger()

    def approved() -> bool:
        with window._session_factory() as session:
            row = IdentificationReviewRepository(session).get_approved_decision(
                target.path, target.candidate_id
            )
            return (
                row is not None
                and bool(row.keep_current_filename)
                and row.proposed_album == expected_album
            )

    qtbot.waitUntil(approved, timeout=12000)
    assert window.database_writer_state == "read_only"

    if not apply:
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=12000)
        # An approved song is no longer under To decide.
        queue = window.review_queue_controller
        queue.set_review_state_filter("approved")
        qtbot.waitUntil(lambda: queue.select_review_path(target.path), timeout=12000)
        original = target.path.read_bytes()
        menu = installer.build()
        assert menu is not None
        withdraw = menu_action(menu, "undo_decision")
        assert withdraw is not None and withdraw.isEnabled(), withdraw.toolTip()
        withdraw.trigger()
        qtbot.waitUntil(lambda: not approved(), timeout=12000)
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=12000)
        assert target.path.read_bytes() == original

    if apply:
        qtbot.waitUntil(lambda: not window.review_approvals_controller.busy(), timeout=12000)
        # An approved song is no longer under To decide.
        queue = window.review_queue_controller
        queue.set_review_state_filter("approved")
        qtbot.waitUntil(lambda: queue.select_review_path(target.path), timeout=12000)
        qtbot.waitUntil(
            lambda: not window.review_selection_controller.selection_pending,
            timeout=12000,
        )
        before = target.path.read_bytes()
        seen = []

        def accept(_window, spec, **_options):
            seen.append(spec)
            return True

        monkeypatch.setattr("beatneat.ui.server_review_apply.confirm_write", accept)
        menu = installer.build()
        assert menu is not None
        action = menu_action(menu, "apply")
        assert action is not None
        assert action.isEnabled(), action.toolTip()
        action.trigger()
        server_apply = window.review_apply_controller._server_apply
        assert server_apply is not None, window.status_label.text()
        qtbot.waitUntil(lambda: not server_apply.busy(), timeout=15000)
        assert "Apply finished." in window.status_label.text(), window.status_label.text()
        assert len(seen) == 1
        assert any(row.field == "Title" for row in seen[0].rows)
        assert target.path.read_bytes() != before
        assert "Undo" in window.status_label.text()

        window.navigation.setCurrentRow(Workspace.LIBRARY)
        inventory = window.library_page.inventory_table
        qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
        changed = next(
            row
            for row in range(window.inventory_model.rowCount())
            if window.inventory_model.record_at(row).path == target.path
        )
        inventory.selectRow(changed)
        menu = window.track_menu_controller.installers["library"].build()
        assert menu is not None
        undo = menu_action(menu, "undo_last_change")
        assert undo is not None and undo.isEnabled()
        monkeypatch.setattr("beatneat.ui.review_apply_controller.confirm_write", accept)
        undo.trigger()
        # Undo looks for the last change first, then asks.
        qtbot.waitUntil(lambda: undo_ended(window.review_apply_controller), timeout=15000)
        qtbot.waitUntil(lambda: not server_apply.busy(), timeout=15000)
        assert "Undo finished." in window.status_label.text(), window.status_label.text()
        assert len(seen) == 2
        assert target.path.read_bytes() == before


@pytest.mark.allow_loopback
def test_library_rename_and_undo_use_the_confirmed_server_receipt(
    qtbot: Any,
    verified_menu_window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    operation_timeouts: dict[str, list[float]],
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: table.model().rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    (source,) = window.library_actions_controller.selected_inventory_paths()
    original = source.read_bytes()
    confirmations = []
    warnings: list[str] = []

    def accept(_window, spec, **_options):
        confirmations.append(spec)
        return True

    monkeypatch.setattr("beatneat.ui.filename_rename_controller.confirm_write", accept)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, detail: warnings.append(detail)
    )
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    rename = menu_action(menu, "rename")
    assert rename is not None and rename.isEnabled(), rename.toolTip()
    rename.trigger()
    controller = window.filename_rename_controller
    qtbot.waitUntil(
        lambda: not (controller.preflight_job.active() or controller.mutation_job.active()),
        timeout=15000,
    )
    assert not warnings, warnings
    assert window.status_label.text().startswith("Filename update completed"), (
        window.status_label.text()
    )
    receipt = controller._last_filename_receipt
    assert receipt is not None
    (member,) = receipt.plan.members
    assert member.source.path == source
    assert member.target_path.read_bytes() == original
    assert not source.exists()
    assert len(confirmations) == 1

    controller.undo_last_filename_change()
    qtbot.waitUntil(lambda: not controller.mutation_job.active(), timeout=15000)
    assert not warnings, warnings
    assert window.status_label.text().startswith("Filename Undo completed"), (
        window.status_label.text()
    )
    assert len(confirmations) == 2
    assert source.read_bytes() == original
    assert not member.target_path.exists()
    assert operation_timeouts["library.rename.preview"] == [900.0]


@pytest.mark.allow_loopback
def test_library_fingerprint_menu_submits_only_the_selected_paths(
    qtbot: Any,
    verified_menu_window: MainWindow,
    selected_fingerprints: list[tuple[Path, ...]],
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: table.model().rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    expected = window.library_actions_controller.selected_inventory_paths()
    assert len(expected) == 1
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    action = menu_action(menu, "fingerprint")
    assert action is not None and action.isEnabled()
    action.trigger()

    qtbot.waitUntil(lambda: "Fingerprinting finished." in window.status_label.text(), timeout=12000)
    assert selected_fingerprints == [expected]


@pytest.mark.allow_loopback
def test_review_saves_one_or_many_standing_decisions_on_the_verified_writer(
    qtbot: Any, verified_menu_window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.REVIEW)
    table = window.review_page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    (path,) = window.library_actions_controller.selected_review_paths()
    original = path.read_bytes()
    note = "Hold this synthetic recording until a second source is ready."
    panel = window.review_page.reviewer_decision_panel

    def accept(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        dialog.note_edit.setPlainText(note)
        assert dialog.record_button.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RecordDecisionDialog, "exec", accept)
    installer = window.track_menu_controller.installers["review"]
    menu = installer.build()
    assert menu is not None
    entry = menu_action(menu, "record_decision")
    assert entry is not None and entry.isEnabled()
    decisions = entry.menu()
    assert decisions is not None
    action = menu_action(decisions, "recordHoldDecisionAction")
    assert action is not None and action.isEnabled()
    action.trigger()
    qtbot.waitUntil(lambda: not panel.runner.busy, timeout=12000)
    writer = window.writer_lease_controller.connect_tool_server()
    assert writer is not None
    result = writer.call("review.decisions.list", {"paths": [str(path)]})
    (saved,) = result["items"]
    assert saved["kind"] == "hold" and saved["note"] == note
    assert path.read_bytes() == original

    def accept_revoke(dialog: RevokeDecisionDialog) -> QDialog.DialogCode:
        assert dialog.decision_id() == saved["id"]
        dialog.reason_edit.setPlainText("The second source is ready.")
        assert dialog.revoke_button.isEnabled()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(RevokeDecisionDialog, "exec", accept_revoke)
    assert window.review_queue_controller.select_review_path(path)
    qtbot.waitUntil(panel.revoke_button.isEnabled, timeout=12000)
    menu = installer.build()
    assert menu is not None
    revoke = menu_action(menu, "revoke_standing_decision")
    assert revoke is not None and revoke.isEnabled()
    revoke.trigger()
    qtbot.waitUntil(lambda: not panel.runner.busy, timeout=12000)
    result = writer.call("review.decisions.list", {"paths": [str(path)], "statuses": ["revoked"]})
    assert [row["id"] for row in result["items"]] == [saved["id"]]
    assert path.read_bytes() == original

    table.selectAll()
    selected = window.reviewer_decisions_controller.review_decision_paths()
    originals = {track: track.read_bytes() for track in selected}
    assert len(selected) >= 2
    dialogs = []

    def accept_batch(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        for track in selected:
            assert str(track) in dialog.summary.text()
        dialogs.append(dialog)
        dialog.note_edit.setPlainText(note)
        assert dialog.record_button.isEnabled()
        return QDialog.DialogCode.Accepted

    def accept_after_selection_change(dialog: RecordDecisionDialog) -> QDialog.DialogCode:
        outcome = accept_batch(dialog)
        table.selectRow(0)
        return outcome

    monkeypatch.setattr(RecordDecisionDialog, "exec", accept_after_selection_change)
    menu = installer.build()
    assert menu is not None
    parent = menu_action(menu, "record_decision")
    assert parent is not None and parent.isEnabled()
    decisions = parent.menu()
    assert decisions is not None
    hold = menu_action(decisions, "recordHoldDecisionAction")
    assert hold is not None and hold.isEnabled()
    hold.trigger()
    qtbot.waitUntil(lambda: not panel.runner.busy, timeout=12000)
    assert len(dialogs) == 1, panel.status.text()
    assert "selection changed" in panel.status.text()
    refused = writer.call("review.decisions.list", {"statuses": ["active"]})
    assert refused["items"] == []

    monkeypatch.setattr(RecordDecisionDialog, "exec", accept_batch)
    table.selectAll()
    menu = installer.build()
    assert menu is not None
    parent = menu_action(menu, "record_decision")
    assert parent is not None and parent.menu() is not None
    hold = menu_action(parent.menu(), "recordHoldDecisionAction")
    assert hold is not None and hold.isEnabled()
    hold.trigger()
    qtbot.waitUntil(lambda: not panel.runner.busy, timeout=12000)
    assert len(dialogs) == 2, panel.status.text()
    result = writer.call("review.decisions.list", {"statuses": ["active"]})
    assert {Path(item["path"]) for item in result["items"]} == set(selected)
    assert all(item["kind"] == "hold" and item["note"] == note for item in result["items"])
    assert {track: track.read_bytes() for track in selected} == originals


@pytest.mark.allow_loopback
@pytest.mark.parametrize("entry", ("library", "tools"))
def test_playlist_recipe_uses_the_selected_track_on_the_verified_writer(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[LocalPlex, Path]],
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
) -> None:
    window = verified_menu_window
    plex, path = playlist_models[0]
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    row = next(
        i
        for i in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(i).path == path
    )
    table.selectRow(row)

    if entry == "tools":
        window.navigation.setCurrentRow(Workspace.TOOLS)
        window.tools_workspace.open_tool("plex_playlists")
    else:
        menu = window.track_menu_controller.installers["library"].build()
        assert menu is not None
        action = menu_action(menu, "plex_playlists")
        assert action is not None and action.isEnabled()
        action.trigger()
    # 0.9.11: the recipe builder is Build on the Playlists page.
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlaylistsPage) and page.view == BUILD
    dialog = page.builder
    assert isinstance(dialog, PlexPlaylistsDialog) and not dialog.isWindow()
    assert dialog._paths == (path,)
    qtbot.waitUntil(lambda: dialog.available and dialog._loaded, timeout=15_000)
    if entry == "tools":
        dialog.source.buttons["selected"].click()
    assert dialog.source.value() == "selected"
    assert dialog.destination.kind == "new"
    dialog.destination.name.setText("Synthetic selection")
    qtbot.waitUntil(dialog.apply_button.isEnabled, timeout=15_000)
    assert dialog.comparison.table.model().rowCount() == 1 and not plex.lists

    with monkeypatch.context() as changed:

        def lose_holder_during_confirmation(_parent, _spec):
            changed.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
            return True

        dialog._confirm = lose_holder_during_confirmation
        dialog.apply_button.click()
        assert not dialog._runner.busy and not plex.lists
        said = dialog.outcome.message_label.text()
        assert "Check the server" in said and "Take over writing" not in said

    qtbot.waitUntil(dialog.apply_button.isEnabled)
    reviewed = []

    def confirm(_parent, spec):
        reviewed.append(spec)
        return True

    dialog._confirm = confirm
    dialog.apply_button.click()
    qtbot.waitUntil(lambda: bool(plex.lists) and not dialog._runner.busy)
    assert [row.rating_key for row in plex.list_playlist_items("7")] == ["101"]
    qtbot.waitUntil(lambda: dialog.available and dialog.bar.undo_button.isEnabled())
    dialog.bar.undo_button.click()
    qtbot.waitUntil(lambda: not plex.lists and not dialog._runner.busy)
    assert len(reviewed) == 2


@pytest.mark.allow_loopback
def test_tools_conversion_preserves_its_verified_writer_through_apply_and_undo(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[LocalPlex, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for the synthetic conversion.")
    window = verified_menu_window
    _, seed_track = playlist_models[0]
    folder = seed_track.parent / "Conversion"
    folder.mkdir()
    source = folder / "Synthetic audio.wav"
    converted = source.with_suffix(".flac")
    write_wav(source, info={"INAM": "Synthetic title"})
    original = source.read_bytes()
    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace

    def check() -> SoundSteps:
        tools.open_tool("lossless")
        page = tools._sound_steps_page
        assert page is not None and page.chain.kinds == (StepKind.SAVE,)
        page.tracks.folder.setText(str(folder))
        page.tracks.choose("folder")
        settle(qtbot, page)
        page.summary.check_button.click()
        settle(qtbot, page, lambda: page.bar.apply_button.isEnabled())
        assert not converted.exists() and source.read_bytes() == original
        return page

    def accept_after_holder_loss(patch: pytest.MonkeyPatch):
        def confirm(_parent, _spec):
            patch.setattr(desktop_server, "live_holder_record", lambda _database: None)
            return True

        return confirm

    def said(page: SoundSteps) -> str:
        return page.outcome.message_label.text()

    page = check()
    with monkeypatch.context() as lost:
        page._confirm = accept_after_holder_loss(lost)
        page.bar.apply_button.click()
        settle(qtbot, page, lambda: "writer changed" in said(page))
        assert not converted.exists() and source.read_bytes() == original

    page._confirm = lambda *_args: True
    settle(qtbot, page, lambda: page.bar.apply_button.isEnabled())
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: page.bar.undo_button.isEnabled())
    assert converted.is_file() and source.read_bytes() == original

    with monkeypatch.context() as lost:
        page._confirm = accept_after_holder_loss(lost)
        page.bar.undo_button.click()
        settle(qtbot, page, lambda: "writer changed" in said(page))
        assert converted.is_file() and source.read_bytes() == original

    page._confirm = lambda *_args: True
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not converted.exists())
    assert source.read_bytes() == original


@pytest.mark.allow_loopback
@pytest.mark.parametrize("entry", ("library_menu", "tools"))
def test_writes_and_undoes_one_reviewed_cover_file_on_the_verified_writer(
    qtbot: Any,
    verified_menu_window: MainWindow,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    (path,) = window.library_actions_controller.selected_inventory_paths()
    original = path.read_bytes()
    cover = tmp_path / "reviewed-cover.png"
    Image.new("RGB", (700, 700), "navy").save(cover)

    if entry == "tools":
        window.tools_wiring.open_tool_window("cover_only")
        assert window.status_label.text() != (
            "The background server is writing. Use Take over writing to run this tool here."
        )
        page = window.tools_workspace.run_page
        assert page.adapter is not None and page.adapter.key == "cover_only"
        page.set_filter_values({"path": str(path)})
        page.audit()
    else:
        menu = window.track_menu_controller.installers["library"].build()
        assert menu is not None
        action = menu_action(menu, "write_cover")
        assert action is not None and action.isEnabled()
        action.trigger()
        page = window.tools_workspace.run_page
    qtbot.waitUntil(lambda: bool(page.rows) and not page.busy, timeout=15000)
    assert page.select_key(normalize_path(path))
    picker = _picker(page)
    # The server writes: only an image file can be chosen, and the other tabs say so.
    assert picker.source == "file"
    picker.show_source("url")
    assert picker.off.isVisibleTo(picker) and not picker.picker.isVisibleTo(picker)
    picker.picker.set_file(str(cover))
    picker.show_source("file")
    picker.use.click()
    qtbot.waitUntil(lambda: not picker._runner.busy, timeout=15000)
    assert page.apply_button.isEnabled(), picker.status.text()
    assert path.read_bytes() == original
    if entry == "tools":
        with monkeypatch.context() as lost:

            def accept_after_holder_loss(_parent, _spec):
                lost.setattr(desktop_server, "live_holder_record", lambda _database: None)
                return True

            page._confirm = accept_after_holder_loss
            page.apply_button.click()
            qtbot.waitUntil(lambda: not page.busy, timeout=15000)
            assert "writer changed" in page.message_label.text().lower()
            assert path.read_bytes() == original
        # A write that broke off gives back its track without the tick: the person decides anew.
        assert not page.checked_rows()
        page.set_checked([normalize_path(path)])
        assert page.apply_button.isEnabled(), page.message_label.text()
    confirmations = []

    def confirm(_parent, spec):
        confirmations.append(spec)
        return True

    page._confirm = confirm
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy, timeout=20000)
    actual = read_media_embedded_front_cover(path)
    assert actual is not None and actual.data == cover.read_bytes(), page.message_label.text()
    assert page.undo_button.isEnabled(), page.message_label.text()
    page.undo()
    qtbot.waitUntil(lambda: not page.busy, timeout=15000)
    assert path.read_bytes() == original
    assert len(confirmations) == 2


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ("media_servers",), indirect=True)
def test_other_media_servers_refreshes_the_exact_receipt_from_tools_and_activity(
    qtbot: Any,
    verified_menu_window: MainWindow,
    media_refreshes: list[tuple[MediaChange, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window = verified_menu_window
    entry = next(
        item
        for item in read_activity(window._session_factory).entries
        if item.journal == "file" and item.writes_files and len(item.operation_ids) == 1
    )
    (receipt_id,) = entry.operation_ids
    expected = tuple(media_changes_for_operation(window._session_factory, receipt_id))
    assert expected
    before = {path: Path(path).read_bytes() for path, _kind in expected if Path(path).exists()}
    assert before

    window.tools_wiring.open_tool("media_servers")
    page = window.tools_workspace.run_page
    asked: list[bool] = []

    def confirm(_parent: Any, spec: Any) -> bool:
        assert len(media_refreshes) == len(asked)  # Nothing is sent before the answer.
        asked.append(spec.no_undo)
        return True

    monkeypatch.setattr(page, "_confirm", confirm)
    page.set_filter_values({"task": "refresh"})
    page.set_filter_values({"scope": "one", "scope_value": receipt_id})
    page.audit()
    qtbot.waitUntil(lambda: not page.busy, timeout=12000)
    assert [row.key for row in page.rows] == [receipt_id], page.headline_label.text()
    assert not page.checked_rows()  # a request can't be taken back: the person ticks it
    page.set_checked([receipt_id])
    assert page.apply_button.isEnabled(), page.message_label.text()
    assert not media_refreshes
    with monkeypatch.context() as lost:
        lost.setattr(desktop_server, "live_holder_record", lambda _database: None)
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy, timeout=12000)
        # The click plans first, and the plan needs the writer that the check had.
        said = page.message_label.text()
        assert "no longer holds" in said and "Nothing was written" in said
    assert not media_refreshes

    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy, timeout=12000)
    assert media_refreshes == [expected]
    assert page._undo_operation is None

    shortcut = window.track_menu_controller._review_server_refresh_item(entry)
    assert shortcut is not None
    shortcut.trigger()
    qtbot.waitUntil(lambda: not page.busy, timeout=12000)
    assert [row.key for row in page.rows] == [receipt_id], page.headline_label.text()
    assert not page.checked_rows()  # a request can't be taken back: the person ticks it
    page.set_checked([receipt_id])
    assert media_refreshes == [expected]
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy, timeout=12000)
    assert media_refreshes == [expected, expected]
    assert asked == [True, True]
    assert page._undo_operation is None
    assert {path: Path(path).read_bytes() for path in before} == before


@pytest.mark.allow_loopback
def test_library_recovers_the_exact_selected_file_on_the_verified_writer(
    qtbot: Any,
    verified_menu_window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    operation_timeouts: dict[str, list[float]],
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    (path,) = window.library_actions_controller.selected_inventory_paths()
    original = path.read_bytes()
    confirmations = []
    warnings: list[str] = []

    def confirm(_parent, spec, **_options):
        confirmations.append(spec)
        return True

    monkeypatch.setattr("beatneat.ui.library_delete_controller.confirm_write", confirm)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, detail: warnings.append(detail)
    )
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    action = menu_action(menu, "recycle")
    assert action is not None and action.isEnabled()
    action.trigger()
    qtbot.waitUntil(
        lambda: not path.exists() or bool(warnings),
        timeout=15000,
    )
    qtbot.waitUntil(lambda: not window.library_delete_controller.job.active(), timeout=15000)
    assert not warnings, warnings
    assert not path.exists()
    ((operation, recorded),) = window.library_delete_controller._managed_removals.items()
    assert recorded == path

    window.library_delete_controller.undo_library_removal((operation,))
    qtbot.waitUntil(lambda: path.exists() or bool(warnings), timeout=15000)
    qtbot.waitUntil(lambda: not window.library_delete_controller.job.active(), timeout=15000)
    assert not warnings, warnings
    assert path.read_bytes() == original
    assert len(confirmations) == 2
    assert operation_timeouts["library.delete.preview"] == [900.0]
    assert operation_timeouts["library.recovery.restore.preview"] == [900.0]


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    ("tool", "page_type"), (("audio_leveling", LevelingWorkbench), ("tempo_key", TempoKeyWorkbench))
)
def test_library_audio_menu_plans_only_the_selected_tracks_on_the_verified_writer(
    qtbot: Any, verified_menu_window: MainWindow, tool: str, page_type: type
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    table = window.library_page.inventory_table
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    table.selectRow(0)
    selected = window.library_actions_controller.selected_inventory_paths()
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    action = menu_action(menu, tool)
    assert action is not None and action.isEnabled()
    action.trigger()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, MeasuringPage) and isinstance(page, page_type)
    settle(qtbot, page, lambda: page._counted is not None)
    assert isinstance(page._service, ToolServerService), page.outcome.message_label.text()
    assert page.tracks.selected == selected
    assert tuple(map(Path, _measured_paths(page))) == selected


def _measured_paths(page: MeasuringPage) -> list[str]:
    """The tracks that Measure would take."""

    return list(page.request_scope(page.request())["paths"])


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["audio_tools"], indirect=True)
def test_tools_audio_catalog_writes_and_undoes_only_selected_tracks_on_the_verified_writer(
    qtbot: Any, verified_menu_window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    model = window.inventory_model
    qtbot.waitUntil(lambda: model.rowCount() >= 4, timeout=12_000)
    row = next(
        i for i in range(model.rowCount()) if model.record_at(i).path.name == _LEVELING_SOURCE
    )
    source = model.record_at(row).path
    originals = {
        model.record_at(i).path: model.record_at(i).path.read_bytes()
        for i in range(model.rowCount())
    }
    original = originals[source]
    audio = media_audio_payload_digest(source)
    window.library_page.inventory_table.selectRow(row)
    assert window.library_actions_controller.selected_inventory_paths() == (source,)

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    tools._finder.setText("Audio leveling")
    tools.rows["sound_workshop"].open_button.click()
    leveling = tools.pages.currentWidget()
    assert isinstance(leveling, LevelingWorkbench), window.status_label.text()
    assert leveling.method_buttons["mp3"].isChecked()
    leveling.header.back_button.click()

    tools._finder.setText("loudness tags")
    tools.list_page.results.rows[0].click()
    assert tools.pages.currentWidget() is leveling
    assert leveling.method_buttons["tags"].isChecked()
    # A single highlighted row is not a choice of scope from the directory.
    leveling.tracks.choose("paths")
    settle(qtbot, leveling, lambda: leveling._counted is not None)
    assert isinstance(leveling._service, ToolServerService)
    assert tuple(map(Path, _measured_paths(leveling))) == (source,)
    leveling.summary.check_button.click()
    settle(qtbot, leveling, lambda: leveling.stage == "review")
    assert [row.key for row in leveling.chosen] == [str(source)]
    assert source.read_bytes() == original

    leveling._confirm = lambda _parent, spec: spec.confirm_label == "Apply leveling"
    leveling.bar.apply_button.click()
    settle(qtbot, leveling, lambda: bool(leveling.changes))
    assert "REPLAYGAIN_TRACK_GAIN" in read_loudness_tags(source)
    assert media_audio_payload_digest(source) == audio

    def confirm_undo(_parent: object, _spec: WriteConfirmationSpec) -> bool:
        assert source.read_bytes() != original
        return True

    with monkeypatch.context() as lost:

        def accept_after_holder_loss(parent: object, spec: WriteConfirmationSpec) -> bool:
            lost.setattr(desktop_server, "live_holder_record", lambda _database: None)
            return confirm_undo(parent, spec)

        leveling._confirm = accept_after_holder_loss
        leveling.bar.undo_button.click()
        settle(
            qtbot,
            leveling,
            lambda: "writer changed" in leveling.outcome.message_label.text(),
        )
        assert "REPLAYGAIN_TRACK_GAIN" in read_loudness_tags(source)
        assert leveling.changes

    leveling._confirm = confirm_undo
    leveling.bar.undo_button.click()
    settle(qtbot, leveling, lambda: not leveling.changes)
    assert source.read_bytes() == original
    leveling.header.back_button.click()
    assert tools.pages.currentWidget().objectName() == "toolsListPage"

    window.library_page.show_tracks_in_library((source,), "Fixture", source="Test")
    qtbot.waitUntil(
        lambda: window.library_actions_controller.selected_inventory_paths() == (source,)
    )
    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools._finder.clear()
    monkeypatch.setattr(tempo_key_workbench, "addon_available", lambda _name: True)
    tools.rows["tempo_key"].open_button.click()
    tempo_key = tools.pages.currentWidget()
    assert isinstance(tempo_key, TempoKeyWorkbench), window.status_label.text()
    settle(qtbot, tempo_key, lambda: tempo_key._counted is not None)
    assert isinstance(tempo_key._service, ToolServerService)
    assert tuple(map(Path, _measured_paths(tempo_key))) == (source,)
    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: False)
    tempo_key.summary.check_button.click()
    settle(
        qtbot,
        tempo_key,
        lambda: "needs the audio-analysis add-on" in tempo_key.outcome.message_label.text(),
    )
    assert source.read_bytes() == original

    def estimate(path: Path, **_options: object) -> TempoKeyMeasurement:
        assert path == source
        return TempoKeyMeasurement(
            "measured", 123.4, "F# minor", 45.0, (sha256(b"fixture PCM").hexdigest(),)
        )

    monkeypatch.setattr(tempo_key_batch, "analysis_available", lambda: True)
    monkeypatch.setattr(tempo_key_batch, "analyse_file", estimate)
    tempo_key.header.back_button.click()
    assert tools.pages.currentWidget().objectName() == "toolsListPage"
    tools.rows["tempo_key"].open_button.click()
    settle(qtbot, tempo_key, lambda: tempo_key._counted is not None)
    # The measurement that could not start kept its scope, so the page asks before it goes on.
    with answer_with(start="continue") as asked:
        tempo_key.summary.check_button.click()
    assert len(asked) == 1
    settle(qtbot, tempo_key, lambda: tempo_key.stage == "review")
    # Nothing starts ticked: the person chooses what to write.
    assert not tempo_key.chosen
    tempo_key.bar.all_button.click()
    assert [row.key for row in tempo_key.chosen] == [str(source)]

    def confirm_tags(_parent: object, spec: WriteConfirmationSpec) -> bool:
        assert spec.confirm_label == "Apply tags"
        assert {row.tooltip for row in spec.rows} == {str(source)}
        assert source.read_bytes() == original
        return True

    with monkeypatch.context() as lost:

        def accept_tags_after_holder_loss(parent: object, spec: WriteConfirmationSpec) -> bool:
            lost.setattr(desktop_server, "live_holder_record", lambda _database: None)
            return confirm_tags(parent, spec)

        tempo_key._confirm = accept_tags_after_holder_loss
        tempo_key.bar.apply_button.click()
        settle(
            qtbot,
            tempo_key,
            lambda: "writer changed" in tempo_key.outcome.message_label.text(),
        )
        assert source.read_bytes() == original
        assert not tempo_key.changes

    tempo_key._confirm = confirm_tags
    tempo_key.bar.apply_button.click()
    settle(qtbot, tempo_key, lambda: bool(tempo_key.changes))
    assert read_musical_tags(source) == {"bpm": ("123",), "initial_key": ("F#m",)}
    assert media_audio_payload_digest(source) == audio
    tempo_key._confirm = lambda _parent, _spec: True
    tempo_key.bar.undo_button.click()
    settle(qtbot, tempo_key, lambda: not tempo_key.changes)
    assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.allow_loopback
@pytest.mark.parametrize(
    ("verified_menu_window", "key"),
    [(key, key) for key in ("duration_header", "flac_rebuild", "final_frames")],
    indirect=["verified_menu_window"],
    ids=["duration_header", "flac_rebuild", "final_frames"],
)
def test_shared_tool_repairs_and_restores_exact_bytes_on_the_held_writer(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[LocalPlex, Path]],
    monkeypatch: pytest.MonkeyPatch,
    key: str,
) -> None:
    window = verified_menu_window
    _plex, song = playlist_models[0]
    original = song.read_bytes()
    untouched = song.with_name("Proposal 1.mp3")
    untouched_bytes = untouched.read_bytes()
    window.library_page.show_tracks_in_library((song,), "Fixture", source="Test")
    qtbot.waitUntil(lambda: window.library_actions_controller.selected_inventory_paths() == (song,))
    window.navigation.setCurrentRow(Workspace.TOOLS)
    # 0.9.10: Repair files took in the four repairs; the old key opens it with its repair only.
    window.tools_workspace.open_tool(key)
    page = window.tools_workspace.run_page
    assert page.adapter is not None, window.status_label.text()
    assert page.adapter.key == "repair_files"
    page.set_filter_values({"scope": "selected"})
    page.audit_button.click()
    qtbot.waitUntil(lambda: not page.busy and len(page.rows) == 1, timeout=20_000)
    assert page.rows[0].key == str(song)
    # Sound may be missing at a broken ending: that repair waits for the person's own tick.
    assert page.rows[0].needs_choice == (key == "final_frames")
    if key == "final_frames":
        assert not page.checked_rows()
        page.set_checked([page.rows[0].key])
    assert page.apply_button.isEnabled(), page.apply_button.toolTip()
    assert song.read_bytes() == original
    confirmations: list[WriteConfirmationSpec] = []

    with monkeypatch.context() as changed:

        def writer_changed_during_confirmation(_page, spec):
            confirmations.append(spec)
            changed.setattr(window.writer_lease_controller, "tool_server_holder", lambda: None)
            return True

        page._confirm = writer_changed_during_confirmation
        page.apply_button.click()
        qtbot.waitUntil(lambda: not page.busy and len(confirmations) == 1, timeout=20_000)
        assert song.read_bytes() == original

    def confirm(_page, spec):
        confirmations.append(spec)
        return True

    page._confirm = confirm
    assert page.apply_button.isEnabled(), page.apply_button.toolTip()
    page.apply_button.click()
    qtbot.waitUntil(lambda: not page.busy and page.undo_button.isEnabled(), timeout=45_000)
    assert song.read_bytes() != original

    undo_operation = "audio.repair.undo" if key == "final_frames" else "audio.lossless_repairs.undo"
    receipt = next(
        entry
        for entry in read_activity(window._session_factory).entries
        if entry.undo_operation == undo_operation
    )
    assert receipt.tracks[0].path == str(song)
    assert receipt.undo_operation_id is not None
    repaired = song.read_bytes()
    with monkeypatch.context() as changed:
        page._confirm = writer_changed_during_confirmation
        page.undo_button.click()
        assert not page.busy and song.read_bytes() == repaired

    page._confirm = confirm
    page.undo_button.click()
    qtbot.waitUntil(lambda: not page.busy and not page.undo_button.isEnabled(), timeout=20_000)
    assert len(confirmations) == 4
    assert {row.tooltip for spec in confirmations for row in spec.rows} == {str(song)}
    assert song.read_bytes() == original
    assert untouched.read_bytes() == untouched_bytes
    assert window.database_writer_state == "read_only"


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["mood_tools"], indirect=True)
# 0.8.61: no Stop; Pause keeps the run for Continue (Cancel discards it).
@pytest.mark.parametrize("control", ["pause"], ids=["pause"])
def test_tools_mood_resumes_the_verified_run_and_applies_one_exact_tag(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[LocalPlex, Path]],
    monkeypatch: pytest.MonkeyPatch,
    control: str,
) -> None:
    from beatneat.automation import mood_operations

    window = verified_menu_window
    _plex, source = playlist_models[0]
    other = source.with_name("Proposal 1.mp3")
    originals = {path: path.read_bytes() for path in (source, other)}
    audio = media_audio_payload_digest(source)
    window.library_page.show_tracks_in_library((source, other), "Fixture", source="Test")
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() == 2, timeout=12_000)
    window.library_page.inventory_table.selectAll()
    qtbot.waitUntil(
        lambda: set(window.library_actions_controller.selected_inventory_paths()) == set(originals),
        timeout=12_000,
    )

    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace
    tools.rows["mood"].open_button.click()
    page = tools.pages.currentWidget()
    assert isinstance(page, MoodPage), window.status_label.text()
    settle(qtbot, page, page.summary.check_button.isEnabled)
    entered, release = threading.Event(), threading.Event()
    measured: list[Path] = []

    def decode(path: Path, **options: Any) -> bytes:
        measured.append(path)
        if len(measured) == 2:
            entered.set()
            assert release.wait(20)
            assert options["is_cancelled"]()
        return b"fixture pcm"

    monkeypatch.setattr(mood_operations, "decode_window", decode)
    page.summary.check_button.click()
    pause_button = page.run_line.pause_button
    try:
        qtbot.waitUntil(lambda: entered.is_set() and pause_button.isEnabled(), timeout=15_000)
        assert isinstance(page._service, ToolServerService)
        original_run = page.run["run_id"]
        assert set(map(Path, page.run["arguments"]["scope"]["paths"])) == set(originals)
        pause_button.click()
        qtbot.waitUntil(
            lambda: not page._runner.busy and page.run.get("control") == control, timeout=12_000
        )
    finally:
        release.set()
    qtbot.waitUntil(page.run_line.continue_button.isEnabled, timeout=15_000)
    assert page.run["status"] == "paused" and page.stage == "paused"
    page.run_line.continue_button.click()
    settle(qtbot, page, lambda: page.stage == "review" and page.model.rowCount() == 2)
    assert page.run["run_id"] == original_run
    assert set(measured[:2]) == set(originals)
    assert measured[2:] == [measured[1]]
    assert {path: path.read_bytes() for path in originals} == originals

    def only_the_source() -> None:
        settle(qtbot, page, lambda: page.stage == "review")
        page.model.set_ticks([str(source)])

    def confirm(_parent: object, spec: WriteConfirmationSpec) -> bool:
        assert spec.confirm_label == "Fill 1 mood tag"
        assert [(row.field, row.before, row.after, row.tooltip) for row in spec.rows] == [
            ("Mood tag", None, "Upbeat", str(source)),
        ]
        return True

    only_the_source()
    with monkeypatch.context() as lost:

        def accept_after_holder_loss(parent: object, spec: WriteConfirmationSpec) -> bool:
            lost.setattr(desktop_server, "live_holder_record", lambda _database: None)
            return confirm(parent, spec)

        page._confirm = accept_after_holder_loss
        page.bar.apply_button.click()
        settle(qtbot, page, lambda: "writer changed" in page.outcome.message_label.text())
        assert {path: path.read_bytes() for path in originals} == originals

    only_the_source()
    page._confirm = confirm
    page.bar.apply_button.click()
    settle(qtbot, page, lambda: bool(page.changes))
    assert list(page.changes) == [str(source)]
    assert read_musical_tags(source, include_mood=True)["mood"] == ("Upbeat",)
    assert media_audio_payload_digest(source) == audio
    assert other.read_bytes() == originals[other]

    settle(qtbot, page, lambda: page.stage == "review")
    page._confirm = lambda _parent, spec: spec.confirm_label.startswith("Undo")
    page.bar.undo_button.click()
    settle(qtbot, page, lambda: not page.changes)
    assert {path: path.read_bytes() for path in originals} == originals


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["mood_tools"], indirect=True)
def test_tools_mood_requires_the_held_writers_installed_addon(
    qtbot: Any,
    verified_menu_window: MainWindow,
    playlist_models: list[tuple[LocalPlex, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from beatneat.audio.mood_signal import ADDON_REQUIRED
    from beatneat.automation import mood_operations
    from beatneat.ui import mood_page

    window = verified_menu_window
    _plex, source = playlist_models[0]
    original = source.read_bytes()
    window.library_page.show_tracks_in_library((source,), "Fixture", source="Test")
    qtbot.waitUntil(
        lambda: window.library_actions_controller.selected_inventory_paths() == (source,),
        timeout=12_000,
    )
    window.navigation.setCurrentRow(Workspace.TOOLS)
    tools = window.tools_workspace

    with monkeypatch.context() as unavailable:
        unavailable.setattr(mood_page, "mood_addon_available", lambda: False)
        tools.rows["mood"].open_button.click()
        page = tools.pages.currentWidget()
        assert isinstance(page, MoodPage), window.status_label.text()
        settle(qtbot, page)
        assert "needs the mood add-on" in page.summary.note_label.text()
        assert not page.addon_button.isHidden()
        assert not page.summary.check_button.isEnabled()
        page.back_requested.emit()

    # The window looks again for the add-on each time the tool opens; the server has its own.
    page._addon_available = lambda: True

    checked = threading.Event()

    def missing_server_addon() -> bool:
        checked.set()
        return False

    monkeypatch.setattr(mood_operations, "mood_addon_available", missing_server_addon)
    tools.rows["mood"].open_button.click()
    assert tools.pages.currentWidget() is page
    settle(qtbot, page, page.summary.check_button.isEnabled)
    page.summary.check_button.click()
    qtbot.waitUntil(lambda: checked.is_set() and not page._runner.busy, timeout=15_000)
    # 0.8.66: the server's own reason and next step, not only that it refused.
    assert isinstance(page._service, ToolServerService)
    assert page.outcome.message_label.text() == ADDON_REQUIRED
    assert not page.run
    assert source.read_bytes() == original


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["full_auto_companions"], indirect=True)
@pytest.mark.parametrize(
    "decision", ["decline", "holder_lost", "companion_changed", "destination_appeared", "accept"]
)
def test_verified_full_auto_requires_exact_companion_confirmation(
    qtbot: Any,
    verified_menu_window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    decision: str,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    source_row = next(
        row
        for row in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(row).path.name == "Proposal 1.mp3"
    )
    source = window.inventory_model.record_at(source_row).path
    sidecar = source.with_suffix(".lrc")
    original = source.read_bytes()
    sidecar_bytes = sidecar.read_bytes()
    inventory = window.library_page.inventory_table
    inventory.selectRow(source_row)
    seen = []
    fail = []
    occupied: list[Path] = []

    def confirm(_parent, spec, **_options):
        assert spec.confirm_label == "Start Full Auto"
        seen.append(spec)
        if decision == "holder_lost":
            monkeypatch.setattr(desktop_server, "live_holder_record", lambda _db: None)
        if decision == "companion_changed":
            sidecar.write_bytes(b"Synthetic changed lyrics during consent")
        if decision == "destination_appeared":
            occupied.extend(Path(row.after) for row in spec.rows if row.field == "Track location")
            for path in occupied:
                path.write_bytes(b"Synthetic destination occupant")
        return decision != "decline"

    monkeypatch.setattr("beatneat.ui.full_auto_controller.confirm_write", confirm)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, detail: fail.append(detail)
    )
    menu = window.track_menu_controller.installers["library"].build()
    assert menu is not None
    action = menu_action(menu, "full_auto")
    assert action is not None and action.isEnabled(), action.toolTip()
    action.trigger()
    assert window.full_auto_controller.job.thread is not None, window.status_label.text()
    qtbot.waitUntil(lambda: window.full_auto_controller.job.thread is None, timeout=18000)
    assert len(seen) == 1
    destinations = {
        Path(row.after)
        for row in seen[0].rows
        if row.field == "Companion file" and Path(row.before) == sidecar
    }
    assert destinations and sidecar not in destinations
    assert {
        Path(row.after).with_suffix(".lrc")
        for row in seen[0].rows
        if row.field == "Track location" and Path(row.before) == source
    } == destinations
    if decision == "accept":
        assert not fail
        assert not source.exists() and not sidecar.exists()
        (target_sidecar,) = [path for path in destinations if path.exists()]
        assert target_sidecar.read_bytes() == sidecar_bytes
        target_path = target_sidecar.with_suffix(".mp3")
        qtbot.waitUntil(
            lambda: any(
                window.inventory_model.record_at(row).path == target_path
                for row in range(window.inventory_model.rowCount())
            ),
            timeout=12000,
        )
        qtbot.waitUntil(
            lambda: (
                window._last_file_receipt is not None
                and window._last_file_receipt.target_path == target_path
            ),
            timeout=12000,
        )
        inventory.selectRow(
            next(
                row
                for row in range(window.inventory_model.rowCount())
                if window.inventory_model.record_at(row).path == target_path
            )
        )
        menu = window.track_menu_controller.installers["library"].build()
        assert menu is not None
        undo = menu_action(menu, "undo_last_change")
        assert undo is not None and undo.isEnabled()
        # The last change is the whole Full Auto run: Activity asks, and takes it back.
        questions: list[WriteConfirmationSpec] = []

        def agree(_parent: Any, spec: WriteConfirmationSpec, **_options: Any) -> bool:
            questions.append(spec)
            return True

        monkeypatch.setattr("beatneat.ui.activity_wiring.confirm_write", agree)
        undo.trigger()
        qtbot.waitUntil(lambda: source.exists() and sidecar.exists(), timeout=15000)
        qtbot.waitUntil(lambda: not window.activity_controller._undo_runner.busy, timeout=15000)
        assert len(questions) == 1
        assert not target_path.exists() and not target_sidecar.exists()
        assert source.read_bytes() == original
        assert sidecar.read_bytes() == sidecar_bytes
    else:
        assert source.read_bytes() == original
        assert not any(path.exists() for path in destinations)
        assert all(path.read_bytes() == b"Synthetic destination occupant" for path in occupied)
        if decision == "decline":
            assert not fail
            assert "cancelled before writing" in window.status_label.text()
            assert sidecar.read_bytes() == sidecar_bytes
        else:
            assert fail
            assert sidecar.read_bytes() == (
                b"Synthetic changed lyrics during consent"
                if decision == "companion_changed"
                else sidecar_bytes
            )


@pytest.mark.allow_loopback
@pytest.mark.parametrize("verified_menu_window", ["full_auto_durable"], indirect=True)
@pytest.mark.parametrize(
    ("control_action", "next_action"),
    [
        # 0.8.61: no Stop. Pause keeps the run paused on the server; ending after the current
        # track (the old Stop, and closing the window) pauses it too; Cancel ends it.
        ("pause", "continue"),
        ("stop_after_current", "continue"),
        ("pause", "cancel"),
        ("pause", "new"),
    ],
)
def test_verified_full_auto_can_continue_or_end_a_paused_run(
    qtbot: Any,
    verified_menu_window: MainWindow,
    full_auto_signals: tuple[threading.Event, threading.Event],
    monkeypatch: pytest.MonkeyPatch,
    control_action: str,
    next_action: str,
) -> None:
    window = verified_menu_window
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() >= 2, timeout=12000)
    paths = tuple(
        window.inventory_model.record_at(row).path
        for row in range(window.inventory_model.rowCount())
        if window.inventory_model.record_at(row).path.name in {"Proposal 1.mp3", "Proposal 2.mp3"}
    )
    window.library_page.show_tracks_in_library(paths, "Synthetic consent set", source="Test")
    qtbot.waitUntil(
        lambda: set(window.library_actions_controller.selected_inventory_paths()) == set(paths),
        timeout=12000,
    )
    entered, release = full_auto_signals
    confirmations: list[WriteConfirmationSpec] = []
    failures = []

    def confirm(_parent, spec, **_options):
        first = not confirmations or next_action == "new"
        assert spec.confirm_label == f"{'Start' if first else 'Continue'} Full Auto"
        confirmations.append(spec)
        return next_action != "continue" or len(confirmations) != 2

    real_control = desktop_server.DesktopServer.control

    def control(writer, run_id, action):
        result = real_control(writer, run_id, action)
        if action == "pause":
            release.set()
        return result

    monkeypatch.setattr("beatneat.ui.full_auto_controller.confirm_write", confirm)
    monkeypatch.setattr(desktop_server.DesktopServer, "control", control)
    monkeypatch.setattr(
        window, "_show_operation_warning", lambda _title, detail: failures.append(detail)
    )
    controller = window.full_auto_controller
    try:
        controller.start_full_auto_processing()
        qtbot.waitUntil(entered.is_set, timeout=12000)
        if control_action == "pause":
            controller.pause_full_auto_processing()
        else:
            controller.stop_full_auto_processing_after_current()
        assert not controller.job.cancel_requested
        qtbot.waitUntil(lambda: not controller.job.active(), timeout=18000)
    finally:
        release.set()

    server = controller._full_auto_server
    assert server is not None and server.paused_run
    assert not failures
    run_id = server.paused_run
    first_segment = server.writer.get(run_id)
    assert first_segment["status"] == "paused" and first_segment["segment"] == 1
    assert first_segment["stop_reason"] == "paused"
    assert len(server.remaining_paths) == 1
    (remaining,) = server.remaining_paths
    assert remaining.exists() and remaining.with_suffix(".lrc").exists()
    panel = window.library_page.full_auto_decision_panel
    assert panel.continue_button.isEnabled()
    if next_action == "cancel":
        assert panel.cancel_button.isEnabled()
        # Cancel asks first, in plain words, and says the written tracks stay with Undo.
        with answer_with(cancel=True) as asked:
            panel.cancel_button.click()
        assert len(asked) == 1 and "Undo" in asked[0].detail
        qtbot.waitUntil(lambda: controller.end_job.thread is None, timeout=18000)
        ended = server.writer.get(run_id)
        assert ended["status"] == "cancelled" and ended["result"] == first_segment["result"]
        assert not panel.continue_button.isEnabled()
        assert remaining.exists() and remaining.with_suffix(".lrc").exists()
        return
    if next_action == "new":
        monkeypatch.setattr(
            window.library_actions_controller, "selected_inventory_paths", lambda: (remaining,)
        )
        answers = iter((QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes))
        monkeypatch.setattr(QMessageBox, "question", lambda *_: next(answers))
        controller.start_full_auto_processing()
        assert server.writer.get(run_id)["status"] == "paused"
        assert panel.continue_button.isEnabled()

        submit = desktop_server.DesktopServer.submit
        fresh_runs = []

        def submit_fresh(writer, operation, arguments):
            assert writer.get(run_id)["status"] == "cancelled"
            submitted = submit(writer, operation, arguments)
            fresh_runs.append(submitted["run_id"])
            return submitted

        monkeypatch.setattr(desktop_server.DesktopServer, "submit", submit_fresh)
        controller.start_full_auto_processing()
        qtbot.waitUntil(lambda: bool(fresh_runs) or bool(failures), timeout=18000)
        qtbot.waitUntil(lambda: not controller.job.active(), timeout=18000)
        assert not failures
        assert len(fresh_runs) == 1 and fresh_runs[0] != run_id
        assert server.writer.get(fresh_runs[0])["status"] == "completed"
        assert server.writer.get(run_id)["result"] == first_segment["result"]
        assert not remaining.exists() and not remaining.with_suffix(".lrc").exists()
        return

    panel.continue_button.click()
    qtbot.waitUntil(lambda: not controller.job.active(), timeout=18000)
    assert len(confirmations) == 2
    assert server.writer.get(run_id)["segment"] == 1
    assert remaining.exists() and remaining.with_suffix(".lrc").exists()
    assert panel.continue_button.isEnabled()

    panel.continue_button.click()
    qtbot.waitUntil(lambda: not controller.job.active(), timeout=18000)
    assert not failures
    assert len(confirmations) == 3
    assert {Path(row.before) for row in confirmations[2].rows if row.field == "Track location"} == {
        remaining
    }
    resumed = server.writer.get(run_id)
    assert resumed["status"] == "completed" and resumed["segment"] == 2
    assert panel.progress.value() == panel.progress.maximum() == 2
    assert "2 written" in panel.headline.text()
    assert not remaining.exists() and not remaining.with_suffix(".lrc").exists()


@pytest.mark.allow_loopback
@pytest.mark.parametrize("entry", ("library", "review"))
def test_plex_playlist_menu_without_selection_imports_the_accepted_filter(
    qtbot: Any,
    verified_menu_window: MainWindow,
    monkeypatch: pytest.MonkeyPatch,
    entry: str,
) -> None:
    from beatneat.domain.library import InventoryFilter

    window = verified_menu_window
    origin = Workspace.LIBRARY if entry == "library" else Workspace.REVIEW
    window.navigation.setCurrentRow(origin)
    if entry == "library":
        monkeypatch.setattr(
            type(window.inventory_model),
            "shown_filter",
            property(lambda _model: InventoryFilter(text="Harbor", formats=("mp3",))),
        )
        window.library_page.inventory_table.clearSelection()
    else:
        window.review_page.review_table.clearSelection()
        window.review_page.review_search_box.setText("Harbor")
        qtbot.waitUntil(
            lambda: window.review_queue_controller.playlist_filter().terms == ("harbor",),
            timeout=12_000,
        )
    menu = window.track_menu_controller.installers[entry].build()
    assert menu is not None
    action = menu_action(menu, "plex_playlists")
    assert action is not None and action.isEnabled()
    group = menu_action(menu, "more").menu() if entry == "review" else menu
    assert action in group.actions()
    tools = menu_action(menu, "open_in_tool")
    assert tools is not None and not tools.isEnabled()
    assert menu_action(tools.menu(), "plex_playlists") is None
    action.trigger()
    page = window.tools_workspace.pages.currentWidget()
    assert isinstance(page, PlaylistsPage) and page.view == BUILD
    dialog = page.builder
    assert isinstance(dialog, PlexPlaylistsDialog)
    qtbot.waitUntil(lambda: dialog._source_filter is not None and dialog.available, timeout=12_000)
    assert dialog.destination.kind == "new" and dialog.source.value() == "rules"
    assert dialog._source_filter["source"] == entry
    if entry == "library":
        assert dialog._source_filter["filter"]["text"] == "Harbor"
        assert dialog._source_filter["filter"]["formats"] == ["mp3"]
    else:
        assert dialog._source_filter["terms"] == ["harbor"]
