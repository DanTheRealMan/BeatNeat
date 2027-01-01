"""The Sound workshop in words (0.9.11): its goals, its steps, their marks and the one sentence.

No widget: the page, a question and a test read the same words here. A goal is a ready-made chain
of steps; :func:`sentence` says what a chain will do to the chosen songs.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from html import escape
from typing import Any, Final

from beatneat.domain.audio_leveling import LevelingMethod, LevelingMode
from beatneat.domain.format_conversion import ConversionTarget, Mp3Preset
from beatneat.domain.sound_chain import (
    TONES,
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundMark,
    SoundPlace,
    SoundStep,
    SoundWriter,
    StepKind,
    ToneStep,
    route,
    sound_mark,
    step_mark,
)
from beatneat.messages import Message, display_number
from beatneat.ui import review_messages as labels
from beatneat.ui.tool_texts import tool_text
from beatneat.ui.window_text import BREAK_MARK, breakable_at_separators
from beatneat.ui.write_space_words import space_words

MARK_WORDS: Final[Mapping[SoundMark, tuple[Message, Message]]] = {
    SoundMark.KEEPS: (labels.SOUND_MARK_KEEPS, labels.SOUND_MARK_KEEPS_TIP),
    SoundMark.CHANGES: (labels.SOUND_MARK_CHANGES, labels.SOUND_MARK_CHANGES_TIP),
    SoundMark.ADDS: (labels.SOUND_MARK_ADDS, labels.SOUND_MARK_ADDS_TIP),
}
STEP_WORDS: Final[Mapping[StepKind, Message]] = {
    StepKind.CUT: labels.SOUND_STEP_CUT,
    StepKind.CHANNELS: labels.SOUND_STEP_CHANNELS,
    StepKind.RUMBLE: labels.SOUND_STEP_RUMBLE,
    StepKind.TONE: labels.SOUND_STEP_TONE,
    StepKind.RANGE: labels.SOUND_STEP_RANGE,
    StepKind.LOUDNESS: labels.SOUND_STEP_LOUDNESS,
    StepKind.LIMITER: labels.SOUND_STEP_LIMITER,
    StepKind.SAVE: labels.SOUND_STEP_SAVE,
}
# Every step as it starts, when a person adds it.
FIRST: Final[Mapping[StepKind, SoundStep]] = {
    StepKind.CUT: CutStep(),
    StepKind.CHANNELS: ChannelsStep(),
    StepKind.RUMBLE: RumbleStep(),
    StepKind.TONE: ToneStep(),
    StepKind.RANGE: RangeStep(),
    StepKind.LOUDNESS: LoudnessStep(),
    StepKind.LIMITER: LimiterStep(),
    StepKind.SAVE: SaveStep(),
}
# The formats with the names people know (proper names in every language).
FORMATS: Final[Mapping[ConversionTarget, str]] = {
    ConversionTarget.FLAC: "FLAC",
    ConversionTarget.ALAC: "ALAC (M4A)",
    ConversionTarget.WAV: "WAV",
    ConversionTarget.AIFF: "AIFF",
    ConversionTarget.MP3: "MP3",
    ConversionTarget.AAC: "AAC (M4A)",
    ConversionTarget.OPUS: "Opus",
    ConversionTarget.OGG_VORBIS: "Ogg Vorbis",
}
MP3_PRESETS: Final[Mapping[Mp3Preset, str]] = {
    Mp3Preset.V0: "VBR V0",
    Mp3Preset.V2: "VBR V2",
    Mp3Preset.CBR_320: "CBR 320",
}
# Where a folder for the new files is chosen.
NEEDS_FOLDER: Final = frozenset({SoundPlace.MIRROR_TREE, SoundPlace.EXPORT_ONLY})
_TONE_WORDS: Final[Mapping[str, tuple[Message, Message]]] = {
    "less_bass": (labels.SOUND_TONE_BASS, labels.SOUND_DO_BASS),
    "warmer": (labels.SOUND_TONE_WARMER, labels.SOUND_DO_WARMER),
    "clearer": (labels.SOUND_TONE_CLEARER, labels.SOUND_DO_CLEARER),
    "": (labels.SOUND_TONE_OWN, labels.SOUND_DO_TONE),
}
_PLACES: Final[Mapping[SoundPlace, tuple[Message, Message]]] = {
    SoundPlace.BESIDE: (labels.SOUND_DO_BESIDE, labels.SOUND_DO_BESIDE_AS),
    SoundPlace.MIRROR_TREE: (labels.SOUND_DO_FOLDER, labels.SOUND_DO_FOLDER_AS),
    SoundPlace.REPLACE: (labels.SOUND_DO_REPLACE, labels.SOUND_DO_REPLACE_AS),
    SoundPlace.EXPORT_ONLY: (labels.SOUND_DO_EXPORT, labels.SOUND_DO_EXPORT_AS),
}
# Sentences of the service that name something, as patterns.
_SAID: Final[tuple[tuple[Message, re.Pattern[str]], ...]] = tuple(
    (message, re.compile(re.sub(r"\\{(\w+)\\}", r"(?P<\1>.+)", re.escape(message.text))))
    for message in (
        labels.SOUND_SAID_REACH,
        labels.SOUND_SAID_CHANNELS,
        labels.SOUND_SAID_MARKS_PICTURES,
    )
)
# The same with a count (``domain/chapters``).
_COUNTED: Final[tuple[tuple[Message, re.Pattern[str]], ...]] = tuple(
    (
        message,
        re.compile(
            "|".join(
                re.escape(form).replace(r"\{n\}", r"(\d+)")
                for form in (message.text, message.plural)
            )
        ),
    )
    for message in (
        labels.SOUND_SAID_MARKS_LOST,
        labels.SOUND_SAID_MARKS_CUT,
        labels.SOUND_SAID_MARKS_GONE,
    )
)
_LONG_WORD: Final = re.compile(rf"([^\s{BREAK_MARK}]{{24}})(?=[^\s{BREAK_MARK}])")
# Around the parts of the sentence that the person chose.
_OPEN, _CLOSE = "\ue000", "\ue001"


@dataclass(frozen=True, slots=True)
class Goal:
    """Something to do with songs: its card, and the steps it starts with."""

    key: str
    name: str
    note: str
    chain: SoundChain
    # A saved recipe of the person: its identity, and the version the steps are from.
    recipe_id: str = ""


@dataclass(frozen=True, slots=True)
class Sentence:
    """What a chain does, in words, and the same as rich text with the choices in bold."""

    plain: str
    rich: str = field(compare=False)


_MP3: Final = ConversionTarget.MP3
_FOLDER: Final = SoundPlace.MIRROR_TREE
_IN_PLACE: Final = SoundPlace.REPLACE


def said_by_service(said: str) -> str:
    """A sentence of the service in the reader's language. One without a text of its own stays
    English."""

    for message, pattern in _SAID:
        if found := pattern.fullmatch(said):
            return message(**found.groupdict())
    for message, pattern in _COUNTED:
        if found := pattern.fullmatch(said):
            return message(n=int(found[1] or found[2]))
    return space_words(tool_text(said))


def step_detail(detail: str) -> str:
    """Localise facts from the sound preview without changing the saved values."""

    def decimal(value: str) -> str:
        sign = "+" if value.startswith("+") else ""
        return sign + display_number(float(value), decimals=len(value.partition(".")[2]))

    def fact(part: str) -> str:
        if cut := re.fullmatch(r"(\d+\.\d) s at the (start|end)", part):
            label = labels.SOUND_START_TIME if cut[2] == "start" else labels.SOUND_END_TIME
            return label(seconds=decimal(cut[1]))
        if rate := re.fullmatch(r"about (\d+) kbps", part):
            return labels.SOUND_ABOUT_RATE(rate=rate[1])
        if peak := re.fullmatch(r"At most (-?\d+(?:\.\d+)?) dBTP", part):
            return labels.SOUND_PEAK_MAX(peak=decimal(peak[1]))
        if below := re.fullmatch(r"Below (\d+) Hz", part):
            return labels.SOUND_BELOW_HZ(hz=int(below[1]))
        if band := re.fullmatch(r"([+-]?\d+(?:\.\d+)?) dB at (\d+(?:\.\d+)?) Hz", part):
            return labels.SOUND_BAND_GAIN(gain=decimal(band[1]), hz=decimal(band[2]))
        if value := re.fullmatch(r"([+-]?\d+(?:\.\d+)?)( dB| kHz|:1)", part):
            return decimal(value[1]) + value[2]
        return tool_text(part)

    return ", ".join(fact(part) for part in detail.split(", "))


def goals(loudness: LoudnessStep | None = None, cut: CutStep | None = None) -> tuple[Goal, ...]:
    """The ready-made goals, the usual ones first. ``loudness`` holds the person's own target
    and level; tags keep the sound, so this goal never takes another method from it. ``cut``
    holds what the person's own settings call silence."""

    own = loudness or LoudnessStep()
    tags = own.model_copy(update={"method": LevelingMethod.TAGS})
    songs = LoudnessStep(target_lufs=-14)
    albums = LoudnessStep(mode=LevelingMode.ALBUM, target_lufs=own.target_lufs)
    limit = LimiterStep()
    mp3, small = SaveStep(target=_MP3, mp3_preset=Mp3Preset.V0), SaveStep(target=_MP3)
    made: tuple[tuple[str, Message, Message, SoundPlace, tuple[SoundStep, ...]], ...] = (
        ("even", labels.SOUND_GOAL_EVEN, labels.SOUND_GOAL_EVEN_NOTE, _IN_PLACE, (tags,)),
        (
            "car",
            labels.SOUND_GOAL_CAR,
            labels.SOUND_GOAL_CAR_NOTE,
            _FOLDER,
            (CutStep(), RangeStep(), songs, limit, mp3),
        ),
        ("phone", labels.SOUND_GOAL_PHONE, labels.SOUND_GOAL_PHONE_NOTE, _FOLDER, (small,)),
        (
            "format",
            labels.SOUND_GOAL_FORMAT,
            labels.SOUND_GOAL_FORMAT_NOTE,
            SoundPlace.BESIDE,
            (SaveStep(),),
        ),
        (
            "silence",
            labels.SOUND_GOAL_SILENCE,
            labels.SOUND_GOAL_SILENCE_NOTE,
            _IN_PLACE,
            (cut or CutStep(),),
        ),
        (
            "records",
            labels.SOUND_GOAL_RECORDS,
            labels.SOUND_GOAL_RECORDS_NOTE,
            _FOLDER,
            (CutStep(), RumbleStep(), albums, limit, SaveStep()),
        ),
        (
            "dj",
            labels.SOUND_GOAL_DJ,
            labels.SOUND_GOAL_DJ_NOTE,
            _FOLDER,
            (CutStep(), songs, limit, SaveStep(target=ConversionTarget.AIFF)),
        ),
        ("own", labels.SOUND_GOAL_OWN, labels.SOUND_GOAL_OWN_NOTE, SoundPlace.BESIDE, ()),
    )
    return tuple(
        Goal(key, name(), note(), SoundChain(steps=steps, place=place))
        for key, name, note, place, steps in made
    )


