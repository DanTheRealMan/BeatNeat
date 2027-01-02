from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from tests.ui.test_v0834a_library_selection import _paged_window

from beatneat.ui.library_workspace import (
    INVENTORY_ARTIST_COLUMN,
    INVENTORY_COVER_COLUMN,
    INVENTORY_STATE_COLUMN,
    INVENTORY_TITLE_COLUMN,
)


def test_only_sorted_text_uses_semibold(qtbot, tmp_path):
    window = _paged_window(qtbot, tmp_path)
    try:
        table = window.library_workspace.inventory_table
        model = window.inventory_model
        widths = [table.columnWidth(i) for i in range(model.columnCount())]
        for column in (
            INVENTORY_ARTIST_COLUMN,
            INVENTORY_TITLE_COLUMN,
            INVENTORY_STATE_COLUMN,
            INVENTORY_COVER_COLUMN,
        ):
            table.sortByColumn(column, Qt.SortOrder.AscendingOrder)
            for i in range(model.columnCount()):
                font = model.index(0, i).data(Qt.ItemDataRole.FontRole)
                if i == column and column in (INVENTORY_ARTIST_COLUMN, INVENTORY_TITLE_COLUMN):
                    assert font.weight() == QFont.Weight.DemiBold
                else:
                    assert font is None
            assert widths == [table.columnWidth(i) for i in range(model.columnCount())]
    finally:
        window.close()
