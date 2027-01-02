"""What the Inbox pages are built of: words that wrap, cards, links, menu fields, lists of marks,
the amber bar and the frame of a dialog.

Nothing here cuts a word off. A text that is wider than its place goes on in the next line, and a
row of controls moves to the next line, so the same page works in every language and text size.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from functools import partial
from html import escape
from itertools import pairwise
from typing import Final, Literal, NamedTuple, Self

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
    QTextDocument,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QMenu,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStyleOptionComboBox,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from beatneat.messages import Message
from beatneat.ui import messages_inbox as m
from beatneat.ui.focus_order import one_tab_stop
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.inbox_icons import Mark, picture
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.theme import MONO_FAMILIES
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.window_text import BREAK_MARK, without_break_marks
from beatneat.ui.wrapping_row import EqualColumnsLayout, WrappingRowLayout

type Tone = Literal["", "ok", "danger", "accent", "count"]

# A part of a name longer than this may break inside.
_LONG: Final = 18
_WORD: Final = re.compile(rf"\S{{{_LONG + 1},}}")
# What stands for the size of a path in the text around it, until the text knows its own.
_SMALLER: Final = "font-size:smaller"
# The same for a colour: the name of its token, until the text knows its theme.
_COLOUR: Final = re.compile(r"color:@(\w+)")
_NO_BREAK: Final = "\u2060"
# A text longer than this fills several lines, which then stand a little further apart.
_SENTENCES: Final = 70
# Text size "Medium": the height of a line of body text, which the measures below are made for.
_LINE: Final = 17


class Marked(str):
    """Text that is markup already (made by the functions below, never by a caller's string)."""

    __slots__ = ()


def breakable(text: str) -> str:
    """The text with places to break in its very long words: after a slash, or anywhere."""

    return _WORD.sub(_with_breaks, text)


def _with_breaks(word: re.Match[str]) -> str:
    parts = []
    run = 0
    for letter in word[0]:
        parts.append(letter)
        run += 1
        if letter in "\\/_" or run >= _LONG:
            parts.append(BREAK_MARK)
            run = 0
    return "".join(parts)


def plain(text: str) -> Marked:
    return text if isinstance(text, Marked) else Marked(escape(breakable(text)))


def bold(text: str, *, ink: bool = True) -> Marked:
    """``ink``: in the colour of the main text, also inside a softer sentence."""

    return coloured(text, "text") if ink else Marked(f"<b>{plain(text)}</b>")


def coloured(text: str, token: str) -> Marked:
    """Bold words in the colour of ``token``, whichever theme the page has."""

    return Marked(f'<b style="color:@{token}">{plain(text)}</b>')


def mono(text: object) -> Marked:
    """A path or a file's name in the letters of a path."""

    families = ", ".join(f"'{family}'" for family in MONO_FAMILIES)
    # A line may end after the colon of a drive otherwise.
    path = str(text).replace(":\\", f":{_NO_BREAK}\\")
    return Marked(f'<span style="{_SMALLER};font-family:{families};">{plain(path)}</span>')


def fill(message: Message, **fields: object) -> Marked:
    """The sentence of ``message``; a field that is markup already (bold, a path) stays so."""

    words = {key: value for key, value in fields.items() if isinstance(value, str)}
    held = {key: f"\x02{key}\x03" for key in words}
    result = escape(message(**{**fields, **held}))
    for key, value in words.items():
        result = result.replace(held[key], plain(value))
    return Marked(result)


def joined(*sentences: str, by: str = " ") -> Marked:
    return Marked(by.join(plain(sentence) for sentence in sentences if sentence))


def struck(old: str, new: str) -> Marked:
    """What was, crossed out in a softer colour, and what is now."""

    was = f'<span style="color:@text2"><s>{plain(old)}</s>&nbsp; → &nbsp;</span>'
    return Marked(f"{was}<b>{plain(new)}</b>")


def spoken(text: str) -> str:
    """What a screen reader says for a text or its markup."""

    if not isinstance(text, Marked):
        return without_break_marks(text)
    document = QTextDocument()
    document.setHtml(text)
    return without_break_marks(document.toPlainText().replace(_NO_BREAK, ""))


class Words(QLabel):
    """A text in one of the styles of the pages. It wraps, and it is never wider than its place."""

    def __init__(self, text: str = "", style: str = "body", *, wrap: bool = True) -> None:
        super().__init__()
        self.setProperty("inboxText", style)
        self.setWordWrap(wrap)
        self.setIndent(0)
        self.said = ""
        self._given = ""
        self._shown = ""
        self._measured: tuple[str, str] | None = None
        self._width = 0
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(wrap)
        self.setSizePolicy(policy)
        self.say(text)

    def say(self, text: str) -> None:
        self.said = spoken(text)
        style = self.property("inboxText")
        if style == "large" or (style in {"body", "soft"} and len(self.said) > _SENTENCES):
            high = 122 if style == "large" else 115
            text = Marked(f'<p style="margin:0;line-height:{high}%">{plain(text)}</p>')
        rich = isinstance(text, Marked)
        self.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
        self._given = text if rich or not self.wordWrap() else breakable(text)
        self._write()
        self.setAccessibleName(self.said)

    def _write(self) -> None:
        """The text in the colours of its theme; a path in it is a little smaller."""

        shown = self._given
        if _SMALLER in shown:
            size = f"font-size:{self.font().pointSizeF() * 0.9:.2f}pt"
            shown = shown.replace(_SMALLER, size)
        if _COLOUR.search(shown):
            tokens = tokens_of(self)
            shown = _COLOUR.sub(lambda found: f"color:{tokens[found[1]]}", shown)
        if shown != self._shown:
            self._shown = shown
            self.setText(shown)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.PaletteChange}:
            self._write()

    def sizeHint(self) -> QSize:
        """All words on one line: a row asks for this width first and wraps the words after."""

        if not self.wordWrap():
            return super().sizeHint()
        self.ensurePolished()
        key = (self._shown, self.font().key())
        if key != self._measured:
            if self.textFormat() == Qt.TextFormat.RichText:
                document = QTextDocument()
                document.setDocumentMargin(0)
                document.setDefaultFont(self.font())
                document.setHtml(self._shown)
                width = round(document.idealWidth() + 0.5)
            else:
                metrics = self.fontMetrics()
                rows = self.said.splitlines() or [""]
                width = max(metrics.horizontalAdvance(row) for row in rows)
            self._measured, self._width = key, width + 2
        margins = self.contentsMargins()
        width = self._width + margins.left() + margins.right()
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        """As narrow as its longest word, and one line high: Qt would keep the height of that
        narrow column free in every row."""

        size = super().minimumSizeHint()
        return QSize(size.width(), self.fontMetrics().height()) if self.wordWrap() else size

    def set_style(self, style: str) -> None:
        if self.property("inboxText") != style:
            self.setProperty("inboxText", style)
            restyle(self)


