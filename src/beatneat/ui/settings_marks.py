"""The Settings workspace's marks and plain-language values.

0.8.60: ``SettingChip`` and ``ChipRow`` draw a row's badges as chips (amber is the write chip's
alone).

``ProfileMark`` is the "Changed from profile" chip and its Reset button on a line of their own
under a setting's name (``SettingsRowLabel`` gives it that line; Reset goes under the chip when
the two do not fit side by side), shown while the setting's value differs from the chosen
starting profile's (``application/settings_presets.py``). ``value_text`` writes a setting's
value the way its control shows it ("Never a song's album", "On", "30 days"), so the save bar
and the marks speak in the words of Settings, never in stored values.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPalette, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QWidget,
)
from shiboken6 import isValid

from beatneat.ui.action_icons import _theme_tokens
from beatneat.ui.settings_category_rail import category_icon
from beatneat.ui.settings_row_label import SettingsRowLabel
from beatneat.ui.settings_row_traits import CHIP_ICONS
from beatneat.ui.widget_paint import widget_painter

NAMED_PROFILE_CHANGE = "loaded_named_profile"
_LONGEST_VALUE = 60
_RECOMMENDED_SUFFIX = " · Recommended"


@dataclass(frozen=True, slots=True)
class PendingChange:
    """One unsaved change, in plain words: "Theme: Midnight → Follow Windows"."""

    field: str
    label: str
    before: str
    after: str

    @property
    def text(self) -> str:
        return f"{self.label}: {self.before} → {self.after}"


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _LONGEST_VALUE else text[: _LONGEST_VALUE - 1].rstrip() + "…"


def value_text(control: QWidget | None, value: Any) -> str:
    """``value`` as ``control`` shows it; a generic plain form when no control says."""

    if isinstance(control, QComboBox):
        index = control.findData(value)
        if index >= 0:
            return _shorten(control.itemText(index).removesuffix(_RECOMMENDED_SUFFIX))
    if isinstance(value, bool):
        return "On" if value else "Off"
    # A spin box shows the value in its own words only when the value is its own (a setting
    # stored in bytes behind a GiB box is not).
    if (
        isinstance(control, QSpinBox)
        and isinstance(value, int)
        and not isinstance(value, bool)
        and control.minimum() <= value <= control.maximum()
    ):
        return _shorten(f"{control.prefix()}{control.textFromValue(value)}{control.suffix()}")
    if (
        isinstance(control, QDoubleSpinBox)
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and control.minimum() <= value <= control.maximum()
    ):
        number = control.textFromValue(float(value))
        return _shorten(f"{control.prefix()}{number}{control.suffix()}")
    if isinstance(value, int) and not isinstance(value, bool):
        return f"{value:,}"
    if value is None:
        return "Not set"
    if isinstance(value, str):
        return _shorten(value) if value.strip() else "Empty"
    if isinstance(value, (tuple, list, frozenset, set)):
        items = [str(item) for item in value]
        return _shorten(", ".join(items)) if items else "Empty"
    if isinstance(value, dict):
        return _shorten(", ".join(f"{key} {item}" for key, item in value.items())) or "Empty"
    return _shorten(str(value))


def checkbox_value_text(control: QWidget | None, value: Any) -> str:
    """A switch's value as "On"/"Off" whatever its stored type (the generic case otherwise)."""

    if isinstance(control, QCheckBox) and isinstance(value, bool):
        return "On" if value else "Off"
    return value_text(control, value)


class _MarkLayout(QLayout):
    """The chip and Reset on one line when they fit, Reset on a line of its own when they do
    not (0.8.58): never one over the other, whatever the width or the Text size."""

    def __init__(self, parent: QWidget, gap: int) -> None:
        super().__init__(parent)
        self.setContentsMargins(0, 0, 0, 0)
        self._gap = gap
        self._items: list[QLayoutItem] = []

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

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._place(width)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._place(rect.width(), rect)

    def sizeHint(self) -> QSize:
        shown = [item.sizeHint() for item in self._items if not item.isEmpty()]
        if not shown:
            return QSize(0, 0)
        width = sum(size.width() for size in shown) + self._gap * (len(shown) - 1)
        return QSize(width, max(size.height() for size in shown))

    def minimumSize(self) -> QSize:
        shown = [item.sizeHint() for item in self._items if not item.isEmpty()]
        if not shown:
            return QSize(0, 0)
        return QSize(max(size.width() for size in shown), max(size.height() for size in shown))

    def _place(self, width: int, rect: QRect | None = None) -> int:
        lines: list[list[tuple[QLayoutItem, QSize]]] = []
        used = 0
        for item in self._items:
            if item.isEmpty():
                continue
            size = item.sizeHint()
            if lines and used + self._gap + size.width() <= width:
                lines[-1].append((item, size))
                used += self._gap + size.width()
            else:
                lines.append([(item, size)])
                used = size.width()
        top = 0
        for index, line in enumerate(lines):
            height = max(size.height() for _item, size in line)
            if rect is not None:
                x = rect.x()
                for item, size in line:
                    item_width = min(size.width(), width)
                    y = rect.y() + top + (height - size.height()) // 2
                    item.setGeometry(QRect(x, y, item_width, size.height()))
                    x += item_width + self._gap
            top += height + (self._gap if index < len(lines) - 1 else 0)
        return top


