"""0.8.65: reading a layout leaves no object for an item that Qt has deleted.

Opening Settings > Plugins ended the program (an access violation) in some runs. Settings had read
its rows with ``layout.itemAt(index)``; each row moved later, Qt deleted its old layout item, and
PySide kept the item's object and address. A background job's new ``QThread`` was then given that
address (``ui/layout_items.py`` has the whole story). Synthetic data only.
"""

from __future__ import annotations

import gc
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import shiboken6
from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.ui.layout_items import (
    form_row_minimum,
    form_row_widget,
    grid_widget,
    is_spacer,
    layout_entries,
    layout_widgets,
    measured,
    nested_layouts,
)
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.settings_layout import GROUP_KEYS

ROWS = 40


def _item_objects(earlier: Sequence[QLayoutItem] = ()) -> list[QLayoutItem]:
    """The items made by Qt that PySide has a Python object for and believes to exist (it is told
    when an item made in Python is deleted), without those that were there ``earlier``: a window
    of an earlier test may still be on its way out."""

    gc.collect()
    skipped = {id(item) for item in earlier}
    return [
        item
        for item in shiboken6.getAllValidWrappers()
        if isinstance(item, QLayoutItem)
        and not isinstance(item, QLayout)
        and not shiboken6.createdByPython(item)
        and id(item) not in skipped
    ]


def _address(item: QLayoutItem) -> int:
    return int(shiboken6.getCppPointer(item)[0])


def _left_behind(earlier: Sequence[QLayoutItem]) -> list[QLayoutItem]:
    """The item objects whose item no layout holds any more: Qt deleted it."""

    objects = _item_objects(earlier)
    known = {id(item) for item in (*objects, *earlier)}
    held: set[int] = set()
    looked_at: list[QLayoutItem] = []

    def look(layout: QLayout) -> None:
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if isinstance(item, QLayout):
                look(item)
            elif item is not None:
                held.add(_address(item))
                if id(item) not in known and not shiboken6.createdByPython(item):
                    looked_at.append(item)

    for widget in QApplication.allWidgets():
        layout = widget.layout() if shiboken6.isValid(widget) else None
        if layout is not None:
            look(layout)
    for item in looked_at:  # this look leaves none of its own
        shiboken6.invalidate(item)
    return [item for item in objects if _address(item) not in held]


def _threads_start(count: int) -> None:
    """Make threads as the background jobs do: at a deleted item's address, the program ended."""

    made = [QThread() for _ in range(count)]
    assert all(thread.metaObject().className() == "QThread" for thread in made)


@pytest.fixture
def page(qtbot: Any) -> QWidget:
    widget = QWidget()
    qtbot.addWidget(widget)
    return widget


# -- reading ---------------------------------------------------------------------------------


def test_a_row_is_read_in_its_order_with_its_room_left_out(page: QWidget) -> None:
    row = QHBoxLayout(page)
    first, second, third = QLabel("First"), QLabel("Second"), QLabel("Third")
    inner = QVBoxLayout()
    row.addWidget(second)
    row.addStretch(1)
    row.addLayout(inner)
    row.addWidget(third)
    row.insertWidget(0, first)
    inner.addWidget(QLabel("Inside"))
    assert layout_entries(row) == [(0, first), (1, second), (3, inner), (4, third)]
    assert layout_widgets(row) == [first, second, third]
    assert nested_layouts(row) == [inner]
    assert [is_spacer(row, index) for index in range(-1, 6)] == [
        False,
        False,
        False,
        True,
        False,
        False,
        False,
    ]
    assert [label.text() for label in layout_widgets(inner) if isinstance(label, QLabel)] == [
        "Inside"
    ]


def test_a_layout_that_is_on_no_widget_yet_says_so() -> None:
    row = QHBoxLayout()
    assert layout_entries(row) == []
    row.addStretch(1)
    with pytest.raises(ValueError, match="not on a widget yet"):
        layout_widgets(row)


def test_a_cell_of_a_grid_is_read_with_its_spans(page: QWidget) -> None:
    grid = QGridLayout(page)
    wide, small = QLabel("Wide"), QLabel("Small")
    grid.addWidget(wide, 0, 0, 1, 2)
    grid.addWidget(small, 1, 1)
    grid.addLayout(QHBoxLayout(), 1, 0)
    cells = [[grid_widget(grid, row, column) for column in range(3)] for row in range(2)]
    assert cells == [[wide, wide, None], [None, small, None]]


