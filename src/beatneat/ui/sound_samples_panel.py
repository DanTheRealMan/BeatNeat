"""Hear the selected song of the Sound workshop before anything is written (0.9.11).

A sample is made only when a person asks for it, beside the window's thread. Another song stops
the one that is made. The last few samples stay, so going back to one shows it at once.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import Event
from typing import TYPE_CHECKING, Final, Protocol, cast

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QMenu, QPushButton, QVBoxLayout, QWidget

from beatneat.application.sound_samples import KEPT_SAMPLES, TypicalSong
from beatneat.domain.sound_chain import SoundChain
from beatneat.domain.sound_plan import Cancelled
from beatneat.domain.sound_sample import SAMPLE_SECONDS, KnownSong, SoundSample
from beatneat.ui import messages_tools_listening as words
from beatneat.ui import sound_calls as calls
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.sound_listening import SamplePlayer, SoundListening, why_words
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.ui.sound_calls import SoundRow

# Where the next samples of a song begin, as a share of it. The first begins at a quarter.
_OTHER_PARTS: Final = (0.5, 0.75, 0.0)
_SECONDS: Final = round(SAMPLE_SECONDS)


class SampleRoom(Protocol):
    """What the panel needs of ``ListeningRoom``. Every call may take seconds."""

    def typical(
        self, check_run_id: str, chain: SoundChain, *, leave_out: Collection[Path] = ()
    ) -> tuple[TypicalSong, ...]: ...

    def song(self, path: Path) -> KnownSong: ...

    def sample(
        self,
        check_run_id: str,
        path: Path,
        *,
        at: float | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> SoundSample: ...

    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class _Wanted:
    """A sample: of which check and song, and which part of it."""

    run_id: str
    path: str
    part: int = 0


@dataclass(frozen=True, slots=True)
class _Made:
    song: KnownSong
    sample: SoundSample


class SoundSamplesPanel(QWidget):
    """The samples of the selected song, and the songs that are worth hearing."""

    def __init__(
        self, player: SamplePlayer, room: SampleRoom, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("soundSamples")
        self._room = room
        self._selected: tuple[str, str, str, bool] = ("", "", "", False)
        self._wanted: _Wanted | None = None
        # Whether a person pressed the button that made room for the sample now being made.
        self._asked = False
        self._stop = Event()
        self._made: OrderedDict[_Wanted, _Made] = OrderedDict()
        self._typical_of: tuple[str, frozenset[str]] = ("", frozenset())
        self._maker = TaskRunner(self)
        self._maker.succeeded.connect(self._show_made)
        self._maker.failed.connect(self._say_why_not)
        self._chooser = TaskRunner(self, asked=False)
        self._chooser.succeeded.connect(self._list_typical)
        self.listening = SoundListening(player)
        self.make_button = QPushButton(words.LISTEN_MAKE(seconds=_SECONDS))
        self.make_button.setObjectName("soundSampleMake")
        self.make_button.clicked.connect(self._make_selected)
        self.other_button = QPushButton(words.LISTEN_OTHER_PART())
        self.other_button.setObjectName("soundSampleOther")
        self.other_button.clicked.connect(self._make_other)
        self.typical_button = QPushButton(words.LISTEN_TYPICAL())
        self.typical_button.setObjectName("soundSampleTypical")
        self.typical_button.setToolTip(words.LISTEN_TYPICAL_TIP())
        self.typical_menu = QMenu(self.typical_button)
        self.typical_button.setMenu(self.typical_menu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.listening)
        row = WrappingRowLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        for button in (self.make_button, self.other_button, self.typical_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        layout.addLayout(row)
        self.typical_button.hide()
        self.listening.show_message(words.LISTEN_FIRST_CHECK())
        self._show_buttons()

    # What the page shows --------------------------------------------------------------------------

    def show_check(self, run_id: str, chain: SoundChain | None, saved: Collection[str]) -> None:
        """This check is listed, and ``saved`` are its songs that were written: find the songs
        worth hearing. "": no check."""

        asked = (run_id, frozenset(saved))
        if asked == self._typical_of:
            return
        self._typical_of = asked
        self.typical_button.hide()
        self._chooser.discard()
        if not run_id or chain is None:
            return
        gone = tuple(Path(path) for path in saved)
        self._chooser.replace_when_idle(lambda: self._start_choosing(asked, chain, gone))

    def show_song(self, run_id: str, song: SoundRow | None, *, saved: bool = False) -> None:
        """The selected song. While it is the same one still, what plays goes on."""

        path, status = ("", "") if song is None else (song.path, song.status)
        selected = (run_id, path, status, saved)
        if selected == self._selected:
            return
        self._selected = selected
        self._give_up()
        self._wanted = None
        if song is None or not run_id:
            self.listening.show_message(
                words.LISTEN_EMPTY() if run_id else words.LISTEN_FIRST_CHECK()
            )
        elif saved:
            self.listening.show_message(words.LISTEN_SAVED())
        elif status != calls.READY:
            self.listening.show_message(words.LISTEN_NOTHING_DONE())
        elif (kept := self._kept(_Wanted(run_id, path))) is not None:
            self._show(_Wanted(run_id, path), kept)
        else:
            self.listening.show_message(words.LISTEN_NOT_MADE())
        self._show_buttons()

    def shutdown(self) -> None:
        """The page closes, and its samples go."""

        self._stop.set()
        self.listening.stop()
        self._maker.close()
        self._chooser.close()
        self._made.clear()
        self._room.close()

    # Making ---------------------------------------------------------------------------------------

    def _make_selected(self) -> None:
        run_id, path, _status, _saved = self._selected
        self._make(_Wanted(run_id, path))

    def _make_other(self) -> None:
        if (now := self._wanted) is not None:
            part = (now.part + 1) % (len(_OTHER_PARTS) + 1)
            self._make(_Wanted(now.run_id, now.path, part))

    def _make(self, wanted: _Wanted) -> None:
        self._give_up()
        self._wanted = wanted
        if (kept := self._kept(wanted)) is not None:
            self._show(wanted, kept)
            return
        self._asked = self.make_button.hasFocus() or self.other_button.hasFocus()
        self.listening.show_making(PureWindowsPath(wanted.path).stem, seconds=_SECONDS)
        self._show_buttons()
        self._maker.replace_when_idle(lambda: self._start_making(wanted))

    def _give_up(self) -> None:
        """Nobody waits any more for the sample that is being made."""

        self._stop.set()
        self._maker.discard()

    def _start_making(self, wanted: _Wanted) -> None:
        if wanted != self._wanted:
            return
        self._stop = stop = Event()
        room = self._room

        def work(_progress: object) -> tuple[_Wanted, _Made]:
            path = Path(wanted.path)
            song = room.song(path)
            at = None
            if wanted.part and song.seconds:
                latest = max(0.0, song.seconds - _SECONDS)
                at = min(_OTHER_PARTS[wanted.part - 1] * song.seconds, latest)
            sample = room.sample(wanted.run_id, path, at=at, is_cancelled=stop.is_set)
            return wanted, _Made(song, sample)

        self._maker.start("sample", work)

    @Slot(str, object)
    def _show_made(self, _phase: str, outcome: object) -> None:
        wanted, made = cast("tuple[_Wanted, _Made]", outcome)
        self._made[wanted] = made
        while len(self._made) > KEPT_SAMPLES:  # the folder keeps as many files
            self._made.popitem(last=False)
        if wanted == self._wanted:
            self._show(wanted, made)

    @Slot(str, str)
    def _say_why_not(self, _phase: str, why: str) -> None:
        wanted, self._wanted = self._wanted, None
        if wanted is not None:
            self.listening.show_message(why, title=PureWindowsPath(wanted.path).stem)
        self._show_buttons()

    def _kept(self, wanted: _Wanted) -> _Made | None:
        found = self._made.get(wanted)
        return found if found is not None and found.sample.path.is_file() else None

    def _show(self, wanted: _Wanted, made: _Made) -> None:
        song = made.song
        self._wanted = wanted
        self.listening.show_sample(
            made.sample,
            song.title or PureWindowsPath(wanted.path).stem,
            song.artist,
            song_seconds=song.seconds,
        )
        if self._asked:
            # The button that a person pressed on the keyboard has gone: the next one is Play.
            self._asked = False
            self.listening.play_button.setFocus()
        self._show_buttons()

    def _show_buttons(self) -> None:
        _run_id, path, status, saved = self._selected
        wanted = self._wanted
        listed = bool(path) and status == calls.READY and not saved
        self.make_button.setVisible(listed and (wanted is None or wanted.path != path))
        made = None if wanted is None else self._made.get(wanted)
        seconds = None if made is None else made.song.seconds
        self.other_button.setVisible(seconds is not None and seconds > 1.5 * _SECONDS)

    # The typical songs ----------------------------------------------------------------------------

    def _start_choosing(
        self, asked: tuple[str, frozenset[str]], chain: SoundChain, gone: Collection[Path]
    ) -> None:
        if asked != self._typical_of:
            return
        room = self._room
        self._chooser.start(
            "typical", lambda _progress: (asked, room.typical(asked[0], chain, leave_out=gone))
        )

    @Slot(str, object)
    def _list_typical(self, _phase: str, outcome: object) -> None:
        asked, songs = cast("tuple[tuple[str, frozenset[str]], tuple[TypicalSong, ...]]", outcome)
        if asked != self._typical_of:
            return
        self.typical_menu.clear()
        for chosen in songs:
            wanted = _Wanted(asked[0], str(chosen.song.path))
            title = chosen.song.title or PureWindowsPath(chosen.song.path).stem
            line = words.LISTEN_TYPICAL_SONG(why=why_words(chosen), title=title)
            action = self.typical_menu.addAction(line.replace("&", "&&"))
            action.triggered.connect(lambda _on=False, wanted=wanted: self._make(wanted))
        self.typical_button.setVisible(bool(songs))
