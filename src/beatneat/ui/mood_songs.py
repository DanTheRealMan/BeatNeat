"""The tracks of the Mood tool: their readings in words and their places on the map (0.9.10).

``MoodSong`` is one item of ``library.mood.readings``. The list shows it as a row, the pane in
full, and the map as a dot. ``MoodSongs`` holds every track of the map and answers what a corner
or a box holds. Nothing here touches a widget, so a worker prepares a whole Library.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from operator import attrgetter
from pathlib import PureWindowsPath
from typing import Any, Final, Literal, overload

from beatneat.application.gui_yield import pause_for_gui
from beatneat.audio.mood_calibration import MOOD_CONFIDENCE_BAR
from beatneat.audio.mood_profile import CALIBRATION
from beatneat.domain.musical_tag_values import MOODS
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.measuring_parts import MeasureRow
from beatneat.ui.messages_tools_audio import SOUND_UNKNOWN
from beatneat.ui.tool_left_open import CHANGED, UNREACHABLE, UNREADABLE, LeftOpen
from beatneat.ui.tool_model import Change

type AxisName = Literal["energy", "valence"]

UNKNOWN: Final = "Unknown"
ENERGY_BANDS: Final = ("Low", "High")
FEEL_BANDS: Final = ("Negative", "Positive")
# The four corners of the map: what energy and feel together say.
CORNERS: Final[Mapping[tuple[str, str], str]] = {
    ("High", "Positive"): "Upbeat",
    ("High", "Negative"): "Tense",
    ("Low", "Positive"): "Calm",
    ("Low", "Negative"): "Melancholy",
}
BANDS_OF: Final[Mapping[str, tuple[str, str]]] = {mood: bands for bands, mood in CORNERS.items()}

_WORDS: Final[Mapping[str, Message]] = {
    "Low": words.MOOD_BAND_LOW,
    "High": words.MOOD_BAND_HIGH,
    "Negative": words.MOOD_BAND_NEGATIVE,
    "Positive": words.MOOD_BAND_POSITIVE,
    UNKNOWN: words.MOOD_BAND_UNKNOWN,
    "Upbeat": words.RECIPE_PREVIEW_UPBEAT,
    "Tense": words.RECIPE_PREVIEW_TENSE,
    "Calm": words.RECIPE_PREVIEW_CALM,
    "Melancholy": words.RECIPE_PREVIEW_MELANCHOLY,
}
_SIDES: Final[Mapping[str, Message]] = {
    "Upbeat": words.TOOL_MOOD_CORNER_UPBEAT,
    "Tense": words.TOOL_MOOD_CORNER_TENSE,
    "Calm": words.TOOL_MOOD_CORNER_CALM,
    "Melancholy": words.TOOL_MOOD_CORNER_MELANCHOLY,
}
_REASONS: Final[Mapping[str, Message]] = {
    "source_changed": words.AUDIO_TEMPO_CHANGED,
    "unavailable": words.AUDIO_TEMPO_UNAVAILABLE,
    "unsupported_format": words.AUDIO_TEMPO_UNSUPPORTED,
    "read_failed": words.AUDIO_TEMPO_UNREADABLE,
    "tag_read_failed": words.AUDIO_TEMPO_UNREADABLE,
    "decode_failed": SOUND_UNKNOWN,
    "too_short_or_unknown": words.AUDIO_TEMPO_TOO_SHORT,
    "insufficient_signal": words.AUDIO_TEMPO_SIGNAL,
}
# Why a chosen file was left out before the measurement started.
REASONS_BEFORE: Final[Mapping[str, Message]] = {
    "unavailable": words.TAGS_LEFT_NOT_AT_SCAN,
    "gone": words.TOOL_MOOD_NOT_THERE,
    "not_in_library": words.TOOL_MOOD_NOT_IN_LIBRARY,
    "unsupported_format": words.AUDIO_TEMPO_UNSUPPORTED,
    "measured_already": words.TOOL_MOOD_MEASURED_ALREADY,
}
# So many of the tracks that are left out are named, each with its reason.
# Unsure readings stay within this distance of the middle: the hatched 40 to 60% of the map.
UNSURE: Final = 0.1
# A reading this unsure or less stands on the middle line.
_GUESS: Final = 0.3
# A sure dot never touches the edge.
_FARTHEST: Final = 0.485
# A large Library is shaded in so many fields across and up.
FIELDS: Final = 50
_NOWHERE: Final = -1
# What makes the kind of a track (see ``MoodSongs``), besides whether it was read.
_FACTS: Final = attrgetter(
    "group", "mood", "energy.band", "energy.confirmed", "feel.band", "feel.confirmed"
)
_REVIEW: Final = attrgetter("review_id")
# So many tracks at a time, then the window gets its turn.
_TURN: Final = 1_000


def word(value: str) -> str:
    """A band or a mood in the shown language. The service's own values stay English."""

    found = _WORDS.get(value)
    return found() if found is not None else value


