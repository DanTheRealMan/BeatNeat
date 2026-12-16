"""0.8.61: the library coverage needs are on Home only.

0.8.60 listed the library roots that need a rescan, and a coverage check that is due, on Home's
Configuration and health, while the Library page still repeated them in a notice above its
tables. Home is now the one place: the Library page has no coverage notice, Home's Fix buttons
scan exactly those roots or start the check, and while a check runs its Fix opens the check's
progress and Cancel Check in Settings. Synthetic data only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QSpinBox

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.scan_controller import ScanController


def _status(music: Path) -> dict[str, Any]:
    return {
        "needed": True,
        "policy": "propose",
        "roots": [
            {"path": str(music), "recursive": True, "covered": False, "last_whole_scan": None}
        ],
        "roots_to_scan": [{"path": str(music), "recursive": True}],
        "message": "1 of 1 library root(s) need a rescan.",
        "next_steps": [],
        "coverage_check": {"every_days": 30, "due": True, "oldest_whole_scan": None},
    }


def _window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.navigation.setCurrentRow(Workspace.HOME)
    return window


def _needs(window: MainWindow) -> dict[str, Any]:
    panel = window.home_workspace._configuration
    return {row.fact.need: row for row in panel.need_rows() if row.fact is not None}


def test_the_library_page_shows_no_coverage_notice_and_home_lists_both(
    qtbot: Any, tmp_path: Path
) -> None:
    window = _window(qtbot, tmp_path)
    music = tmp_path / "Music"
    started: list[tuple[Any, ...]] = []
    window.scan_controller.start_scan_scope = lambda roots, files, *, scope_label: started.append(  # type: ignore[method-assign]
        (tuple(roots), files)
    )

    window.scan_controller.show_library_coverage_status(_status(music))

    # Home lists both needs...
    needs = _needs(window)
    assert {"1 of 1 library root needs a rescan", "A library coverage check is due"} <= set(needs)
    # ...and the Library page says neither, and has no notice or its buttons.
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    library = window.library_workspace
    assert not hasattr(window.library_page, "library_coverage_notice")
    texts = " ".join(label.text() for label in library.findChildren(QLabel))
    assert "rescan" not in texts and "coverage check" not in texts.lower()
    buttons = {button.text() for button in library.findChildren(QPushButton)}
    assert not buttons & {"Scan Library Roots", "Check Coverage…", "Dismiss"}

    # Home's Fix scans exactly the roots that need it.
    window.navigation.setCurrentRow(Workspace.HOME)
    _needs(window)["1 of 1 library root needs a rescan"].fix_button.click()
    ((roots, files),) = started
    assert [(root.path, root.recursive) for root in roots] == [(music, True)] and files == ()


def test_a_running_check_opens_its_progress_in_settings(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = _window(qtbot, tmp_path)
    window.scan_controller.show_library_coverage_status(_status(tmp_path / "Music"))
    monkeypatch.setattr(ScanController, "coverage_check_running", property(lambda _self: True))
    toggles: list[bool] = []
    window.scan_controller.toggle_library_coverage_audit = lambda: toggles.append(True)  # type: ignore[method-assign]

    _needs(window)["A library coverage check is due"].fix_button.click()

    # Not a second start or a Cancel: Settings' Library coverage, which shows the progress.
    assert toggles == []
    assert window.navigation.currentRow() == Workspace.SETTINGS
    assert window.settings_workspace.current_group() == "library"
    days = window.settings_workspace.findChild(QSpinBox, "libraryCoverageCheckDaysSpinBox")
    assert days is not None
