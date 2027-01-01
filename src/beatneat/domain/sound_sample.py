"""A song before and after the Sound workshop, ready to listen to.

One small file holds the stretches one after the other: before, after, the louder of the two
turned down, and only the difference. So a player changes between them by a jump inside the file
it already plays, at the same moment of the music.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from beatneat.domain.sound_plan import (
    Cancelled,
    SampleRange,
    SongPlan,
    SoundEngine,
    SoundMeasure,
    resampled_length,
)

SAMPLE_SECONDS: Final = 30.0
# An encoder meets the first moment of a part as a sudden start, which the whole song doesn't
# have there. So a little more is made on both sides and left out again.
LEAD_SECONDS: Final = 0.25

# Silence between two stretches: a player that stops a little late, or that plays at least a
# second, stays out of the next one.
GAP_SECONDS: Final = 1.0
# The picture has so many levels for each second.
LEVELS_A_SECOND: Final = 50
SILENT_DB: Final = -math.inf
# Closer than this, two sounds are equally loud: nobody hears it, and nothing is turned down.
EQUAL_LU: Final = 0.05

# One hour of these formats says as much as so much more of MP3.
_BETTER_THAN_MP3: Final = {"aac": 1.3, "opus": 1.6, "vorbis": 1.3}
_LOSSLESS_KBPS: Final = 1_000.0


@dataclass(frozen=True, slots=True)
class KnownSong:
    """What the library knows of a song's sound without decoding it again; None: not known."""

    path: Path
    title: str = ""
    artist: str = ""
    album: str = ""
    seconds: float | None = None
    codec: str = ""
    lossless: bool | None = None
    bitrate_kbps: float | None = None
    # A lossless file that was made from a lossy one.
    from_lossy: bool = False
    loudness_lufs: float | None = None
    range_lu: float | None = None
    peak_dbfs: float | None = None
    cutoff_hz: float | None = None
    clipped_runs: int = 0
    silence_seconds: float | None = None
    stereo_side_db: float | None = None

    @property
    def quality(self) -> float | None:
        """How good the source is, as the bitrate of an MP3 that sounds the same."""

        if self.lossless and not self.from_lossy:
            return _LOSSLESS_KBPS
        if self.lossless or self.bitrate_kbps is None:
            if self.cutoff_hz is None:
                return None
            # An encoder leaves out the highest tones to save room: 16 kHz is about 128 kbit/s.
            return min(320.0, max(32.0, 128 + (self.cutoff_hz - 16_000) * 0.048))
        return self.bitrate_kbps * _BETTER_THAN_MP3.get(self.codec, 1.0)


def sample_part(
    plan: SongPlan, *, seconds: float = SAMPLE_SECONDS, at: float | None = None
) -> SampleRange:
    """Which samples of a song to listen to: ``seconds`` from ``at``, on the song's own clock.

    Without ``at`` it begins a quarter into the song, where most songs are under way. A short
    song is taken whole."""

    rate, keep, grid = plan.source.audio.sample_rate_hz, plan.keep, _grid(plan)
    length = min(max(1, round(seconds * rate)), keep.length)
    spare = keep.length - length
    begin = keep.length // 4 if at is None else round(at * rate) - keep.start
    begin = min(max(begin, 0), spare) // grid * grid
    return SampleRange(keep.start + begin, keep.start + begin + length)


