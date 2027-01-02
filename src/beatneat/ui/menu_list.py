"""The main menu's list: one row for each page, in one box for each group (0.9.13).

The list keeps one plain row for each page, so a row's number stays the page's number. The boxes
are painted behind the rows and the space between them belongs to no row: a click there opens
nothing. The page that is open is filled with the accent colour; only the row the keyboard is on
has an outline. ``ui/menu_layout.py`` says where everything stands.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QListWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from beatneat.ui.documentation_rendering import documentation_theme, theme_tokens
from beatneat.ui.menu_layout import MEDIUM_POINTS, MenuSizes, RowPlan, plan_rows
from beatneat.ui.widget_paint import widget_painter

# The words a row shows now (the short name where the narrow form has no room for the whole
# one), and the name of its picture.
MENU_NAME_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 4
MENU_ICON_ROLE: Final = int(Qt.ItemDataRole.UserRole) + 5
# The narrow form's names against the list's own words.
NARROW_NAME: Final = 0.85
_KEYBOARD: Final = frozenset(
    {
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
    }
)

ModelIndex = QModelIndex | QPersistentModelIndex


def font_points(font: QFont) -> float:
    """The size of ``font`` in points, also when it was given in pixels."""

    points = font.pointSizeF()
    if points > 0:
        return points
    pixels = font.pixelSize()
    return pixels * 0.75 if pixels > 0 else MEDIUM_POINTS


def menu_font(base: QFont, share: float = 1.0, *, strong: bool = False) -> QFont:
    """``base`` at ``share`` of its size."""

    font = QFont(base)
    font.setPointSizeF(font_points(base) * share)
    font.setWeight(QFont.Weight.DemiBold if strong else QFont.Weight.Normal)
    return font


@dataclass(frozen=True, slots=True)
class _RowLook:
    """What a row shows in one state, and where."""

    rect: QRect
    fill: QColor | None
    font: QFont
    ink: QColor
    icon: QIcon
    picture: QRect
    words: QRect
    flags: int
    shown: str


@dataclass(slots=True)
class _Drawn:
    """What the last painting worked out, until something in it changes.

    0.9.13: every change of page paints the whole menu again, and each question to Qt may wait
    for a worker thread's turn to end. The rows asked several hundred: 0.1 s of each opening."""

    colours: dict[str, str]
    ratio: float
    boxes: tuple[QRectF, ...]
    # By row, chosen, pointed at, outlined (the menu's own dictionary, see ``MenuList``).
    rows: dict[tuple[int, bool, bool, bool], _RowLook]
    rects: dict[int, QRect] = field(default_factory=dict)


