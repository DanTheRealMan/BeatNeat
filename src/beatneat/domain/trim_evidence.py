"""When the start or the end of a file is another song: evidence and guards (0.9.1).

A recording from the radio can hold the last seconds of the song before it, or the first ones of
the next. Cutting music that belongs to the song is the one mistake that matters, so
:func:`judge_recording` first looks for every reason to leave the file alone, then weighs what
speaks for another song, and puts the result in plain words. **What it finds is always a question
for a person ("Check it yourself"), never Sure or Likely**: no sound, no tag and no other file
proves that music at an edge is not the song's own.

**Left alone** (:data:`HELD_TEXT` says each one in words): live recordings and applause, speech,
medleys and mixes, albums that play on from track to track, another version of the song, a lead-in
or a lead-out that another copy has too, a file that begins or ends naturally at that edge, a track
after a silence at the end (a hidden track), sound that goes on like the song itself, and a file as
long as its recording.

**A longer start or end than the other copy has is no evidence.** An extended mix, an album version
and a copy that lost its first seconds all look like that. A question needs a break between the two
songs and a sound of its own for the other one, or:

* **The shift** (:func:`recorders_shift`) against another copy: another song at one edge and about
  as much of the own song missing at the other, both in the middle of sound, while the copy begins
  and ends naturally.
* At least :data:`SAME_SHIFT_FILES` other songs of the same folder with about the same shift. An
  album whose songs have openings of their own looks the same.

Without another copy more has to speak for it (:func:`_points`).

**The other copy comes first.** Two files alone never tell which of them is the damaged one, so the
finding asks to ``compare`` them, and the cut is made only for somebody who asks for it.

**Shown, and never cut.** Speech and the right length hold the cut. They do not hide a file that has
something else at one end and lacks about as much at the other (at least :data:`SHIFTED_SECONDS`
each) beside a copy that begins and ends naturally: that one is shown to ``compare``, without a cut.
The copy is called complete only when it is as long as the recording. Otherwise it may be the one
that lost its first seconds.

Pure rules: nothing here reads a file or the database.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

type TrimConfidence = Literal["sure", "likely", "check"]
TRIM_CONFIDENCES: Final[tuple[TrimConfidence, ...]] = ("sure", "likely", "check")
CONFIDENCE_LABELS: Final[Mapping[TrimConfidence, str]] = {
    "sure": "Sure",
    "likely": "Likely",
    "check": "Check it yourself",
}
# What a finding offers: the cut, or to compare this file with another copy first. Then the cut is
# made only for a person who asks for it, and there may be none.
type TrimOffer = Literal["trim", "compare"]
type HeldReason = Literal[
    "length_matches",
    "live",
    "medley",
    "continuous_album",
    "other_version",
    "longer_version",
    "other_copy_has_it",
    "own_lead",
    "spoken_intro",
    "hidden_track",
    "same_song",
    "silence_belongs",
    "between_movements",
    "unclear",
]
HELD_TEXT: Final[Mapping[HeldReason, str]] = {
    "length_matches": "As long as its recording: left alone",
    "live": "A live recording: applause and talk belong to it",
    "medley": "A medley or a mix: its songs belong together",
    "continuous_album": "Its album plays on from track to track",
    "other_version": "Another version of the song than the other copy",
    "longer_version": "It only starts earlier or goes on longer than another copy",
    "other_copy_has_it": "Another copy has the same start or end",
    "own_lead": "The song's own lead-in or ending",
    "spoken_intro": "Speech or a bare beat, which can belong to the song",
    "hidden_track": "A hidden track after a silence belongs to the album",
    "same_song": "It sounds like the same song going on",
    "silence_belongs": "Its name says that silence belongs to it",
    "between_movements": "The pause between two movements of one work",
    "unclear": "Nothing certain enough to show",
}

# How far a file's length may be from its recording's and still match it.
LENGTH_MATCH_SECONDS: Final = 3.0
# Less of another song than this is not reported: differences between masters reach it.
MINIMUM_EXTRA_SECONDS: Final = 2.0
# The other end must be missing this much to be a recorder's shift.
MINIMUM_MISSING_SECONDS: Final = 2.5
# A file moved by this much at both ends is shown beside its complete copy, though nothing is cut.
SHIFTED_SECONDS: Final = 5.0
# And by about as much: a longer version that stops too early lacks far less than it has more.
_ABOUT_AS_MUCH: Final = 2 / 3
# A file more than this much longer than its recording is another version or a whole show.
MAXIMUM_EXCESS_SECONDS: Final = 90.0
# A recorder moves both ends by the same time; a pause or a crossfade takes a part of it away.
_MISSING_SHARE: Final = 0.4
_MISSING_AT_MOST: Final = 1.6
# The witnesses in the same folder: how many, and how far their shifts may lie apart.
SAME_SHIFT_FILES: Final = 2
_SAME_SHIFT_SECONDS: Final = 3.0
_SAME_SHIFT_SHARE: Final = 0.25
# Music after this much silence at the end of a track is a hidden track.
_HIDDEN_AFTER_SECONDS: Final = 2.0
_HEARD_SECONDS: Final = 0.7
_PAUSE_SECONDS: Final = 0.10
_SPEECH_SHARE: Final = 0.60
_NOISE_SHARE: Final = 0.45
_OTHER_TIMBRE_DB: Final = 6.0
_OTHER_HARMONY: Final = 0.30
_SAME_TIMBRE_DB: Final = 4.0
_SAME_HARMONY: Final = 0.70
_LOW_BIT_RATE_KBPS: Final = 128


@dataclass(frozen=True, slots=True)
class SoundChange:
    """How two stretches differ: the shape of their spectrum, their pitch classes (1: the same),
    and the tempo and key of each where they are clear."""

    timbre_db: float
    harmony: float | None = None
    tempos: tuple[float | None, float | None] = (None, None)
    keys: tuple[str | None, str | None] = (None, None)

    @property
    def other_tempo(self) -> bool:
        first, second = self.tempos
        if first is None or second is None:
            return False
        ratio = max(first, second) / min(first, second)
        return all(abs(ratio / step - 1) > 0.06 for step in (1.0, 1.5, 2.0, 3.0))

    @property
    def other_key(self) -> bool:
        first, second = self.keys
        return (
            first is not None
            and second is not None
            and first != second
            and (self.harmony is None or self.harmony < _SAME_HARMONY)
        )

    @property
    def different(self) -> bool:
        return (
            self.timbre_db >= _OTHER_TIMBRE_DB
            or (self.harmony is not None and self.harmony < _OTHER_HARMONY)
            or (self.other_key and self.other_tempo)
        )

    @property
    def same(self) -> bool:
        return (
            self.timbre_db < _SAME_TIMBRE_DB
            and self.harmony is not None
            and self.harmony >= _SAME_HARMONY
            and not self.other_tempo
        )


@dataclass(frozen=True, slots=True)
class EdgeEvidence:
    """One edge of a file. ``extra_seconds`` is how long the file plays before the copy's song
    begins there (negative: the file begins inside the song, or stops before it ends)."""

    extra_seconds: float
    heard_seconds: float = 0.0
    other_ends_seconds: float = 0.0
    overlap_seconds: float = 0.0
    pause_seconds: float = 0.0
    abrupt: bool = False
    copy_natural: bool | None = None
    speech: float | None = None
    noise: float | None = None
    change: SoundChange | None = None

    @property
    def has_extra(self) -> bool:
        return self.extra_seconds >= MINIMUM_EXTRA_SECONDS and self.heard_seconds >= _HEARD_SECONDS

    @property
    def missing(self) -> bool:
        return self.extra_seconds <= -MINIMUM_MISSING_SECONDS and self.abrupt

    def missing_for(self, other: EdgeEvidence) -> bool:
        """This end misses about as much of the song as the ``other`` one has of another."""

        share = -self.extra_seconds / other.extra_seconds if other.extra_seconds > 0 else 0.0
        return self.missing and _MISSING_SHARE <= share <= _MISSING_AT_MOST

    @property
    def another_sound(self) -> bool:
        return self.change is not None and self.change.different

    @property
    def pause(self) -> bool:
        return self.pause_seconds >= _PAUSE_SECONDS


@dataclass(frozen=True, slots=True)
class RecordingFacts:
    """What is known about the file besides its sound."""

    file_seconds: float
    recording_seconds: float | None = None
    copy_seconds: float | None = None
    has_copy: bool = False
    clean_copies: int = 0
    other_copy_start: bool = False
    other_copy_end: bool = False
    joined_start: bool = False
    joined_end: bool = False
    continuous_album: bool = False
    live: bool = False
    medley: bool = False
    other_version: bool = False
    bit_rate_kbps: int | None = None
    # How many other songs of its folder show about the same shift against their copies.
    same_shift: int = 0

    @property
    def copy_is_odd(self) -> bool:
        """This file has the recording's length and the copy has not."""

        if self.recording_seconds is None or self.copy_seconds is None:
            return False
        return (
            abs(self.file_seconds - self.recording_seconds)
            <= LENGTH_MATCH_SECONDS
            < abs(self.copy_seconds - self.recording_seconds)
        )

    @property
    def copy_is_complete(self) -> bool:
        """The copy is as long as the recording. Other copies that agree with it prove nothing, nor
        do the neighbours: they may all be the singles beside an album whose songs have openings of
        their own."""

        if self.recording_seconds is None or self.copy_seconds is None:
            return False
        return abs(self.copy_seconds - self.recording_seconds) <= LENGTH_MATCH_SECONDS

    @property
    def excess_seconds(self) -> float | None:
        """How much longer the file is than its recording."""

        if self.recording_seconds is None:
            return None
        return self.file_seconds - self.recording_seconds

    @property
    def length_matches(self) -> bool:
        known = self.recording_seconds
        if known is None:
            known = self.copy_seconds
        return known is not None and abs(self.file_seconds - known) <= LENGTH_MATCH_SECONDS