def with_lead(plan: SongPlan, part: SampleRange) -> SampleRange:
    """What is made for listening to ``part``."""

    grid, keep = _grid(plan), plan.keep
    more = math.ceil(LEAD_SECONDS * plan.source.audio.sample_rate_hz / grid) * grid
    before = min(more, (part.start - keep.start) // grid * grid)
    return SampleRange(part.start - before, min(part.end + more, keep.end))


def samples_of(plan: SongPlan, samples: int) -> int:
    """How many samples of the song come out of the new file as how many."""

    new = plan.audio
    written = resampled_length(samples, new.source_sample_rate_hz, new.sample_rate_hz)
    return resampled_length(written, new.sample_rate_hz, new.decoded_sample_rate_hz)


def _grid(plan: SongPlan) -> int:
    """Every so many samples the song and the new file have one at the same moment. What begins
    there can be compared sample by sample."""

    new, rate = plan.audio, plan.source.audio.sample_rate_hz
    return rate // math.gcd(rate, new.sample_rate_hz, new.decoded_sample_rate_hz)


class Heard(StrEnum):
    BEFORE = "before"
    AFTER = "after"
    DIFFERENCE = "difference"


@dataclass(frozen=True, slots=True)
class SoundSample:
    """What was laid into the file at ``path``.

    ``part``: which samples of the song were taken, on the song's own count. ``before`` and
    ``after`` are measured as they are, ``difference_peak_db`` with both equally loud: -inf when
    every sample is the same. ``levels``: the peaks for a picture, in dBFS, as they are."""

    path: Path
    part: SampleRange
    source_rate_hz: int
    seconds: float
    before: SoundMeasure
    after: SoundMeasure
    louder_by_lu: float | None
    difference_peak_db: float
    before_levels: tuple[float, ...] = ()
    after_levels: tuple[float, ...] = ()
    difference_levels: tuple[float, ...] = ()
    original_gap_lu: float | None = None

    @property
    def begins_at_seconds(self) -> float:
        """Where the sample lies in the song."""

        return self.part.start / self.source_rate_hz

    @property
    def can_be_equal(self) -> bool:
        """Whether both have a loudness. Silence has none, so nothing can be made equal."""

        return self.louder_by_lu is not None

    @property
    def turned_down(self) -> Heard | None:
        """What had to be made quieter for a fair comparison."""

        if self.louder_by_lu is None or abs(self.louder_by_lu) < EQUAL_LU:
            return None
        return Heard.AFTER if self.louder_by_lu > 0 else Heard.BEFORE

    @property
    def nothing_differs(self) -> bool:
        """Whether both are the same, sample by sample."""

        return self.difference_peak_db == SILENT_DB

    def gain_db(self, heard: Heard, *, equally_loud: bool) -> float:
        """How much quieter a stretch plays than its file is."""

        if not equally_loud or self.louder_by_lu is None or heard is not self.turned_down:
            return 0.0
        return -abs(self.louder_by_lu)

    def start_seconds(self, heard: Heard, *, equally_loud: bool = True) -> float:
        """Where a stretch begins in the file."""

        down = self.turned_down
        if heard is Heard.DIFFERENCE:
            place = 2 if down is None else 3
        elif equally_loud and heard is down:
            place = 2
        else:
            place = 0 if heard is Heard.BEFORE else 1
        return place * (self.seconds + GAP_SECONDS)

    @property
    def quiet_parts_lu(self) -> float | None:
        """How much louder the quiet parts are after the work."""

        return _apart(self.before, self.after, 0.1)

    @property
    def loud_parts_lu(self) -> float | None:
        return _apart(self.before, self.after, 0.95)


def _apart(before: SoundMeasure, after: SoundMeasure, share: float) -> float | None:
    one, two = _reading_at(before, share), _reading_at(after, share)
    return None if one is None or two is None else two - one


def _reading_at(measure: SoundMeasure, share: float) -> float | None:
    """The loudness that ``share`` of the readings stay below."""

    wanted = share * sum(count for _reading, count in measure.blocks)
    for reading, count in measure.blocks:
        wanted -= count
        if wanted <= 0:
            return reading / 1_000
    return None


class ListeningEngine(SoundEngine, Protocol):
    """A sound engine that can also lay out what it made for listening."""

    def compare(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        target: Path,
        *,
        part: SampleRange,
        made: SampleRange,
        is_cancelled: Cancelled | None = None,
    ) -> SoundSample: ...
