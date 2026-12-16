"""Read what a layout holds without keeping Qt's layout items in Python (0.8.65).

``QLayout.itemAt(index)`` and ``QGridLayout.itemAtPosition(...)`` give Python an object for the
layout's own item. PySide (6.11.1) ties that object to the layout, so it outlives the call. Qt
deletes the item by itself when its widget leaves the layout (moved to another layout or parent,
or deleted), and PySide is not told: it goes on believing that an item lives at that address. A Qt
object made from Python later may be given the same piece of memory. While PySide sets the new
object up it finds the old item there, takes it for the new object and reads through a null
pointer: the program ends with an access violation. A ``QThread`` fits the place of a widget's
layout item, and every background job starts with one. It showed when Settings opened Plugins
after its narrow layout had read every row.

So no code asks a layout for its items except here, and nothing here returns one:

* :func:`layout_entries`, :func:`layout_widgets` and :func:`nested_layouts` find the widgets and
  nested layouts through their parent and ask the layout only for each one's place;
* :func:`form_row_widget` and :func:`form_row_minimum` use ``QFormLayout.itemAt(row, role)``, whose
  object is not tied to the layout: it goes as soon as these functions return, before anything can
  change the row.

``takeAt``, ``takeRow`` and ``replaceWidget`` stay as they are: the layout gives the item up, so Qt
does not delete it afterwards. A layout class of our own answers Qt from its own list, and its
``takeAt`` takes an item off that list before Qt deletes it.
``tests/unit/test_v0865_layout_item_readers.py`` fails when code elsewhere reads items directly.

PySide makes the same objects itself for a row that is filled before ``addLayout`` adds it to its
page. ``removeWidget`` and ``takeAt`` drop them again; ``deleteLater`` and ``setParent`` alone, or
adding the widget to another layout, do not. So take a widget out of its row first.
"""

from __future__ import annotations

from typing import cast

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QGridLayout,
    QLayout,
    QLayoutItem,
    QWidget,
    QWidgetItem,
)


def nested_layouts(layout: QLayout) -> list[QLayout]:
    """The layouts directly inside ``layout``, in the order they were added."""

    return [child for child in layout.children() if isinstance(child, QLayout)]


def layout_entries(layout: QLayout) -> list[tuple[int, QWidget | QLayout]]:
    """The widgets and nested layouts directly inside ``layout``, each with its index, in the
    layout's order. An index that is left out holds a spacer. The layout must be on a widget:
    before that its widgets have no parent to be found through."""

    holder = cast(QWidget | None, layout.parentWidget())
    if holder is None:
        if layout.count():
            raise ValueError("The layout is not on a widget yet, so its widgets can't be listed.")
        return []
    found: dict[int, QWidget | QLayout] = {}
    for nested in nested_layouts(layout):
        index = layout.indexOf(nested)
        if index >= 0:
            found[index] = nested
    children = holder.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
    for widget in children:
        index = layout.indexOf(widget)
        if index >= 0:
            found[index] = widget
    return sorted(found.items(), key=lambda entry: entry[0])


def layout_widgets(layout: QLayout) -> list[QWidget]:
    """The widgets directly inside ``layout``, in the layout's order."""

    return [entry for _index, entry in layout_entries(layout) if isinstance(entry, QWidget)]


def is_spacer(layout: QLayout, index: int) -> bool:
    """Whether ``layout`` holds only room (a stretch or a spacing) at ``index``."""

    return 0 <= index < layout.count() and all(
        place != index for place, _entry in layout_entries(layout)
    )


def measured(entry: QWidget | QLayout) -> QLayoutItem:
    """What measures ``entry`` as its layout does: a layout itself, or a layout item of our own
    for a widget (it belongs to Python and goes with its last name)."""

    return entry if isinstance(entry, QLayout) else QWidgetItem(entry)


def grid_widget(grid: QGridLayout, row: int, column: int) -> QWidget | None:
    """The widget in the cell ``row``, ``column`` of ``grid``."""

    for index, entry in layout_entries(grid):
        if isinstance(entry, QWidget):
            top, left, rows, columns = cast(tuple[int, int, int, int], grid.getItemPosition(index))
            if top <= row < top + rows and left <= column < left + columns:
                return entry
    return None


def form_row_widget(form: QFormLayout, row: int, role: QFormLayout.ItemRole) -> QWidget | None:
    """The widget in one place of a form's row."""

    item = form.itemAt(row, role)
    return None if item is None else item.widget()


def form_row_minimum(form: QFormLayout, row: int, role: QFormLayout.ItemRole) -> int:
    """The narrowest one place of a form's row gets (0: nothing there, or it is hidden)."""

    item = form.itemAt(row, role)
    return 0 if item is None or item.isEmpty() else item.minimumSize().width()


__all__ = [
    "form_row_minimum",
    "form_row_widget",
    "grid_widget",
    "is_spacer",
    "layout_entries",
    "layout_widgets",
    "measured",
    "nested_layouts",
]