@dataclass(frozen=True, slots=True)
class RecordingVerdict:
    """What to do with the edges of one file: leave it alone (``held``), or ask a person."""

    held: HeldReason | None = None
    cut_start: bool = False
    cut_end: bool = False
    offer: TrimOffer = "trim"
    reasons: tuple[str, ...] = ()


def _held(reason: HeldReason) -> RecordingVerdict:
    return RecordingVerdict(reason)


def recorders_shift(start: EdgeEvidence, end: EdgeEvidence) -> float | None:
    """The shift a late recorder leaves, against a copy: by how many seconds the recording was cut
    late (negative: early), or None when its edges do not show one (see the module)."""

    for edge, other, sign in ((start, end, 1), (end, start, -1)):
        if (
            edge.has_extra
            and edge.abrupt
            and other.missing_for(edge)
            and edge.copy_natural
            and other.copy_natural
            and (edge.pause or edge.another_sound)
        ):
            return sign * edge.extra_seconds
    return None


def same_shift(first: float, second: float) -> bool:
    """Whether two recordings were cut late (or early) by about the same time."""

    if first * second <= 0:
        return False
    apart = max(_SAME_SHIFT_SECONDS, _SAME_SHIFT_SHARE * max(abs(first), abs(second)))
    return abs(first - second) <= apart


