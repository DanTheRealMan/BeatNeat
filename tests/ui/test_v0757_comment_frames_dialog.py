"""Desktop: Library > More opens Copied comments (the tool Comment frames until 0.9.8), and its
setting in Safety is kept (0.7.57). The tool's page: ``test_v099b_earlier_writes.py``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QPushButton

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow


def test_main_window_opens_comment_frames_from_library(qtbot: Any, tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    button = window.findChild(QPushButton, "commentFramesButton")
    assert button is not None and button.accessibleName() and button.toolTip()
    button.click()
    # 0.8.10: Library > More opens the tool as Tools does; 0.8.37: its page has every option
    # and no window.
    from beatneat.ui.navigation_map import Workspace

    assert window.navigation.currentRow() == Workspace.ACTIVITY
    run_page = window.tools_workspace.current_moved_page()
    assert run_page.adapter is not None and run_page.adapter.key == "comment_frames"
    assert run_page.full_tool_button.isHidden()


def test_the_restore_setting_saves_and_reloads(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.db.settings_repository import UserSettingsRepository

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    window = MainWindow(session_factory)
    qtbot.addWidget(window)
    checkbox = window.settings_controls.write_safety_settings.restore_copied_comment
    assert checkbox.objectName() == "commentFramesRestoreTrailerCheckBox"
    assert checkbox.isChecked() and "only copy" in checkbox.toolTip()

    checkbox.setChecked(False)
    window.save_settings()

    with session_factory() as session:
        assert UserSettingsRepository(session).load().comment_frames_restore_trailer is False
    reloaded = MainWindow(session_factory)
    qtbot.addWidget(reloaded)
    assert not reloaded.settings_controls.write_safety_settings.restore_copied_comment.isChecked()
