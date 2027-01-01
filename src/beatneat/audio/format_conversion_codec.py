"""Bounded FFmpeg encoding and verification for a journaled conversion stage."""

from __future__ import annotations

import math
import re
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Final
from weakref import WeakKeyDictionary

from beatneat.audio.channel_proof import (
    ChannelProof,
    extremes,
    same_wave,
)
from beatneat.audio.channel_proof import level_fault as channel_fault
from beatneat.audio.decoded_audio import (
    DecodedAudio,
    DecodeUnavailableError,
    decode_audio,
    decode_pcm_command,
    decode_timeout,
)
from beatneat.audio.ffmpeg_abilities import MOVIE_CLOCK, best_resampler, with_exact_clock
from beatneat.audio.fingerprint import (
    ChromaprintAdapter,
    FingerprintGenerationError,
    FingerprintToolMissing,
)
from beatneat.audio.format_conversion_verification import (
    ConversionAudioVerification,
    ConversionVerificationError,
    refuse_too_large,
    require_target_shape,
    run_in_of,
    run_ins,
    verified_leveling_peak_dbtp,
    verify_converted_audio,
)
from beatneat.audio.lossless_codec import (
    LOCAL_AUDIO_INPUT_OPTIONS,
    AudioStreamFacts,
    FfmpegCodec,
    LosslessCodecCancelled,
    LosslessCodecError,
    StreamingRunner,
    check_encoder_space,
    run_streaming,
)
from beatneat.audio.loudness import INTERPOLATE, PEAK_CLOCK
from beatneat.audio.odd_mp3 import look_at_mp3
from beatneat.audio.song_level import (
    AAC_ROOM,
    LOSSLESS_ROOM,
    LOSSY_ROOM,
    POOR_ROOM,
    LevelRoom,
    SongLevel,
)
from beatneat.audio.song_level import level_fault as song_fault
from beatneat.audio.song_sound import SongDamagedError, read_song
from beatneat.audio.sound_filters import louder, quantized, resampled, usual_names
from beatneat.audio.sound_likeness import SoundPicks, refuse_another_sound
from beatneat.audio.speaker_layouts import speakers
from beatneat.audio.wavpack_media import wavpack_is_hybrid
from beatneat.domain.format_conversion import (
    DAMAGED_SONG,
    ConversionAudioPlan,
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_conversion_audio,
)
from beatneat.domain.lossless_conversion import lossless_sample_bits
from beatneat.domain.sound_plan import Resampler
from beatneat.media_reads import paired_verification

