"""0.7.71 (part D), desktop: settings that really control the logic they claim to.

Each test fails on ``85fc261`` (the merged 0.7.71 parts A-C):

* Embedding (``embed_artwork``) off did not stop Approve & Apply from embedding the cover a
  reviewer selected (the bundle checked only the backup directory).
* Reduced motion (``reduced_motion``) was read by nothing: busy bars moved and menus, lists and
  tooltips slid or faded whatever its value.
* Diagnostics (``diagnostics_enabled``) opened a log nothing wrote to.
* Test & Discover tried two hard-coded machine folders (a NAS share and a mapped drive) for
  the Plex mapping.
"""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TPE1
from PIL import Image
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QProgressBar
from tests.ui.test_main_window import _seed_review_candidate

from beatneat.application.plex_integration import PlexLibrary
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.logging import configure_logging
from beatneat.ui import artwork_apply_controller, plex_sync_controller, review_apply_controller
from beatneat.ui.main_window import MainWindow
from beatneat.ui.motion import UI_EFFECTS, apply_reduced_motion, reduced_motion_active
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import WriteConfirmationSpec


def _png(path: Path, color: str) -> Path:
    buffer = BytesIO()
    Image.new("RGB", (40, 40), color).save(buffer, format="PNG")
    path.write_bytes(buffer.getvalue())
    return path


def _song(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Current title"]))
    tags.add(TPE1(encoding=3, text=["Current artist"]))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="old", data=b"old-art"))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


# -- Embedding governs Approve & Apply's cover --------------------------------------------------


@pytest.mark.parametrize("embed", [True, False])
def test_approve_and_apply_embeds_the_selected_cover_only_while_embedding_is_on(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, embed: bool
) -> None:
    song = _song(tmp_path / "library" / "Artist - Current title.mp3")
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(
            ScanRoot(path=song.parent, recursive=True), available=True
        )
    _seed_review_candidate(
        session_factory, song, title="Reviewed title", artist="Artist", album="Reviewed album"
    )
    specs: list[WriteConfirmationSpec] = []

    def confirm(_parent: object, spec: WriteConfirmationSpec, **_options: object) -> bool:
        specs.append(spec)
        return False  # nothing is written

    # 0.8.5: Review's writes ask through the one write confirmation.
    for module in (review_apply_controller, artwork_apply_controller):
        monkeypatch.setattr(module, "confirm_write", confirm)
    window = MainWindow(
        session_factory,
        user_settings=UserSettings(
            embed_artwork=embed,
            path_update_mode="keep_current",
            backup_directory=str(tmp_path / "backups"),
        ),
    )
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_page.review_table.selectRow(0)
    assert window.artwork_lookup_controller._add_reviewer_artwork_file(
        _png(tmp_path / "cover.png", "purple")
    )
    original = song.read_bytes()

    assert window.review_approvals_controller.approve_selected_candidates(refresh_models=True)
    approved_status = window.review_page.review_action_status.text()
    # Review went on to the next song: the approved one waits under Approved.
    window.review_workspace.state_segment.buttons["approved"].click()
    qtbot.waitUntil(lambda: window.review_page.review_table.model().rowCount() == 1)
    window.review_page.review_table.selectRow(0)
    window.review_apply_controller.apply_selected_file_changes()
    qtbot.waitUntil(lambda: bool(specs) and window._file_preflight_thread is None, timeout=10_000)

    (spec,) = specs
    covers = [row for row in spec.rows if row.kind == "covers"]
    assert len(covers) == int(embed)
    if embed:
        (cover,) = covers
        assert cover.file == str(song)
        assert cover.after and "40 x 40 px" in cover.after
    not_embedded = "The cover is not embedded: cover embedding is off in Settings > Covers and art."
    assert (not_embedded in spec.problems) is not embed
    assert ("Apply writes the tags only" in approved_status) is not embed
    assert window._pending_bundled_artwork is None
    assert song.read_bytes() == original


# -- Reduced motion ----------------------------------------------------------------------------


def _animation_update_accepted(widget: QObject) -> bool:
    event = QEvent(QEvent.Type.StyleAnimationUpdate)
    event.setAccepted(False)
    QCoreApplication.sendEvent(widget, event)
    return event.isAccepted()


def test_reduced_motion_stops_style_animations_and_ui_effects(qtbot: Any) -> None:
    bar = QProgressBar()
    bar.setRange(0, 0)  # a busy indicator
    qtbot.addWidget(bar)
    bar.show()
    original = {effect: QApplication.isEffectEnabled(effect) for effect in UI_EFFECTS}
    try:
        apply_reduced_motion(True)
        assert reduced_motion_active()
        # Unaccepted, Qt stops the animation (QStyleAnimation::updateTarget).
        assert _animation_update_accepted(bar) is False
        assert not any(QApplication.isEffectEnabled(effect) for effect in UI_EFFECTS)
        apply_reduced_motion(True)  # idempotent
        assert reduced_motion_active()
    finally:
        apply_reduced_motion(False)
    assert not reduced_motion_active()
    assert _animation_update_accepted(bar) is True
    assert {effect: QApplication.isEffectEnabled(effect) for effect in UI_EFFECTS} == original


