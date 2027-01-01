"""The three switches of the Playlists page: Remove repeats, Shuffle and Spread (0.9.11).

The panel asks nothing and changes nothing: ``switches`` is what it says now, ``changed`` tells
the page. What an order reaches comes from the page (``show_result``) and is worded from the order
itself, never from what was wanted.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from secrets import randbits
from typing import cast

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.playlist_contract import SPREAD_BY, SpreadBy
from beatneat.domain.playlist_arrange import DEFAULT_STRENGTH
from beatneat.ui import review_messages as words
from beatneat.ui.genres_time_style import tokens_of
from beatneat.ui.playlist_arrange_model import ARTIST, FIELDS, ShownPlaylist, Switches
from beatneat.ui.playlist_builder_parts import note


class ToggleSwitch(QCheckBox):
    """A check box that looks like a switch. The knob's side, not only the colour, says whether it
    is on; keys and screen readers find the check box they know."""

    _TRACK = QSize(38, 22)

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setProperty("typeStyle", "bodyStrong")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        metrics = self.fontMetrics()
        return QSize(
            self._TRACK.width() + 14 + metrics.horizontalAdvance(self.text()),
            max(30, self._TRACK.height() + 6, metrics.height() + 8),
        )

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def hitButton(self, pos: QPoint) -> bool:
        return self.rect().contains(pos)

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        width, height = self._TRACK.width(), self._TRACK.height()
        track = QRectF(2.5, (self.height() - height) / 2, width - 1, height - 1)
        on = self.isChecked()
        painter.setPen(QPen(QColor(tokens["accent" if on else "text2"]), 1.2))
        painter.setBrush(QColor(tokens["accent" if on else "surface"]))
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        size = track.height() - (6 if on else 8)
        left = track.right() - size - 3 if on else track.left() + 4
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens["accent_ink" if on else "text2"]))
        painter.drawEllipse(QRectF(left, track.center().y() - size / 2, size, size))
        painter.setPen(QColor(tokens["text"]))
        rest = self.rect().adjusted(width + 12, 0, 0, 0)
        painter.drawText(rest, Qt.AlignmentFlag.AlignVCenter, self.text())
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)


class _Strength(QSlider):
    """The slider in the app's colours. It is quiet while Spread is off."""

    def __init__(self) -> None:
        super().__init__(Qt.Orientation.Horizontal)
        self.active = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active(self, active: bool) -> None:
        self.active = active
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        tokens = tokens_of(self)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.45)
        length = self.style().pixelMetric(QStyle.PixelMetric.PM_SliderLength, None, self)
        place = QStyle.sliderPositionFromValue(
            self.minimum(), self.maximum(), self.value(), self.width() - length
        )
        middle, x = self.height() / 2, place + length / 2
        line = QRectF(length / 2, middle - 2, self.width() - length, 4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens["line_strong"]))
        painter.drawRoundedRect(line, 2, 2)
        strong = tokens["accent" if self.active else "text2"]
        painter.setBrush(QColor(strong))
        painter.drawRoundedRect(QRectF(line.left(), line.top(), x - line.left(), 4), 2, 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(tokens["focus"]), 2))
            painter.drawEllipse(QPointF(x, middle), 11, 11)
        painter.setPen(QPen(QColor(strong), 2))
        painter.setBrush(QColor(tokens["surface"]))
        painter.drawEllipse(QPointF(x, middle), 7, 7)


