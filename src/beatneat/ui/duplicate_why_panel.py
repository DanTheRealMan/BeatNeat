"""The panel "Why this copy is kept" on Duplicates (0.9.10): what stays, what goes and the one
thing that decided, as a picture. Every step of the comparison opens under it.

It only draws a :class:`~beatneat.ui.duplicate_why.WhyView`. Its rows stay when another group is
shown: only their words change.
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Callable, Sequence
from html import escape
from itertools import pairwise
from typing import Any

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFocusEvent,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QKeyEvent,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QTextDocument,
    QTextOption,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QStyle,
    QStyleOptionButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import messages_duplicates as ticks
from beatneat.ui import review_messages as msg
from beatneat.ui.action_icons import NO_ACTION_ICON
from beatneat.ui.documentation_rendering import (
    documentation_theme,
    theme_tokens,
)
from beatneat.ui.duplicate_ticks import RemoveTick
from beatneat.ui.duplicate_why import FIRST_COPIES, Evidence, Icon, WhyCopy, WhyRound, WhyView
from beatneat.ui.focus_order import show_in_view
from beatneat.ui.theme import SPACE
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_text import BREAK_MARK, without_break_marks
from beatneat.ui.wrapping_row import WrappingRowLayout

# A long name's parts, each with the sign that ends it.
_PARTS = re.compile(r"[^-_()/\\]*[-_()/\\]|[^-_()/\\]+")
# Room around a row for its focus ring; the other parts keep the same distance from the edge.
_RING = 6
# Under this width, in letters of the panel's text, a label stands above its value.
_NARROW_LETTERS = 52
# The table of steps needs this many letters for each copy, else the steps are a list.
_COLUMN_LETTERS = 12
# The room left and right of a cell's words.
_CELL_PADDING = 18
# So many measures a wrapping label keeps: the words, the line and the height at a few widths.
_MEASURES_KEPT = 16


class WrapLabel(QLabel):
    """Selectable words that wrap. A single word wider than the line (a long file name) breaks
    inside; a copy to the clipboard leaves the break marks out."""

    def __init__(self, name: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        # Else a label with a padding of its own (the badge) moves its words to the right.
        self.setIndent(0)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.danger_prefix = False
        self._words = ""
        # The words with the break marks they have at this width.
        self._lines = ""
        # 0.9.13: what the words measure at the last few widths, until they or their font change.
        # The layouts ask for it again and again.
        self._measured: dict[tuple[object, ...], Any] = {}

    def words(self) -> str:
        return self._words

    def set_words(self, words: str) -> None:
        if words != self._words:
            self._words = words
            self._measured.clear()
            self._fit()
            self.updateGeometry()

    def _broken(self, width: int) -> str:
        """The words with break marks in those that are wider than a label of this width."""

        room = width - self._padding().width()
        key = ("words", room, self.devicePixelRatioF())
        return str(self._kept(key, lambda: self._break(room)))

    def _kept(self, key: tuple[object, ...], measure: Callable[[], Any]) -> Any:
        if key not in self._measured:
            found = measure()
            if len(self._measured) >= _MEASURES_KEPT:  # the border of the window is dragged
                self._measured.clear()
            self._measured[key] = found
        return self._measured[key]

    def _break(self, room: int) -> str:
        """Breaks after "_", "-" and slashes, and between letters only where such a part is too
        wide."""

        metrics = QFontMetrics(self.font())
        if metrics.horizontalAdvance(self._words) <= room:
            return self._words
        shown = []
        for word in self._words.split(" "):
            if metrics.horizontalAdvance(word) > room:
                parts = _PARTS.findall(word)
                word = BREAK_MARK.join(
                    BREAK_MARK.join(part) if metrics.horizontalAdvance(part) > room else part
                    for part in parts
                )
            shown.append(word)
        return " ".join(shown)

    def _padding(self) -> QSize:
        return self.size() - self.contentsRect().size()

    def sizeHint(self) -> QSize:
        """The words on one line."""

        key = ("line", self.devicePixelRatioF())
        width = self._kept(
            key, lambda: QFontMetrics(self.font()).horizontalAdvance(self._words) + 2
        )
        width += self._padding().width()
        return QSize(width, self.heightForWidth(width))  # the height of a line is rounded once

    def minimumSizeHint(self) -> QSize:
        letters = 4 * QFontMetrics(self.font()).averageCharWidth()
        return QSize(min(self.sizeHint().width(), letters + self._padding().width()), 0)

    def heightForWidth(self, width: int) -> int:
        padding = self._padding()

        def height() -> int:
            room = QRect(0, 0, max(1, width - padding.width()), 1 << 20)
            flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)
            words = self._broken(width)
            return QFontMetrics(self.font()).boundingRect(room, flags, words).height()

        key = ("height", width - padding.width(), self.devicePixelRatioF())
        return int(self._kept(key, height)) + padding.height()

    def _fit(self) -> None:
        lines = self._broken(self.width())
        if self.danger_prefix:
            prefix, separator, rest = lines.partition(" · ")
            colour = theme_tokens(self)["danger"]
            lines = (
                f'<span style="color:{colour}">{escape(prefix)}</span>{escape(separator + rest)}'
            )
        if lines != self._lines:
            self._lines = lines
            self.setText(lines)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            self._measured.clear()
            self._fit()
            self.updateGeometry()

    def _copy(self) -> None:
        if self.hasSelectedText():
            QGuiApplication.clipboard().setText(without_break_marks(self.selectedText()))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.hasSelectedText():
            self._copy()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        # The row's own menu does the same for every text of the panel.
        event.ignore()


class _Sign(QWidget):
    """The round sign before a copy: a tick, a person, a record or a minus."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self._icon: Icon = "keep"

    def set_icon(self, icon: Icon) -> None:
        if icon != self._icon:
            self._icon = icon
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = theme_tokens(self)
            colour = tokens["muted"] if self._icon == "remove" else tokens["accent"]
            pen = QPen(QColor(colour), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            if self._icon == "yours":
                painter.drawEllipse(QPointF(10, 7), 3.2, 3.2)
                shoulders = QPainterPath(QPointF(3.8, 16.6))
                shoulders.cubicTo(4.7, 13.4, 7.1, 11.9, 10, 11.9)
                shoulders.cubicTo(12.9, 11.9, 15.3, 13.4, 16.2, 16.6)
                painter.drawPath(shoulders)
                return
            painter.drawEllipse(QPointF(10, 10), 8.25, 8.25)
            if self._icon == "album":
                painter.drawEllipse(QPointF(10, 10), 2.2, 2.2)
            elif self._icon == "remove":
                painter.drawLine(QPointF(6.6, 10), QPointF(13.4, 10))
            else:
                tick = QPainterPath(QPointF(6.4, 10.3))
                tick.lineTo(8.8, 12.7)
                tick.lineTo(13.6, 7.5)
                painter.drawPath(tick)


class _Bar(QWidget):
    """A quantity from zero, on the same scale as the bar under it."""

    def __init__(self, parent: QWidget, *, kept: bool) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesWhyBar")
        self.share = 0.0
        self._kept = kept
        self.setFixedHeight(6)
        self.setMinimumWidth(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_share(self, share: float) -> None:
        if share != self.share:
            self.share = share
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            tokens = theme_tokens(self)
            area = QRectF(self.rect())
            painter.setBrush(QColor(tokens["raised2"]))
            painter.drawRoundedRect(area, 3, 3)
            if self.share > 0:
                area.setWidth(max(area.height(), area.width() * min(1.0, self.share)))
                painter.setBrush(QColor(tokens["accent" if self._kept else "line_strong"]))
                painter.drawRoundedRect(area, 3, 3)


class _Side:
    """One half of a picture: this copy, or the one you keep."""

    def __init__(self, parent: QWidget, *, kept: bool, bars: bool) -> None:
        self.label = QLabel(msg.DUP_WHY_OTHER() if kept else msg.DUP_WHY_THIS(), parent)
        self.label.setObjectName("duplicatesWhySide")
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value = WrapLabel("duplicatesWhyAmount" if bars else "duplicatesWhyName", parent)
        self.bar = _Bar(parent, kept=kept) if bars else None
        self.note = None if bars else WrapLabel("duplicatesWhyNote", parent)

    def show(self, value: str, share: float, note: str) -> None:
        self.value.set_words(value)
        if self.bar is not None:
            self.bar.set_share(share)
        if self.note is not None:
            self.note.set_words(note)
            self.note.setVisible(bool(note))


class _Picture(QFrame):
    """What decided: two bars, or two values one under the other."""

    def __init__(self, parent: QWidget, *, bars: bool) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesWhyPicture")
        self.bars = bars
        self.sides = tuple(_Side(self, kept=kept, bars=bars) for kept in (False, True))
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(SPACE[3], 10, SPACE[3], 10)
        self._grid.setHorizontalSpacing(SPACE[3])
        self._grid.setColumnStretch(1, 1)
        self._narrow: bool | None = None

    def show_evidence(self, evidence: Evidence, *, narrow: bool) -> None:
        this, other = self.sides
        this.show(evidence.this, evidence.this_share, evidence.this_note)
        other.show(evidence.other, evidence.other_share, evidence.other_note)
        self.arrange(narrow)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._line_up()

    def _line_up(self) -> None:
        """The words and the amounts of two pictures one under the other stand in line."""

        label = self.sides[0].label
        label.ensurePolished()
        letter = label.fontMetrics().averageCharWidth()
        beside = self._narrow is False
        self._grid.setColumnMinimumWidth(0, 9 * letter if beside else 0)
        self._grid.setColumnMinimumWidth(2, 9 * letter if self.bars and beside else 0)

    def arrange(self, narrow: bool) -> None:
        """A label beside its value, or above it in a narrow panel."""

        if narrow == self._narrow:
            return
        self._narrow = narrow
        grid = self._grid
        while (item := grid.takeAt(0)) is not None:
            if (inner := item.layout()) is not None:
                while inner.takeAt(0) is not None:
                    pass
                inner.deleteLater()
        self._line_up()
        grid.setVerticalSpacing(4 if narrow else SPACE[2])
        # In a narrow panel the third of the five rows is the room between the two halves.
        grid.setRowMinimumHeight(2, SPACE[1] if narrow else 0)
        top = Qt.AlignmentFlag.AlignTop
        middle = Qt.AlignmentFlag.AlignVCenter
        for number, side in enumerate(self.sides):
            row = number * 3 if narrow else number
            if side.bar is not None:
                grid.addWidget(side.label, row, 0, middle)
                if narrow:
                    grid.addWidget(side.value, row, 1, 1, 2, middle)
                    grid.addWidget(side.bar, row + 1, 0, 1, 3)
                else:
                    grid.addWidget(side.bar, row, 1, middle)
                    grid.addWidget(side.value, row, 2, middle)
                side.value.setAlignment(Qt.AlignmentFlag.AlignRight | middle)
                continue
            words = WrappingRowLayout()
            words.setSpacing(SPACE[3])
            words.setLineSpacing(2)
            words.addWidget(side.value)
            if side.note is not None:
                words.addWidget(side.note)
            if narrow:
                grid.addWidget(side.label, row, 0, 1, 3)
                grid.addLayout(words, row + 1, 0, 1, 3)
            else:
                grid.addWidget(side.label, row, 0, top)
                grid.addLayout(words, row, 1, 1, 2)


class _Row(QFrame):
    """One copy: its sign, what it is, its place, the reason and the picture."""

    moved = Signal(int)
    entered = Signal(object)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesWhyCopy")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.copy: WhyCopy | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(_RING - 2, 2, _RING - 2, 2)
        layout.setSpacing(5)
        self.sign = _Sign(self)
        layout.addWidget(self.sign, 0, Qt.AlignmentFlag.AlignTop)
        self.tick = RemoveTick(self)
        self.tick.setFixedSize(24, 24)
        self.tick.hide()
        layout.addWidget(self.tick, 0, Qt.AlignmentFlag.AlignTop)
        self._column = QVBoxLayout()
        self._column.setSpacing(2)
        head = WrappingRowLayout()
        head.setSpacing(10)
        head.setLineSpacing(4)
        self.title = WrapLabel("duplicatesWhyCopyTitle", self)
        self.badge = WrapLabel("duplicatesWhyBadge", self)
        head.addWidget(self.title)
        head.addWidget(self.badge)
        self._column.addLayout(head)
        self.place = WrapLabel("duplicatesWhyPlace", self)
        self._column.addWidget(self.place)
        self.reason = WrapLabel("duplicatesWhyReason", self)
        self._column.addWidget(self.reason)
        self._gap = QSpacerItem(0, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self._column.addItem(self._gap)
        layout.addLayout(self._column, 1)
        self._pictures: dict[bool, _Picture] = {}

    @property
    def picture(self) -> _Picture | None:
        """The picture that shows (None: only the sentence)."""

        evidence = None if self.copy is None else self.copy.evidence
        return None if evidence is None else self._pictures[evidence.kind == "bars"]

    def show_copy(self, copy: WhyCopy, *, narrow: bool) -> None:
        self.copy = copy
        self.sign.set_icon(copy.icon)
        self.title.set_words(copy.title)
        self.badge.set_words(copy.badge)
        self.badge.setVisible(bool(copy.badge))
        self.place.set_words(copy.place)
        self.place.setToolTip(copy.path)
        self.reason.set_words(copy.reason)
        self.reason.setVisible(bool(copy.reason))
        self.setAccessibleName(copy.spoken)
        bars = copy.evidence is not None and copy.evidence.kind == "bars"
        room = 0 if copy.evidence is None else 4
        self._gap.changeSize(0, room, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        if copy.evidence is not None:
            if bars not in self._pictures:
                self._pictures[bars] = picture = _Picture(self, bars=bars)
                self._column.addWidget(picture)
            self._pictures[bars].show_evidence(copy.evidence, narrow=narrow)
        for kind, picture in self._pictures.items():
            picture.setVisible(copy.evidence is not None and kind == bars)

    def set_narrow(self, narrow: bool) -> None:
        if (picture := self.picture) is not None:
            picture.arrange(narrow)

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.entered.emit(self)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        by = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}.get(Qt.Key(event.key()), 0)
        if by:
            self.moved.emit(by)
            event.accept()
            return
        if event.matches(QKeySequence.StandardKey.Copy) and self.copy is not None:
            QGuiApplication.clipboard().setText(self.copy.spoken)
            event.accept()
            return
        super().keyPressEvent(event)


class _Link(QPushButton):
    """A command in the colour of a link. Its words wrap where the panel is narrow (Qt's own
    button cuts them); ``chevron`` adds the sign of something that opens."""

    def __init__(self, name: str, parent: QWidget, *, words: str = "", chevron: str = "") -> None:
        super().__init__(words, parent)
        self.setObjectName(name)
        self.setProperty("actionIcon", NO_ACTION_ICON)
        self.setProperty("whyLink", True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chevron = chevron
        policy = QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _inner(self, width: int) -> QRect:
        """Where the words stand: inside the focus frame and after the sign."""

        return QRect(0, 0, width, 1 << 16).adjusted(24 if self.chevron else 2, 7, -2, -7)

    def _words_in(self, width: int) -> QSize:
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)
        return self.fontMetrics().boundingRect(self._inner(width), flags, self.text()).size()

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self.text()) + 1 - self._inner(0).width()
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        words = self.text().split() or [""]
        widest = max(self.fontMetrics().horizontalAdvance(word) for word in words) + 1
        return QSize(widest - self._inner(0).width(), self.sizeHint().height())

    def heightForWidth(self, width: int) -> int:
        return self._words_in(width).height() + 14

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            option = QStyleOptionButton()
            self.initStyleOption(option)
            option.text = ""
            self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)
            colour = QColor(theme_tokens(self)["accent" if self.underMouse() else "accent2"])
            painter.setFont(self.font())
            painter.setPen(colour)
            inner = self._inner(self.width())
            flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft)
            painter.drawText(inner, flags, self.text())
            if not self.chevron:
                return
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(colour, 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            # A 16 px sign, drawn on a grid of 20, beside the first line.
            painter.translate(2, inner.top() + (self.fontMetrics().height() - 16) / 2)
            painter.scale(0.8, 0.8)
            points = ((4.8, 7.5), (10.0, 12.7), (15.2, 7.5))
            if self.chevron == "right":
                points = ((7.5, 4.8), (12.7, 10.0), (7.5, 15.2))
            sign = QPainterPath(QPointF(*points[0]))
            sign.lineTo(*points[1])
            sign.lineTo(*points[2])
            painter.drawPath(sign)


class _Steps(QTextEdit):
    """The steps of one round as a table; as a list where the columns have no room."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesWhyTable")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._measure = QTextDocument(self)
        for document in (self.document(), self._measure):
            document.setDefaultTextOption(option)
            document.setDocumentMargin(0)
        self.round: WhyRound | None = None
        self._shown: tuple[object, ...] = ()
        self._measured: tuple[object, ...] = ()
        self._heights: dict[int, int] = {}

    def show_round(self, content: WhyRound) -> None:
        self.round = content
        self._heights.clear()
        self.setAccessibleName(content.heading)
        self.setAccessibleDescription(steps_text(content))
        self._render()
        self.updateGeometry()

    def _columns(self, width: int) -> tuple[int, int, int]:
        """The widths of the steps' names, one copy and the results, which never wrap. No room
        for the copies' values: 0 (then the steps are a list)."""

        content = self.round
        if content is None:
            return 0, 0, 0
        strong = QFont(self.font())
        strong.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(strong)
        words = [msg.DUP_RANK_RESULT(), *(step.result for step in content.steps)]
        last = _CELL_PADDING + max(metrics.horizontalAdvance(word) for word in words)
        first = _CELL_PADDING + max(metrics.horizontalAdvance(step.label) for step in content.steps)
        first = min(first, width * 3 // 10)
        each = (width - first - last) // len(content.names)
        if each < _COLUMN_LETTERS * metrics.averageCharWidth():
            return width - last, 0, last
        return width - last - each * len(content.names), each, last

    def as_list(self, width: int) -> bool:
        return self._columns(width)[1] == 0

    def _key(self, width: int) -> tuple[object, ...]:
        return id(self.round), width, documentation_theme(self), self.font().toString()

    def _markup(self, width: int) -> str:
        if self.round is None:
            return ""
        columns = self._columns(width)
        draw = _table_html if columns[1] else _list_html
        return draw(self.round, theme_tokens(self), columns)

    def _render(self) -> None:
        width = self.viewport().width()
        if (key := self._key(width)) != self._shown:
            self._shown = key
            self.document().setDefaultFont(self.font())
            self.setHtml(self._markup(width))

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            inner = max(40, width - 2 * self.frameWidth())
            if (key := self._key(inner)) != self._measured:
                self._measured = key
                self._measure.setDefaultFont(self.font())
                self._measure.setHtml(self._markup(inner))
            self._measure.setTextWidth(inner)
            height = math.ceil(self._measure.size().height()) + 2 * self.frameWidth()
            self._heights[width] = height
        return height

    def sizeHint(self) -> QSize:
        width = self.width() if self.width() > 100 else 480
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(80, 2 * self.fontMetrics().lineSpacing())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._render()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
            QEvent.Type.PaletteChange,
        }:
            self._heights.clear()
            self._render()
            self.updateGeometry()

    def wheelEvent(self, event: QWheelEvent) -> None:
        """Every step shows, so the wheel scrolls the pane around them."""

        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is None:
            event.ignore()
            return
        QGuiApplication.sendEvent(parent.viewport(), event)
        event.accept()


def _cell(
    text: str, *, colour: str, back: str = "", bold: bool = False, out: bool = False
) -> tuple[str, str]:
    style = [
        "padding-top: 6px; padding-bottom: 6px; padding-left: 8px; padding-right: 8px;",
        f"color: {colour};",
        f"background-color: {back};" if back else "",
        "font-weight: 600;" if bold else "",
        "text-decoration: line-through;" if out else "",
    ]
    return " ".join(part for part in style if part), html.escape(text)


def _td(cell: tuple[str, str], width: int, align: str = "left") -> str:
    style, text = cell
    return f'<td width="{width}" align="{align}" valign="top" style="{style}">{text}</td>'


def _table_html(content: WhyRound, tokens: dict[str, str], columns: tuple[int, int, int]) -> str:
    copies = len(content.names)
    first, each, last = columns
    muted, text, soft = tokens["muted"], tokens["text"], tokens["text2"]
    head = [_td(_cell(msg.DUP_WHY_COLUMN_STEP(), colour=muted, bold=True), first)]
    for number, (name, mark) in enumerate(zip(content.names, content.marks, strict=True)):
        style, words = _cell(name, colour=text, bold=True)
        colour = tokens["accent2"] if number == content.kept else soft
        under = f'<br><span style="color: {colour}; font-weight: 400;">{html.escape(mark)}</span>'
        head.append(_td((style, words + (under if mark else "")), each))
    head.append(_td(_cell(msg.DUP_RANK_RESULT(), colour=muted, bold=True), last))
    rows = [f"<tr>{''.join(head)}</tr>"]
    for step in content.steps:
        out = step.state == "out"
        back = tokens["accent_bg"] if out else ""
        ran = step.state != "open"
        cells = [_td(_cell(step.label, colour=text if ran else muted, back=back, bold=out), first)]
        for number in range(copies):
            value = step.values[number] if step.values else ""
            left = number in step.out
            cells.append(
                _td(_cell(value, colour=soft if left else text, back=back, out=left), each)
            )
        colour = tokens["accent2"] if out else muted
        cells.append(_td(_cell(step.result, colour=colour, back=back, bold=out), last))
        rows.append(f"<tr>{''.join(cells)}</tr>")
    return f'<table width="100%" cellspacing="0" cellpadding="0">{"".join(rows)}</table>'


def _list_html(content: WhyRound, tokens: dict[str, str], columns: tuple[int, int, int]) -> str:
    """The same steps with the values under each name: those that stay, then each that left."""

    first, _each, last = columns
    muted, text, soft = tokens["muted"], tokens["text"], tokens["text2"]
    rows = []
    kept = html.escape(content.names[content.kept])
    if mark := content.marks[content.kept]:
        kept += f' <span style="color: {tokens["accent2"]};">{html.escape(mark)}</span>'
    style, _none = _cell("", colour=text, bold=True)
    rows.append(f'<tr><td colspan="2" style="{style}">{kept}</td></tr>')
    for step in content.steps:
        out = step.state == "out"
        back = tokens["accent_bg"] if out else ""
        ran = step.state != "open"
        lines = []
        for name, value, left in _list_values(content, step.values, step.out):
            shown = html.escape(value)
            if left:
                shown = f'<span style="text-decoration: line-through;">{shown}</span>'
            lines.append(f"{html.escape(name)}: {shown}" if name else shown)
        colour = tokens["accent2"] if out else muted
        label = _cell(step.label, colour=text if ran else muted, back=back, bold=out)
        result = _cell(step.result, colour=colour, back=back, bold=out)
        cells = [_td(label, first), _td(result, last, "right")]
        if lines:
            cells = [cell.replace("padding-bottom: 6px", "padding-bottom: 0px") for cell in cells]
        rows.append(f"<tr>{''.join(cells)}</tr>")
        if lines:
            # The values have the whole width, also under the result.
            style, _none = _cell("", colour=soft, back=back)
            style = style.replace("padding-top: 6px", "padding-top: 0px")
            rows.append(f'<tr><td colspan="2" style="{style}">{"<br>".join(lines)}</td></tr>')
    return f'<table width="100%" cellspacing="0" cellpadding="0">{"".join(rows)}</table>'


def _list_values(
    content: WhyRound, values: Sequence[str], out: frozenset[int]
) -> list[tuple[str, str, bool]]:
    """``(name, value, left)``: the values that stay without their names, each once."""

    stay = dict.fromkeys(
        value for number, value in enumerate(values) if value and number not in out
    )
    lines = [("", ", ".join(stay), False)] if stay else []
    lines += [(content.names[number], values[number], True) for number in sorted(out)]
    return lines


def steps_text(content: WhyRound) -> str:
    """The steps as plain lines, for a screen reader."""

    lines = [
        f"{name}: {mark}." for name, mark in zip(content.names, content.marks, strict=True) if mark
    ]
    for step in content.steps:
        values = [
            f"{name}: {msg.DUP_WHY_LOST(value=value) if number in step.out else value}"
            for number, (name, value) in enumerate(zip(content.names, step.values, strict=False))
            if value
        ]
        lines.append(f"{step.label}: {step.result}. {', '.join(values)}".strip())
    return "\n".join(lines)


class DuplicateWhyPanel(QFrame):
    """Why the copies of the selected group stay or go."""

    remove_toggled = Signal(str, bool)
    steps_toggled = Signal(bool)
    settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("duplicatesWhyKept")
        self.view: WhyView | None = None
        self.steps_open = False
        self._narrow = False
        self._every_copy = False
        self._encoding: tuple[str, tuple[tuple[str, str], ...]] = ("", ())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, SPACE[2])
        outer.setSpacing(6)

        head = self._inset(outer, spacing=6)
        self.title = WrapLabel("duplicatesWhyKeptTitle", self)
        self.lead = WrapLabel("duplicatesWhyLead", self)
        head.addWidget(self.title)
        head.addWidget(self.lead)

        outer.addSpacing(4)
        keep = self._group(outer)
        self.keep_heading = self._heading(msg.DUP_WHY_KEEP(), keep)
        self.kept_rows: list[_Row] = []
        self._kept_box = self._rows_box(keep)
        self.more_kept = self._more_button(keep)
        self._rule = self._line(outer)
        remove = self._group(outer)
        self.remove_heading = self._heading(msg.DUP_CARD_DROP(), remove)
        self.remove_heading.danger_prefix = True
        self.remove_heading.setTextFormat(Qt.TextFormat.RichText)
        self.removed_rows: list[_Row] = []
        self._removed_box = self._rows_box(remove)
        self.more_removed = self._more_button(remove)
        self._ticks: dict[str, bool] = {}
        self.follow_heading = self._heading(ticks.DUP_TICK_FOLLOWS(), remove)
        self.follows = WrapLabel("duplicatesWhyReason", self)
        remove.addWidget(self.follows)

        self.steps_box = QWidget(self)
        self.steps_box.setObjectName("duplicatesWhyStepsBox")
        steps = QVBoxLayout(self.steps_box)
        steps.setContentsMargins(_RING, 0, _RING, 0)
        steps.setSpacing(10)
        self._line(steps)
        self.steps_note = WrapLabel("duplicatesWhyLead", self.steps_box)
        steps.addWidget(self.steps_note)
        self._rounds_box = QVBoxLayout()
        self._rounds_box.setSpacing(10)
        steps.addLayout(self._rounds_box)
        self.steps_tables: list[_Steps] = []
        self._steps_headings: list[WrapLabel] = []
        self.captions = WrapLabel("duplicatesWhyPlace", self.steps_box)
        steps.addWidget(self.captions)
        self.encoding_heading = WrapLabel("duplicatesWhyHeading", self.steps_box)
        self.encoding = WrapLabel("duplicatesWhyPlace", self.steps_box)
        steps.addWidget(self.encoding_heading)
        steps.addWidget(self.encoding)
        outer.addWidget(self.steps_box)

        self._line(outer)
        # The links' own (unseen) focus frames stand outside the line's ends.
        foot = QVBoxLayout()
        foot.setContentsMargins(_RING - 2, 0, _RING - 2, 0)
        outer.addSpacing(-4)
        outer.addLayout(foot)
        links = WrappingRowLayout()
        links.setSpacing(SPACE[5])
        links.setLineSpacing(0)
        self.steps_button = _Link(
            "duplicatesWhySteps", self, words=msg.DUP_WHY_STEPS(), chevron="right"
        )
        self.steps_button.clicked.connect(self._toggle_steps)
        links.addWidget(self.steps_button)
        links.addStretch()
        self.settings_link = _Link(
            "duplicatesOrderSettingButton", self, words=msg.DUP_WHY_SETTINGS()
        )
        self.settings_link.setToolTip(msg.DUP_CARD_RANKING_TIP())
        self.settings_link.clicked.connect(self.settings_requested)
        links.addWidget(self.settings_link)
        foot.addLayout(links)
        self.show_view(None)

    # Building ---------------------------------------------------------------------------------

    def _inset(self, outer: QVBoxLayout, *, spacing: int) -> QVBoxLayout:
        inner = QVBoxLayout()
        inner.setContentsMargins(_RING, 0, _RING, 0)
        inner.setSpacing(spacing)
        outer.addLayout(inner)
        return inner

    def _group(self, outer: QVBoxLayout) -> QVBoxLayout:
        group = QVBoxLayout()
        group.setSpacing(5)
        outer.addLayout(group)
        return group

    def _heading(self, words: str, outer: QVBoxLayout) -> WrapLabel:
        heading = WrapLabel("duplicatesWhyHeading", self)
        heading.set_words(words)
        self._inset(outer, spacing=0).addWidget(heading)
        return heading

    def _line(self, outer: QLayout) -> QFrame:
        line = QFrame(outer.parentWidget() or self)
        line.setObjectName("duplicatesWhyLine")
        line.setFixedHeight(1)
        if isinstance(outer, QVBoxLayout) and outer is self.layout():
            self._inset(outer, spacing=0).addWidget(line)
        else:
            outer.addWidget(line)
        return line

    def _rows_box(self, outer: QVBoxLayout) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(2)
        outer.addLayout(box)
        return box

    def _more_button(self, outer: QVBoxLayout) -> _Link:
        button = _Link("duplicatesWhyMore", self)
        button.clicked.connect(self._show_every_copy)
        # In line with the copies' names, after their signs; the focus frame stands outside.
        box = QHBoxLayout()
        box.setContentsMargins(_RING - 2 + 20 + SPACE[3], 0, _RING - 2, 0)
        box.addWidget(button)
        box.addStretch(1)
        outer.addLayout(box)
        return button

    # Showing ----------------------------------------------------------------------------------

    @property
    def rows(self) -> list[_Row]:
        """The copies that show, from the top."""

        return [row for row in (*self.kept_rows, *self.removed_rows) if row.copy is not None]

    def show_view(
        self,
        view: WhyView | None,
        *,
        same_group: bool = False,
        choices: dict[str, bool] | None = None,
        follows: str = "",
    ) -> None:
        """Show a group's reasons (None: no group)."""

        self._ticks = choices or {}
        self.follow_heading.setVisible(bool(follows))
        self.follows.setVisible(bool(follows))
        self.follows.set_words(follows)
        checked = sum(self._ticks.values())
        self.remove_heading.set_words(
            ticks.DUP_TICK_TOTAL(count=checked, total=len(self._ticks))
            if checked
            else ticks.DUP_TICK_NONE()
            if self._ticks
            else msg.DUP_CARD_DROP()
        )
        self.view = view
        self._every_copy = self._every_copy and same_group
        self.setVisible(view is not None)
        if view is None:
            return
        self.title.set_words(view.title)
        self.lead.set_words(view.lead)
        self.lead.setVisible(bool(view.lead))
        self._fill()
        self.steps_button.setVisible(bool(view.rounds))
        self._fill_steps()

    def _fill(self) -> None:
        view = self.view
        if view is None:
            return
        made = False
        for copies, rows, box, more in (
            (view.kept, self.kept_rows, self._kept_box, self.more_kept),
            (view.removed, self.removed_rows, self._removed_box, self.more_removed),
        ):
            # One copy more than the first five shows at once: a button would take its place.
            shown = len(copies)
            if not self._every_copy and shown > FIRST_COPIES + 1:
                shown = FIRST_COPIES
            while len(rows) < shown:
                row = _Row(self)
                row.tick.changed.connect(self.remove_toggled)
                row.moved.connect(self._step_row)
                row.entered.connect(self._row_entered)
                rows.append(row)
                box.addWidget(row)
                made = True
            for number, row in enumerate(rows):
                if number < shown:
                    copy = copies[number]
                    row.show_copy(copy, narrow=self._narrow)
                    row.sign.setVisible(copy.path not in self._ticks)
                    row.tick.setVisible(copy.path in self._ticks)
                    if copy.path in self._ticks:
                        row.tick.show_file(copy.path, self._ticks[copy.path])
                else:
                    row.copy = None
                row.setVisible(number < shown)
            more.setVisible(shown < len(copies))
            if shown < len(copies):
                more.setText(msg.DUP_WHY_MORE(n=len(copies) - shown))
        for part in (self._rule, self.remove_heading):
            part.setVisible(bool(view.removed))
        if made:
            order = self.focus_order()
            for first, second in pairwise(order):
                QWidget.setTabOrder(first, second)
        self._set_stop(next((row for row in self.rows if row.hasFocus()), None))

    def _show_every_copy(self) -> None:
        pressed = self.sender()
        rows = self.removed_rows if pressed is self.more_removed else self.kept_rows
        first = sum(1 for row in rows if row.copy is not None)
        self._every_copy = True
        self._fill()
        if first < len(rows):
            rows[first].setFocus(Qt.FocusReason.OtherFocusReason)

    # Keyboard: one Tab stop for the copies, Up and Down between them --------------------------

    def focus_order(self) -> list[QWidget]:
        return [
            *self.kept_rows,
            self.more_kept,
            *self.removed_rows,
            self.more_removed,
            *self.steps_tables,
            self.steps_button,
            self.settings_link,
        ]

    def _set_stop(self, stop: _Row | None) -> None:
        rows = self.rows
        if stop is None or stop.copy is None:
            stop = rows[0] if rows else None
        for row in rows:
            policy = Qt.FocusPolicy.StrongFocus if row is stop else Qt.FocusPolicy.ClickFocus
            if row.focusPolicy() != policy:
                row.setFocusPolicy(policy)

    def _row_entered(self, row: object) -> None:
        if isinstance(row, _Row):
            self._set_stop(row)

    def _step_row(self, by: int) -> None:
        rows = self.rows
        at = next((n for n, row in enumerate(rows) if row.hasFocus()), None)
        if at is not None and 0 <= at + by < len(rows):
            rows[at + by].setFocus(Qt.FocusReason.OtherFocusReason)

    # Every step -------------------------------------------------------------------------------

    def _toggle_steps(self) -> None:
        self.set_steps_open(not self.steps_open)
        self.steps_toggled.emit(self.steps_open)
        # The steps push the button out of sight: to what it opened, and back to it.
        target: QWidget = self.steps_button
        if self.steps_open:
            target = next((table for table in self.steps_tables if table.isVisible()), target)
        target.setFocus(Qt.FocusReason.OtherFocusReason)
        QTimer.singleShot(0, target, lambda: show_in_view(target))  # once it has its place

    def set_steps_open(self, opened: bool) -> None:
        self.steps_open = opened
        self.steps_button.chevron = "down" if opened else "right"
        self.steps_button.setText(msg.DUP_WHY_STEPS_HIDE() if opened else msg.DUP_WHY_STEPS())
        self._fill_steps()

    def set_encoding(self, name: str, facts: Sequence[tuple[str, str]]) -> None:
        """What is known of the selected copy's encoder; it shows with the steps."""

        self._encoding = (name, tuple(facts))
        self._fill_encoding()

    def _fill_encoding(self) -> None:
        name, facts = self._encoding
        for part in (self.encoding_heading, self.encoding):
            part.setVisible(bool(facts))
        if facts:
            self.encoding_heading.set_words(msg.DUP_CARD_ENCODING() + f": {name}")
            self.encoding.set_words("\n".join(f"{key}: {value}" for key, value in facts))

    def _fill_steps(self) -> None:
        view = self.view
        shown = bool(self.steps_open and view is not None and view.rounds)
        self.steps_box.setVisible(shown)
        if view is None or not shown:
            return
        self.steps_note.set_words(view.steps_note)
        self.steps_note.setVisible(bool(view.steps_note))
        while len(self.steps_tables) < len(view.rounds):
            heading = WrapLabel("duplicatesWhyHeading", self.steps_box)
            table = _Steps(self.steps_box)
            self._rounds_box.addWidget(heading)
            self._rounds_box.addWidget(table)
            QWidget.setTabOrder(
                self.steps_tables[-1] if self.steps_tables else self.more_removed, table
            )
            self._steps_headings.append(heading)
            self.steps_tables.append(table)
        for number, (heading, table) in enumerate(
            zip(self._steps_headings, self.steps_tables, strict=True)
        ):
            used = number < len(view.rounds)
            if used:
                heading.set_words(view.rounds[number].heading)
                table.show_round(view.rounds[number])
            heading.setVisible(used)
            table.setVisible(used)
        self.captions.set_words("\n".join(view.captions))
        self.captions.setVisible(bool(view.captions))
        self._fill_encoding()

    # Width ------------------------------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        narrow = self.width() < _NARROW_LETTERS * self.reason_width()
        if narrow != self._narrow:
            self._narrow = narrow
            for row in self.rows:
                row.set_narrow(narrow)

    def reason_width(self) -> int:
        """The width of a letter of the panel's text."""

        return self.lead.fontMetrics().averageCharWidth()


__all__ = ["DuplicateWhyPanel", "WrapLabel", "steps_text"]