def chain_mark(chain: SoundChain) -> SoundMark | None:
    """The strongest mark of the chain; None while it has no step."""

    return sound_mark(chain) if chain.steps else None


def mark_of(step: SoundStep, chain: SoundChain) -> SoundMark:
    """What this step does to the sound in this chain: loudness tags alone keep it."""

    return sound_mark(chain) if len(chain.steps) == 1 else step_mark(step)


def tone_name(step: ToneStep) -> str:
    """The ready-made tone of these bends; "" for a person's own."""

    return next((name for name, bands in TONES.items() if bands == step.bands), "")


def number(value: float) -> str:
    """0.5, 3 and -14: no more decimals than the value has."""

    return display_number(value, decimals=0 if float(value).is_integer() else 1)


def format_words(step: SaveStep) -> str:
    """The new format with its quality: "FLAC", "MP3 VBR V0", "Opus 128 kbps"."""

    name = FORMATS[step.target]
    if step.target is ConversionTarget.MP3:
        return f"{name} {MP3_PRESETS[step.mp3_preset or Mp3Preset.V2]}"
    if step.bitrate_kbps is not None:
        return labels.SOUND_FACT_KBPS(format=name, rate=step.bitrate_kbps)
    if step.quality is not None:
        return labels.SOUND_FACT_QUALITY(format=name, number=number(step.quality))
    return name


