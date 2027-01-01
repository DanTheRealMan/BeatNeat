"""The ffmpeg filters that work on a song's sound, in one graph of 64-bit samples.

:func:`filter_graph` turns the plan of one song (:mod:`beatneat.domain.sound_plan`) into the text
of one ``-filter_complex``: read, the chosen steps in their order, the sample rate, and at the end
the whole numbers of the new file. Nothing is encoded in between. :func:`resampled` and
:func:`quantized` also serve the format conversion (:mod:`beatneat.audio.format_conversion_codec`).

A filter that remembers the sound before it, or looks ahead, gets some of the sound around the
wanted part, from the same song and from its neighbours on an album without gaps. The graph cuts
that off again, so that the parts meet as if they had been worked on in one piece.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from beatneat.audio.speaker_layouts import mixed_down, named, some_layout
from beatneat.domain.format_conversion import ConversionTarget, ordinary_layout
from beatneat.domain.sound_chain import (
    LimiterStep,
    RangeStep,
    RumbleStep,
    StepKind,
    ToneBand,
    ToneStep,
)
from beatneat.domain.sound_plan import (
    ALONE,
    Context,
    Neighbour,
    Resampler,
    SampleRange,
    SongPlan,
    SoundEngineError,
    resampled_length,
)

# soxr's own "very high quality" is 28 bits. ffmpeg's resampler comes close with a longer filter
# than its usual 32 taps; a cut-off of 0.97 keeps everything up to 20 kHz at 44.1 kHz.
_RESAMPLERS: Final[dict[Resampler, str]] = {
    "soxr": "resampler=soxr:precision=28",
    "ffmpeg": "filter_size=256:phase_shift=10:cutoff=0.97:exact_rational=1",
}
# The limiter only passes through another rate, and that twice. So soxr keeps more for it: 21.8 kHz
# of the 22.05 that a CD can hold. ffmpeg's own keeps 21 as it is; more would be very slow.
_WIDEST: Final = {**_RESAMPLERS, "soxr": "resampler=soxr:precision=28:cutoff=0.99"}
# ffmpeg's samples for whole numbers of these bits. It has none for 24: they are the upper three
# bytes of 32, and what writes them drops the lowest byte.
_SAMPLE_FORMATS: Final = {8: "u8", 16: "s16", 24: "s32", 32: "s32"}
_LAYOUTS: Final = {1: "mono", 2: "stereo"}
# Every sample gets its own number as its time. The clock of what comes in has other steps after
# some filters: a millionth of a second where songs were joined. In a division the numbers would
# be cut off now and then, and an encoder that believes them loses or adds a sample.
COUNTED: Final = "asettb=1/sr,asetpts=N"
# A Lehmer generator, exact in the 64-bit numbers of ffmpeg's expressions.
_FACTOR: Final = 48_271
_MODULUS: Final = 2**31 - 1
# Two filters of these widths together are flat right down to where they begin to work.
_BUTTERWORTH: Final = (0.541196100146197, 1.30656296487638)
# The highest bend of a tone curve, as a share of the sample rate, which holds tones up to half.
HIGHEST_BEND: Final = 0.48
# Quiet and loud: where the work begins, what stays as loud as it was, and the look ahead.
THRESHOLD_DB: Final = -48.0
KEPT_DB: Final = -24.0
_AHEAD_SECONDS: Final = 0.05
_LIMITER_ATTACK_MS: Final = 5
# Back at the sample rate of the file a peak can be this much higher, measured on noise.
LIMITER_MARGIN_DB: Final = 0.5
# What a filter remembers fades by half within a set time. After these seconds nothing of the
# start is left in 64 bits, so a song that begins in the middle of a side sounds as on the side.
_BEFORE_SECONDS: Final[dict[StepKind, float]] = {
    StepKind.RUMBLE: 4,
    StepKind.TONE: 4,
    StepKind.RANGE: 20,
    StepKind.LIMITER: 4,
}
# These look ahead, or need the sound after the last sample for it.
_LOOK_AHEAD: Final = frozenset({StepKind.RANGE, StepKind.LIMITER})
_AFTER_SECONDS: Final = 0.25
_CHANGE_SAMPLES: Final = frozenset({StepKind.RUMBLE, StepKind.RANGE, StepKind.LIMITER})


def resampled(rate: int, resampler: Resampler, *, widest: bool = False) -> str:
    """The filter that changes the sample rate, in 64 bits and without a delay."""

    return f"aresample={rate}:{(_WIDEST if widest else _RESAMPLERS)[resampler]}:osf=dblp"


def louder(gain_db: float) -> str:
    return f"volume={10 ** (gain_db / 20):.17g}:precision=double"


def usual_names(target: ConversionTarget, speakers: tuple[str, ...]) -> str:
    """What one or two channels from the back or the side need in a format that has only ordinary
    mono and stereo. Empty: nothing. FFmpeg would mix them or refuse them."""

    return ordinary_names(speakers) if ordinary_layout(target, speakers) else ""


def ordinary_names(speakers: tuple[str, ...]) -> str:
    """Call one or two channels from the back or the side ordinary mono or stereo. Their samples
    stay the same. Empty: nothing to do.

    FFmpeg mixes channels by their places, and it can't mix these. Neither can fpcalc."""

    layout = {1: "mono", 2: "stereo"}.get(len(speakers))
    return _called(layout, len(speakers)) if layout else ""