class Aside(QLabel):
    """A few words beside a title, only where the row has the room for all of them."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self._words, self._whole = text, False
        self.setProperty("inboxText", "soft")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def _fit(self) -> None:
        room = self.contentsRect().width()
        whole = self.fontMetrics().horizontalAdvance(self._words) <= room
        if whole is not self._whole:
            self._whole = whole
            self.setText(self._words if whole else "")

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._fit()


class Badge(QLabel):
    """A short state in a rounded frame. ``mark``: an icon before the word."""

    def __init__(self, text: str = "", tone: Tone = "", mark: str = "") -> None:
        super().__init__()
        self.mark = mark
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setProperty("inboxText", "badge")
        self.setProperty("inboxBadge", tone)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.show_state(text, tone, mark)

    def show_state(self, text: str, tone: Tone, mark: str = "") -> None:
        self.mark = mark
        self.setText(text)
        self.setAccessibleName(text)
        if self.property("inboxBadge") != tone:
            self.setProperty("inboxBadge", tone)
            restyle(self)
        self.setIndent(self._side() + 5 if mark else 0)
        self.updateGeometry()

    def _side(self) -> int:
        return max(9, round(self.fontMetrics().height() * 0.72))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange} and self.mark:
            self.setIndent(self._side() + 5)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self.mark:
            with widget_painter(self) as painter:
                side, room = self._side(), self.contentsRect()
                ink = self.palette().color(QPalette.ColorRole.WindowText).name()
                painter.drawPixmap(
                    room.left(),
                    room.center().y() - side // 2 + 1,
                    picture(self.mark, side, ink, self.devicePixelRatioF()),
                )


class Card(QFrame):
    """A framed part of a page. ``kind`` names its frame (``ui/inbox_styles.py``)."""

    def __init__(
        self,
        kind: str = "",
        margins: tuple[int, int, int, int] = (16, 14, 16, 14),
        spacing: int = 10,
    ) -> None:
        super().__init__()
        self.setProperty("inboxCard", kind)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(*margins)
        self.column.setSpacing(spacing)

    def set_kind(self, kind: str) -> None:
        if self.property("inboxCard") != kind:
            self.setProperty("inboxCard", kind)
            restyle(self)


class Plain(QWidget):
    """A container without a colour of its own."""

    def __init__(self, layout: QLayout | None = None) -> None:
        super().__init__()
        self.setProperty("inboxPlain", True)
        if layout is not None:
            self.setLayout(layout)

    def inset(self, left: int, top: int, right: int, bottom: int) -> Self:
        if (layout := self.layout()) is not None:
            layout.setContentsMargins(left, top, right, bottom)
        return self


def column(*items: QWidget | QLayout | None, spacing: int = 8) -> QVBoxLayout:
    box = QVBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(spacing)
    for item in items:
        if isinstance(item, QWidget):
            box.addWidget(item)
        elif item is not None:
            box.addLayout(item)
    return box


def line(*items: QWidget | QLayout | int, spacing: int = 8) -> WrappingRowLayout:
    """A row that goes on in the next line when it is too narrow. A number is a stretch."""

    row = WrappingRowLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    row.setLineSpacing(6)
    for item in items:
        if isinstance(item, QWidget):
            row.addWidget(item)
        elif isinstance(item, int):
            row.addStretch(item)
        else:
            row.addLayout(item)
    return row


def rule() -> QFrame:
    result = QFrame()
    result.setProperty("inboxLine", True)
    result.setFixedHeight(1)
    return result


class Button(QPushButton):
    """A button of the pages. ``mark``: its icon; without one it shows none."""

    def __init__(
        self,
        text: str,
        run: Callable[[], object] | None = None,
        *,
        kind: str = "",
        mark: str = "",
        size: str = "body",
    ) -> None:
        super().__init__(text.replace("&", "&&"))
        self.mark = mark
        self.setProperty("inboxButton", size)
        self.setProperty("actionIcon", "none")
        if kind:
            self.setProperty("kind", kind)
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if run is not None:
            self.clicked.connect(lambda _checked=False: run())
        if mark:
            self.setIconSize(QSize(22, 18) if text else QSize(18, 18))

    def set_kind(self, kind: str) -> None:
        if self.property("kind") != kind:
            self.setProperty("kind", kind)
            restyle(self)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.mark:
            ink = self.palette().color(QPalette.ColorRole.ButtonText).name()
            if self.icon().isNull() or self.property("shownInk") != ink:
                self.setProperty("shownInk", ink)
                self.setIcon(self._shown(ink))
        super().paintEvent(event)

    def _shown(self, ink: str) -> QPixmap:
        """The icon, with a little more room before the words than the style leaves."""

        ratio = self.devicePixelRatioF()
        shown = QPixmap(self.iconSize() * ratio)
        shown.setDevicePixelRatio(ratio)
        shown.fill(Qt.GlobalColor.transparent)
        with QPainter(shown) as painter:
            painter.drawPixmap(0, 0, picture(self.mark, 18, ink, ratio))
        return shown


class InfoButton(QPushButton):
    """The "i" beside a name: it opens what the row means."""

    def __init__(self, topic: str, run: Callable[[], object]) -> None:
        super().__init__()
        self.setProperty("inboxLink", "hint")
        self.setProperty("actionIcon", "none")
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(m.INBOX_ABOUT(topic=topic))
        self.setToolTip(self.accessibleName())
        self.clicked.connect(lambda _checked=False: run())

    def sizeHint(self) -> QSize:
        return QSize(24, 24)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with widget_painter(self) as painter:
            ink = tokens_of(self.window())["text2"]
            painter.drawPixmap(4, 4, picture("info", 16, ink, self.devicePixelRatioF()))


def _wrapped(metrics: QFontMetrics, text: str, width: int) -> int:
    room = QRect(0, 0, max(1, width), 1 << 20)
    return metrics.boundingRect(room, int(Qt.TextFlag.TextWordWrap), text).height()


def _widest_word(metrics: QFontMetrics, text: str) -> int:
    pieces = text.replace(BREAK_MARK, " ").split()
    return max((metrics.horizontalAdvance(piece) for piece in pieces), default=0)


class Link(QPushButton):
    """Words that open something. ``before`` stands in front of them ("Waiting: Inbox")."""

    def __init__(
        self,
        text: str,
        run: Callable[[], object] | None = None,
        *,
        before: str = "",
        style: str = "hint",
        align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft,
    ) -> None:
        super().__init__()
        self.setProperty("actionIcon", "none")
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._align = align
        self._before = before
        self.setProperty("inboxLink", "soft" if before else style)
        self.show_text(text)
        if run is not None:
            self.clicked.connect(lambda _checked=False: run())

    def show_text(self, text: str) -> None:
        self._words = text
        # The words are drawn below: Qt's own would not wrap.
        self.setAccessibleName(self._before + text)
        self.updateGeometry()
        self.update()

    def words(self) -> str:
        return self._words

    def _document(self, width: int, ink: str = "", soft: str = "") -> QTextDocument:
        document = QTextDocument()
        document.setDocumentMargin(0)
        document.setDefaultFont(self.font())
        option = document.defaultTextOption()
        option.setAlignment(self._align)
        document.setDefaultTextOption(option)
        shown = plain(self._words)
        if self._before:
            shown = Marked(f'<span style="color:{soft}">{plain(self._before)}</span><u>{shown}</u>')
        document.setHtml(f'<span style="color:{ink}">{shown}</span>')
        document.setTextWidth(width)
        return document

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        width = metrics.horizontalAdvance(self._before + self._words) + 8
        return QSize(width, max(24, metrics.height() + 6))

    def minimumSizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        words = plain(self._before) + " " + plain(self._words)
        return QSize(max(24, _widest_word(metrics, words) + 8), max(24, metrics.height() + 6))

    def heightForWidth(self, width: int) -> int:
        return max(24, round(self._document(max(1, width - 6)).size().height()) + 6)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            option = QStyleOptionButton()
            self.initStyleOption(option)
            option.text = ""
            self.style().drawControl(
                QStyle.ControlElement.CE_PushButtonBevel, option, painter, self
            )
            ink = self.palette().color(QPalette.ColorRole.ButtonText).name()
            document = self._document(self.width() - 6, ink, tokens_of(self.window())["text2"])
            painter.translate(3, (self.height() - document.size().height()) / 2)
            document.drawContents(painter)


class _Field:
    """What a menu button and a list to choose from share: the chosen words on up to a few lines
    and an arrow. ``small``: the letters of a hint."""

    PADDING: Final = 10
    ARROW: Final = 14

    def _field_words(self) -> str:
        raise NotImplementedError

    def _room(self, width: int) -> int:
        return width - 2 * self.PADDING - self.ARROW

    def _least(self, widget: QWidget) -> int:
        return 28 if widget.property("inboxField") == "small" else 32

    def _hint(self, widget: QWidget) -> QSize:
        metrics = widget.fontMetrics()
        width = metrics.horizontalAdvance(self._field_words()) + 2 * self.PADDING + self.ARROW + 4
        return QSize(width, max(self._least(widget), metrics.height() + 11))

    def _minimum(self, widget: QWidget) -> QSize:
        metrics = widget.fontMetrics()
        words = _widest_word(metrics, breakable(self._field_words()))
        return QSize(
            words + 2 * self.PADDING + self.ARROW + 4,
            max(self._least(widget), metrics.height() + 11),
        )

    def _height(self, widget: QWidget, width: int) -> int:
        words = breakable(self._field_words())
        needed = _wrapped(widget.fontMetrics(), words, self._room(width))
        return max(self._least(widget), needed + 11)

    def _paint_words(self, widget: QWidget, painter: QPainter, ink: QColor) -> None:
        room = QRect(self.PADDING, 0, self._room(widget.width()), widget.height())
        painter.setPen(ink)
        painter.setFont(widget.font())
        flags = (
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        )
        painter.drawText(room, int(flags), breakable(self._field_words()))
        painter.drawPixmap(
            widget.width() - self.PADDING - self.ARROW + 2,
            (widget.height() - self.ARROW) // 2,
            picture("down", self.ARROW, ink.name(), widget.devicePixelRatioF()),
        )


class MenuField(_Field, QPushButton):
    """A button that shows a choice and opens the menu to change it."""

    def __init__(self, size: str = "small") -> None:
        super().__init__()
        self._shown = ""
        self.setProperty("inboxField", size)
        self.setProperty("menuButton", True)
        self.setProperty("actionIcon", "none")
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def show_choice(self, text: str) -> None:
        self._shown = text
        self.updateGeometry()
        self.update()

    def text(self) -> str:
        return self._shown

    def _field_words(self) -> str:
        return self._shown

    def sizeHint(self) -> QSize:
        return self._hint(self)

    def minimumSizeHint(self) -> QSize:
        return self._minimum(self)

    def heightForWidth(self, width: int) -> int:
        return self._height(self, width)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            option = QStyleOptionButton()
            self.initStyleOption(option)
            self.style().drawControl(
                QStyle.ControlElement.CE_PushButtonBevel, option, painter, self
            )
            self._paint_words(self, painter, self.palette().color(QPalette.ColorRole.ButtonText))


class Pick(_Field, QComboBox):
    """A list to choose from whose chosen words wrap. An editable one keeps Qt's own field."""

    def __init__(self) -> None:
        super().__init__()
        self.setProperty("inboxField", "body")
        self.setMinimumContentsLength(6)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.currentTextChanged.connect(lambda _text: self.updateGeometry())

    def _field_words(self) -> str:
        return self.currentText()

    def sizeHint(self) -> QSize:
        return self._hint(self)

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self._minimum(self).width(), 190), self._minimum(self).height())

    def heightForWidth(self, width: int) -> int:
        return self._least(self) if self.isEditable() else self._height(self, width)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.isEditable():
            super().paintEvent(event)
            return
        with widget_painter(self) as painter:
            option = QStyleOptionComboBox()
            self.initStyleOption(option)
            option.currentText = ""
            option.subControls = QStyle.SubControl.SC_ComboBoxFrame
            self.style().drawComplexControl(
                QStyle.ComplexControl.CC_ComboBox, option, painter, self
            )
            self._paint_words(self, painter, self.palette().color(QPalette.ColorRole.Text))


