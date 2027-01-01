"""What one song needs of a chain, the engine that makes its new file, and what is noted of it.

Part of the Sound workshop (:mod:`beatneat.domain.sound_chain`). A song's plan holds only the
steps the song needs, with the numbers measured for it. :class:`SoundEngine` is all that the
plan, the writer, the listening samples and the page know of the program that works on the sound.

All positions count samples per channel, at the song's own rate, as a gapless player plays it:
after the encoder's delay and padding are left out.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Final, Literal, Protocol, Self

from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionSourceAudio,
    ConversionTarget,
    ConversionVerification,
)
from beatneat.domain.sound_chain import (
    STEP_NAMES,
    LimiterStep,
    SaveStep,
    SoundChain,
    SoundChainError,
    SoundMark,
    SoundStep,
    StepKind,
    in_order,
    step_mark,
    strongest,
)

# The highest true peak of a song that was leveled, limited or made quieter for its new format.
HIGHEST_PEAK_DBTP: Final = -1.0
# The highest true peak of any other new file whose sound isn't the song's own: above it a player
# cuts off the tops of the waves.
CLIPPING_DBTP: Final = 0.0
# How much quieter the second and last try is when the finished file is above its limit: as much as
# that takes and a little more, at least and at most this. A file that is further above it isn't
# what the plan says, and making it much quieter would hide that.
SECOND_TRY_DB: Final = 1.0
_SECOND_TRY_MARGIN_DB: Final = 0.1
_SECOND_TRY_MOST_DB: Final = 3.0
# What a person reads when an older FFmpeg can't do a step (:meth:`SoundAbilities.needs_names`).
NO_NAMES: Final = (
    "This song doesn't say which loudspeakers its channels belong to. This FFmpeg needs that to "
    "follow the level of the song."
)
# These change the level, so that the loudness is measured after them and not in the song.
_CHANGE_THE_LEVEL: Final = frozenset(
    {StepKind.CHANNELS, StepKind.RUMBLE, StepKind.TONE, StepKind.RANGE}
)

type Resampler = Literal["soxr", "ffmpeg"]


class SoundEngineError(RuntimeError):
    """This song can't be measured, written or proven. The message is for the person."""


class SoundCancelled(SoundEngineError):
    """The person stopped the work. The stage may be left half written."""


@dataclass(frozen=True, slots=True)
class SampleRange:
    """From ``start`` up to and without ``end``."""

    start: int
    end: int

    def __post_init__(self) -> None:
        if type(self.start) is not int or type(self.end) is not int:
            raise ValueError("Sample positions are whole numbers.")
        if not 0 <= self.start < self.end:
            raise ValueError("A range of samples holds at least one sample.")

    @property
    def length(self) -> int:
        return self.end - self.start


def resampled_length(samples: int, from_hz: int, to_hz: int) -> int:
    """How many samples a song has at another rate: rounded, half a sample up.

    The engine writes exactly this many, and everything that counts, compares or lays two
    versions over each other uses this number."""

    return (samples * to_hz * 2 + from_hz) // (from_hz * 2)


@dataclass(frozen=True, slots=True)
class SourceSound:
    """The facts of a song before anything is planned. ``samples`` is its decoded length."""

    codec: str
    audio: ConversionSourceAudio
    samples: int
    bitrate_kbps: int | None = None

    @property
    def seconds(self) -> float:
        return self.samples / self.audio.sample_rate_hz


@dataclass(frozen=True, slots=True)
class SoundMeasure:
    """How loud a song is: the counted readings and the linear true peak, as
    ``audio.loudness.LoudnessMeasurement`` has them, so that an album adds up the same way.

    No ``blocks``: too quiet to have a loudness. ``range_lu`` is the loudness range."""

    blocks: tuple[tuple[int, int], ...]
    true_peak: float
    range_lu: float | None = None
    mean_square: float | None = None
    # Below the absolute gate now, but a gain can lift these readings through it.
    quiet: tuple[tuple[int, int], ...] = ()

    @property
    def true_peak_dbtp(self) -> float:
        return 20 * math.log10(self.true_peak) if self.true_peak > 0 else -math.inf


LOST_MIX: Final = "Mixing the channels would leave this song almost silent."


def lost_in_mix(before: float, after: float) -> bool:
    """Mean square per channel, including the effects channel. Allow ordinary mixing losses,
    but hold a loss of 24 dB, or 12 dB if the result is below -75 dBFS."""
    return before > 0 and (
        after <= before * 10**-2.4 or (after < 10**-7.5 and after <= before * 10**-1.2)
    )


@dataclass(frozen=True, slots=True)
class LeftOut:
    """A step of the chain that this song doesn't need, or can't have, and why."""

    step: StepKind
    reason: str


