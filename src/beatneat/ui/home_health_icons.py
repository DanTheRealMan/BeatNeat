"""The line icons of Home's Configuration and health card (0.8.59, the card's redesign).

Each icon is a few strokes on a 16-unit square, drawn in one colour: the label's text colour, so
the theme's QSS ``color`` decides it and Daylight and Midnight both work. The shapes are the ones
the chosen design draws (a database, a folder, a gauge, two servers and so on), rendered by Qt's
SVG renderer into pixmaps cached per icon, size, colour and pixel ratio, so a refresh repaints
from the cache.

``HealthIcon`` shows one icon; ``IconTile`` shows one centred in a rounded tile (the needs strip:
a red outline for something that waits on you, a solid red tile for a check that fails).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPalette, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from beatneat.ui.widget_paint import widget_painter

# The strokes of each icon on a 16-unit square (stroke width 1.75, round caps and joins).
ICON_SHAPES: Final[dict[str, str]] = {
    "database": (
        '<ellipse cx="8" cy="3.75" rx="5" ry="1.9"/>'
        '<path d="M3 3.75v8.5c0 1.05 2.24 1.9 5 1.9s5-.85 5-1.9v-8.5"/>'
        '<path d="M3 8c0 1.05 2.24 1.9 5 1.9s5-.85 5-1.9"/>'
    ),
    "recovery": (
        '<path d="M2 4.1c0-.55.45-1 1-1h2.9l1.3 1.3H13c.55 0 1 .45 1 1V8.9c0 .55-.45 1-1 1H3'
        'c-.55 0-1-.45-1-1Z"/><path d="M8 9.9v2"/><circle cx="8" cy="13.25" r="1.25"/>'
        '<path d="M2.25 13.25h4.5"/><path d="M9.25 13.25h4.5"/>'
    ),
    "gauge": (
        '<path d="M2.25 11.75a5.75 5.75 0 0 1 11.5 0"/><path d="m8 11.75 2.6-3.35"/>'
        '<path d="M4.4 7.1l.7.7"/><path d="M8 5.25v1"/><path d="m11.6 7.1-.7.7"/>'
    ),
    "search": '<circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/>',
    "servers": (
        '<rect x="2" y="2.25" width="12" height="4.75" rx="1.25"/>'
        '<rect x="2" y="9" width="12" height="4.75" rx="1.25"/>'
        '<path d="M4.75 4.6h.01"/><path d="M4.75 11.4h.01"/>'
    ),
    "waveform": (
        '<path d="M2 7v2"/><path d="M5 4.5v7"/><path d="M8 2.25v11.5"/><path d="M11 5v6"/>'
        '<path d="M14 7v2"/>'
    ),
    "sparkle": (
        '<path d="M8 2.25 9.35 6.65 13.75 8 9.35 9.35 8 13.75 6.65 9.35 2.25 8 6.65 6.65Z"/>'
    ),
    "tv": (
        '<rect x="1.75" y="4.75" width="12.5" height="8.5" rx="1.5"/>'
        '<path d="m5.25 1.75 2.75 2.75 2.75-2.75"/>'
    ),
    "plex": (
        '<rect x="1.75" y="1.75" width="12.5" height="12.5" rx="3.25"/>'
        '<path d="m6.6 4.75 3.25 3.25-3.25 3.25"/>'
    ),
    "laptop": '<path d="M3 4c0-.55.45-1 1-1h8c.55 0 1 .45 1 1v6.25H3Z"/><path d="M1.5 12.75h13"/>',
    "pencil": '<path d="M10.6 2.6 13.4 5.4 5.6 13.25H2.75V10.4Z"/><path d="m9.1 4.1 2.8 2.8"/>',
    "terminal": (
        '<rect x="1.75" y="2.75" width="12.5" height="10.5" rx="1.5"/>'
        '<path d="m4.6 6.25 2 1.75-2 1.75"/><path d="M8.5 10h3"/>'
    ),
    "sliders": (
        '<path d="M2.5 4.5h6.75"/><path d="M12.75 4.5h.75"/><path d="M2.5 11.5h.75"/>'
        '<path d="M6.75 11.5h6.75"/><circle cx="11" cy="4.5" r="1.6"/>'
        '<circle cx="5" cy="11.5" r="1.6"/>'
    ),
    "download": (
        '<path d="M8 2.25v7.25"/><path d="m5 6.6 3 3 3-3"/>'
        '<path d="M2.75 10.75v1.5c0 .55.45 1 1 1h8.5c.55 0 1-.45 1-1v-1.5"/>'
    ),
    "shield": (
        '<path d="M8 1.75 13.25 3.6v3.9c0 3.1-2.15 5.5-5.25 6.75C4.9 13 2.75 10.6 2.75 7.5V3.6Z"/>'
    ),
    "shield_check": (
        '<path d="M8 1.75 13.25 3.6v3.9c0 3.1-2.15 5.5-5.25 6.75C4.9 13 2.75 10.6 2.75 7.5V3.6Z"/>'
        '<path d="m5.75 7.9 1.55 1.55 3-3.1"/>'
    ),
    "key": (
        '<circle cx="5.25" cy="10.75" r="2.75"/><path d="m7.2 8.8 6.05-6.05"/>'
        '<path d="m11.1 4.9 1.65 1.65"/><path d="m9.6 6.4 1.15 1.15"/>'
    ),
    "clock": '<circle cx="8" cy="8" r="6.25"/><path d="M8 4.75V8l2.25 1.5"/>',
    "calendar": (
        '<rect x="2" y="3" width="12" height="11" rx="1.5"/><path d="M2 6.75h12"/>'
        '<path d="M5.25 1.75v2.5"/><path d="M10.75 1.75v2.5"/>'
    ),
    "warning": '<path d="M8 2 14.5 13.5h-13Z"/><path d="M8 6.5v3.25"/><path d="M8 11.9v.05"/>',
    "alert": '<circle cx="8" cy="8" r="6.25"/><path d="M8 4.75v3.9"/><path d="M8 11.15v.05"/>',
    "cross": '<path d="m4.5 4.5 7 7"/><path d="m11.5 4.5-7 7"/>',
    "check": '<path d="m3.5 8.4 2.9 2.85L12.5 5"/>',
    # The state of a check on the right of its row: working, for information, off.
    "state_ok": '<circle cx="8" cy="8" r="6.25"/><path d="m5.4 8.1 1.85 1.85 3.35-3.6"/>',
    "state_info": '<circle cx="8" cy="8" r="6.25"/><path d="M8 7.25v4"/><path d="M8 4.85v.05"/>',
    "state_off": '<circle cx="8" cy="8" r="6.25"/><path d="M5.25 8h5.5"/>',
    "chevron": '<path d="m6 3.5 4.5 4.5L6 12.5"/>',
}

_PIXMAPS: dict[tuple[str, int, int, float], QPixmap] = {}


def icon_pixmap(key: str, size: int, color: QColor, ratio: float = 1.0) -> QPixmap:
    """The icon ``key`` drawn in ``color`` on a transparent ``size``-pixel square (cached)."""

    cache_key = (key, size, color.rgba(), ratio)
    pixmap = _PIXMAPS.get(cache_key)
    if pixmap is not None:
        return pixmap
    from PySide6.QtSvg import QSvgRenderer  # 4 ms, only once Home draws its first icon

    stroke = 2.25 if size <= 10 else 1.75
    source = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" '
        f'stroke="{color.name()}" stroke-opacity="{color.alphaF():.3f}" '
        f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">'
        f"{ICON_SHAPES.get(key, '')}</svg>"
    )
    side = max(1, round(size * ratio))
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    QSvgRenderer(QByteArray(source.encode("utf-8"))).render(painter, QRectF(0, 0, side, side))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    if len(_PIXMAPS) > 512:
        _PIXMAPS.clear()
    _PIXMAPS[cache_key] = pixmap
    return pixmap


class HealthIcon(QLabel):
    """One icon, in the label's text colour (its QSS ``color``), centred in a fixed square."""

    def __init__(self, key: str, size: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationIcon")
        self._key = key
        self._side = size
        self.setFixedSize(size, size)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    @property
    def key(self) -> str:
        return self._key

    def set_key(self, key: str) -> None:
        if key != self._key:
            self._key = key
            self.update()

    def set_tone(self, tone: str) -> None:
        """The QSS ``iconTone`` (``ok``, ``info``, ``off``, ``need``; "" for muted)."""

        if self.property("iconTone") != tone:
            self.setProperty("iconTone", tone)
            style = self.style()
            style.unpolish(self)
            style.polish(self)
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._side, self._side)

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        color = self.palette().color(QPalette.ColorRole.WindowText)
        pixmap = icon_pixmap(self._key, self._side, color, self.devicePixelRatioF())
        with widget_painter(self) as painter:
            painter.drawPixmap(0, 0, pixmap)


class IconTile(QLabel):
    """An icon centred in a rounded tile whose fill and outline come from the QSS (``tone``)."""

    def __init__(
        self, key: str, *, side: int = 34, icon: int = 18, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("homeConfigurationNeedTile")
        self._key = key
        self._icon = icon
        self.setFixedSize(side, side)

    @property
    def key(self) -> str:
        return self._key

    def set_icon(self, key: str, tone: str) -> None:
        """Show ``key`` in the tile; ``tone`` is ``need`` (a red outline) or ``failing``
        (a solid red tile)."""

        self._key = key
        if self.property("tone") != tone:
            self.setProperty("tone", tone)
            style = self.style()
            style.unpolish(self)
            style.polish(self)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)  # the QSS background and outline
        color = self.palette().color(QPalette.ColorRole.WindowText)
        pixmap = icon_pixmap(self._key, self._icon, color, self.devicePixelRatioF())
        with widget_painter(self) as painter:
            offset = (self.width() - self._icon) // 2
            painter.drawPixmap(offset, (self.height() - self._icon) // 2, pixmap)
