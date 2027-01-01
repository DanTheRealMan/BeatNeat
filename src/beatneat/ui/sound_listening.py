"""Listen to a song before and after the Sound workshop (0.9.11).

:class:`SoundListening` plays one sample: before, after, or only the difference. A change between
them goes on at the same moment of the music. Both play equally loud, and the widget says by how
much the louder one was turned down; without that it says how much louder one of them plays.

Keys anywhere in it: 1, 2 and 3 choose what is heard, Space plays and pauses, and the arrow keys
move in the picture. A page may pass its own keys on with :meth:`SoundListening.take_key`.
It shows and plays what it is given; the page makes the sample (``application/sound_samples.py``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Final, Protocol

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractSlider,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.sound_samples import TypicalSong, Why
from beatneat.domain.sound_sample import GAP_SECONDS, Heard, SoundSample
from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as words
from beatneat.ui.documentation_rendering import theme_tokens
from beatneat.ui.playback_controller import SamplePlay
from beatneat.ui.segmented_choice import SegmentedChoice
from beatneat.ui.widget_paint import widget_painter
from beatneat.ui.wrapping_check_box import WrappingCheckBox
from beatneat.ui.wrapping_row import WrappingRowLayout

_FOLLOW_MILLISECONDS: Final = 50
# So long each of the two has to be heard before a song counts as heard.
_HEARD_SECONDS: Final = 1.0
_STEPS_A_SECOND: Final = 10
_HEIGHT: Final = 132
_MARGIN: Final = 2.0
_LABEL_HEIGHT: Final = 20.0
_QUIETEST_DB: Final = -60.0
_COLUMN: Final = 5
_BAR: Final = 3.0
# Less than this is no difference that anybody hears.
_NO_CHANGE_DB: Final = 0.5
_INAUDIBLE_DB: Final = -70.0

_ACTIVE: Final = frozenset({"loading", "playing", "paused"})
_KEYS: Final = {
    Qt.Key.Key_1: Heard.BEFORE,
    Qt.Key.Key_2: Heard.AFTER,
    Qt.Key.Key_3: Heard.DIFFERENCE,
}
_NAMES: Final = {
    Heard.BEFORE: words.LISTEN_BEFORE,
    Heard.AFTER: words.LISTEN_AFTER,
    Heard.DIFFERENCE: words.LISTEN_DIFFERENCE,
}
_WHY: Final[dict[Why, tuple[Message, Message]]] = {
    Why.LOUDEST: (words.LISTEN_WHY_LOUDEST, words.LISTEN_WHY_LOUD),
    Why.QUIETEST: (words.LISTEN_WHY_QUIETEST, words.LISTEN_WHY_QUIET),
    Why.WIDEST_RANGE: (words.LISTEN_WHY_WIDEST, words.LISTEN_WHY_WIDE),
    Why.HIGHEST_PEAKS: (words.LISTEN_WHY_HIGHEST, words.LISTEN_WHY_HIGH),
    Why.LONGEST_SILENCE: (words.LISTEN_WHY_LONGEST, words.LISTEN_WHY_LONG),
    Why.WIDEST_STEREO: (words.LISTEN_WHY_STEREO, words.LISTEN_WHY_WIDE_STEREO),
    Why.BEST_SOURCE: (words.LISTEN_WHY_BEST, words.LISTEN_WHY_GOOD),
    Why.MOST_CHANGED: (words.LISTEN_WHY_MOST, words.LISTEN_WHY_MUCH),
    Why.WORST_SOURCE: (words.LISTEN_WHY_WORST, words.LISTEN_WHY_BAD),
    Why.ORDINARY: (words.LISTEN_WHY_ORDINARY, words.LISTEN_WHY_ORDINARY),
    Why.FROM_THE_LIST: (words.LISTEN_WHY_LIST, words.LISTEN_WHY_LIST),
}


def why_words(chosen: TypicalSong) -> str:
    """Why a song is one of the five: only the first of its kind is "the loudest"."""

    first, next_ones = _WHY[chosen.why]
    return first() if chosen.place == 1 else next_ones()


class SamplePlayer(Protocol):
    """What the widget needs of ``DesktopPlaybackController``."""

    def play_sample(self, path: Path, title: str, start_seconds: float, seconds: float) -> None: ...

    def move_sample(
        self, path: Path, *, by_seconds: float = 0.0, to_seconds: float | None = None
    ) -> bool: ...

    def pause_sample(self, path: Path, *, pause: bool = True) -> bool: ...

    def sample_state(self, path: Path) -> SamplePlay | None: ...

    def stop(self) -> None: ...


class SoundListening(QWidget):
    """One song before and after. ``heard`` comes once for a sample, when a person has listened to
    before and to after."""

    heard = Signal()

    def __init__(self, player: SamplePlayer, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._player = player
        self._sample: SoundSample | None = None
        self._title = self._artist = ""
        self._song_seconds: float | None = None
        self._which = Heard.BEFORE
        self._moment = 0.0
        self._playing = False
        self._listened = dict.fromkeys((Heard.BEFORE, Heard.AFTER), 0.0)
        self.setObjectName("soundListening")
        self.setAccessibleName(words.LISTEN_NAME())
        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(_FOLLOW_MILLISECONDS)
        self._timer.timeout.connect(self._follow)
        self.show_message(words.LISTEN_EMPTY())

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.title = _label("heading")
        self.place = _label("caption")
        layout.addWidget(self.title)
        layout.addWidget(self.place)
        self.picture = SoundPicture()
        self.picture.went.connect(self._go_to)
        layout.addWidget(self.picture)
        row = WrappingRowLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.play_button = QPushButton()
        self.play_button.setObjectName("soundListeningPlay")
        self.play_button.setAutoDefault(False)
        self.play_button.setToolTip(words.LISTEN_SPACE())
        self.play_button.clicked.connect(self.play_or_pause)
        row.addWidget(self.play_button)
        self.choice = SegmentedChoice(
            words.LISTEN_WHICH(),
            [
                (which.value, words.LISTEN_WITH_KEY(name=_NAMES[which](), key=str(number)))
                for number, which in enumerate(_KEYS.values(), 1)
            ],
        )
        for number, which in enumerate(_KEYS.values(), 1):
            button = self.choice.buttons[which.value]
            button.setProperty("large", True)
            button.setAccessibleName(_NAMES[which]())
            button.setToolTip(words.LISTEN_KEY(key=str(number)))
            button.setAccessibleDescription(words.LISTEN_KEY(key=str(number)))
        self.choice.chosen.connect(lambda value: self.hear(Heard(value)))
        row.addWidget(self.choice)
        layout.addLayout(row)
        self.equal = WrappingCheckBox(words.LISTEN_EQUAL())
        self.equal.setObjectName("soundListeningEqual")
        self.equal.setChecked(True)
        self.equal.setToolTip(words.LISTEN_EQUAL_TIP())
        self.equal.toggled.connect(self._equal_changed)
        layout.addWidget(self.equal)
        self.level = _label("caption")
        self.facts = _label("caption")
        self.note = _label("caption")
        for line in (self.level, self.facts, self.note):
            layout.addWidget(line)
        layout.addStretch(1)
        self._show_play_button()

    # -- what it shows -----------------------------------------------------------------------

    @property
    def sample(self) -> SoundSample | None:
        return self._sample

    @property
    def which(self) -> Heard:
        return self._which

    @property
    def equally_loud(self) -> bool:
        return self.equal.isChecked()

    def show_message(self, text: str, *, title: str = "", artist: str = "") -> None:
        """Words in place of a sample: none yet, or why there is none."""

        self.stop()
        self._sample = None
        self.title.setText(title)
        self.place.setText(artist)
        self.title.setVisible(bool(title))
        self.place.setVisible(bool(artist))
        self.picture.show_message(text)
        for part in (self.level, self.facts, self.note, self.equal):
            part.hide()
        self._allow_playing(False)

    def _allow_playing(self, on: bool) -> None:
        """Without a sample there is nothing to play: these buttons would only stand in the way of
        the one that makes it."""

        for part in (self.play_button, self.choice):
            part.setEnabled(on)
            part.setVisible(on)

    def show_making(self, title: str, artist: str = "", *, seconds: int = 30) -> None:
        self.show_message(words.LISTEN_MAKING(seconds=seconds), title=title, artist=artist)

    def show_sample(
        self,
        sample: SoundSample,
        title: str,
        artist: str = "",
        *,
        song_seconds: float | None = None,
    ) -> None:
        """Show a sample. Nothing plays by itself; what was heard last stays chosen."""

        self.stop()
        self._sample, self._title, self._moment = sample, title, 0.0
        self._artist, self._song_seconds = artist, song_seconds
        self._listened = dict.fromkeys(self._listened, 0.0)
        self.title.setText(title)
        self.title.show()
        self._allow_playing(True)
        self.equal.setVisible(sample.turned_down is not None or not sample.can_be_equal)
        self.equal.setEnabled(sample.can_be_equal)
        self.picture.show_sample(sample)
        self.facts.setText(" · ".join(_facts(sample)))
        self.facts.show()
        self._describe()

    def _describe(self) -> None:
        """Say what is heard now, and how loud it is beside the other."""

        sample = self._sample
        if sample is None:
            return
        fair = self.equally_loud
        self.picture.show_as(self._which, sample, equally_loud=fair)
        level = _level_words(sample, equally_loud=fair)
        self.level.setText(level)
        self.level.show()
        # A screen reader says how loud they are beside each other with the box and the buttons.
        self.equal.setAccessibleDescription(level)
        self.choice.buttons[Heard.AFTER.value].setAccessibleDescription(level)
        only = self._which is Heard.DIFFERENCE
        self.note.setText(_difference_words(sample) if only else "")
        self.note.setVisible(only)
        self._show_place()

    def _show_place(self) -> None:
        sample = self._sample
        if sample is None:
            return
        here = clock(sample.begins_at_seconds + self._moment)
        whole = self._song_seconds
        where = here if whole is None else words.LISTEN_WHERE(here=here, whole=clock(whole))
        self.place.setText(" · ".join(filter(None, (self._artist, where))))
        self.place.show()
        self.picture.move_to(self._moment)

    def _show_play_button(self) -> None:
        label = words.LISTEN_PAUSE() if self._playing else words.LISTEN_PLAY()
        self.play_button.setProperty("actionIcon", "pause" if self._playing else "play")
        self.play_button.setText(label)
        self.play_button.setAccessibleName(label)

    # -- playing -----------------------------------------------------------------------------

    def hear(self, which: Heard) -> None:
        """Play before, after or the difference, at the same moment as what plays now."""

        self.choice.set_value(which.value)
        sample = self._sample
        if sample is None:
            return
        old, self._which = self._start(), which
        self._describe()
        self._go_on(self._start() - old)

    def play_or_pause(self) -> None:
        sample = self._sample
        if sample is None:
            return
        if self._playing and self._player.pause_sample(sample.path):
            self._set_playing(False)
        else:
            self._go_on(0.0)

    def stop(self) -> None:
        """Stop the sample, before its file goes away."""

        state = None if self._sample is None else self._player.sample_state(self._sample.path)
        if state is not None and state.state in _ACTIVE:
            self._player.stop()
        self._set_playing(False)
        self._timer.stop()

    def _start(self) -> float:
        sample = self._sample
        if sample is None:
            return 0.0
        return sample.start_seconds(self._which, equally_loud=self.equally_loud)

    def _go_on(self, by_seconds: float) -> None:
        """Let the sample play: moved, awake again, or from the place where it stands."""

        sample = self._sample
        if sample is None:
            return
        state = self._player.sample_state(sample.path)
        alive = state is not None and state.state in {"playing", "paused"}
        if alive and by_seconds:
            alive = self._player.move_sample(sample.path, by_seconds=by_seconds)
        if alive and state is not None and state.state == "paused":
            alive = self._player.pause_sample(sample.path, pause=False)
        if not alive:
            if self._moment > sample.seconds - 1:
                self._moment = 0.0
            self._player.play_sample(
                sample.path,
                self._title,
                self._start() + self._moment,
                sample.seconds - self._moment,
            )
        self._set_playing(True)
        self._timer.start()

    def _go_to(self, seconds: float) -> None:
        """A person went to another place of the song."""

        sample = self._sample
        if sample is None:
            return
        self._moment = min(max(0.0, seconds), sample.seconds)
        self._player.move_sample(sample.path, to_seconds=self._start() + self._moment)
        self._show_place()

    def _equal_changed(self, fair: bool) -> None:
        sample = self._sample
        if sample is None:
            return
        by = sample.start_seconds(self._which, equally_loud=fair) - sample.start_seconds(
            self._which, equally_loud=not fair
        )
        if by:
            self._player.move_sample(sample.path, by_seconds=by)
        self._describe()

    def _set_playing(self, playing: bool) -> None:
        if playing != self._playing:
            self._playing = playing
            self._show_play_button()

    def _follow(self) -> None:
        """Move the line in the picture with the music."""

        sample = self._sample
        state = None if sample is None else self._player.sample_state(sample.path)
        if sample is None or state is None or state.state not in _ACTIVE:
            self._timer.stop()
            self._set_playing(False)
            if sample is not None and state is not None and state.state == "finished":
                self._count(self._which, sample.seconds - self._moment)
                self._moment = 0.0
                self._show_place()
            elif state is not None and state.state == "error":
                self.note.setText(state.message)
                self.note.show()
            return
        self._set_playing(state.state != "paused")
        if state.state == "loading":
            return
        # Every stretch of the file has the same moments. A player counts in milliseconds.
        moment = (state.position_seconds + 0.002) % (sample.seconds + GAP_SECONDS)
        moment = min(moment, sample.seconds)
        if self._playing:
            self._count(self._which, moment - self._moment)
        self._moment = moment
        self._show_place()

    def _count(self, which: Heard, seconds: float) -> None:
        if which not in self._listened or not 0 < seconds <= _HEARD_SECONDS:
            return
        before = min(self._listened.values())
        self._listened[which] += seconds
        if before < _HEARD_SECONDS <= min(self._listened.values()):
            self.heard.emit()

    # -- keys --------------------------------------------------------------------------------

    def take_key(self, event: QKeyEvent) -> bool:
        """Do what a key means here; whether it meant something."""

        if self._sample is None or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            return False
        key = Qt.Key(event.key())
        if key in _KEYS:
            if not event.isAutoRepeat():
                self.hear(_KEYS[key])
        elif key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self.play_or_pause()
        else:
            return False
        event.accept()
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self.take_key(event):
            super().keyPressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        """A page that is left doesn't go on playing; a window made small does."""

        if not event.spontaneous():
            self.stop()
        super().hideEvent(event)


