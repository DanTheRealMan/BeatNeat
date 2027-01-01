"""What the ffmpeg of this computer can do for the Sound workshop.

Every ffmpeg is built differently: one has no soxr, another no MP3 encoder. What counts is not
its version or its list of filters, but that the workshop's own graph runs in it and gives the
right samples. So each question is a very short run on a few made samples, asked once for each
program; a newer ffmpeg in the same place is asked again.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Lock
from typing import Final

from beatneat.audio.lossless_codec import StreamingRunner, run_streaming
from beatneat.audio.sound_filters import (
    brought_closer,
    held_below,
    resampled,
    shaped,
    without_rumble,
)
from beatneat.domain.format_conversion import ConversionTarget
from beatneat.domain.sound_chain import StepKind, ToneBand
from beatneat.domain.sound_plan import Resampler, SoundAbilities

# The steps of the clock in which an M4A file says how long its song is.
MOVIE_CLOCK: Final = "-movie_timescale"
# Even on a busy computer such a run takes less than a second.
_SECONDS: Final = 30.0
_MOST_OUTPUT: Final = 1024 * 1024
_ENCODERS: Final = {
    ConversionTarget.FLAC: "flac",
    ConversionTarget.ALAC: "alac",
    ConversionTarget.WAV: "pcm_s16le",
    ConversionTarget.AIFF: "pcm_s16be",
    ConversionTarget.MP3: "libmp3lame",
    ConversionTarget.AAC: "aac",
    ConversionTarget.OPUS: "libopus",
    ConversionTarget.OGG_VORBIS: "libvorbis",
}
_ENCODER_LINE: Final = re.compile(rb"^\s*A\S*\s+(\S+)", re.MULTILINE)
# One loud sample in the middle of a tenth of a second.
_RATE: Final = 48_000
_CLICK_AT: Final = 2_400
_BYTES: Final = 8
_CLICK: Final = "'eq(n,2400)*0.5|eq(n,2400)*0.5'"
_SURROUND: Final = f"aevalsrc=0|0|0|0|0|0:s={_RATE}:d=0.1:c=5.1"
type _Program = tuple[str, StreamingRunner, int, int]
_ANSWERS: Final[dict[tuple[str, _Program], object]] = {}
_LOCK: Final = Lock()


def best_resampler(ffmpeg: str, *, runner: StreamingRunner = run_streaming) -> Resampler:
    """soxr where this ffmpeg has it, or else ffmpeg's own resampler."""

    def ask() -> Resampler:
        graph = f"aevalsrc=0:s=44100:d=0.01,{resampled(48_000, 'soxr')}[out]"
        return "soxr" if _ran(ffmpeg, runner, graph) else "ffmpeg"

    return _once("resampler", ffmpeg, runner, ask)


def encodable(
    ffmpeg: str, *, runner: StreamingRunner = run_streaming
) -> frozenset[ConversionTarget]:
    """The formats this ffmpeg can write."""

    def ask() -> frozenset[ConversionTarget]:
        listed = _output(runner, [ffmpeg, "-nostdin", "-hide_banner", "-encoders"]) or b""
        names = {name.decode("ascii", "replace") for name in _ENCODER_LINE.findall(listed)}
        return frozenset(target for target, name in _ENCODERS.items() if name in names)

    return _once("encoders", ffmpeg, runner, ask)


def with_exact_clock(
    ffmpeg: str, command: Sequence[str], *, runner: StreamingRunner = run_streaming
) -> list[str]:
    """The command for an M4A file, without :data:`MOVIE_CLOCK` if this ffmpeg doesn't know it."""

    if MOVIE_CLOCK not in command:
        return list(command)

    def ask() -> bool:
        told = _output(runner, [ffmpeg, "-nostdin", "-hide_banner", "-h", "muxer=ipod"]) or b""
        return MOVIE_CLOCK.encode() in told

    if _once("movie clock", ffmpeg, runner, ask):
        return list(command)
    place = command.index(MOVIE_CLOCK)
    return [*command[:place], *command[place + 2 :]]