class _MenuRow(QWidget):
    """One choice of a menu: its name, and in a second line what it means. The menu keeps the
    mouse, the keys and what a screen reader says; this only draws."""

    def __init__(self, action: QAction, name: str, note: str, link: bool, dot: bool) -> None:
        super().__init__()
        self._action, self._name, self._link, self._dot = action, name, link, dot
        self._notes = note.splitlines()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setProperty("inboxPlain", True)

    def _fonts(self) -> tuple[QFont, QFont]:
        name, note = QFont(self.font()), QFont(self.font())
        name.setBold(self._link or (self._action.isChecked() and not self._dot))
        small = 0.9 * (name.pointSizeF() if name.pointSizeF() > 0 else 10)
        note.setPointSizeF(small)
        if self._link:
            name.setPointSizeF(small)
        return name, note

    def sizeHint(self) -> QSize:
        name, note = (QFontMetrics(font) for font in self._fonts())
        width = name.horizontalAdvance(self._name) + (24 if self._dot else 0)
        height = name.height() + 12
        for words in self._notes:
            width = max(width, note.horizontalAdvance(words))
            height += note.height() + 1
        return QSize(width + 24, max(28, height))

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = tokens_of(self)
            menu = self.parentWidget()
            active = isinstance(menu, QMenu) and menu.activeAction() is self._action
            on = self._action.isEnabled()
            chosen = self._action.isChecked() and not self._dot
            painter.setPen(Qt.PenStyle.NoPen)
            if active or chosen:
                painter.setBrush(QColor(tokens["accent_bg" if chosen else "raised2"]))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(2, 1, -2, -1), 6, 6)
            if active:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QColor(tokens["focus"]))
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(2.5, 1.5, -2.5, -1.5), 6, 6)
            name, note = self._fonts()
            left = 12
            if self._dot:
                box = QRectF(12, (self.height() - 15) / 2, 15, 15)
                painter.setPen(QColor(tokens["accent" if self._action.isChecked() else "text2"]))
                painter.setBrush(
                    QColor(tokens["accent" if self._action.isChecked() else "surface"])
                )
                painter.drawRoundedRect(box, 3, 3)
                if self._action.isChecked():
                    ratio = self.devicePixelRatioF()
                    tick = picture("check", 13, tokens["accent_ink"], ratio)
                    painter.drawPixmap(box.topLeft() + QPoint(1, 1), tick)
                left += 24
            ink = "muted" if not on else "accent" if self._link else "text"
            painter.setPen(QColor(tokens[ink]))
            painter.setFont(name)
            metrics = QFontMetrics(name)
            top = 6 if self._notes else (self.height() - metrics.height()) // 2
            painter.drawText(left, top + metrics.ascent(), self._name)
            painter.setPen(QColor(tokens["muted" if not on else "text2"]))
            painter.setFont(note)
            top += metrics.height() + 1
            for words in self._notes:
                painter.drawText(left, top + QFontMetrics(note).ascent(), words)
                top += QFontMetrics(note).height() + 1


