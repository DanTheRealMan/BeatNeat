"""A row of controls that wraps onto more lines when its pane is narrow.

Review's decision row (Approve and its menu, Keep as is, Skip for now, Evidence, More) sits under
the proposal, which takes a quarter of Review's width by default (0.8.14): at that width the row
cannot hold every button on one line, so it wraps instead of forcing the pane wider.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QSpacerItem, QWidget


class WrappingRowLayout(QLayout):
    """Left to right, starting a new line when the width runs out.

    ``addStretch`` pushes the items after it to the right end of their line (a line's spare
    width goes to its stretches, as in a box layout); a hidden widget takes no room; a nested
    layout (a split button) stays whole on one line. The minimum width is the widest single
    item, so the row never holds its pane wider than that.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = 8
        # 0.8.34 (part SB): heights already worked out, per width, until the layout changes
        # (every page's rows were laid out again for each width a layout pass asked about).
        self._heights: dict[int, int] = {}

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
        visible: list[tuple[QLayoutItem, QSize]] = []
        for item in self._items:
            if item.spacerItem() is not None:
                visible.append((item, QSize(0, 0)))
            elif not item.isEmpty():
                visible.append((item, item.sizeHint()))
        return visible

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        """Lay the items out in ``rect`` (when ``apply``); the height the lines need."""

        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        width = max(1, area.width())
        lines: list[list[tuple[QLayoutItem, QSize]]] = [[]]
        used: list[int] = [0]
        for item, size in self._visible():
            spacer = item.spacerItem() is not None
            line = lines[-1]
            solid = [entry for entry in line if entry[0].spacerItem() is None]
            needed = size.width() + (self._spacing if solid and not spacer else 0)
            if solid and not spacer and used[-1] + needed > width:
                lines.append([])
                used.append(0)
                line = lines[-1]
                needed = size.width()
            line.append((item, size))
            used[-1] += needed
        top = area.top()
        for line, line_used in zip(lines, used, strict=True):
            solid_sizes = [size for item, size in line if item.spacerItem() is None]
            if not solid_sizes:
                continue
            height = max(size.height() for size in solid_sizes)
            if apply:
                spacers = sum(1 for item, _size in line if item.spacerItem() is not None)
                spare = max(0, width - line_used)
                x = area.left()
                placed = False
                for item, size in line:
                    if item.spacerItem() is not None:
                        x += spare // spacers if spacers else 0
                        continue
                    if placed:
                        x += self._spacing
                    item.setGeometry(
                        QRect(
                            x,
                            top + (height - size.height()) // 2,
                            min(size.width(), width),
                            size.height(),
                        )
                    )
                    x += size.width()
                    placed = True
            top += height + self._spacing
        total = top - self._spacing - area.top() if top > area.top() else 0
        return total + margins.top() + margins.bottom()


__all__ = ["WrappingRowLayout"]
