"""Paths too long to write (0.8.x, unreleased; part T): what the desktop shows.

Library health's paths line and Shorten names, the Paths too long to write setting row, the
"Renamed to fit" rows of the tool confirmations and of the Genres window, and its finished line.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QPushButton

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.filesystem.long_paths import process_long_paths_enabled
from beatneat.ui import filename_rename_controller
from beatneat.ui.app import load_user_settings
from beatneat.ui.genres_page import GenresPage, result_text
from beatneat.ui.home_health import HomeHealthPanel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.path_limit_settings import PathLimitSettingsGroup
from beatneat.ui.tool_catalog import change_rows


def test_the_paths_line_shows_only_when_files_are_too_long(qtbot: Any) -> None:
    from beatneat.ui import review_messages as msg
    from beatneat.ui.write_safety_settings import FileWritePolicySettingsGroup

    panel = HomeHealthPanel()
    qtbot.addWidget(panel)
    panel.show()
    assert not panel.paths_line.isVisible()
    panel.set_paths_line("2 files have paths too long to write")
    assert panel.paths_line.isVisible()
    # 0.8.59: a Needs you row: its label and count, the line's words kept as its text.
    assert panel.paths_line.text() == "2 files have paths too long to write"
    assert panel.paths_line.title.text() == "Paths too long to write"
    assert panel.paths_line.count.text() == "2"
    assert panel.shorten_button.objectName() == "homeShortenNamesButton"
    assert panel.shorten_button.text() == "Shorten names"
    opt = next(
        r for r in FileWritePolicySettingsGroup.rows if r.field == "apply_changes_immediately"
    )
    tip = panel.shorten_button.toolTip()
    assert tip == msg.HOME_SHORTEN_TIP.text
    assert opt.text in tip and "without asking" in tip
    assert "Undo" in tip and "backup" in tip
    with qtbot.waitSignal(panel.shorten_requested, timeout=2_000):
        qtbot.mouseClick(panel.shorten_button, Qt.MouseButton.LeftButton)
    panel.set_paths_line(None)
    assert not panel.paths_line.isVisible()


def test_the_setting_row_reads_and_writes_the_value(qtbot: Any) -> None:
    group = PathLimitSettingsGroup(UserSettings(over_long_paths="skip"))
    qtbot.addWidget(group.over_long)
    assert group.over_long.objectName() == "overLongPathsComboBox"
    assert group.values()["over_long_paths"] == "skip"
    group.set_values(UserSettings())
    assert group.values()["over_long_paths"] == "shorten"
    assert [group.over_long.itemData(index) for index in range(group.over_long.count())] == [
        "shorten",
        "skip",
    ]


def test_a_keep_path_tool_labels_a_renamed_file_renamed_to_fit() -> None:
    files = [
        {
            "path": "M:\\Music\\A\\05 A very long name.mp3",
            "target_path": "M:\\Music\\A\\Artist - Title.mp3",
            "changes": [{"field": "genre", "before": "BadMusic", "after": "Rock"}],
        },
        {"path": "M:\\Music\\A\\Kept.mp3", "target_path": "M:\\Music\\A\\Kept.mp3"},
    ]
    rows = change_rows(files, keeps_paths=True)
    fitted = [row for row in rows if row.field == "Renamed to fit"]
    assert len(fitted) == 1
    assert fitted[0].after == "Artist - Title.mp3"
    # A tool that renames by the template keeps its own words.
    assert any(row.field == "File name" for row in change_rows(files))


class _Service:
    pass


def test_the_genres_confirmation_lists_renamed_and_left_out_files(qtbot: Any) -> None:
    dialog = GenresPage(lambda: _Service())  # type: ignore[arg-type, return-value]
    qtbot.addWidget(dialog)
    spec = dialog.confirmation_spec(
        {
            "file_count": 2,
            "samples": {},
            "by_source": {"mirrors": 2},
            "recovery": {},
            "renamed_to_fit": [
                {
                    "path": "M:\\Music\\A\\05 Long.mp3",
                    "target_path": "M:\\Music\\A\\Artist - Title.mp3",
                    "from": "05 Long.mp3",
                    "to": "Artist - Title.mp3",
                }
            ],
            "renamed_to_fit_count": 1,
            "rename_note": "Plex indexes a renamed file as a new item.",
            "path_skipped": [
                {
                    "path": "M:\\Music\\B\\Unsafe.mp3",
                    "reason": "unsafe_folder",
                    "message": "A folder of the file's path has a character Windows refuses.",
                }
            ],
            "path_skipped_count": 1,
        }
    )
    (row,) = [row for row in spec.rows if row.field == "Renamed to fit"]
    assert (row.before, row.after) == ("05 Long.mp3", "Artist - Title.mp3")
    assert "1 track is renamed to fit" in spec.summary
    assert any("Unsafe.mp3 left out" in problem for problem in spec.problems)
    assert "(dt)" not in spec.plain_text()


def test_the_finished_line_counts_renamed_and_left_out_files() -> None:
    text = result_text(
        {
            "written": 3,
            "remaining": 0,
            "outcomes": {"written": 3, "path_too_long": 1},
            "renamed_to_fit_count": 1,
            "refused_count": 1,
            "status": "partial",
        }
    )
    assert "1 renamed to fit" in text
    assert "1 left out" in text


_LONG = (
    "Various Artists\\Doctor Novelty 20th Anniversary Collection; The Greatest Novelty Records "
    "of All Time, Disc 1\\05 Lonnie Example & His Skiffle Group & Lonnie Example - Does Your "
    "Chewing Gum Lose Its Flavour (on the Bedpost Overnight) [1959].mp3"
)


@pytest.mark.skipif(
    sys.platform == "win32" and not process_long_paths_enabled(),
    reason="the test library's paths are longer than MAX_PATH; Windows long paths are off",
)
def test_shorten_names_from_home_opens_the_confirmation_in_the_wired_window(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The coordinator's 0.8.24 check: Home > Library health > Shorten names, clicked in a fully
    wired MainWindow, opens the rename confirmation and stays on Home; a refusal is shown in
    the activity strip on Home."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-shorten")
    long_file = seeded.media_directory.joinpath(*_LONG.split("\\"))
    long_file.parent.mkdir(parents=True)
    shutil.copy2(seeded.source_path, long_file)
    service = AutomationService.open(seeded.app_paths)
    try:
        service.scan(roots=[seeded.media_directory])
    finally:
        service.close()
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    confirmations: list[Any] = []

    def confirm(_parent: object, spec: object, **_options: object) -> bool:
        confirmations.append(spec)
        return False  # Cancel: nothing changes

    monkeypatch.setattr(filename_rename_controller, "confirm_write", confirm)
    window = MainWindow(session_factory, user_settings=load_user_settings(session_factory))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    try:
        window.navigation.setCurrentRow(Workspace.HOME)
        home = window.home_workspace
        panel = home.health_panel
        qtbot.waitUntil(panel.paths_line.isVisible, timeout=15_000)
        assert panel.paths_line.text() == "1 file has a path too long to write"
        button = window.findChild(QPushButton, "homeShortenNamesButton")
        assert button is panel.shorten_button and button.isVisible()

        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: bool(confirmations), timeout=15_000)

        (spec,) = confirmations
        assert spec.title == "Shorten 1 name to fit"
        assert spec.changes[0].startswith(f"Renamed to fit: {long_file.name} → ")
        assert window.workspace_stack.currentWidget() is home  # no other workspace opened
        assert window.status_label.text() == "Filename update cancelled · files unchanged"
        assert long_file.is_file()

        # A refusal (another task is running) is said in the activity strip, on Home.
        window.scan_controller.job.thread = QThread(window)
        try:
            qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        finally:
            window.scan_controller.job.thread = None
        assert "Scanning" in window.status_label.text()
        assert "Click again" in window.status_label.text()
        assert window.status_label.isVisible()
        assert len(confirmations) == 1
    finally:
        window.close()
