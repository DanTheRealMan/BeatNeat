"""The Mood tool's map: energy up, feel across, one dot for each track (0.9.10).

The four moods stand in the corners. The surer a reading, the farther its dot stands from the
middle; the hatched middle holds what is not sure enough. Up to :data:`MOST_DOTS` tracks are drawn
as dots, more as shaded fields, so a hundred thousand tracks draw as fast as a hundred.

Mouse: click a mood's name to pick its corner, click a dot, or drag a box. Keyboard: the arrow
keys move over the map, Space starts a box and ends it, Escape drops it. ``mood_map_view.py`` puts
the map beside its table, which holds the same tracks for the keyboard and for screen readers.
"""

from __future__ import annotations

import html
from typing import Final

from PySide6.QtCore import QEvent, QLine, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFocusEvent,
    QFont,
    QFontMetricsF,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.genres_mood_map import shade_of
from beatneat.ui.genres_time_style import faded, tokens_of
from beatneat.ui.mood_songs import BANDS_OF, FIELDS, UNSURE, MoodSongs, corner_words, word
from beatneat.ui.toast import announce

type Place = tuple[float, float]

MOST_DOTS: Final = 4_000
# The fields of the shaded map, and those the arrow keys move over (one tenth of the map each).
_SHADED: Final = FIELDS
_STEPS: Final = 10
_DOT: Final = 4.0
_REACH: Final = 8.0
_MARGIN: Final = 12.0
# How strongly a field is drawn, from the emptiest shade to the fullest.
_STRENGTH: Final = (0.18, 0.36, 0.6, 0.9)
# How strongly the two axes are drawn: at least 3:1 on the map's ground in every theme.
_AXIS: Final = 0.85
# The mark on a picked field, in pixels.
_MARK: Final = 3

_KEYS: Final = {
    Qt.Key.Key_Left: (-1, 0),
    Qt.Key.Key_Right: (1, 0),
    Qt.Key.Key_Up: (0, 1),
    Qt.Key.Key_Down: (0, -1),
}


