"""Which steps of a chain each song needs, and with which numbers.

Part of the Sound workshop. Nothing here reads a file: the songs come with what was measured. A
song that needs nothing gets no plan. The songs of one album that go together get one gain, one
headroom and the same steps, so that the album stays in balance and its seams stay whole.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import pairwise
from pathlib import Path
from typing import Final

from beatneat.audio.loudness import LoudnessMeasurement, combine_loudness
from beatneat.audio.sound_filters import shaped
from beatneat.audio.sound_levels import gain_for
from beatneat.audio.sound_levels import lufs_of as lufs_of
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
)
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundChain,
    SoundStep,
    StepKind,
    ToneStep,
)
from beatneat.domain.sound_plan import (
    CLIPPING_DBTP,
    HIGHEST_PEAK_DBTP,
    Context,
    LeftOut,
    Neighbour,
    SampleRange,
    SongPlan,
    SoundMeasure,
    SourceSound,
)

SILENT_SONG: Final = "This song is silent."
# Below this a gain is not worth a new file.
_LEAST_GAIN_DB: Final = 0.1
# The meter rounds a peak up a little; the gain leaves that much more room.
_PEAK_MARGIN_DB: Final = 0.02
_CHANGE_THE_LEVEL: Final = (ChannelsStep, RumbleStep, ToneStep, RangeStep)
# Their filters hear what plays just before and after.
_HEAR_THE_SONG_BESIDE: Final = (RumbleStep, ToneStep, RangeStep, LimiterStep)
_VORBIS_KBPS: Final = ((6.0, 192), (7.0, 224), (8.0, 256), (9.0, 320), (10.0, 500))
_OWN_FORMATS: Final[Mapping[str, Mapping[str, ConversionTarget]]] = {
    ".flac": {"flac": ConversionTarget.FLAC},
    ".m4a": {"alac": ConversionTarget.ALAC, "aac": ConversionTarget.AAC},
    ".mp3": {"mp3": ConversionTarget.MP3},
    ".opus": {"opus": ConversionTarget.OPUS},
    ".ogg": {"vorbis": ConversionTarget.OGG_VORBIS},
}


def own_format(suffix: str, sound: SourceSound, *, flac_level: int = 8) -> ConversionOptions | None:
    """The song's own format, for a chain without Save as. None: BeatNeat can't write it.

    A lossy song is never saved with fewer bits than it had."""

    ending, codec = suffix.casefold(), sound.codec.casefold()
    kbps = sound.bitrate_kbps or 0
    if codec.startswith("pcm_"):
        wave = {".wav": ConversionTarget.WAV, ".aiff": ConversionTarget.AIFF}.get(ending)
        return None if wave is None else ConversionOptions(wave)
    target = _OWN_FORMATS.get(ending, {}).get(codec)
    if target is None:
        return None
    if target is ConversionTarget.FLAC:
        return ConversionOptions(target, quality=flac_level)
    if target is ConversionTarget.MP3:
        full = kbps >= 300 and sound.audio.sample_rate_hz >= 32_000
        return ConversionOptions(target, mp3_preset=Mp3Preset.CBR_320 if full else Mp3Preset.V0)
    if target is ConversionTarget.AAC:
        return ConversionOptions(target, bitrate_kbps=min(320, max(192, kbps)))
    if target is ConversionTarget.OPUS:
        return ConversionOptions(target, bitrate_kbps=min(510, max(128, kbps)))
    if target is ConversionTarget.OGG_VORBIS:
        quality = next((level for level, rate in _VORBIS_KBPS if rate >= kbps), 10.0)
        return ConversionOptions(target, quality=quality)
    return ConversionOptions(target)


def new_format(
    sound: SourceSound, own: ConversionTarget | None, audio: ConversionAudioPlan
) -> bool:
    """Whether the format alone asks for a new file: another one, another rate, fewer bits.

    An MP3 is not made into an MP3 again only because another quality is chosen."""

    source = sound.audio
    fewer_bits = (
        source.lossless
        and source.sample_bits is not None
        and audio.pcm_sample_bits is not None
        and audio.pcm_sample_bits < source.sample_bits
    )
    return (
        audio.target is not own
        or audio.sample_rate_hz != source.sample_rate_hz
        or audio.channels != source.channels
        or fewer_bits
    )


def early_steps(
    chain: SoundChain,
    sound: SourceSound,
    *,
    keep: SampleRange | None = None,
    not_cut: str = "",
    range_lu: float | None = None,
    silent: bool = False,
) -> tuple[tuple[SoundStep, ...], tuple[LeftOut, ...]]:
    """The steps before Loudness that this song needs. ``keep``: what the cut leaves of it, or
    None with the reason. ``range_lu``: its loudness range, or the widest one of its album."""

    steps: list[SoundStep] = []
    out: list[LeftOut] = []
    for step in chain.steps:
        why = ""
        if isinstance(step, CutStep):
            if keep is None or keep.length == sound.samples:
                why = not_cut or "It has no long silence at its start or end."
        elif isinstance(step, ChannelsStep):
            if sound.audio.channels <= step.channels:
                why = "It is mono." if sound.audio.channels == 1 else "It is stereo already."
        elif silent and isinstance(step, RumbleStep | ToneStep):
            why = SILENT_SONG
        elif isinstance(step, ToneStep):
            if not bends(step, sound.audio.sample_rate_hz):
                why = "This tone curve changes nothing in it."
        elif isinstance(step, RangeStep):
            if range_lu is None:
                why = "It is too short or too quiet to have a loudness range."
            elif step.over_lu and range_lu <= step.over_lu:
                why = (
                    f"Its loudness range is {range_lu:.0f} LU, which is not over {step.over_lu:g}."
                )
        elif not isinstance(step, RumbleStep):
            continue
        if why:
            out.append(LeftOut(step.step, why))
        else:
            steps.append(step)
    return tuple(steps), tuple(out)


def bends(step: ToneStep, rate_hz: int) -> bool:
    """Whether a tone curve does anything to a song of this sample rate.

    A bend of 0 dB does nothing, two that take each other back do nothing, and neither does one
    above the highest tone of the song."""

    return bool(shaped(step.bands, rate_hz))


def can_do_something(step: SoundStep, audio: ConversionSourceAudio) -> bool:
    """False for a step that this song can't need, as far as its format alone says it."""

    if isinstance(step, ChannelsStep):
        return audio.channels > step.channels
    return bends(step, audio.sample_rate_hz) if isinstance(step, ToneStep) else True