def add_choice(
    menu: QMenu, name: str, note: str = "", *, link: bool = False, box: bool = False
) -> QAction:
    """A choice of the menu with its explanation in the row, where the drawing has it.
    ``link``: it opens a page. ``box``: it is switched on and off."""

    action = QWidgetAction(menu)
    action.setText(name.replace("&", "&&"))
    action.setProperty("actionIcon", "none")
    if note:
        action.setStatusTip(note)
    action.setDefaultWidget(_MenuRow(action, name, note, link, box))
    menu.addAction(action)
    return action


class Tick(Plain):
    """A sentence with a mark before it."""

    def __init__(
        self,
        text: str,
        mark: str = "check",
        tone: str = "ok",
        *,
        style: str = "body",
        link: QWidget | None = None,
    ) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        super().__init__(row)
        self.mark = Mark(mark, 18, tone)
        row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        self.words = Words(text, style)
        inner = line(self.words, spacing=4)
        inner.setLineSpacing(0)
        if link is not None:
            inner.addWidget(link)
        row.addLayout(inner, 1)

    def show_state(self, text: str, mark: str, tone: str) -> None:
        self.words.say(text)
        self.mark.show_mark(mark, tone)


class Note(Card):
    """A framed remark: ``kind`` is the frame, ``mark`` an icon before the words."""

    def __init__(
        self, text: str = "", kind: str = "box", *, mark: str = "", tone: str = "text2"
    ) -> None:
        super().__init__(kind, (14, 10, 14, 10), 6)
        self.row = QHBoxLayout()
        self.row.setSpacing(10)
        self.column.addLayout(self.row)
        if mark:
            self.mark = Mark(mark, 18, tone)
            self.row.addWidget(self.mark, 0, Qt.AlignmentFlag.AlignTop)
        self.words = Words(text)
        self.inner = column(self.words, spacing=4)
        self.row.addLayout(self.inner, 1)

    def say(self, text: str) -> None:
        self.words.say(text)
        self.setVisible(bool(text))