# What holds a cut, but does not hide a moved file beside its copy. A file that only starts
# earlier is not among them: its own music may be what the other copy lost.
_ONLY_THE_CUT: Final[Mapping[HeldReason, str]] = {
    "spoken_intro": (
        "The other part holds speech or a bare beat, which can belong to a song, so nothing is cut."
    ),
    "length_matches": "The file is as long as {whole}, so nothing is cut.",
}
# What was measured: cut late or early, beside a copy that is proven to be complete or not.
_MOVED: Final[Mapping[tuple[bool, bool], str]] = {
    (True, True): (
        "This file starts with about {first} of something else and ends about {last} early. "
        "The other copy is complete."
    ),
    (False, True): (
        "This file starts about {first} late and ends with about {last} of something else. "
        "The other copy is complete."
    ),
    (True, False): (
        "This file starts with about {first} that the other copy doesn't have, and ends about "
        "{last} earlier. BeatNeat can't tell which of the two is complete."
    ),
    (False, False): (
        "This file starts about {first} later than the other copy, and goes on for about {last} "
        "after it. BeatNeat can't tell which of the two is complete."
    ),
}


def judge_recording(
    start: EdgeEvidence, end: EdgeEvidence, facts: RecordingFacts
) -> RecordingVerdict:
    """Whether either edge is another song (see the module)."""

    found = _judge_cuts(start, end, facts)
    why = None if found.held is None else _ONLY_THE_CUT.get(found.held)
    if why is None or not facts.has_copy or facts.copy_is_odd:
        return found
    shift = recorders_shift(start, end)
    first, last = abs(start.extra_seconds), abs(end.extra_seconds)
    least = max(SHIFTED_SECONDS, _ABOUT_AS_MUCH * max(first, last))
    if shift is None or min(first, last) < least:
        return found
    words = _MOVED[shift > 0, facts.copy_is_complete].format(
        first=f"{first:.0f} s", last=f"{last:.0f} s"
    )
    whole = "its recording" if facts.recording_seconds is not None else "the other copy"
    return RecordingVerdict(offer="compare", reasons=(words, why.format(whole=whole)))


