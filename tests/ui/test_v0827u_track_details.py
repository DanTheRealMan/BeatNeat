"""0.8.x (unreleased), part U (U2): the Library's track details keep each label on its value.

In the Library's track Details, the side panel's labels did not line up with their values once
the full path wrapped to more than three rows. A tall panel shared the space
its rows did not need among them, and each value was centred in its taller row while its label
stayed at the top (15 px apart at 2560 x 1380 on 0.8.26). Each row now keeps its own height, the
label sits on its value's first line, and a long path wraps at its folders (what is copied has
no break marks). A synthetic database only.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.library_workspace import TrackDetailsPanel, TrackDetailValue
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.window_text import BREAK_MARK, breakable_at_separators, without_break_marks

# A path without a space: it can wrap only at its separators.
LONG_PATH = (
    "M:\\Music\\Main Library\\DirtBand\\CircleBroken\\Remastered\\Anniversary\\DeluxeDisc2\\"
    "VolumeTwo\\Originals\\Outtakes\\23_SunnySide.mp3"
)
FIELDS = (
    ("Full path", LONG_PATH, LONG_PATH),
    ("Title", "Keep On the Sunny Side", ""),
    ("Artist", "Nitty Gritty Dirt Band", ""),
    ("Album", "Will the Circle Be Unbroken", ""),
    ("Year", "1972", ""),
    ("Confidence", "", ""),
)


def _lines(value: QLabel) -> int:
    height = value.heightForWidth(value.contentsRect().width())
    return round(height / value.fontMetrics().lineSpacing())


def assert_labels_on_their_values(panel: TrackDetailsPanel) -> None:
    """Each row: label and value at the same top, the value at its own height (no share of
    the space left over), its text at the top, and the label's baseline on its first line."""

    rows = panel.rows()
    assert rows
    for name, value in rows:
        assert name.geometry().top() == value.geometry().top(), name.text()
        assert value.alignment() & Qt.AlignmentFlag.AlignTop, name.text()
        assert value.height() == value.heightForWidth(value.width()), name.text()
        label_baseline = name.contentsRect().top() + name.fontMetrics().ascent()
        value_baseline = value.contentsRect().top() + value.fontMetrics().ascent()
        assert abs(label_baseline - value_baseline) <= 1, name.text()
    for (_name, above), (_next, below) in pairwise(rows):
        assert below.geometry().top() <= above.geometry().bottom() + 12


@pytest.mark.parametrize("height", [420, 1300])
def test_each_label_sits_on_the_first_line_of_its_value(qtbot: Any, height: int) -> None:
    panel = TrackDetailsPanel()
    qtbot.addWidget(panel)
    panel.resize(320, height)
    panel.show_fields(FIELDS)
    panel.show()
    qtbot.waitExposed(panel)
    QApplication.processEvents()
    assert _lines(panel.rows()[0][1]) >= 4
    assert_labels_on_their_values(panel)
    # A tall panel leaves the space below its last row.
    if height > 1000:
        last = panel.rows()[-1][1]
        assert last.geometry().bottom() < 600


def test_a_long_path_wraps_at_its_folders_and_is_copied_whole(qtbot: Any) -> None:
    panel = TrackDetailsPanel()
    qtbot.addWidget(panel)
    panel.resize(300, 600)
    panel.show_fields(FIELDS)
    panel.show()
    qtbot.waitExposed(panel)
    value = panel.rows()[0][1]
    assert isinstance(value, TrackDetailValue)
    assert value.text() == breakable_at_separators(LONG_PATH)
    assert value.text().count(BREAK_MARK) == LONG_PATH.count("\\")
    # It wraps at its folders where the path alone (no space in it) cannot wrap at all.
    plain = QLabel(LONG_PATH)
    qtbot.addWidget(plain)
    plain.setWordWrap(True)
    plain.setFont(value.font())
    metrics = value.fontMetrics()
    width = metrics.horizontalAdvance("23_SunnySide.mp3\\") + 8
    line = metrics.lineSpacing()
    assert value.heightForWidth(width) >= plain.heightForWidth(width) + 3 * line
    assert value.heightForWidth(width) >= 5 * line
    # The panel never grows wider than itself for a long name: it takes the width it is given.
    assert value.minimumWidth() == 1
    assert panel.fields[0] == ("Full path", LONG_PATH)
    assert value.toolTip() == LONG_PATH and value.accessibleName() == f"Full path: {LONG_PATH}"
    clipboard = QApplication.clipboard()
    value.setSelection(0, len(value.text()))
    assert BREAK_MARK in value.selectedText()
    clipboard.setText("")
    QApplication.sendEvent(
        value,
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier),
    )
    assert clipboard.text() == LONG_PATH
    clipboard.setText("")
    value.copy_value()
    assert clipboard.text() == LONG_PATH
    value.setSelection(3, 9)
    value.copy_selection()
    assert clipboard.text() == without_break_marks(value.text()[3:12])
    # An empty value shows a dash and copies nothing.
    empty = panel.rows()[-1][1]
    assert empty.text() == "\u2014" and empty.value == ""


