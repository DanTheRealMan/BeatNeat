"""One song to trim: what would go at each end, why, and its sound to look at and hear (0.9.1).

The lower half of **Trim song starts and ends** (``ui/audio_trim_page.py``). It shows one finding:

* another copy first, when the library has one: to compare, as nothing tells which of the two is
  complete, or nothing may be cut; and the choice to trim this file all the same;
* the first and the last part of the song with the cut line, which can be moved;
* buttons to hear what goes and how the song starts or ends then;
* the reasons in plain words.

It reads and writes nothing itself: the page gives it the sound and answers its signals.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.domain.edge_silence import FRAME_SECONDS
from beatneat.ui.audio_trim_work import Finding, only_compared
from beatneat.ui.design_system import StateBadge
from beatneat.ui.help_widgets import ElidedLabel
from beatneat.ui.trim_waveform import Side, TrimWaveform, WaveformPart, clock

# A badge of the shared vocabulary for each confidence; the words are the finding's own.
CONFIDENCE_STATES: Final = {"sure": "ready", "likely": "approved", "check": "unresolved"}
CONFIDENCE_MEANING: Final = {
    "sure": "Exact silence, measured on the file itself.",
    "likely": "Near silence, with faint noise in it. Listen before you trim.",
    "check": "BeatNeat cannot tell for certain. Listen and decide.",
}
CHOOSE_A_SONG: Final = "Select a song to see and hear where it would be cut."
# What is at an end. That it is another song is never more than a guess.
REASON_WORDS: Final = {
    "silence": " of silence",
    "previous_song": ", maybe of the previous song",
    "next_song": ", maybe of the next song",
}
# What is shown around a cut, and how much of the kept song is played.
_AROUND_SECONDS: Final = 10.0
_LEAST_SECONDS: Final = 20.0
_HEAR_SECONDS: Final = 10.0
_LONGEST_HEARD_SECONDS: Final = 60.0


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
        return " ".join((f"Another copy is in your library: {name}.", *item["reasons"][:1]))
    return (
        f"Another copy is in your library: {name}. It is shorter at this place, and BeatNeat can't "
        "tell which of the two is complete. Compare them before you trim."
    )


def _button(text: str, name: str, description: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(name)
    button.setAccessibleName(text)
    if description:
        button.setToolTip(description)
    button.setMinimumHeight(24)
    if text.startswith("Play"):
        button.setProperty("actionIcon", "play")
    return button


class _Edge(QWidget):
    """One end of the song: its sound, where it is cut, and the buttons to hear it."""

    moved = Signal(str, float)
    reset = Signal(str)
    play = Signal(float, float)

    def __init__(self, side: Side) -> None:
        super().__init__()
        self.side: Side = side
        self._length = 0.0
        self._reason = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.heading = ElidedLabel("", f"trim{side.capitalize()}Heading")
        self.heading.setProperty("typeStyle", "label")
        layout.addWidget(self.heading)
        self.waveform = TrimWaveform(side)
        self.waveform.cut_moved.connect(lambda seconds: self.moved.emit(side, seconds))
        layout.addWidget(self.waveform)
        row = QHBoxLayout()
        row.setSpacing(8)
        end = "start" if side == "start" else "end"
        self.hear_removed = _button(
            "Play what is removed",
            f"trim{side.capitalize()}PlayRemoved",
            f"Hear what the cut at the {end} takes away.",
        )
        self.hear_removed.setAccessibleName(f"Play what is removed at the {end}")
        self.hear_kept = _button(
            f"Play the new {end}",
            f"trim{side.capitalize()}PlayKept",
            f"Hear how the trimmed song {'starts' if side == 'start' else 'ends'}.",
        )
        self.put_back = _button(
            "Put back",
            f"trim{side.capitalize()}Reset",
            "Put the line where BeatNeat proposed it.",
        )
        self.put_back.setProperty("kind", "quiet")
        self.put_back.setAccessibleName(f"Put the cut at the {end} back")
        self.hear_removed.clicked.connect(self._play_removed)
        self.hear_kept.clicked.connect(self._play_kept)
        self.put_back.clicked.connect(lambda: self.reset.emit(side))
        for button in (self.hear_removed, self.hear_kept, self.put_back):
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)

    @property
    def cut(self) -> float | None:
        return self.waveform.cut

    def show_edge(self, item: Finding, cut: float | None, *, adjusted: bool) -> None:
        """Say what goes at this end; the sound follows with :meth:`show_sound`."""

        self._length = float(item["length_seconds"])
        self._reason = str(item[f"{self.side}_reason"] or "")
        self.hear_removed.setVisible(cut is not None)
        words = f"Play the {'new ' if cut is not None else ''}{self.side}"
        self.hear_kept.setText(words)
        self.hear_kept.setAccessibleName(words)
        self.hear_kept.setEnabled(True)
        self.put_back.setVisible(cut is not None and adjusted)
        self._describe(cut)

    def show_sound(
        self,
        levels: Sequence[float],
        cut: float | None,
        proposed: float | None,
        overlap: float,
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
            overlap=0.0 if adjusted else overlap,
        )

    def move_cut(self, cut: float, *, adjusted: bool) -> None:
        self.waveform.move_cut(cut)
        self.put_back.setVisible(adjusted)
        self._describe(cut)

    def describe_moved(self, cut: float) -> None:
        self.put_back.setVisible(True)
        self._describe(cut)

    def _removed(self, cut: float) -> float:
        return max(0.0, cut if self.side == "start" else self._length - cut)

    def _describe(self, cut: float | None) -> None:
        name = "Start" if self.side == "start" else "End"
        if cut is None:
            self.heading.setText(f"{name} of this file")
            return
        removed = self._removed(cut)
        what = REASON_WORDS.get(self._reason, "")
        words = f"{what} removed" if self._reason == "silence" else f" removed{what}"
        self.heading.setText(f"{name}: {removed:.1f} s{words}")
        for button, possible in (
            (self.hear_removed, removed >= 0.05),
            (self.hear_kept, removed < self._length),
        ):
            button.setEnabled(possible)

    def _play_removed(self) -> None:
        cut = self.cut
        if cut is None:
            return
        removed = min(self._removed(cut), _LONGEST_HEARD_SECONDS)
        self.play.emit(max(0.0, cut - removed) if self.side == "start" else cut, removed)

    def _play_kept(self) -> None:
        if self.side == "start":
            self.play.emit(self.cut or 0.0, _HEAR_SECONDS)
        else:
            end = self._length if self.cut is None else self.cut
            start = max(0.0, end - _HEAR_SECONDS)
            self.play.emit(start, end - start)


class TrimDetail(QScrollArea):
    """The selected finding. ``cut_changed`` gives the end ("start" or "end") and the new place
    in seconds; ``play_requested`` the place to play from and for how long."""

    cut_changed = Signal(str, float)
    cut_reset = Signal(str)
    play_requested = Signal(float, float)
    stop_requested = Signal()
    copies_requested = Signal()
    duplicates_requested = Signal()
    # Trim this file although the other copy comes first, or no longer.
    anyway_chosen = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("audioTrimDetail")
        self.setAccessibleName("The selected song")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        self._layout = QVBoxLayout(content)
        self._layout.setContentsMargins(0, 8, 8, 4)
        self._layout.setSpacing(8)

        self.empty = QLabel(CHOOSE_A_SONG)
        self.empty.setObjectName("audioTrimDetailEmpty")
        self.empty.setProperty("typeStyle", "caption")
        self.empty.setWordWrap(True)
        self._layout.addWidget(self.empty)

        self._shown = QWidget()
        layout = QVBoxLayout(self._shown)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._layout.addWidget(self._shown)
        self._layout.addStretch(1)

        title = QHBoxLayout()
        title.setSpacing(10)
        self.title = ElidedLabel("", "audioTrimSongTitle")
        self.title.setProperty("typeStyle", "heading")
        title.addWidget(self.title, 1)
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
        sound = QHBoxLayout()
        sound.setSpacing(20)
        for edge in self.edges.values():
            edge.moved.connect(self._edge_moved)
            edge.reset.connect(self.cut_reset)
            edge.play.connect(self.play_requested)
            sound.addWidget(edge, 1, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(sound)

        self._playing = QWidget()
        playing = QHBoxLayout(self._playing)
        playing.setContentsMargins(0, 0, 0, 0)
        playing.setSpacing(10)
        self.playback = ElidedLabel("", "audioTrimPlayback")
        self.stop_button = _button("Stop", "audioTrimStop", "Stop playing.")
        self.stop_button.clicked.connect(self.stop_requested)
        playing.addWidget(self.stop_button)
        playing.addWidget(self.playback, 1)
        layout.addWidget(self._playing)
        self._playing.hide()

        self.reasons = QLabel()
        self.reasons.setObjectName("audioTrimReasons")
        self.reasons.setAccessibleName("Why this cut is proposed")
        self.reasons.setTextFormat(Qt.TextFormat.PlainText)
        self.reasons.setWordWrap(True)
        self.reasons.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        layout.addWidget(self.reasons)
        self.clear()

    def _build_copy_offer(self) -> QFrame:
        self.copy_offer = QFrame()
        self.copy_offer.setObjectName("audioTrimCopyOffer")
        row = QHBoxLayout(self.copy_offer)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(10)
        self.copy_text = QLabel()
        self.copy_text.setObjectName("audioTrimCopyText")
        self.copy_text.setTextFormat(Qt.TextFormat.PlainText)
        self.copy_text.setWordWrap(True)
        self.copy_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.anyway = QCheckBox("Trim this file anyway")
        self.anyway.setObjectName("audioTrimAnyway")
        self.anyway.setMinimumHeight(24)
        self.anyway.setToolTip(
            "Trim selected leaves this file out until you tick this. The other copy stays as it is."
        )
        self.anyway.clicked.connect(self.anyway_chosen)
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(self.copy_text)
        words.addWidget(self.anyway)
        row.addLayout(words, 1)
        self.copies_button = _button(
            "Show both in Library",
            "audioTrimShowCopies",
            "Show this file and the other copy side by side in Library.",
        )
        self.copies_button.clicked.connect(self.copies_requested)
        self.duplicates_button = _button(
            "Open Duplicates",
            "audioTrimOpenDuplicates",
            "Compare copies and keep the best one with the duplicate tools.",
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
        self.title.setText(song_name(item))
        self.file.setText(str(item["path"]))
        for key, badge in self._badges.items():
            badge.setVisible(key == item["confidence"])
            badge.setText(str(item["confidence_label"]))
            badge.setAccessibleName(str(item["confidence_label"]))
            badge.setAccessibleDescription(CONFIDENCE_MEANING[key])
            badge.setToolTip(CONFIDENCE_MEANING[key])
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
        cut_somewhere = any(place is not None for place in cuts.values())
        for side, edge in self.edges.items():
            # The end nothing happens to would only take the other one's room.
            edge.setVisible(cuts[side] is not None or not cut_somewhere)
            edge.show_edge(item, cuts[side], adjusted=moved[side])
            edge.waveform.show_message("Reading the sound…")
        # The first one stands beside the other copy's name then.
        reasons = item["reasons"][1:] if only_compared(item) else item["reasons"]
        self.reasons.setText("\n".join(f"• {reason}" for reason in reasons))
        self.verticalScrollBar().setValue(0)

    def show_sound(
        self,
        item: Finding,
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
                float(item.get(f"overlap_{side}_seconds") or 0.0),
                adjusted=moved[side],
            )

    def show_sound_problem(self, text: str) -> None:
        for edge in self.edges.values():
            edge.waveform.show_message(text)

    def move_cut(self, side: Side, seconds: float, *, adjusted: bool) -> None:
        self.edges[side].move_cut(seconds, adjusted=adjusted)

    def set_playback(self, text: str, *, active: bool) -> None:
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
    return f"{removed:.1f} s · {'silence' if reason == 'silence' else 'maybe another song'}"


def length_words(item: Finding, kept: float) -> str:
    length = float(item["length_seconds"])
    if length <= 0:
        return "—"
    if kept >= length:
        return clock(length, tenths=True)
    return f"{clock(length, tenths=True)} → {clock(kept, tenths=True)}"


__all__ = [
    "CHOOSE_A_SONG",
    "CONFIDENCE_STATES",
    "TrimDetail",
    "length_words",
    "removed_words",
    "song_name",
]