@dataclass(frozen=True, slots=True)
class SongPlan:
    """Everything the engine needs to know of one song. A song that needs nothing has none.

    ``steps``: the steps done to this song, in order. ``keep``: the samples that stay.
    ``gain_db``: what the Loudness step does here, before the limiter.
    ``headroom_db``: 0 or less, after the limiter: what keeps a plain conversion from clipping,
    the same for every song of an album, and the second try (:meth:`quieter`).
    ``audio``: format, rate, bits, channels and dither of the new file.
    ``ceiling_dbtp``: the limit of the finished file, where the steps alone don't say it: the
    one a person chose, also for a song that needs no limiter for it."""

    source: SourceSound
    source_sha256: str  # also the seed of the dither, so that the same song gives the same file
    keep: SampleRange
    audio: ConversionAudioPlan
    steps: tuple[SoundStep, ...] = ()
    gain_db: float = 0.0
    headroom_db: float = 0.0
    left_out: tuple[LeftOut, ...] = ()
    ceiling_dbtp: float | None = None

    def __post_init__(self) -> None:
        if in_order(self.steps) != self.steps:
            raise ValueError("The steps of a song are in the order of the work.")
        if self.keep.end > self.source.samples:
            raise ValueError("A song can't keep more than it has.")
        cut = self.keep.length != self.source.samples
        if cut != self.does(StepKind.CUT):
            raise ValueError("A song is cut exactly when its steps say so.")
        if self.audio.source_sample_rate_hz != self.source.audio.sample_rate_hz:
            raise ValueError("The new file was planned for another sample rate.")
        if not math.isfinite(self.gain_db) or not -120 <= self.headroom_db <= 0:
            raise ValueError("A song has a usable gain, and headroom only makes it quieter.")
        if self.gain_db and not self.does(StepKind.LOUDNESS):
            raise ValueError("Only the Loudness step has a gain.")
        if self.ceiling_dbtp is not None and not -120 <= self.ceiling_dbtp <= CLIPPING_DBTP:
            raise ValueError("The peak limit of a file is at most 0 dBTP.")

    def does(self, step: StepKind) -> bool:
        return any(step == done.step for done in self.steps)

    def find[S](self, kind: type[S]) -> S | None:
        return next((step for step in self.steps if isinstance(step, kind)), None)

    @property
    def measured_after_steps(self) -> bool:
        """Whether the new file is measured for its gain and its peaks, not the song as it is.

        Steps that change the level ask for it. So does a cut, because only what is kept counts,
        and a lower sample rate, because peaks can rise when the highest tones go."""

        return (
            self.keep.length != self.source.samples
            or self.measure_rate_hz != self.source.audio.sample_rate_hz
            or any(step.step in _CHANGE_THE_LEVEL for step in self.steps)
        )

    @property
    def measure_rate_hz(self) -> int:
        """The sample rate at which ``SoundEngine.measure`` hears the song: that of the new file
        when it is lower. A higher one leaves loudness and peaks as they are."""

        return min(self.source.audio.sample_rate_hz, self.audio.sample_rate_hz)

    @property
    def output_samples(self) -> int:
        """The length of the new file at ``audio.sample_rate_hz``."""

        return resampled_length(
            self.keep.length, self.source.audio.sample_rate_hz, self.audio.sample_rate_hz
        )

    @property
    def peak_limit_dbtp(self) -> float | None:
        """The highest peak the finished file may have. None: it is only told, not refused."""

        if self.ceiling_dbtp is not None:
            return self.ceiling_dbtp
        limiter = self.find(LimiterStep)
        if limiter is not None:
            return float(limiter.ceiling_dbtp)
        limited = self.does(StepKind.LOUDNESS) or self.headroom_db
        return HIGHEST_PEAK_DBTP if limited else None

    @property
    def mark(self) -> SoundMark:
        """What is done to the sound of this song."""

        source, new = self.source.audio, self.audio
        marks = [step_mark(step) for step in self.steps if not isinstance(step, SaveStep)]
        if (
            self.headroom_db
            or not new.target.lossless
            or new.sample_rate_hz != source.sample_rate_hz
            or new.channels != source.channels
            or (source.lossless and new.dither)
        ):
            marks.append(SoundMark.CHANGES)
        return strongest(marks)

    def quieter(self, over_db: float = 0.0) -> SongPlan:
        """The same song once more, when its finished file was above ``peak_limit_dbtp``.

        ``over_db``: how far (:meth:`SoundProof.over_db`), for an album the most of its songs.
        It gets 1 to 3 dB quieter, as that takes. The limit stays the same."""

        needed = math.ceil((over_db + _SECOND_TRY_MARGIN_DB) * 100) / 100
        by_db = min(max(SECOND_TRY_DB, needed), _SECOND_TRY_MOST_DB)
        return replace(
            self,
            headroom_db=round(self.headroom_db - by_db, 2),
            ceiling_dbtp=self.peak_limit_dbtp,
        )


