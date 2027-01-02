"""Whether a page is tidy: every text has its room, none is cut off and no two lie on each other.

``layout_faults`` looks at what is shown below a widget: labels, buttons, menus, text fields and the
rows of tables. It works in the offscreen platform and needs no picture. The person can scroll up
and down, so what only a vertical scroll bar hides is in order; nothing may hide at the side.
"""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
from typing import cast

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractScrollArea,
    QComboBox,
    QLabel,
    QLineEdit,
    QStyle,
    QStyleOptionComboBox,
    QTableWidget,
    QWidget,
)

# Rounded widths of letters may differ by this much from the width of the whole text.
SLACK = 2


def _name(widget: QWidget) -> str:
    text = ""
    if isinstance(widget, QLabel | QAbstractButton | QLineEdit):
        text = widget.text()
    elif isinstance(widget, QComboBox):
        text = widget.currentText()
    said = " ".join((text or widget.accessibleName()).split())
    return f"{widget.objectName() or type(widget).__name__} “{said[:70]}”"


def _has_words(widget: QWidget) -> bool:
    if isinstance(widget, QLabel):
        return bool(widget.text()) or not widget.pixmap().isNull()
    if isinstance(widget, QAbstractButton):
        return bool(widget.text() or widget.accessibleName()) or not widget.icon().isNull()
    return isinstance(widget, QComboBox | QLineEdit)


def _leaves(root: QWidget) -> list[QWidget]:
    """What shows words. The text field inside a menu is a part of that menu."""

    found = [w for w in root.findChildren(QWidget) if w.isVisibleTo(root) and _has_words(w)]
    return [w for w in found if not isinstance(w.parentWidget(), QComboBox)]


def _viewport(widget: QWidget, root: QWidget) -> tuple[QWidget, QAbstractScrollArea | None]:
    """The nearest place that scrolls and holds ``widget``; ``root`` itself when nothing does."""

    above = widget.parentWidget()
    while above is not None and above is not root:
        area = above.parentWidget()
        if isinstance(area, QAbstractScrollArea) and area.viewport() is above:
            return above, area
        above = area
    return root, None


def _cut_by(widget: QWidget, root: QWidget) -> str:
    """The first widget around ``widget`` that cuts a part of it off, or nothing."""

    place = widget.rect()
    child = widget
    while child is not root and (above := child.parentWidget()) is not None:
        place = place.translated(child.pos())
        area = above.parentWidget()
        room = above.rect()
        if place.left() < -1 or place.right() > room.right() + 1:
            return f"{type(above).__name__} at the side"
        if isinstance(area, QAbstractScrollArea) and area.viewport() is above:
            place = place.intersected(room)
            if place.isEmpty():
                return ""  # scrolled away
        elif place.top() < -1 or place.bottom() > room.bottom() + 1:
            return f"{type(above).__name__} above or below"
        child = above
    return ""


def _wrapped(widget: QWidget) -> str:
    """The same for what goes on in the next line when its place is narrow."""

    need, least = widget.heightForWidth(widget.width()), widget.minimumSizeHint().width()
    if need > widget.height() + SLACK:
        return f"needs {need} px, has {widget.height()}"
    if least > widget.width() + SLACK:
        return f"its longest word needs {least} px, has {widget.width()}"
    return ""


def _label(label: QLabel) -> str:
    if not label.text():
        return ""
    if label.wordWrap():
        return _wrapped(label)
    need_size, has = label.sizeHint(), label.size()
    if need_size.width() > has.width() + SLACK or need_size.height() > has.height() + SLACK:
        return f"needs {need_size.toTuple()}, has {has.toTuple()}"
    return ""


def _button(button: QAbstractButton) -> str:
    if button.sizePolicy().hasHeightForWidth():
        return _wrapped(button)
    need, has = button.sizeHint(), button.size()
    if need.width() > has.width() + SLACK or need.height() > has.height() + SLACK:
        return f"needs {need.toTuple()}, has {has.toTuple()}"
    return ""


def _menu(menu: QComboBox) -> str:
    if menu.isEditable():
        edit = menu.lineEdit()
        return _field(edit) if edit is not None else ""
    if menu.sizePolicy().hasHeightForWidth():
        return _wrapped(menu)
    option = QStyleOptionComboBox()
    menu.initStyleOption(option)
    room = menu.style().subControlRect(
        QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, menu
    )
    need = menu.fontMetrics().horizontalAdvance(menu.currentText())
    return f"needs {need} px, has {room.width()}" if need > room.width() + SLACK else ""


def _field(edit: QLineEdit) -> str:
    """What a person types may be longer than the field; what the page says in it may not."""

    need = edit.fontMetrics().horizontalAdvance(edit.placeholderText())
    room = edit.contentsRect().width()
    return f"needs {need} px, has {room}" if need > room + SLACK and not edit.text() else ""


def _table(table: QTableWidget) -> list[str]:
    faults = []
    head = table.horizontalHeader()
    for column in range(0 if head.isHidden() else table.columnCount()):
        if head.sectionSizeHint(column) > head.sectionSize(column) + SLACK:
            faults.append(
                f"heading {column} of {_name(table)} needs {head.sectionSizeHint(column)} px, "
                f"has {head.sectionSize(column)}"
            )
    for row in range(table.rowCount()):
        if table.isRowHidden(row):
            continue
        for column in range(table.columnCount()):
            index = table.model().index(row, column)
            cell = cast(QWidget | None, table.cellWidget(row, column))
            need = cell.sizeHint() if cell is not None else table.sizeHintForIndex(index)
            has = table.visualRect(index).size()
            if need.height() > has.height() + SLACK or need.width() > has.width() + SLACK:
                faults.append(
                    f"row {row}, column {column} of {_name(table)} needs {need.toTuple()}, "
                    f"has {has.toTuple()}"
                )
    return faults


def _inside(first: QWidget, second: QWidget) -> bool:
    return first.isAncestorOf(second) or second.isAncestorOf(first)


def layout_faults(root: QWidget) -> list[str]:
    """Every text that is cut off or lies on another one, in words; empty when all is tidy."""

    faults: list[str] = []
    groups: dict[int, list[tuple[QWidget, QRect]]] = defaultdict(list)
    for leaf in _leaves(root):
        reason = ""
        if isinstance(leaf, QLabel):
            reason = _label(leaf)
        elif isinstance(leaf, QAbstractButton):
            reason = _button(leaf)
        elif isinstance(leaf, QComboBox):
            reason = _menu(leaf)
        elif isinstance(leaf, QLineEdit):
            reason = _field(leaf)
        if reason:
            faults.append(f"{_name(leaf)}: {reason}")
        if cut := _cut_by(leaf, root):
            faults.append(f"{_name(leaf)}: cut off by {cut}")
        place, _area = _viewport(leaf, root)
        groups[id(place)].append((leaf, QRect(leaf.mapTo(place, QPoint(0, 0)), leaf.size())))
    for group in groups.values():
        for (one, first), (two, second) in combinations(group, 2):
            both = first.intersected(second)
            if both.width() > SLACK and both.height() > SLACK and not _inside(one, two):
                faults.append(f"{_name(one)} lies on {_name(two)}: {both.getRect()}")
    for area in root.findChildren(QAbstractScrollArea):
        if not area.isVisibleTo(root):
            continue
        bar = area.horizontalScrollBar()
        off = area.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        if bar.maximum() > 0:
            faults.append(
                f"{_name(area)}: {bar.maximum()} px are out of sight at the side"
                + (" and no bar reaches them" if off else "")
            )
        if isinstance(area, QTableWidget):
            faults += _table(area)
    return faults


__all__ = ["layout_faults"]
