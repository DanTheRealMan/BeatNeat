"""Text size and Row height at scale (0.8.36, part RB, U-13).

The Save of a Text size or a Row height gave every row of every table its new height from Python,
one ``resizeSection`` per row, after raising the minimum section size, which made Qt resize every
row under it one at a time, each placing every row after it again: 20.6 s and 15.5 s at 300,000
tracks (growing with the square of the rows). ``set_row_height`` now sets the default section
size in the order that resizes no row twice; the rows end with the heights the per-row loop gave
them.
"""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import QHeaderView, QTableView

from beatneat.ui.settings_form import set_row_height

ROWS = 3_000

type Index = QModelIndex | QPersistentModelIndex


class _Rows(QAbstractTableModel):
    def __init__(self, rows: int) -> None:
        super().__init__()
        self.rows = rows

    def rowCount(self, parent: Index | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else self.rows

    def columnCount(self, parent: Index | None = None) -> int:
        return 2

    def data(self, index: Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        return str(index.row()) if role == Qt.ItemDataRole.DisplayRole else None


class _WatchedHeader(QHeaderView):
    """A vertical header that records the Python calls ``set_row_height`` makes and, when the
    minimum is raised, whether a shown row was still under it (Qt then resizes those rows one by
    one, each placing every row after it again)."""

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Vertical)
        self.resized_from_python = 0
        self.rows_under_raised_minimum = 0

    def resizeSection(self, logical: int, size: int) -> None:
        self.resized_from_python += 1
        super().resizeSection(logical, size)

    def setMinimumSectionSize(self, size: int) -> None:
        if size > self.minimumSectionSize():
            self.rows_under_raised_minimum += sum(
                1
                for row in range(self.count())
                if not self.isSectionHidden(row) and self.sectionSize(row) < size
            )
        super().setMinimumSectionSize(size)


def _loop_of_0835(table: QTableView, row_height: int) -> None:
    """``apply_display_scale``'s per-table work in 0.8.35."""

    header = table.verticalHeader()
    header.setMinimumSectionSize(row_height)
    header.setDefaultSectionSize(row_height)
    for row in range(table.model().rowCount()):
        if not header.isSectionHidden(row):
            header.resizeSection(row, row_height)


def _table(qtbot: Any, rows: int = ROWS, *, watched: bool = False) -> QTableView:
    table = QTableView()
    if watched:
        table.setVerticalHeader(_WatchedHeader())
    table.setModel(_Rows(rows))
    qtbot.addWidget(table)
    table.resize(600, 400)
    header = table.verticalHeader()
    header.setMinimumSectionSize(30)
    header.setDefaultSectionSize(30)
    return table


def _heights(table: QTableView) -> tuple[Any, ...]:
    header = table.verticalHeader()
    return (
        header.defaultSectionSize(),
        header.minimumSectionSize(),
        header.length(),
        tuple(header.sectionSize(row) for row in range(header.count())),
        tuple(header.sectionPosition(row) for row in range(header.count())),
    )


@pytest.mark.parametrize("hand_sized", [False, True], ids=["plain", "a row sized on its own"])
def test_rows_get_the_heights_the_per_row_loop_gave_them(qtbot: Any, hand_sized: bool) -> None:
    ours, theirs = _table(qtbot), _table(qtbot)
    for table in (ours, theirs):
        table.setRowHidden(5, True)
        if hand_sized:
            table.verticalHeader().resizeSection(9, 80)
    for height in (36, 28, 44, 30, 30):
        set_row_height(ours, height)
        _loop_of_0835(theirs, height)
        assert _heights(ours) == _heights(theirs)
    # A hidden row shown again has the height the loop left it with.
    ours.setRowHidden(5, False)
    theirs.setRowHidden(5, False)
    assert _heights(ours) == _heights(theirs)


def test_no_row_is_resized_one_at_a_time(qtbot: Any) -> None:
    """Neither from Python nor by Qt under a raised minimum (0.8.35 did both for every row)."""

    table = _table(qtbot, watched=True)
    header = table.verticalHeader()
    assert isinstance(header, _WatchedHeader)
    for height in (36, 28, 44, 30):
        set_row_height(table, height)
    assert header.resized_from_python == 0
    assert header.rows_under_raised_minimum == 0
    assert {header.sectionSize(row) for row in range(header.count())} == {30}


def test_apply_display_scale_sizes_every_table_of_the_window(qtbot: Any) -> None:
    """The Save's path: every table under the window, one Python call per table, not per row."""

    from PySide6.QtWidgets import QWidget

    from beatneat.ui.charts import TABLE_ROW_HEIGHT_PROPERTY
    from beatneat.ui.settings_form import SettingsForm
    from beatneat.ui.theme import table_row_height

    window = QWidget()
    qtbot.addWidget(window)
    tables = []
    for _ in range(3):
        table = _table(qtbot, watched=True)
        table.setParent(window)
        tables.append(table)
    form = SettingsForm.__new__(SettingsForm)
    form._window = window  # type: ignore[attr-defined]
    form.apply_display_scale("large", "spacious")
    expected = table_row_height("large", "spacious")
    assert window.property(TABLE_ROW_HEIGHT_PROPERTY) == expected
    for table in tables:
        header = table.verticalHeader()
        assert isinstance(header, _WatchedHeader)
        assert header.resized_from_python == 0
        assert {header.sectionSize(row) for row in range(header.count())} == {expected}