@dataclass(frozen=True, slots=True)
class Neighbour:
    """A song that plays without a gap before or after another one, and what stays of it.

    ``before``: the song that plays without a gap before this one. A song of a few seconds still
    lets the loudness of that one through, so a whole album gives each song the one before it.
    None says that nothing plays before it. For the song after another one it doesn't matter."""

    path: Path
    keep: SampleRange
    before: Neighbour | None = None


@dataclass(frozen=True, slots=True)
class Context:
    """The sound around a song on an album without gaps.

    The engine reads as much of the end of ``before`` (and of the songs before that one) and of
    the start of ``after`` as its filters need, does to it what it does to the song, and cuts it
    off again. So two songs meet as if they had been one. They need the same steps, gain and
    format, which the plan sees to."""

    before: Neighbour | None = None
    after: Neighbour | None = None


ALONE: Final = Context()


@dataclass(frozen=True, slots=True)
class Rendered:
    """What went into the encoder, once."""

    samples: int
    sample_rate_hz: int
    # Of the samples as interleaved little-endian signed 32-bit, as ``audio.decoded_audio`` has it.
    pcm_sha256: str
    resampler: Resampler | None = None
    dithered: bool = False
    # What the engine noted of the samples on their way into a lossy file, for its proof.
    noted: object = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class SoundProof:
    """The finished file, decoded to its end, measured and compared. Nothing of it is kept that
    has no proof.

    ``method`` is named as for a conversion: ``identical_pcm`` (the song's own samples),
    ``identical_transformed_pcm`` (exactly what went into the encoder) or
    ``duration_and_fingerprint`` (a lossy file)."""

    method: ConversionVerification
    samples: int
    output_pcm_sha256: str
    measure: SoundMeasure
    fingerprint_bit_error_rate: float | None = None
    attenuation_db: float = 0.0

    def over_db(self, plan: SongPlan) -> float:
        """How far the file is above its limit; 0 when it isn't."""

        limit = plan.peak_limit_dbtp
        return 0.0 if limit is None else max(0.0, self.measure.true_peak_dbtp - limit)

    def too_loud(self, plan: SongPlan) -> bool:
        """Whether the file is above its limit: once more with ``plan.quieter(over_db)``, then
        never."""

        return self.over_db(plan) > 0


@dataclass(frozen=True, slots=True)
class SoundAbilities:
    """What the ffmpeg of this computer can do. A step it can't do is not offered."""

    steps: frozenset[StepKind] = frozenset(StepKind)
    targets: frozenset[ConversionTarget] = frozenset(ConversionTarget)
    resampler: Resampler = "soxr"
    # Range and Limiter also in a song of more than two channels that doesn't say which
    # loudspeakers they belong to. In mono, stereo and named channels every ffmpeg does them.
    range_in_surround: bool = True
    # Its loudness meter takes every sample rate. An older one turns the sound into 48 kHz first,
    # and then shows the peaks of that sound.
    meters_every_rate: bool = True

    def needs_names(
        self, steps: Iterable[SoundStep], channels: int, speakers: tuple[str, ...]
    ) -> bool:
        """Whether one of the steps can't be done because nothing says where the channels of the
        new file belong (:data:`NO_NAMES`). ``speakers``: their places, as far as they are known."""

        follow = {step.step for step in steps} & {StepKind.RANGE, StepKind.LIMITER}
        return bool(follow) and channels > 2 and not speakers and not self.range_in_surround

    def missing(self, chain: SoundChain) -> tuple[StepKind, ...]:
        save = chain.find(SaveStep)
        return tuple(
            kind
            for kind in chain.kinds
            if kind not in self.steps
            or (kind is StepKind.SAVE and save is not None and save.target not in self.targets)
        )


type Cancelled = Callable[[], bool]


