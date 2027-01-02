"""A row of controls that wraps onto more lines when its pane is narrow.

Review's decision row (Approve and its menu, Keep as is, Skip for now, Evidence, More) sits under
the proposal, which takes a quarter of Review's width by default (0.8.14): at that width the row
cannot hold every button on one line, so it wraps instead of forcing the pane wider.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QSpacerItem, QWidget

from beatneat.ui.wrapping_check_box import WrappingCheckBox


class WrappingRowLayout(QLayout):
    """Left to right, starting a new line when the width runs out.

    ``addStretch`` pushes the items after it to the right end of their line (a line's spare
    width goes to its stretches, as in a box layout); a hidden widget takes no room; a nested
    layout (a split button) stays whole on one line. The minimum width is the widest single
    item, so the row never holds its pane wider than that.

    0.9.9: a widget whose size policy has a horizontal stretch (a text field) takes its line's
    spare width, and an item that is wider than the line and wraps itself (a named field) gets
    the height it then needs.

    0.9.10: before a line breaks, a widget named with ``let_shrink`` gets narrower, down to its
    minimum; and in a row that still needs more than one line, a widget named with
    ``let_move_down`` stands on the last line, so the buttons beside the title stay there.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._shrinking: list[QWidget] = []
        self._moving_down: list[QWidget] = []
        self._spacing = 8
        self._line_spacing: int | None = None
        # 0.8.34 (part SB): heights already worked out, per width, until the layout changes
        # (every page's rows were laid out again for each width a layout pass asked about).
        self._heights: dict[int, int] = {}
        # The items in view with their hints, for the same time: one opening of a page asked for
        # them several hundred times, and each answer is a few calls into Qt.
        self._shown: list[tuple[QLayoutItem, QSize]] | None = None

    # -- building ---------------------------------------------------------------------------

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)
        self.invalidate()

    def addLayout(self, layout: QLayout) -> None:
        """Add a nested layout (kept whole on one line)."""

        self.addChildLayout(layout)
        self.addItem(layout)

    def addStretch(self, _stretch: int = 1) -> None:
        """Add a stretch: the items after it sit at the right end of their line."""

        self.addItem(QSpacerItem(0, 0, QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum))

    def insertWidget(self, index: int, widget: QWidget) -> None:
        self.addWidget(widget)
        self._items.insert(index, self._items.pop())
        self.invalidate()

    def let_shrink(self, widget: QWidget) -> None:
        self._shrinking.append(widget)
        self.invalidate()

    def let_move_down(self, widget: QWidget) -> None:
        self._moving_down.append(widget)
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        self.invalidate()
        return item

    def spacing(self) -> int:
        return self._spacing

    def setSpacing(self, spacing: int) -> None:
        self._spacing = max(0, spacing)
        self.invalidate()

    def setLineSpacing(self, spacing: int) -> None:
        """The room between two lines (without it: the room between two items)."""

        self._line_spacing = max(0, spacing)
        self.invalidate()

    # -- sizes ------------------------------------------------------------------------------

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            height = self._heights[width] = self._arrange(QRect(0, 0, width, 0), apply=False)
        return height

    def invalidate(self) -> None:
        self._heights = {}
        self._shown = None
        super().invalidate()

    def sizeHint(self) -> QSize:
        """Every item on one line."""

        width = 0
        height = 0
        for item, size in self._visible():
            if item.spacerItem() is None:
                width += size.width() + (self._spacing if width else 0)
                height = max(height, size.height())
        margins = self.contentsMargins()
        return QSize(
            width + margins.left() + margins.right(), height + margins.top() + margins.bottom()
        )

    def minimumSize(self) -> QSize:
        """The widest single item (each line holds at least one)."""

        size = QSize(0, 0)
        for item, _hint in self._visible():
            if item.spacerItem() is None:
                size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return QSize(
            size.width() + margins.left() + margins.right(),
            size.height() + margins.top() + margins.bottom(),
        )

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    # -- arranging --------------------------------------------------------------------------

    def _visible(self) -> list[tuple[QLayoutItem, QSize]]:
        if self._shown is not None:
            return self._shown
        visible: list[tuple[QLayoutItem, QSize]] = []
        for item in self._items:
            if item.spacerItem() is not None:
                visible.append((item, QSize(0, 0)))
            elif not item.isEmpty():
                visible.append((item, item.sizeHint()))
        self._shown = visible
        return visible

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        """Lay the items out in ``rect`` (when ``apply``); the height the lines need."""

        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        width = max(1, area.width())
        lines: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        used: list[int] = [0]
        slack = 0  # what the current line's shrinking widgets can give
        for item, hint in self._in_order(width):
            spacer = item.spacerItem() is not None
            size = hint
            if hint.width() > width and item.hasHeightForWidth():
                size = QSize(width, item.heightForWidth(width))
            elif isinstance(item.widget(), WrappingCheckBox):
                # Its hint has the height for the width it had until now.
                size = QSize(hint.width(), item.heightForWidth(hint.width()))
            line = lines[-1]
            solid = [entry for entry in line if entry[0].spacerItem() is None]
            needed = size.width() + (self._spacing if solid and not spacer else 0)
            gives = self._slack(item, size)
            if solid and not spacer and used[-1] + needed > width + slack + gives:
                lines.append([])
                used.append(0)
                slack = 0
                line = lines[-1]
                needed = size.width()
            line.append((item, size))
            used[-1] += needed
            slack += gives
        top = area.top()
        between = self._spacing if self._line_spacing is None else self._line_spacing
        for line, line_used in zip(lines, used, strict=True):
            line, line_used = self._shrunk(line, line_used, width)
            solid_sizes = [size for item, size in line if item.spacerItem() is None]
            if not solid_sizes:
                continue
            height = max(size.height() for size in solid_sizes)
            if apply:
                spacers = sum(1 for item, _size in line if item.spacerItem() is not None)
                spare = max(0, width - line_used)
                growing = sum(1 for item, _size in line if _grows(item))
                extra = spare // growing if growing else 0
                spare = 0 if growing else spare
                x = area.left()
                placed = False
                for item, size in line:
                    if item.spacerItem() is not None:
                        x += spare // spacers if spacers else 0
                        continue
                    if placed:
                        x += self._spacing
                    wide = size.width() + (extra if _grows(item) else 0)
                    item.setGeometry(
                        QRect(
                            x,
                            top + (height - size.height()) // 2,
                            min(wide, width),
                            size.height(),
                        )
                    )
                    x += wide
                    placed = True
            top += height + between
        total = top - between - area.top() if top > area.top() else 0
        return total + margins.top() + margins.bottom()

    def _in_order(self, width: int) -> list[tuple[QLayoutItem, QSize]]:
        """The items as added; the widgets that move down come last when one line is too short."""

        visible = self._visible()
        if not self._moving_down:
            return visible
        solid = [(item, size) for item, size in visible if item.spacerItem() is None]
        least = sum(size.width() - self._slack(item, size) for item, size in solid)
        if least + self._spacing * (len(solid) - 1) <= width:
            return visible
        down = [entry for entry in visible if entry[0].widget() in self._moving_down]
        return [entry for entry in visible if entry not in down] + down

    def _slack(self, item: QLayoutItem, size: QSize) -> int:
        """How much narrower the item may get before its line breaks."""

        if item.widget() not in self._shrinking:
            return 0
        return max(0, size.width() - item.minimumSize().width())

    def _shrunk(
        self, line: list[tuple[QLayoutItem, QSize]], used: int, width: int
    ) -> tuple[list[tuple[QLayoutItem, QSize]], int]:
        """The line with its shrinking widgets as narrow as ``width`` asks for."""

        shrunk = []
        for item, size in line:
            taken = min(self._slack(item, size), max(0, used - width))
            used -= taken
            remaining = size.width() - taken
            height = size.height()
            if taken and item.hasHeightForWidth():
                height = max(height, item.heightForWidth(remaining))
            shrunk.append((item, QSize(remaining, height)))
        return shrunk, used


