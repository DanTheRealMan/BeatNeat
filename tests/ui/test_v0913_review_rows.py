"""The list keeps its words and text positions as the selection changes."""

import pytest
from tests.ui.test_v0858_review_workbench import _library, _window

from beatneat.ui.review_queue_index import CHANGES_COLUMN, review_cells
from beatneat.ui.review_queue_model import ReviewQueueModel
from beatneat.ui.table_widgets import SelectionCheckBoxTableView
from beatneat.ui.theme import stylesheet_for_theme


def test_changes_fits_and_respects_columns(qtbot, tmp_path):
    factory, _ = _library(tmp_path)
    window = _window(qtbot, factory)
    window.setStyleSheet(stylesheet_for_theme("light", "medium"))
    window.resize(1440, 900)
    page = window.review_page
    table = page.review_table
    qtbot.waitUntil(lambda: table.model().rowCount() > 0)
    qtbot.wait(75)
    assert not table.isColumnHidden(CHANGES_COLUMN), table.viewport().width()
    assert not any(table.isColumnHidden(c) for c in (1, 2, 3, 4))
    page.set_review_column_shown(CHANGES_COLUMN, False)
    window.resize(1800, 900)
    qtbot.wait(50)
    assert table.isColumnHidden(CHANGES_COLUMN)


@pytest.mark.parametrize("review", [False, True])
def test_selection_bar_does_not_shift_letters(qtbot, review):
    table = SelectionCheckBoxTableView(review_text=review)
    qtbot.addWidget(table)
    table.setStyleSheet(stylesheet_for_theme("light", "medium"))
    model = ReviewQueueModel(table)
    model.reset_rows([0, 1], [review_cells(("First", "Moon") + ("",) * 6, None)] * 2)
    table.setModel(model)
    table.resize(400, 140)
    table.show()
    qtbot.waitExposed(table)

    def start():
        rect = table.visualRect(model.index(0, 1))
        image = table.viewport().grab(rect).toImage()
        return next(
            x
            for x in range(image.width())
            if any(image.pixelColor(x, y).lightness() < 115 for y in range(5, image.height() - 5))
        )

    table.selectRow(1)
    before = start()
    table.selectRow(0)
    assert start() == before