def percent_of(confidence: float) -> int:
    """Cut off, never rounded up: 79.7% is not the 80% from which a reading is sure."""

    return math.floor(100 * confidence + 1e-9)


def corner_words(mood: str) -> str:
    """What a corner means: "low energy, positive"."""

    return _SIDES[mood]()


@dataclass(frozen=True, slots=True)
class Axis:
    """One measured axis and what the person confirmed. ``high`` is the side it is closer to."""

    band: str | None
    confidence: float | None
    confirmed: str | None
    high: bool = False

    @property
    def shown(self) -> str:
        """The band that counts: the confirmed one, else the measured one if it is sure."""

        return self.confirmed or self.band or UNKNOWN

    @property
    def percent(self) -> int | None:
        return None if self.confidence is None else percent_of(self.confidence)

    def text(self) -> str:
        if self.confirmed is not None:
            return words.TOOL_MOOD_BAND_CONFIRMED(band=word(self.confirmed))
        percent = self.percent
        if percent is None:
            return ""
        return words.MOOD_BAND_PERCENT(band=word(self.band or UNKNOWN), percent=percent)

    def place(self) -> float | None:
        """Where it stands from 0 to 1. The surer, the farther from the middle. Everything that is
        not sure stays in the hatched middle."""

        if self.confidence is None and self.confirmed is None:
            return None
        sure = self.confidence or 0.0
        if self.confirmed is not None or self.band is not None:
            rest = max(0.0, sure - MOOD_CONFIDENCE_BAR) / (1 - MOOD_CONFIDENCE_BAR)
            away = min(_FARTHEST, UNSURE + 0.012 + (_FARTHEST - UNSURE) * rest)
        else:
            away = UNSURE * max(0.0, min(1.0, (sure - _GUESS) / (MOOD_CONFIDENCE_BAR - _GUESS)))
        return 0.5 + away if self.high else 0.5 - away


def _axis(item: Mapping[str, Any], name: AxisName, bands: tuple[str, str], split: float) -> Axis:
    band, confirmed = item[f"{name}_band"], item[f"confirmed_{name}"]
    raw = item[f"{name}_raw"]
    side = confirmed or band
    high = side == bands[1] if side is not None else raw is not None and raw > split
    return Axis(band, item[f"{name}_confidence"], confirmed, high)