def step_fact(step: SoundStep) -> str:
    """The step's setting on its card."""

    if isinstance(step, CutStep):
        return labels.SOUND_FACT_CUT(n=round(step.least_seconds))
    if isinstance(step, ChannelsStep):
        return (labels.SOUND_MONO if step.channels == 1 else labels.SOUND_STEREO)()
    if isinstance(step, RumbleStep):
        return labels.SOUND_BELOW_HZ(hz=step.below_hz)
    if isinstance(step, ToneStep):
        return _TONE_WORDS[tone_name(step)][0]()
    if isinstance(step, RangeStep):
        if not step.over_lu:
            return labels.SOUND_FACT_RANGE_ALL()
        return labels.SOUND_FACT_RANGE(number=number(step.over_lu))
    if isinstance(step, LoudnessStep):
        return labels.SOUND_FACT_LOUDNESS(number=number(step.target_lufs))
    if isinstance(step, LimiterStep):
        return labels.SOUND_FACT_LIMITER(db=number(step.ceiling_dbtp))
    shown = format_words(step)
    if rate := step.raise_rate_to_hz or step.sample_rate_cap_hz:
        shown = labels.SOUND_FACT_RATE(format=shown, rate=number(rate / 1000))
    if step.sample_bits_cap:
        shown = labels.SOUND_FACT_BITS(format=shown, bits=step.sample_bits_cap)
    return shown