def test_new_fields_replace_the_old_at_once(qtbot: Any) -> None:
    panel = TrackDetailsPanel()
    qtbot.addWidget(panel)
    panel.show_fields(FIELDS)
    panel.show()
    first = [value for _name, value in panel.rows()]
    panel.show_fields(FIELDS[:2])
    # Reused rows stay in place and surplus fields are hidden immediately.
    assert [value for _name, value in panel.rows()] == first[:2]
    assert all(value.isHidden() for value in first[2:])
    assert len(panel.rows()) == 2
    panel.show_fields(())
    assert panel.empty_label.isVisibleTo(panel) and not panel.rows()


def _library(tmp_path: Path) -> tuple[SessionFactory, Path]:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    root = tmp_path / "Music"
    path = (
        root
        / "The Nitty Gritty Dirt Band"
        / "Will the Circle Be Unbroken (Remastered 40th Anniversary Deluxe Edition)"
        / "Disc 2 - Volume Two (Original Sessions and Outtakes)"
        / "23 Nitty Gritty Dirt Band featuring Mother Maybelle Carter - Keep On the Sunny Side.mp3"
    )
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(root, recursive=True), available=True)
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=7_000_000, modified_time_ns=1, status="ok"
        )
        session.commit()
    return factory, path


@pytest.mark.parametrize(
    ("theme", "font_size", "width", "height"),
    [
        ("midnight", "medium", 1366, 768),
        ("light", "medium", 1366, 1080),
        ("midnight", "large", 1024, 768),
        ("midnight", "medium", 2560, 1380),
    ],
)
def test_library_details_keep_labels_on_their_values(
    qtbot: Any, tmp_path: Path, theme: str, font_size: str, width: int, height: int
) -> None:
    factory, path = _library(tmp_path)
    application = QApplication.instance()
    assert isinstance(application, QApplication)
    # Start with the desktop's fonts. Wider fallback text can leave no room for Details.
    assert register_bundled_fonts().complete
    application.setStyleSheet(stylesheet_for_theme(theme, font_size))
    window = MainWindow(factory, user_settings=UserSettings(theme=theme, font_size=font_size))
    qtbot.addWidget(window)
    window.resize(width, height)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.LIBRARY)
    workspace = window.library_workspace
    qtbot.waitUntil(lambda: window.inventory_model.rowCount() == 1)
    window.library_page.inventory_table.selectRow(0)
    if not workspace.track_details_toggle.isChecked():
        workspace.track_details_toggle.click()
    qtbot.waitUntil(lambda: bool(workspace.track_details.rows()))
    for _ in range(3):
        QApplication.processEvents()
        qtbot.wait(40)
    panel = workspace.track_details
    assert panel.isVisible()
    assert panel.fields[0] == ("Full path", str(path))
    assert panel.full_path.isHidden()
    panel.expand_path.click()
    panel.all_details.click()
    qtbot.waitUntil(lambda: panel.full_path.isVisible() and panel._grid_host.isVisible())
    QApplication.processEvents()
    assert panel.full_path.value == str(path)
    assert _lines(panel.full_path) >= 4
    assert_labels_on_their_values(panel)
    window.close()