def changes_the_level(steps: Iterable[SoundStep]) -> bool:
    return any(isinstance(step, _CHANGE_THE_LEVEL) for step in steps)


def hears_the_song_beside(chain: SoundChain) -> bool:
    """Whether a step of the chain needs the end of the song before and the start of the next."""

    save = chain.find(SaveStep)
    other_rate = save is not None and (
        save.sample_rate_cap_hz or save.raise_rate_to_hz or save.target is ConversionTarget.OPUS
    )
    return bool(other_rate) or any(isinstance(step, _HEAR_THE_SONG_BESIDE) for step in chain.steps)


@dataclass(frozen=True, slots=True)
class SongToPlan:
    """One song with everything measured. ``measure``: how loud the new file is before its gain
    (:func:`before_loudness`); None when nothing of the chain asks for it."""

    key: str
    sound: SourceSound
    sha256: str
    audio: ConversionAudioPlan
    new_format: bool
    early: tuple[SoundStep, ...] = ()
    left_out: tuple[LeftOut, ...] = ()
    keep: SampleRange | None = None
    measure: SoundMeasure | None = None


@dataclass(frozen=True, slots=True)
class PlannedSong:
    """What comes out for one song. ``plan`` is None when it needs nothing.

    ``loudness_lufs``, ``true_peak_dbtp`` and ``range_lu`` are what the new file is expected to
    have."""

    plan: SongPlan | None
    left_out: tuple[LeftOut, ...] = ()
    peak_limited: bool = False
    loudness_lufs: float | None = None
    true_peak_dbtp: float | None = None
    range_lu: float | None = None


@dataclass(slots=True)
class _Work:
    song: SongToPlan
    steps: list[SoundStep]
    left_out: list[LeftOut]
    lufs: float | None
    peak: float | None  # dBTP, as the steps so far leave it
    gain: float = 0.0
    headroom: float = 0.0
    peak_limited: bool = False
    needed: bool = field(default=False)
    ceiling: float | None = None

    @property
    def keeps_its_peaks(self) -> bool:
        """Whether the new file holds the samples of the song, at most with fewer bits, so that no
        peak can grow."""

        song = self.song
        return (
            not changes_the_level(self.steps)
            and song.audio.target.lossless
            and song.sound.audio.lossless
            and song.audio.sample_rate_hz == song.sound.audio.sample_rate_hz
        )