@dataclass(frozen=True, slots=True)
class MoodSong:
    """One track with its reading. ``path`` names it on the page."""

    path: str
    title: str
    artist: str
    album: str
    group: str
    energy: Axis
    feel: Axis
    mood: str | None = None
    mood_confidence: float | None = None
    mood_tag: str = ""
    track_id: int | None = None
    review_id: str | None = None
    # Why the track has no reading.
    outcome: str | None = None

    @property
    def name(self) -> str:
        return (
            words.TOOL_MOOD_NAMED(title=self.title, artist=self.artist)
            if self.artist
            else self.title
        )

    @property
    def read(self) -> bool:
        return self.review_id is not None

    @property
    def fills(self) -> bool:
        """Its mood tag is empty and a mood is suggested."""

        return self.group == "suggested"

    @property
    def corner(self) -> str | None:
        """The suggested mood for an empty tag, otherwise the corner of the two bands."""

        if self.fills and self.mood in BANDS_OF:
            return self.mood
        return CORNERS.get((self.energy.shown, self.feel.shown))

    @property
    def to_confirm(self) -> bool:
        """It has a sure band that is not confirmed yet."""

        return any(
            axis.band is not None and axis.confirmed is None for axis in (self.energy, self.feel)
        )

    @property
    def unsure(self) -> bool:
        """It has a reading, and one side of it is neither sure nor confirmed."""

        return self.read and UNKNOWN in {self.energy.shown, self.feel.shown}

    def reason(self) -> str:
        found = _REASONS.get(self.outcome or "")
        return found() if found is not None else words.TOOL_MOOD_NOT_READ()

    def confirmed(self, review_id: str, energy: str | None, feel: str | None) -> MoodSong:
        """This track after its bands were confirmed (None: left as they were)."""

        changed = replace(
            self,
            review_id=review_id,
            energy=_choose(self.energy, energy, ENERGY_BANDS, self.energy.high),
            feel=_choose(self.feel, feel, FEEL_BANDS, self.feel.high),
        )
        if self.group in {"suggested", "tagged"}:
            return changed
        if changed.to_confirm:
            group = "to_confirm"
        elif changed.energy.confirmed or changed.feel.confirmed:
            group = "confirmed"
        else:
            group = "unknown"
        return replace(changed, group=group)


# A question about what makes a kind of track (see ``MoodSongs``): its group, suggestion or bands.
type KindTest = Callable[[MoodSong], object]


def _choose(axis: Axis, choice: str | None, bands: tuple[str, str], high: bool) -> Axis:
    if choice is None:
        return axis
    confirmed = None if choice == UNKNOWN else choice
    side = confirmed or axis.band
    return replace(axis, confirmed=confirmed, high=side == bands[1] if side else high)


def song_of(item: Mapping[str, Any]) -> MoodSong:
    """The track of one item of ``library.mood.readings``."""

    path = str(item["path"])
    return MoodSong(
        path,
        str(item["title"] or "") or PureWindowsPath(path).name,
        str(item["artist"] or ""),
        str(item["album"] or ""),
        str(item["group"]),
        _axis(item, "energy", ENERGY_BANDS, CALIBRATION.energy_sign_split),
        _axis(item, "valence", FEEL_BANDS, CALIBRATION.valence_sign_split),
        item["mood"],
        item["mood_confidence"],
        str(item["mood_tag"] or ""),
        item["track_id"],
        item["review_id"],
        item["outcome"],
    )


def tag_cell(song: MoodSong) -> str | Change:
    """The mood tag column: what the file has, what is suggested, or why there is nothing."""

    if song.fills and song.mood:
        return Change("", word(song.mood))
    if song.group == "tagged":
        return song.mood_tag or words.TOOL_MOOD_TAGGED()
    return "" if song.read else song.reason()


def row_of(song: MoodSong) -> MeasureRow:
    """The track as a row of the list."""

    return MeasureRow(
        song.path,
        song.group,
        (song.name, song.energy.text(), song.feel.text(), tag_cell(song)),
        writes=song.fills,
        # Low before High, and the surest at either end.
        sort=(None, song.energy.place(), song.feel.place(), None),
        data=song,
    )


