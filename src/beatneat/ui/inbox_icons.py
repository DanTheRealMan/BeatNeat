"""The line icons of the Inbox pages: the steps of a new song and the marks beside a sentence.

Each icon is a few strokes on a 24-unit square, drawn in one colour of the theme and kept per
size, colour and pixel ratio, like the icons of Home's health card (``home_health_icons``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.widget_paint import widget_painter


def _path(*strokes: str) -> str:
    return "".join(f'<path d="{stroke}"/>' for stroke in strokes)


SHAPES: Final[dict[str, str]] = {
    "arrive": _path(
        "M12 4v10.5M7.5 10l4.5 4.5 4.5-4.5",
        "M4.5 16.5v2a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-2",
    ),
    "identify": _path(
        "M7 19.5c-1-2-1.5-4.3-1.5-7a6.5 6.5 0 0 1 13 0c0 1.8-.2 3.5-.6 5",
        "M10.5 20.5c-.8-2.2-1.2-4.8-1.2-8a2.7 2.7 0 0 1 5.4 0c0 2.6.3 4.6-.6 7.5",
        "M12 12.5c0 3 .4 5.6 1.4 8",
    ),
    "copies": '<rect x="8" y="8" width="12.5" height="12.5" rx="2"/>'
    + _path("M16 8V5.5A2 2 0 0 0 14 3.5H5.5a2 2 0 0 0-2 2V14a2 2 0 0 0 2 2H8"),
    "repair": _path("M13 3.5 5.5 13.5H12l-1 7 7.5-10H12z"),
    "measure": _path("M4.5 17a8 8 0 1 1 15 0", "M12 14l3.5-4.5")
    + '<circle cx="12" cy="14.5" r="1"/>',
    "loudness": _path("M4 10v4M8 6.5v11M12 3.5v17M16 8v8M20 10.5v3"),
    "tags": _path(
        "M3.5 12.2V4.8a1.3 1.3 0 0 1 1.3-1.3h7.4l8.3 8.3a1.3 1.3 0 0 1 0 1.8l-6.9 6.9"
        "a1.3 1.3 0 0 1-1.8 0z"
    )
    + '<circle cx="8" cy="8" r="1.4"/>',
    "folder": _path(
        "M3.5 7a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"
    ),
    "playlist": _path("M9 6.5h11M9 12h11M9 17.5h11M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01"),
    "check": _path("M5 12.5l4.5 4.5L19 7.5"),
    "cross": _path("M6 6l12 12M18 6 6 18"),
    "info": '<circle cx="12" cy="12" r="9"/>' + _path("M12 11v5M12 8h.01"),
    "again": _path(
        "M19.5 9A8 8 0 0 0 5.6 7M4.5 15a8 8 0 0 0 13.9 2", "M5 3.5V7h3.5M19 20.5V17h-3.5"
    ),
    "undo": _path("M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 9", "M4.5 4v5h5"),
    "warning": _path("M12 4 3 19.5h18z", "M12 10v4.5M12 17h.01"),
    "lock": '<rect x="5" y="10.5" width="14" height="10" rx="2"/>'
    + _path("M8 10.5V8a4 4 0 0 1 8 0v2.5"),
    "play": '<circle cx="12" cy="12" r="8.5"/>' + _path("M10 8.5l5.5 3.5-5.5 3.5z"),
    "swap": _path("M4 8h13l-3.5-3.5M20 16H7l3.5 3.5"),
    "back": _path("M15 6l-6 6 6 6"),
    "down": _path("M6 9l6 6 6-6"),
    "ask": _path("M8.8 9.2a3.3 3.3 0 1 1 4.9 2.9c-1.1.6-1.7 1.2-1.7 2.6M12 18h.01"),
    "stop": _path("M12 5v9M12 18.5h.01"),
    "clock": '<circle cx="12" cy="12" r="8.5"/>' + _path("M12 7.5V12l3 2"),
    "permission": _path("M12 3.5 5 6v5.5c0 4.3 2.9 7.5 7 9 4.1-1.5 7-4.7 7-9V6z", "M9 12l2 2 4-4"),
    "message": _path("M4 5.5h16v11h-9l-4 3.5v-3.5H4z", "M8 9.5h8M8 12.5h5"),
    "note": _path("M9.5 17.5V6.8l8-1.6v10.6")
    + '<circle cx="7.4" cy="17.5" r="2.1"/><circle cx="15.4" cy="15.8" r="2.1"/>',
}

_KEPT: dict[tuple[str, int, int, float], QPixmap] = {}


def picture(key: str, size: int, color: str, ratio: float = 1.0) -> QPixmap:
    """The icon ``key`` in ``color`` on a transparent square of ``size`` pixels."""

    ink = QColor(color)
    name = (key, size, ink.rgba(), ratio)
    if (kept := _KEPT.get(name)) is not None:
        return kept
    from PySide6.QtSvg import QSvgRenderer

    source = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{ink.name()}" stroke-width="{2.2 if size < 16 else 1.8}" '
        f'stroke-linecap="round" stroke-linejoin="round">{SHAPES[key]}</svg>'
    )
    result = QPixmap(max(1, round(size * ratio)), max(1, round(size * ratio)))
    result.setDevicePixelRatio(ratio)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    QSvgRenderer(QByteArray(source.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    _KEPT[name] = result
    return result


def icon(widget: QWidget, key: str, token: str, size: int = 18) -> QIcon:
    return QIcon(picture(key, size, tokens_of(widget)[token], widget.devicePixelRatioF()))


class Mark(QWidget):
    """One icon in a colour of the theme. ``ring``: in a circle of this many pixels."""

    def __init__(self, key: str, size: int = 18, color: str = "text2", *, ring: int = 0) -> None:
        super().__init__()
        self.key, self.size_, self.token, self.ring = key, size, color, ring
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def show_mark(self, key: str, token: str) -> None:
        self.key, self.token = key, token
        self.update()

    def sizeHint(self) -> QSize:
        side = self.ring or self.size_
        return QSize(side, side)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _event: QPaintEvent) -> None:
        with widget_painter(self) as painter:
            tokens = tokens_of(self)
            if self.ring:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QColor(tokens[self.token]))
                painter.setBrush(QColor(tokens["accent_bg"]))
                painter.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
            left = (self.width() - self.size_) // 2
            top = (self.height() - self.size_) // 2
            painter.drawPixmap(
                left,
                top,
                picture(self.key, self.size_, tokens[self.token], self.devicePixelRatioF()),
            )


__all__ = ["SHAPES", "Mark", "icon", "picture"]
