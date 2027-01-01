"""What the Sound workshop knows of a song before it plans anything, read once and kept.

A reading belongs to one state of a file (its size and modification time). When only the choices
change, the next check takes it as it is. The loudness counts are kept in steps of 0.1 LU, as many
meters count: that changes a result by less than a hundredth, and a long song stays small.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from mutagen import MutagenError
from pydantic import TypeAdapter

from beatneat.application.audio_trim import FolderNotes
from beatneat.audio import tag_preservation, trim_tags
from beatneat.audio.edge_audio import WholeRead, read_whole
from beatneat.audio.edge_texture import EdgeSound
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.domain.chapters import Chapter, MovedChapters, after_cut
from beatneat.domain.edge_silence import (
    EdgeQuiet,
    edge_quiet,
    song_level,
    sound_at_edge,
)
from beatneat.domain.sound_chain import CutStep, StepKind
from beatneat.domain.sound_plan import (
    SampleRange,
    SongPlan,
    SoundEngineError,
    SoundMeasure,
    SourceSound,
)
from beatneat.domain.trim_evidence import (
    HELD_TEXT,
    TrackEdges,
    album_joins,
    movement_of_a_work,
    names_pause,
)
from beatneat.domain.trim_plan import FileEdges, SilenceFacts, TrimPlan, plan_trim

_LOUDNESS_STEP: Final = 100  # thousandths of a LUFS
_AS_IT_IS: Final = "native-v2"


@dataclass(frozen=True, slots=True)
class Silence:
    """The quiet at both ends, and how loud the song is right at its edges (dBFS)."""

    start: EdgeQuiet
    end: EdgeQuiet
    start_db: float
    end_db: float


type ReadSilence = Callable[[Path, Callable[[], bool] | None], Silence]


@dataclass(frozen=True, slots=True)
class Reading:
    """``measures``: how loud the song is as it is, and as a plan leaves it, by its key."""

    size_bytes: int
    modified_time_ns: int
    sha256: str
    sound: SourceSound
    silence: Silence | None = None
    measures: Mapping[str, SoundMeasure] = field(default_factory=dict)

    @property
    def plain(self) -> SoundMeasure | None:
        return self.measures.get(_AS_IT_IS)

    def measured(self, plan: SongPlan | None) -> SoundMeasure | None:
        return self.measures.get(measure_key(plan))

    def with_measure(self, plan: SongPlan | None, measure: SoundMeasure) -> Reading:
        return replace(self, measures={**self.measures, measure_key(plan): coarse(measure)})


READING: Final[TypeAdapter[Reading]] = TypeAdapter(Reading)


def measure_key(plan: SongPlan | None) -> str:
    """The name of a measure: the steps, the kept part and the sample rate it was taken at. How
    the kept part was found makes no difference."""

    if plan is None or not plan.measured_after_steps:
        return _AS_IT_IS
    steps = [
        step.model_dump(mode="json")
        for step in plan.steps
        if step.step not in {StepKind.CUT, StepKind.SAVE}
    ]
    work = json.dumps(
        [_AS_IT_IS, steps, plan.keep.start, plan.keep.end, plan.measure_rate_hz], sort_keys=True
    )
    return hashlib.sha256(work.encode()).hexdigest()[:16]


def coarse(measure: SoundMeasure) -> SoundMeasure:
    counts: Counter[int] = Counter()
    for level, count in measure.blocks:
        counts[round(level / _LOUDNESS_STEP) * _LOUDNESS_STEP] += count
    return replace(measure, blocks=tuple(sorted(counts.items())))


def silence_reader(ffmpeg: str) -> ReadSilence:
    """Decode a song once more for the silence at its ends."""

    def read(source: Path, is_cancelled: Callable[[], bool] | None = None) -> Silence:
        whole = read_whole(source, ffmpeg=ffmpeg, is_cancelled=is_cancelled)
        if whole.state != "read" or not whole.sample_rate:
            raise SoundEngineError("The silence at its start and end could not be measured.")
        starts, ends = whole.start_levels(), whole.end_levels()
        level = song_level(starts)
        return Silence(
            edge_quiet(starts, song_db=level, sound=_edge(whole, at_end=False)),
            edge_quiet(ends, song_db=level, sound=_edge(whole, at_end=True)),
            round(sound_at_edge(starts), 1),
            round(sound_at_edge(ends), 1),
        )

    return read


def _edge(whole: WholeRead, *, at_end: bool) -> EdgeSound:
    data = whole.tail if at_end else whole.head
    return EdgeSound(data, whole.sample_rate, whole.channels, whole.total_samples, at_end=at_end)


@dataclass(frozen=True, slots=True)
class SongFacts:
    """What the Library says about a song. ``number`` is None without a track number."""

    title: str | None = None
    genre: str | None = None
    disc: int = 1
    number: int | None = None


def plays_on(edges: Iterable[TrackEdges]) -> bool:
    """Whether an album goes on from song to song, so that silence in it belongs there."""

    return album_joins(edges).continuous


def cut_of(
    step: CutStep, source: Path, reading: Reading, facts: SongFacts, *, continuous: bool
) -> tuple[SampleRange | None, str]:
    """What the cut leaves of a song, or None with the reason when it stays whole."""

    if reading.silence is None:
        return None, ""
    sound = reading.sound
    plan = plan_trim(
        FileEdges(
            sound.audio.sample_rate_hz, sound.samples, reading.silence.start, reading.silence.end
        ),
        step.choices(),
        SilenceFacts(
            named_pause=names_pause(facts.title, source.name),
            movement=movement_of_a_work(facts.title, facts.genre),
            continuous_album=continuous,
        ),
    )
    if isinstance(plan, TrimPlan):
        return SampleRange(plan.keep_from, plan.keep_to), ""
    return None, "" if plan is None else f"{HELD_TEXT[plan]}."


def times_that_would_move(
    source: Path, keep: SampleRange, sound: SourceSound, folders: FolderNotes
) -> str | None:
    """Why a cut would leave wrong times behind: in lyrics or a cue sheet. Chapter marks move with
    the cut (``cut_chapters``)."""

    cuts_start = keep.start > 0
    kept_seconds = keep.length / sound.audio.sample_rate_hz
    try:
        tags = tag_preservation.capture(source)
        trim_tags.require_no_moved_times(tags, cuts_start=cuts_start, kept_seconds=kept_seconds)
        if source.suffix.casefold() == ".mp3":
            tail = trim_tags.ape_snapshot(source)
            trim_tags.require_no_moved_times(tail, cuts_start=cuts_start, kept_seconds=kept_seconds)
    except trim_tags.TimedTagError as error:
        return str(error)
    except (ID3WriteError, MutagenError, OSError, ValueError) as error:
        return f"Its tags could not be checked for lyrics with times: {str(error)[:200]}"
    return folders.timed_sidecar(source, cuts_start=cuts_start, kept_seconds=kept_seconds)


def cut_chapters(chapters: Sequence[Chapter], plan: SongPlan) -> MovedChapters:
    """The chapter marks of a song as they are in its new file."""

    keep, rate = plan.keep, plan.source.audio.sample_rate_hz
    return after_cut(
        chapters,
        from_ms=keep.start * 1000 / rate,
        to_ms=keep.end * 1000 / rate,
        length_ms=plan.source.samples * 1000 / rate,
    )


__all__ = [
    "READING",
    "ReadSilence",
    "Reading",
    "Silence",
    "SongFacts",
    "coarse",
    "cut_chapters",
    "cut_of",
    "measure_key",
    "plays_on",
    "silence_reader",
    "times_that_would_move",
]
