"""The painted icons of Home's Your decisions and Recent activity cards (0.8.59).

Each icon is the design board's 16-unit line drawing, kept here as data and painted in the
label's text colour, so the theme's QSS ``color`` decides it and it renders the same in every
font, theme and Text size (the bundled fonts have none of these shapes). ``HomeGlyph`` is a
label that paints one, centred, on its QSS background: a tinted circle for the decision queues,
nothing for an activity row's kind.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QLabel, QWidget

from beatneat.ui.widget_paint import widget_painter

# One part of a drawing, in the board's 16 x 16 units:
# ("line", x1, y1, x2, y2, ...) an open polyline; ("poly", ...) a closed one;
# ("circle", cx, cy, r) an outline; ("dot", cx, cy, r) filled; ("rect", x, y, w, h, radius);
# ("arc", x0, y0, cx, cy, r, start, span) a polyline point then an arc (Qt degrees).
type Part = tuple[str, tuple[float, ...]]

HOME_GLYPHS: Final[dict[str, tuple[Part, ...]]] = {
    # Your decisions: to review, approved (ready to write), written.
    "checklist": (
        ("line", (2.5, 4.2, 3.8, 5.5, 6.2, 3.0)),
        ("line", (2.5, 10.2, 3.8, 11.5, 6.2, 9.0)),
        ("line", (8.8, 4.5, 13.5, 4.5)),
        ("line", (8.8, 10.5, 13.5, 10.5)),
    ),
    "pencil": (
        ("poly", (10.4, 2.6, 12.3, 2.6, 13.4, 3.7, 13.4, 5.6, 6.0, 13.0, 3.0, 13.0, 3.0, 10.0)),
        ("line", (9.2, 3.8, 12.2, 6.8)),
    ),
    "check_circle": (("circle", (8.0, 8.0, 5.75)), ("line", (5.6, 8.2, 7.2, 9.8, 10.4, 6.5))),
    # The other queues: duplicates, damaged files, intake, the check-up.
    "copies": (
        ("rect", (5.5, 5.5, 8.0, 8.0, 1.5)),
        (
            "line",
            (3.5, 10.5, 3.3, 10.5, 2.5, 9.7, 2.5, 3.3, 3.3, 2.5, 9.7, 2.5, 10.5, 3.3, 10.5, 3.5),
        ),
    ),
    "warning": (
        ("poly", (7.1, 2.9, 8.9, 2.9, 13.9, 12.0, 13.0, 13.5, 3.0, 13.5, 2.1, 12.0)),
        ("line", (8.0, 6.5, 8.0, 9.3)),
        ("dot", (8.0, 11.4, 0.7)),
    ),
    "inbox": (
        ("line", (2.0, 9.5, 5.2, 9.5, 6.2, 11.2, 9.8, 11.2, 10.8, 9.5, 14.0, 9.5)),
        (
            "poly",
            (
                4.0,
                3.5,
                12.0,
                3.5,
                14.0,
                9.5,
                14.0,
                12.5,
                13.0,
                13.5,
                3.0,
                13.5,
                2.0,
                12.5,
                2.0,
                9.5,
            ),
        ),
    ),
    "pulse": (("line", (1.8, 8.5, 4.5, 8.5, 6.3, 4.0, 9.5, 12.5, 11.3, 8.5, 14.2, 8.5)),),
    # The footer: your pace and the model's accuracy.
    "stopwatch": (
        ("circle", (8.0, 9.0, 5.0)),
        ("line", (8.0, 9.0, 8.0, 6.6)),
        ("line", (6.4, 1.9, 9.6, 1.9)),
        ("line", (12.1, 4.7, 13.0, 3.8)),
    ),
    "target": (("circle", (8.0, 8.0, 5.75)), ("circle", (8.0, 8.0, 2.6))),
    "check": (("line", (3.0, 8.5, 6.0, 11.5, 13.0, 4.5)),),
    # Recent activity: each kind of change.
    "tag": (
        ("poly", (2.5, 2.5, 7.7, 2.5, 13.5, 8.3, 8.3, 13.5, 2.5, 7.7)),
        ("circle", (5.6, 5.6, 0.9)),
    ),
    "levels": (
        ("line", (2.0, 8.0, 3.5, 8.0)),
        ("line", (12.5, 8.0, 14.0, 8.0)),
        ("line", (5.5, 5.0, 5.5, 11.0)),
        ("line", (8.0, 2.75, 8.0, 13.25)),
        ("line", (10.5, 5.5, 10.5, 10.5)),
    ),
    "picture": (
        ("rect", (2.5, 2.5, 11.0, 11.0, 2.0)),
        ("circle", (6.0, 6.0, 1.1)),
        ("line", (13.5, 10.2, 10.6, 7.4, 4.2, 13.5)),
    ),
    "rename": (
        ("line", (2.5, 4.5, 8.5, 4.5)),
        ("line", (2.5, 8.0, 7.0, 8.0)),
        ("line", (2.5, 11.5, 8.5, 11.5)),
        ("line", (12.5, 2.75, 12.5, 13.25)),
        ("line", (11.0, 2.75, 14.0, 2.75)),
        ("line", (11.0, 13.25, 14.0, 13.25)),
    ),
    "bin": (
        ("rect", (2.0, 2.75, 12.0, 3.25, 1.0)),
        ("line", (3.25, 6.0, 3.25, 12.25, 4.25, 13.25, 11.75, 13.25, 12.75, 12.25, 12.75, 6.0)),
        ("line", (6.5, 9.0, 9.5, 9.0)),
    ),
    "undo": (
        ("line", (5.5, 3.5, 2.5, 6.5, 5.5, 9.5)),
        ("arc", (2.5, 6.5, 9.5, 10.0, 3.5, 90.0, -180.0)),
        ("line", (9.5, 13.5, 7.5, 13.5)),
    ),
    "swap": (
        ("line", (2.5, 5.5, 12.0, 5.5)),
        ("line", (9.5, 3.0, 12.0, 5.5, 9.5, 8.0)),
        ("line", (13.5, 10.5, 4.0, 10.5)),
        ("line", (6.5, 8.0, 4.0, 10.5, 6.5, 13.0)),
    ),
    "plex": (("line", (6.0, 2.75, 10.75, 8.0, 6.0, 13.25)),),
    "wrench": (
        ("arc", (12.6, 4.4, 10.0, 6.0, 3.0, 30.0, 300.0)),
        ("line", (7.9, 8.1, 2.8, 13.2)),
    ),
    "history": (
        ("arc", (2.75, 8.0, 8.0, 8.0, 5.25, 180.0, 315.0)),
        ("line", (2.75, 2.75, 2.75, 5.25, 5.25, 5.25)),
        ("line", (8.0, 5.25, 8.0, 8.2, 10.0, 9.5)),
    ),
    # The directory uses the same sixteen-unit grid as the workspace headings.
    "artists": (
        ("circle", (6.0, 5.1, 2.35)),
        (
            "line",
            (
                1.8,
                13.0,
                1.8,
                12.0,
                2.7,
                10.0,
                4.0,
                9.5,
                8.0,
                9.5,
                9.6,
                10.2,
                10.2,
                12.0,
                10.2,
                13.0,
            ),
        ),
        ("arc", (10.0, 3.0, 10.0, 5.2, 2.2, 90.0, -180.0)),
        ("line", (11.6, 9.5, 13.4, 10.3, 14.0, 12.0, 14.0, 13.0)),
    ),
    "record": (
        ("circle", (8.0, 8.0, 6.0)),
        ("circle", (8.0, 8.0, 1.7)),
        ("arc", (8.0, 4.0, 8.0, 8.0, 4.0, 90.0, -70.0)),
    ),
    "layers": (
        ("poly", (1.8, 5.0, 8.0, 2.0, 14.2, 5.0, 8.0, 8.0)),
        ("line", (1.8, 8.0, 8.0, 11.0, 14.2, 8.0)),
        ("line", (1.8, 11.0, 8.0, 14.0, 14.2, 11.0)),
    ),
    "playlist": tuple(
        part
        for y in (4.0, 8.0, 12.0)
        for part in (("dot", (3.0, y, 0.85)), ("line", (6.0, y, 13.0, y)))
    ),
    "archive": (
        ("rect", (1.8, 2.5, 12.4, 3.0, 0.5)),
        ("line", (3.0, 5.5, 3.0, 13.5, 13.0, 13.5, 13.0, 5.5)),
        ("line", (6.5, 8.2, 9.5, 8.2)),
    ),
    "song_search": (
        ("circle", (6.6, 6.6, 5.0)),
        ("line", (10.2, 10.2, 14.0, 14.0)),
        ("line", (7.0, 8.0, 7.0, 4.0, 9.0, 5.0)),
        ("dot", (6.0, 8.0, 1.1)),
    ),
    "sync_arrows": (
        ("arc", (13.5, 8.0, 8.0, 8.0, 5.5, 0.0, 145.0)),
        ("line", (3.4, 2.0, 3.4, 5.0, 6.4, 5.0)),
        ("arc", (2.5, 8.0, 8.0, 8.0, 5.5, 180.0, 145.0)),
        ("line", (12.6, 14.0, 12.6, 11.0, 9.6, 11.0)),
    ),
    "ring": (("circle", (8.0, 8.0, 4.5)),),
    "info_ring": (
        ("circle", (8.0, 8.0, 6.0)),
        ("line", (8.0, 7.0, 8.0, 11.0)),
        ("dot", (8.0, 5.0, 0.7)),
    ),
    # A batch row's disclosure.
    "chevron_right": (("line", (6.0, 3.5, 10.5, 8.0, 6.0, 12.5)),),
    "chevron_down": (("line", (3.5, 6.0, 8.0, 10.5, 12.5, 6.0)),),
}
# The board's stroke: 1.75 of the 16 units.
HOME_GLYPH_STROKE: Final = 1.75 / 16


def paint_home_glyph(
    painter: QPainter,
    shape: str,
    box: QRectF,
    color: QColor,
    *,
    stroke: float = HOME_GLYPH_STROKE,
) -> None:
    """Paint ``shape`` (``HOME_GLYPHS``) into the square ``box`` in ``color``; an unknown shape
    paints nothing."""

    parts = HOME_GLYPHS.get(shape)
    if not parts:
        return
    side = min(box.width(), box.height())
    left = box.left() + (box.width() - side) / 2
    top = box.top() + (box.height() - side) / 2
    unit = side / 16

    def point(x: float, y: float) -> QPointF:
        return QPointF(left + x * unit, top + y * unit)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(
        color,
        max(1.1, side * stroke),
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    for kind, values in parts:
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind in {"line", "poly"}:
            points = [point(values[i], values[i + 1]) for i in range(0, len(values) - 1, 2)]
            path = QPainterPath(points[0])
            for each in points[1:]:
                path.lineTo(each)
            if kind == "poly":
                path.closeSubpath()
            painter.drawPath(path)
        elif kind in {"circle", "dot"}:
            cx, cy, radius = values
            if kind == "dot":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
            painter.drawEllipse(point(cx, cy), radius * unit, radius * unit)
        elif kind == "rect":
            x, y, width, height, radius = values
            painter.drawRoundedRect(
                QRectF(point(x, y), point(x + width, y + height)), radius * unit, radius * unit
            )
        elif kind == "arc":
            x0, y0, cx, cy, radius, start, span = values
            path = QPainterPath(point(x0, y0))
            path.arcTo(
                QRectF(point(cx - radius, cy - radius), point(cx + radius, cy + radius)),
                start,
                span,
            )
            painter.drawPath(path)
    painter.restore()


class HomeGlyph(QLabel):
    """A painted Home icon, centred on the label's QSS background (a tinted circle, or none).

    The label has no text; ``tone`` is a dynamic property the QSS colours it by, and the shape is
    painted in the label's text colour. ``share`` is the icon's side as a part of the label's.
    """

    def __init__(
        self,
        shape: str,
        *,
        name: str,
        side: int = 28,
        share: float = 0.57,
        tone: str = "neutral",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.shape = shape
        self._share = share
        self.setObjectName(name)
        self.setProperty("tone", tone)
        self.setProperty("glyphShape", shape)
        self.setFixedSize(side, side)

    def set_shape(self, shape: str) -> None:
        if shape != self.shape:
            self.shape = shape
            self.setProperty("glyphShape", shape)
            self.update()

    def set_tone(self, tone: str) -> None:
        if self.property("tone") != tone:
            self.setProperty("tone", tone)
            if not self.testAttribute(Qt.WidgetAttribute.WA_WState_Polished):
                return  # Qt styles it once, when it comes into view
            style = self.style()
            style.unpolish(self)
            style.polish(self)
            self.update()

    def glyph_rect(self) -> QRectF:
        side = min(self.width(), self.height()) * self._share
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        with widget_painter(self) as painter:
            paint_home_glyph(
                painter, self.shape, self.glyph_rect(), self.palette().color(self.foregroundRole())
            )


__all__ = ["HOME_GLYPHS", "HOME_GLYPH_STROKE", "HomeGlyph", "paint_home_glyph"]
