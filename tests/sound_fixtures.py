"""Test tones and a made-up sound engine for the tests of the Sound workshop (0.9.11).

:func:`write_tone` writes a short WAV file. :class:`FakeSoundEngine` works on such files without
ffmpeg and without NumPy, in a few milliseconds: it really cuts, filters, levels and saves, and
its filters remember the sound before, so a missing neighbour can be heard in the numbers. The
filters are not the real ones, and every stage it writes is a WAV file, whatever its name says.

A song's name says what the engine takes it for: ``.wav`` and ``.flac`` are lossless, ``.mp3``,
``.m4a``, ``.ogg`` and ``.opus`` are lossy.
"""

from __future__ import annotations

import hashlib
import math
import struct
import wave
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

from beatneat.audio.sound_comparison import louder_by
from beatneat.domain.audio_leveling import LevelingOptions
from beatneat.domain.format_conversion import (
    ConversionOptions,
    ConversionSourceAudio,
    ConversionTarget,
    plan_conversion_audio,
)
from beatneat.domain.sound_chain import (
    ChannelsStep,
    CutStep,
    LimiterStep,
    LoudnessStep,
    RangeStep,
    RumbleStep,
    SaveStep,
    SoundStep,
    ToneStep,
    in_order,
)
from beatneat.domain.sound_plan import (
    ALONE,
    Context,
    Neighbour,
    Rendered,
    SampleRange,
    SongPlan,
    SoundAbilities,
    SoundCancelled,
    SoundEngineError,
    SoundMeasure,
    SoundProof,
    SourceSound,
    resampled_length,
)
from beatneat.domain.sound_sample import (
    GAP_SECONDS,
    LEVELS_A_SECOND,
    SILENT_DB,
    Heard,
    SoundSample,
)

# One list of samples from -1 to 1 for each channel.
type Sound = list[list[float]]

RATE: Final = 8_000
_PCM_FORMAT: Final = bytes.fromhex("0100000000001000800000aa00389b71")
CODECS: Final = {
    ".wav": ("pcm_s16le", True, None),
    ".wave": ("pcm_s16le", True, None),
    ".flac": ("flac", True, None),
    ".mp3": ("mp3", False, 128),
    ".m4a": ("aac", False, 256),
    ".ogg": ("vorbis", False, 160),
    ".opus": ("opus", False, 128),
}


def tone(
    seconds: float = 1.0,
    *,
    hz: float = 440,
    level_db: float = -12,
    channels: int = 1,
    rate: int = RATE,
    quiet_start: float = 0,
    quiet_end: float = 0,
    first: int = 0,
) -> Sound:
    """A sine wave with silence around it. ``first``: where in the wave it begins, so that two
    tones can be one wave (``first`` of the second is the length of the first)."""

    top = 10 ** (level_db / 20)
    heard = [
        top * math.sin(2 * math.pi * hz * (first + place) / rate)
        for place in range(round(seconds * rate))
    ]
    samples = [0.0] * round(quiet_start * rate) + heard + [0.0] * round(quiet_end * rate)
    return [list(samples) for _ in range(channels)]