def _judge_cuts(start: EdgeEvidence, end: EdgeEvidence, facts: RecordingFacts) -> RecordingVerdict:
    """What may be cut, or why not."""

    if not (start.has_extra or end.has_extra):
        return _held("unclear")
    if facts.live:
        return _held("live")
    if facts.medley:
        return _held("medley")
    if facts.continuous_album:
        return _held("continuous_album")
    if facts.other_version:
        return _held("other_version")
    first = _edge_held(start, facts, at_start=True)
    last = _edge_held(end, facts, at_start=False)
    cut_start, cut_end = first is None, last is None
    if not (cut_start or cut_end):
        stopped = first if start.has_extra else last
        return _held(stopped or "unclear")
    points, reasons = _points(start, end, facts, cut_start=cut_start, cut_end=cut_end)
    if not facts.has_copy:
        if points < 3:
            return _held("unclear")
    elif not _speaks_for_another_song(start, end, facts, cut_start=cut_start, cut_end=cut_end):
        return _held("longer_version")
    if facts.length_matches:
        return _held("length_matches")
    offer: TrimOffer = "compare" if facts.has_copy else "trim"
    return RecordingVerdict(None, cut_start, cut_end, offer, tuple(reasons))


def _speaks_for_another_song(
    start: EdgeEvidence, end: EdgeEvidence, facts: RecordingFacts, *, cut_start: bool, cut_end: bool
) -> bool:
    """More than a longer start or end than the other copy has (see the module)."""

    cuts = [edge for edge, cut in ((start, cut_start), (end, cut_end)) if cut]
    if all(edge.pause and edge.another_sound for edge in cuts):
        return True
    return (
        recorders_shift(start, end) is not None
        and not facts.copy_is_odd
        and facts.same_shift >= SAME_SHIFT_FILES
    )


def _edge_held(edge: EdgeEvidence, facts: RecordingFacts, *, at_start: bool) -> HeldReason | None:
    """Why this edge is not another song, or None when it may be."""

    if not edge.has_extra:
        return "unclear"
    if facts.joined_start if at_start else facts.joined_end:
        return "continuous_album"
    if facts.other_copy_start if at_start else facts.other_copy_end:
        return "other_copy_has_it"
    if not edge.abrupt:
        return "own_lead"
    if edge.noise is not None and edge.noise >= _NOISE_SHARE:
        return "live"
    if edge.speech is not None and edge.speech >= _SPEECH_SHARE:
        return "spoken_intro"
    if not at_start and edge.pause_seconds >= _HIDDEN_AFTER_SECONDS:
        return "hidden_track"
    if edge.change is not None and edge.change.same and not (edge.pause and facts.has_copy):
        return "same_song"
    if edge.copy_natural is False and not edge.pause:
        # The copy itself was cut there: the file may simply hold more of the song.
        return "own_lead"
    return None