def test_a_form_row_is_read_by_its_place(page: QWidget) -> None:
    form = QFormLayout(page)
    name, field, note = QLabel("Name"), QLabel("Field"), QLabel("A note over both")
    form.addRow(name, field)
    form.addRow(note)
    role = QFormLayout.ItemRole
    assert form_row_widget(form, 0, role.LabelRole) is name
    assert form_row_widget(form, 0, role.FieldRole) is field
    assert form_row_widget(form, 1, role.LabelRole) is None
    assert form_row_widget(form, 1, role.SpanningRole) is note
    field.setMinimumWidth(123)
    page.show()
    assert form_row_minimum(form, 0, role.FieldRole) == 123
    assert form_row_minimum(form, 1, role.LabelRole) == 0
    field.hide()
    assert form_row_minimum(form, 0, role.FieldRole) == 0


def test_a_part_measures_as_it_does_in_its_layout(page: QWidget) -> None:
    column = QVBoxLayout(page)
    words = QLabel("Some words that wrap when the column is narrow")
    words.setWordWrap(True)
    inner = QHBoxLayout()
    column.addWidget(words)
    column.addLayout(inner)
    page.resize(160, 300)
    page.show()
    assert measured(inner) is inner
    item = measured(words)
    assert item.geometry() == words.geometry()
    assert item.sizeHint() == words.sizeHint()
    assert item.heightForWidth(120) == words.heightForWidth(120)
    words.hide()
    assert item.isEmpty()


# -- what stays behind -----------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["row", "grid", "form"])
def test_no_item_object_is_left_when_the_widgets_leave(
    qtbot: Any, page: QWidget, kind: str
) -> None:
    elsewhere = QWidget()
    qtbot.addWidget(elsewhere)
    labels = [QLabel(f"Song {index}") for index in range(ROWS)]
    earlier = _item_objects()
    if kind == "row":
        row = QHBoxLayout(page)
        for label in labels:
            row.addWidget(label)
        assert layout_widgets(row) == labels
        assert not is_spacer(row, 3)
        assert [measured(entry).isEmpty() for _index, entry in layout_entries(row)]
    elif kind == "grid":
        grid = QGridLayout(page)
        for index, label in enumerate(labels):
            grid.addWidget(label, index, 0)
        assert [grid_widget(grid, index, 0) for index in range(ROWS)] == labels
    else:
        form = QFormLayout(page)
        for label in labels:
            form.addRow("Title", label)
        role = QFormLayout.ItemRole.FieldRole
        assert [form_row_widget(form, index, role) for index in range(ROWS)] == labels
        assert all(form_row_minimum(form, index, role) >= 0 for index in range(ROWS))
    for label in labels:
        label.setParent(elsewhere)
    assert _item_objects(earlier) == []
    _threads_start(ROWS * 10)


def test_a_widget_taken_out_first_leaves_no_item_object(qtbot: Any, page: QWidget) -> None:
    """A row that is filled before it is added to its page: PySide makes the item objects itself.
    ``removeWidget`` and ``takeAt`` drop them again, so a widget is taken out of such a row
    before it is deleted or given another place."""

    column = QVBoxLayout(page)
    row = QHBoxLayout()
    labels = [QLabel(f"Song {index}") for index in range(ROWS)]
    for label in labels:
        row.addWidget(label)
    earlier = _item_objects()
    column.addLayout(row)
    elsewhere = QWidget()
    qtbot.addWidget(elsewhere)
    for label in labels:
        row.removeWidget(label)
        label.setParent(elsewhere)
    assert _left_behind(earlier) == []
    assert _item_objects(earlier) == []
    _threads_start(ROWS * 10)


def test_the_window_leaves_no_item_object_behind(qtbot: Any, tmp_path: Path) -> None:
    """Settings in its narrow layout (it reads every row), every group, then every page."""

    factory: SessionFactory = create_session_factory(create_database(tmp_path / "songs.sqlite3"))
    earlier = _item_objects()
    window = MainWindow(factory, user_settings=UserSettings())
    qtbot.addWidget(window)
    window.resize(1024, 768)
    window.show()
    qtbot.waitExposed(window)
    window.navigation.setCurrentRow(Workspace.SETTINGS)
    window.guidance.toggle_help()
    QApplication.processEvents()
    settings = window.settings_workspace
    settings.set_show_advanced(True)
    for key in GROUP_KEYS:
        settings.open_group(key)
        QApplication.processEvents()
        assert _left_behind(earlier) == [], key
    assert settings.narrow
    window.resize(1500, 900)
    for workspace in Workspace:
        window.navigation.setCurrentRow(workspace)
        QApplication.processEvents()
        assert _left_behind(earlier) == [], workspace.name
    _threads_start(2000)
