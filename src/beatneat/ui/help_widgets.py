"""The parts of the Help card (0.8.59).

``ui/help_panel.py`` puts these together into one column: a topic's or a setting's tile, the
cards that link other topics, a setting's row with its value now, a choice with the current one
marked, a fold whose body is built when first opened, the edge that widens Help, and a search
result row. Every colour and size comes from the theme (``ui/guidance_theme.py``); a part names
itself by ``objectName`` and a property or two, nothing else.
"""

from __future__ import annotations

from collections.abc import Callable
from html import escape

from PySide6.QtCore import QPoint, QPointF, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPalette, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.documentation_rendering import navigation_icon
from beatneat.ui.setting_details.render import inline_html
from beatneat.ui.widget_paint import widget_painter


def rich(text: str) -> str:
    """Plain text with backtick names as code, as Qt rich text."""

    return inline_html(text)


def _transparent(widget: QWidget) -> QWidget:
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    return widget


def label(
    text: str,
    object_name: str,
    *,
    wrap: bool = True,
    rich_text: bool = False,
    selectable: bool = False,
) -> QLabel:
    """A Help label: plain text unless ``rich_text`` (backtick names become code)."""

    widget = QLabel(rich(text) if rich_text else text)
    widget.setObjectName(object_name)
    widget.setTextFormat(Qt.TextFormat.RichText if rich_text else Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if rich_text:
        widget.setAccessibleName(text.replace("`", ""))
    if selectable:
        widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


class ElidedLabel(QLabel):
    """One line of plain text, cut with an ellipsis where its width ends (the full text stays
    its accessible name and tooltip)."""

    def __init__(self, text: str = "", object_name: str = "") -> None:
        super().__init__(text)
        if object_name:
            self.setObjectName(object_name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)
        self.setAccessibleName(text)

    def minimumSizeHint(self) -> QSize:
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            rect = self.contentsRect()
            painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
            painter.setFont(self.font())
            text = self.fontMetrics().elidedText(
                self.text(), Qt.TextElideMode.ElideRight, rect.width()
            )
            painter.drawText(rect, int(self.alignment() | Qt.AlignmentFlag.AlignVCenter), text)


class Chevron(QWidget):
    """A small chevron pointing right (a link) or down (an open fold), painted in its text
    colour so it reads in every font and theme."""

    def __init__(self, direction: str = "right") -> None:
        super().__init__()
        self.setObjectName("helpChevron")
        self.setFixedSize(12, 12)
        self.direction = direction

    def set_direction(self, direction: str) -> None:
        if direction != self.direction:
            self.direction = direction
            self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pen = QPen(self.palette().color(QPalette.ColorRole.WindowText), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            if self.direction == "down":
                points = (QPointF(3, 4.5), QPointF(6, 7.5), QPointF(9, 4.5))
            else:
                points = (QPointF(4.5, 3), QPointF(7.5, 6), QPointF(4.5, 9))
            painter.drawPolyline(points)


def tile(icon_name: str, size: int) -> QLabel:
    """A topic's or a Settings group's packaged icon at ``size`` pixels."""

    widget = QLabel()
    widget.setObjectName("helpTile")
    widget.setFixedSize(size, size)
    try:
        icon = navigation_icon(icon_name)
    except RuntimeError:
        icon = navigation_icon("documentation")
    widget.setPixmap(icon.pixmap(QSize(size, size)))
    widget.setAccessibleName("")
    return widget


class LayoutButton(QPushButton):
    """A push button drawn by its own layout of labels: its size is the layout's, its height
    follows its width when its words wrap."""

    def __init__(self, object_name: str, accessible_name: str) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self.setProperty("documentationLink", True)
        self.setAccessibleName(accessible_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAutoDefault(False)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def sizeHint(self) -> QSize:
        layout = self.layout()
        return layout.sizeHint() if layout is not None else super().sizeHint()

    def minimumSizeHint(self) -> QSize:
        layout = self.layout()
        if layout is None:
            return super().minimumSizeHint()
        minimum = layout.minimumSize()
        return QSize(min(minimum.width(), 120), minimum.height())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        # Enter opens it too (outside a dialog a push button ignores Enter).
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers():
            event.accept()
            self.click()
            return
        super().keyPressEvent(event)


class HelpCard(LayoutButton):
    """A linked topic: its tile, its title and line, and a chevron."""

    def __init__(
        self,
        title: str,
        blurb: str,
        icon_name: str,
        *,
        object_name: str = "helpRelatedTopicLink",
        accent: bool = False,
    ) -> None:
        super().__init__(object_name, title)
        self.title = title
        self.setProperty("helpCard", True)
        self.setProperty("accent", accent)
        self.setAccessibleDescription(blurb)
        self.setToolTip(f"Read about {title} here.")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)
        layout.addWidget(_transparent(tile(icon_name, 24)), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        text.addWidget(_transparent(label(title, "helpCardTitle")))
        if blurb:
            text.addWidget(_transparent(label(blurb, "helpCardText")))
        layout.addLayout(text, 1)
        layout.addWidget(_transparent(Chevron()), 0, Qt.AlignmentFlag.AlignVCenter)


class _OpenInSettings(QWidget):
    """The small outward arrow of a direct link to Settings."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("relatedSettingsArrow")
        self.setFixedSize(16, 16)

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(self.palette().color(QPalette.ColorRole.WindowText), 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPolyline(
                (QPointF(6, 4), QPointF(3, 4), QPointF(3, 13), QPointF(12, 13), QPointF(12, 10))
            )
            painter.drawPolyline((QPointF(9, 3), QPointF(13, 3), QPointF(13, 7)))
            painter.drawLine(13, 3, 7, 9)


class HelpValueRow(LayoutButton):
    """A setting's name and its value now; it opens the setting's page."""

    def __init__(
        self, title: str, value: str, *, object_name: str = "helpSettingRow", direct: bool = False
    ) -> None:
        super().__init__(object_name, f"{title}: {value}" if value else title)
        self.title = title
        self.value = value
        self.setProperty("helpRow", True)
        self.setToolTip(f"Read about {title} here.")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 6, 4, 6)
        layout.setSpacing(8)
        layout.addWidget(_transparent(label(title, "helpRowName")), 1)
        if object_name == "helpSettingRow":
            self.setMinimumHeight(36)
            layout.setContentsMargins(12, 7, 10, 7)
            self._shown = ElidedLabel(value, "relatedSettingsValue")
            self._shown.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            self._shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._shown.setMaximumWidth(200)
            layout.addWidget(_transparent(self._shown))
            layout.addWidget(_transparent(_OpenInSettings() if direct else Chevron()))
            return
        if value:
            shown = label(value, "helpRowValue")
            shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            shown.setMaximumWidth(180)
            layout.addWidget(_transparent(shown), 0)
        layout.addWidget(_transparent(Chevron()), 0, Qt.AlignmentFlag.AlignVCenter)

    def update_value(self, value: str) -> None:
        """Update a related setting without disturbing its focus or the surrounding folds."""
        self.value = value
        self.setAccessibleName(f"{self.title}: {value}" if value else self.title)
        self._shown.setText(value)


class ChoiceCard(QFrame):
    """One choice of a setting and its effect; the value now is marked (a filled dot, the
    accent border and "Now" for screen readers), never by colour alone."""

    def __init__(self, name: str, tag: str, effect: str, *, current: bool) -> None:
        super().__init__()
        self.setObjectName("helpChoice")
        self.setProperty("current", current)
        self.name = name
        self.current = current
        self.setAccessibleName(f"{name}{', now' if current else ''}")
        self.setAccessibleDescription(effect.replace("`", ""))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(10)
        dot = QLabel()
        dot.setObjectName("helpChoiceDot")
        dot.setProperty("current", current)
        dot.setFixedSize(14, 14)
        layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(2)
        heading = f"<b>{escape(name, quote=False)}</b>"
        if current:
            heading += " &nbsp;<span>Now</span>"
        title = QLabel(heading)
        title.setObjectName("helpChoiceName")
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setWordWrap(True)
        text.addWidget(title)
        if tag:
            text.addWidget(label(tag, "helpChoiceTag"))
        text.addWidget(label(effect, "helpChoiceEffect", rich_text=True))
        layout.addLayout(text, 1)


class HelpFold(QWidget):
    """A folded part: its header (a chevron, a title and a one-line summary) opens its body,
    which is built the first time it opens."""

    toggled = Signal(bool)

    def __init__(
        self, title: str, summary: str, build: Callable[[], QWidget], object_name: str
    ) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self.setProperty("helpFold", True)
        self.title = title
        self._build = build
        self.body: QWidget | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.header = QPushButton()
        self.header.setObjectName("helpFoldHeader")
        self.header.setProperty("documentationLink", True)
        self.header.setCheckable(True)
        self.header.setAutoDefault(False)
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setAccessibleName(title)
        self.header.setAccessibleDescription(summary.replace("`", ""))
        self.header.setToolTip(f"Show or hide {title}.")
        row = QHBoxLayout(self.header)
        row.setContentsMargins(4, 6, 4, 6)
        row.setSpacing(8)
        self._chevron = Chevron()
        row.addWidget(_transparent(self._chevron))
        row.addWidget(_transparent(label(title, "helpFoldTitle", wrap=False)))
        row.addWidget(_transparent(ElidedLabel(summary.replace("`", ""), "helpFoldSummary")), 1)
        self.header.setMinimumHeight(28)
        self.header.toggled.connect(self.set_open)
        layout.addWidget(self.header)

    @property
    def is_open(self) -> bool:
        return self.body is not None and not self.body.isHidden()

    def set_open(self, opened: bool) -> None:
        if opened and self.body is None:
            self.body = self._build()
            layout = self.layout()
            if layout is not None:
                layout.addWidget(self.body)
        if self.body is not None:
            self.body.setVisible(opened)
        if self.header.isChecked() != opened:
            self.header.blockSignals(True)
            self.header.setChecked(opened)
            self.header.blockSignals(False)
        self._chevron.set_direction("down" if opened else "right")
        self.toggled.emit(opened)


class HelpEdge(QWidget):
    """Help's left edge: drag it, or press Left and Right on it, to widen or narrow Help;
    double-click or Home puts the default width back."""

    # A width while it moves, then the width to remember once it is let go.
    width_requested = Signal(int)
    width_committed = Signal(int)

    STEP = 16
    LARGE_STEP = 64

    def __init__(self, parent: QWidget, current: Callable[[], int], default: int) -> None:
        super().__init__(parent)
        self.setObjectName("helpEdge")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.SplitHCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Help width")
        self.setToolTip(
            "Drag to make Help wider or narrower. Left and Right move it when it has the focus; "
            "double-click or Home puts it back."
        )
        self.setFixedWidth(8)
        self._current = current
        self._default = default
        self._press: tuple[int, int] | None = None
        self._last = 0

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = (round(event.globalPosition().x()), self._current())
            self._last = self._press[1]
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._press is not None:
            start_x, start_width = self._press
            # Help sits on the right: moving its edge left makes it wider.
            self._last = start_width + start_x - round(event.globalPosition().x())
            self.width_requested.emit(self._last)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._press is not None and event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            self.width_committed.emit(self._current())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self._set(self._default)
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        step = (
            self.LARGE_STEP if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else self.STEP
        )
        key = event.key()
        if key == Qt.Key.Key_Left:
            self._set(self._current() + step)
        elif key == Qt.Key.Key_Right:
            self._set(self._current() - step)
        elif key == Qt.Key.Key_Home:
            self._set(self._default)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _set(self, width: int) -> None:
        self.width_requested.emit(width)
        self.width_committed.emit(self._current())

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        # A grip of three dots in the middle, in the muted text colour.
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self.palette().color(QPalette.ColorRole.WindowText))
            centre = QPoint(self.width() // 2, self.height() // 2)
            for offset in (-6, 0, 6):
                painter.drawEllipse(centre + QPoint(0, offset), 1, 1)


def highlighted(text: str, terms: tuple[str, ...], mark: str) -> str:
    """``text`` as rich text with each search word marked (case kept, no colour alone: the
    marked words are also bold)."""

    lowered = text.casefold()
    spans: list[tuple[int, int]] = []
    for term in terms:
        if not term:
            continue
        start = lowered.find(term)
        while start >= 0:
            spans.append((start, start + len(term)))
            start = lowered.find(term, start + len(term))
    spans.sort()
    merged: list[tuple[int, int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    parts: list[str] = []
    position = 0
    for start, end in merged:
        parts.append(escape(text[position:start], quote=False))
        parts.append(
            f'<b style="background-color:{mark};">{escape(text[start:end], quote=False)}</b>'
        )
        position = end
    parts.append(escape(text[position:], quote=False))
    return "".join(parts)


class ResultRow(LayoutButton):
    """One search result: a key's caps or a tile, its title and line with the matched words
    marked, and what it is (Page, Topic, Tool, Setting)."""

    def __init__(
        self,
        title: str,
        detail: str,
        kind_label: str,
        *,
        terms: tuple[str, ...],
        mark: str,
        icon_name: str = "",
        caps: QWidget | None = None,
    ) -> None:
        super().__init__("helpSearchResult", f"{kind_label}: {title}")
        self.title = title
        self.setProperty("current", False)
        self.setAccessibleDescription(detail)
        self.setToolTip(detail)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(10)
        if caps is not None:
            layout.addWidget(_transparent(caps), 0, Qt.AlignmentFlag.AlignTop)
        elif icon_name:
            layout.addWidget(_transparent(tile(icon_name, 20)), 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        for words, name in ((title, "helpResultTitle"), (detail, "helpResultText")):
            if not words:
                continue
            shown = QLabel(highlighted(words, terms, mark))
            shown.setObjectName(name)
            shown.setTextFormat(Qt.TextFormat.RichText)
            shown.setWordWrap(True)
            text.addWidget(_transparent(shown))
        layout.addLayout(text, 1)
        layout.addWidget(
            _transparent(label(kind_label, "helpResultKind", wrap=False)),
            0,
            Qt.AlignmentFlag.AlignTop,
        )

    def set_current(self, current: bool) -> None:
        if bool(self.property("current")) != current:
            self.setProperty("current", current)
            self.style().unpolish(self)
            self.style().polish(self)


__all__ = [
    "Chevron",
    "ChoiceCard",
    "ElidedLabel",
    "HelpCard",
    "HelpEdge",
    "HelpFold",
    "HelpValueRow",
    "LayoutButton",
    "ResultRow",
    "highlighted",
    "label",
    "rich",
    "tile",
]