def theme_tokens_for(widget: QWidget | None = None) -> dict[str, str]:
    """The colour tokens of the theme ``widget`` shows (0.8.60, for what Settings paints): the
    window's theme keys when the application has them, else the theme its text colour belongs
    to (a style sheet set without the keys, as the tests do)."""

    from beatneat.ui.theme import THEME_TOKENS
    from beatneat.ui.theme_restyle import key_style

    style = _KEY_STYLE[0] if _KEY_STYLE and isValid(_KEY_STYLE[0]) else key_style()
    if style is not None:
        if not _KEY_STYLE:
            _KEY_STYLE.append(style)  # it lives as long as the application
        theme = style.keys[0]
        if theme in THEME_TOKENS:
            return THEME_TOKENS[theme]
    if widget is None:
        return _theme_tokens()
    text = widget.palette().color(QPalette.ColorRole.WindowText)
    return THEME_TOKENS["midnight" if text.lightnessF() >= 0.5 else "light"]


# The application's theme-key style once found (looking it up walks the application's children).
_KEY_STYLE: list[Any] = []


def chip_colours(kind: str, tokens: dict[str, str]) -> tuple[QColor, QColor, QColor]:
    """A chip's fill, border and ink: amber only for "Changes files" (``files``)."""

    if kind == "files":
        fill = QColor(tokens["write_soft"])
        return fill, fill, QColor(tokens["write_text"])
    if kind == "uses":
        fill = QColor(tokens["raised2"])
        return fill, fill, QColor(tokens["text2"])
    return QColor(0, 0, 0, 0), QColor(tokens["line_strong"]), QColor(tokens["text2"])


def _chip_metrics(widget: QWidget) -> tuple[int, int, int]:
    """A chip's height, its icon's size and its side padding, from ``widget``'s font."""

    height = max(18, widget.fontMetrics().height() + 4)
    return height, max(10, round(height * 0.6)), max(6, round(height * 0.35))


def _chip_width(widget: QWidget, text: str) -> int:
    _height, icon, pad = _chip_metrics(widget)
    return pad + icon + 4 + widget.fontMetrics().horizontalAdvance(text) + pad + 2


