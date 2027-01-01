"""The steps chosen in the Sound workshop: one chain, one order, one new file at the end.

A person picks steps in any order. The chain keeps them in the one order that doesn't harm the
sound, says what they do to it (:func:`sound_mark`) and which page and which writer they belong
to (:func:`route`). Nothing here reads a file: :mod:`beatneat.domain.sound_plan` holds what one
song needs of a chain.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from beatneat.domain.audio_leveling import (
    AacGainChoice,
    LevelingMethod,
    LevelingMode,
    LevelingOptions,
    LevelingTarget,
    PhysicalBothMode,
)
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_conversion_audio,
)
from beatneat.domain.trim_plan import SilenceChoices

CHAIN_VERSION: Final = 1


class SoundChainError(ValueError):
    """The steps don't make a chain. The message is a plain sentence for the person."""


class StepKind(StrEnum):
    CUT = "cut"
    CHANNELS = "channels"
    RUMBLE = "rumble"
    TONE = "tone"
    RANGE = "range"
    LOUDNESS = "loudness"
    LIMITER = "limiter"
    SAVE = "save"


# The order of the work, always. Around these the engine reads the song first, and after the
# limiter changes the sample rate and dithers, each at most once. Later, repairs go in after the
# reading and enhancing goes in after RANGE.
STEP_ORDER: Final[tuple[StepKind, ...]] = (
    StepKind.CUT,
    StepKind.CHANNELS,
    StepKind.RUMBLE,
    StepKind.TONE,
    StepKind.RANGE,
    StepKind.LOUDNESS,
    StepKind.LIMITER,
    StepKind.SAVE,
)
STEP_NAMES: Final[Mapping[StepKind, str]] = {
    StepKind.CUT: "Cut silence",
    StepKind.CHANNELS: "Mono or stereo",
    StepKind.RUMBLE: "Take away rumble",
    StepKind.TONE: "Tone",
    StepKind.RANGE: "Lift quiet parts",
    StepKind.LOUDNESS: "Same loudness",
    StepKind.LIMITER: "Peak limit",
    StepKind.SAVE: "Save as",
}


class SoundMark(StrEnum):
    """What was done to the sound. The strongest mark counts for a chain and for a song."""

    KEEPS = "keeps"
    CHANGES = "changes"
    ADDS = "adds"


MARK_ORDER: Final[tuple[SoundMark, ...]] = (SoundMark.KEEPS, SoundMark.CHANGES, SoundMark.ADDS)
MARK_NAMES: Final[Mapping[SoundMark, str]] = {
    SoundMark.KEEPS: "Keeps the sound",
    SoundMark.CHANGES: "Changes the sound",
    SoundMark.ADDS: "Adds new sound",
}