class MoodSongs:
    """Every track of the map. A pick is a set of positions in ``songs``.

    The window asks for the numbers of a pick at each click, and a pick can hold the whole Library.
    So the worker that makes this notes the kind of each track (``examples`` has one track of each)
    and its field: a pick is counted by those, and no track is looked at again."""

    def __init__(self, songs: Iterable[MoodSong], counts: Mapping[str, int] | None = None) -> None:
        self.songs: list[MoodSong] = []
        self.counts = dict(counts or {})
        # Feel across, energy up. None: nothing was measured, so the track is only in the table.
        self.places: list[tuple[float, float] | None] = []
        self.examples: list[MoodSong] = []
        self._kinds: list[int] = []
        self._kind_at: dict[tuple[object, ...], int] = {}
        self._fields: list[int] = []
        for song in songs:
            pause_for_gui()  # A worker makes these for the whole Library.
            self.songs.append(song)
            self.places.append(_place(song))
        for at in range(0, len(self.songs), _TURN):
            pause_for_gui()
            self._kinds += self._kinds_of(self.songs[at : at + _TURN])
            self._fields += _fields_of(self.places[at : at + _TURN], FIELDS)
        # The tracks of each corner.
        self.corners: dict[str, frozenset[int]] = {mood: self._corner(mood) for mood in MOODS}
        self._count()

    def suggested_count(self, mood: str) -> int:
        return self._suggested[mood]

    def _corner(self, mood: str) -> frozenset[int]:
        return frozenset(self.which(range(len(self.songs)), lambda song: song.corner == mood))

    def _count(self) -> None:
        self._suggested = {
            mood: sum(n for song, n in self.tally(chosen) if song.fills and song.mood == mood)
            for mood, chosen in self.corners.items()
        }
        # How many tracks the map can show, and why it can't show the others: the most frequent
        # reason first.
        self.missing = dict(
            Counter(
                [
                    song.reason()
                    for song, place in zip(self.songs, self.places, strict=True)
                    if place is None
                ]
            ).most_common()
        )
        self.drawn = len(self.places) - sum(self.missing.values())
        self._shades = _counted(self._fields)

    def _kinds_of(self, songs: Sequence[MoodSong]) -> list[int]:
        """The kind of each. Tracks of one kind have the same group, the same suggestion and the
        same bands. Whatever is counted of a pick may depend on nothing else."""

        known, found = self._kind_at, []
        read = [review is not None for review in map(_REVIEW, songs)]
        for at, facts in enumerate(zip(map(_FACTS, songs), read, strict=True)):
            if (kind := known.get(facts)) is None:
                kind = known[facts] = len(self.examples)
                self.examples.append(songs[at])
            found.append(kind)
        return found

    def tally(self, chosen: Iterable[int]) -> list[tuple[MoodSong, int]]:
        """A track of each kind in ``chosen``, and how many of that kind it holds."""

        kinds = Counter(map(self._kinds.__getitem__, chosen))
        return [(self.examples[kind], n) for kind, n in kinds.items()]

    def which(self, chosen: Iterable[int], test: KindTest) -> list[int]:
        """Those of ``chosen`` whose kind passes ``test``, in the same order."""

        kinds = self._kinds
        wanted = {kind for kind, song in enumerate(self.examples) if test(song)}
        return [at for at in chosen if kinds[at] in wanted]

    def __len__(self) -> int:
        return len(self.songs)

    def in_box(self, first: tuple[float, float], last: tuple[float, float]) -> frozenset[int]:
        """The tracks between two places of the map, whichever corners those are."""

        left, right = sorted((first[0], last[0]))
        low, high = sorted((first[1], last[1]))
        return frozenset(
            [
                at
                for at, place in enumerate(self.places)
                if place is not None and left <= place[0] <= right and low <= place[1] <= high
            ]
        )

    def fields(self, across: int, chosen: Collection[int] | None = None) -> dict[int, int]:
        """How many tracks stand in each field of an ``across`` by ``across`` grid, by
        ``row * across + column`` with row 0 at the bottom. ``chosen`` counts only those."""

        if across == FIELDS:
            if chosen is None:
                return dict(self._shades)
            return _counted(map(self._fields.__getitem__, chosen))
        places = self.places if chosen is None else map(self.places.__getitem__, chosen)
        return _counted(_fields_of(places, across))

    def replace(self, changed: Mapping[str, MoodSong]) -> MoodSongs:
        """The same tracks in the same order, some with another reading. A pick stays valid."""

        made = MoodSongs((), self.counts)
        made.songs, made.places = list(self.songs), list(self.places)
        made.examples, made._kind_at = list(self.examples), dict(self._kind_at)
        made._kinds, made._fields = list(self._kinds), list(self._fields)
        out: dict[str, set[int]] = {mood: set() for mood in MOODS}
        into: dict[str, set[int]] = {mood: set() for mood in MOODS}
        for at in [at for at, song in enumerate(self.songs) if song.path in changed]:
            song, new = self.songs[at], changed[self.songs[at].path]
            made.songs[at], made.places[at] = new, _place(new)
            made._kinds[at : at + 1] = made._kinds_of([new])
            made._fields[at : at + 1] = _fields_of([made.places[at]], FIELDS)
            if song.corner is not None:
                out[song.corner].add(at)
            if new.corner is not None:
                into[new.corner].add(at)
        made.corners = {
            mood: (chosen - out[mood]) | into[mood] if out[mood] or into[mood] else chosen
            for mood, chosen in self.corners.items()
        }
        made._count()
        return made

    def moods(self, chosen: Iterable[int]) -> dict[str, int]:
        """How many of the chosen tracks each suggested mood would be written to."""

        found: Counter[str] = Counter()
        for song, n in self.tally(chosen):
            if song.fills and song.mood:
                found[song.mood] += n
        return {mood: found[mood] for mood in MOODS if mood in found}


