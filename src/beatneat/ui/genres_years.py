"""The Genre explorer's year range (0.8.64): "Years [start] - [end]", an overview strip and
All years.

:class:`YearRangeBar` sits on the explorer's shared-choices bar. It shows the tracks per year of
the current selection by the explorer's Year choice (``YearCounts``) as a slim strip, the chosen
range as a window on it with a handle at each end, two year boxes and **All years**:

* type a year in either box (Enter or leaving the box applies it); the start never passes the
  end (each box's limit is the other's value);
* drag a handle, or the window between them (the whole range moves), or press on the strip
  outside the window (the nearer handle jumps there and follows the pointer); the range applies
  when the button is released;
* each handle takes the keyboard: Left and Right move it a year, Page Up and Page Down ten,
  Home and End to the first or last year; it names itself and its year to assistive technology.

The strip draws each year's tracks as a bar's height on a square-root scale (a year with a
quarter of the tracks is half as tall), so quiet years stay visible beside busy ones. The full
height is the largest year's count, unless one or two years tower over the rest (more than half
again the 95th percentile year): those are drawn full height with a cut near the top, and the
rest keep their heights. Hovering a year shows its count.

The bar only edits: ``range_edited`` carries ``(first, last)`` or None (every year), and the
section owns the range (``set_range``). A range covering every year the strip has is every year,
unless some tracks have no year by the Year choice: the range then stays, since it leaves them
out (the note says so; All years brings them back).
Colour is never the only cue: the window is outlined and its years are written in the boxes.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFontMetricsF,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import viewing_draft
from beatneat.ui import review_messages as msg
from beatneat.ui.genres_choices import DisabledClicks
from beatneat.ui.genres_time_models import EN_DASH, YearCounts, counted_text
from beatneat.ui.genres_time_style import faded, tokens_of
from beatneat.ui.widget_paint import widget_painter

# The handles' hit width (the drawn grip is narrower) and the strip's least height.
HANDLE_WIDTH: Final = 16
GRIP_WIDTH: Final = 6
STRIP_MIN_HEIGHT: Final = 28
# A typed year or a keyboard step applies after this pause (several steps make one read).
APPLY_PAUSE_MS: Final = 250
_BASIS_NAMES: Final = {
    "original": msg.GTIME_ORIGINAL_YEAR,
    "release": msg.GTIME_RELEASE_YEAR,
    "added": msg.GTIME_ADDED_YEAR,
    "played": msg.GTIME_PLAYED_YEAR,
}
BASIS_WORDS: Final = {key: label.text for key, label in _BASIS_NAMES.items()}

# The strip's full height: never more than this many times its 95th percentile year (a taller
# year is drawn cut), so one towering year cannot flatten the rest.
TALL_YEAR_LIMIT: Final = 1.5

type YearRange = tuple[int, int]


def bar_reference(tracks: Sequence[int]) -> int:
    """The count the year strip draws full height: the largest, or (when one or two years tower
    over the rest) :data:`TALL_YEAR_LIMIT` times the 95th percentile year."""

    values = sorted(tracks)
    if not values:
        return 1
    most = values[-1]
    if len(values) < 8:
        return max(1, most)
    near_top = values[int(0.95 * (len(values) - 1))]
    return max(1, min(most, round(near_top * TALL_YEAR_LIMIT)))


class YearHandle(QWidget):
    """One end of the range on the strip: drawn as a grip, moved by the pointer or the keys."""

    moved = Signal(int)  # the year it was moved to (by a key)

    def __init__(self, end: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.end = end
        self.setObjectName(f"genresYearHandle_{end}")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setAccessibleName(
            msg.GTIME_START_HANDLE() if end == "start" else msg.GTIME_END_HANDLE()
        )
        self.year = 0
        self.low = 0
        self.high = 0

    def set_year(self, year: int, low: int, high: int) -> None:
        self.year, self.low, self.high = year, low, high
        self.setAccessibleDescription(f"{year}")
        self.setToolTip(
            msg.GTIME_GRIP(
                label=msg.GTIME_START() if self.end == "start" else msg.GTIME_END(),
                year=str(year),
            )
        )
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        steps = {
            Qt.Key.Key_Left: -1,
            Qt.Key.Key_Down: -1,
            Qt.Key.Key_Right: 1,
            Qt.Key.Key_Up: 1,
            Qt.Key.Key_PageDown: -10,
            Qt.Key.Key_PageUp: 10,
        }
        key = Qt.Key(event.key())
        if key in steps:
            wanted = self.year + steps[key]
        elif key == Qt.Key.Key_Home:
            wanted = self.low
        elif key == Qt.Key.Key_End:
            wanted = self.high
        else:
            super().keyPressEvent(event)
            return
        wanted = max(self.low, min(self.high, wanted))
        if wanted != self.year:
            self.moved.emit(wanted)
        event.accept()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # The strip drags it (it knows the years under the pointer).
        event.ignore()

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            middle = self.width() / 2
            grip = QRectF(middle - GRIP_WIDTH / 2, 3, GRIP_WIDTH, self.height() - 6)
            enabled = self.isEnabled()
            painter.setPen(QPen(QColor(tokens["surface"]), 1))
            painter.setBrush(QColor(tokens["text"] if enabled else tokens["muted"]))
            painter.drawRoundedRect(grip, 3, 3)
            if self.hasFocus():
                painter.setPen(QPen(QColor(tokens["focus"]), 2))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 4, 4)


class YearStrip(QWidget):
    """The tracks per year as thin bars, the range as an outlined window, a handle at each end."""

    # While the pointer moves (the boxes follow), and when it is released (the range applies).
    changing = Signal(int, int)
    edited = Signal(int, int)
    # A handle moved by a key (the bar applies it after a short pause: several steps, one read).
    stepped = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresYearStrip")
        self.setAccessibleName(msg.GTIME_PER_YEAR())
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._counts: tuple[tuple[int, int], ...] = ()
        self._by_year: dict[int, int] = {}
        self._reference = 1
        self._low = 0
        self._high = 0
        self._first = 0
        self._last = 0
        self._drag: tuple[str, float, int, int] | None = None
        self.start_handle = YearHandle("start", self)
        self.end_handle = YearHandle("end", self)
        self.start_handle.moved.connect(lambda year: self._key_moved("start", year))
        self.end_handle.moved.connect(lambda year: self._key_moved("end", year))

    # -- what it shows ---------------------------------------------------------------------------
    def sizeHint(self) -> QSize:
        return QSize(360, self._height())

    def minimumSizeHint(self) -> QSize:
        return QSize(160, self._height())

    def _height(self) -> int:
        return max(STRIP_MIN_HEIGHT, round(QFontMetricsF(self.font()).height() * 1.9))

    def set_counts(self, counts: Sequence[tuple[int, int]], low: int, high: int) -> None:
        self._counts = tuple(counts)
        self._by_year = dict(self._counts)
        self._reference = bar_reference([tracks for _year, tracks in self._counts])
        self._low, self._high = low, high
        self.setFixedHeight(self._height())
        most = max((tracks for _year, tracks in self._counts), default=0)
        self.setAccessibleDescription(
            msg.GTIME_STRIP_SUMMARY(
                tracks=counted_text(sum(t for _y, t in self._counts), "tracks"),
                first=str(low),
                last=str(high),
                count=most,
            )
            if self._counts
            else msg.GTIME_NO_YEARS()
        )
        self._place()
        self.update()

    def set_window(self, first: int, last: int) -> None:
        self._first, self._last = first, last
        self._place()
        self.update()

    def chosen(self) -> YearRange:
        return self._first, self._last

    def bounds(self) -> YearRange:
        return self._low, self._high

    def bar_height(self, tracks: int) -> float:
        """A year's bar height: a square root of its share of the reference count (full height
        and above for a year that towers over the rest)."""

        inner = self._track().height() - 6
        return max(1.0, inner * math.sqrt(min(1.0, tracks / self._reference)))

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            if self._counts:
                year = self.year_at(event.pos().x())
                QToolTip.showText(
                    event.globalPos(),
                    f"{year}: {counted_text(self._by_year.get(year, 0), 'tracks')}",
                    self,
                )
            elif viewing_draft():
                QToolTip.showText(event.globalPos(), msg.GTIME_LOADING_YEARS(), self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    # -- geometry --------------------------------------------------------------------------------
    def _track(self) -> QRectF:
        inset = HANDLE_WIDTH / 2
        return QRectF(inset, 0, max(1.0, self.width() - 2 * inset), self.height())

    def _years(self) -> int:
        return max(1, self._high - self._low + 1)

    def x_of(self, year: float) -> float:
        """The left edge of ``year``'s column (``year + 1``: its right edge)."""

        track = self._track()
        return track.left() + (year - self._low) / self._years() * track.width()

    def year_at(self, x: float) -> int:
        track = self._track()
        offset = (x - track.left()) / track.width() * self._years()
        return max(self._low, min(self._high, self._low + int(offset)))

    def _place(self) -> None:
        height = self.height()
        low, high = self._low, self._high
        first = max(low, min(self._first, high)) if high else self._first
        last = max(first, min(self._last, high)) if high else self._last
        start_x = self.x_of(first)
        end_x = self.x_of(last + 1)
        self.start_handle.setGeometry(round(start_x - HANDLE_WIDTH / 2), 0, HANDLE_WIDTH, height)
        self.end_handle.setGeometry(round(end_x - HANDLE_WIDTH / 2), 0, HANDLE_WIDTH, height)
        self.start_handle.set_year(first, low, last)
        self.end_handle.set_year(last, first, high)

    def resizeEvent(self, event: object) -> None:
        self._place()

    # -- the pointer -----------------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._counts or not self.isEnabled():
            super().mousePressEvent(event)
            return
        x = event.position().x()
        start_x, end_x = self.x_of(self._first), self.x_of(self._last + 1)
        if abs(x - start_x) <= HANDLE_WIDTH / 2 and abs(x - start_x) <= abs(x - end_x):
            part = "start"
        elif abs(x - end_x) <= HANDLE_WIDTH / 2:
            part = "end"
        elif start_x < x < end_x:
            part = "window"
        else:
            # Outside the window: the nearer end jumps here and follows the pointer.
            part = "start" if x < start_x else "end"
            self._move(part, x, self._first, self._last)
        self._drag = (part, x, self._first, self._last)
        (self.end_handle if part == "end" else self.start_handle).setFocus(
            Qt.FocusReason.MouseFocusReason
        )
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag is None:
            x = event.position().x()
            inside = self.x_of(self._first) < x < self.x_of(self._last + 1)
            self.setCursor(
                Qt.CursorShape.OpenHandCursor if inside else Qt.CursorShape.PointingHandCursor
            )
            super().mouseMoveEvent(event)
            return
        part, origin, first, last = self._drag
        self._move(part, event.position().x(), first, last, origin)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag = None
            self.edited.emit(self._first, self._last)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _move(
        self, part: str, x: float, first: int, last: int, origin: float | None = None
    ) -> None:
        low, high = self._low, self._high
        if part == "window" and origin is not None:
            width = last - first
            shift = round((x - origin) / max(1.0, self._track().width()) * self._years())
            new_first = max(low, min(high - width, first + shift))
            new_last = new_first + width
        elif part == "start":
            new_first, new_last = min(self.year_at(x), last), last
        else:
            new_first, new_last = first, max(self.year_at(x), first)
        if (new_first, new_last) != (self._first, self._last):
            self.set_window(new_first, new_last)
            self.changing.emit(new_first, new_last)

    def _key_moved(self, end: str, year: int) -> None:
        first, last = (year, self._last) if end == "start" else (self._first, year)
        first, last = min(first, last), max(first, last)
        self.set_window(first, last)
        self.changing.emit(first, last)
        self.stepped.emit()

    # -- paint -----------------------------------------------------------------------------------
    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            track = self._track()
            painter.setPen(QPen(QColor(tokens["line"]), 1))
            painter.setBrush(QColor(tokens["sunk"]))
            painter.drawRoundedRect(track.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            enabled = self.isEnabled()
            if not self._counts:
                painter.setPen(QColor(tokens["muted"]))
                text = msg.GTIME_LOADING_YEARS()
                if viewing_draft():
                    text = painter.fontMetrics().elidedText(
                        text,
                        Qt.TextElideMode.ElideRight,
                        max(0, int(track.width()) - 6),
                    )
                painter.drawText(track, int(Qt.AlignmentFlag.AlignCenter), text)
                return
            inner = track.adjusted(1, 3, -1, -3)
            inside = QColor(tokens["accent"] if enabled else tokens["muted"])
            outside = faded(QColor(tokens["text2"]), 0.45)
            cut = QColor(tokens["sunk"])
            column = track.width() / self._years()
            for year, tracks in self._counts:
                height = self.bar_height(tracks)
                left = self.x_of(year)
                bar = QRectF(
                    left + column * 0.12,
                    inner.bottom() - height,
                    max(1.0, column * 0.76),
                    height,
                )
                painter.fillRect(bar, inside if self._first <= year <= self._last else outside)
                if tracks > self._reference:
                    # Taller than drawn: a cut across the bar near its top.
                    painter.fillRect(QRectF(bar.left(), inner.top() + 3, bar.width(), 2), cut)
            window = QRectF(
                self.x_of(self._first),
                track.top() + 1,
                self.x_of(self._last + 1) - self.x_of(self._first),
                track.height() - 2,
            )
            painter.setPen(QPen(QColor(tokens["text"] if enabled else tokens["muted"]), 1.5))
            painter.setBrush(faded(QColor(tokens["accent"]), 0.10 if enabled else 0.0))
            painter.drawRoundedRect(window, 3, 3)


class YearRangeBar(QWidget):
    """``Years [start] - [end]``, the strip and **All years** (see the module)."""

    # (first, last), or None for every year: the user changed the range.
    range_edited = Signal(object)
    # A click on the bar while the shown view cannot follow it (its reason).
    blocked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("genresYearRange")
        self.setAccessibleName(msg.GTIME_RANGE())
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.caption = QLabel(msg.GTIME_YEARS())
        self.caption.setObjectName("genresTimeControlLabel")
        row.addWidget(self.caption)
        self.start_box = self._box("genresYearStart", msg.GTIME_START(), msg.GTIME_START_TIP())
        self.caption.setBuddy(self.start_box)
        row.addWidget(self.start_box)
        self.dash = QLabel(EN_DASH)
        self.dash.setObjectName("genresTimeControlLabel")
        self.dash.setAccessibleName(msg.GTIME_TO())
        row.addWidget(self.dash)
        self.end_box = self._box("genresYearEnd", msg.GTIME_END(), msg.GTIME_END_TIP())
        row.addWidget(self.end_box)
        self.strip = YearStrip()
        row.addWidget(self.strip, 1)
        self.all_button = QPushButton(msg.GTIME_ALL_YEARS())
        self.all_button.setObjectName("genresYearAll")
        self.all_button.setProperty("kind", "quiet")
        self.all_button.setToolTip(msg.GTIME_ALL_TIP())
        self.all_button.clicked.connect(lambda: self.range_edited.emit(None))
        row.addWidget(self.all_button)
        outer.addLayout(row)
        self.note = QLabel("")
        self.note.setObjectName("genresTimeCardNote")
        self.note.setWordWrap(True)
        self.note.hide()
        outer.addWidget(self.note)
        self._counts: YearCounts | None = None
        self._range: YearRange | None = None
        self._reason = ""
        # 0.8.64 (review T1016h): the range is hidden (only its reason shows), not greyed;
        # review T1016i: ``_quiet``, its reason is not repeated under it (the chart says it).
        self._hidden = False
        self._quiet = False
        self._filling = False
        self.strip.changing.connect(self._strip_changing)
        self.strip.edited.connect(self._strip_edited)
        self.start_box.valueChanged.connect(lambda _value: self._typed())
        self.end_box.valueChanged.connect(lambda _value: self._typed())
        self._pause = QTimer(self)
        self._pause.setSingleShot(True)
        self._pause.setInterval(APPLY_PAUSE_MS)
        self._pause.timeout.connect(self._apply_typed)
        self.strip.stepped.connect(self._pause.start)
        # A press on a part disabled because the view cannot follow the range says why.
        self._clicks = DisabledClicks(self._pressed, self)
        self._clicks.watch(self)
        self._show_state()

    def _box(self, widget_id: str, name: str, tip: str) -> QSpinBox:
        box = QSpinBox()
        box.setObjectName(widget_id)
        box.setAccessibleName(name)
        box.setToolTip(msg.GTIME_TYPE_YEAR(tip=tip))
        box.setKeyboardTracking(False)  # a year applies once it is whole (Enter or leaving)
        box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        box.setRange(1800, 2100)
        box.setAlignment(Qt.AlignmentFlag.AlignRight)
        width = QFontMetricsF(box.font()).horizontalAdvance("20000") + 44
        box.setMinimumWidth(round(width))
        return box

    # -- state -----------------------------------------------------------------------------------
    def has_counts(self) -> bool:
        return self._counts is not None

    def counts(self) -> YearCounts | None:
        return self._counts

    def bounds(self) -> YearRange | None:
        counts = self._counts
        if counts is None or counts.first is None or counts.last is None:
            return None
        return counts.first, counts.last

    def current(self) -> YearRange | None:
        return self._range

    def has_undated(self) -> bool:
        """Whether some tracks have no year by the Year choice (a range leaves them out)."""

        return self._counts is not None and self._counts.unknown > 0

    def set_counts(self, counts: YearCounts | None) -> None:
        self._counts = counts
        self._show_state()

    def set_range(self, chosen: YearRange | None) -> None:
        """Show ``chosen`` (None: every year), as the section decided it."""

        self._range = chosen
        self._pause.stop()
        self._show_state()

    def set_applies(
        self,
        applies: bool,
        reason: str = "",
        *,
        hidden: bool = False,
        quiet: bool = False,
    ) -> None:
        """Whether the shown view follows the range, else why not. 0.8.64 (review T1016h):
        ``hidden``: the range itself is hidden while it can't apply (Played in while the plays
        can't be read), so no year stays chosen on screen; only the reason shows. Review
        T1016i: ``quiet``, the reason stays in the tooltip and for screen readers but isn't
        written under the range (the chart shown says it already). A year still being typed is
        dropped when the range stops applying: resetting the boxes is never a range."""

        if not applies:
            self._pause.stop()
        self._reason = "" if applies else reason
        self._hidden = hidden and not applies
        self._quiet = quiet and not applies
        self._show_state()

    @property
    def hidden(self) -> bool:
        return self._hidden

    @property
    def applies(self) -> bool:
        return not self._reason

    def _show_state(self) -> None:
        bounds = self.bounds()
        applies = not self._reason and bounds is not None
        parts: tuple[QWidget, ...] = (
            self.start_box,
            self.end_box,
            self.strip,
            self.dash,
            self.caption,
        )
        for part in parts:
            part.setEnabled(applies)
        self.all_button.setEnabled(applies and self._range is not None)
        for part in (
            self.start_box,
            self.end_box,
            self.strip,
            self.dash,
            self.all_button,
        ):
            part.setVisible(not self._hidden)
        tip = self._reason or ""
        for holder in (self, self.caption, self.strip):
            holder.setToolTip(tip)
        for described in (self.start_box, self.end_box, self.strip):
            described.setAccessibleDescription(self._reason)
        self._filling = True
        try:
            low, high = bounds if bounds is not None else (1800, 2100)
            first, last = self._range if self._range is not None else (low, high)
            first, last = max(low, min(first, high)), min(high, max(last, low))
            self.start_box.setRange(low, last)
            self.end_box.setRange(first, high)
            self.start_box.setValue(first)
            self.end_box.setValue(last)
            counts = self._counts
            self.strip.set_counts(counts.years if counts else (), low, high)
            if self._reason:
                # 0.8.64 (review T1016g): the strip's description keeps why the range doesn't
                # apply (its counts would say "No years to show" instead).
                self.strip.setAccessibleDescription(self._reason)
            self.strip.set_window(first, last)
        finally:
            self._filling = False
        self._show_note()

    def _show_note(self) -> None:
        counts = self._counts
        parts: list[str] = []
        if self._reason:
            parts.append(self._reason)
        elif counts is not None:
            if counts.filter_note:
                parts.append(counts.filter_note)
            if self._range is not None:
                first, last = self._range
                inside = counts.tracks_in(first, last)
                years = (
                    msg.GTIME_SPAN(first=str(first), last=str(last))
                    if first != last
                    else str(first)
                )
                parts.append(f"{years}: {counted_text(inside, 'tracks')}.")
                if counts.unknown:
                    basis = _BASIS_NAMES.get(counts.basis, msg.GTIME_FALLBACK_YEAR)
                    parts.append(msg.GTIME_MISSING(n=counts.unknown, basis=basis()))
        self.note.setText(" ".join(parts))
        self.note.setVisible(bool(parts) and not self._quiet)

    # -- edits -----------------------------------------------------------------------------------
    def _strip_changing(self, first: int, last: int) -> None:
        self._filling = True
        try:
            self.start_box.setRange(self.start_box.minimum(), last)
            self.end_box.setRange(first, self.end_box.maximum())
            self.start_box.setValue(first)
            self.end_box.setValue(last)
        finally:
            self._filling = False

    def _strip_edited(self, first: int, last: int) -> None:
        self._emit(first, last)

    def _typed(self) -> None:
        if not self._filling:
            self._pause.start()

    def _apply_typed(self) -> None:
        if self._reason:
            return  # 0.8.64 (review T1016i): the range doesn't apply now: nothing typed lands
        self._emit(self.start_box.value(), self.end_box.value())

    def apply_now(self) -> None:
        """Apply a year typed but still waiting (tests, and leaving the bar)."""

        if self._pause.isActive():
            self._pause.stop()
            self._apply_typed()

    def _emit(self, first: int, last: int) -> None:
        bounds = self.bounds()
        if bounds is None:
            return
        first, last = min(first, last), max(first, last)
        chosen: YearRange | None = (first, last)
        if first <= bounds[0] and last >= bounds[1] and not self.has_undated():
            chosen = None  # every year the strip has (and no track without a year)
        if chosen != self._range:
            self.range_edited.emit(chosen)

    def _pressed(self, point: QPoint) -> None:
        if self._reason:
            QToolTip.showText(point, self._reason, self)
            self.blocked.emit(self._reason)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._reason and event.button() == Qt.MouseButton.LeftButton:
            self._pressed(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)


__all__ = [
    "BASIS_WORDS",
    "TALL_YEAR_LIMIT",
    "YearHandle",
    "YearRangeBar",
    "YearStrip",
    "bar_reference",
]