def write_sound(
    path: Path, sound: Sound, *, rate: int = RATE, bits: int = 16, speakers: int = 0
) -> Path:
    """``speakers``: the bits that name the loudspeakers of the channels, as a WAV file has them.
    Without them it doesn't say where its channels belong."""

    path.parent.mkdir(parents=True, exist_ok=True)
    if speakers:
        frame, data = len(sound) * bits // 8, _packed(_whole(sound, bits), bits)
        shape = struct.pack("<HHIIHH", 0xFFFE, len(sound), rate, rate * frame, frame, bits)
        shape += struct.pack("<HHI", 22, bits, speakers) + _PCM_FORMAT
        parts = b"WAVEfmt " + struct.pack("<I", len(shape)) + shape
        parts += b"data" + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)
        with path.open("xb") as file:
            file.write(b"RIFF" + struct.pack("<I", len(parts)) + parts)
        return path
    with path.open("xb") as file, wave.open(file, "wb") as out:
        out.setnchannels(len(sound))
        out.setsampwidth(bits // 8)
        out.setframerate(rate)
        out.writeframes(_packed(_whole(sound, bits), bits))
    return path


def write_tone(path: Path, seconds: float = 1.0, *, bits: int = 16, **shape: float) -> Path:
    rate = int(shape.get("rate", RATE))
    return write_sound(path, tone(seconds, **shape), rate=rate, bits=bits)  # type: ignore[arg-type]


def read_sound(path: Path) -> tuple[Sound, int, int]:
    """The samples of a WAV file of any name, its rate and its bits."""

    with path.open("rb") as file, wave.open(file, "rb") as source:
        size, channels, rate = source.getsampwidth(), source.getnchannels(), source.getframerate()
        data = source.readframes(source.getnframes())
    full = 1 << (size * 8 - 1)
    values = [
        int.from_bytes(data[place : place + size], "little", signed=True) / full
        for place in range(0, len(data), size)
    ]
    return [values[channel::channels] for channel in range(channels)], rate, size * 8


def song_plan(
    engine: FakeSoundEngine,
    source: Path,
    *steps: SoundStep,
    keep: SampleRange | None = None,
    gain_db: float = 0,
    headroom_db: float = 0,
) -> SongPlan:
    """The plan of one song, in FLAC unless the steps save as something else."""

    facts = engine.look(source)
    save = next((step for step in steps if isinstance(step, SaveStep)), None)
    options = ConversionOptions(ConversionTarget.FLAC) if save is None else save.options()
    down = next((step.channels for step in steps if isinstance(step, ChannelsStep)), 8)
    audio = plan_conversion_audio(facts.audio, options)
    return SongPlan(
        facts,
        hashlib.sha256(source.read_bytes()).hexdigest(),
        keep or SampleRange(0, facts.samples),
        replace(audio, channels=min(audio.channels, down)),
        in_order(steps),
        gain_db,
        headroom_db,
    )


def loudness(target_lufs: int = -18) -> LoudnessStep:
    return LoudnessStep.of(LevelingOptions(target_lufs=target_lufs))  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class OldAbilities(SoundAbilities):
    """What ffmpeg 4.4 can do."""

    range_in_surround: bool = False


@dataclass
class FakeSoundEngine:
    """A :class:`beatneat.domain.sound_plan.SoundEngine` for tests.

    ``calls`` lists what was asked for which file. ``fail`` makes a call ("look", "measure",
    "render", "prove", "recheck") refuse every file whose name it gives. ``overshoot_db`` is how
    much louder the peaks of a lossy file come out than they went in. ``before`` is called at
    the start of every call, to stop the work or change a file in the middle of it."""

    can: SoundAbilities = field(default_factory=SoundAbilities)
    fail: dict[str, tuple[str, ...]] = field(default_factory=dict)
    overshoot_db: float = 0
    before: Callable[[str, Path], None] = lambda _call, _path: None
    calls: list[tuple[str, str]] = field(default_factory=list)
    # The codec, "lossless" and bitrate that a file of each suffix is said to have.
    codecs: dict[str, tuple[str, bool, int | None]] = field(default_factory=dict)
    # The loudspeakers that the channels of a file are said to belong to, by its name.
    speakers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # What was said to play around a song: the call, the song and its context.
    contexts: list[tuple[str, Path, Context]] = field(default_factory=list)

    def abilities(self) -> SoundAbilities:
        return self.can

    def look(self, source: Path) -> SourceSound:
        self._begin("look", source)
        sound, rate, bits = _read(source)
        suffix = source.suffix.casefold()
        codec, lossless, bitrate = self.codecs.get(suffix) or CODECS[suffix]
        places = self.speakers.get(source.name, ())
        depth = bits if lossless else None
        audio = ConversionSourceAudio(rate, len(sound), depth, lossless, places)
        return SourceSound(codec, audio, len(sound[0]), bitrate)

    def measure(
        self,
        source: Path,
        plan: SongPlan | None = None,
        *,
        context: Context = ALONE,
        finished: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> SoundMeasure:
        self._begin("measure", source, is_cancelled)
        self.contexts.append(("measure", source, context))
        sound, rate, _bits = _read(source)
        if plan is not None:
            early = tuple(
                step for step in plan.steps if not isinstance(step, (LoudnessStep, LimiterStep))
            )
            if not finished:
                plan = replace(plan, steps=early, gain_db=0, headroom_db=0)
            sound = _worked(sound, plan, plan.keep, context)
            sound = [_resampled(one, rate, plan.measure_rate_hz, plan, None) for one in sound]
            rate = plan.measure_rate_hz
        return _measured(sound, rate)

    def render(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        *,
        context: Context = ALONE,
        excerpt: SampleRange | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> Rendered:
        self._begin("render", source, is_cancelled)
        self.contexts.append(("render", source, context))
        sound, rate, _bits = _read(source)
        done = _worked(sound, plan, excerpt or plan.keep, context)
        out_rate = plan.audio.sample_rate_hz
        done = [_resampled(channel, rate, out_rate, plan, excerpt) for channel in done]
        bits = plan.audio.encoded_sample_bits or 16
        write_sound(stage, done, rate=out_rate, bits=bits)
        return Rendered(
            len(done[0]),
            out_rate,
            _digest(_whole(done, bits), bits),
            None if out_rate == rate else self.can.resampler,
            plan.audio.dither,
        )

    def prove(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        rendered: Rendered,
        *,
        excerpt: SampleRange | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> SoundProof:
        self._begin("prove", source, is_cancelled)
        sound, rate, bits = _read(stage)
        digest = _digest(_whole(sound, bits), bits)
        if (len(sound[0]), rate, digest) != (
            rendered.samples,
            rendered.sample_rate_hz,
            rendered.pcm_sha256,
        ):
            raise SoundEngineError("The new file doesn't hold what was written.")
        measure = _measured(sound, rate)
        if not plan.audio.target.lossless:
            loud = measure.true_peak * 10 ** (self.overshoot_db / 20)
            return SoundProof(
                "duration_and_fingerprint",
                len(sound[0]),
                digest,
                replace(measure, true_peak=loud),
                0.0,
            )
        own, _rate, own_bits = _read(source)
        same = own_bits <= bits and _digest(_whole(own, bits), bits) == digest
        return SoundProof(
            "identical_pcm" if same else "identical_transformed_pcm",
            len(sound[0]),
            digest,
            measure,
        )

    def recheck(
        self,
        stage: Path,
        proof: SoundProof,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self._begin("recheck", stage, is_cancelled)
        sound, _rate, bits = _read(stage)
        if _digest(_whole(sound, bits), bits) != proof.output_pcm_sha256:
            raise SoundEngineError("The tags changed the sound.")

    def _begin(self, call: str, path: Path, is_cancelled: Callable[[], bool] | None = None) -> None:
        self.calls.append((call, path.name))
        self.before(call, path)
        if is_cancelled is not None and is_cancelled():
            raise SoundCancelled("The work was stopped.")
        if path.name in self.fail.get(call, ()):
            raise SoundEngineError(f"{path.name} can't be done.")


class FakeListeningEngine(FakeSoundEngine):
    """The fake as a :class:`beatneat.domain.sound_sample.ListeningEngine`: a real small file with
    before, after and the difference, for songs of one sample rate. Its call is "compare"."""

    def compare(
        self,
        source: Path,
        stage: Path,
        plan: SongPlan,
        target: Path,
        *,
        part: SampleRange,
        made: SampleRange,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> SoundSample:
        self._begin("compare", source, is_cancelled)
        own, rate, _bits = _read(source)
        skip = part.start - made.start
        before = [channel[part.start : part.end] for channel in own]
        after = [channel[skip : skip + part.length] for channel in _read(stage)[0]]
        measured = _measured(before, rate), _measured(after, rate)
        sample = SoundSample(
            target, part, rate, part.length / rate, *measured, louder_by(*measured), SILENT_DB
        )
        fair = {
            heard: [
                [value * 10 ** (sample.gain_db(heard, equally_loud=True) / 20) for value in channel]
                for channel in sound
            ]
            for heard, sound in ((Heard.BEFORE, before), (Heard.AFTER, after))
        }
        apart = [
            [new - old for old, new in zip(*both, strict=True)]
            for both in zip(fair[Heard.BEFORE], fair[Heard.AFTER], strict=True)
        ]
        parts = [before, after, *([fair[sample.turned_down]] if sample.turned_down else []), apart]
        gap = [0.0] * round(GAP_SECONDS * rate)
        laid = [
            [value for one in parts for value in (*one[side], *gap)] for side in range(len(own))
        ]
        write_sound(target, laid, rate=rate, bits=24)
        return replace(
            sample,
            difference_peak_db=max(_levels(apart, rate)),
            before_levels=_levels(before, rate),
            after_levels=_levels(after, rate),
            difference_levels=_levels(apart, rate),
        )


def _levels(sound: Sound, rate: int) -> tuple[float, ...]:
    step = rate // LEVELS_A_SECOND
    peaks = [
        max(abs(value) for channel in sound for value in channel[start : start + step])
        for start in range(0, len(sound[0]), step)
    ]
    return tuple(20 * math.log10(peak) if peak else SILENT_DB for peak in peaks)


def _read(path: Path) -> tuple[Sound, int, int]:
    try:
        return read_sound(path)
    except (EOFError, wave.Error) as error:
        raise SoundEngineError("The song can't be read.") from error


def _whole(sound: Sound, bits: int) -> list[list[int]]:
    full = 1 << (bits - 1)
    return [
        [max(-full, min(full - 1, math.floor(value * full + 0.5))) for value in channel]
        for channel in sound
    ]


def _packed(whole: Sequence[Sequence[int]], bits: int) -> bytes:
    size = bits // 8
    return b"".join(
        value.to_bytes(size, "little", signed=True)
        for frame in zip(*whole, strict=True)
        for value in frame
    )


def _digest(whole: Sequence[Sequence[int]], bits: int) -> str:
    raised = [[value << (32 - bits) for value in channel] for channel in whole]
    return hashlib.sha256(_packed(raised, 32)).hexdigest()


def _measured(sound: Sound, rate: int) -> SoundMeasure:
    """Readings of 0.4 seconds every 0.1 seconds, without the meter's weighting."""

    hop = rate // 10
    blocks: Counter[int] = Counter()
    for start in range(0, len(sound[0]) - 4 * hop + 1, hop):
        power = sum(
            sum(value * value for value in channel[start : start + 4 * hop]) / (4 * hop)
            for channel in sound
        )
        if power > 0 and (reading := -0.691 + 10 * math.log10(power)) >= -70:
            blocks[round(reading * 1000)] += 1
    peak = max((abs(value) for channel in sound for value in channel), default=0.0)
    readings = sorted(blocks)
    spread = (readings[-1] - readings[0]) / 1000 if readings else None
    return SoundMeasure(tuple(sorted(blocks.items())), peak, spread)


def _worked(sound: Sound, plan: SongPlan, wanted: SampleRange, context: Context) -> Sound:
    """The steps, done to at most a second of the sound before and after and cut off again."""

    rate = plan.source.audio.sample_rate_hz
    start = max(plan.keep.start, wanted.start - rate)
    end = min(plan.keep.end, wanted.end + rate)
    before = _next_to(context.before, rate, end=True) if wanted.start == plan.keep.start else []
    after = _next_to(context.after, rate, end=False) if wanted.end == plan.keep.end else []
    whole = [
        (before[place] if before else [])
        + channel[start : wanted.end]
        + channel[wanted.end : end]
        + (after[place] if after else [])
        for place, channel in enumerate(sound)
    ]
    for step in plan.steps:
        whole = _step(whole, step, plan, rate)
    quieter = 10 ** (plan.headroom_db / 20)
    first = (len(before[0]) if before else 0) + wanted.start - start
    return [
        [value * quieter for value in channel[first : first + wanted.length]] for channel in whole
    ]


def _next_to(song: Neighbour | None, count: int, *, end: bool) -> Sound:
    if song is None:
        return []
    sound, _rate, _bits = _read(song.path)
    kept = [channel[song.keep.start : song.keep.end] for channel in sound]
    if not end:
        return [channel[:count] for channel in kept]
    missing = count - song.keep.length
    earlier = _next_to(song.before, missing, end=True) if missing > 0 else []
    return [
        (earlier[place] if earlier else []) + channel[-count:] for place, channel in enumerate(kept)
    ]


def _step(sound: Sound, step: SoundStep, plan: SongPlan, rate: int) -> Sound:
    if isinstance(step, ChannelsStep) and step.channels < len(sound):
        mono = [sum(frame) / len(frame) for frame in zip(*sound, strict=True)]
        return [list(mono) for _ in range(step.channels)]
    if isinstance(step, RumbleStep):
        return [
            [
                value - low
                for value, low in zip(channel, _low(channel, step.below_hz, rate), strict=True)
            ]
            for channel in sound
        ]
    if isinstance(step, ToneStep):
        for band in step.bands:
            more = 10 ** (band.gain_db / 20) - 1
            sound = [
                [
                    value + more * low
                    for value, low in zip(channel, _low(channel, band.hz, rate), strict=True)
                ]
                for channel in sound
            ]
        return sound
    if isinstance(step, RangeStep):
        return [
            [
                value * min(4.0, max(size, 1e-3) ** (1 / step.ratio - 1))
                for value, size in zip(
                    channel, _low([abs(v) for v in channel], 20, rate), strict=True
                )
            ]
            for channel in sound
        ]
    if isinstance(step, LoudnessStep):
        louder = 10 ** (plan.gain_db / 20)
        return [[value * louder for value in channel] for channel in sound]
    if isinstance(step, LimiterStep):
        top = 10 ** (step.ceiling_dbtp / 20)
        return [[max(-top, min(top, value)) for value in channel] for channel in sound]
    if not isinstance(step, (ChannelsStep, CutStep, SaveStep)):
        raise SoundEngineError(f"The test engine doesn't know {step!r}.")
    return sound


def _low(channel: Sequence[float], hz: float, rate: int) -> list[float]:
    share = 1 - math.exp(-2 * math.pi * hz / rate)
    level, found = 0.0, []
    for value in channel:
        level += share * (value - level)
        found.append(level)
    return found


def _resampled(
    channel: list[float], rate: int, out_rate: int, plan: SongPlan, excerpt: SampleRange | None
) -> list[float]:
    if rate == out_rate:
        return channel
    count = resampled_length((excerpt or plan.keep).length, rate, out_rate)
    found = []
    for place in range(count):
        at = min(place * rate / out_rate, len(channel) - 1)
        left = int(at)
        right = min(left + 1, len(channel) - 1)
        found.append(channel[left] + (channel[right] - channel[left]) * (at - left))
    return found