class MoodMap(QWidget):
    """Draws ``MoodSongs`` and lets the person pick some of them."""

    # The picked positions in ``songs``, and the mood when they are a whole corner ("": a box).
    picked = Signal(object, str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("moodMap")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(280, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.songs = MoodSongs(())
        self.pick: frozenset[int] = frozenset()
        self._mood = ""
        self._message = ""
        self.locked = False
        # The corners of the box that is drawn now, in map places.
        self._box: tuple[Place, Place] | None = None
        self._pressed: QPointF | None = None
        self._hovered = ""
        self._cursor = (_STEPS // 2, _STEPS // 2)
        self._box_from: tuple[int, int] | None = None
        # The dots, and over them the picked ones: painted once for each size, theme and pick.
        self._base: QPixmap | None = None
        self._lit: QPixmap | None = None
        self._labels: dict[str, QRectF] = {}

    # What it shows ----------------------------------------------------------------------------

    def set_songs(self, songs: MoodSongs) -> None:
        self.songs = songs
        self._drop_box()
        self.pick, self._mood = frozenset(), ""
        self._forget_layers()
        self._describe()

    def set_pick(self, pick: frozenset[int], mood: str = "") -> None:
        """Light up these tracks. Nothing is emitted."""

        if pick != self.pick or mood != self._mood:
            self.pick, self._mood = pick, mood
            self._lit = None
            self._describe()
            self.update()

    def set_message(self, message: str) -> None:
        """Say this in place of the dots ("" shows them)."""

        if message != self._message:
            self._message = message
            self._forget_layers()
            self._describe()

    @property
    def shaded(self) -> bool:
        """Too many tracks for a dot each: fields are shaded by how many they hold."""

        return self.songs.drawn > MOST_DOTS

    def _describe(self) -> None:
        self.setAccessibleName(words.TOOL_MOOD_MAP_NAME(n=self.songs.drawn))
        picked = words.TOOL_MOOD_PICK_MANY(n=len(self.pick)) if self.pick else ""
        self.setAccessibleDescription(
            " ".join(part for part in (self._message, picked, words.TOOL_MOOD_MAP_KEYS()) if part)
        )

    def sizeHint(self) -> QSize:
        # The page scrolls for what is asked here: the names at the bottom stay in sight.
        return QSize(560, 280)

    # Places -----------------------------------------------------------------------------------

    def _area(self) -> QRectF:
        margin = sum(QFontMetricsF(font).height() for font in self._fonts()) + 20
        return QRectF(self.rect()).adjusted(6, margin, -6, -margin)

    def point_of(self, place: Place) -> QPointF:
        area = self._area()
        return QPointF(
            area.left() + place[0] * area.width(), area.bottom() - place[1] * area.height()
        )

    def place_of(self, point: QPointF) -> Place:
        area = self._area()
        return (
            min(1.0, max(0.0, (point.x() - area.left()) / max(1.0, area.width()))),
            min(1.0, max(0.0, (area.bottom() - point.y()) / max(1.0, area.height()))),
        )

    def dot_at(self, point: QPointF) -> int | None:
        """The track whose dot is under the pointer (the nearest one). None on a shaded map."""

        if self.shaded or self._message:
            return None
        best, reach = None, _REACH**2
        for at, place in enumerate(self.songs.places):
            if place is None:
                continue
            away = self.point_of(place) - point
            distance = away.x() ** 2 + away.y() ** 2
            if distance <= reach:
                best, reach = at, distance
        return best

    def corner_at(self, point: QPointF) -> str:
        """The mood whose name is under the pointer, or ""."""

        return next(
            (mood for mood, area in self._label_areas().items() if area.contains(point)), ""
        )

    # Painting ---------------------------------------------------------------------------------

    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tokens = tokens_of(self)
        if self._base is None:
            self._base = self._layer(tokens, self._paint_base)
        painter.drawPixmap(0, 0, self._base)
        if not self._message:
            if self.pick:
                if self._lit is None:
                    self._lit = self._layer(tokens, self._paint_pick)
                painter.drawPixmap(0, 0, self._lit)
            self._paint_box(painter, tokens)
        self._paint_labels(painter, tokens)
        if self._message:
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                self._area().adjusted(40, 0, -40, 0),
                int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap),
                self._message,
            )
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.drawRoundedRect(self._area(), 8, 8)
        painter.end()

    def _layer(self, tokens: dict[str, str], paint: object) -> QPixmap:
        ratio = self.devicePixelRatioF()
        layer = QPixmap(self.size() * ratio)
        layer.setDevicePixelRatio(ratio)
        layer.fill(Qt.GlobalColor.transparent)
        painter = QPainter(layer)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint(painter, tokens)  # type: ignore[operator]
        painter.end()
        return layer

    def _paint_base(self, painter: QPainter, tokens: dict[str, str]) -> None:
        area = self._area()
        painter.setPen(QPen(QColor(tokens["line"]), 1))
        painter.setBrush(QColor(tokens["sunk"]))
        painter.drawRoundedRect(area, 8, 8)
        hatch = QBrush(faded(QColor(tokens["line_strong"]), 0.45), Qt.BrushStyle.BDiagPattern)
        low, high = 0.5 - UNSURE, 0.5 + UNSURE
        painter.fillRect(QRectF(self.point_of((low, 1)), self.point_of((high, 0))), hatch)
        painter.fillRect(QRectF(self.point_of((0, high)), self.point_of((1, low))), hatch)
        painter.setPen(QPen(faded(QColor(tokens["muted"]), _AXIS), 1))
        # On whole pixels: a line between two of them is half as strong on each.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, on=False)
        painter.drawLine(self.point_of((0.5, 0)), self.point_of((0.5, 1)))
        painter.drawLine(self.point_of((0, 0.5)), self.point_of((1, 0.5)))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._message:
            return
        if self.shaded:
            self._paint_fields(
                painter, QColor(tokens["text2"]), self.songs.fields(_SHADED), tokens["muted"]
            )
            return
        filled, ring = QColor(tokens["text2"]), QPen(QColor(tokens["muted"]), 1.5)
        for song, place in zip(self.songs.songs, self.songs.places, strict=True):
            if place is None:
                continue
            if song.corner is None:
                painter.setPen(ring)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(self.point_of(place), _DOT - 0.5, _DOT - 0.5)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(filled)
                painter.drawEllipse(self.point_of(place), _DOT, _DOT)

    def _edges(self) -> tuple[list[int], list[int]]:
        """The left edge of each column and the bottom edge of each row of the shaded map, and the
        far edge of the last one, on whole pixels."""

        area = self._area()
        steps = [step / _SHADED for step in range(_SHADED + 1)]
        return (
            [round(area.left() + step * area.width()) for step in steps],
            [round(area.bottom() - step * area.height()) for step in steps],
        )

    def _paint_fields(
        self,
        painter: QPainter,
        colour: QColor,
        fields: dict[int, int],
        outline: str,
        ground: str = "",
        marks: tuple[str, str] | None = None,
    ) -> None:
        """Shade each field by how many tracks it holds, compared with the fullest one. The faint
        shades are hard to see, so a line goes around the fields that hold any. ``ground`` lies
        below the shades. ``marks``: the colours of a dot in each field, on a weak shade and on
        the strongest."""

        most = max(self.songs.fields(_SHADED).values(), default=1)
        across, up = self._edges()
        shades = [faded(colour, strength) for strength in _STRENGTH]
        lines: list[QLine] = []
        dots: tuple[list[QRect], list[QRect]] = ([], [])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, on=False)
        for field, tracks in fields.items():
            row, column = divmod(field, _SHADED)
            left, right, top, bottom = across[column], across[column + 1], up[row + 1], up[row]
            place = QRect(left, top, right - left, bottom - top)
            step, _strength = shade_of(tracks / most)
            if ground:
                painter.fillRect(place, QColor(ground))
            painter.fillRect(place, shades[step])
            if marks is not None:
                dot = QRect(0, 0, _MARK, _MARK)
                dot.moveCenter(place.center())
                dots[step == len(_STRENGTH) - 1].append(dot)
            right, bottom = right - 1, bottom - 1
            if column == 0 or field - 1 not in fields:
                lines.append(QLine(left, top, left, bottom))
            if column == _SHADED - 1 or field + 1 not in fields:
                lines.append(QLine(right, top, right, bottom))
            if field + _SHADED not in fields:
                lines.append(QLine(left, top, right, top))
            if field - _SHADED not in fields:
                lines.append(QLine(left, bottom, right, bottom))
        if lines:
            painter.setPen(QPen(QColor(outline), 1))
            painter.drawLines(lines)
        for name, places in zip(marks or (), dots, strict=False):
            for dot in places:
                painter.fillRect(dot, QColor(name))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def _paint_pick(self, painter: QPainter, tokens: dict[str, str]) -> None:
        accent = QColor(tokens["accent"])
        if self.shaded:
            # On a ground of its own, so that the shade below does not mix in.
            self._paint_fields(
                painter,
                accent,
                self.songs.fields(_SHADED, self.pick),
                tokens["accent"],
                tokens["accent_bg"],
                (tokens["text"], tokens["sunk"]),
            )
            return
        places = [place for at in self.pick if (place := self.songs.places[at]) is not None]
        painter.setPen(QPen(accent, 1.5))  # a ring, not only another colour
        painter.setBrush(faded(accent, 0.25))
        for place in places:
            painter.drawEllipse(self.point_of(place), _DOT + 3, _DOT + 3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        for place in places:
            painter.drawEllipse(self.point_of(place), _DOT, _DOT)

    def _paint_box(self, painter: QPainter, tokens: dict[str, str]) -> None:
        accent = QColor(tokens["accent"])
        if self._box is not None:
            box = QRectF(self.point_of(self._box[0]), self.point_of(self._box[1])).normalized()
            painter.setPen(QPen(accent, 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(faded(accent, 0.12))
            painter.drawRect(box)
        if self.hasFocus() and self._pressed is None:
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self._field_rect(self._cursor))

    # The four moods ---------------------------------------------------------------------------

    def _fonts(self) -> tuple[QFont, QFont]:
        name = QFont(self.font())
        name.setBold(True)
        note = QFont(self.font())
        size = note.pointSizeF()
        if size > 0:
            note.setPointSizeF(size * 0.9)
        else:
            note.setPixelSize(max(9, round(note.pixelSize() * 0.9)))
        return name, note

    def _label_lines(self, mood: str) -> tuple[str, str]:
        name = word(mood)
        if not self._message and self.songs.drawn:
            name = words.TOOL_MOOD_COUNTED(mood=name, n=self.songs.suggested_count(mood))
        return name, corner_words(mood)

    def _label_areas(self) -> dict[str, QRectF]:
        """Where each mood's name stands: in its corner."""

        if self._labels:
            return self._labels
        area = QRectF(self.rect()).adjusted(_MARGIN, 8, -_MARGIN, -8)
        name_font, note_font = self._fonts()
        names, notes = QFontMetricsF(name_font), QFontMetricsF(note_font)
        height = names.height() + notes.height()
        for mood, (energy, feel) in BANDS_OF.items():
            name, note = self._label_lines(mood)
            width = min(
                max(names.horizontalAdvance(name), notes.horizontalAdvance(note)) + 2,
                area.width() / 2,
            )
            self._labels[mood] = QRectF(
                area.left() if feel == "Negative" else area.right() - width,
                area.top() if energy == "High" else area.bottom() - height,
                width,
                height,
            )
        return self._labels

    def _paint_labels(self, painter: QPainter, tokens: dict[str, str]) -> None:
        name_font, note_font = self._fonts()
        name_height = QFontMetricsF(name_font).height()
        ground = faded(QColor(tokens["sunk"]), 0.82)
        for mood, area in self._label_areas().items():
            name, note = self._label_lines(mood)
            side = (
                Qt.AlignmentFlag.AlignLeft
                if BANDS_OF[mood][1] == "Negative"
                else Qt.AlignmentFlag.AlignRight
            )
            # Dots behind a name would make it hard to read.
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ground)
            painter.drawRoundedRect(area.adjusted(-6, -3, 6, 3), 6, 6)
            chosen = mood in (self._mood, self._hovered)
            painter.setFont(name_font)
            painter.setPen(QColor(tokens["accent" if chosen else "text"]))
            top = QRectF(area.left(), area.top(), area.width(), name_height)
            painter.drawText(top, int(side), name)
            painter.setFont(note_font)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(area.adjusted(0, name_height, 0, 0), int(side), note)
        painter.setFont(self.font())

    # Mouse ------------------------------------------------------------------------------------

    @property
    def _answers(self) -> bool:
        return not self.locked and not self._message

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._answers:
            self._drop_box()
            self._pressed = event.position()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        here = event.position()
        if self._pressed is not None:
            moved = here - self._pressed
            if self._box is not None or abs(moved.x()) + abs(moved.y()) > 6:
                self._box = (self.place_of(self._pressed), self.place_of(here))
                self.update()
            return
        hovered = self.corner_at(here) if self._answers else ""
        if hovered != self._hovered:
            self._hovered = hovered
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if hovered else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._pressed is None:
            super().mouseReleaseEvent(event)
            return
        self._pressed = None
        here = event.position()
        if self._box is not None:
            first, last = self._box
            self._drop_box()
            self._choose(self.songs.in_box(first, last))
        elif mood := self.corner_at(here):
            self.pick_corner(mood)
        elif (dot := self.dot_at(here)) is not None:
            chosen = frozenset((dot,))
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                chosen = self.pick ^ chosen
            self._choose(chosen)
        elif self.shaded and (field := self._field_songs(here)):
            self._choose(field)
        else:
            self._choose(frozenset())

    def _field_songs(self, point: QPointF) -> frozenset[int]:
        """The tracks of the shaded field under the pointer. Its edges are drawn on whole pixels,
        so they decide here too: by the exact place, a field's last pixel was its neighbour's."""

        across, up = self._edges()
        x, y = int(point.x()), int(point.y())
        column = min(_SHADED - 1, max(0, sum(edge <= x for edge in across) - 1))
        row = min(_SHADED - 1, max(0, sum(edge > y for edge in up) - 1))
        return self.songs.in_box(
            (column / _SHADED, row / _SHADED),
            ((column + 1) / _SHADED - 1e-9, (row + 1) / _SHADED - 1e-9),
        )

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = ""
        self.update()
        super().leaveEvent(event)

    def event(self, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and event.key() == Qt.Key.Key_Escape
            and self._box_from is not None
        ):
            # Escape drops the box here. Without one it leaves the page.
            event.accept()
            return True
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            dot = self.dot_at(QPointF(event.pos()))
            if dot is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), self.tip(dot), self)
            return True
        return super().event(event)

    def tip(self, at: int) -> str:
        song = self.songs.songs[at]
        return (
            f"<b>{html.escape(song.name)}</b><br>"
            f"{html.escape(words.MOOD_ENERGY())}: {html.escape(song.energy.text())}<br>"
            f"{html.escape(words.TOOL_MOOD_FEEL())}: {html.escape(song.feel.text())}"
        )

    # Keyboard ---------------------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = Qt.Key(event.key())
        if not self._answers:
            super().keyPressEvent(event)
        elif (step := _KEYS.get(key)) is not None and not (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self._move(step)
        elif key in {Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if not event.isAutoRepeat():
                self._mark()
        elif key == Qt.Key.Key_Escape and self._box_from is not None:
            self._drop_box()
            self.update()
        else:
            super().keyPressEvent(event)

    def _move(self, step: tuple[int, int]) -> None:
        self._cursor = (
            min(_STEPS - 1, max(0, self._cursor[0] + step[0])),
            min(_STEPS - 1, max(0, self._cursor[1] + step[1])),
        )
        if self._box_from is not None:
            self._box = self._fields_box(self._box_from, self._cursor)
        self.update()
        first = self._box_from or self._cursor
        announce(self, self.field_words(first, self._cursor))

    def _mark(self) -> None:
        """Space starts a box at the current field, and picks what it holds the next time."""

        if self._box_from is None:
            self._box_from = self._cursor
            self._box = self._fields_box(self._cursor, self._cursor)
            self.update()
            announce(self, self.field_words(self._cursor, self._cursor))
            return
        first, last = self._fields_box(self._box_from, self._cursor)
        self._drop_box()
        self._choose(self.songs.in_box(first, last))
        announce(self, words.TOOL_MOOD_PICK_MANY(n=len(self.pick)))

    @staticmethod
    def _fields_box(first: tuple[int, int], last: tuple[int, int]) -> tuple[Place, Place]:
        left, right = sorted((first[0], last[0]))
        low, high = sorted((first[1], last[1]))
        return (left / _STEPS, low / _STEPS), ((right + 1) / _STEPS, (high + 1) / _STEPS)

    def _field_rect(self, field: tuple[int, int]) -> QRectF:
        first, last = self._fields_box(field, field)
        return QRectF(self.point_of(first), self.point_of(last)).normalized()

    def field_words(self, first: tuple[int, int], last: tuple[int, int]) -> str:
        """Where the keyboard is and how many tracks the box holds, as it is spoken."""

        def side(step: int, low: str, high: str) -> str:
            middle = (step + 0.5) / _STEPS
            if abs(middle - 0.5) < UNSURE:
                return words.TOOL_MOOD_PLACE_UNSURE()
            return word(high if middle > 0.5 else low).lower()

        place = words.TOOL_MOOD_PLACE(
            energy=side(last[1], "Low", "High"), feel=side(last[0], "Negative", "Positive")
        )
        return words.TOOL_MOOD_FIELD(
            place=place, n=len(self.songs.in_box(*self._fields_box(first, last)))
        )

    # Picking ----------------------------------------------------------------------------------

    def pick_corner(self, mood: str) -> None:
        self._choose(self.songs.corners[mood], mood)

    def _choose(self, pick: frozenset[int], mood: str = "") -> None:
        self.set_pick(pick, mood)
        self.picked.emit(pick, mood)

    def _drop_box(self) -> None:
        self._box = self._box_from = self._pressed = None

    # Qt ---------------------------------------------------------------------------------------

    def resizeEvent(self, event: QResizeEvent) -> None:
        self._forget_layers()
        super().resizeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() in {
            QEvent.Type.PaletteChange,
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
        }:
            self._forget_layers()
        super().changeEvent(event)

    def _forget_layers(self) -> None:
        self._base = self._lit = None
        self._labels = {}
        self.update()

    def focusInEvent(self, event: QFocusEvent) -> None:
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self._drop_box()
        self.update()
        super().focusOutEvent(event)


__all__ = ["MOST_DOTS", "MoodMap"]