class Amber(Card):
    """What a click will write, or what is new about it: the first words in the colour of
    everything that changes files."""

    def __init__(self, first: str = "", rest: str = "") -> None:
        super().__init__("amber", (14, 9, 14, 9), 0)
        self.words = Words()
        self.column.addWidget(self.words)
        self.say(first, rest)

    def say(self, first: str, rest: str = "") -> None:
        self.words.say(joined(coloured(first, "write_text"), rest))


class Choice(NamedTuple):
    """An answer of ``RadioCards``. ``tag``: an accent word beside the title. ``right`` and the
    line under it: at the right end (a length, a number of songs). ``off``: why it cannot be
    chosen."""

    value: str
    title: str
    note: str = ""
    tag: str = ""
    right: str = ""
    right_note: str = ""
    right_ok: bool = False
    off: str = ""


class RadioCard(Card):
    """One answer: the whole card can be clicked, and the button in it has the keys."""

    def __init__(self, choice: Choice, kind: str) -> None:
        listed = kind == "listed"
        edge = 7 if listed else 10
        super().__init__(kind, (12, edge, 12, edge), 0)
        self.choice = choice
        self._kind = kind
        row = QHBoxLayout()
        row.setSpacing(6)
        self.column.addLayout(row)
        self.button = QRadioButton()
        self.button.setAccessibleName(" ".join(filter(None, (choice.title, choice.tag))))
        self.button.setAccessibleDescription(
            " ".join(filter(None, (choice.note, choice.right, choice.right_note, choice.off)))
        )
        self.button.setFixedWidth(24)
        middle = Qt.AlignmentFlag.AlignVCenter if listed else Qt.AlignmentFlag.AlignTop
        row.addWidget(self.button, 0, middle)
        self.title = Words(choice.title, "body" if listed else "strong")
        self.note = Words(choice.note, "hint" if choice.right_note else "soft")
        if not choice.note:  # shown before it stands in its row, it would open as a window
            self.note.hide()
        head = line(self.title, spacing=12)
        if choice.tag:
            head.addWidget(Words(choice.tag, "accent"))
        if choice.right_note:
            # Two lines with an end each: a length and how it differs.
            head.addStretch(1)
            head.addWidget(Words(choice.right, "strong", wrap=False))
            apart = Words(choice.right_note, "okHint" if choice.right_ok else "hint", wrap=False)
            text = column(head, line(self.note, 1, apart), spacing=2)
        else:
            text = column(head, self.note, spacing=2)
        # The button is taller than the first line, which stands in its middle.
        if listed:
            text.insertStretch(0, 1)
        else:
            text.setContentsMargins(0, 3, 0, 0)
        text.addStretch(1)
        row.addLayout(text, 1)
        if not choice.right_note and (choice.off or choice.right):
            end = Words(choice.off or choice.right, "soft", wrap=bool(choice.off))
            row.addWidget(end, 0, Qt.AlignmentFlag.AlignVCenter)
        if not listed:
            self.column.addStretch(1)
        if choice.off:
            self.button.setEnabled(False)
            self.title.set_style("soft" if listed else "dim")
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.toggled.connect(self._mark)

    def _mark(self, chosen: bool) -> None:
        picked = "picked" if self._kind == "answer" else self._kind + "Picked"
        self.set_kind(picked if chosen else self._kind)
        if self._kind == "listed":
            self.title.set_style("strong" if chosen else "body")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self.button.isEnabled()
            and self.rect().contains(event.position().toPoint())
        ):
            self.button.setFocus(Qt.FocusReason.MouseFocusReason)
            self.button.click()
        super().mouseReleaseEvent(event)