def sentence(chain: SoundChain, scope: Mapping[str, Any] | None, *, selected: int = 0) -> Sentence:
    """What happens to which songs, and where the result goes. ``scope`` is that of the page
    (None: not chosen yet); ``selected`` counts the songs that Library has selected."""

    if not chain.steps:
        text = labels.SOUND_SENTENCE_NONE()
        return Sentence(text, escape(text))
    done = [_clause(step, chain) for step in chain.steps]
    if (last := _where(chain)) and chain.find(SaveStep) is not None:
        done[-1] = last
    elif last:
        done.append(last)
    songs = _bold(_songs(scope or {}, selected))
    if len(done) == 1:
        marked = labels.SOUND_SENTENCE_ONE(songs=songs, step=done[0])
    else:
        steps = labels.SOUND_AND(first=", ".join(done[:-1]), last=done[-1])
        marked = labels.SOUND_SENTENCE(songs=songs, steps=steps)
    # A long path has no space to wrap at, and would make the page wider than its window.
    wraps = _LONG_WORD.sub(rf"\1{BREAK_MARK}", breakable_at_separators(marked))
    return Sentence(
        marked.replace(_OPEN, "").replace(_CLOSE, ""),
        escape(wraps).replace(_OPEN, "<b>").replace(_CLOSE, "</b>"),
    )


def _bold(text: str) -> str:
    """Which songs, which format and where: what a glance at the sentence should catch."""

    return f"{_OPEN}{text}{_CLOSE}"


def _songs(scope: Mapping[str, Any], selected: int) -> str:
    if paths := scope.get("paths"):
        return labels.SOUND_SONGS_SELECTED(n=max(selected, len(paths)))
    if album := scope.get("album"):
        return labels.SOUND_SONGS_ALBUM(name=str(album))
    if folder := scope.get("folder"):
        return labels.SOUND_SONGS_FOLDER(folder=str(folder))
    return (labels.SOUND_SONGS_ALL if scope.get("library") else labels.SOUND_SONGS_NONE)()


def _clause(step: SoundStep, chain: SoundChain) -> str:
    if isinstance(step, CutStep):
        return labels.SOUND_DO_CUT()
    if isinstance(step, ChannelsStep):
        return (labels.SOUND_DO_MONO if step.channels == 1 else labels.SOUND_DO_STEREO)()
    if isinstance(step, RumbleStep):
        return labels.SOUND_DO_RUMBLE(hz=step.below_hz)
    if isinstance(step, ToneStep):
        return _TONE_WORDS[tone_name(step)][1]()
    if isinstance(step, RangeStep):
        return labels.SOUND_DO_RANGE()
    if isinstance(step, LoudnessStep):
        leveling = route(chain).writer is SoundWriter.LEVELING
        if leveling and step.method is LevelingMethod.TAGS:
            return labels.SOUND_DO_TAGS()
        songs = step.mode is LevelingMode.TRACK
        return (labels.SOUND_DO_LOUDNESS if songs else labels.SOUND_DO_LOUDNESS_ALBUM)()
    if isinstance(step, LimiterStep):
        return labels.SOUND_DO_LIMITER(db=number(step.ceiling_dbtp))
    return ""  # Save as is said with its place (``_where``).


def _where(chain: SoundChain) -> str:
    """Where the result goes. "": the song itself takes the tags, or loses its silence."""

    save = chain.find(SaveStep)
    if route(chain).writer in {SoundWriter.LEVELING, SoundWriter.TRIM}:
        return ""
    plain, named = _PLACES[chain.place]
    values = {}
    if chain.place in NEEDS_FOLDER:
        values["folder"] = _bold(chain.folder or labels.SOUND_NO_FOLDER())
    if save is not None:
        return named(format=_bold(format_words(save)), **values)
    return _bold(plain()) if chain.in_place else plain(**values)


__all__ = [
    "FIRST",
    "FORMATS",
    "MARK_WORDS",
    "MP3_PRESETS",
    "NEEDS_FOLDER",
    "STEP_WORDS",
    "Goal",
    "Sentence",
    "chain_mark",
    "format_words",
    "goals",
    "mark_of",
    "number",
    "sentence",
    "step_fact",
    "tone_name",
]
