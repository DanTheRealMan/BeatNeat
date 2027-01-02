"""Settings > Backups and recovery: Clear interrupted-stage copies… (0.8.37, part LA).

The dialog previews the incomplete copies startup recovery set aside (through the same automation
operations as HTTP, MCP and the terminal), asks once with a confirmation of kind "remove", and
clears exactly the previewed folders, to the Windows Recycle Bin by default. Temporary folders
and a recorded Recycle Bin only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from beatneat.application import backup_retention
from beatneat.application.interrupted_stage import INTERRUPTED_STAGE_FOLDER
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.why import forbidden_display_tokens
from beatneat.ui.interrupted_stage_dialog import (
    InterruptedStageDialog,
    confirmation_spec,
    preview_lines,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_the_preview_says_what_goes_and_what_is_kept() -> None:
    preview = {
        "folder": "D:\\Recovery\\interrupted-stage",
        "exists": True,
        "destination": "recycle_bin",
        "requested_destination": "recycle_bin",
        "frees": {"folders": 2, "files": 3, "bytes": 3072},
        "protected_count": 1,
        "confirmation_id": "c",
    }
    lines = preview_lines(preview)
    assert lines[0] == "Clears the copies of 2 folders: 3 files, 3,072 bytes."
    assert lines[1].startswith("1 folder kept: its operation still needs recovery attention")
    assert "Windows Recycle Bin" in lines[2]
    assert forbidden_display_tokens(" ".join(lines)) == []
    spec = confirmation_spec(preview)
    assert spec.kind == "remove" and spec.button_label == "Clear the copies"
    nothing = preview_lines({**preview, "frees": {"folders": 0}, "protected_count": 0})
    assert nothing == ("Nothing to clear: no interrupted-stage copy can be cleared now.",)


def test_the_dialog_previews_confirms_and_recycles(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "backups"
    folder = root / INTERRUPTED_STAGE_FOLDER / ("ab" * 16)
    folder.mkdir(parents=True)
    (folder / "Artist - Title.stage.mp3").write_bytes(b"x" * 2048)
    monkeypatch.setattr(backup_retention, "is_network_path", lambda _path: False)
    recycled: list[str] = []

    def fake_send2trash(path: str) -> None:
        staged = Path(path)
        recycled.extend(sorted(child.name for child in staged.iterdir()))
        for item in sorted(staged.rglob("*"), reverse=True):
            item.unlink() if item.is_file() else item.rmdir()
        staged.rmdir()

    monkeypatch.setattr(backup_retention, "send2trash", fake_send2trash)
    questions: list[str] = []

    def answer(_parent: object, title: str, text: str, *_args: object) -> object:
        questions.append(title)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(backup_directory=str(root))
    with factory.begin() as session:
        UserSettingsRepository(session).save(settings)
    window = MainWindow(factory, user_settings=settings, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    notices: list[str] = []
    monkeypatch.setattr(
        window.shell, "announce", lambda title, *_args, **_kwargs: notices.append(title)
    )

    button = window.findChild(QPushButton, "clearInterruptedStageButton")
    assert button is window.settings_controls.clear_interrupted_stage_button
    button.click()
    dialog = window.backup_controls.interrupted_stage_dialog
    assert isinstance(dialog, InterruptedStageDialog)
    assert not dialog.confirm_button.isEnabled()
    assert dialog.destination.currentData() == "recycle_bin"

    dialog.start_preview()
    qtbot.waitUntil(lambda: dialog.preview is not None, timeout=20_000)
    assert "Clears the copies of 1 folder: 1 file, 2.05 KB." in dialog.preview_label.text()
    assert dialog.confirm_button.isEnabled()

    dialog.confirm()
    qtbot.waitUntil(lambda: dialog.cleared is not None, timeout=20_000)
    assert questions == ["Clear 1 folder of interrupted-stage copies?"]
    assert recycled == ["ab" * 16]
    assert not folder.exists()
    assert dialog.status.text().startswith("Cleared the copies of 1 folder (1 file, 2.05 KB)")
    assert notices == ["Interrupted copies cleared"]
    dialog.reject()
    window.close()


def test_a_paused_cleanup_has_continue_and_cancel_and_preview_asks_first(
    qtbot: Any, tmp_path: Path
) -> None:
    """0.8.61: no Stop. Cancel asks first and sends the run's cancel; Preview on a paused
    cleanup asks Continue or Start over."""

    from types import SimpleNamespace

    from beatneat.ui.job_choices import answer_with

    root = tmp_path / "backups"
    root.mkdir()
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    settings = UserSettings(backup_directory=str(root))
    window = MainWindow(factory, user_settings=settings, cache_dir=tmp_path / "cache")
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.settings_controls.clear_interrupted_stage_button.click()
    dialog = window.backup_controls.interrupted_stage_dialog
    assert isinstance(dialog, InterruptedStageDialog)
    assert not hasattr(dialog, "stop_button")
    cancels: list[str] = []
    paused = {
        "run_id": "c" * 32,
        "status": "paused",
        "arguments": {"operation_ids": ["ab" * 16]},
        "progress": {"percent": 50, "done": 1, "total": 2},
        "controls": {"pause": False, "cancel": True, "resume": True},
    }

    def cancel(run_id: str) -> dict[str, Any]:
        cancels.append(run_id)
        return {**paused, "status": "cancelled", "controls": {}}

    dialog._run_service = SimpleNamespace(  # type: ignore[assignment]
        cancel_operation_run=cancel, operation_runs=SimpleNamespace(stop=lambda: None)
    )
    dialog._show_run(paused)
    assert dialog.cancel_button.isVisible() and dialog.cancel_button.text() == "Cancel…"
    assert dialog.continue_button.isVisible()
    assert dialog.preview_button.isEnabled()
    with answer_with(start=None) as asked:
        dialog.preview_button.click()
    assert asked[0].continue_label == "Continue from 1 of 2 folders"
    with answer_with(cancel=True) as asked:
        dialog.cancel_button.click()
    assert "1 of 2 folders done" in asked[0].text
    qtbot.waitUntil(lambda: cancels == ["c" * 32], timeout=10_000)
    qtbot.waitUntil(lambda: "cancelled" in dialog.status.text(), timeout=10_000)
    dialog.reject()
    window.close()