class RadioCards(Plain):
    """Answers as cards side by side (``across``: how narrow one may get) or one under the
    other. ``changed`` only tells what the person chose."""

    changed = Signal(str)

    def __init__(
        self, name: str, choices: Iterable[Choice] = (), *, across: int = 0, kind: str = "answer"
    ) -> None:
        super().__init__()
        self.setAccessibleName(name)
        self._kind = kind
        self.cards: dict[str, RadioCard] = {}
        self.group = QButtonGroup(self)
        self.group.buttonToggled.connect(lambda _button, _on: self._one_stop())
        self._row: QLayout = (
            EqualColumnsLayout(self, minimum=across) if across else QVBoxLayout(self)
        )
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(8)
        self.set_choices(choices)

    def set_choices(self, choices: Iterable[Choice]) -> None:
        for card in self.cards.values():
            self.group.removeButton(card.button)
        clear(self._row)
        self.cards = {}
        for choice in choices:
            card = RadioCard(choice, self._kind)
            card.button.clicked.connect(partial(self._clicked, choice.value))
            self.group.addButton(card.button)
            self._row.addWidget(card)
            self.cards[choice.value] = card
        if self.cards:
            card.setProperty("last", True)
        self._one_stop()

    def _clicked(self, value: str, _on: bool = True) -> None:
        self.changed.emit(value)

    def _one_stop(self) -> None:
        one_tab_stop(card.button for card in self.cards.values())

    def value(self) -> str:
        return next((key for key, card in self.cards.items() if card.button.isChecked()), "")

    def set_value(self, value: str) -> None:
        """Choose ``value``; a value that is no answer here leaves none chosen."""

        if (card := self.cards.get(value)) is not None:
            card.button.setChecked(True)
        elif (chosen := self.group.checkedButton()) is not None:
            self.group.setExclusive(False)
            chosen.setChecked(False)
            self.group.setExclusive(True)

    def set_spacing(self, spacing: int) -> None:
        self._row.setSpacing(spacing)


class Node(QWidget):
    """A step's circle. ``state``: "on", "off", "done" or "next"."""

    def __init__(self, mark: str, side: int = 44) -> None:
        super().__init__()
        self.mark, self.side, self.state = mark, side, "on"
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def sizeHint(self) -> QSize:
        return QSize(self.side, self.side)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def show_state(self, state: str) -> None:
        self.state = state
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = tokens_of(self)
            edge, fill, ink = {
                "on": ("accent", "accent_bg", "accent"),
                "done": ("ok", "ok_bg", "ok"),
                "next": ("line_strong", "surface", "muted"),
                "off": ("line_strong", "surface", "muted"),
            }[self.state]
            pen = QPen(QColor(tokens[edge]), 2)
            if self.state == "off":
                pen.setDashPattern([2.5, 2.0])
            painter.setPen(pen)
            painter.setBrush(QColor(tokens[fill]))
            painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
            size = round(self.side * 0.48)
            place = (self.side - size) // 2
            painter.drawPixmap(
                place, place, picture(self.mark, size, tokens[ink], self.devicePixelRatioF())
            )