def plan_songs(
    chain: SoundChain,
    songs: Sequence[SongToPlan],
    *,
    one_gain: bool = False,
    together: bool = False,
) -> dict[str, PlannedSong]:
    """Plan the songs of one album, or one song alone.

    ``one_gain``: the album gets one gain, by its loudness as a whole. ``together``: its songs
    play on into each other, so a step that one of them needs is done to all."""

    save = chain.find(SaveStep)
    loudness = chain.find(LoudnessStep)
    limiter = chain.find(LimiterStep)
    work = [
        _Work(
            song,
            list(song.early),
            list(song.left_out),
            lufs_of(song.measure),
            None if song.measure is None else song.measure.true_peak_dbtp,
        )
        for song in songs
    ]
    if loudness is not None:
        whole = combined(songs) if one_gain else None
        for item in work:
            _level(item, loudness, whole, limited=limiter is not None)
    if limiter is not None:
        above = [_above(item, limiter) for item in work]
        for item, needs in zip(work, above, strict=True):
            if needs or ((together or one_gain) and any(above)):
                item.steps.append(limiter)
                if item.peak is not None:
                    item.peak = min(item.peak, float(limiter.ceiling_dbtp))
            else:
                item.left_out.append(
                    LeftOut(StepKind.LIMITER, "Its peaks are below the limit already.")
                )
    for item in work:
        item.needed = bool(item.steps) or item.song.new_format
        if item.needed and save is not None:
            item.steps.append(save)
    _leave_headroom(work, album=loudness is None or one_gain)
    for item in work:
        item.ceiling = _ceiling(item, limiter)
    return {item.song.key: _planned(item) for item in work}


def combined(songs: Iterable[SongToPlan]) -> SoundMeasure | None:
    """The loudness of an album as a whole, from the readings of all its songs."""

    found = [song.measure for song in songs if song.measure is not None]
    whole = combine_loudness(LoudnessMeasurement(one.blocks, one.true_peak) for one in found)
    quiet = tuple(block for one in found for block in one.quiet)
    return SoundMeasure(whole.blocks, whole.peak, quiet=quiet) if whole.blocks else None


def _level(item: _Work, step: LoudnessStep, album: SoundMeasure | None, *, limited: bool) -> None:
    lufs = item.lufs if album is None else lufs_of(album)
    peak = item.peak if album is None else album.true_peak_dbtp
    if lufs is None or peak is None or not math.isfinite(peak):
        item.left_out.append(LeftOut(StepKind.LOUDNESS, "It is too quiet to have a loudness."))
        return
    # In thousandths, so that 0.1 is 0.1: the readings are sums of many small numbers.
    wanted = round(step.target_lufs - lufs, 3)
    if abs(wanted) <= step.off_by_lu or abs(wanted) < _LEAST_GAIN_DB:
        whose = "It is" if album is None else "The album is"
        item.left_out.append(LeftOut(StepKind.LOUDNESS, f"{whose} at {lufs:.1f} LUFS already."))
        return
    reference = album or item.song.measure
    if reference is not None:
        adjusted = gain_for(reference, step.target_lufs, wanted)
        if adjusted is not None:
            wanted = adjusted
    room = HIGHEST_PEAK_DBTP - _PEAK_MARGIN_DB - peak
    gain = _down(wanted if limited else min(wanted, room))
    if wanted > 0 and gain < _LEAST_GAIN_DB:
        item.left_out.append(
            LeftOut(StepKind.LOUDNESS, "Its peaks leave no room to make it louder.")
        )
        item.peak_limited = True
        return
    item.gain = gain
    item.peak_limited = not limited and wanted > room
    item.steps.append(step)
    item.lufs = lufs_of(item.song.measure, gain)
    if item.peak is not None:
        item.peak += gain


def _down(value: float) -> float:
    """Two decimals, never more than ``value``. 0.2 stays 0.2, however a computer holds it."""

    return math.floor(round(value * 100, 6)) / 100


def _above(item: _Work, limiter: LimiterStep) -> bool:
    """Whether the limiter has work. A song that is written anew anyway stays a little below the
    limit, because the dither comes on top."""

    margin = _PEAK_MARGIN_DB if item.steps or item.song.new_format else 0.0
    return item.peak is not None and item.peak > limiter.ceiling_dbtp - margin