class SoundEngine(Protocol):
    """Works on one song. It reads the files it is given and writes only ``stage``.

    A song goes through ``look``, ``measure``, ``render``, ``prove`` (once more from ``render``
    with ``plan.quieter(proof.over_db(plan))`` if it is too loud) and, with its tags in it,
    ``recheck``.

    Each call raises :class:`SoundEngineError` for a song it can't do, and
    :class:`SoundCancelled` soon after ``is_cancelled`` says so. Calls for several songs may run
    at the same time."""

    def abilities(self) -> SoundAbilities: ...

    def look(self, source: Path) -> SourceSound:
        """The facts of a song, from its whole decoded length."""

    def measure(
        self,
        source: Path,
        plan: SongPlan | None = None,
        *,
        context: Context = ALONE,
        finished: bool = False,
        is_cancelled: Cancelled | None = None,
    ) -> SoundMeasure:
        """How loud the song is: as it is, or what ``plan`` makes of it before Loudness. That is
        only the kept part, after the steps before Loudness, at ``plan.measure_rate_hz`` and
        before anything is rounded to the bits of the new file. With finished, measure the
        complete sound going into the encoder instead."""

    def render(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        *,
        context: Context = ALONE,
        excerpt: SampleRange | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> Rendered:
        """Write the new file, encoded once from the song itself. ``stage`` doesn't exist yet.

        ``excerpt``: only this part of ``plan.keep``, for listening; the rest of the song is
        its context then."""

    def prove(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        rendered: Rendered,
        *,
        excerpt: SampleRange | None = None,
        is_cancelled: Cancelled | None = None,
    ) -> SoundProof:
        """Decode the finished ``stage`` to its end, measure it and compare it.

        Refuses another length, other samples or another recording. A peak above the limit is
        only reported (:meth:`SoundProof.too_loud`): the caller decides on the second try."""

    def recheck(
        self, stage: Path, proof: SoundProof, *, is_cancelled: Cancelled | None = None
    ) -> None:
        """Refuse the stage unless it still decodes to the samples of ``proof``. The last look,
        after the tags were written: the loudness tags come from the proof."""


@dataclass(frozen=True, slots=True)
class RecipeNote:
    """The saved recipe a file was made with, as it was then."""

    recipe_id: str
    name: str
    version: int = 1

    def document(self) -> dict[str, Any]:
        return {"id": self.recipe_id, "name": self.name, "version": self.version}


@dataclass(frozen=True, slots=True)
class SoundRecord:
    """What the journal keeps of a workshop write, under ``sound`` in its start entry.

    It is history: a later BeatNeat must still read it, so ``steps`` are the documents as they
    were written and are not checked against today's choices."""

    steps: tuple[Mapping[str, Any], ...]
    mark: SoundMark
    source_codec: str
    source_lossless: bool
    source_bitrate_kbps: int | None = None
    recipe: RecipeNote | None = None
    resampler: Resampler | None = None

    @classmethod
    def of(
        cls,
        plan: SongPlan,
        *,
        recipe: RecipeNote | None = None,
        resampler: Resampler | None = None,
    ) -> SoundRecord:
        changed_rate = plan.audio.sample_rate_hz != plan.source.audio.sample_rate_hz
        return cls(
            tuple(step.model_dump(mode="json", exclude_none=True) for step in plan.steps),
            plan.mark,
            plan.source.codec,
            plan.source.audio.lossless,
            plan.source.bitrate_kbps,
            recipe,
            resampler if changed_rate else None,
        )

    @property
    def step_names(self) -> tuple[str, ...]:
        """The steps in plain words, for a list and for the file's own tag."""

        names = {kind.value: name for kind, name in STEP_NAMES.items()}
        kinds = (str(step.get("step")) for step in self.steps)
        return tuple(names.get(kind, kind) for kind in kinds)

    def document(self) -> dict[str, Any]:
        values: dict[str, Any] = {
            "steps": [dict(step) for step in self.steps],
            "mark": self.mark.value,
            "source_codec": self.source_codec,
            "source_lossless": self.source_lossless,
        }
        if self.source_bitrate_kbps is not None:
            values["source_bitrate_kbps"] = self.source_bitrate_kbps
        if self.recipe is not None:
            values["recipe"] = self.recipe.document()
        if self.resampler is not None:
            values["resampler"] = self.resampler
        return values

    @classmethod
    def from_started(cls, details: Mapping[str, Any]) -> Self | None:
        """The record in a journal's start entry. None: the write was not one of the workshop,
        as every write before 0.9.11."""

        values = details.get("sound")
        if values is None:
            return None
        if not isinstance(values, Mapping):
            raise SoundChainError("The journal's note about the sound can't be read.")
        steps = tuple(step for step in values.get("steps") or () if isinstance(step, Mapping))
        try:
            mark = SoundMark(str(values.get("mark")))
        except ValueError:
            # Never taken for less than it may be.
            mark = SoundMark.ADDS
        recipe = values.get("recipe")
        bitrate, resampler = values.get("source_bitrate_kbps"), values.get("resampler")
        return cls(
            steps,
            mark,
            str(values.get("source_codec") or "unknown"),
            values.get("source_lossless") is True,
            bitrate if type(bitrate) is int else None,
            (
                RecipeNote(
                    str(recipe.get("id") or ""),
                    str(recipe.get("name") or ""),
                    recipe["version"] if type(recipe.get("version")) is int else 1,
                )
                if isinstance(recipe, Mapping)
                else None
            ),
            resampler if resampler in {"soxr", "ffmpeg"} else None,
        )