class MoodPick:
    """The picked tracks of ``songs``. Its numbers are counted by kind, and a track is only looked
    up when somebody asks for it: a pick can hold a whole Library. It never changes, so a worker
    can go through it while the person picks others."""

    def __init__(self, songs: MoodSongs, chosen: frozenset[int]) -> None:
        self.songs, self.chosen = songs, chosen
        self._kinds = songs.tally(chosen)

    def __len__(self) -> int:
        return len(self.chosen)

    def count(self, test: KindTest) -> int:
        """How many of them pass. ``test`` may ask only for what makes a kind."""

        return sum(n for song, n in self._kinds if test(song))

    def which(self, test: KindTest) -> list[MoodSong]:
        """Those that ``count`` counts, in the order they were read."""

        songs = self.songs
        return [songs.songs[at] for at in songs.which(sorted(self.chosen), test)]

    def first(self, n: int) -> list[MoodSong]:
        """The first ``n`` of them, in the order they were read."""

        return [self.songs.songs[at] for at in sorted(self.chosen)[:n]]


class PickedPart[T](Sequence[T]):
    """The tracks of a pick that pass ``test``, each ``made`` into what a step works with. How many
    they are is known at once, and stays: nothing that the person picks later changes them. They
    are only made when a step goes through them."""

    def __init__(self, pick: MoodPick, test: KindTest, make: Callable[[MoodSong], T]) -> None:
        self._pick, self._test, self._make = pick, test, make
        self._n = pick.count(test)
        self._songs: list[MoodSong] | None = None

    @property
    def songs(self) -> list[MoodSong]:
        if self._songs is None:
            self._songs = self._pick.which(self._test)
        return self._songs

    def __len__(self) -> int:
        return self._n

    @overload
    def __getitem__(self, at: int) -> T: ...
    @overload
    def __getitem__(self, at: slice) -> list[T]: ...
    def __getitem__(self, at: int | slice) -> T | list[T]:
        if isinstance(at, slice):
            return [self._make(song) for song in self.songs[at]]
        return self._make(self.songs[at])

    def __iter__(self) -> Iterator[T]:
        return map(self._make, self.songs)

    def __eq__(self, other: object) -> bool:
        """The same tracks, whatever is known of them now."""

        if self is other:
            return True
        if not isinstance(other, PickedPart):
            return NotImplemented
        return len(self) == len(other) and self.paths() == other.paths()

    __hash__ = None  # type: ignore[assignment]

    def paths(self) -> frozenset[str]:
        return frozenset([song.path for song in self.songs])


def _fields_of(places: Iterable[tuple[float, float] | None], across: int) -> list[int]:
    return [
        _NOWHERE if place is None else int(place[1] * across) * across + int(place[0] * across)
        for place in places
    ]


def _counted(fields: Iterable[int]) -> dict[int, int]:
    found = Counter(fields)
    found.pop(_NOWHERE, None)
    return dict(found)