INPUT_OPTIONS: Final = (
    "-nostdin",
    "-hide_banner",
    "-v",
    "error",
    "-xerror",
    *LOCAL_AUDIO_INPUT_OPTIONS,
)
# The same input gives the same file, byte for byte.
BIT_EXACT: Final = ("-fflags", "+bitexact", "-flags:a", "+bitexact")
# FFmpeg writes a page of an Ogg file for every second. A Vorbis song of a single page comes back up
# to 256 samples too short or 1,000 too long.
_ONE_PAGE_SECONDS: Final = 2.0
_NEED_THE_LENGTH: Final = frozenset(
    {ConversionTarget.OGG_VORBIS, ConversionTarget.WAV, ConversionTarget.AIFF}
)
_SHA256: Final = re.compile(r"[0-9a-fA-F]{64}")
_INTEGER_PCM_CODEC: Final = re.compile(r"pcm_[su](8|16|24|32)(?:le|be)?(?:_planar)?")
_INTEGER_SAMPLE_FORMATS: Final = frozenset({"u8", "u8p", "s16", "s16p", "s32", "s32p"})
_LOSSLESS_CODECS: Final = frozenset({"alac", "ape", "flac", "shorten", "wmalossless"})
_LOSSY_CODECS: Final = frozenset(
    {"aac", "mp2", "mp3", "mpc7", "mpc8", "opus", "vorbis", "wmav1", "wmav2", "wmapro", "wmavoice"}
)
_WAV_ENCODERS: Final = {8: "pcm_u8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}
_AIFF_ENCODERS: Final = {8: "pcm_s8", 16: "pcm_s16be", 24: "pcm_s24be", 32: "pcm_s32be"}
_NEEDS_FPCALC: Final = (
    "BeatNeat could not read a fingerprint for this song. Check fpcalc in Settings."
)
_MAXIMUM_GAIN_DB: Final = 120.0
# Room for the rounding and the dither of the new file.
_HEADROOM_MARGIN_DB: Final = 0.01
_PEAK_KEY: Final = re.compile(rb"lavfi\.r128\.(sample|true)_peak(?:s_ch[0-9]+)?")
_PEAK_KINDS: Final = {b"sample", b"true"}
_PEAK_VALUE: Final = re.compile(rb"[0-9]{1,6}\.[0-9]{3}")
# Pad the meter so an inter-sample peak in the final partial window is still reported.
_PEAK_FILTER: Final = (
    f"{PEAK_CLOCK},ebur128=metadata=1:framelog=verbose:peak=sample,"
    r"ametadata=mode=print:file='pipe\:1':direct=1,"
    f"{INTERPOLATE},ebur128=metadata=1:framelog=verbose:peak=sample+true,"
    r"ametadata=mode=print:file='pipe\:1':direct=1"
)


@dataclass(frozen=True, slots=True, weakref_slot=True, eq=False)
class ConversionEncoding:
    """Arguments only. The transaction owns the stage and decides when to invoke the encoder."""

    plan: ConversionAudioPlan
    arguments: tuple[str, ...]
    reference_arguments: tuple[str, ...] | None
    gain_db: float | None = None
    # The same with soxr, where the sample rate changes: for an ffmpeg that has it.
    with_soxr: ConversionEncoding | None = None

    @property
    def louder_db(self) -> float:
        """What the new file's level differs from the song's by: the gain or the headroom."""

        return (self.gain_db or 0.0) + self.plan.headroom_db


@dataclass(frozen=True, slots=True)
class _Song:
    """The song as it is, without any filter: what the new file is held against."""

    pcm: DecodedAudio
    level: _Levels | None


class FormatConversionCodec:
    """Read only the bound source and encode only to the transaction's hidden stage."""

    def __init__(
        self,
        *,
        codec: FfmpegCodec,
        fingerprints: ChromaprintAdapter,
        runner: StreamingRunner = run_streaming,
    ) -> None:
        self._codec = codec
        self._fingerprints = fingerprints
        self._runner = runner
        self._songs: WeakKeyDictionary[ConversionEncoding, _Song] = WeakKeyDictionary()
        self._has_fpcalc = False
        # The peaks of the lossy song that the plan has just read, at the song's own rate.
        self._heard: tuple[Path, _Peaks] | None = None

    def probe(self, source: Path) -> ConversionSourceAudio:
        return probe_conversion_source(source, self._codec)

    def check_source(
        self, source: Path, plan: ConversionAudioPlan, is_cancelled: Callable[[], bool]
    ) -> None:
        """Check the whole input, including lossless checksums, before offering the write."""
        peaks = _Peaks() if plan.from_lossy else None
        try:
            pcm = read_song(
                source,
                ffmpeg=self._ffmpeg(),
                channels=plan.channels,
                sample_rate=plan.source_sample_rate_hz,
                runner=self._runner,
                floats=plan.from_lossy,
                is_cancelled=is_cancelled,
                listener=None if peaks is None else peaks.feed,
            )
        except SongDamagedError as error:
            raise ConversionPlanningError(DAMAGED_SONG) from error
        except DecodeUnavailableError as error:
            raise ConversionPlanningError("BeatNeat could not finish reading the song.") from error
        if not pcm.clean:
            raise ConversionPlanningError(DAMAGED_SONG)
        self._heard = None if peaks is None else (source, peaks)

    def check_fingerprint(self, plan: ConversionAudioPlan) -> None:
        """Hold a song that needs fpcalc while fpcalc is missing or can't start."""

        if plan.verification == "duration_and_fingerprint" and not self._has_fpcalc:
            try:
                self._fingerprints.require_program()
            except FingerprintGenerationError as error:
                raise ConversionPlanningError(_NEEDS_FPCALC) from error
            self._has_fpcalc = True

    def _fingerprint(self, path: Path) -> str | None:
        """None when fpcalc has nothing to say about a song, for example one under 3 seconds."""

        try:
            return self._fingerprints.fingerprint(path, full_track=True).fingerprint
        except FingerprintToolMissing as error:
            raise ConversionVerificationError(_NEEDS_FPCALC) from error
        except FingerprintGenerationError:
            return None

    def leave_headroom(
        self,
        source: Path,
        plan: ConversionAudioPlan,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ConversionAudioPlan:
        """Plan a loud lossy song as much quieter as its lossless file needs, so it doesn't clip.

        The peaks of a lossy song can be above full scale, and a file of whole numbers has no room
        for them. A song that can't be read stays as planned: its conversion says why."""

        if not (plan.from_lossy and plan.target.lossless):
            return plan
        rates = {plan.source_sample_rate_hz, plan.sample_rate_hz}
        peaks = _Peaks()
        if self._heard is not None and self._heard[0] == source:
            peaks = self._heard[1]
            rates.remove(plan.source_sample_rate_hz)
        try:
            for rate in sorted(rates):  # another rate moves the peaks
                read_song(
                    source,
                    ffmpeg=self._ffmpeg(),
                    channels=plan.channels,
                    sample_rate=rate,
                    runner=self._runner,
                    floats=True,
                    is_cancelled=is_cancelled,
                    listener=peaks.feed,
                )
        except (SongDamagedError, DecodeUnavailableError):
            if is_cancelled is not None and is_cancelled():
                raise LosslessCodecCancelled("The conversion was cancelled.") from None
            return plan
        return replace(plan, headroom_db=peaks.headroom_db)

    def encode(
        self,
        recipe: ConversionEncoding,
        *,
        input_path: Path,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        """Encode the song, unless a checksum of its own says that it is damaged."""

        ffmpeg, plan = self._ffmpeg(), recipe.plan
        *arguments, stage = self._best(recipe, ffmpeg).arguments
        if plan.target in _NEED_THE_LENGTH:
            seconds = self._codec.probe(input_path, local_audio_only=True).duration_seconds
            if seconds is not None:
                refuse_too_large(plan, seconds * plan.sample_rate_hz)
                arguments += short_song_options(plan.target, seconds)
        with steady_song(
            input_path, plan.channels, ffmpeg=ffmpeg, runner=self._runner, is_cancelled=is_cancelled
        ) as song:
            self._songs[recipe] = self._read_song(song, recipe, is_cancelled)
            command = [ffmpeg, *_reading_from(arguments, input_path, song), stage]
            completed = self._runner(
                with_exact_clock(ffmpeg, command, runner=self._runner),
                timeout=decode_timeout(input_path),
                on_stdout=None,
                is_cancelled=is_cancelled,
            )
        if completed.cancelled:
            raise LosslessCodecCancelled("The conversion was cancelled.")
        if completed.timed_out:
            raise LosslessCodecError("FFmpeg did not finish within the conversion time limit.")
        if completed.returncode or completed.stderr:
            check_encoder_space(completed.returncode, completed.stderr)
            raise LosslessCodecError("BeatNeat could not make the new file.")

    def verify(
        self,
        source: Path,
        stage: Path,
        recipe: ConversionEncoding,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ConversionAudioVerification:
        """Fully decode the finished stage and independently obtain its comparison evidence.

        A filter can fail in the same way for the stage and for its exact reference. So the stage
        is also held against the song as :meth:`_read_song` reads it: without any filter.
        """

        ffmpeg = self._ffmpeg()
        read = self._songs.pop(recipe, None)
        recipe = self._best(recipe, ffmpeg)
        plan = recipe.plan
        probe = self._codec.probe(stage, local_audio_only=True)
        require_target_shape(plan, probe)
        lossy = plan.verification == "duration_and_fingerprint"
        sent = SoundPicks(plan.channels, plan.sample_rate_hz, probe.duration_seconds or 0)
        times = plan.decoded_sample_rate_hz // plan.sample_rate_hz
        found = {lead: sent.of_the_new_file(times, run_in=lead) for lead in run_ins(plan)}
        levels = {} if plan.verification == "identical_pcm" else _levels(plan)

        def played(chunk: bytes) -> None:
            if lossy:
                for picks in found.values():
                    picks.feed(chunk)
            for level in levels.values():
                level.feed(chunk)

        # What the stage is held against is read beside it, so the plain read costs little time.
        with (
            steady_song(
                source, plan.channels, ffmpeg=ffmpeg, runner=self._runner, is_cancelled=is_cancelled
            ) as steady,
            paired_verification() as beside,
        ):
            song = read or self._read_song(steady, recipe, is_cancelled)
            wanted = beside.submit(
                self._reference, source, steady, recipe, ffmpeg, song, sent, is_cancelled
            )
            output = decode_audio(
                stage,
                ffmpeg=ffmpeg,
                sample_format="s32le",
                channels=probe.channels,
                sample_rate=probe.sample_rate,
                local_audio_only=True,
                runner=self._runner,
                is_cancelled=is_cancelled,
                listener=played,
                needs_md5=False,
            )
            reference = wanted.result()
        source_fingerprint = output_fingerprint = None
        expected = song.pcm.seconds * plan.decoded_sample_rate_hz
        run_in = run_in_of(plan, expected, output.sample_frames)
        if lossy and reference.clean and output.clean:
            refuse_another_sound(
                plan,
                sent,
                found[run_in],
                speakers(probe.channel_layout, plan.channels),
                self.probe(source).speakers if plan.channels > 2 else (),
            )
            source_fingerprint = self._fingerprint(source)
            output_fingerprint = self._fingerprint(stage)
        level = levels.get(run_in)
        proof = verify_converted_audio(
            plan,
            probe,
            reference,
            output,
            source_fingerprint=source_fingerprint,
            output_fingerprint=output_fingerprint,
            song=song.pcm,
            same_wave=(
                None
                if song.level is None or level is None
                else partial(same_wave, song.level, level, _room(plan), codec=plan.target.value)
            ),
        )
        if recipe.gain_db is not None:
            proof = replace(
                proof,
                output_true_peak_dbtp=verify_leveling_true_peak(
                    stage,
                    ffmpeg=ffmpeg,
                    runner=self._runner,
                    is_cancelled=is_cancelled,
                ),
            )
        if song.level is not None and level is not None:
            bits = plan.pcm_sample_bits if plan.target.lossless else None
            fault = level_fault(
                song.level,
                level,
                _room(plan),
                gain_db=recipe.louder_db,
                bits=bits,
                codec=plan.target.value,
                song_room=_room(plan, whole_song=True),
            )
            if fault is not None:
                raise ConversionVerificationError(fault)
        return proof

    def _reference(
        self,
        source: Path,
        steady: Path,
        recipe: ConversionEncoding,
        ffmpeg: str,
        song: _Song,
        sent: SoundPicks,
        is_cancelled: Callable[[], bool] | None,
    ) -> DecodedAudio:
        """What the encoder got. ``sent`` takes its picks, for a lossy file."""

        plan = recipe.plan
        if plan.verification == "identical_pcm":
            return song.pcm
        listener = sent.feed if plan.verification == "duration_and_fingerprint" else None
        if recipe.reference_arguments:
            return decode_pcm_command(
                [ffmpeg, *_reading_from(recipe.reference_arguments, source, steady)],
                timeout=decode_timeout(source),
                sample_format="s24le" if plan.encoded_sample_bits == 24 else "s32le",
                channels=plan.channels,
                sample_rate=plan.sample_rate_hz,
                runner=self._runner,
                is_cancelled=is_cancelled,
                widened=plan.encoded_sample_bits == 24,
                listener=listener,
                needs_md5=False,
            )
        return decode_audio(
            steady,
            ffmpeg=ffmpeg,
            sample_format="s32le",
            channels=plan.channels,
            sample_rate=plan.source_sample_rate_hz,
            local_audio_only=True,
            runner=self._runner,
            is_cancelled=is_cancelled,
            listener=listener,
            needs_md5=False,
        )

    def _best(self, recipe: ConversionEncoding, ffmpeg: str) -> ConversionEncoding:
        if recipe.with_soxr is None or best_resampler(ffmpeg, runner=self._runner) != "soxr":
            return recipe
        return recipe.with_soxr

    def _read_song(
        self, source: Path, recipe: ConversionEncoding, is_cancelled: Callable[[], bool] | None
    ) -> _Song:
        """Read the song without any filter, and refuse one that fails its own checksum."""

        plan = recipe.plan
        ceiling = 10 ** (-recipe.louder_db / 20) if plan.from_lossy else None
        level = (
            None
            if plan.verification == "identical_pcm"
            else _level(plan, plan.source_sample_rate_hz, ceiling)
        )
        try:
            pcm = read_song(
                source,
                ffmpeg=self._ffmpeg(),
                channels=plan.channels,
                sample_rate=plan.source_sample_rate_hz,
                runner=self._runner,
                floats=plan.from_lossy,
                is_cancelled=is_cancelled,
                listener=None if level is None else level.feed,
            )
        except SongDamagedError as damage:
            raise ConversionVerificationError(str(damage)) from None
        except DecodeUnavailableError:
            if is_cancelled is not None and is_cancelled():
                raise LosslessCodecCancelled("The conversion was cancelled.") from None
            raise
        if plan.target.lossless and level is not None and level.overflows():
            raise ConversionVerificationError(
                "This song would clip. Keep it or lower the volume with Audio leveling first."
            )
        return _Song(pcm, level)

    def _ffmpeg(self) -> str:
        availability = self._codec.availability()
        if not availability.available or availability.ffmpeg is None:
            raise LosslessCodecError("Choose working FFmpeg and FFprobe executables in Settings.")
        return availability.ffmpeg


@contextmanager
def steady_song(
    song: Path,
    channels: int,
    *,
    ffmpeg: str,
    runner: StreamingRunner = run_streaming,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[Path]:
    """The file to read the song from: itself, or for an MP3 that changes between mono and stereo
    a decoded copy in the temporary folder, removed at once (:mod:`beatneat.audio.odd_mp3`)."""

    odd = look_at_mp3(song)
    if odd.cut_inside:
        raise LosslessCodecError(
            "The MP3's length header doesn't match its audio, so a part inside of the song would "
            "be left out. Repair the length header first."
        )
    if not odd.changes_channels:
        yield song
        return
    with tempfile.TemporaryDirectory(prefix="beatneat-sound-", ignore_cleanup_errors=True) as at:
        copy, layout = Path(at) / "song.wav", "mono" if channels == 1 else "stereo"
        completed = runner(
            [
                *(ffmpeg, *INPUT_OPTIONS, "-i", str(song), "-map", "0:a:0", "-map_metadata", "-1"),
                # Two channels become one without getting louder than full scale.
                *("-af", f"aresample=rematrix_maxval=1,aformat=channel_layouts={layout}"),
                *("-c:a", "pcm_f32le", "-rf64", "auto", "-f", "wav"),
                str(copy),
            ],
            timeout=decode_timeout(song),
            on_stdout=None,
            is_cancelled=is_cancelled,
        )
        if completed.cancelled:
            raise LosslessCodecCancelled("The conversion was cancelled.")
        if completed.timed_out or completed.returncode or completed.stderr:
            raise LosslessCodecError("FFmpeg could not read the song.")
        yield copy


def _reading_from(arguments: Sequence[str], song: Path, copy: Path) -> list[str]:
    return [str(copy) if argument == str(song) else argument for argument in arguments]


def short_song_options(target: ConversionTarget, seconds: float) -> tuple[str, ...]:
    """What a very short song needs, so that its new file has its length."""

    if target is ConversionTarget.OGG_VORBIS and seconds < _ONE_PAGE_SECONDS:
        return ("-page_duration", "1")
    return ()


class _Levels(ChannelProof):
    """Feed both comparisons the very same unfiltered samples, including the final piece."""

    def __init__(
        self, channels: int, rate: int, lowest: int, *, ceiling: float | None, run_in: int = 0
    ) -> None:
        super().__init__(channels, rate, lowest, ceiling=ceiling, run_in=run_in)
        self._song_skip = run_in * channels * 4
        self.song = SongLevel(channels, rate, lowest, ceiling=ceiling)

    def feed(self, chunk: bytes) -> None:
        super().feed(chunk)
        skipped = min(self._song_skip, len(chunk))
        self._song_skip -= skipped
        self.song.feed(chunk[skipped:])

    def finish(self) -> _Levels:
        super().finish()
        self.song.finish()
        return self


def level_fault(
    song: _Levels,
    new: _Levels,
    room: LevelRoom,
    *,
    gain_db: float = 0.0,
    bits: int | None,
    codec: str = "",
    song_room: LevelRoom | None = None,
) -> str | None:
    return channel_fault(song, new, room, gain_db=gain_db, bits=bits, codec=codec) or song_fault(
        song.song, new.song, song_room or room, gain_db=gain_db, bits=bits
    )


class _Peaks:
    """The highest and the lowest sample of a song in 32-bit floats."""

    def __init__(self) -> None:
        self._highest = self._lowest = 0.0
        self._rest = b""

    def feed(self, chunk: bytes) -> None:
        chunk = self._rest + chunk
        whole = len(chunk) - len(chunk) % 4
        self._rest = chunk[whole:]
        if whole:
            lowest, highest = extremes(chunk[:whole])
            self._lowest, self._highest = min(self._lowest, lowest), max(self._highest, highest)

    @property
    def headroom_db(self) -> float:
        """0 when the song fits, else what it takes in tenths of a decibel, rounded up."""

        if self._highest < 1 and self._lowest >= -1:
            return 0.0
        over = 20 * math.log10(max(self._highest, -self._lowest))
        return -math.ceil((over + _HEADROOM_MARGIN_DB) * 10) / 10


def _level(
    plan: ConversionAudioPlan, rate_hz: int, ceiling: float | None = None, *, run_in: int = 0
) -> _Levels:
    lowest = min(plan.source_sample_rate_hz, plan.sample_rate_hz)
    return _Levels(plan.channels, rate_hz, lowest, ceiling=ceiling, run_in=run_in)


def _levels(plan: ConversionAudioPlan) -> dict[int, _Levels]:
    """What the new file is measured with: a second time without its run-in, when it can have one.

    Which of the two counts is known only at the end, by the length."""

    rate = plan.decoded_sample_rate_hz
    return {lead: _level(plan, rate, run_in=lead) for lead in run_ins(plan)}


def _room(plan: ConversionAudioPlan, *, whole_song: bool = False) -> LevelRoom:
    """How far the new file's level may be from the song's."""

    if plan.target.lossless:
        return LOSSLESS_ROOM
    fewest = {ConversionTarget.AAC: 0.2, ConversionTarget.OGG_VORBIS: 0}.get(plan.target)
    poor = (
        (
            plan.bitrate_kbps < 24 * plan.channels
            if whole_song
            else plan.bitrate_kbps <= 32 * plan.channels
        )
        if plan.bitrate_kbps is not None
        else fewest is not None and (plan.quality or 0) < fewest
    )
    if poor:
        return POOR_ROOM
    return AAC_ROOM if plan.target is ConversionTarget.AAC else LOSSY_ROOM


def verify_leveling_true_peak(
    path: Path,
    *,
    ffmpeg: str,
    runner: StreamingRunner = run_streaming,
    is_cancelled: Callable[[], bool] | None = None,
) -> float:
    """Return a conservative staged peak in dBTP after a clean, full local decode."""

    if not path.is_absolute():
        raise ConversionVerificationError("The staged path must be absolute for peak verification.")
    peaks: dict[bytes, float] = {}
    partial = b""

    def consume(chunk: bytes) -> None:
        nonlocal partial
        *lines, partial = (partial + chunk).split(b"\n")
        if len(partial) > 1024:
            raise ConversionVerificationError("FFmpeg returned invalid true peak metadata.")
        for line in lines:
            key, _, value = line.rstrip(b"\r").partition(b"=")
            # FFmpeg 4.4 reports per-channel peaks. Newer builds also report aggregates.
            match = _PEAK_KEY.fullmatch(key)
            if match is not None:
                if _PEAK_VALUE.fullmatch(value) is None:
                    raise ConversionVerificationError("FFmpeg returned invalid true peak metadata.")
                kind = match[1]
                peaks[kind] = max(peaks.get(kind, 0.0), float(value))

    try:
        run = runner(
            [
                ffmpeg,
                *INPUT_OPTIONS,
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-af",
                _PEAK_FILTER,
                "-filter_threads",
                "1",
                "-f",
                "null",
                "-",
            ],
            timeout=decode_timeout(path),
            on_stdout=consume,
            is_cancelled=is_cancelled,
        )
    except OSError as exc:
        raise ConversionVerificationError("FFmpeg could not start true peak verification.") from exc
    if run.cancelled or run.timed_out or run.returncode or run.stderr or partial:
        raise ConversionVerificationError("FFmpeg could not complete true peak verification.")
    if peaks.keys() != _PEAK_KINDS:
        raise ConversionVerificationError("FFmpeg did not report the staged audio's true peak.")
    return verified_leveling_peak_dbtp(max(peaks.values()))


def probe_conversion_source(path: Path, codec: FfmpegCodec) -> ConversionSourceAudio:
    """Read a direct local audio stream and establish its usable conversion facts."""

    if not path.is_absolute():
        raise ConversionPlanningError("The source path must be absolute.")
    facts = codec.probe(path, local_audio_only=True)
    wavpack_lossless = not wavpack_is_hybrid(path) if facts.codec_name == "wavpack" else None
    return conversion_source_audio(facts, wavpack_lossless=wavpack_lossless)


def conversion_source_audio(
    facts: AudioStreamFacts, *, wavpack_lossless: bool | None = None
) -> ConversionSourceAudio:
    """Classify source PCM from the codec and the stream's own precision."""

    codec = facts.codec_name
    places = speakers(facts.channel_layout, facts.channels)
    if codec in _LOSSY_CODECS or (codec == "wavpack" and wavpack_lossless is False):
        return ConversionSourceAudio(
            facts.sample_rate, facts.channels, None, False, places, facts.channel_layout
        )
    integer_pcm = _INTEGER_PCM_CODEC.fullmatch(codec)
    if (
        integer_pcm
        or codec in _LOSSLESS_CODECS
        or (codec == "wavpack" and wavpack_lossless is True)
    ):
        bits = facts.bits_per_sample
        if bits is None and integer_pcm:
            bits = int(integer_pcm.group(1))
        if bits is None and codec == "shorten":
            bits = lossless_sample_bits(codec, sample_format=facts.sample_format)
        if bits is not None and facts.sample_format in _INTEGER_SAMPLE_FORMATS:
            return ConversionSourceAudio(
                facts.sample_rate, facts.channels, bits, True, places, facts.channel_layout
            )
        raise ConversionPlanningError("The source's integer PCM precision could not be verified.")
    if codec.startswith(("pcm_", "dsd_")):
        raise ConversionPlanningError("This source does not expose supported integer PCM.")
    raise ConversionPlanningError("The detected source codec is not supported for conversion.")


def plan_gain_conversion_audio(
    source: ConversionSourceAudio, options: ConversionOptions, *, gain_db: float
) -> ConversionAudioPlan:
    """Plan a gain-adjusted conversion with the same limits as ordinary conversion."""

    if type(gain_db) not in {int, float} or not -_MAXIMUM_GAIN_DB <= gain_db <= _MAXIMUM_GAIN_DB:
        raise ConversionPlanningError("Choose a finite gain between -120 and +120 dB.")
    plan = plan_conversion_audio(source, options)
    if gain_db and plan.verification == "identical_pcm":
        return replace(plan, verification="identical_transformed_pcm")
    return plan


def conversion_encoding(
    source: Path,
    staging: Path,
    source_audio: ConversionSourceAudio,
    options: ConversionOptions,
    *,
    source_sha256: str | None = None,
    gain_db: float | None = None,
    headroom_db: float = 0.0,
) -> ConversionEncoding:
    """Prepare an encode and, where needed, an independent bit-exact PCM reference decode.

    ``headroom_db``: from the plan of a conversion without a gain
    (:meth:`FormatConversionCodec.leave_headroom`)."""

    plan = (
        plan_conversion_audio(source_audio, options)
        if gain_db is None
        else plan_gain_conversion_audio(source_audio, options, gain_db=gain_db)
    )
    if headroom_db:
        fits = plan.from_lossy and plan.target.lossless and gain_db is None
        if not (fits and -_MAXIMUM_GAIN_DB <= headroom_db < 0):
            raise ConversionPlanningError("Only a loud lossy song can be made quieter to fit.")
        plan = replace(plan, headroom_db=headroom_db)
    if not source.is_absolute():
        raise ConversionPlanningError("The source path must be absolute.")
    if (
        not staging.is_absolute()
        or staging == source
        or not staging.name.startswith(".")
        or staging.suffix.casefold() != plan.target.suffix
    ):
        raise ConversionPlanningError(
            "Choose a distinct hidden staging path for the target format."
        )

    def encoding(resampler: Resampler) -> ConversionEncoding:
        return _encoding(
            source,
            staging,
            plan,
            resampler,
            source_sha256=source_sha256,
            gain_db=gain_db,
            places=source_audio.speakers,
        )

    if plan.sample_rate_hz == plan.source_sample_rate_hz:
        return encoding("ffmpeg")
    return replace(encoding("ffmpeg"), with_soxr=encoding("soxr"))


def _encoding(
    source: Path,
    staging: Path,
    plan: ConversionAudioPlan,
    resampler: Resampler,
    *,
    source_sha256: str | None,
    gain_db: float | None,
    places: tuple[str, ...],
) -> ConversionEncoding:
    chains = _sample_filters(
        plan,
        resampler,
        source_sha256=source_sha256,
        gain_db=gain_db or plan.headroom_db,
        speakers=places,
    )
    if source.suffix.casefold() in {".ogg", ".oga"}:
        # Count Vorbis timestamps by samples on FFmpeg 4.4, without altering the audio.
        if chains is None:
            chains = ("[0:a:0]asetpts=N/SR/TB[out]",)
        else:
            chains = (chains[0].replace("[0:a:0]", "[0:a:0]asetpts=N/SR/TB,", 1), *chains[1:])
    chosen: tuple[str, ...] = ("-map", "0:a:0")
    if chains is not None:
        chosen = ("-filter_complex", ";".join(chains), "-map", "[out]")
    input_args = (
        *INPUT_OPTIONS,
        "-i",
        str(source),
        "-filter_complex_threads",
        "1",
        *chosen,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    )
    arguments = (*input_args, "-n", *BIT_EXACT, *encoder_options(plan), str(staging))
    reference = None
    if chains is not None or plan.verification != "duration_and_fingerprint":
        form = "s24le" if plan.encoded_sample_bits == 24 else "s32le"
        reference = (*input_args, "-c:a", f"pcm_{form}", "-f", form, "pipe:1")
    return ConversionEncoding(plan, arguments, reference, gain_db)


def encoder_options(plan: ConversionAudioPlan) -> tuple[str, ...]:
    """The encoder and its choices for the new file, up to its name."""

    target = plan.target
    bits = plan.encoded_sample_bits
    # An M4A file says in thousandths of a second where its song ends, unless it gets a finer
    # clock. Players and ffmpeg would add or lose up to 36 samples, or even the last packet.
    clock = (MOVIE_CLOCK, str(plan.sample_rate_hz))
    if target is ConversionTarget.FLAC:
        return (
            "-c:a",
            "flac",
            "-sample_fmt",
            "s16" if bits == 16 else "s32",
            "-bits_per_raw_sample",
            str(bits),
            "-compression_level",
            str(plan.quality),
            "-f",
            "flac",
        )
    if target is ConversionTarget.ALAC:
        return (
            "-c:a",
            "alac",
            "-sample_fmt",
            "s16p" if bits == 16 else "s32p",
            "-bits_per_raw_sample",
            str(bits),
            *clock,
            "-f",
            "ipod",
        )
    if target in {ConversionTarget.WAV, ConversionTarget.AIFF}:
        if bits is None:
            raise ConversionPlanningError("The target PCM depth must be known before encoding.")
        encoders = _WAV_ENCODERS if target is ConversionTarget.WAV else _AIFF_ENCODERS
        return ("-c:a", encoders[bits], "-f", target.value)
    if target is ConversionTarget.MP3:
        if plan.mp3_preset is Mp3Preset.CBR_320:
            quality = ("-b:a", "320k")
        else:
            quality = ("-q:a", "0" if plan.mp3_preset is Mp3Preset.V0 else "2")
        # Seekable staging allows the MP3 muxer to record delay and padding in a Xing tag.
        return ("-c:a", "libmp3lame", *quality, "-write_xing", "1", "-f", "mp3")
    if target is ConversionTarget.AAC:
        quality = (
            ("-q:a", str(plan.quality))
            if plan.bitrate_kbps is None
            else ("-b:a", f"{plan.bitrate_kbps}k")
        )
        return ("-c:a", "aac", *quality, *clock, "-f", "ipod")
    if target is ConversionTarget.OPUS:
        mapping = ("-mapping_family", "1") if plan.channels > 2 else ()
        return ("-c:a", "libopus", *mapping, "-b:a", f"{plan.bitrate_kbps}k", "-f", "opus")
    return ("-c:a", "libvorbis", "-q:a", str(plan.quality), "-f", "ogg")


def _sample_filters(
    plan: ConversionAudioPlan,
    resampler: Resampler,
    *,
    source_sha256: str | None,
    gain_db: float | None,
    speakers: tuple[str, ...],
) -> tuple[str, ...] | None:
    """The chains from the song to ``[out]``. None: its own samples go into the encoder."""

    changes = [louder(gain_db)] if gain_db else []
    if plan.sample_rate_hz != plan.source_sample_rate_hz:
        changes.append(resampled(plan.sample_rate_hz, resampler))
    bits = plan.pcm_sample_bits
    rounded = plan.dither or (bool(changes) and plan.target.lossless)
    usual = usual_names(plan.target, speakers)
    if usual:
        changes.insert(0, usual)
        speakers = ()
    if bits is None or not rounded:
        return (f"[0:a:0]{','.join(changes)}[out]",) if changes else None
    known = isinstance(source_sha256, str) and _SHA256.fullmatch(source_sha256) is not None
    if not known and (plan.dither or source_sha256 is not None):
        raise ConversionPlanningError("Dither requires the source's verified SHA-256.")
    return (
        f"[0:a:0]{','.join(changes) or 'anull'}[changed]",
        *quantized(
            "changed",
            "out",
            rate=plan.sample_rate_hz,
            bits=bits,
            channels=plan.channels,
            # A gain or another rate leaves samples between the whole numbers, too.
            source_sha256=bytes.fromhex(source_sha256) if known and source_sha256 else None,
            speakers=speakers,
        ),
    )
