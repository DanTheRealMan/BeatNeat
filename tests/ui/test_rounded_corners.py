"""Rounded controls and panels reveal the surface behind them."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt, QThread
from PySide6.QtGui import QColor, QImage, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QPushButton,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)
from tests.ui.test_v08xw_review_why_panel import _library

from beatneat.config import UserSettings
from beatneat.ui.albums_view import AlbumDetailsPanel
from beatneat.ui.duplicates_presenter import CopyView
from beatneat.ui.duplicates_workspace import CopyCard
from beatneat.ui.focus_order import show_in_view
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.library_workspace import LibraryCallbacks, LibraryWorkspace
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import THEME_TOKENS, stylesheet_for_theme


@pytest.fixture
def theme_stylesheet(qapp: QApplication, theme: str) -> None:
    assert register_bundled_fonts().complete
    qapp.setStyleSheet(stylesheet_for_theme(theme))


def _outer_corners(
    image: QImage, widget: QWidget, window: QWidget, *, inset: int = 0
) -> tuple[str, ...]:
    origin = widget.mapTo(window, QPoint())
    scale = image.devicePixelRatio()
    left, top = round((origin.x() + inset) * scale), round((origin.y() + inset) * scale)
    right = round((origin.x() + widget.width() - inset) * scale) - 1
    bottom = round((origin.y() + widget.height() - inset) * scale) - 1
    assert image.rect().contains(left, top) and image.rect().contains(right, bottom), (
        widget.objectName()
    )
    return tuple(
        image.pixelColor(x, y).name()
        for x, y in ((left, top), (right, top), (left, bottom), (right, bottom))
    )


def _set_button_state(button: QPushButton, state: str) -> None:
    button.setEnabled(state != "disabled")
    button.setDown(state == "pressed")
    button.clearFocus()
    # The wide offscreen window can extend beyond Qt's virtual mouse range.
    button.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, state == "hover")
    if state == "focus":
        button.setFocus(Qt.FocusReason.TabFocusReason)
    QApplication.processEvents()
    if state == "focus":
        assert button.hasFocus(), button.objectName()


def _library_workspace() -> LibraryWorkspace:
    def no_action() -> None:
        pass

    scope_model = QStandardItemModel(1, 1)
    inventory_model = QStandardItemModel(1, 1)
    workspace = LibraryWorkspace(
        scope_model=scope_model,
        inventory_model=inventory_model,
        default_recursive=True,
        callbacks=LibraryCallbacks(**{item.name: no_action for item in fields(LibraryCallbacks)}),
        inventory_table_factory=QTableView,
        inventory_header_factory=lambda table: QHeaderView(Qt.Orientation.Horizontal, table),
    )
    # The models are owned by the workspace so they remain available through window teardown.
    inventory_model.setParent(workspace)
    scope_model.setParent(workspace)
    return workspace


@pytest.mark.parametrize("theme", tuple(THEME_TOKENS))
@pytest.mark.parametrize("width", (1366, 1920))
@pytest.mark.usefixtures("theme_stylesheet")
def test_library_selection_action_corners_show_the_bar_surface(
    qtbot: Any, theme: str, width: int
) -> None:
    library = _library_workspace()
    qtbot.addWidget(library)
    library.resize(width, 900)
    library.show()
    library.activateWindow()
    actions = (
        library.identify_button,
        library.research_button,
        library.play_button,
        library.show_in_review_button,
        library.selection_actions.more_button,
    )
    QApplication.processEvents()
    assert all(button.isVisible() for button in actions)
    mismatches: list[str] = []
    bar = library.selection_bar
    for selected in (False, True):
        library.set_selection_count(int(selected))
        surface = "accent_bg" if selected else "raised"
        expected = (QColor(THEME_TOKENS[theme][surface]).name(),) * 4
        for button in actions:
            enabled = button.isEnabled()
            for state in ("normal", "hover", "pressed", "focus", "disabled"):
                _set_button_state(button, state)
                actual = _outer_corners(bar.grab().toImage(), button, bar)
                if actual != expected:
                    mismatches.append(
                        f"{button.objectName()} {surface} {state}: {actual}, expected {expected}"
                    )
            button.setEnabled(enabled)

    assert not mismatches, "\n".join(mismatches)


@pytest.mark.parametrize("theme", tuple(THEME_TOKENS))
@pytest.mark.usefixtures("theme_stylesheet")
def test_album_details_rail_stays_clear_of_the_panel_corners(qtbot: Any, theme: str) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    panel = AlbumDetailsPanel(host)
    layout.addWidget(panel)
    host.resize(550, 260)
    host.show()

    scroll = panel.findChild(QScrollArea, "albumDetailsScroll")
    assert scroll is not None
    scrollbar = scroll.verticalScrollBar()
    qtbot.waitUntil(scrollbar.isVisible)
    assert scrollbar.maximum() > scrollbar.minimum()
    expected = (QColor(THEME_TOKENS[theme]["bg"]).name(),) * 4
    for endpoint in (scrollbar.minimum(), scrollbar.maximum()):
        scrollbar.setValue(endpoint)
        image = host.grab().toImage()
        assert _outer_corners(image, panel, host) == expected, panel.objectName()
        # The scrollbar overlaps the corner cutout just inside the outermost pixels.
        assert _outer_corners(image, panel, host, inset=2) == expected, panel.objectName()


@pytest.mark.parametrize("theme", tuple(THEME_TOKENS))
@pytest.mark.usefixtures("theme_stylesheet")
def test_duplicate_copy_tags_have_rounded_corners(qtbot: Any, theme: str) -> None:
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    tags = []
    for keep in (True, False):
        card = CopyCard(
            CopyView(
                path="demo.mp3",
                keep=keep,
                tag="Keep" if keep else "Second copy",
                heading="Demo album",
                file="demo.mp3",
                quality="MP3",
                length="3:25",
                tags="Demo track",
                cover="No cover",
                plex="",
            ),
            host,
        )
        layout.addWidget(card)
        tags.append((card.tag_label, "accent_bg" if keep else "raised2"))
    host.show()
    QApplication.processEvents()
    image = host.grab().toImage()
    tokens = THEME_TOKENS[theme]
    for tag, fill in tags:
        assert _outer_corners(image, tag, host) == (QColor(tokens["surface"]).name(),) * 4
        scale = image.devicePixelRatio()
        origin = tag.mapTo(host, QPoint(4, tag.height() // 2))
        assert image.pixelColor(round(origin.x() * scale), round(origin.y() * scale)).name() == (
            QColor(tokens[fill]).name()
        )


@pytest.mark.parametrize("theme", tuple(THEME_TOKENS))
@pytest.mark.usefixtures("theme_stylesheet")
def test_workspace_corners_show_the_enclosing_surface(
    qtbot: Any, tmp_path: Path, theme: str
) -> None:
    factory = _library(tmp_path)
    window = MainWindow(factory, user_settings=UserSettings(review_start_state="all"))
    qtbot.addWidget(window)
    window.resize(1366, 768)
    window.show()

    mismatches: list[str] = []

    def check_corners(surface: str, *names: str) -> None:
        QApplication.processEvents()
        expected = (QColor(THEME_TOKENS[theme][surface]).name(),) * 4
        for name in names:
            widget = window.findChild(QWidget, name)
            assert widget is not None and widget.isVisible(), name
            show_in_view(widget)
            image = window.grab().toImage()
            actual = _outer_corners(image, widget, window)
            if actual != expected:
                mismatches.append(f"{name}: {actual}, expected {expected}")

    try:
        window.navigation_controller.go_to_workspace(Workspace.LIBRARY)
        window.library_workspace.track_details_toggle.setChecked(True)
        check_corners("surface", "inventoryTable", "libraryTrackDetails")

        # Give the real activity strip progress to display without starting a worker.
        job = window.fingerprint_controller.job
        job.thread = QThread()
        job.begin(200)
        job.advance(74, 200)
        try:
            window.job_surface_controller.refresh_job_bars()
            # Continue shows only while the job is paused.
            check_corners("surface", "activityStripPauseButton", "activityStripCancelButton")
        finally:
            job.thread = None
            window.job_surface_controller.refresh_job_bars()

        window.navigation_controller.go_to_workspace(Workspace.REVIEW)
        # Review now offers the first song before it shows a proposal.
        window.review_queue_controller._select_review_row(0)
        check_corners("surface", "reviewQueueTable", "reviewCandidateComboBox")

        for workspace, names in (
            (Workspace.DUPLICATES, ("duplicatesMoreButton",)),
            (Workspace.TOOLS, ("toolsCheckupHeader", "toolsGroup_covers")),
            (Workspace.SETTINGS, ("settingsSearchEdit", "settingsProfileCard")),
            (Workspace.ANALYTICS, ("analyticsExportButton",)),
            (Workspace.HOME, ("homeRunningJobs",)),
            (Workspace.ACTIVITY, ("activitySearch",)),
        ):
            window.navigation_controller.go_to_workspace(workspace)
            check_corners("bg", *names)
    finally:
        window.close()
        factory.kw["bind"].dispose()

    assert not mismatches, "\n".join(mismatches)