class Path(Plain):
    """Steps in rows. The line that joins their circles is drawn behind them."""

    def __init__(self, layout: QLayout) -> None:
        super().__init__(layout)
        self.nodes: list[Node] = []

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            tokens = tokens_of(self)
            for first, second in pairwise(self.nodes):
                start = first.mapTo(self, QPoint(first.width(), first.height() // 2))
                end = second.mapTo(self, QPoint(0, second.height() // 2))
                if start.y() != end.y() or end.x() <= start.x():
                    continue
                states = {first.state, second.state}
                rest = bool(states & {"off", "next"})
                pen = QPen(QColor(tokens["line_strong" if rest else "accent"]), 2)
                if states == {"done"}:
                    pen.setColor(QColor(tokens["ok"]))
                if "off" in states:
                    pen.setDashPattern([2.5, 2.5])
                painter.setPen(pen)
                painter.drawLine(start, end)


def led(text: str) -> Marked:
    """The text with its first sentence in bold."""

    first, stop, rest = text.partition(". ")
    return joined(bold(first + "."), rest) if stop else bold(text)


class Columns:
    """The shares of the columns that several rows have in common, as in a table."""

    def __init__(self, *shares: float) -> None:
        self.shares = shares
        self.rows: list[Parts] = []

    def least(self, index: int) -> int:
        return max((row.least(index) for row in self.rows), default=0)


class Parts(QLayout):
    """Parts side by side; one under the other where they don't fit.

    A share below 20 is a part of the width that is left, a larger one is a width in pixels, and
    0 is the width that the part asks for. In a table each row is one ``Parts`` with the table's
    ``Columns``."""

    def __init__(
        self,
        columns: Columns,
        *items: QWidget | QLayout,
        spacing: int = 14,
        top: bool = False,
        least: int = 0,
    ) -> None:
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self._columns = columns
        columns.rows.append(self)
        self._items: list[QLayoutItem] = []
        self._gap = spacing
        self._top = top
        self._break = least
        self._heights: dict[int, int] = {}
        for item in items:
            if isinstance(item, QWidget):
                self.addWidget(item)
            else:
                self.addChildLayout(item)
                self.addItem(item)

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

    def invalidate(self) -> None:
        self._heights = {}
        super().invalidate()

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        height = self._heights.get(width)
        if height is None:
            height = self._heights[width] = self._place(QRect(0, 0, width, 0), apply=False)
        return height

    def least(self, index: int) -> int:
        if index >= len(self._items):
            return 0
        item = self._items[index]
        size = item.minimumSize() if self._columns.shares[index] else item.sizeHint()
        return size.width()

    def _factor(self) -> float:
        host = self.parentWidget()
        return max(1.0, QFontMetrics(host.font()).height() / _LINE) if host is not None else 1.0

    def _widths(self, width: int) -> list[int]:
        """The columns' widths, or nothing where the parts stand one under the other."""

        shares, factor = self._columns.shares, self._factor()
        gaps = self._gap * (len(shares) - 1)
        least = [
            max(self._columns.least(index), round(share * factor) if share >= 20 else 0)
            for index, share in enumerate(shares)
        ]
        if width < max(sum(least) + gaps, self._break * factor):
            return []
        flexible = {i: share for i, share in enumerate(shares) if 0 < share < 20}
        rest = width - gaps - sum(wide for i, wide in enumerate(least) if i not in flexible)
        widths = list(least)
        while flexible:
            total = sum(flexible.values()) or 1
            tight = [i for i, share in flexible.items() if rest * share / total < least[i]]
            if not tight:
                for i, share in flexible.items():
                    widths[i] = int(rest * share / total)
                break
            for i in tight:
                rest -= least[i]
                del flexible[i]
        return widths

    def sizeHint(self) -> QSize:
        width = sum(item.sizeHint().width() for item in self._items)
        width += self._gap * max(0, len(self._items) - 1)
        margins = self.contentsMargins()
        width += margins.left() + margins.right()
        return QSize(width, self.heightForWidth(width))

    def minimumSize(self) -> QSize:
        margins = self.contentsMargins()
        width = max((item.minimumSize().width() for item in self._items), default=0)
        height = max((item.minimumSize().height() for item in self._items), default=0)
        return QSize(
            width + margins.left() + margins.right(), height + margins.top() + margins.bottom()
        )

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def _place(self, rect: QRect, *, apply: bool) -> int:
        margins = self.contentsMargins()
        room = rect.marginsRemoved(margins)
        edges = margins.top() + margins.bottom()
        widths = self._widths(room.width())
        if not widths:
            top = room.top()
            for item in self._items:
                if item.isEmpty():
                    continue
                height = _tall(item, room.width())
                if apply:
                    item.setGeometry(QRect(room.left(), top, room.width(), height))
                top += height + 6
            return max(0, top - 6 - room.top()) + edges
        heights = [
            0 if item.isEmpty() else _tall(item, width)
            for item, width in zip(self._items, widths, strict=False)
        ]
        tallest = max(heights, default=0)
        if apply:
            left = room.left()
            tall = max(tallest, room.height())
            for item, width, height in zip(self._items, widths, heights, strict=False):
                if self._top:
                    item.setGeometry(QRect(left, room.top(), width, tall))
                else:
                    item.setGeometry(QRect(left, room.top() + (tall - height) // 2, width, height))
                left += width + self._gap
        return tallest + edges


def table_head(card: Card, columns: Columns, names: Iterable[str]) -> None:
    """The names over a table's columns."""

    head = Card("head", (0, 0, 0, 0), 0)
    labels = [Words(name, "label") for name in names]
    parts = Parts(columns, *labels, spacing=12)
    parts.setContentsMargins(16, 6, 16, 6)
    head.column.addLayout(parts)
    card.column.addWidget(head)


def table_row(
    card: Card,
    columns: Columns,
    *cells: QWidget | QLayout,
    margins: tuple[int, int, int, int] = (16, 4, 16, 4),
) -> Card:
    row = Card("row", (0, 0, 0, 0), 0)
    parts = Parts(columns, *(Plain(c) if isinstance(c, QLayout) else c for c in cells), spacing=12)
    parts.setContentsMargins(*margins)
    row.column.addLayout(parts)
    row.setMinimumHeight(34)
    card.column.addWidget(row)
    return row


def _tall(item: QLayoutItem, width: int) -> int:
    if item.hasHeightForWidth():
        return item.heightForWidth(width)
    return item.sizeHint().height()


class Scroll(QScrollArea):
    """A page that scrolls only up and down, so nothing hides at its right edge."""

    def __init__(self, body: QWidget) -> None:
        super().__init__()
        self.setProperty("inboxPlain", True)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.viewport().setAutoFillBackground(False)
        self.setWidget(body)

    def minimumSizeHint(self) -> QSize:
        body = self.widget()
        width = body.minimumSizeHint().width() if body is not None else 0
        return QSize(width + self.verticalScrollBar().sizeHint().width(), 120)


class Bar(QFrame):
    """The bar at the foot of a page or a dialog: a sentence left, the answers right."""

    def __init__(self, kind: str = "foot") -> None:
        super().__init__()
        self.setProperty("inboxBar", kind)
        self.words = Words("", "strong")
        self.more = Words("", "hint")
        self.more.hide()
        said = line(self.words, self.more, spacing=10)
        said.let_shrink(self.more)
        self.answers = line(1, spacing=10)
        row = Parts(Columns(1, 0), Plain(said), Plain(self.answers), spacing=16, least=440)
        row.setContentsMargins(24, 10, 24, 10)
        self.setLayout(row)

    def say(self, first: str, more: str = "") -> None:
        self.words.say(first)
        self.more.say(more)
        self.more.setVisible(bool(more))

    def add(self, *buttons: QWidget) -> None:
        for button in buttons:
            self.answers.addWidget(button)


class Heading(Plain):
    """A page's way back, its title, one line about it, and what can be done with all of it."""

    back = Signal()

    def __init__(self, title: str, note: str = "", back: str = "") -> None:
        layout = column(spacing=2)
        super().__init__(layout)
        self.back_button = Button(back, kind="quiet", mark="back", size="body")
        self.back_button.clicked.connect(self.back)
        if not back:
            self.back_button.hide()
        layout.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.title = Words(title, "title")
        self.note = Words(note, "soft")
        self.row = line(self.title, self.note, 1, spacing=12)
        self.row.let_shrink(self.note)
        layout.addLayout(self.row)

    def add(self, *buttons: QWidget) -> None:
        for button in buttons:
            self.row.addWidget(button)


class Said(Plain):
    """The middle of a dialog, which can say all its words."""

    def text(self) -> str:
        words = (label for label in self.findChildren(Words) if not label.isHidden())
        return "\n".join(label.said for label in words if label.said)


class Sheet(QDialog):
    """A dialog as the pages draw it: a title and a line, the text, and the answers at the foot.
    It is as tall as its text; only a text taller than the screen scrolls."""

    WIDTH = 620

    def __init__(self, parent: QWidget | None, title: str, note: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle(spoken(title))
        self.setAccessibleName(self.windowTitle())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        head = Plain()
        self.head = column(spacing=4)
        self.head.setContentsMargins(24, 18, 24, 8)
        head.setLayout(self.head)
        self.title = Words(title, "dialog")
        self.about = Words(note, "soft")
        if not note:
            self.about.hide()
        self.head.addWidget(self.title)
        self.head.addWidget(self.about)
        self.body = Said()
        self.main = column(spacing=12)
        self.main.setContentsMargins(24, 6, 24, 16)
        self.body.setLayout(self.main)
        # On a small screen the title scrolls too; the answers always stay in sight.
        self.view = Scroll(Plain(column(head, self.body, spacing=0)))
        outer.addWidget(self.view, 1)
        self.foot = Bar("foot")
        self.foot.setContentsMargins(0, 2, 0, 2)
        self.foot.words.set_style("hint")
        outer.addWidget(self.foot)
        self._parts = (head, self.body, self.foot)

    def fit(self) -> None:
        """The height its words need at this width, within the screen."""

        metrics = self.title.fontMetrics()
        scale = max(1.0, QFontMetrics(self.about.font()).height() / _LINE)
        screen = self.screen().availableGeometry()
        host = self.parentWidget()
        room = host.window().size() if host is not None else screen.size()
        width = min(round(self.WIDTH * scale), max(420, room.width() - 40), screen.width() - 12)
        width = max(width, *(part.minimumSizeHint().width() for part in self._parts))
        parts = (part for part in self._parts if not part.isHidden())
        height = sum(_height(part, width) for part in parts) + metrics.leading() + 2
        # Leave space for the window frame. Use the whole host height if the text needs it.
        self.resize(width, min(height, screen.height() - 32, room.height()))

    def showEvent(self, event: QShowEvent) -> None:
        self.ensurePolished()
        self.setAccessibleDescription(self.body.text())
        self.fit()
        super().showEvent(event)


def _height(widget: QWidget, width: int) -> int:
    if (layout := widget.layout()) is not None:
        layout.activate()
    if widget.hasHeightForWidth():
        return widget.heightForWidth(width)
    return widget.sizeHint().height()


class SubPage(Plain):
    """A page that stands in the place of the Inbox until it is answered: the drawings have no
    second window. ``finished`` tells the answer, as a dialog's does."""

    finished = Signal(int)

    def __init__(self, title: str, note: str, back: str) -> None:
        self.outer = column(spacing=0)
        super().__init__(self.outer)
        self.setWindowTitle(title)
        self.setAccessibleName(title)
        body = Plain()
        self.main = column(spacing=14)
        self.main.setContentsMargins(24, 14, 24, 18)
        body.setLayout(self.main)
        self.heading = Heading(title, note, back)
        self.heading.back.connect(self.reject)
        self.main.addWidget(self.heading)
        self.view = Scroll(body)
        self.outer.addWidget(self.view, 1)
        self.result_ = -1

    def add_bar(self, bar: Bar) -> None:
        self.outer.addWidget(bar)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)

    def done(self, result: int) -> None:
        if self.result_ < 0:
            self.result_ = result
            # The page goes at once. What it still reads ends by itself: a running thread that
            # is deleted with its page would end the whole program.
            for runner in self.findChildren(TaskRunner):
                runner.leave_read()
            self.finished.emit(result)

    def accept(self) -> None:
        self.done(1)

    def reject(self) -> None:
        self.done(0)

    def result(self) -> int:
        return max(0, self.result_)

    def exec_in(self, parent: QWidget | None) -> int:
        """The page in a window of its own, where no Inbox page can show it."""

        window = QDialog(parent)
        window.setWindowTitle(self.windowTitle())
        box = QVBoxLayout(window)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self)
        window.resize(1080, 700)
        self.finished.connect(window.done)
        window.exec()
        self.reject()  # when the window was closed without an answer
        return self.result()


def scaled(widget: QWidget, pixels: int) -> int:
    """A measure of the drawings at the text size in use."""

    return round(pixels * max(1.0, QFontMetrics(widget.font()).height() / _LINE))


def level(labels: Iterable[QWidget], width: int) -> None:
    """Give texts that stand side by side the height of the tallest, so what is below them
    starts on one line."""

    texts = list(labels)
    held = [text.minimumHeight() for text in texts]
    for text in texts:
        text.setMinimumHeight(0)  # else a text would answer with what it was given before
    tallest = max((text.heightForWidth(width) for text in texts), default=0)
    if held == [tallest] * len(texts):
        for text in texts:
            text.setMinimumHeight(tallest)
        return
    for text in texts:
        if text.minimumHeight() != tallest:
            text.setMinimumHeight(tallest)


def clear(layout: QLayout) -> None:
    while (item := layout.takeAt(0)) is not None:
        if (widget := item.widget()) is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        elif (inner := item.layout()) is not None:
            clear(inner)