def _points(
    start: EdgeEvidence,
    end: EdgeEvidence,
    facts: RecordingFacts,
    *,
    cut_start: bool,
    cut_end: bool,
) -> tuple[int, list[str]]:
    """What speaks for another song: one point each, in words."""

    points = 0
    reasons: list[str] = []
    for edge, used, words in (
        (start, cut_start, _START_WORDS),
        (end, cut_end, _END_WORDS),
    ):
        if not used:
            continue
        seconds = f"{edge.extra_seconds:.1f} s"
        if facts.has_copy:
            points += 1
            reasons.append(words.lined_up.format(seconds=seconds))
        points += 1
        reasons.append(words.abrupt)
        if edge.pause:
            points += 1
            reasons.append(words.pause.format(seconds=f"{edge.pause_seconds:.1f} s"))
        if edge.change is not None and edge.change.different:
            points += 1
            reasons.append(words.change.format(how=_how(edge.change)))
        if edge.overlap_seconds:
            reasons.append(words.overlap.format(seconds=f"{edge.overlap_seconds:.1f} s"))
    if cut_start and end.missing:
        points += 1
        reasons.append(
            f"The file stops {-end.extra_seconds:.1f} s before that copy ends, as a recorder "
            "that cuts late does."
        )
    if cut_end and start.missing:
        points += 1
        reasons.append(
            f"The file begins {-start.extra_seconds:.1f} s into that copy, as a recorder that "
            "cuts early does."
        )
    if not facts.has_copy and start.abrupt and end.abrupt:
        points += 1
        reasons.append("The file starts and stops in the middle of sound, as a recorder does.")
    excess = facts.excess_seconds
    if excess is not None and MINIMUM_EXTRA_SECONDS < excess <= MAXIMUM_EXCESS_SECONDS:
        cut = sum(
            (edge.extra_seconds for edge, use in ((start, cut_start), (end, cut_end)) if use), 0.0
        )
        missing = sum(min(0.0, edge.extra_seconds) for edge in (start, end))
        if abs(excess - cut - missing) <= LENGTH_MATCH_SECONDS:
            points += 1
            reasons.append(f"The file is {excess:.1f} s longer than its recording.")
    if facts.bit_rate_kbps is not None and facts.bit_rate_kbps <= _LOW_BIT_RATE_KBPS:
        reasons.append(f"Low bit rate ({facts.bit_rate_kbps} kbps), as radio streams have.")
    if facts.has_copy and facts.same_shift >= SAME_SHIFT_FILES:
        reasons.append(
            f"{facts.same_shift} other songs of its folder differ from their copies in the same "
            "way."
        )
    if facts.clean_copies > 1:
        reasons.append(f"{facts.clean_copies} other copies agree.")
    return points, reasons


@dataclass(frozen=True, slots=True)
class _Words:
    lined_up: str
    abrupt: str
    pause: str
    change: str
    overlap: str


_START_WORDS: Final = _Words(
    "Lined up with another copy, that copy begins {seconds} into this file.",
    "The file starts in the middle of sound.",
    "{seconds} of silence lies between the two parts.",
    "The two parts sound different ({how}), so the first may be another song.",
    "If it is another song, the two overlap: {seconds} of this song's own start lies under it.",
)
_END_WORDS: Final = _Words(
    "Lined up with another copy, this file goes on for {seconds} after that copy ends.",
    "The file stops in the middle of sound.",
    "{seconds} of silence lies between the two parts.",
    "The two parts sound different ({how}), so the last may be another song.",
    "If it is another song, the two overlap: {seconds} of this song's own ending lies under it.",
)


def _how(change: SoundChange) -> str:
    found = [
        word
        for word, true in (
            ("another sound", change.timbre_db >= _OTHER_TIMBRE_DB),
            ("another key", change.other_key),
            ("other notes", change.harmony is not None and change.harmony < _OTHER_HARMONY),
            ("another tempo", change.other_tempo),
        )
        if true
    ]
    if "another key" in found and "other notes" in found:
        found.remove("other notes")
    return ", ".join(found) or "another sound"


# -- names and tags --------------------------------------------------------------------------------

_MEDLEY: Final = re.compile(
    r"\bmedley\b|\bmega-?mix\b|\bnon-?stop\b|\bmash-?up\b|\bdj\s+mix\b|\bmixed\s+by\b"
    r"|\bcontinuous\s+mix\b|\bin\s+the\s+mix\b|\bsmash\s+mix\b|\bsegue\b|\bpodcast\b"
    r"|\bessential\s+mix\b|\bmini-?mix\b|\byear-?mix\b|\bmix\s*tape\b|\bmixtape\b",
    re.IGNORECASE,
)
_LIVE: Final = re.compile(
    r"\blive\b(?!\s+and\s+let)|\bin\s+concert\b|\bunplugged\b|\bconcert\b|\btour\b|\bbootleg\b",
    re.IGNORECASE,
)
_PAUSE_TRACK: Final = re.compile(
    r"\bsilen(?:ce|t)\b|\bpause\b|\bintermission\b|\bhidden\s+track\b|\bblank\b|\bpre-?gap\b",
    re.IGNORECASE,
)
_MOVEMENT: Final = re.compile(
    r"^\s*(?:\d+\s*[.:)]\s*)?(?:[IVX]{1,5}\s*[.:)]|.*\b(?:allegr\w+|adagi\w+|andant\w+|prest\w+"
    r"|larg\w+|scherz\w+|menuett?o?|rondo|moderato|vivace)\b)",
    re.IGNORECASE,
)
_CLASSICAL: Final = re.compile(
    r"\bclassical\b|\bbaroque\b|\bopera\b|\bsymphon|\bconcerto\b|\bchamber\s+music\b", re.IGNORECASE
)