class SoundPicture(QAbstractSlider):
    """Before and after as one picture, with a line at the moment that plays. ``went`` gives the
    place in seconds of the sample where a person wants to go."""

    went = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._message = ""
        self._levels: dict[Heard, Sequence[float]] = {}
        self._gains: dict[Heard, float] = {}
        self._which = Heard.BEFORE
        self._begins_at, self._seconds, self._moment = 0.0, 0.0, 0.0
        self.setObjectName("soundListeningPicture")
        self.setAccessibleName(words.LISTEN_PICTURE())
        self.setOrientation(Qt.Orientation.Horizontal)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(_HEIGHT)
        self.setSingleStep(_STEPS_A_SECOND)
        self.setPageStep(5 * _STEPS_A_SECOND)
        self.valueChanged.connect(self._moved)

    @property
    def message(self) -> str:
        return self._message

    @property
    def moment(self) -> float:
        return self._moment

    def show_message(self, text: str) -> None:
        self._message, self._levels = text, {}
        self.setAccessibleDescription(text)
        self.setToolTip("")
        self.unsetCursor()
        self.setEnabled(False)
        self.update()

    def show_sample(self, sample: SoundSample) -> None:
        self._message = ""
        self._begins_at, self._seconds = sample.begins_at_seconds, sample.seconds
        self._levels = {
            Heard.BEFORE: sample.before_levels,
            Heard.AFTER: sample.after_levels,
            Heard.DIFFERENCE: sample.difference_levels,
        }
        with QSignalBlocker(self):
            self.setRange(0, round(sample.seconds * _STEPS_A_SECOND))
        self.setToolTip(words.LISTEN_PICTURE_TIP())
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setEnabled(True)

    def show_as(self, which: Heard, sample: SoundSample, *, equally_loud: bool) -> None:
        """Draw what is heard strongest, and both as loud as they play."""

        self._which = which
        self._gains = {
            heard: sample.gain_db(heard, equally_loud=equally_loud or which is Heard.DIFFERENCE)
            for heard in (Heard.BEFORE, Heard.AFTER)
        }
        self.update()

    def move_to(self, seconds: float) -> None:
        """Follow the music. The slider's own value stays, or a screen reader would read out
        every step of it."""

        if self._x(seconds) != self._x(self._moment):
            self.update()
        self._moment = seconds

    def _moved(self, value: int) -> None:
        self._moment = value / _STEPS_A_SECOND
        self.setAccessibleDescription(clock(self._begins_at + self._moment))
        self.update()
        self.went.emit(self._moment)

    # -- keys and the mouse ------------------------------------------------------------------

    def keyPressEvent(self, event: QKeyEvent) -> None:
        step = {
            Qt.Key.Key_Left: -self.singleStep(),
            Qt.Key.Key_Right: self.singleStep(),
            Qt.Key.Key_PageDown: self.pageStep(),
            Qt.Key.Key_PageUp: -self.pageStep(),
            Qt.Key.Key_Home: -self.maximum(),
            Qt.Key.Key_End: self.maximum(),
        }.get(Qt.Key(event.key()))
        if step is None or not self._levels:
            event.ignore()
            return
        self._go(round(self._moment * _STEPS_A_SECOND) + step)
        event.accept()

    def _go(self, value: int) -> None:
        """Set the value also when it is the one from before the music went on."""

        with QSignalBlocker(self):
            self.setValue(value)
        self._moved(self.value())

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()  # it scrolls the page

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._levels:
            share = (event.position().x() - _MARGIN) / max(1.0, self.width() - 2 * _MARGIN)
            self._go(round(min(1.0, max(0.0, share)) * self.maximum()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        event.accept()

    def focusInEvent(self, event: QFocusEvent) -> None:
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event: QFocusEvent) -> None:
        super().focusOutEvent(event)
        self.update()

    # -- painting ----------------------------------------------------------------------------

    def sizeHint(self) -> QSize:
        return QSize(480, _HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return QSize(160, _HEIGHT)

    def _x(self, seconds: float) -> int:
        share = seconds / self._seconds if self._seconds else 0.0
        return round(_MARGIN + min(1.0, max(0.0, share)) * (self.width() - 2 * _MARGIN))

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        with widget_painter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            tokens = theme_tokens(self)
            wave = QRectF(
                _MARGIN, _MARGIN, self.width() - 2 * _MARGIN, _HEIGHT - _LABEL_HEIGHT - _MARGIN
            )
            frame = QPainterPath()
            frame.addRoundedRect(wave, 6, 6)
            painter.fillPath(frame, QColor(tokens["sunk"]))
            if self._levels:
                self._paint_sound(painter, wave, tokens)
                self._paint_labels(painter, tokens)
                painter.setPen(QPen(QColor(tokens["text"]), 2))
                x = float(self._x(self._moment))
                painter.drawLine(QPointF(x, wave.top()), QPointF(x, wave.bottom()))
            else:
                painter.setPen(QColor(tokens["text2"]))
                painter.drawText(
                    wave.adjusted(12, 0, -12, 0),
                    int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                    self._message,
                )
            painter.setBrush(Qt.BrushStyle.NoBrush)
            border = tokens["focus"] if self.hasFocus() else tokens["line"]
            painter.setPen(QPen(QColor(border), 2 if self.hasFocus() else 1))
            painter.drawPath(frame)

    def _paint_sound(self, painter: QPainter, wave: QRectF, tokens: dict[str, str]) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        middle, columns = wave.center().y(), max(1, int(wave.width()) // _COLUMN)
        if self._which is Heard.DIFFERENCE:
            drawn = [(Heard.BEFORE, "text2", 60), (Heard.DIFFERENCE, "accent", 255)]
        else:
            faint = {self._which: 255}
            drawn = [
                (Heard.BEFORE, "text2", faint.get(Heard.BEFORE, 110)),
                (Heard.AFTER, "accent", faint.get(Heard.AFTER, 110)),
            ]
        for column in range(columns):
            bars = []
            for heard, token, strength in drawn:
                levels = self._levels[heard]
                first = column * len(levels) // columns
                last = max(first + 1, (column + 1) * len(levels) // columns)
                level = max(levels[first:last], default=_QUIETEST_DB)
                share = max(0.0, 1.0 - (level + self._gains.get(heard, 0.0)) / _QUIETEST_DB)
                reach = min(1.0, share) ** 1.3 * (wave.height() / 2 - 6)
                colour = QColor(tokens[token])
                colour.setAlpha(strength)
                bars.append((reach, colour))
            x = wave.left() + column * _COLUMN + (_COLUMN - _BAR) / 2
            # The taller one behind the other, so that both are seen.
            for reach, colour in sorted(bars, key=lambda bar: -bar[0]):
                if reach >= 0.5:
                    painter.setBrush(colour)
                    painter.drawRoundedRect(
                        QRectF(x, middle - reach, _BAR, 2 * reach), _BAR / 2, _BAR / 2
                    )

    def _paint_labels(self, painter: QPainter, tokens: dict[str, str]) -> None:
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() * 0.85))
        painter.setFont(font)
        metrics, bottom = painter.fontMetrics(), self.height() - 1.0
        row = QRectF(_MARGIN, bottom - _LABEL_HEIGHT, self.width() - 2 * _MARGIN, _LABEL_HEIGHT)
        painter.setPen(QColor(tokens["text2"]))
        aligned = Qt.AlignmentFlag.AlignBottom
        left, right = clock(self._begins_at), clock(self._begins_at + self._seconds)
        painter.drawText(row, int(aligned | Qt.AlignmentFlag.AlignLeft), left)
        painter.drawText(row, int(aligned | Qt.AlignmentFlag.AlignRight), right)
        second = Heard.DIFFERENCE if self._which is Heard.DIFFERENCE else Heard.AFTER
        names = [(_NAMES[Heard.BEFORE](), "text2"), (_NAMES[second](), "accent")]
        widths = [metrics.horizontalAdvance(name) + 18 for name, _token in names]
        x = row.center().x() - (sum(widths) + 14) / 2
        if x < metrics.horizontalAdvance(left) + 12:
            return  # no room beside the times; the buttons say it too
        for (name, token), width in zip(names, widths, strict=True):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(tokens[token]))
            painter.drawRoundedRect(QRectF(x, bottom - 12, 10, 10), 2, 2)
            painter.setPen(QColor(tokens["text2"]))
            painter.drawText(
                QRectF(x + 14, row.top(), width, _LABEL_HEIGHT),
                int(aligned | Qt.AlignmentFlag.AlignLeft),
                name,
            )
            x += width + 14


def clock(seconds: float) -> str:
    minutes, rest = divmod(max(0, int(seconds)), 60)
    return f"{minutes}:{rest:02d}"


def _label(style: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("typeStyle", style)
    return label


def _shown(number: float) -> str:
    return display_number(round(number, 1), decimals=1)


def _level_words(sample: SoundSample, *, equally_loud: bool) -> str:
    if sample.louder_by_lu is None:
        if sample.original_gap_lu is not None:
            return words.LISTEN_NO_MATCH()
        return words.LISTEN_NO_LEVEL()
    if sample.turned_down is None:
        return words.LISTEN_AS_LOUD()
    gap = (
        sample.louder_by_lu
        if equally_loud or sample.original_gap_lu is None
        else sample.original_gap_lu
    )
    louder, number = gap > 0, _shown(abs(gap))
    if equally_loud:
        text = words.LISTEN_AFTER_DOWN if louder else words.LISTEN_BEFORE_DOWN
    else:
        text = words.LISTEN_AFTER_LOUDER if louder else words.LISTEN_AFTER_QUIETER
    return text(number=number)


def _difference_words(sample: SoundSample) -> str:
    if sample.nothing_differs:
        return words.LISTEN_NOTHING_CHANGES()
    number = _shown(sample.difference_peak_db)
    if sample.difference_peak_db >= _INAUDIBLE_DB:
        return words.LISTEN_ONLY_CHANGES(number=number)
    # What is left when only the level changes is the rounding of the samples.
    return (
        words.LISTEN_ONLY_LEVEL() if sample.turned_down else words.LISTEN_TOO_QUIET(number=number)
    )


def _facts(sample: SoundSample) -> list[str]:
    """What the step did to this part, in numbers that a person can hear."""

    found = []
    for by, up, down in (
        (sample.quiet_parts_lu, words.LISTEN_QUIET_UP, words.LISTEN_QUIET_DOWN),
        (sample.loud_parts_lu, words.LISTEN_LOUD_UP, words.LISTEN_LOUD_DOWN),
    ):
        if by is not None and abs(by) >= _NO_CHANGE_DB:
            found.append((up if by > 0 else down)(number=_shown(abs(by))))
    if sample.before.true_peak and sample.after.true_peak:
        peaks = sample.before.true_peak_dbtp, sample.after.true_peak_dbtp
        found.append(words.LISTEN_PEAK(before=_shown(peaks[0]), after=_shown(peaks[1])))
    elif not sample.before.true_peak and not sample.after.true_peak:
        found.append(words.LISTEN_NO_PEAK())
    return found
