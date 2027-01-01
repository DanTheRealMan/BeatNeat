"""One song to trim: what would go at each end, why, and its sound to look at and hear (0.9.1).

0.9.10: **Trim song starts and ends** (``ui/audio_trim_page.py``) shows one song after the other
here. From top to bottom:

* which song of the list it is, with **Previous** and **Next**;
* another copy first, when the library has one: to compare, as nothing tells which of the two is
  complete, or nothing may be cut; and the choice to trim this file all the same;
* the first and the last part of the song with the cut line, which can be moved, and buttons to
  hear what goes and how the song starts or ends then;
* the reasons in plain words;
* the decision: mark it to trim, keep it as it is, or skip it for now, each with its key.

It reads and writes nothing itself: the page gives it the sound and answers its signals. The keys
are the page's, so they work wherever the focus is on it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.edge_silence import FRAME_SECONDS
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.audio_trim_work import Finding, only_compared
from beatneat.ui.design_system import StateBadge
from beatneat.ui.help_panel import KeyHint
from beatneat.ui.help_topics import KeyHintSpec
from beatneat.ui.help_widgets import ElidedLabel
from beatneat.ui.tool_action_bar import set_kind
from beatneat.ui.trim_waveform import Side, TrimWaveform, WaveformPart, clock
from beatneat.ui.wrapping_row import WrappingRowLayout

# A badge of the shared vocabulary for each confidence; the words are the finding's own.
CONFIDENCE_STATES: Final = {"sure": "ready", "likely": "approved", "check": "unresolved"}
CONFIDENCE_MEANING: Final = {
    "sure": words.AUDIO_EDGE_EXACT,
    "likely": words.AUDIO_EDGE_FAINT,
    "check": words.AUDIO_EDGE_UNCERTAIN,
}
# The keys of the page, by what they do (0.9.10). J and K go on and back as in other tools.
KEYS: Final = {"mark": "T", "keep": "N", "skip": "S", "next": "J", "previous": "K", "unmark": "U"}
# What is shown around a cut, and how much of the kept song is played.
_AROUND_SECONDS: Final = 10.0
_LEAST_SECONDS: Final = 20.0

_LONGEST_HEARD_SECONDS: Final = 60.0


CONFIDENCE_NAMES: Final = {
    "sure": words.AUDIO_EDGE_SURE,
    "likely": words.AUDIO_EDGE_LIKELY,
    "check": words.AUDIO_EDGE_CHECK,
}


def confidence_name(item: Finding) -> str:
    raw = str(item["confidence_label"])
    label = CONFIDENCE_NAMES.get(str(item["confidence"]))
    return label() if label and label.text == raw else raw


def seconds_text(value: float, decimals: int = 1) -> str:
    """Preserve the precision of cuts, including the spoken time."""
    return display_number(value, decimals=decimals) if viewing_draft() else f"{value:.{decimals}f}"


def song_name(item: Finding) -> str:
    """``Artist - Title``, or the file's name."""

    title, artist = item.get("title"), item.get("artist")
    if title and artist:
        return f"{artist} - {title}"
    return str(title or Path(str(item["path"])).name)


def _copy_words(item: Finding) -> str:
    """The other copy, and why to look at it first."""

    name = Path(str(item["other_copy"])).name
    if only_compared(item):
        return " ".join((words.AUDIO_EDGE_OTHER(name=name), *item["reasons"][:1]))
    return words.AUDIO_EDGE_COMPARE(name=name)


def _key_tip(action: str, key: str, detail: str = "") -> str:
    if detail:
        return words.TRIM_KEY_DETAIL(action=action, key=KEYS[key], detail=detail)
    return words.TRIM_KEY_TIP(action=action, key=KEYS[key])


def _with_key(button: QPushButton, key: str) -> QWidget:
    """A button with its key beside it; they stay on one line and hide together."""

    pair = QWidget()
    row = QHBoxLayout(pair)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    row.addWidget(button)
    row.addWidget(KeyHint(KeyHintSpec((KEYS[key],), button.accessibleName())))
    return pair