def _ceiling(item: _Work, limiter: LimiterStep | None) -> float | None:
    """The highest peak that the finished file may have.

    The limit a person chose holds for every song, also for one that is below it already: a new
    rate, the dither or a lossy format could lift it above."""

    if limiter is not None:
        return float(limiter.ceiling_dbtp)
    if item.headroom or any(step.step is StepKind.LOUDNESS for step in item.steps):
        return HIGHEST_PEAK_DBTP
    return None if item.keeps_its_peaks else CLIPPING_DBTP


def _leave_headroom(work: Sequence[_Work], *, album: bool) -> None:
    """Make a new file quiet enough that it doesn't clip, where no other step sees to that."""

    needs: list[tuple[_Work, float]] = []
    for item in work:
        kinds = {step.step for step in item.steps}
        if not item.needed or kinds & {StepKind.LOUDNESS, StepKind.LIMITER} or item.keeps_its_peaks:
            continue
        over = item.peak is not None and item.peak > CLIPPING_DBTP - _PEAK_MARGIN_DB
        room = HIGHEST_PEAK_DBTP - _PEAK_MARGIN_DB - (item.peak or 0)
        needs.append((item, _down(room) if over else 0.0))
    quietest = min((headroom for _item, headroom in needs), default=0.0)
    for item, own in needs:
        item.headroom = quietest if album else own
        item.lufs = lufs_of(item.song.measure, item.headroom)
        if item.peak is not None:
            item.peak += item.headroom


def _planned(item: _Work) -> PlannedSong:
    song = item.song
    out = tuple(item.left_out)
    limited = any(step.step is StepKind.LIMITER for step in item.steps)
    range_lu = None if song.measure is None or limited else song.measure.range_lu
    if not item.needed:
        return PlannedSong(None, out, item.peak_limited, item.lufs, item.peak, range_lu)
    plan = SongPlan(
        song.sound,
        song.sha256,
        song.keep if song.keep is not None else SampleRange(0, song.sound.samples),
        song.audio,
        tuple(item.steps),
        item.gain,
        item.headroom,
        out,
        item.ceiling,
    )
    return PlannedSong(plan, out, item.peak_limited, item.lufs, item.peak, range_lu)


@dataclass(frozen=True, slots=True)
class AlbumPlace:
    """Where a song stands on its album. ``joined``: it plays on into the next one."""

    key: str
    path: Path
    disc: int
    number: int
    joined: bool


def contexts(places: Sequence[AlbumPlace], plans: Mapping[str, SongPlan]) -> dict[str, Context]:
    """The songs before and after each song that plays on from or into another one.

    Two songs meet as one only when the same is done to both, so other pairs are left alone."""

    order = sorted(
        (place for place in places if place.key in plans),
        key=lambda place: (place.disc, place.number),
    )
    meets = [
        first.joined
        and (first.disc, first.number + 1) == (then.disc, then.number)
        and _same_work(plans[first.key], plans[then.key])
        for first, then in pairwise(order)
    ]
    found: dict[str, Context] = {}
    chain: Neighbour | None = None
    for index, place in enumerate(order):
        before = chain if index and meets[index - 1] else None
        after = None
        if index < len(meets) and meets[index]:
            later = order[index + 1]
            after = Neighbour(later.path, plans[later.key].keep)
        if before is not None or after is not None:
            found[place.key] = Context(before, after)
        chain = Neighbour(place.path, plans[place.key].keep, before)
    return found


def _same_work(first: SongPlan, then: SongPlan) -> bool:
    def what(plan: SongPlan) -> tuple[object, ...]:
        steps = tuple(step for step in plan.steps if not isinstance(step, CutStep))
        sound = (plan.source.audio.sample_rate_hz, plan.source.audio.channels)
        return steps, plan.gain_db, plan.headroom_db, plan.audio, sound

    return what(first) == what(then)


def before_loudness(song: SongToPlan) -> SongPlan:
    """The plan that ``SoundEngine.measure`` works through before the gain is known.

    With the format of the new file, because its sample rate decides which peaks it can have."""

    whole = SampleRange(0, song.sound.samples)
    return SongPlan(song.sound, song.sha256, song.keep or whole, song.audio, song.early)


def with_measure(song: SongToPlan, measure: SoundMeasure) -> SongToPlan:
    return replace(song, measure=measure)
