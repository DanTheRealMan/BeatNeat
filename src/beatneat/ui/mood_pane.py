"""The pane of the Mood tool: one track in full, or the picked tracks (0.9.10).

Both views use it. For one track it shows energy and feel with their confidence, and the bands to
confirm for playlists. For the pick of the map it lists the first tracks and confirms them all.
Before a pick it offers the four moods as buttons, so a corner can be picked without the mouse.
Confirming changes no file: its buttons are never amber.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PureWindowsPath
from typing import Final, Literal

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.musical_tag_values import MOODS
from beatneat.ui import messages_tools_audio as audio_words
from beatneat.ui import review_messages as words
from beatneat.ui.action_icons import set_action_icon
from beatneat.ui.focus_order import stop_while_it_scrolls
from beatneat.ui.genres_segmented import Segmented
from beatneat.ui.home_running import ElidedLabel
from beatneat.ui.mood_songs import (
    BANDS_OF,
    ENERGY_BANDS,
    FEEL_BANDS,
    UNKNOWN,
    Axis,
    MoodPick,
    MoodSong,
    MoodSongs,
    PickedPart,
    corner_words,
    percent_of,
    word,
)

type Bands = tuple[str | None, str | None]

# How many of the picked tracks the pane lists. The table of the map holds them all.
SHOWN: Final = 6
# The style of a part that shows the pane behind it.
_PLAIN: Final = "toolPageWhyActions"


class _AxisChoice(QWidget):
    """One axis: how sure it is, and the band to confirm."""

    changed = Signal()

    def __init__(self, key: str, name: str, bands: tuple[str, str]) -> None:
        super().__init__()
        self.setObjectName(_PLAIN)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        line = QHBoxLayout()
        line.setSpacing(8)
        title = _text("toolPageWhyKey", name, wrap=False)
        line.addWidget(title)
        self.bar = QProgressBar()
        self.bar.setObjectName("toolPageProgress")
        self.bar.setAccessibleName(name)
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(6)
        self.bar.setRange(0, 100)
        line.addWidget(self.bar, 1)
        self.reading = _text("toolPageWhyKey", wrap=False)
        line.addWidget(self.reading)
        column.addLayout(line)
        self.choice = Segmented(
            f"mood_{key}", name, [(band, word(band)) for band in (*bands, UNKNOWN)]
        )
        self.choice.changed.connect(lambda _value: self.changed.emit())
        row = QHBoxLayout()
        row.addWidget(self.choice)
        row.addStretch(1)
        column.addLayout(row)

    def show_axis(self, axis: Axis) -> None:
        self.bar.setValue(axis.percent or 0)
        self.reading.setText(axis.text())
        self.choice.set_value(axis.shown, quiet=True)


class _SongLine(QWidget):
    """One of the picked tracks: play it, its name and how sure its two readings are."""

    def __init__(self, play: Callable[[str], None]) -> None:
        super().__init__()
        self.setObjectName(_PLAIN)
        self._path = ""
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        self.button = QPushButton()
        self.button.setObjectName("moodSongPlay")
        self.button.setProperty("actionIcon", "play")
        self.button.setProperty("kind", "quiet")
        set_action_icon(self.button, "play", size=14)
        self.button.clicked.connect(lambda _checked=False: play(self._path))
        line.addWidget(self.button)
        self.name = ElidedLabel("toolPageWhyValue")
        line.addWidget(self.name, 1)
        self.readings = _text("toolPageWhyKey", wrap=False)
        line.addWidget(self.readings)

    def show_song(self, song: MoodSong, note: str) -> None:
        self._path = song.path
        self.button.setAccessibleName(words.TOOL_MOOD_PLAY_NAME(name=song.name))
        self.button.setToolTip(self.button.accessibleName())
        self.name.set_full_text(f"{song.name}: {note}" if note else song.name)
        energy, feel = song.energy.percent, song.feel.percent
        self.readings.setText(
            words.TOOL_MOOD_READINGS(energy=energy, feel=feel)
            if energy is not None and feel is not None
            else ""
        )


class MoodPane(QFrame):
    """See the module. The page fills it and does what its signals ask for."""

    # The page itself connects the two Confirm buttons: they need this window to write.
    play = Signal(str)
    undo_one = Signal(str)
    corner = Signal(str)
    pick_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("toolPageWhy")
        self.setAccessibleName(words.TOOL_MOOD_PANE())
        self.song: MoodSong | None = None
        self.shown: Literal["empty", "start", "song", "pick"] = "empty"
        self._picked = MoodPick(MoodSongs(()), frozenset())
        self._mood = ""
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("toolPageWhyScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setAccessibleName(words.TOOL_MOOD_PANE())
        stop_while_it_scrolls(self._scroll)
        outer.addWidget(self._scroll)
        self._body = QWidget()
        self._body.setObjectName("toolPageWhyBody")
        self._scroll.setWidget(self._body)
        column = QVBoxLayout(self._body)
        column.setContentsMargins(12, 10, 12, 12)
        column.setSpacing(8)
        self.title = _text("toolPageWhyTitle")
        column.addWidget(self.title)
        self.note = _text("toolPageWhyKey")
        column.addWidget(self.note)
        self._start = self._build_start()
        self._one = self._build_song()
        self._many = self._build_pick()
        for part in (self._start, self._one, self._many):
            column.addWidget(part)
        column.addStretch(1)
        self.show_nothing()

    def sizeHint(self) -> QSize:
        # Its own scroll bar shows what does not fit: the page never grows for it.
        return QSize(max(300, self.minimumSizeHint().width()), 200)

    def minimumSizeHint(self) -> QSize:
        """Wide enough for the bands to choose from, which can't break onto two lines."""

        bar = self._scroll.verticalScrollBar().sizeHint().width()
        return QSize(self._body.minimumSizeHint().width() + bar + 2, 120)

    # Its three parts --------------------------------------------------------------------------

    def _build_start(self) -> QWidget:
        part, column = _part()
        column.setSpacing(8)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.tiles: dict[str, QPushButton] = {}
        # Placed as on the map: high energy above, positive to the right.
        for mood, (energy, feel) in BANDS_OF.items():
            tile = QPushButton()
            tile.setObjectName("moodTile")
            tile.setProperty("actionIcon", "none")
            tile.clicked.connect(lambda _checked=False, chosen=mood: self.corner.emit(chosen))
            grid.addWidget(tile, int(energy == "Low"), int(feel == "Positive"))
            self.tiles[mood] = tile
        column.addLayout(grid)
        self.rest = _text("toolPageWhyKey")
        column.addWidget(self.rest)
        return part

    def _build_song(self) -> QWidget:
        part, column = _part()
        column.setSpacing(10)
        line = QHBoxLayout()
        self.play_button = _button("toolPageWhyAction", words.TOOL_MOOD_PLAY())
        set_action_icon(self.play_button, "play", size=14)
        self.play_button.clicked.connect(lambda _checked=False: self._play_shown())
        line.addWidget(self.play_button)
        self.undo_button = _button("toolPageWhyAction", words.TOOL_MEASURE_UNDO_ONE())
        self.undo_button.clicked.connect(
            lambda _checked=False: self.undo_one.emit(self.song.path if self.song else "")
        )
        line.addWidget(self.undo_button)
        line.addStretch(1)
        column.addLayout(line)
        self.energy = _AxisChoice("energy", words.MOOD_ENERGY(), ENERGY_BANDS)
        self.feel = _AxisChoice("feel", words.TOOL_MOOD_FEEL(), FEEL_BANDS)
        for axis in (self.energy, self.feel):
            axis.changed.connect(self._show_confirm)
            column.addWidget(axis)
        self.confirm_button = _button(
            "moodConfirmOne", words.TOOL_MOOD_CONFIRM_ONE(), kind="primary"
        )
        self.confirm_button.setToolTip(words.TOOL_MOOD_CONFIRM_ONE_TIP())
        column.addWidget(self.confirm_button)
        self.playlists = _text("toolPageWhyKey", words.TOOL_MOOD_PLAYLISTS())
        column.addWidget(self.playlists)
        self.tag = _text("toolPageWhyText")
        column.addWidget(self.tag)
        self.pick_button = _button("moodBackToPick", "", kind="quiet")
        self.pick_button.clicked.connect(lambda _checked=False: self.pick_wanted.emit())
        column.addWidget(self.pick_button, 0, Qt.AlignmentFlag.AlignLeft)
        return part

    def _build_pick(self) -> QWidget:
        part, column = _part()
        column.setSpacing(6)
        column.addWidget(_text("toolPageWhyKey", audio_words.SOUND_VALUES()))
        self.lines = [_SongLine(self.play.emit) for _at in range(SHOWN)]
        for line in self.lines:
            column.addWidget(line)
        self.more = _text("toolPageWhyKey")
        column.addWidget(self.more)
        row = QHBoxLayout()
        row.setSpacing(8)
        name = _text("toolPageWhyKey", words.TOOL_MOOD_CONFIRM_AS(), wrap=False)
        row.addWidget(name)
        self.confirm_as = QComboBox()
        self.confirm_as.setObjectName("moodConfirmAs")
        self.confirm_as.setAccessibleName(words.TOOL_MOOD_CONFIRM_AS())
        self.confirm_as.addItem(words.TOOL_MOOD_AS_MEASURED(), "")
        for mood in MOODS:
            self.confirm_as.addItem(word(mood), mood)
        self.confirm_as.currentIndexChanged.connect(lambda _index: self._show_confirm_pick())
        row.addWidget(self.confirm_as, 1)
        column.addLayout(row)
        self.confirm_pick_button = _button("moodConfirmPick", "", kind="primary")
        column.addWidget(self.confirm_pick_button)
        self.unsure_note = _text("toolPageWhyKey")
        column.addWidget(self.unsure_note)
        column.addWidget(_text("toolPageWhyKey", words.TOOL_MOOD_CONFIRM_NOTE()))
        return part

    # What it shows ----------------------------------------------------------------------------

    def _show(self, shown: Literal["empty", "start", "song", "pick"]) -> None:
        self.shown = shown
        self._start.setVisible(shown == "start")
        self._one.setVisible(shown == "song")
        self._many.setVisible(shown == "pick")
        self.note.setVisible(bool(self.note.text()))

    def show_nothing(self) -> None:
        """No track is selected in the list."""

        self.song = None
        self.title.setText(words.TOOL_MOOD_PANE_EMPTY())
        self.note.setText("")
        self._show("empty")

    def show_start(self, songs: MoodSongs) -> None:
        """Nothing is picked on the map: the four moods with their tracks."""

        self.song = None
        self.title.setText(words.TOOL_MOOD_START())
        self.note.setText(audio_words.SOUND_SUGGESTIONS())
        corners = songs.corners
        for mood, tile in self.tiles.items():
            n = songs.suggested_count(mood)
            tile.setText(words.TOOL_MOOD_COUNTED(mood=word(mood), n=n))
            tile.setAccessibleName(words.TOOL_MOOD_TILE(mood=word(mood), n=n))
            tile.setToolTip(corner_words(mood))
            tile.setEnabled(bool(corners[mood]))
        self.rest.setText(
            words.TOOL_MOOD_START_REST(
                unsure=songs.drawn - sum(map(len, corners.values())),
                tagged=songs.counts.get("tagged", 0),
            )
        )
        self._show("start")

    def show_song(self, song: MoodSong, *, left_out: str = "", undo: bool, picked: int) -> None:
        """One track. ``picked`` tracks wait behind it on the map."""

        self.song = song
        self.title.setText(song.title)
        self.title.setToolTip(song.path)
        about = " · ".join(part for part in (song.artist, song.album) if part)
        self.note.setText(about or PureWindowsPath(song.path).parent.name)
        self.undo_button.setVisible(undo)
        for axis, reading in ((self.energy, song.energy), (self.feel, song.feel)):
            axis.setVisible(song.read)
            axis.show_axis(reading)
        self.confirm_button.setVisible(song.read)
        self.playlists.setVisible(song.read)
        self.tag.setText(left_out or _tag_words(song))
        self.pick_button.setVisible(picked > 0)
        self.pick_button.setText(words.TOOL_MOOD_BACK_TO_PICK(n=picked) if picked else "")
        self._show_confirm()
        self._show("song")

    def show_pick(
        self, picked: MoodPick, mood: str, left_out: dict[str, str] | None = None
    ) -> None:
        """The picked tracks. ``mood``: they are a whole corner."""

        self.song = None
        self._picked, self._mood = picked, mood
        n = len(picked)
        if mood:
            self.title.setText(words.TOOL_MOOD_PICK_CORNER(mood=word(mood), n=n))
            self.note.setText(audio_words.SOUND_SUGGESTIONS())
        else:
            self.title.setText(words.TOOL_MOOD_PICK_MANY(n=n))
            self.note.setText("")
        held = []
        if tagged := picked.count(lambda song: song.group == "tagged"):
            held.append(audio_words.SOUND_HAS_TAG(n=tagged))
        if unsure := picked.count(lambda song: not song.fills and song.group != "tagged"):
            held.append(audio_words.SOUND_UNSURE(n=unsure))
        if held:
            self.note.setText(". ".join(held))
        reasons = left_out or {}
        first = picked.first(SHOWN)
        for at, line in enumerate(self.lines):
            line.setVisible(at < n)
            if at < n:
                line.show_song(first[at], reasons.get(first[at].path, ""))
        self.more.setVisible(n > SHOWN)
        self.more.setText(words.TOOL_MOOD_PICK_MORE(n=n - SHOWN) if n > SHOWN else "")
        self.confirm_as.setCurrentIndex(0)
        self._show_confirm_pick()
        self._show("pick")

    def _play_shown(self) -> None:
        if self.song is not None:
            self.play.emit(self.song.path)

    # Confirming -------------------------------------------------------------------------------

    def chosen_bands(self) -> Bands:
        """What the person chose for the shown track. None: as it is confirmed already."""

        song = self.song
        if song is None:
            return None, None
        energy, feel = self.energy.choice.value(), self.feel.choice.value()
        return (
            None if energy == (song.energy.confirmed or UNKNOWN) else energy,
            None if feel == (song.feel.confirmed or UNKNOWN) else feel,
        )

    def _show_confirm(self) -> None:
        song = self.song
        waiting = any(self.chosen_bands())
        self.confirm_button.setEnabled(waiting)
        confirmed = song is not None and bool(song.energy.confirmed or song.feel.confirmed)
        self.confirm_button.setText(
            words.TOOL_MOOD_IS_CONFIRMED()
            if confirmed and not waiting
            else words.TOOL_MOOD_CONFIRM_ONE()
        )

    @staticmethod
    def _bands_for(song: MoodSong, mood: str) -> Bands:
        """What Confirm saves for one of the picked tracks. None: that axis stays as it is."""

        if mood:
            energy, feel = BANDS_OF[mood]
            return (
                None if song.energy.confirmed == energy else energy,
                None if song.feel.confirmed == feel else feel,
            )
        return (
            song.energy.band if song.energy.confirmed is None else None,
            song.feel.band if song.feel.confirmed is None else None,
        )

    def waiting(self) -> PickedPart[tuple[MoodSong, Bands]]:
        """The picked tracks that Confirm changes, with their bands. The answer keeps to the pick
        and the mood of now, so a worker can go through it."""

        mood = str(self.confirm_as.currentData() or "")
        return PickedPart(
            self._picked,
            lambda song: song.read and any(self._bands_for(song, mood)),
            lambda song: (song, self._bands_for(song, mood)),
        )

    def _show_confirm_pick(self) -> None:
        n = len(self.waiting())
        # A tag suggestion may disagree with the bands. "As measured" uses the bands.
        chosen = str(self.confirm_as.currentData() or "")
        mood = chosen or self._mood
        if (
            mood
            and not chosen
            and self._picked.count(
                lambda song: (song.energy.shown, song.feel.shown) != BANDS_OF[mood]
            )
        ):
            mood = ""
        # As measured confirms only what is sure. The others stay open, and that is said.
        unsure = 0 if chosen else self._picked.count(lambda song: song.unsure)
        self.unsure_note.setText(words.TOOL_MOOD_CONFIRM_UNSURE(n=unsure) if unsure else "")
        self.unsure_note.setVisible(unsure > 0)
        if not n:
            text = (
                words.TOOL_MOOD_CONFIRM_NOTHING_SURE() if unsure else words.TOOL_MOOD_CONFIRM_NONE()
            )
        elif mood:
            text = words.TOOL_MOOD_CONFIRM_MOOD(mood=word(mood), n=n)
        else:
            text = words.TOOL_MOOD_CONFIRM_MANY(n=n)
        self.confirm_pick_button.setText(text)
        self.confirm_pick_button.setEnabled(n > 0)

    def set_locked(self, locked: bool) -> None:
        """Keep every choice as it is while something is written or confirmed."""

        for part in (self._start, self._one, self._many):
            part.setEnabled(not locked)


def _tag_words(song: MoodSong) -> str:
    if song.group == "tagged":
        return (
            words.TOOL_MOOD_TAG_OF_FILE(tag=song.mood_tag)
            if song.mood_tag
            else words.TOOL_MOOD_TAG_SOME()
        )
    if not song.read:
        return song.reason()
    if song.mood is None:
        return words.TOOL_MOOD_NO_SUGGESTION()
    percent = percent_of(song.mood_confidence or 0)
    return words.TOOL_MOOD_SUGGESTION(mood=word(song.mood), percent=percent)


def _part() -> tuple[QWidget, QVBoxLayout]:
    part = QWidget()
    part.setObjectName(_PLAIN)
    column = QVBoxLayout(part)
    column.setContentsMargins(0, 0, 0, 0)
    return part, column


def _text(name: str, text: str = "", *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def caption(text: str) -> QLabel:
    """A line of quiet text, as the pane and the settings use it."""

    return _text("toolPageNote", text)


def _button(name: str, text: str, *, kind: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setProperty("actionIcon", "none")
    if kind:
        button.setProperty("kind", kind)
    return button


__all__ = ["SHOWN", "Bands", "MoodPane", "caption"]
