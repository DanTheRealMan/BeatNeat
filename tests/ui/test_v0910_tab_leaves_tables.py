"""0.9.10: Tab leaves every table.

A table of Qt's keeps Tab for its cells. After the last one it starts again at the first, so nobody
who works without a mouse got out of the songs in Library, or from the list in the question before
an Apply to its button. The style sheet of the program turns this off for all tables; the arrow
keys go through the cells."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QPushButton,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.main_window import MainWindow
from beatneat.ui.theme import stylesheet_for_theme
from beatneat.ui.write_confirmation import (
    ChangeRow,
    StructuredWriteDialog,
    WriteConfirmationSpec,
)


@pytest.fixture(params=["light", "midnight"])
def styled(request: pytest.FixtureRequest, qapp: QApplication) -> Any:
    before = qapp.styleSheet()
    qapp.setStyleSheet(stylesheet_for_theme(request.param))
    yield qapp
    qapp.setStyleSheet(before)


def _focus_after(qtbot: Any, start: QWidget, key: Qt.Key) -> QWidget | None:
    window = start.window()
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    start.setFocus()
    QTest.keyClick(start, key)
    return window.focusWidget()


@pytest.mark.parametrize("key", [Qt.Key.Key_Tab, Qt.Key.Key_Backtab])
def test_tab_goes_on_after_a_table(qtbot: Any, styled: Any, key: Qt.Key) -> None:
    dialog = QDialog()
    qtbot.addWidget(dialog)
    before, after = QPushButton("Before"), QPushButton("After")
    table = QTableWidget(3, 2)
    for row in range(3):
        for column in range(2):
            table.setItem(row, column, QTableWidgetItem(f"{row}.{column}"))
    table.setCurrentCell(1, 0)
    layout = QVBoxLayout(dialog)
    for widget in (before, table, after):
        layout.addWidget(widget)
    reached = _focus_after(qtbot, table, key)
    assert reached is (after if key == Qt.Key.Key_Tab else before)
    assert (table.currentRow(), table.currentColumn()) == (1, 0)


def test_the_question_before_an_apply_can_be_answered_without_a_mouse(
    qtbot: Any, styled: Any
) -> None:
    rows = tuple(ChangeRow(f"{n:02} Song.mp3", "Loudness tag", "-9.1", "0") for n in range(8))
    dialog = StructuredWriteDialog(
        WriteConfirmationSpec("Apply leveling", "8 tracks", rows, ("Write the tags.",))
    )
    qtbot.addWidget(dialog)
    table = dialog.findChild(QTableWidget, "writeConfirmationTable")
    assert table is not None and table.rowCount() == 8
    reached = _focus_after(qtbot, table, Qt.Key.Key_Tab)
    for _ in range(6):
        if isinstance(reached, QPushButton) and reached.text() == "Apply leveling":
            break
        assert reached is not None and reached is not table
        QTest.keyClick(reached, Qt.Key.Key_Tab)
        reached = dialog.focusWidget()
    assert isinstance(reached, QPushButton) and reached.text() == "Apply leveling"


def test_no_table_of_the_window_keeps_tab(qtbot: Any, tmp_path: Any, styled: Any) -> None:
    window = MainWindow(create_session_factory(create_database(tmp_path / "tab.sqlite3")))
    qtbot.addWidget(window)
    window.show()
    tables = window.findChildren(QTableView)
    assert len(tables) > 20
    for table in tables:
        table.ensurePolished()  # Qt does so when the table's page is shown
    assert [table.objectName() for table in tables if table.tabKeyNavigation()] == []