def _grows(item: QLayoutItem) -> bool:
    widget = item.widget()
    return widget is not None and widget.sizePolicy().horizontalStretch() > 0


class EqualColumnsLayout(QLayout):
    """Cards side by side, all equally wide, on as many lines as the width asks for.

    0.9.9: the steps and the scope cards of a tool page. A long word (German, a large text size)
    moves cards to the next line; it is never cut."""

    def __init__(self, parent: QWidget | None = None, *, minimum: int = 0) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = 6
        self._minimum = minimum
        self._heights: dict[int, int] = {}
        # The items in view and the widest of their minimum widths, for the same time.
        self._shown: list[QLayoutItem] | None = None
        self._least: int | None = None

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if not 0 <= index < len(self._items):
            return None
        item = self._items.pop(index)
        self.invalidate()
        return item

    def spacing(self) -> int:
        return self._spacing

    def setSpacing(self, spacing: int) -> None:
        self._spacing = max(0, spacing)
        self.invalidate()

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def invalidate(self) -> None:
        self._heights = {}
        self._shown = None
        self._least = None
        super().invalidate()

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            height = self._heights[width] = self._arrange(QRect(0, 0, width, 0), apply=False)
        return height

    def _visible(self) -> list[QLayoutItem]:
        if self._shown is None:
            self._shown = [item for item in self._items if not item.isEmpty()]
        return self._shown

    def _cell(self) -> int:
        if self._least is None:
            least = (item.minimumSize().width() for item in self._visible())
            self._least = max(least, default=0)
        # Without ``_minimum`` in what is kept: the cards of the inbox change it as they arrange.
        return max(self._minimum, self._least)

    def sizeHint(self) -> QSize:
        items = self._visible()
        width = len(items) * (self._cell() + self._spacing) - self._spacing if items else 0
        return QSize(max(0, width), self.heightForWidth(max(1, width)))

    def minimumSize(self) -> QSize:
        items = self._visible()
        height = max((item.minimumSize().height() for item in items), default=0)
        return QSize(self._cell() if items else 0, height)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        items = self._visible()
        if not items:
            return 0
        width = max(1, rect.width())
        columns = (width + self._spacing) // (self._cell() + self._spacing)
        columns = max(1, min(len(items), columns))
        cell = (width - self._spacing * (columns - 1)) // columns
        top = rect.top()
        for start in range(0, len(items), columns):
            line = items[start : start + columns]
            height = max(
                item.heightForWidth(cell) if item.hasHeightForWidth() else item.sizeHint().height()
                for item in line
            )
            if apply:
                for column, item in enumerate(line):
                    left = rect.left() + column * (cell + self._spacing)
                    item.setGeometry(QRect(left, top, cell, height))
            top += height + self._spacing
        return top - self._spacing - rect.top()


__all__ = ["EqualColumnsLayout", "WrappingRowLayout"]