def _place(song: MoodSong) -> tuple[float, float] | None:
    across, up = song.feel.place(), song.energy.place()
    if song.fills and song.mood and song.mood in BANDS_OF:
        energy, feel = BANDS_OF[song.mood]

        # The second check may disagree with either axis. Put a suggested song with the
        # other songs it will be written with, keeping its measured values in the inspector.
        def side(value: float | None, high: bool) -> float:
            distance = max(UNSURE + 0.012, abs((value if value is not None else 0.5) - 0.5))
            return 0.5 + distance if high else 0.5 - distance

        return side(across, feel == "Positive"), side(up, energy == "High")
    if across is None and up is None:
        return None
    return (0.5 if across is None else across, 0.5 if up is None else up)


# The tool's own reasons in words. The others are those of every tool page (``tool_left_open``).
OPEN_WORDS: Final[Mapping[str, Message]] = {
    "too_short": words.TOOL_MOOD_OPEN_TOO_SHORT,
    "signal": words.TOOL_MOOD_OPEN_SIGNAL,
    "format": words.TOOL_MOOD_OPEN_FORMAT,
    "not_listed": words.TOOL_MOOD_OPEN_NOT_LISTED,
    "not_measured": words.TOOL_MOOD_OPEN_NOT_MEASURED,
    "unsure": words.TOOL_MOOD_OPEN_UNSURE,
}
# What the service calls them.
_OPEN: Final[Mapping[str, str]] = {
    "unavailable": UNREACHABLE,
    "read_failed": UNREADABLE,
    "tag_read_failed": UNREADABLE,
    "decode_failed": UNREADABLE,
    "source_changed": CHANGED,
    "too_short_or_unknown": "too_short",
    "insufficient_signal": "signal",
    "unsupported_format": "format",
    "not_in_library": "not_listed",
    "not_measured": "not_measured",
    # The measurement ended before them.
    "not_reached": "not_measured",
}


def open_of(
    left_open: Mapping[str, Any],
    not_measured: Iterable[Mapping[str, Any]] = (),
    other_formats: int = 0,
) -> LeftOpen:
    """What a measurement, or the saved readings, left open: the numbers of
    ``library.mood.readings`` (``left_open``), the chosen files that no measurement took
    (``not_measured`` of its result), and how many tracks of its scope have a format it can't
    measure (with those of the chosen files)."""

    unread: Counter[str] = Counter()
    for reason, tracks in (left_open.get("unread") or {}).items():
        unread[_OPEN.get(reason, UNREADABLE)] += int(tracks)
    for item in not_measured:
        # One that is measured already has its answer, and one that is gone needs none.
        if (reason := str(item["status"])) not in {"measured_already", "gone"}:
            unread[_OPEN.get(reason, UNREADABLE)] += 1
    if other_formats > unread["format"]:
        unread["format"] = other_formats
    reasons = {reason: tracks for reason, tracks in unread.most_common() if tracks}
    # These were read, have no mood tag, and no mood is suggested for them.
    unsure = int(left_open.get("without_mood") or 0)
    return LeftOpen(sum(reasons.values()), unsure, reasons, {"unsure": unsure} if unsure else {})


def moods_text(moods: Mapping[str, int] | Sequence[tuple[str, int]]) -> str:
    """ "Calm 12, Tense 3"."""

    pairs = moods.items() if isinstance(moods, Mapping) else moods
    return ", ".join(words.TOOL_MOOD_COUNTED(mood=word(mood), n=n) for mood, n in pairs)


__all__ = [
    "BANDS_OF",
    "CORNERS",
    "ENERGY_BANDS",
    "FEEL_BANDS",
    "FIELDS",
    "OPEN_WORDS",
    "REASONS_BEFORE",
    "UNKNOWN",
    "UNSURE",
    "Axis",
    "KindTest",
    "MoodPick",
    "MoodSong",
    "MoodSongs",
    "PickedPart",
    "corner_words",
    "moods_text",
    "open_of",
    "percent_of",
    "row_of",
    "song_of",
    "tag_cell",
    "word",
]