def any_places(channels: int) -> str:
    """Give the channels some name, before filters that treat them all alike.

    ffmpeg 4.4 forgets the layout after two changes of the sample rate and then refuses. Nothing
    is mixed or moved. Empty: it has no name for so many channels."""

    layout = some_layout(channels)
    return f"{_called(layout, channels)}," if layout else ""


def _called(layout: str, channels: int) -> str:
    """The same channels under another name."""

    same = "|".join(f"{channel}-{channel}" for channel in range(channels))
    return f"channelmap=map={same}:channel_layout={layout}"


def quantized(
    source: str,
    out: str,
    *,
    rate: int,
    bits: int,
    channels: int,
    source_sha256: bytes | None,
    first: int = 0,
    keep_whole: bool = False,
    speakers: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """The chains from ``[source]`` to ``[out]`` that round the samples to ``bits`` bits, once.

    With ``source_sha256`` they are dithered: every channel gets its own triangular noise of one
    step up and down. The noise comes from the hash and from the place in the song, so the same
    song gives the same file, and a part of it, from the sample ``first``, gives that same part.
    ``speakers``: the places of one or two channels that aren't ordinary mono or stereo.
    """

    form = _SAMPLE_FORMATS[next(depth for depth in _SAMPLE_FORMATS if bits <= depth)]
    if keep_whole or channels not in _LAYOUTS or bits not in _SAMPLE_FORMATS:
        # ffmpeg can't lay noise over more channels without mixing them, and it can't round to
        # the 20 bits of a few old recordings. This way is slower.
        exact = _rounded(bits, channels, source_sha256, first, keep_whole)
        return (f"[{source}]aformat=sample_fmts=dblp,{exact},aformat=sample_fmts={form}[{out}]",)
    layout, half = _LAYOUTS[channels], 0.5 / (1 << (bits - 1))
    # The noise is ordinary mono or stereo. Channels from the back get its name for the mixing,
    # because ffmpeg would mix them with it by their places, and their own name after it.
    called, back = "", ""
    if speakers:
        called = _called(layout, channels) + ","
        back = _called(named(speakers), channels) + ","
    chains = [f"[{source}]{called}aformat=sample_fmts=dblp:channel_layouts={layout}[{out}_exact]"]
    added = []
    for part in range(0 if source_sha256 is None else 2):
        voices = [f"[{out}_noise{part}_{channel}]" for channel in range(channels)]
        for channel, voice in enumerate(voices):
            seed = _seed(source_sha256 or b"", channel, part)
            chains.append(f"anoisesrc=r={rate}:seed={seed},{_from(first)}{voice}")
        if channels > 1:
            chains.append(f"{''.join(voices)}amerge=inputs={channels}[{out}_noise{part}]")
            voices = [f"[{out}_noise{part}]"]
        added += voices
    if bits == 24:
        # The lowest byte is dropped, not rounded: half a step more makes that a rounding.
        one = "|".join("1" * channels)
        chains.append(
            f"aevalsrc=exprs={one}:c={layout}:s={rate}:d=1,aloop=loop=-1:size={rate}[{out}_half]"
        )
        added.append(f"[{out}_half]")
    if not added:
        return (f"[{source}]aformat=sample_fmts={form}[{out}]",)
    weights = " ".join(["1", *[repr(half)] * len(added)])
    chains.append(
        f"[{out}_exact]{''.join(added)}amix=inputs={len(added) + 1}:duration=first:"
        f"normalize=0:weights='{weights}',{back}aformat=sample_fmts={form}[{out}]"
    )
    return tuple(chains)


def _seed(source_sha256: bytes, channel: int, part: int) -> int:
    name = source_sha256 + channel.to_bytes(2, "big") + bytes([part])
    return int.from_bytes(hashlib.sha256(name).digest()[:4], "big")


def _rounded(
    bits: int, channels: int, source_sha256: bytes | None, first: int, keep_whole: bool
) -> str:
    """The same as :func:`quantized` as an expression for each channel."""

    scale = 1 << (bits - 1)
    expressions = []
    for channel in range(channels):
        start = noise = ""
        if source_sha256 is not None:
            seed = _seed(source_sha256, channel, 0) % (_MODULUS - 1) + 1
            # Two numbers for each sample: this is where the generator is at ``first``.
            seed = seed * pow(_FACTOR, 2 * first, _MODULUS) % _MODULUS
            start = f"if(eq(n,0),st(0,{seed}),0);"
            noise = (
                f"+(st(1,mod(ld(0)*{_FACTOR},{_MODULUS}))"
                f"-st(0,mod(ld(1)*{_FACTOR},{_MODULUS})))/{_MODULUS}"
            )
            if keep_whole:
                # Advance both random draws even on an exact sample so excerpts stay repeatable.
                scaled = f"val({channel})*{scale}"
                start += f"st(2,{noise[1:]});"
                noise = f"+if(eq({scaled},trunc({scaled})),0,ld(2))"
        whole = f"floor(val({channel})*{scale}+0.5{noise})"
        expressions.append(f"{start}clip({whole},-{scale},{scale - 1})/{scale}")
    return f"aeval=exprs='{'|'.join(expressions)}':channel_layout=same"


def _from(first: int) -> str:
    return f"atrim=start_sample={first},{COUNTED}" if first else "anull"


def without_rumble(below_hz: float) -> str:
    """Take away what lies below ``below_hz``, 24 dB for each octave, and an offset with it."""

    return ",".join(f"highpass=f={below_hz:g}:t=q:w={width:g}" for width in _BUTTERWORTH)


def effective_bands(bands: Iterable[ToneBand], rate: int) -> list[ToneBand]:
    """Group equal filters after applying the sample rate's frequency limit."""
    top = HIGHEST_BEND * rate
    groups: dict[tuple[str, float, float], list[ToneBand]] = {}
    for band in bands:
        if band.hz <= top or band.shape == "low_shelf":
            groups.setdefault((band.shape, min(band.hz, top), band.width), []).append(band)
    result = []
    for (_, hz, _), group in groups.items():
        gain = math.fsum(band.gain_db for band in group)
        if not math.isclose(gain, 0, abs_tol=1e-12):
            result.append(group[0].model_copy(update={"hz": hz, "gain_db": gain}))
    return result


def shaped(bands: Iterable[ToneBand], rate: int) -> list[str]:
    """The tone curve. What lies above the highest tone of this sample rate bends nothing."""

    work = []
    for band in effective_bands(bands, rate):
        # Not "bass" and "treble": ffmpeg gives them another width.
        name = {"low_shelf": "lowshelf", "peak": "equalizer", "high_shelf": "highshelf"}[band.shape]
        work.append(f"{name}=f={band.hz:g}:t=q:w={band.width:g}:g={band.gain_db:g}")
    return work


def brought_closer(ratio: int, rate: int, channels: int, speakers: tuple[str, ...] = ()) -> str:
    """Bring quiet and loud closer together: of every ``ratio`` dB between them, one is left.

    One gain for all channels follows the level, quickly down and slowly up. It looks ahead a
    little, so that a loud beginning is not louder than what follows. For that the song waits for
    its level and not the level for the song: a song that begins at once is known from its first
    sample on. What is quieter than the threshold keeps its distance, so silence doesn't turn
    into noise.

    ffmpeg 4.4 finds no format for this filter without :func:`placed`."""

    split = ",".join([*placed(channels, speakers), "asplit=2[sound][level]"])
    ahead = round(_AHEAD_SECONDS * rate)
    lift = 10 ** ((KEPT_DB - THRESHOLD_DB) * (1 - 1 / ratio) / 20)
    return (
        f"{split};[level]apad=pad_len={ahead}[early];[sound]adelay=delays={ahead}S:all=1[late];[late][early]sidechaincompress="
        f"threshold={10 ** (THRESHOLD_DB / 20):.17g}:ratio={ratio}:makeup={lift:.17g}:"
        "attack=100:release=2000:detection=rms:link=maximum,"
        f"atrim=start_sample={ahead},{COUNTED}"
    )


def placed(channels: int, speakers: tuple[str, ...]) -> list[str]:
    """Say where the channels belong. ffmpeg 4.4 finds no format for some filters without it.

    A wrong place would mix the channels, so nothing is said where ``speakers`` doesn't tell it for
    more than two of them."""

    layout = named(speakers) if speakers else _LAYOUTS.get(channels, "")
    return [f"aformat=channel_layouts={layout}"] if layout else []


def held_below(ceiling_dbtp: float, rate: int, out_rate: int, resampler: Resampler) -> list[str]:
    """Turn the loudest moments down so far that no true peak is above the ceiling.

    The highest point of a wave lies between two samples. So the limiter works on samples close
    enough to show it. What a lower sample rate can't hold goes before: taken away afterwards,
    it would raise the peaks again.

    The way there and back takes the very highest tones from the whole song, also where nothing is
    too loud. In a CD song they lie above 21.8 kHz, or above 21 without soxr."""

    fine = out_rate * 4
    # The limiter gives back the sound this many samples late, and keeps the last ones.
    late = fine * _LIMITER_ATTACK_MS // 1_000 - 1
    limit = 10 ** ((ceiling_dbtp - LIMITER_MARGIN_DB) / 20)
    return [
        *([resampled(out_rate, resampler)] if out_rate < rate else []),
        *([resampled(fine, resampler, widest=True)] if fine != min(rate, out_rate) else []),
        f"apad=pad_len={late}",
        f"alimiter=limit={limit:.17g}:attack={_LIMITER_ATTACK_MS}:release=50:level=0",
        f"atrim=start_sample={late}",
        COUNTED,
        *([resampled(out_rate, resampler, widest=True)] if fine != out_rate else []),
    ]


@dataclass(frozen=True, slots=True)
class Piece:
    """The samples ``start`` up to ``end`` of one file."""

    path: Path
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class SoundGraph:
    """The chains from the files of ``pieces``, in this order, to ``[out]``.

    ``samples`` have to come out of it, no more and no fewer."""

    pieces: tuple[Piece, ...]
    chains: tuple[str, ...]
    samples: int
    sample_rate_hz: int
    dithered: bool = False

    @property
    def text(self) -> str:
        return ";".join(self.chains)


def whole_file(path: Path, samples: int, rate: int, *, codec: str = "") -> SoundGraph:
    """A file as its decoder gives it."""

    # The decoder may play padding beyond the final sample on the container's clock.
    padded = codec in {"aac", "vorbis"}
    read = f"atrim=end_sample={samples}" if padded and samples else "anull"
    return SoundGraph((Piece(path, 0, samples),), (f"[0:a:0]{read}[out]",), samples, rate)


def part_of(source: Path, plan: SongPlan, excerpt: SampleRange) -> SoundGraph:
    """A part of the song as it is, with nothing done to it."""

    rate = plan.source.audio.sample_rate_hz
    part = _part(source, plan, _wanted(plan, excerpt), ALONE, rate, _Around(0.0, 0.0))
    chains = (*_read(part.pieces), "[read]anull[out]")
    return SoundGraph(part.pieces, chains, part.samples, rate)


def song_itself(
    source: Path, plan: SongPlan, excerpt: SampleRange | None, rate: int, *, quieter_db: float = 0
) -> SoundGraph:
    """The kept part of a song without any step, at the sample rate ``rate``.

    What was made of the song is held against it, so nothing here may be shared with
    :func:`filter_graph` that could fail in both: FFmpeg's own resampler does the work. Its quick
    settings would leave some of the tones that the new sample rate can't hold.

    ``quieter_db``: a sound above the limit loses the tops of its waves in the samples that come
    out. So much quieter, it keeps them. Not with the filter that makes the new file quieter."""

    own = plan.source.audio.sample_rate_hz
    if excerpt is None and not plan.does(StepKind.CUT):
        graph = whole_file(source, plan.source.samples, own, codec=plan.source.codec)
    else:
        graph = part_of(source, plan, excerpt or plan.keep)
    work = [resampled(rate, "ffmpeg")] if rate != own else []
    if quieter_db:
        work.append(
            f"aformat=sample_fmts=dblp,aeval=val(ch)*{10 ** (-quieter_db / 20):.17g}:c=same"
        )
    if not work:
        return graph
    *chains, last = graph.chains
    last = ",".join((last.removesuffix("[out]"), *work)) + "[out]"
    return SoundGraph(
        graph.pieces, (*chains, last), resampled_length(graph.samples, own, rate), rate
    )


def source_graph(
    source: Path,
    plan: SongPlan,
    *,
    context: Context = ALONE,
    excerpt: SampleRange | None = None,
) -> SoundGraph:
    """The kept part of a song after the steps before Loudness: what is measured for the gain,
    and what the new file is compared with."""

    rate = plan.source.audio.sample_rate_hz
    work = _early_steps(plan)
    around = _around(plan, late=False)
    part = _part(source, plan, _wanted(plan, excerpt), context, rate, around)
    if not (work or part.cuts):
        return whole_file(source, part.samples, rate, codec=plan.source.codec)
    chains = (*_read(part.pieces), f"[read]{_wanted_only(work, part, around, rate)}[out]")
    return SoundGraph(part.pieces, chains, part.samples, rate)


def measured_graph(
    source: Path, plan: SongPlan, *, resampler: Resampler, context: Context = ALONE
) -> SoundGraph:
    """What is measured for the gain: :func:`source_graph` at the sample rate of the new file,
    where that is lower. The highest tones go then, and without them a peak can be higher."""

    rate, out_rate = plan.source.audio.sample_rate_hz, plan.measure_rate_hz
    if out_rate == rate:
        return source_graph(source, plan, context=context)
    work = [*_early_steps(plan), resampled(out_rate, resampler)]
    around = _around(plan, late=True)
    part = _part(source, plan, plan.keep, context, out_rate, around)
    chains = (*_read(part.pieces), f"[read]{_wanted_only(work, part, around, rate)}[out]")
    return SoundGraph(part.pieces, chains, part.samples, out_rate)


def filter_graph(
    source: Path,
    plan: SongPlan,
    *,
    resampler: Resampler,
    context: Context = ALONE,
    excerpt: SampleRange | None = None,
) -> SoundGraph:
    """Everything that is done to one song, or to ``excerpt`` of it, up to the encoder."""

    rate, out_rate = plan.source.audio.sample_rate_hz, plan.audio.sample_rate_hz
    work = _early_steps(plan)
    if plan.gain_db:
        work.append(louder(plan.gain_db))
    limiter = plan.find(LimiterStep)
    if limiter is not None:
        work += placed(plan.audio.channels, places(plan))
        work += held_below(limiter.ceiling_dbtp, rate, out_rate, resampler)
    if plan.headroom_db:
        work.append(louder(plan.headroom_db))
    if out_rate != rate and limiter is None:
        work.append(resampled(out_rate, resampler))
    around = _around(plan, late=True)
    part = _part(source, plan, _wanted(plan, excerpt), context, out_rate, around)
    if not needs_dither(plan):
        if not (work or part.cuts):
            # The song's own samples go into the encoder as they are.
            return whole_file(source, part.samples, rate, codec=plan.source.codec)
        chains = (*_read(part.pieces), f"[read]{_wanted_only(work, part, around, rate)}[out]")
        return SoundGraph(part.pieces, chains, part.samples, out_rate)
    bits = plan.audio.encoded_sample_bits or plan.audio.pcm_sample_bits or 16
    chains = (
        *_read(part.pieces),
        f"[read]{_wanted_only(work, part, around, rate)}[worked]",
        *quantized(
            "worked",
            "out",
            rate=out_rate,
            bits=bits,
            channels=plan.audio.channels,
            source_sha256=bytes.fromhex(plan.source_sha256),
            first=part.first,
            keep_whole=True,
            speakers=places(plan),
        ),
    )
    return SoundGraph(part.pieces, chains, part.samples, out_rate, dithered=True)


def _early_steps(plan: SongPlan) -> list[str]:
    """The filters of the steps before Loudness, in their order."""

    channels = plan.source.audio.channels
    down = plan.audio.channels
    if down != channels and not (plan.does(StepKind.CHANNELS) and down < channels):
        raise SoundEngineError("Only the step for mono or stereo changes the channels.")
    speakers = plan.source.audio.speakers
    work = [mixed_down(speakers, channels, down)] if down != channels else []
    rumble = plan.find(RumbleStep)
    if rumble is not None:
        work.append(without_rumble(rumble.below_hz))
    tone = plan.find(ToneStep)
    if tone is not None:
        work += shaped(tone.bands, plan.source.audio.sample_rate_hz)
    nearer = plan.find(RangeStep)
    if nearer is not None:
        work.append(
            brought_closer(nearer.ratio, plan.source.audio.sample_rate_hz, down, places(plan))
        )
    return work


def places(plan: SongPlan) -> tuple[str, ...]:
    """Where the channels of the new file belong, unless they were mixed to mono or stereo."""

    own = plan.source.audio
    return own.speakers if plan.audio.channels == own.channels else ()


def _around(plan: SongPlan, *, late: bool) -> _Around:
    """How much of the sound before and after the wanted part the filters need."""

    kinds = {step.step for step in plan.steps}
    if not late:
        kinds -= {StepKind.LIMITER}
    before = max((_BEFORE_SECONDS.get(kind, 0.0) for kind in kinds), default=0.0)
    after = _AFTER_SECONDS if kinds & _LOOK_AHEAD else 0.0
    if late and plan.audio.sample_rate_hz != plan.source.audio.sample_rate_hz:
        before, after = max(before, _AFTER_SECONDS), _AFTER_SECONDS
    return _Around(before, after)


def _wanted_only(work: list[str], part: _Part, around: _Around, rate: int) -> str:
    if around.after:
        # Silence after the last sample, where there is no next song.
        work = [f"apad=pad_len={math.ceil(around.after * rate)}", *work]
    if around.after or around.before:
        work = [*work, f"atrim=start_sample={part.skip}:end_sample={part.skip + part.samples}"]
    return ",".join([*work, COUNTED])


def songs_around(plan: SongPlan, context: Context) -> tuple[Neighbour, ...]:
    """The songs that are read beside this one: so many before it as its filters hear."""

    rate = plan.source.audio.sample_rate_hz
    heard = max(math.ceil(_around(plan, late=True).before * rate), 1)
    after = () if context.after is None else (context.after,)
    return (*_back_from(context.before, heard), *after)


def _back_from(song: Neighbour | None, samples: int) -> tuple[Neighbour, ...]:
    """This song and the ones before it, the nearest first, until they have ``samples``."""

    found = []
    while song is not None and samples > 0:
        found.append(song)
        samples -= song.keep.length
        song = song.before
    return tuple(found)


def is_changed(plan: SongPlan) -> bool:
    """Whether other samples than the song's own go into the encoder. A cut changes none."""

    return bool(
        _CHANGE_SAMPLES & {step.step for step in plan.steps}
        or (
            (tone := plan.find(ToneStep))
            and effective_bands(tone.bands, plan.source.audio.sample_rate_hz)
        )
        or plan.gain_db
        or plan.headroom_db
        or plan.audio.sample_rate_hz != plan.source.audio.sample_rate_hz
        or plan.audio.channels != plan.source.audio.channels
        or plan.audio.dither
    )


def keeps_every_sample(plan: SongPlan) -> bool:
    """Whether the new file has to hold the song's own samples, all of them."""

    return plan.audio.target.lossless and plan.source.audio.lossless and not is_changed(plan)


def needs_dither(plan: SongPlan) -> bool:
    """Whether the samples lie between the whole numbers of the new file. A lossy song always
    does, a lossless one after anything was changed."""

    audio = plan.audio
    lossy_song = not plan.source.audio.lossless
    return audio.dither or (audio.target.lossless and (lossy_song or is_changed(plan)))


@dataclass(frozen=True, slots=True)
class _Around:
    """Seconds of sound that the filters get before and after the wanted part."""

    before: float
    after: float


@dataclass(frozen=True, slots=True)
class _Part:
    pieces: tuple[Piece, ...]
    # Of what comes out: so many samples belong to the sound before, and so many are wanted.
    skip: int
    samples: int
    # Where the wanted part begins in the whole new file.
    first: int
    cuts: bool


def _wanted(plan: SongPlan, excerpt: SampleRange | None) -> SampleRange:
    wanted = excerpt or plan.keep
    if wanted.start < plan.keep.start or wanted.end > plan.keep.end:
        raise SoundEngineError("The part to listen to lies outside of the song.")
    return wanted


def _part(
    source: Path,
    plan: SongPlan,
    wanted: SampleRange,
    context: Context,
    out_rate: int,
    around: _Around,
) -> _Part:
    """Which samples have to be read for ``wanted``, and where it lies in what comes out."""

    rate, keep = plan.source.audio.sample_rate_hz, plan.keep
    heard, after = math.ceil(around.before * rate), context.after
    before = _back_from(context.before, heard)
    offset = wanted.start - keep.start
    # A new sample rate has its first sample on the first sample of the song. What is read begins
    # on a sample that both rates have, or the parts of a song would not meet.
    grid = rate // math.gcd(rate, out_rate)
    begin = (offset - heard) // grid * grid
    begin = max(begin, -(sum(song.keep.length for song in before) // grid * grid))
    end = offset + wanted.length + math.ceil(around.after * rate)
    end = min(end, keep.length + (0 if after is None else after.keep.length))
    pieces = [Piece(source, keep.start + max(begin, 0), keep.start + min(end, keep.length))]
    missing = max(-begin, 0)
    for song in before:
        taken = min(missing, song.keep.length)
        if taken:
            pieces.insert(0, Piece(song.path, song.keep.end - taken, song.keep.end))
        missing -= taken
    if after is not None and end > keep.length:
        until = after.keep.start + end - keep.length
        pieces.append(Piece(after.path, after.keep.start, until))
    first = resampled_length(offset, rate, out_rate)
    return _Part(
        tuple(pieces),
        first - begin // grid * (out_rate // math.gcd(rate, out_rate)),
        resampled_length(wanted.length, rate, out_rate),
        first,
        len(pieces) > 1 or (pieces[0].start, pieces[0].end) != (0, plan.source.samples),
    )


def _read(pieces: tuple[Piece, ...]) -> tuple[str, ...]:
    """Read the pieces, one after the other, as 64-bit samples into ``[read]``."""

    names = [f"[piece{place}]" if len(pieces) > 1 else "[read]" for place in range(len(pieces))]
    chains = [
        f"[{place}:a:0]atrim=start_sample={piece.start}:end_sample={piece.end},"
        f"{COUNTED},aformat=sample_fmts=dblp{name}"
        for place, (piece, name) in enumerate(zip(pieces, names, strict=True))
    ]
    if len(pieces) > 1:
        chains.append(f"{''.join(names)}concat=n={len(pieces)}:v=0:a=1[read]")
    return tuple(chains)