def _button(text: str, name: str, description: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setProperty("actionIcon", "none")
    button.setObjectName(name)
    button.setAccessibleName(text)
    if description:
        button.setToolTip(description)
    button.setMinimumHeight(24)
    return button


def _label(name: str, *, caption: bool = False) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if caption:
        label.setProperty("typeStyle", "caption")
    return label


class _Edge(QFrame):
    """One end of the song: its sound, where it is cut, and the buttons to hear it."""

    moved = Signal(str, float)
    reset = Signal(str)
    play = Signal(float, float)

    def __init__(self, side: Side) -> None:
        super().__init__()
        self.setObjectName("toolPageSummary")
        self.side: Side = side
        self.listening_seconds = 10.0
        self._length = 0.0
        self._reason = ""
        self._own = 0.0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        self.heading = ElidedLabel("", "toolPageHeadline")
        layout.addWidget(self.heading)
        self.waveform = TrimWaveform(side)
        self.waveform.cut_moved.connect(lambda seconds: self.moved.emit(side, seconds))
        layout.addWidget(self.waveform)
        self.own_sound = _label("toolPageNote")
        self.own_sound.hide()
        layout.addWidget(self.own_sound)
        row = WrappingRowLayout()
        row.setSpacing(8)
        self.hear_removed = _button(
            words.AUDIO_EDGE_REMOVED(),
            f"trim{side.capitalize()}PlayRemoved",
            words.AUDIO_EDGE_HEAR_START() if side == "start" else words.AUDIO_EDGE_HEAR_END(),
        )
        self.hear_removed.setAccessibleName(
            words.AUDIO_EDGE_REMOVED_START() if side == "start" else words.AUDIO_EDGE_REMOVED_END()
        )
        self.hear_kept = _button(
            words.AUDIO_EDGE_NEW_START() if side == "start" else words.AUDIO_EDGE_NEW_END(),
            f"trim{side.capitalize()}PlayKept",
            words.AUDIO_EDGE_STARTS() if side == "start" else words.AUDIO_EDGE_ENDS(),
        )
        for player in (self.hear_removed, self.hear_kept):
            player.setProperty("actionIcon", "play")
        self.put_back = _button(
            words.AUDIO_EDGE_RESET(),
            f"trim{side.capitalize()}Reset",
            words.AUDIO_EDGE_RESET_HELP(),
        )
        self.put_back.setProperty("kind", "quiet")
        self.put_back.setAccessibleName(
            words.AUDIO_EDGE_RESET_START() if side == "start" else words.AUDIO_EDGE_RESET_END()
        )
        self.hear_removed.clicked.connect(self.play_removed)
        self.hear_kept.clicked.connect(self._play_kept)
        self.put_back.clicked.connect(lambda: self.reset.emit(side))
        for button in (self.hear_removed, self.hear_kept, self.put_back):
            row.addWidget(button)
        layout.addLayout(row)

    @property
    def cut(self) -> float | None:
        return self.waveform.cut

    def show_edge(self, item: Finding, cut: float | None, *, adjusted: bool) -> None:
        """Say what goes at this end; the sound follows with :meth:`show_sound`."""

        self._length = float(item["length_seconds"])
        self._reason = str(item[f"{self.side}_reason"] or "")
        self._own = float(item.get(f"overlap_{self.side}_seconds") or 0.0)
        self.waveform.set_low(cut is None)
        self.waveform.setEnabled(cut is not None)
        self.hear_removed.setVisible(cut is not None)
        if self.side == "start":
            label = (
                words.AUDIO_EDGE_NEW_START() if cut is not None else words.AUDIO_EDGE_PLAY_START()
            )
        else:
            label = words.AUDIO_EDGE_NEW_END() if cut is not None else words.AUDIO_EDGE_PLAY_END()
        self.hear_kept.setText(label)
        self.hear_kept.setAccessibleName(label)
        self.hear_kept.setEnabled(True)
        self.put_back.setVisible(cut is not None and adjusted)
        self._describe(cut)
        self._show_own_sound(cut is not None and not adjusted)

    def _show_own_sound(self, known: bool) -> None:
        """How much of the song's own sound goes with the other's: known for BeatNeat's own cut
        only."""

        shown = known and self._own >= 0.1
        label = words.TRIM_OVERLAP_START if self.side == "start" else words.TRIM_OVERLAP_END
        self.own_sound.setText(label(seconds=seconds_text(self._own)) if shown else "")
        self.own_sound.setVisible(shown)

    def show_sound(
        self,
        levels: Sequence[float],
        cut: float | None,
        proposed: float | None,
        *,
        adjusted: bool,
    ) -> None:
        """Draw this end: what a cut takes, where it is now and where it was proposed, and some
        of the song beside it."""

        frames = len(levels)
        removed = max((self._removed(place) for place in (cut, proposed) if place), default=0.0)
        shown = max(_LEAST_SECONDS, removed + _AROUND_SECONDS)
        count = min(frames, round(shown / FRAME_SECONDS))
        first = 0 if self.side == "start" else frames - count
        self.waveform.show_part(
            WaveformPart(first * FRAME_SECONDS, levels[first : first + count]),
            cut,
            overlap=0.0 if adjusted else self._own,
        )

    def move_cut(self, cut: float, *, adjusted: bool) -> None:
        self.waveform.move_cut(cut)
        self.put_back.setVisible(adjusted)
        self._describe(cut)
        self._show_own_sound(not adjusted)

    def describe_moved(self, cut: float) -> None:
        self.put_back.setVisible(True)
        self._describe(cut)
        self._show_own_sound(False)

    def _removed(self, cut: float) -> float:
        return max(0.0, cut if self.side == "start" else self._length - cut)

    def _describe(self, cut: float | None) -> None:
        if cut is None:
            stays = words.TRIM_NO_CUT_START if self.side == "start" else words.TRIM_NO_CUT_END
            self.heading.setText(stays())
            return
        name = words.AUDIO_EDGE_START() if self.side == "start" else words.AUDIO_EDGE_END()
        removed = self._removed(cut)
        label = {
            "silence": words.AUDIO_EDGE_SILENT,
            "previous_song": words.AUDIO_EDGE_PREVIOUS,
            "next_song": words.AUDIO_EDGE_NEXT,
        }.get(self._reason, words.AUDIO_EDGE_UNKNOWN)
        self.heading.setText(label(side=name, seconds=seconds_text(removed)))
        for button, possible in (
            (self.hear_removed, removed >= 0.05),
            (self.hear_kept, removed < self._length),
        ):
            button.setEnabled(possible)

    def play_removed(self) -> None:
        cut = self.cut
        if cut is None:
            return
        removed = min(self._removed(cut), _LONGEST_HEARD_SECONDS)
        self.play.emit(max(0.0, cut - removed) if self.side == "start" else cut, removed)

    def _play_kept(self) -> None:
        if self.side == "start":
            self.play.emit(self.cut or 0.0, self.listening_seconds)
        else:
            end = self._length if self.cut is None else self.cut
            start = max(0.0, end - self.listening_seconds)
            self.play.emit(start, end - start)


class TrimDetail(QWidget):
    """One finding. ``cut_changed`` gives the end ("start" or "end") and the new place in seconds;
    ``play_requested`` the place to play from and for how long; ``step_requested`` how many songs
    to go on."""

    cut_changed = Signal(str, float)
    cut_reset = Signal(str)
    play_requested = Signal(float, float)
    stop_requested = Signal()
    copies_requested = Signal()
    duplicates_requested = Signal()
    # Trim this file although the other copy comes first, or no longer.
    anyway_chosen = Signal(bool)
    step_requested = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("audioTrimDetail")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.playing = False
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        outer.addLayout(self._build_steps())
        self.empty = _label("audioTrimDetailEmpty")
        self.empty.setAccessibleName(words.AUDIO_TRIM_NONE())
        outer.addWidget(self.empty)

        self._shown = QWidget()
        layout = QVBoxLayout(self._shown)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        outer.addWidget(self._shown)
        outer.addWidget(self._build_notice())
        outer.addStretch(1)

        title = QHBoxLayout()
        title.setSpacing(10)
        self.title = ElidedLabel("", "audioTrimSongTitle")
        self.title.setProperty("typeStyle", "heading")
        title.addWidget(self.title, 1)
        self.marked = StateBadge("approved")
        self.marked.setObjectName("audioTrimMarked")
        self.marked.setText(words.TRIM_MARKED())
        self.marked.setAccessibleName(words.TRIM_MARKED())
        self.marked.setToolTip(words.TRIM_MARK_TIP())
        title.addWidget(self.marked, 0, Qt.AlignmentFlag.AlignVCenter)
        self._badges = {key: StateBadge(state) for key, state in CONFIDENCE_STATES.items()}
        for badge in self._badges.values():
            badge.setObjectName("audioTrimConfidence")
            title.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(title)
        self.file = ElidedLabel("", "audioTrimFile")
        self.file.setProperty("typeStyle", "caption")
        layout.addWidget(self.file)
        layout.addWidget(self._build_copy_offer())

        self.edges: dict[Side, _Edge] = {"start": _Edge("start"), "end": _Edge("end")}
        for edge in self.edges.values():
            edge.moved.connect(self._edge_moved)
            edge.reset.connect(self.cut_reset)
            edge.play.connect(self.play_requested)
            layout.addWidget(edge)

        self._playing = QWidget()
        playing = QHBoxLayout(self._playing)
        playing.setContentsMargins(0, 0, 0, 0)
        playing.setSpacing(10)
        self.playback = ElidedLabel("", "audioTrimPlayback")
        self.stop_button = _button(
            words.AUDIO_EDGE_STOP(), "audioTrimStop", words.AUDIO_EDGE_STOP_HINT()
        )
        self.stop_button.clicked.connect(self.stop_requested)
        playing.addWidget(self.stop_button)
        playing.addWidget(self.playback, 1)
        layout.addWidget(self._playing)
        self._playing.hide()

        self.reasons = _label("audioTrimReasons")
        self.reasons.setAccessibleName(words.AUDIO_EDGE_REASONS())
        self.reasons.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        layout.addWidget(self.reasons)
        layout.addWidget(self._build_decision())
        self.clear()

    # -- building ----------------------------------------------------------------------------

    def set_listening_seconds(self, seconds: int) -> None:
        for edge in self.edges.values():
            edge.listening_seconds = float(seconds)

    def _build_steps(self) -> WrappingRowLayout:
        """Which song it is, the way to the songs around it, and back to where to look."""

        row = WrappingRowLayout()
        row.setSpacing(8)
        self.previous_button = _button(words.TRIM_PREVIOUS(), "audioTrimPrevious")
        self.previous_button.setAccessibleName(words.TRIM_PREVIOUS_NAME())
        self.previous_button.setToolTip(_key_tip(words.TRIM_PREVIOUS_NAME(), "previous"))
        self.place = QLabel()
        self.place.setObjectName("audioTrimPlace")
        self.next_button = _button(words.TRIM_NEXT(), "audioTrimNext")
        self.next_button.setAccessibleName(words.TRIM_NEXT_NAME())
        self.next_button.setToolTip(_key_tip(words.TRIM_NEXT_NAME(), "next"))
        self.previous_button.clicked.connect(lambda: self.step_requested.emit(-1))
        self.next_button.clicked.connect(lambda: self.step_requested.emit(1))
        self.overview_button = _button(
            words.TRIM_OVERVIEW(), "audioTrimOverview", words.TRIM_OVERVIEW_TIP()
        )
        set_kind(self.overview_button, "quiet")
        row.addWidget(_with_key(self.previous_button, "previous"))
        row.addWidget(self.place)
        row.addWidget(_with_key(self.next_button, "next"))
        row.addStretch()
        row.addWidget(self.overview_button)
        return row

    def _build_decision(self) -> QWidget:
        """The three decisions with their keys; the page says what each one does."""

        box = QWidget()
        row = WrappingRowLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.mark_button = _button(
            words.TRIM_MARK(),
            "audioTrimMark",
            _key_tip(words.TRIM_MARK(), "mark", words.TRIM_MARK_TIP()),
        )
        set_kind(self.mark_button, "primary")
        self.unmark_button = _button(
            words.TRIM_UNMARK(),
            "audioTrimUnmark",
            _key_tip(words.TRIM_UNMARK(), "unmark", words.TRIM_UNMARK_TIP()),
        )
        self.keep_button = _button(words.TRIM_KEEP(), "audioTrimKeep")
        self.skip_button = _button(
            words.TRIM_SKIP(),
            "audioTrimSkip",
            _key_tip(words.TRIM_SKIP(), "skip", words.TRIM_SKIP_TIP()),
        )
        self._mark_pair = _with_key(self.mark_button, "mark")
        self._unmark_pair = _with_key(self.unmark_button, "unmark")
        self._keep_pair = _with_key(self.keep_button, "keep")
        for pair in (
            self._mark_pair,
            self._unmark_pair,
            self._keep_pair,
            _with_key(self.skip_button, "skip"),
        ):
            row.addWidget(pair)
        return box

    def _build_notice(self) -> QWidget:
        """What the last decision did, with the way to take it back."""

        self.notice = QWidget()
        row = QHBoxLayout(self.notice)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.said = _label("audioTrimSaid", caption=True)
        self.take_back = _button(words.TRIM_TAKE_BACK(), "audioTrimTakeBack")
        self.take_back.setToolTip(words.TRIM_BACK_TIP())
        set_kind(self.take_back, "quiet")
        row.addWidget(self.said, 1)
        row.addWidget(self.take_back)
        self.notice.hide()
        return self.notice

    def _build_copy_offer(self) -> QFrame:
        self.copy_offer = QFrame()
        self.copy_offer.setObjectName("toolPageSummary")
        column = QVBoxLayout(self.copy_offer)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(6)
        self.copy_text = _label("toolPageMessage")
        self.copy_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.anyway = QCheckBox(words.AUDIO_EDGE_ANYWAY())
        self.anyway.setObjectName("audioTrimAnyway")
        self.anyway.setMinimumHeight(24)
        self.anyway.setToolTip(words.TRIM_UNLESS())
        self.anyway.clicked.connect(self.anyway_chosen)
        column.addWidget(self.copy_text)
        row = WrappingRowLayout()
        row.setSpacing(10)
        column.addLayout(row)
        row.addWidget(self.anyway)
        self.copies_button = _button(
            words.AUDIO_EDGE_SHOW(),
            "audioTrimShowCopies",
            words.AUDIO_EDGE_SHOW_HINT(),
        )
        self.copies_button.clicked.connect(self.copies_requested)
        self.duplicates_button = _button(
            words.AUDIO_EDGE_DUPLICATES(),
            "audioTrimOpenDuplicates",
            words.AUDIO_EDGE_DUPLICATES_HINT(),
        )
        self.duplicates_button.clicked.connect(self.duplicates_requested)
        row.addWidget(self.copies_button)
        row.addWidget(self.duplicates_button)
        return self.copy_offer

    # -- what it shows -----------------------------------------------------------------------

    def clear(self, text: str = "") -> None:
        self.empty.setText(text)
        self.empty.setVisible(bool(text))
        self._shown.hide()

    def show_place(self, number: int, total: int) -> None:
        """Which song of how many; the buttons go where there is one."""

        self.place.setText(words.TRIM_PLACE(number=number, total=total) if total else "")
        self.previous_button.setEnabled(number > 1)
        self.next_button.setEnabled(0 < number < total)

    def show_decision(self, *, state: str, marked: bool, why_not: str) -> None:
        """What was decided, and what can be. ``why_not``: why the song can't be marked."""

        self.marked.setVisible(marked)
        self._mark_pair.setVisible(not marked and state == "new")
        self._unmark_pair.setVisible(marked)
        self.mark_button.setEnabled(not why_not)
        self.mark_button.setToolTip(
            why_not or _key_tip(words.TRIM_MARK(), "mark", words.TRIM_MARK_TIP())
        )
        self.mark_button.setAccessibleDescription(why_not)
        self._keep_pair.setVisible(state != "trimmed")
        kept = state == "dismissed"
        text = words.AUDIO_TRIM_BRING_BACK() if kept else words.TRIM_KEEP()
        self.keep_button.setText(text)
        self.keep_button.setAccessibleName(text)
        tip = words.TRIM_BACK_TIP() if kept else words.TRIM_KEEP_TIP()
        self.keep_button.setToolTip(_key_tip(text, "keep", tip))

    def say(self, text: str, *, can_take_back: bool = False) -> None:
        self.said.setText(text)
        self.take_back.setVisible(can_take_back)
        self.notice.setVisible(bool(text))

    def song_words(self) -> list[str]:
        """What tells this song from the one before it, as it stands here: its place in the list,
        its name, whether it is marked, and what goes at each end."""

        if self._shown.isHidden():
            return [self.empty.text()]
        cut = [edge for edge in self.edges.values() if edge.cut is not None]
        return [
            self.place.text(),
            self.accessibleName(),
            "" if self.marked.isHidden() else self.marked.text(),
            *(edge.heading.text() for edge in cut or self.edges.values()),
        ]

    def first_cut(self) -> _Edge | None:
        """The end the keys act on: the one with the focus, else the first with a cut."""

        cut = [edge for edge in self.edges.values() if edge.cut is not None]
        focused = [edge for edge in cut if edge.isAncestorOf(QApplication.focusWidget() or self)]
        return next(iter(focused or cut), None)

    def take_focus(self) -> None:
        """To the line that is cut, so the arrow keys move it; else to the song."""

        lines = [edge.waveform for edge in self.edges.values() if edge.waveform.isEnabled()]
        (lines[0] if lines and self._shown.isVisible() else self).setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def show_finding(
        self,
        item: Finding,
        cuts: Mapping[Side, float | None],
        moved: Mapping[Side, bool],
        *,
        chosen: bool = False,
    ) -> None:
        self.empty.hide()
        self._shown.show()
        self.setAccessibleName(song_name(item))
        self.title.setText(song_name(item))
        self.file.setText(str(item["path"]))
        for key, badge in self._badges.items():
            badge.setVisible(key == item["confidence"])
            badge.setText(confidence_name(item))
            badge.setAccessibleName(confidence_name(item))
            badge.setAccessibleDescription(CONFIDENCE_MEANING[key]())
            badge.setToolTip(CONFIDENCE_MEANING[key]())
        copy = item.get("other_copy")
        self.copy_offer.setVisible(bool(copy))
        if copy:
            self.copy_text.setText(_copy_words(item))
            self.copy_text.setToolTip(str(copy))
        self.anyway.setVisible(
            item["offer"] == "compare"
            and item["state"] == "new"
            and item.get("request") is not None
        )
        self.anyway.setChecked(chosen)
        for side, edge in self.edges.items():
            edge.show_edge(item, cuts[side], adjusted=moved[side])
            edge.waveform.show_message(words.AUDIO_EDGE_READING())
        # The first one stands beside the other copy's name then.
        reasons = item["reasons"][1:] if only_compared(item) else item["reasons"]
        self.reasons.setText("\n".join(f"• {reason}" for reason in reasons))
        self.reasons.setVisible(bool(reasons))

    def show_sound(
        self,
        levels: Sequence[float],
        cuts: Mapping[Side, float | None],
        proposed: Mapping[Side, float | None],
        moved: Mapping[Side, bool],
    ) -> None:
        for side, edge in self.edges.items():
            edge.show_sound(
                levels,
                cuts[side],
                proposed[side],
                adjusted=moved[side],
            )

    def show_sound_problem(self, text: str) -> None:
        for edge in self.edges.values():
            edge.waveform.show_message(text)

    def move_cut(self, side: Side, seconds: float, *, adjusted: bool) -> None:
        self.edges[side].move_cut(seconds, adjusted=adjusted)

    def set_playback(self, text: str, *, active: bool) -> None:
        self.playing = active
        self.playback.setText(text)
        self.stop_button.setEnabled(active)
        self._playing.setVisible(bool(text))

    def _edge_moved(self, side: Side, seconds: float) -> None:
        self.edges[side].describe_moved(seconds)
        self.cut_changed.emit(side, seconds)


def removed_words(item: Finding, side: Side, removed: float) -> str:
    """One cell of the list: ``12.3 s · maybe another song``."""

    reason = item[f"{side}_reason"]
    if reason is None or removed <= 0:
        return "—"
    label = words.AUDIO_EDGE_SILENCE if reason == "silence" else words.AUDIO_EDGE_POSSIBLE
    return label(seconds=seconds_text(removed))


def length_words(item: Finding, kept: float) -> str:
    length = float(item["length_seconds"])
    if length <= 0:
        return "—"
    if kept >= length:
        return clock(length, tenths=True)
    return f"{clock(length, tenths=True)} → {clock(kept, tenths=True)}"


__all__ = [
    "CONFIDENCE_NAMES",
    "CONFIDENCE_STATES",
    "KEYS",
    "TrimDetail",
    "confidence_name",
    "length_words",
    "removed_words",
    "seconds_text",
    "song_name",
]
