"""Settings > Backups and recovery: Free recovery space… (0.8.x unreleased, part H).

The dialog previews one page of backups to remove (the age cutoff, what goes, the space that
comes back, what happens to Undo, where they go, what is left), asks once with a confirmation of
kind "remove", and removes exactly the previewed files: to the Windows Recycle Bin for a local
folder. The safe scope is the default; the Undo copies of older changes are an opt-in that says
Undo is lost. Synthetic transaction states and temporary folders only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from beatneat.application import backup_retention
from beatneat.application.backup_retention import (
    BackupRetentionPlan,
    BackupRetentionService,
    BackupTransactionState,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.why import forbidden_display_tokens
from beatneat.ui.free_recovery_space import (
    CleanupPreview,
    FreeRecoverySpaceDialog,
    confirmation_spec,
    destination_text,
    preview_lines,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace

NOW = datetime(2026, 11, 19, 12, tzinfo=UTC)


def _plan(**changes: Any) -> BackupRetentionPlan:
    values: dict[str, Any] = {
        "backup_root": Path("D:/Recovery"),
        "retention_days": 30,
        "cutoff": NOW - timedelta(days=30),
        "entries": (),
        "protected_operation_count": 0,
    }
    values.update(changes)
    return BackupRetentionPlan(**values)


def _entry(index: int, size: int = 1024) -> backup_retention.BackupRetentionEntry:
    return backup_retention.BackupRetentionEntry(
        operation_id=f"{index:032x}",
        path=Path("D:/Recovery") / f"{index:032x}",
        last_event_at=NOW - timedelta(days=60),
        files=(backup_retention.BackupFileIdentity("song.mp3", size, 1, 1, index),),
    )


def test_the_safe_preview_says_what_goes_and_keeps_undo() -> None:
    preview = CleanupPreview(
        plan=_plan(entries=(_entry(1), _entry(2)), remaining=12, kept_for_undo=40),
        destination="recycle_bin",
        network=False,
    )
    lines = preview_lines(preview)
    assert lines[0].startswith("Removes the backups of 2 changes older than 30 days (before ")
    assert lines[0].endswith(": 2 files, 2.0 KiB.")
    assert lines[1] == "Space that comes back: 2.0 KiB once the Recycle Bin is emptied."
    assert lines[2].startswith("Undo is kept:")
    assert "Windows Recycle Bin" in lines[3]
    assert lines[4].startswith("12 changes older than the cutoff remain for the next run")
    assert lines[5].startswith("40 changes older than the cutoff keep their backups")
    assert forbidden_display_tokens(" ".join(lines)) == []


def test_the_undo_copies_preview_says_undo_is_lost() -> None:
    preview = CleanupPreview(
        plan=_plan(entries=(_entry(1),), scope="undo_copies"),
        destination="recycle_bin",
        network=False,
    )
    lines = preview_lines(preview)
    assert "Undo is lost: this change can no longer be undone." in lines
    spec = confirmation_spec(preview, Path("D:/Recovery"))
    assert spec.kind == "remove"
    assert spec.problems == ("Undo is lost: this change can no longer be undone.",)
    assert spec.button_label == "Free 1.0 KiB"


def test_a_network_folder_says_the_nas_may_keep_them() -> None:
    plain = CleanupPreview(plan=_plan(entries=(_entry(1),)), destination="permanent", network=True)
    assert destination_text(plain).startswith(
        "On a network share the Windows Recycle Bin cannot take them, so they are removed from "
        "the recovery folder. The NAS may keep them in its own recycle bin until it is emptied, "
        "so the space may not come back until then."
    )
    found = CleanupPreview(
        plan=_plan(entries=(_entry(1),)),
        destination="permanent",
        network=True,
        recycle_folder="@Recycle",
    )
    assert "recycle bin folder (@Recycle)" in destination_text(found)
    assert "may not come back until then" in destination_text(found)
    lines = preview_lines(found)
    assert lines[1].startswith("Space that comes back: up to 1.0 KiB")
    assert "gone for good" not in " ".join(lines)
    spec = confirmation_spec(found, Path("D:/Recovery"))
    assert spec.eyebrow == "Removes backups"


def test_nothing_to_remove_says_so() -> None:
    lines = preview_lines(
        CleanupPreview(plan=_plan(kept_for_undo=3), destination="recycle_bin", network=False)
    )
    assert lines[0].startswith("Nothing to remove: no change older than 30 days")
    assert lines[1].startswith("3 changes older than the cutoff keep their backups")


@pytest.fixture
def backups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "backups"
    root.mkdir()
    states = []
    now = datetime.now(UTC)
    for index, event in enumerate(("ABORTED", "ABORTED", "COMMITTED")):
        directory = root / f"{index + 1:032x}"
        directory.mkdir()
        (directory / "song.mp3").write_bytes(b"x" * 2048)
        states.append(
            BackupTransactionState(
                operation_id=f"{index + 1:032x}",
                parent_operation_id=None,
                transaction_kind="file_apply",
                event_type=event,
                occurred_at=now - timedelta(days=90 + index),
                backup_operation_directory=directory,
            )
        )
    monkeypatch.setattr(BackupRetentionService, "_load_states", lambda _self: tuple(states))
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    monkeypatch.setattr("beatneat.ui.free_recovery_space.is_network_path", lambda _path: False)
    return root


def _window(qtbot: Any, tmp_path: Path, root: Path) -> MainWindow:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(factory, user_settings=UserSettings(backup_directory=str(root)))
    qtbot.addWidget(window)
    window.resize(1366, 900)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    return window


def test_free_recovery_space_previews_confirms_and_recycles(
    qtbot: Any, tmp_path: Path, backups: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recycled: list[list[str]] = []

    def fake_send2trash(path: str) -> None:
        staged = Path(path)
        recycled.append(sorted(child.name for child in staged.iterdir()))
        for child in staged.iterdir():
            (child / "song.mp3").unlink()
            child.rmdir()
        staged.rmdir()

    monkeypatch.setattr(backup_retention, "send2trash", fake_send2trash)
    questions: list[str] = []

    def answer(_parent: object, title: str, text: str, *_args: object) -> object:
        questions.append(f"{title}\n{text}")
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    window = _window(qtbot, tmp_path, backups)
    button = window.findChild(QPushButton, "freeRecoverySpaceButton")
    assert button is window.settings_controls.free_recovery_space_button
    assert button.text() == "Free recovery space…"
    button.click()
    dialog = window.backup_controls.free_space_dialog
    assert isinstance(dialog, FreeRecoverySpaceDialog)
    assert dialog.objectName() == "freeRecoverySpaceDialog"
    assert dialog.safe.isChecked() and not dialog.undo.isChecked()
    assert dialog.days.value() == 30
    assert not dialog.confirm_button.isEnabled()
    assert dialog.confirm_button.property("kind") == "remove"

    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=10_000)
    text = dialog.preview_text
    assert "Removes the backups of 2 changes older than 30 days" in text
    assert "1 change older than the cutoff keeps its backup because Undo still needs it." in text
    assert dialog.confirm_button.isEnabled()
    assert dialog.confirm_button.text() == "Free 4.0 KiB…"

    dialog.confirm()
    qtbot.waitUntil(lambda: dialog.removed is not None, timeout=10_000)
    assert questions and questions[0].startswith("Free 4.0 KiB of recovery space?")
    assert recycled == [[f"{1:032x}", f"{2:032x}"]]
    assert dialog.removed is not None and dialog.removed.destination == "recycle_bin"
    assert dialog.status.text().startswith("Removed the backups of 2 changes (2 files, 4.0 KiB)")
    events = WorkflowActivityEventStore(window._session_factory).list_recent()
    assert [(event.event_type, event.message) for event in reversed(events)] == [
        ("STARTED", "Review recovery space"),
        ("COMPLETED", "Found 2 eligible files"),
        ("STARTED", "Free recovery space"),
        ("COMPLETED", "Cleared 2 files · 4.0 KiB"),
    ]
    # The committed change keeps its Undo backup.
    assert (backups / f"{3:032x}" / "song.mp3").exists()
    dialog.reject()
    window.close()


def test_the_undo_copies_scope_is_chosen_per_run_and_says_undo_is_lost(
    qtbot: Any, tmp_path: Path, backups: Path
) -> None:
    window = _window(qtbot, tmp_path, backups)
    window.backup_controls.free_recovery_space()
    dialog = window.backup_controls.free_space_dialog
    assert dialog is not None
    dialog.undo.setChecked(True)
    assert dialog.scope == "undo_copies"
    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=10_000)
    assert "Removes the backups of 3 changes" in dialog.preview_text
    assert "Undo is lost" in dialog.preview_text
    # Changing the choice forgets the preview: nothing can be confirmed without a new one.
    dialog.safe.setChecked(True)
    assert dialog.preview is None and not dialog.confirm_button.isEnabled()
    dialog.reject()
    # The next run starts on the safe scope again (the choice is never saved).
    window.backup_controls.free_space_dialog = None
    window.backup_controls.free_recovery_space()
    again = window.backup_controls.free_space_dialog
    assert again is not None and again.safe.isChecked()
    again.reject()
    window.close()


def test_a_cancelled_confirmation_removes_nothing(
    qtbot: Any, tmp_path: Path, backups: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.No)
    window = _window(qtbot, tmp_path, backups)
    window.backup_controls.free_recovery_space()
    dialog = window.backup_controls.free_space_dialog
    assert dialog is not None
    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=10_000)
    dialog.confirm()
    assert dialog.status.text() == "Nothing was removed."
    assert all((backups / f"{index:032x}" / "song.mp3").exists() for index in (1, 2, 3))
    dialog.reject()
    window.close()
