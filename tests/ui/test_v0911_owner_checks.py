"""Exercise the owner's safety checks on a private library through the desktop's writers."""

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QPushButton
from tests.ui.test_main_window import _ONE_PIXEL_PNG
from tests.ui.test_uat_workflow import _undo_and_wait_for_it
from tests.ui.test_v0863_recovery_recheck_ui import _backups
from tests.ui.test_v0865_review_saved_covers import (
    _choose_cover,
    _embedded,
    _library,
    _row_of,
    _select,
)
from tests.unit.automation.test_v0911_changed_plans import _edit

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.write_confirmation import StructuredWriteDialog, WriteConfirmationSpec


def _songs(root: Path) -> dict[Path, bytes]:
    return {song: song.read_bytes() for song in root.rglob("*.mp3")}


@pytest.fixture
def questions(monkeypatch: pytest.MonkeyPatch) -> list[WriteConfirmationSpec]:
    prompts: list[WriteConfirmationSpec] = []
    show = StructuredWriteDialog.exec

    def answer(dialog: StructuredWriteDialog) -> int:
        prompts.append(dialog.spec)
        button = dialog.panel.confirm_button
        QTimer.singleShot(0, button.click if button.isEnabled() else dialog.reject)
        return show(dialog)

    monkeypatch.setattr(StructuredWriteDialog, "exec", answer)
    return prompts


def _review(qtbot: Any, sessions: SessionFactory) -> MainWindow:
    window = MainWindow(sessions)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    window.review_queue_controller.set_review_state_filter("all")
    return window


def _apply(qtbot: Any, window: MainWindow, source: Path) -> None:
    _select(window, (_row_of(window, source),))
    _choose_cover(window)
    window.findChild(QPushButton, "approveProposalButton").click()
    _select(window, (_row_of(window, source),))
    apply = window.findChild(QPushButton, "applySelectedChangesButton")
    assert apply.isEnabled()
    apply.click()
    qtbot.waitUntil(
        lambda: (
            not window.review_apply_controller.busy() and window._artwork_mutation_thread is None
        ),
        timeout=15_000,
    )


@pytest.mark.parametrize("profile", ["careful", "recommended", "hands_off", "tags_only"])
def test_saved_safety_profile_apply_and_restart_undo(
    qtbot: Any, tmp_path: Path, questions: list[WriteConfirmationSpec], profile: str
) -> None:
    sessions, (song, other) = _library(tmp_path, ("one", "two"), same_tags=False)
    before = _songs(song.parent)
    settings = UserSettings(
        backup_directory=str(tmp_path / "copies"),
        backup_retention_days=10,
        naming_template="Sorted/{title}.mp3",
        embed_artwork=True,
    )
    with sessions.begin() as session:
        UserSettingsRepository(session).save(settings)
    window = _review(qtbot, sessions)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.settings_workspace.open_setting("safety", "requiredSafetyPolicies")
    window.settings_change_tracker.refresh()
    combo = window.findChild(QComboBox, "safetyProfile")
    combo.setCurrentIndex(combo.findData(profile))
    stage = window.findChild(QPushButton, "safetyUseButton")
    assert stage.isEnabled()
    stage.click()
    window.settings_workspace.save_button.click()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    saved = window._user_settings
    move = profile != "tags_only"
    assert saved.path_update_mode == ("standardized" if move else "keep_current")
    assert saved.backup_retention_days == (90 if profile == "careful" else 30)
    assert saved.confirm_artwork_replacement == (profile == "careful")
    assert not saved.full_auto_processing_enabled and not saved.online_lookup_enabled
    assert _songs(song.parent) == before
    _apply(qtbot, window, song)
    receipt = window._last_file_receipt
    assert receipt is not None, window.review_page.review_action_status.text()
    target = song.parent / "Sorted" / "Quiet Harbour one.mp3" if move else song
    assert receipt.source_path == song and receipt.target_path == target
    assert receipt.backup_path.read_bytes() == before[song]
    assert str(ID3(target).get("TIT2")) == "Quiet Harbour one"
    assert _embedded(target) == _ONE_PIXEL_PNG
    assert _songs(song.parent) == {target: target.read_bytes(), other: before[other]}
    (preview,) = questions
    assert any(row.kind == "covers" and row.file == str(song) for row in preview.rows)
    assert any(row.after == "Quiet Harbour one" for row in preview.rows)
    assert [row.tooltip for row in preview.rows if row.kind == "names"] == (
        [f"Location: {song} → {target}"] if move else []
    )
    window.close()

    reopened = _review(
        qtbot, create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    assert reopened._user_settings.path_update_mode == saved.path_update_mode
    assert reopened._user_settings.backup_retention_days == saved.backup_retention_days
    assert reopened._user_settings.confirm_artwork_replacement == saved.confirm_artwork_replacement
    undo = reopened.review_page.undo_file_changes_button
    _undo_and_wait_for_it(qtbot, reopened, undo, reopened._session_factory)
    assert len(questions) == 2
    assert _songs(song.parent) == before
    assert reopened._last_artwork_receipt is None
    if profile == "tags_only":
        # Only a new, explicit naming choice can allow a move after Tags only.
        reopened.navigation.setCurrentRow(Workspace.SETTINGS)
        naming = reopened.settings_controls.naming_preset_setting
        assert naming.currentData() == "keep_current"
        naming.setCurrentIndex(naming.findData("custom"))
        reopened.settings_change_tracker.refresh()
        reopened.settings_workspace.save_button.click()
        reopened.navigation.setCurrentRow(Workspace.REVIEW)
        _apply(qtbot, reopened, other)
        moved = song.parent / "Sorted" / "Quiet Harbour two.mp3"
        assert len(questions) == 3
        assert any(str(moved) in row.tooltip for row in questions[-1].rows)
        assert not other.exists() and _embedded(moved) == _ONE_PIXEL_PNG
        assert reopened._last_file_receipt.backup_path.read_bytes() == before[other]
        _undo_and_wait_for_it(qtbot, reopened, undo, reopened._session_factory)
        assert len(questions) == 4
        assert _songs(song.parent) == before
    reopened.close()


@pytest.mark.parametrize("blocker", ["full", "edited"])
def test_refused_apply_preserves_song_and_copies(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocker: str
) -> None:
    sessions, (song, _) = _library(tmp_path, ("one", "two"), same_tags=False)
    copies = _backups(tmp_path / "copies", 1)
    existing = _songs(copies)
    expected = _songs(song.parent)
    with sessions.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(
                backup_directory=str(copies),
                recovery_limit_mode="file_count",
                recovery_max_file_count=1 if blocker == "full" else 30,
                embed_artwork=True,
                naming_template="Sorted/{title}.mp3",
            )
        )
    window = _review(qtbot, sessions)
    asked: list[WriteConfirmationSpec] = []

    def confirm(dialog: StructuredWriteDialog) -> int:
        asked.append(dialog.spec)
        if blocker == "edited":
            expected[song] = _edit(song)
        return StructuredWriteDialog.DialogCode.Accepted

    monkeypatch.setattr(StructuredWriteDialog, "exec", confirm)
    _apply(qtbot, window, song)
    status = window.review_page.review_action_status
    if blocker == "full":
        assert not asked and "file-count limit" in status.toolTip()
    else:
        assert len(asked) == 1 and "changed" in status.toolTip().lower()
    assert window._last_file_receipt is None and window._last_artwork_receipt is None
    assert _songs(song.parent) == expected
    assert _songs(copies) == existing
    window.close()