class _Step(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class CutStep(_Step):
    """Cut silence at the start and the end. The values are those of the Trim page."""

    step: Literal[StepKind.CUT] = StepKind.CUT
    least_seconds: float = Field(default=3.0, ge=1, le=60)
    keep_seconds: float = Field(default=0.5, ge=0, le=5)
    level_db: float = Field(default=-60, ge=-80, le=-40)

    def choices(self) -> SilenceChoices:
        return SilenceChoices(self.least_seconds, self.keep_seconds, self.level_db)


class ChannelsStep(_Step):
    """Mix down to stereo or mono. A song that has no more channels than this stays as it is."""

    step: Literal[StepKind.CHANNELS] = StepKind.CHANNELS
    channels: Literal[1, 2] = 2


class RumbleStep(_Step):
    """Take away what lies below the music: rumble of a turntable, an offset."""

    step: Literal[StepKind.RUMBLE] = StepKind.RUMBLE
    below_hz: Literal[20, 35] = 20


class ToneBand(_Step):
    """One bend of the tone curve. ``width`` is the filter's Q: small is wide."""

    shape: Literal["low_shelf", "peak", "high_shelf"] = "peak"
    hz: float = Field(ge=20, le=20_000)
    gain_db: float = Field(ge=-12, le=12)
    width: float = Field(default=0.7, ge=0.1, le=10)


# The ready-made tones. Any other curve is the person's own.
TONES: Final[Mapping[str, tuple[ToneBand, ...]]] = {
    "less_bass": (ToneBand(shape="low_shelf", hz=90, gain_db=-3),),
    "warmer": (ToneBand(hz=3_000, gain_db=-1.5),),
    "clearer": (ToneBand(hz=5_000, gain_db=1.5),),
}


class ToneStep(_Step):
    """Shape the tone, the same way for every song."""

    step: Literal[StepKind.TONE] = StepKind.TONE
    bands: tuple[ToneBand, ...] = Field(default=TONES["warmer"], min_length=1, max_length=10)


class RangeStep(_Step):
    """Bring quiet and loud closer together, in songs whose loudness range is over ``over_lu``.

    0 does it for every song."""

    step: Literal[StepKind.RANGE] = StepKind.RANGE
    ratio: Literal[2, 3] = 2
    over_lu: float = Field(default=9, ge=0, le=30)


class LoudnessStep(_Step):
    """Make all songs equally loud: every choice of Audio leveling.

    Alone and in place it is Audio leveling. In any other chain the gain goes into the one new
    file, by ``mode`` and ``target_lufs``, for songs that are off by more than ``off_by_lu``;
    ``method``, ``missing_only``, ``physical_both`` and ``aac_gain`` then only wait, so that
    nothing is lost when the other steps are taken away again."""

    step: Literal[StepKind.LOUDNESS] = StepKind.LOUDNESS
    method: LevelingMethod = LevelingMethod.TAGS
    mode: LevelingMode = LevelingMode.TRACK
    target_lufs: LevelingTarget = -18
    missing_only: bool = True
    allow_lossy_reencode: bool = False
    physical_both: PhysicalBothMode = PhysicalBothMode.ALBUM_AND_TAGS
    aac_gain: AacGainChoice = AacGainChoice.LOSSLESS_GAIN
    off_by_lu: float = Field(default=1, ge=0, le=6)

    @model_validator(mode="after")
    def _choices_fit(self) -> Self:
        self.options()
        return self

    def options(self) -> LevelingOptions:
        return LevelingOptions(
            self.method,
            self.mode,
            self.target_lufs,
            self.missing_only,
            self.allow_lossy_reencode,
            self.physical_both,
            self.aac_gain,
        )

    @classmethod
    def of(cls, options: LevelingOptions, *, off_by_lu: float = 1) -> LoudnessStep:
        return cls(
            method=options.method,
            mode=options.mode,
            target_lufs=options.target_lufs,
            missing_only=options.missing_only,
            allow_lossy_reencode=options.allow_lossy_reencode,
            physical_both=options.physical_both,
            aac_gain=options.aac_gain,
            off_by_lu=off_by_lu,
        )


class LimiterStep(_Step):
    """Hold the true peaks at or below this level, so that a louder song doesn't clip."""

    step: Literal[StepKind.LIMITER] = StepKind.LIMITER
    ceiling_dbtp: Literal[-1, -2] = -1


class SaveStep(_Step):
    """The format of the new file. A chain without this step keeps each song's own format."""

    step: Literal[StepKind.SAVE] = StepKind.SAVE
    target: ConversionTarget = ConversionTarget.FLAC
    quality: int | float | None = None
    bitrate_kbps: int | None = None
    mp3_preset: Mp3Preset | None = None
    sample_rate_cap_hz: int | None = None
    sample_bits_cap: int | None = None
    # Bits of a lossless file made from a lossy song. None: the setting "FLAC from lossy songs".
    lossy_source_bits: Literal[16, 24] | None = None
    # A higher sample rate adds nothing, so it is only ever the person's own choice.
    raise_rate_to_hz: Literal[88_200, 96_000, 176_400, 192_000] | None = None

    @model_validator(mode="after")
    def _choices_fit(self) -> Self:
        # Whatever a usual song has, a wrong quality or cap is refused here and not song by song.
        plan_conversion_audio(ConversionSourceAudio(48_000, 2, 16, True), self.options())
        if self.raise_rate_to_hz is not None:
            if not self.target.lossless:
                raise ValueError("Only a lossless format can take a higher sample rate.")
            if self.sample_rate_cap_hz is not None:
                raise ValueError("Choose a highest sample rate or a higher one, not both.")
        return self

    def options(self) -> ConversionOptions:
        return ConversionOptions(
            self.target,
            self.quality,
            self.bitrate_kbps,
            self.mp3_preset,
            self.sample_rate_cap_hz,
            self.sample_bits_cap,
        )

    @classmethod
    def of(cls, options: ConversionOptions) -> SaveStep:
        return cls(
            target=options.target,
            quality=options.quality,
            bitrate_kbps=options.bitrate_kbps,
            mp3_preset=options.mp3_preset,
            sample_rate_cap_hz=options.sample_rate_cap_hz,
            sample_bits_cap=options.sample_bits_cap,
        )


type SoundStep = Annotated[
    CutStep
    | ChannelsStep
    | RumbleStep
    | ToneStep
    | RangeStep
    | LoudnessStep
    | LimiterStep
    | SaveStep,
    Field(discriminator="step"),
]


def in_order[S: _Step](steps: Iterable[S]) -> tuple[S, ...]:
    """The steps in the order of the work. The same step twice is refused."""

    found: dict[StepKind, S] = {}
    for step in steps:
        kind = _kind(step)
        if kind in found:
            raise SoundChainError(f'"{STEP_NAMES[kind]}" can be in the steps only once.')
        found[kind] = step
    return tuple(found[kind] for kind in STEP_ORDER if kind in found)


def _kind(step: _Step) -> StepKind:
    return StepKind(getattr(step, "step", ""))


class SoundPlace(StrEnum):
    """Where the result goes. The names are those of a format conversion's location."""

    BESIDE = "beside"
    MIRROR_TREE = "mirror_tree"
    REPLACE = "replace"
    EXPORT_ONLY = "export_only"


class SoundChain(BaseModel):
    """The chosen steps, always in order, and where the result goes.

    A chain is never changed: ``adding``, ``without`` and ``placed`` make a new one and take
    everything else along."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = CHAIN_VERSION
    steps: tuple[SoundStep, ...] = ()
    place: SoundPlace = SoundPlace.BESIDE
    # For "in another folder" only. It may still be missing while the person chooses.
    folder: str | None = Field(default=None, min_length=1, max_length=32_767)
    by_album: bool = False

    @field_validator("steps")
    @classmethod
    def _ordered(cls, steps: tuple[SoundStep, ...]) -> tuple[SoundStep, ...]:
        return in_order(steps)

    @model_validator(mode="after")
    def _place_fits(self) -> Self:
        away = self.place in {SoundPlace.MIRROR_TREE, SoundPlace.EXPORT_ONLY}
        if self.folder is not None and not away:
            raise ValueError("Only copies in another folder have a folder.")
        if self.by_album and self.place is not SoundPlace.EXPORT_ONLY:
            raise ValueError("Only exported copies can be put in folders by artist and album.")
        return self

    @property
    def kinds(self) -> tuple[StepKind, ...]:
        return tuple(_kind(step) for step in self.steps)

    @property
    def in_place(self) -> bool:
        return self.place is SoundPlace.REPLACE

    def find[S: _Step](self, kind: type[S]) -> S | None:
        return next((step for step in self.steps if isinstance(step, kind)), None)

    def adding(self, step: SoundStep) -> SoundChain:
        """This chain with ``step``, which takes the place of one of the same kind."""

        others = tuple(old for old in self.steps if _kind(old) is not _kind(step))
        return self._with(steps=in_order((*others, step)))

    def without(self, kind: StepKind) -> SoundChain:
        return self._with(steps=tuple(step for step in self.steps if _kind(step) is not kind))

    def placed(
        self, place: SoundPlace, folder: str | None = None, *, by_album: bool = False
    ) -> SoundChain:
        return self._with(place=place, folder=folder, by_album=by_album)

    def _with(self, **changes: Any) -> SoundChain:
        return SoundChain(
            **{name: getattr(self, name) for name in type(self).model_fields} | changes
        )


class SoundPage(StrEnum):
    STEPS = "steps"
    LEVELING = "leveling"
    TRIM = "trim"


class SoundWriter(StrEnum):
    """The operations that check and write a chain."""

    LEVELING = "library.leveling"
    TRIM = "audio.trim"
    CONVERSION = "library.convert_formats"
    SOUND = "library.sound"


@dataclass(frozen=True, slots=True)
class SoundRoute:
    page: SoundPage
    writer: SoundWriter


# The formats whose own pieces can be cut without encoding anything again.
TRIM_SUFFIXES: Final = frozenset({".mp3", ".flac", ".wav", ".aif", ".aiff"})


def route(chain: SoundChain, suffix: str | None = None) -> SoundRoute:
    """The page a chain shows and the operations that write it.

    With ``suffix`` (".m4a") the writer for one song of that format: a cut in place of a song
    whose format can't be cut as it is goes through a new file."""

    kinds = set(chain.kinds)
    if not kinds:
        raise SoundChainError("Choose at least one step.")
    if kinds == {StepKind.LOUDNESS} and chain.in_place:
        return SoundRoute(SoundPage.LEVELING, SoundWriter.LEVELING)
    if kinds == {StepKind.CUT} and chain.in_place:
        whole = suffix is None or suffix.casefold() in TRIM_SUFFIXES
        return SoundRoute(SoundPage.TRIM, SoundWriter.TRIM if whole else SoundWriter.SOUND)
    save = chain.find(SaveStep)
    if kinds == {StepKind.SAVE} and save is not None and save.raise_rate_to_hz is None:
        return SoundRoute(SoundPage.STEPS, SoundWriter.CONVERSION)
    return SoundRoute(SoundPage.STEPS, SoundWriter.SOUND)


def strongest(marks: Iterable[SoundMark]) -> SoundMark:
    return max(marks, key=MARK_ORDER.index, default=SoundMark.KEEPS)


def step_mark(step: SoundStep) -> SoundMark:
    """What a step does to the sound when it is written into a new file."""

    if isinstance(step, CutStep):
        return SoundMark.KEEPS
    if isinstance(step, SaveStep):
        keeps = step.target.lossless and not (
            step.sample_rate_cap_hz or step.sample_bits_cap or step.raise_rate_to_hz
        )
        return SoundMark.KEEPS if keeps else SoundMark.CHANGES
    return SoundMark.CHANGES


def sound_mark(chain: SoundChain) -> SoundMark:
    """What the chain does to the sound, before any song was looked at.

    ``SongPlan.mark`` says it for one song: a cap does nothing to a song that is below it."""

    loudness = chain.find(LoudnessStep)
    if loudness is not None and route(chain).writer is SoundWriter.LEVELING:
        tags = loudness.method is LevelingMethod.TAGS
        return SoundMark.KEEPS if tags else SoundMark.CHANGES
    return strongest(step_mark(step) for step in chain.steps)


NO_RECOVERY: Final = (
    "Choose a recovery folder in Settings first. BeatNeat keeps every original there."
)
ENHANCED_STAYS_AWAY: Final = (
    "A file with new sound never replaces the original while “Enhanced files may replace the "
    "original” is off in Settings."
)


def may_replace(mark: SoundMark, *, enhanced_may_replace: bool) -> bool:
    """Whether a song with this mark may take its original's place. Asked at every such write;
    ``enhanced_may_replace`` is the setting ``sound_enhanced_may_replace``."""

    return mark is not SoundMark.ADDS or enhanced_may_replace


def to_document(chain: SoundChain, *, with_folder: bool = True) -> dict[str, Any]:
    """The chain as JSON values: for the interfaces, saved recipes and the page's memory.

    A recipe that is passed on leaves out the folder of the person who made it."""

    left_out = None if with_folder else {"folder"}
    return chain.model_dump(mode="json", exclude_none=True, exclude=left_out)


def from_document(document: object) -> SoundChain:
    """Read a chain back. An unknown step or choice is refused, never left out in silence."""

    if isinstance(document, SoundChain):
        return document
    if not isinstance(document, Mapping):
        raise SoundChainError("A chain is an object with its steps.")
    if document.get("version", CHAIN_VERSION) != CHAIN_VERSION:
        raise SoundChainError("These steps were saved by a newer BeatNeat.")
    steps = document.get("steps", ())
    for step in steps if isinstance(steps, (list, tuple)) else ():
        kind = step.get("step") if isinstance(step, Mapping) else getattr(step, "step", None)
        # A list or an object can't even be looked up in a set.
        if not isinstance(kind, str) or kind not in set(StepKind):
            raise SoundChainError(f'BeatNeat doesn\'t know the step "{kind}".')
    try:
        return SoundChain.model_validate(dict(document))
    except ValidationError as error:
        raise SoundChainError(_plain(error)) from error


def _plain(error: ValidationError) -> str:
    first = error.errors(include_url=False)[0]
    cause = first.get("ctx", {}).get("error")
    if isinstance(cause, ValueError):
        return str(cause)
    # ("steps", 0, "tone", "bands", 0, "hz") reads "steps, tone, bands, hz".
    where = ", ".join(str(part) for part in first["loc"] if not isinstance(part, int))
    return f"{where}: {first['msg']}."