class MenuList(QListWidget):
    """The rows of the main menu, in their boxes."""

    # The form or the Text size changed: the marks on the rows and the menu's width follow.
    sizes_changed = Signal()

    def __init__(self, boxes: Sequence[Sequence[int]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._boxes = tuple(tuple(box) for box in boxes)
        self._plan = RowPlan()
        self._icons: Callable[[str], QIcon] | None = None
        self._outlined = False
        self._drawn: _Drawn | None = None
        # The rows' pictures go with the menu: a deleted window is garbage that Python may free
        # on a worker thread, and a picture may not be freed there.
        rows: dict[tuple[int, bool, bool, bool], _RowLook] = {}
        self._row_looks = rows
        self.destroyed.connect(lambda *_object: rows.clear())
        self._painting = False
        self.sizes = MenuSizes.of(font_points(self.font()), narrow=False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setIconSize(QSize(self.sizes.icon, self.sizes.icon))
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setItemDelegate(_RowDelegate(self))

    # The form ---------------------------------------------------------------------------------

    @property
    def narrow(self) -> bool:
        return self.sizes.narrow

    def set_narrow(self, narrow: bool) -> None:
        self._resize_rows(MenuSizes.of(font_points(self.font()), narrow=narrow))

    def set_icons(self, loader: Callable[[str], QIcon]) -> None:
        self._icons = loader
        self._drawn = None

    def least_height(self) -> int:
        """The height that shows every row without scrolling, the gaps at their smallest."""

        return self._planned().least

    def row_icon(self, index: ModelIndex) -> QIcon:
        """A row's picture: dark tiles in Midnight, light ones in Daylight."""

        name = index.data(MENU_ICON_ROLE)
        if self._icons is not None and name and documentation_theme(self) == "light":
            light = self._icons(f"{name}-light")
            if not light.isNull():
                return light
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        return icon if isinstance(icon, QIcon) else QIcon()

    def _resize_rows(self, sizes: MenuSizes) -> None:
        if sizes == self.sizes:
            return
        self.sizes = sizes
        self.setIconSize(QSize(sizes.icon, sizes.icon))
        self.doItemsLayout()
        self.viewport().update()
        self.sizes_changed.emit()

    # Where the rows stand ---------------------------------------------------------------------

    def _planned(self) -> RowPlan:
        shown = [
            [row for row in box if row < self.count() and not self.isRowHidden(row)]
            for box in self._boxes
        ]
        return plan_rows(shown, self.sizes, self.viewport().height())

    def row_height(self, row: int) -> int:
        """A row with the room above and below it."""

        return self._plan.above.get(row, 0) + self.sizes.row + self._plan.below.get(row, 0)

    def _sides(self) -> tuple[int, int]:
        """The room left and right of the boxes; a scroll bar takes the right one's place."""

        bar = self.verticalScrollBar()
        taken = bar.width() if bar.isVisible() else 0
        return self.sizes.side, max(2, self.sizes.side - taken)

    def doItemsLayout(self) -> None:
        self._drawn = None
        self._plan = self._planned()
        super().doItemsLayout()

    def updateGeometries(self) -> None:
        self._drawn = None  # a scroll bar came or went
        super().updateGeometries()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        self._drawn = None
        super().scrollContentsBy(dx, dy)

    def dataChanged(
        self, top_left: ModelIndex, bottom_right: ModelIndex, roles: Sequence[int] = ()
    ) -> None:
        self._drawn = None
        super().dataChanged(top_left, bottom_right, list(roles))

    def sizeHintForRow(self, row: int) -> int:
        return self.sizes.row if 0 <= row < self.count() else -1

    def visualRect(self, index: ModelIndex) -> QRect:
        # Only while it paints: the rows stand still then.
        kept = self._drawn.rects if self._painting and self._drawn is not None else None
        if kept is None:
            return self._rect_of(index)
        row = index.row()
        if row not in kept:
            kept[row] = self._rect_of(index)
        return QRect(kept[row])

    def _rect_of(self, index: ModelIndex) -> QRect:
        rect = super().visualRect(index)
        if not rect.isValid():
            return rect
        left, right = self._sides()
        row = index.row()
        return QRect(
            left + self.sizes.box,
            rect.top() + self._plan.above.get(row, 0),
            max(1, self.viewport().width() - left - right - 2 * self.sizes.box),
            self.sizes.row,
        )

    def indexAt(self, point: QPoint) -> QModelIndex:
        index = super().indexAt(point)
        if index.isValid() and self.visualRect(index).contains(point):
            return index
        return QModelIndex()

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._drawn = None
        super().resizeEvent(event)
        if self._planned() != self._plan:
            self.doItemsLayout()

    # The keyboard's outline -------------------------------------------------------------------

    @property
    def outlined(self) -> bool:
        """Whether the current row has the keyboard's outline."""

        return self._outlined and self.hasFocus() and self.currentIndex().isValid()

    def _outline(self, shown: bool) -> None:
        self._outlined = shown
        self.viewport().update()

    def focusInEvent(self, event: QFocusEvent) -> None:
        reason = event.reason()
        if reason in _KEYBOARD:
            self._outline(True)
        elif reason == Qt.FocusReason.MouseFocusReason:
            self._outline(False)
        super().focusInEvent(event)
        self.viewport().update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.viewport().update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        self._outline(True)
        super().keyPressEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._outline(False)
        super().mousePressEvent(event)

    def currentChanged(self, current: ModelIndex, previous: ModelIndex) -> None:
        super().currentChanged(current, previous)
        # The outline stands outside its row.
        self.viewport().update()

    def changeEvent(self, event: QEvent) -> None:
        self._drawn = None  # another look, font or direction
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self.set_narrow(self.narrow)
            self.viewport().update()

    # Painting ---------------------------------------------------------------------------------

    def box_rects(self) -> tuple[QRect, ...]:
        """The boxes, where they are drawn."""

        edge = self.sizes.box
        found = []
        for box in self._plan.boxes:
            first = self.visualItemRect(self.item(box[0]))
            last = self.visualItemRect(self.item(box[-1]))
            found.append(first.united(last).adjusted(-edge, -edge, edge, edge))
        return tuple(found)

    @property
    def drawn(self) -> _Drawn | None:
        """What this painting can use again. None: the row is painted for something else."""

        return self._drawn if self._painting else None

    def _drawn_now(self) -> _Drawn:
        """What the last painting worked out, if it still holds."""

        colours, ratio = theme_tokens(self), self.devicePixelRatioF()
        drawn = self._drawn
        if drawn is None or drawn.colours is not colours or drawn.ratio != ratio:
            boxes = tuple(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5) for rect in self.box_rects())
            self._row_looks.clear()
            drawn = self._drawn = _Drawn(colours, ratio, boxes, self._row_looks)
        return drawn

    def paintEvent(self, event: QPaintEvent) -> None:
        self.executeDelayedItemsLayout()
        drawn = self._drawn_now()
        colours = drawn.colours
        with widget_painter(self.viewport()) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(colours["line"]), 1))
            painter.setBrush(QColor(colours["raised"]))
            radius = self.sizes.box_radius
            for box in drawn.boxes:
                painter.drawRoundedRect(box, radius - 0.5, radius - 0.5)
        self._painting = True
        try:
            super().paintEvent(event)
        finally:
            self._painting = False
        if not self.outlined:
            return
        with widget_painter(self.viewport()) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(colours["focus"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # Two pixels wide, one pixel off the row: it shows on the chosen row too.
            ring = QRectF(self.visualRect(self.currentIndex())).adjusted(-2, -2, 2, 2)
            radius = self.sizes.row_radius + 2
            painter.drawRoundedRect(ring, radius, radius)


class _RowDelegate(QStyledItemDelegate):
    """Paints a row: its fill, its picture and its name (its number is a widget over it)."""

    def __init__(self, menu: MenuList) -> None:
        super().__init__(menu)
        self._menu = menu

    def sizeHint(self, option: QStyleOptionViewItem, index: ModelIndex) -> QSize:
        return QSize(1, self._menu.row_height(index.row()))

    def updateEditorGeometry(
        self, editor: QWidget, option: QStyleOptionViewItem, index: ModelIndex
    ) -> None:
        """The widget over a row starts where the name starts; in the narrow form it covers the
        row, for the badge on the picture."""

        sizes = self._menu.sizes
        rect = self._menu.visualRect(index)
        if not sizes.narrow:
            rect.adjust(sizes.cell + sizes.icon + sizes.icon_gap, 0, -sizes.cell, 0)
        editor.setGeometry(rect)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: ModelIndex) -> None:
        menu = self._menu
        state = option.state
        row = index.row()
        key = (
            row,
            bool(state & QStyle.StateFlag.State_Selected),
            bool(state & QStyle.StateFlag.State_MouseOver),
            menu.outlined and row == menu.currentIndex().row(),
        )
        drawn = menu.drawn
        look = drawn.rows.get(key) if drawn is not None else None
        painter.save()
        if look is None:
            look = self._look(painter, index, *key[1:])
            if drawn is not None:
                drawn.rows[key] = look
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if look.fill is not None:
            radius = menu.sizes.row_radius
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(look.fill)
            painter.drawRoundedRect(look.rect, radius, radius)
        painter.setFont(look.font)
        painter.setPen(look.ink)
        look.icon.paint(painter, look.picture)
        painter.drawText(look.words, look.flags, look.shown)
        painter.restore()

    def _look(
        self, painter: QPainter, index: ModelIndex, chosen: bool, pointed: bool, outlined: bool
    ) -> _RowLook:
        menu = self._menu
        sizes = menu.sizes
        colours = theme_tokens(menu)
        rect = menu.visualRect(index)
        fill = "accent" if chosen else "raised2" if pointed else ""
        ink = "accent_ink" if chosen else "text" if pointed or outlined else "text2"
        name = str(index.data(MENU_NAME_ROLE) or "")
        font = menu_font(menu.font(), NARROW_NAME if sizes.narrow else 1, strong=chosen)
        painter.setFont(font)
        metrics = QFontMetricsF(painter.font())
        if sizes.narrow:
            line = round(14 * sizes.scale)
            top = rect.top() + (sizes.row - sizes.icon - sizes.icon_gap - line) // 2
            left = rect.left() + (rect.width() - sizes.icon) // 2
            words = QRect(
                rect.left(), top + sizes.icon + sizes.icon_gap, rect.width(), max(1, line)
            )
            flags = Qt.AlignmentFlag.AlignCenter
        else:
            left = rect.left() + sizes.cell
            top = rect.top() + (sizes.row - sizes.icon) // 2
            start = left + sizes.icon + sizes.icon_gap
            words = QRect(start, rect.top(), rect.right() + 1 - sizes.cell - start, rect.height())
            flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        return _RowLook(
            rect=rect,
            fill=QColor(colours[fill]) if fill else None,
            font=font,
            ink=QColor(colours[ink]),
            icon=menu.row_icon(index),
            picture=QRect(left, top, sizes.icon, sizes.icon),
            words=words,
            flags=int(flags | Qt.TextFlag.TextDontClip),
            shown=metrics.elidedText(name, Qt.TextElideMode.ElideRight, words.width() + 1),
        )


__all__ = [
    "MENU_ICON_ROLE",
    "MENU_NAME_ROLE",
    "NARROW_NAME",
    "MenuList",
    "ModelIndex",
    "font_points",
    "menu_font",
]