def test_the_reduced_motion_setting_takes_effect_when_saved(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    status = window.findChild(QLabel, "reducedMotionAvailabilityLabel")
    try:
        assert not reduced_motion_active()
        assert "Standard" in status.text()

        window.findChild(QCheckBox, "reducedMotionCheckBox").setChecked(True)
        window.save_settings()

        assert reduced_motion_active()
        assert "Reduced" in status.text()
        assert not QApplication.isEffectEnabled(Qt.UIEffect.UI_AnimateCombo)
        reopened = MainWindow(session_factory)
        qtbot.addWidget(reopened)
        assert reduced_motion_active()  # the saved value applies at start

        window.findChild(QCheckBox, "reducedMotionCheckBox").setChecked(False)
        window.save_settings()
        assert not reduced_motion_active()
        assert "Standard" in status.text()
    finally:
        apply_reduced_motion(False)


# -- Diagnostics -------------------------------------------------------------------------------


def _log_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_the_diagnostic_log_records_activity_and_saved_settings_only_while_on(
    qtbot: Any, tmp_path: Path
) -> None:
    log = tmp_path / "logs" / "beatneat.jsonl"
    log.parent.mkdir()
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    configure_logging(log_path=log)
    try:
        window = MainWindow(session_factory, diagnostics_log_path=log)
        qtbot.addWidget(window)
        window._record_workflow_activity(
            operation_kind="research",
            event_type="BLOCKED",
            source_path=tmp_path / "song.mp3",
            message="Research paused for this exact track.",
        )
        window.findChild(QCheckBox, "reducedMotionCheckBox").setChecked(True)
        window.save_settings()
        window.findChild(QCheckBox, "reducedMotionCheckBox").setChecked(False)
        window.findChild(QCheckBox, "diagnosticsEnabledCheckBox").setChecked(False)
        window.save_settings()  # closes the log
        window._record_workflow_activity(
            operation_kind="research",
            event_type="COMPLETED",
            source_path=tmp_path / "song.mp3",
            message="Not logged: diagnostics are off.",
        )
    finally:
        configure_logging(log_path=None)
        apply_reduced_motion(False)

    events = _log_events(log)
    activity = [event for event in events if event["event"] == "workflow_activity"]
    assert [(event["operation_kind"], event["event_type"]) for event in activity] == [
        ("research", "BLOCKED")
    ]
    assert activity[0]["message"] == "Research paused for this exact track."
    saved = [event for event in events if event["event"] == "settings_saved"]
    assert saved == [
        {
            "changed": ["reduced_motion"],
            "event": "settings_saved",
            "level": "info",
            "timestamp": saved[0]["timestamp"],
        }
    ]
    assert all(event["level"] == "info" for event in events)


# -- Plex Test & Discover ------------------------------------------------------------------------


def test_test_and_discover_tries_the_configured_and_saved_roots_only(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music = tmp_path / "Music"
    (music / "Main Library").mkdir(parents=True)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(
            ScanRoot(path=music / "Main Library", recursive=True), available=True
        )
    library = PlexLibrary("7", "Music", "artist", ("/share/Music",))

    class _Plex:
        def __init__(self, _url: str, *, token: str | None) -> None:
            self.token = token

        def status(self) -> object:
            return {"status": "ready"}

        def list_music_libraries(self) -> tuple[PlexLibrary, ...]:
            return (library,)

    tried: list[tuple[str, ...]] = []

    real_discover = plex_sync_controller.discover_mapping

    def discover(found: PlexLibrary, *, candidate_windows_roots: Any) -> Any:
        tried.append(tuple(candidate_windows_roots))
        return real_discover(found, candidate_windows_roots=candidate_windows_roots)

    monkeypatch.setattr(plex_sync_controller, "PlexClient", _Plex)
    monkeypatch.setattr(plex_sync_controller, "discover_mapping", discover)
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    started: list[Any] = []

    def start(_action: str, callback: Any, _status: str, **_options: Any) -> bool:
        started.append(callback)
        return True

    monkeypatch.setattr(window.maintenance_controller, "start_maintenance", start)

    # An empty credential must stop before any discovery request.
    window.plex_sync_controller._test_plex_connection()
    assert not started and "token" in window.settings_controls.plex_connection_status.text()
    window.settings_controls.plex_credential_setting.setText("synthetic")
    monkeypatch.setattr(plex_sync_controller.SecureCredentialResolver, "resolve", lambda *_: "test")
    window.plex_sync_controller._test_plex_connection()
    (connect,) = started
    result = connect()

    (candidates,) = tried
    # No hard-coded machine folder: every candidate is on the music root's drive (no network
    # share, no other drive letter).
    assert all(Path(value).drive.casefold() == music.drive.casefold() for value in candidates)
    assert candidates[0] == str(music / "Main Library")
    assert str(music) in candidates
    assert result["mapping"] == (str(music), "/share/Music")
