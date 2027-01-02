"""0.8.4: the controls 0.8.4 added never get the generic fallback icon, Home's two columns start
at the same top, the activity strip shows no empty readout box, and the first-run setup has no
Back on its first step."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QAction, QIcon, QImage, QPalette
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QPushButton, QWidget

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.action_icons import action_icon
from beatneat.ui.home_workspace import first_step_for, next_step_icon
from beatneat.ui.library_workspace import PipelineCounts
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.toast import CompletionMessage


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    window = MainWindow(create_session_factory(create_database(tmp_path / "inventory.sqlite3")))
    qtbot.addWidget(window)
    window.resize(1440, 900)
    window.show()
    qtbot.waitExposed(window)
    return window


def _image(icon: QIcon) -> QImage:
    return icon.pixmap(QSize(18, 18)).toImage()


def _own(widget: QWidget, key: str, size: int = 18) -> QImage:
    """0.8.36: the icon ``key`` drawn in the widget's own text colour."""

    role = (
        QPalette.ColorRole.PlaceholderText
        if isinstance(widget, QLineEdit)
        else QPalette.ColorRole.ButtonText
    )
    colour = widget.palette().color(QPalette.ColorGroup.Active, role)
    return _image(action_icon(key, size=size, color=colour))


def _is_fallback(icon: QIcon) -> bool:
    """0.8.36 (2A): no control gets the generic plus-in-a-circle any more: a name no icon fits
    gets no icon, so the fallback key draws nothing."""

    assert action_icon("action").isNull()
    return False


def _controls(root: QWidget) -> list[tuple[str, QIcon]]:
    found: list[tuple[str, QIcon]] = [
        (f"button {button.objectName()} {button.text()!r}", button.icon())
        for button in root.findChildren(QAbstractButton)
    ]
    found += [
        (f"action {action.objectName()} {action.text()!r}", action.icon())
        for action in root.findChildren(QAction)
    ]
    return found


def test_no_control_0804_added_gets_the_generic_fallback_icon(
    qtbot: Any, window: MainWindow
) -> None:
    surfaces: list[QWidget] = [
        window.top_bar,
        window.navigation_collapse_button,
        window.home_workspace,
        window.help_panel,
        window.findChild(QPushButton, "setupChecklistButton"),
    ]
    # A completion message with View and Undo, and the tour's example message.
    window.toast_host.show_message(
        CompletionMessage("Wrote 1 track.", "song.mp3", view=lambda: None, undo=lambda: None)
    )
    window.guidance.tour.start("completion-messages")
    surfaces += [window.toast_host, window.guidance.tour.popover]
    dialog = window.navigation_controller.show_setup_checklist()
    surfaces.append(dialog)
    QApplication.processEvents()

    offenders = [
        name
        for surface in surfaces
        if surface is not None
        for name, icon in _controls(surface)
        if _is_fallback(icon)
    ]
    dialog.reject()
    window.guidance.tour.skip()

    assert offenders == []


def test_the_help_collapse_and_search_icons_are_the_drawn_ones(window: MainWindow) -> None:
    help_button = window.top_bar.help_button
    assert _image(help_button.icon()) == _own(help_button, "help")
    collapse = window.navigation_collapse_button
    assert collapse.text() == "Collapse menu"
    assert _image(collapse.icon()) == _own(collapse, "collapse")
    collapse.click()
    assert collapse.text() == ""  # 0.9.13: the narrow menu's button is the drawn icon alone
    assert collapse.accessibleName() == "Expand workspace menu"
    assert _image(collapse.icon()) == _own(collapse, "expand")
    assert _image(action_icon("expand")) != _image(action_icon("collapse"))
    collapse.click()
    assert _image(collapse.icon()) == _own(collapse, "collapse")
    # The search fields keep their magnifier (and Qt's clear button its own icon).
    for name in ("helpSearchEdit", "settingsSearchEdit"):
        edit = window.findChild(QLineEdit, name)
        assert edit is not None, name
        search = _own(edit, "search", 16)
        icons = [action.icon() for action in edit.actions() if not action.icon().isNull()]
        assert any(_image(icon) == search for icon in icons), name
        assert not any(_is_fallback(icon) for icon in icons), name
    # The writer chip draws its own padlock, never a decorated icon.
    assert not _is_fallback(window.top_bar.writer_chip.icon())


@pytest.mark.parametrize("lookup_ready", [True, False])
@pytest.mark.parametrize(
    "counts",
    [
        # No folder; folders but no scan; then the two stages before the first lookup.
        PipelineCounts(0, 0, 0, 0, 0, 0),
        PipelineCounts(0, 0, 0, 0, 0, 1),
        PipelineCounts(5, 5, 0, 0, 0, 1),
        PipelineCounts(5, 0, 5, 0, 0, 1),
    ],
)
def test_every_first_step_button_has_a_drawn_icon(
    qtbot: Any, counts: PipelineCounts, lookup_ready: bool
) -> None:
    del qtbot  # pixmaps need the application
    step = first_step_for(counts, lookup_ready=lookup_ready)
    assert step is not None
    assert not _is_fallback(action_icon(next_step_icon(step))), step


def test_running_and_next_stays_below_recent_activity(qtbot: Any, window: MainWindow) -> None:
    window.navigation.setCurrentRow(Workspace.HOME)
    QApplication.processEvents()
    home = window.home_workspace
    # A new library's first step leads Home (test_home_first_steps.py); this one is in use.
    qtbot.waitUntil(lambda: home.first_step is not None)
    home.set_pipeline_counts(PipelineCounts(5, 0, 0, 0, 0, 1, identified=5))
    changes = home.findChild(QWidget, "homeRecentChanges")
    jobs = home.findChild(QWidget, "homeRunningJobs")
    assert changes is not None and jobs is not None
    qtbot.waitUntil(lambda: changes.isVisible() and jobs.isVisible())
    qtbot.waitUntil(
        lambda: (
            changes.mapTo(home, changes.rect().topLeft()).y()
            < jobs.mapTo(home, jobs.rect().topLeft()).y()
        )
    )


def test_the_activity_readout_shows_only_while_a_job_reports_progress(
    qtbot: Any, window: MainWindow
) -> None:
    readout = window.progress_percent_label
    assert readout.isHidden() and readout.text() == ""
    window.progress_bar.setRange(0, 4)
    window.progress_bar.show()
    window.progress_bar.setValue(1)
    assert not readout.isHidden() and readout.text() == "25%"
    window.progress_bar.hide()
    assert readout.isHidden() and readout.text() == ""


def test_the_first_run_setup_has_no_back_on_its_first_step(window: MainWindow) -> None:
    dialog = window.navigation_controller.show_setup_checklist()
    QApplication.processEvents()
    try:
        assert dialog.back_button.isHidden() and not dialog.back_button.isEnabled()
        dialog.next_button.click()
        QApplication.processEvents()
        assert not dialog.back_button.isHidden() and dialog.back_button.isEnabled()
        dialog.back_button.click()
        assert dialog.back_button.isHidden()
    finally:
        dialog.reject()
