"""Review probes (0.8.65, maintenance in Activity): the desktop's maintenance controls.

These fail on 3504b440b. They describe what a fix must guarantee, not how to build it.
"""

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QFileDialog, QMessageBox

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    data = tmp_path / "data"
    data.mkdir()
    result = MainWindow(create_session_factory(create_database(data / "inventory.sqlite3")))
    qtbot.addWidget(result)
    result.show()
    return result


def test_read_only_window_can_still_back_up_the_database(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The automation server writes, the desktop reads.

    A backup only reads the live database (a read-only SQLite connection) and writes its copy
    and receipt outside it, and 0.8.64 let a read-only desktop back up. 3504b440b greys out
    Create Database Backup in every state but "ready" ("Take over writing to back up..."), so
    the owner must stop the server's work to take a backup from the desktop.
    """

    pickers: list[str] = []

    def picker(*_args: object, **_kwargs: object) -> tuple[str, str]:
        pickers.append("backup")
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    monkeypatch.setattr(
        type(window), "database_writer_state", property(lambda _window: "read_only")
    )
    window.writer_lease_controller.show_database_writer_state()

    assert window.settings_controls.database_backup_button.isEnabled()
    window.maintenance_controller._create_database_backup()
    assert pickers == ["backup"]


def test_backup_waits_for_running_recovery_and_is_available_after_failure(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = "recovering"
    pickers: list[str] = []

    def picker(*_args: object, **_kwargs: object) -> tuple[str, str]:
        pickers.append("backup")
        return "", ""

    monkeypatch.setattr(QFileDialog, "getSaveFileName", picker)
    monkeypatch.setattr(type(window), "database_writer_state", property(lambda _window: state))
    controller = window.maintenance_controller
    controls = window.settings_controls
    controller.refresh_busy_controls()
    assert not controls.database_backup_button.isEnabled()
    controller._create_database_backup()
    assert pickers == []
    assert (
        controls.database_maintenance_status.text() == "Available when start-up recovery finishes."
    )

    state = "recovery_failed"
    controller.refresh_busy_controls()
    assert controls.database_backup_button.isEnabled()
    assert not controls.database_restore_button.isEnabled()
    controller._create_database_backup()
    assert pickers == ["backup"]


def test_startup_lists_unused_restore_copies_and_recycles_only_after_confirmation(
    tmp_path: Path, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = tmp_path / "database-restore-staging"
    staging.mkdir()
    unused = staging / ("restore-" + "2" * 32 + ".sqlite3")
    unused.write_bytes(b"synthetic unused copy")
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    controls = window.settings_controls
    button = controls.unused_restore_copies_button
    seen: list[str] = []
    answer = QMessageBox.StandardButton.No

    def confirm(dialog: QMessageBox) -> QMessageBox.StandardButton:
        seen.append(dialog.detailedText())
        return answer

    monkeypatch.setattr(QMessageBox, "exec", confirm)
    monkeypatch.setattr("beatneat.ui.maintenance_controller.send2trash", Path.unlink)
    qtbot.waitUntil(lambda: not button.isHidden())
    button.click()
    assert len(seen) == 1 and unused.name in seen[0]
    assert unused.is_file()

    answer = QMessageBox.StandardButton.Yes
    button.click()
    qtbot.waitUntil(button.isHidden)
    assert len(seen) == 2
    assert not unused.exists()
    assert "Moved 1 unused restore copy" in controls.unused_restore_copies_status.text()
