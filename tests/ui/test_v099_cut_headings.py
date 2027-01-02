"""0.9.9: a column heading that is too narrow for its text shows the whole text on hover, in
every table (before, only in the tables that share their width among the columns)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QTableView,
    QTableWidget,
    QToolTip,
    QTreeView,
)

from beatneat.ui import changed_files_results, measuring_parts
from beatneat.ui.charts import prepare_table
from beatneat.ui.table_fit import TableFit, explain_cut_titles, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.write_confirmation import _ChangeTable

TITLE = "Actuellement dans Plex"
SOURCE = Path(measuring_parts.__file__).parent
BUILT = re.compile(
    r"(?:= |return )(?:QTableWidget|QTableView|QTreeWidget|QTreeView|"
    r"(?:Selection|ScopeSelection)CheckBoxTableView)\(|"
    r"^class \w+\((?:QTableWidget|QTableView|QTreeWidget|QTreeView)\):",
    re.MULTILINE,
)
EXPLAINED = re.compile(
    r"\b(?:explain_cut_titles|fit_table|TableFitter|PersistentTableBehavior|"
    r"remember_table_layout|prepare_table)\("
)
# Without column headings, or given its layout by the main window.
NOT_HERE = {
    "documentation_contents.py",
    "library_workspace.py",
    "library_selection_details.py",  # A single list of songs with both headers hidden.
    "review_album_covers.py",  # The tree groups songs under covers and hides its header.
}


def _header(table: QTableView | QTreeView) -> QHeaderView:
    return table.horizontalHeader() if isinstance(table, QTableView) else table.header()


def _hover(table: QTableView | QTreeView, column: int) -> str:
    header = _header(table)
    viewport = header.viewport()
    spot = QPoint(header.sectionViewportPosition(column) + 5, viewport.height() // 2)
    assert header.logicalIndexAt(spot) == column
    QToolTip.showText(QPoint(1, 1), "nothing new")
    event = QHelpEvent(QEvent.Type.ToolTip, spot, viewport.mapToGlobal(spot))
    QApplication.sendEvent(viewport, event)
    return QToolTip.text()


@pytest.fixture(autouse=True)
def _no_tooltip_left(qapp: QApplication) -> Iterator[None]:
    del qapp
    yield
    QToolTip.hideText()


def _table(qtbot: Any, titles: tuple[str, ...] = ("Morceau", TITLE)) -> QTableWidget:
    table = QTableWidget(1, len(titles))
    qtbot.addWidget(table)
    table.setHorizontalHeaderLabels(titles)
    table.resize(500, 200)
    table.show()
    return table


def _fitted(table: QTableWidget) -> None:
    fit_table(table, TableFit(elastic={0: 8.0}), default_widths=(200, 60))


def _remembered_without_a_store(table: QTableWidget) -> None:
    assert remember_table_layout(table, None, "a-list") is None


@pytest.mark.parametrize(
    "set_up",
    [
        _fitted,
        _remembered_without_a_store,
        prepare_table,
        lambda table: explain_cut_titles(table.horizontalHeader()),
    ],
    ids=["shared width", "no saved widths", "figure as a table", "on its own"],
)
def test_a_cut_heading_shows_its_whole_text(
    qtbot: Any, set_up: Callable[[QTableWidget], None]
) -> None:
    table = _table(qtbot)
    set_up(table)
    header = table.horizontalHeader()
    header.setMinimumSectionSize(20)
    header.setStretchLastSection(False)
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    QApplication.processEvents()

    table.setColumnWidth(1, 60)
    assert _hover(table, 1) == TITLE
    assert header.textElideMode() == Qt.TextElideMode.ElideRight

    table.setColumnWidth(1, 400)
    assert _hover(table, 1) != TITLE


def test_a_heading_keeps_its_own_tooltip(qtbot: Any) -> None:
    table = _table(qtbot)
    header = table.horizontalHeader()
    explain_cut_titles(header)
    header.setMinimumSectionSize(20)
    item = table.horizontalHeaderItem(1)
    assert item is not None
    item.setToolTip("What Plex shows for the track now.")
    table.setColumnWidth(1, 60)
    assert _hover(table, 1) == f"{TITLE}\nWhat Plex shows for the track now."

    item.setToolTip(TITLE)
    assert _hover(table, 1) == TITLE

    header.setToolTip("Click a column heading to sort this page.")
    item.setToolTip("")
    assert _hover(table, 1) == f"{TITLE}\nClick a column heading to sort this page."


def test_the_question_before_apply_explains_its_headings(qtbot: Any) -> None:
    table = _ChangeTable(1, 4)
    qtbot.addWidget(table)
    table.setHorizontalHeaderLabels(["Morceau", "Champ", "Valeur actuelle du fichier", "Après"])
    table.resize(300, 200)
    table.show()
    QApplication.processEvents()
    assert _hover(table, 2) == "Valeur actuelle du fichier"


def test_the_tool_inspector_explains_comparison_headings(qtbot: Any) -> None:
    from beatneat.ui.tool_inspector import WhyInspector
    from beatneat.ui.tool_model import Why

    panel = WhyInspector()
    qtbot.addWidget(panel)
    title = "The complete name of the album currently in the Library"
    panel.show_why(Why("Album", comparison=((title, ("Harbor",)), ("After", ("Harbor",)))))
    panel.resize(340, 480)
    panel.show()
    QApplication.processEvents()
    assert _hover(panel.comparison, 0) == title


def test_database_copies_explains_a_cut_heading(qtbot: Any, tmp_path: Path) -> None:
    from beatneat.ui.database_copies_dialog import DatabaseCopiesDialog

    dialog = DatabaseCopiesDialog(lambda: pytest.fail("Unexpected database access"), tmp_path)
    qtbot.addWidget(dialog)
    dialog.show()
    table = dialog.copies
    header = table.header()
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
    header.setMinimumSectionSize(20)
    header.resizeSection(0, 24)
    assert _hover(table, 0) == table.headerItem().text(0)


@pytest.mark.parametrize("kind", ["duplicates", "inbox"])
def test_song_lists_explain_a_cut_heading(qtbot: Any, kind: str) -> None:
    from beatneat.ui.duplicate_ticks import PlanTable
    from beatneat.ui.inbox_table import SongTable

    if kind == "duplicates":
        table = PlanTable(0, 2)
        table.setHorizontalHeaderLabels(["Song", TITLE])
    else:
        table = SongTable("Waiting", ("Song", TITLE), (1, 1))
    qtbot.addWidget(table)
    table.show()
    table.setColumnWidth(1, 50)
    assert _hover(table, 1) == TITLE


def test_every_table_explains_its_cut_headings() -> None:
    """A new table without one of the shared helpers would cut its headings silently again."""

    missing = [
        path.name
        for path in sorted(SOURCE.glob("*.py"))
        if path.name not in NOT_HERE
        and BUILT.search(text := path.read_text(encoding="utf-8"))
        and not EXPLAINED.search(text)
    ]
    assert missing == []
    built = {p.name for p in SOURCE.glob("*.py") if BUILT.search(p.read_text(encoding="utf-8"))}
    assert built >= {
        Path(module.__file__ or "").name for module in (changed_files_results, measuring_parts)
    }
    assert built >= NOT_HERE