def names_medley(*texts: str | None) -> bool:
    """A title, album or file name that names a medley or a continuous mix; a title of three
    or more parts between slashes is one too."""

    return any(
        bool(_MEDLEY.search(text)) or len(re.findall(r"\s[/\u2044]\s", text)) >= 2
        for text in texts
        if text
    )


def names_live(*texts: str | None) -> bool:
    return any(_LIVE.search(text) for text in texts if text)


def names_pause(*texts: str | None) -> bool:
    """A track whose name says that silence belongs to it."""

    return any(_PAUSE_TRACK.search(text) for text in texts if text)


def movement_of_a_work(title: str | None, genre: str | None) -> bool:
    """A movement: the silence after it is the pause before the next one."""

    if genre and _CLASSICAL.search(genre):
        return True
    return bool(title and _MOVEMENT.match(title))


# -- albums ----------------------------------------------------------------------------------------

# Two tracks play on without a gap when neither edge falls under this.
JOINED_LEVEL_DB: Final = -50.0
_CONTINUOUS_PAIRS: Final = 2
_CONTINUOUS_SHARE: Final = 0.5


@dataclass(frozen=True, slots=True)
class TrackEdges:
    """Where a track stands in its album, and the level right at its two edges."""

    key: str
    disc: int
    number: int
    start_db: float | None
    end_db: float | None


@dataclass(frozen=True, slots=True)
class AlbumJoins:
    """Which edges of an album's tracks run into their neighbour."""

    continuous: bool = False
    starts: frozenset[str] = field(default_factory=frozenset)
    ends: frozenset[str] = field(default_factory=frozenset)


def album_joins(tracks: Iterable[TrackEdges]) -> AlbumJoins:
    """Compare each track's end with the next one's start (same disc, the next number)."""

    by_place: dict[tuple[int, int], list[TrackEdges]] = {}
    for track in tracks:
        by_place.setdefault((track.disc, track.number), []).append(track)
    known = 0
    starts: set[str] = set()
    ends: set[str] = set()
    joins = 0
    for (disc, number), here in by_place.items():
        after = by_place.get((disc, number + 1), [])
        # Two files of one number are copies: which one the next track follows is not known.
        if len(here) != 1 or len(after) != 1:
            continue
        ending, beginning = here[0].end_db, after[0].start_db
        if ending is None or beginning is None:
            continue
        known += 1
        if ending > JOINED_LEVEL_DB and beginning > JOINED_LEVEL_DB:
            joins += 1
            ends.add(here[0].key)
            starts.add(after[0].key)
    continuous = joins >= _CONTINUOUS_PAIRS and joins >= _CONTINUOUS_SHARE * known
    return AlbumJoins(continuous, frozenset(starts), frozenset(ends))


__all__ = [
    "CONFIDENCE_LABELS",
    "HELD_TEXT",
    "JOINED_LEVEL_DB",
    "LENGTH_MATCH_SECONDS",
    "MAXIMUM_EXCESS_SECONDS",
    "MINIMUM_EXTRA_SECONDS",
    "MINIMUM_MISSING_SECONDS",
    "SAME_SHIFT_FILES",
    "SHIFTED_SECONDS",
    "TRIM_CONFIDENCES",
    "AlbumJoins",
    "EdgeEvidence",
    "HeldReason",
    "RecordingFacts",
    "RecordingVerdict",
    "SoundChange",
    "TrackEdges",
    "TrimConfidence",
    "TrimOffer",
    "album_joins",
    "judge_recording",
    "movement_of_a_work",
    "names_live",
    "names_medley",
    "names_pause",
    "recorders_shift",
    "same_shift",
]