def _paint_chip(
    painter: QPainter, widget: QWidget, box: QRect, text: str, kind: str, tokens: dict[str, str]
) -> None:
    fill, border, ink = chip_colours(kind, tokens)
    height, icon_size, pad = _chip_metrics(widget)
    outline = QRectF(box).adjusted(0.5, 0.5, -0.5, -0.5)
    painter.setPen(QPen(border, 1.0))
    painter.setBrush(fill)
    painter.drawRoundedRect(outline, outline.height() / 2, outline.height() / 2)
    icon = CHIP_ICONS.get(kind)
    x = box.x() + pad
    if icon:
        pixmap = category_icon(icon, ink.name()).pixmap(icon_size, icon_size)
        painter.drawPixmap(x, box.y() + (height - icon_size) // 2, pixmap)
    x += icon_size + 4
    painter.setPen(ink)
    painter.drawText(
        QRect(x, box.y(), box.right() - x - pad + 3, height),
        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
        text,
    )


class SettingChip(QWidget):
    """0.8.60: one state chip ("Uses Network privacy" in a sub-group's heading): a pill with a
    small line icon, painted from the theme tokens. Not a Tab stop; its words are its accessible
    name. A row's chips are one ``ChipRow``."""

    def __init__(self, text: str, kind: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsChip")
        self.setProperty("chipKind", kind)
        self.kind = kind
        self._text = text
        self.setAccessibleName(text)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._text

    def sizeHint(self) -> QSize:
        return QSize(_chip_width(self, self._text), _chip_metrics(self)[0])

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def colours(self, tokens: dict[str, str] | None = None) -> tuple[QColor, QColor, QColor]:
        """Its fill, border and ink (in ``tokens``, else the theme it shows)."""

        return chip_colours(self.kind, tokens or theme_tokens_for(self))

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setFont(self.font())
            box = QRect(0, 0, self.width(), _chip_metrics(self)[0])
            _paint_chip(painter, self, box, self._text, self.kind, theme_tokens_for(self))

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()
            self.update()


class ChipRow(QWidget):
    """A row's chips ("This computer only", "Online", "Restart needed" and the amber "Changes
    files"), painted by this one widget and wrapping onto another line when the names column is
    narrow (one widget a row, not one a chip: Settings has hundreds of rows)."""

    GAP = 5

    def __init__(self, chips: Iterable[tuple[str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsRowChips")
        self.setProperty("settingsTransparent", True)
        self.chips: tuple[tuple[str, str], ...] = tuple(chips)
        self.setAccessibleName(", ".join(self.texts()))
        # As wide as its chips on one line at most: a compact mark, never a full-width band.
        policy = QSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def texts(self) -> tuple[str, ...]:
        return tuple(text for text, _kind in self.chips)

    def kinds(self) -> tuple[str, ...]:
        return tuple(kind for _text, kind in self.chips)

    def colours(
        self, kind: str, tokens: dict[str, str] | None = None
    ) -> tuple[QColor, QColor, QColor]:
        """One of its chips' fill, border and ink, in the theme it shows."""

        return chip_colours(kind, tokens or theme_tokens_for(self))

    def _boxes(self, width: int) -> list[QRect]:
        height = _chip_metrics(self)[0]
        boxes: list[QRect] = []
        x = y = 0
        for text, _kind in self.chips:
            chip = _chip_width(self, text)
            if boxes and x + chip > width:
                x = 0
                y += height + self.GAP
            boxes.append(QRect(x, y, min(chip, max(1, width)), height))
            x += chip + self.GAP
        return boxes

    def sizeHint(self) -> QSize:
        widths = [_chip_width(self, text) for text in self.texts()]
        width = sum(widths) + self.GAP * max(0, len(widths) - 1)
        return QSize(width, _chip_metrics(self)[0])

    def minimumSizeHint(self) -> QSize:
        widest = max((_chip_width(self, text) for text in self.texts()), default=0)
        return QSize(widest, _chip_metrics(self)[0])

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        boxes = self._boxes(width)
        return boxes[-1].bottom() + 1 if boxes else 0

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        tokens = theme_tokens_for(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setFont(self.font())
            for box, (text, kind) in zip(self._boxes(self.width()), self.chips, strict=True):
                _paint_chip(painter, self, box, text, kind, tokens)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.updateGeometry()
            self.update()


class ProfileMark(QWidget):
    """ "Changed from profile" and Reset on a line of their own under one setting's name."""

    reset_requested = Signal(tuple)

    def __init__(self, label: SettingsRowLabel, fields: Iterable[str], topic: str) -> None:
        super().__init__(label)
        self.fields = tuple(fields)
        self.topic = topic
        self.setObjectName("settingsProfileMark")
        layout = _MarkLayout(self, 4)
        self.chip = QLabel("Changed from profile")
        self.chip.setObjectName("settingsProfileChip")
        self.chip.setAccessibleName(f"{topic} is changed from the profile")
        layout.addWidget(self.chip)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setObjectName("settingsProfileResetRowButton")
        self.reset_button.setProperty("kind", "quiet")
        self.reset_button.setAccessibleName(f"Reset {topic} to the profile's value")
        self.reset_button.clicked.connect(
            lambda _checked=False: self.reset_requested.emit(self.fields)
        )
        layout.addWidget(self.reset_button)
        self._shown = False
        self.hide()
        label.add_profile_mark(self)

    def show_profile_value(self, profile_value: str) -> None:
        """Show the mark; ``profile_value`` is what Reset puts back."""

        self.setToolTip(f"The profile's value: {profile_value}. Reset puts it back.")
        self.reset_button.setToolTip(
            f"Set {self.topic} back to the profile's value ({profile_value}); "
            "Save keeps it, Discard undoes it."
        )
        self.reset_button.setAccessibleDescription(f"The profile's value is {profile_value}.")
        self._shown = True
        self.show()

    def hide_mark(self) -> None:
        self._shown = False
        self.hide()

    @property
    def marked(self) -> bool:
        return self._shown


__all__ = [
    "ChipRow",
    "PendingChange",
    "ProfileMark",
    "SettingChip",
    "checkbox_value_text",
    "chip_colours",
    "theme_tokens_for",
    "value_text",
]