def steps(ffmpeg: str, *, runner: StreamingRunner = run_streaming) -> frozenset[StepKind]:
    """The steps whose filters run in this ffmpeg and give back every sample."""

    def ask() -> frozenset[StepKind]:
        found = {StepKind.CUT, StepKind.CHANNELS, StepKind.LOUDNESS, StepKind.SAVE}
        for kind, filters in _tried(best_resampler(ffmpeg, runner=runner)).items():
            graph = f"aevalsrc={_CLICK}:s={_RATE}:d=0.1:c=stereo,aformat=sample_fmts=dblp"
            sound = _ran(ffmpeg, runner, f"{graph},{filters},aformat=sample_fmts=dbl[out]")
            if sound is not None and _in_place(sound):
                found.add(kind)
        return frozenset(found)

    return _once("steps", ffmpeg, runner, ask)


def range_in_surround(ffmpeg: str, *, runner: StreamingRunner = run_streaming) -> bool:
    """Whether the filters that follow the level work in channels that nobody named.

    The sound comes in as a file's does. Made inside the graph, its channels would be known."""

    def ask() -> bool:
        graph = f"[0:a:0]aformat=sample_fmts=dblp,{brought_closer(2, _RATE, 6)}[out]"
        return _ran(ffmpeg, runner, graph, "-f", "lavfi", "-i", _SURROUND) is not None

    return _once("range in surround", ffmpeg, runner, ask)


def meters_every_rate(ffmpeg: str, *, runner: StreamingRunner = run_streaming) -> bool:
    """Whether the loudness meter measures a sound at its own sample rate."""

    def ask() -> bool:
        sound = _ran(ffmpeg, runner, "aevalsrc=0:s=96000:d=0.5,ebur128=peak=true[out]")
        return sound is not None and len(sound) == 96_000 // 2 * _BYTES

    return _once("meter", ffmpeg, runner, ask)


def _in_place(sound: bytes) -> bool:
    """Whether the click is still where it was, and nothing was lost at the end."""

    samples = memoryview(sound).cast("d")
    if len(samples) != _RATE // 10 * 2:
        return False
    loudest = max(range(len(samples)), key=lambda place: abs(samples[place]))
    return loudest // 2 == _CLICK_AT


def _tried(resampler: Resampler) -> dict[StepKind, str]:
    bands = (
        ToneBand(shape="low_shelf", hz=1_000, gain_db=3),
        ToneBand(shape="peak", hz=1_000, gain_db=3),
        ToneBand(shape="high_shelf", hz=1_000, gain_db=3),
    )
    return {
        StepKind.RUMBLE: without_rumble(20),
        StepKind.TONE: ",".join(shaped(bands, _RATE)),
        StepKind.RANGE: brought_closer(2, _RATE, 2),
        StepKind.LIMITER: ",".join(held_below(-1, _RATE, _RATE, resampler)),
    }


def abilities(ffmpeg: str, *, runner: StreamingRunner = run_streaming) -> SoundAbilities:
    """Everything the workshop can offer with this ffmpeg."""

    return SoundAbilities(
        steps(ffmpeg, runner=runner),
        encodable(ffmpeg, runner=runner),
        best_resampler(ffmpeg, runner=runner),
        range_in_surround(ffmpeg, runner=runner),
        meters_every_rate(ffmpeg, runner=runner),
    )


def _once[T](question: str, ffmpeg: str, runner: StreamingRunner, ask: Callable[[], T]) -> T:
    try:
        found = Path(ffmpeg).stat()
        program = (ffmpeg, runner, found.st_size, found.st_mtime_ns)
    except OSError:
        program = (ffmpeg, runner, 0, 0)
    with _LOCK:
        if (question, program) in _ANSWERS:
            return _ANSWERS[question, program]  # type: ignore[return-value]
    answer = ask()
    with _LOCK:
        _ANSWERS[question, program] = answer
    return answer


def _ran(ffmpeg: str, runner: StreamingRunner, graph: str, *source: str) -> bytes | None:
    """The 64-bit samples of a graph without a file. None: this ffmpeg can't do it."""

    command = [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", *source]
    command += ["-filter_complex", graph, "-map", "[out]"]
    return _output(runner, [*command, "-c:a", "pcm_f64le", "-f", "f64le", "pipe:1"])


def _output(runner: StreamingRunner, command: list[str]) -> bytes | None:
    output = bytearray()

    def keep(chunk: bytes) -> None:
        output.extend(chunk[: _MOST_OUTPUT - len(output)])

    try:
        run = runner(command, timeout=_SECONDS, on_stdout=keep, is_cancelled=None)
    except OSError:
        return None
    if run.returncode or run.stderr or run.timed_out or run.cancelled or not output:
        return None
    return bytes(output)