class _Line(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(1)

    def paintEvent(self, _event: QPaintEvent) -> None:
        QPainter(self).fillRect(self.rect(), QColor(tokens_of(self)["line"]))


def reach_words(playlists: Sequence[ShownPlaylist], field: SpreadBy) -> str:
    """What the order on screen reaches, and the most that is possible with its songs. How much
    is possible around songs that are kept in place is not known, so that isn't said."""

    if len(playlists) != 1:
        return ""
    after = playlists[0].after
    artist = field == ARTIST
    if after.between is None:
        seen: set[str] = set()
        songs = playlists[0].playlist.songs
        for place in playlists[0].arranged.order:
            song = songs[place]
            names = set(song.also)
            if song.group:
                names.add(song.group)
            if not names.isdisjoint(seen):
                return words.LISTS_GUESTS()
            seen.update(names)
        return words.LISTS_ALL_DIFFERENT()
    if after.largest is not None and after.largest_songs * 2 > after.songs + 1:
        return words.LISTS_MAJORITY(name=after.largest, n=after.largest_songs)
    if after.between:
        reaches = words.LISTS_APART_ARTIST if artist else words.LISTS_APART_OTHER
        lines = [reaches(n=after.between)]
    else:
        lines = [(words.LISTS_BESIDE_ARTIST if artist else words.LISTS_BESIDE_OTHER)()]
    if after.possible is not None:
        kept = playlists[0].playlist.pins and after.between < after.possible
        most = words.LISTS_POSSIBLE_KEPT if kept else words.LISTS_POSSIBLE
        lines.append(most(n=after.possible))
    return " ".join(lines)


class SwitchPanel(QFrame):
    """What is arranged, and the three switches."""

    changed = Signal()
    # Another artist, album, genre, decade or mood: the facts of the songs must be read again.
    field_changed = Signal()
    others_wanted = Signal()

    def __init__(self, seed: Callable[[], int] = lambda: randbits(32)) -> None:
        super().__init__()
        self.setObjectName("toolPageWhy")
        self._new_seed = seed
        self._seed = seed()
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(8)
        named = QVBoxLayout()
        named.setSpacing(2)
        self.name = QLabel()
        self.name.setProperty("typeStyle", "bodyStrong")
        self.name.setTextFormat(Qt.TextFormat.PlainText)
        self.name.setWordWrap(True)
        named.addWidget(self.name)
        self.about = note()
        named.addWidget(self.about)
        top.addLayout(named, 1)
        self.others = QPushButton(words.LISTS_OTHERS())
        self.others.setObjectName("playlistChooseOthers")
        self.others.setProperty("actionIcon", "none")
        self.others.clicked.connect(self.others_wanted)
        top.addWidget(self.others, 0, Qt.AlignmentFlag.AlignTop)
        column.addLayout(top)

        self.repeats = ToggleSwitch(words.LISTS_REPEATS())
        self.repeats_count = note()
        self.repeats_count.setWordWrap(True)
        column.addWidget(_Line())
        column.addLayout(
            _switch(self.repeats, self.repeats_count, _under(words.LISTS_REPEATS_NOTE()))
        )

        self.shuffle = ToggleSwitch(words.LISTS_SHUFFLE())
        self.again = QPushButton(words.LISTS_SHUFFLE_AGAIN())
        self.again.setObjectName("playlistShuffleAgain")
        self.again.setProperty("actionIcon", "none")
        self.again.clicked.connect(self._shuffle_again)
        self.again.hide()
        column.addWidget(_Line())
        column.addLayout(_switch(self.shuffle, self.again, _under(words.LISTS_SHUFFLE_NOTE())))

        self.spread = ToggleSwitch(words.LISTS_SPREAD())
        self.field = QComboBox()
        self.field.setObjectName("playlistSpreadBy")
        self.field.setAccessibleName(words.LISTS_SPREAD_BY())
        for value in SPREAD_BY:
            self.field.addItem(FIELDS[value](), value)
        self.field.currentIndexChanged.connect(lambda _index: self._field_chosen())
        column.addWidget(_Line())
        self.strength = _Strength()
        self.strength.setObjectName("playlistSpreadStrength")
        self.strength.setAccessibleName(words.LISTS_STRENGTH())
        self.strength.setRange(0, 100)
        self.strength.setSingleStep(5)
        self.strength.setPageStep(10)
        self.strength.setMinimumHeight(26)
        self.strength.setValue(DEFAULT_STRENGTH)
        ends = QGridLayout()
        ends.setContentsMargins(50, 0, 0, 0)
        ends.setVerticalSpacing(2)
        self.spread_note = note(words.LISTS_SPREAD_NOTE_ARTIST())
        ends.addWidget(self.spread_note, 0, 0, 1, 2)
        ends.addWidget(self.strength, 1, 0, 1, 2)
        near = note(words.LISTS_STRENGTH_NEAR())
        self.far = note(words.LISTS_STRENGTH_FAR())
        self.far.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        ends.addWidget(near, 2, 0)
        ends.addWidget(self.far, 2, 1)
        column.addLayout(_switch(self.spread, self.field, ends))
        self.reach = _under("")
        self.reach.setObjectName("toolPageWhyText")
        column.addWidget(self.reach)
        column.addWidget(_Line())
        column.addWidget(note(words.LISTS_ORDER_NOTE()))
        column.addStretch(1)

        for switch in (self.repeats, self.shuffle, self.spread):
            switch.toggled.connect(self._switched)
        self.strength.valueChanged.connect(self._moved)
        self._follow()

    # What it says ---------------------------------------------------------------------------------
    @property
    def spread_by(self) -> SpreadBy:
        return cast("SpreadBy", self.field.currentData())

    @property
    def switches(self) -> Switches:
        return Switches(
            self.repeats.isChecked(),
            self.shuffle.isChecked(),
            self.spread.isChecked(),
            self.spread_by,
            self.strength.value(),
            self._seed,
        )

    def show_field(self, field: SpreadBy) -> None:
        """Choose a field without asking for its facts."""

        self.field.blockSignals(True)
        self.field.setCurrentIndex(self.field.findData(field))
        self.field.blockSignals(False)
        self._name_field()

    def _field_chosen(self) -> None:
        self._name_field()
        self.field_changed.emit()

    def _name_field(self) -> None:
        artist = self.spread_by == ARTIST
        text = words.LISTS_SPREAD_NOTE_ARTIST if artist else words.LISTS_SPREAD_NOTE_OTHER
        self.spread_note.setText(text())

    def turn_on_spread(self) -> None:
        """Choosing what to spread by is asking for Spread; the page follows by itself."""

        self.spread.blockSignals(True)
        self.spread.setChecked(True)
        self.spread.blockSignals(False)
        self._follow()

    def switch_off(self) -> None:
        """After a change: the same switches would move the songs once more."""

        for switch in (self.repeats, self.shuffle, self.spread):
            switch.blockSignals(True)
            switch.setChecked(False)
            switch.blockSignals(False)
        self._seed = self._new_seed()
        self._follow()

    def _switched(self, _on: bool) -> None:
        self._follow()
        self.changed.emit()

    def _moved(self, _value: int) -> None:
        # Moving the slider is asking for Spread.
        if self.spread.isChecked():
            self.changed.emit()
        else:
            self.spread.setChecked(True)

    def _shuffle_again(self) -> None:
        self._seed = self._new_seed()
        self.changed.emit()

    def _follow(self) -> None:
        self.again.setVisible(self.shuffle.isChecked())
        self.strength.set_active(self.spread.isChecked())
        self.reach.setVisible(self.spread.isChecked() and bool(self.reach.text()))

    # What the page tells it -----------------------------------------------------------------------
    def show_playlists(self, name: str, about: str) -> None:
        self.name.setText(name)
        self.about.setText(about)

    def show_result(self, playlists: Sequence[ShownPlaylist]) -> None:
        repeats = sum(item.repeats for item in playlists)
        kept = sum(item.repeats_kept for item in playlists)
        self.repeats_count.setText(
            words.LISTS_REPEATS_COUNT(n=repeats)
            if repeats
            else words.LISTS_REPEATS_KEPT(n=kept)
            if kept
            else words.LISTS_REPEATS_NONE()
        )
        limited = any(item.playlist.pins for item in playlists)
        self.far.setText(words.LISTS_STRENGTH_KEPT() if limited else words.LISTS_STRENGTH_FAR())
        text = reach_words(playlists, self.spread_by)
        self.reach.setText(text)
        self.strength.setAccessibleDescription(text)
        self._follow()

    def clear_result(self) -> None:
        self.far.setText(words.LISTS_STRENGTH_FAR())
        self.repeats_count.clear()
        self.reach.clear()
        self._follow()

    def set_ready(self, ready: bool) -> None:
        for part in (self.repeats, self.shuffle, self.again, self.spread, self.strength):
            part.setEnabled(ready)
        self.field.setEnabled(ready)


def _under(text: str) -> QLabel:
    """A note under a switch, in line with the switch's words."""

    label = note(text)
    label.setContentsMargins(50, 0, 0, 0)
    return label


def _switch(switch: QWidget, other: QWidget, below: QWidget | QLayout) -> QVBoxLayout:
    """A switch with what stands beside it and its note close below."""

    part, row = QVBoxLayout(), QHBoxLayout()
    part.setSpacing(2)
    row.setSpacing(8)
    row.addWidget(switch)
    row.addStretch(1)
    row.addWidget(other)
    part.addLayout(row)
    if isinstance(below, QWidget):
        part.addWidget(below)
    else:
        part.addLayout(below)
    return part


__all__ = ["SwitchPanel", "ToggleSwitch", "reach_words"]
