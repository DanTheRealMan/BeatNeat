"""Bounded FFmpeg encoding and verification for a journaled conversion stage."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from beatneat.audio.decoded_audio import decode_audio, decode_pcm_command, decode_timeout
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_verification import (
    ConversionAudioVerification,
    ConversionVerificationError,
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
    run_streaming,
)
from beatneat.audio.wavpack_media import wavpack_is_hybrid
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionOptions,
    ConversionPlanningError,
    ConversionSourceAudio,
    ConversionTarget,
    Mp3Preset,
    plan_conversion_audio,
)
from beatneat.domain.lossless_conversion import lossless_sample_bits

_INPUT_OPTIONS: Final = (
    "-nostdin",
    "-hide_banner",
    "-v",
    "error",
    "-xerror",
    *LOCAL_AUDIO_INPUT_OPTIONS,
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
_MAXIMUM_GAIN_DB: Final = 120.0
_PEAK_KEY: Final = re.compile(rb"lavfi\.r128\.(sample|true)_peak(?:s_ch[0-9]+)?")
_PEAK_KINDS: Final = {b"sample", b"true"}
_PEAK_VALUE: Final = re.compile(rb"[0-9]{1,6}\.[0-9]{3}")
# Pad the meter so an inter-sample peak in the final partial window is still reported.
_PEAK_FILTER: Final = (
    "apad=pad_dur=0.2,ebur128=metadata=1:framelog=verbose:peak=sample+true,"
    r"ametadata=mode=print:file='pipe\:1':direct=1"
)


@dataclass(frozen=True, slots=True)
class ConversionEncoding:
    """Arguments only. The transaction owns the stage and decides when to invoke the encoder."""

    plan: ConversionAudioPlan
    arguments: tuple[str, ...]
    reference_arguments: tuple[str, ...] | None
    gain_db: float | None = None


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

    def probe(self, source: Path) -> ConversionSourceAudio:
        return probe_conversion_source(source, self._codec)

    def encode(
        self,
        recipe: ConversionEncoding,
        *,
        input_path: Path,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> None:
        completed = self._runner(
            [self._ffmpeg(), *recipe.arguments],
            timeout=decode_timeout(input_path),
            on_stdout=None,
            is_cancelled=is_cancelled,
        )
        if completed.cancelled:
            raise LosslessCodecCancelled("The conversion was cancelled.")
        if completed.timed_out:
            raise LosslessCodecError("FFmpeg did not finish within the conversion time limit.")
        if completed.returncode or completed.stderr:
            raise LosslessCodecError("FFmpeg could not encode the audio to the staging file.")

    def verify(
        self,
        source: Path,
        stage: Path,
        recipe: ConversionEncoding,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> ConversionAudioVerification:
        """Fully decode the finished stage and independently obtain its comparison evidence."""

        ffmpeg = self._ffmpeg()
        plan = recipe.plan
        probe = self._codec.probe(stage, local_audio_only=True)
        output = decode_audio(
            stage,
            ffmpeg=ffmpeg,
            sample_format="s32le",
            channels=probe.channels,
            sample_rate=probe.sample_rate,
            local_audio_only=True,
            runner=self._runner,
            is_cancelled=is_cancelled,
        )
        if plan.verification == "identical_transformed_pcm" and recipe.reference_arguments:
            reference = decode_pcm_command(
                [ffmpeg, *recipe.reference_arguments],
                timeout=decode_timeout(source),
                sample_format="s32le",
                channels=plan.channels,
                sample_rate=plan.sample_rate_hz,
                runner=self._runner,
                is_cancelled=is_cancelled,
            )
        else:
            reference = decode_audio(
                source,
                ffmpeg=ffmpeg,
                sample_format="s32le",
                channels=plan.channels,
                sample_rate=plan.source_sample_rate_hz,
                local_audio_only=True,
                runner=self._runner,
                is_cancelled=is_cancelled,
            )
        source_fingerprint = output_fingerprint = None
        if plan.verification == "duration_and_fingerprint" and reference.clean and output.clean:
            source_fingerprint = self._fingerprints.fingerprint(source, full_track=True).fingerprint
            output_fingerprint = self._fingerprints.fingerprint(stage, full_track=True).fingerprint
        proof = verify_converted_audio(
            plan,
            probe,
            reference,
            output,
            source_fingerprint=source_fingerprint,
            output_fingerprint=output_fingerprint,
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
        return proof

    def _ffmpeg(self) -> str:
        availability = self._codec.availability()
        if not availability.available or availability.ffmpeg is None:
            raise LosslessCodecError("Choose working FFmpeg and FFprobe executables in Settings.")
        return availability.ffmpeg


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
                *_INPUT_OPTIONS,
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
    if codec in _LOSSY_CODECS or (codec == "wavpack" and wavpack_lossless is False):
        return ConversionSourceAudio(facts.sample_rate, facts.channels, None, False)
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
            return ConversionSourceAudio(facts.sample_rate, facts.channels, bits, True)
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
) -> ConversionEncoding:
    """Prepare an encode and, where needed, an independent bit-exact PCM reference decode."""

    plan = (
        plan_conversion_audio(source_audio, options)
        if gain_db is None
        else plan_gain_conversion_audio(source_audio, options, gain_db=gain_db)
    )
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
    filters = _sample_filters(plan, source_sha256=source_sha256, gained=bool(gain_db))
    if gain_db:
        gain = f"volume={10 ** (gain_db / 20):.17g}:precision=double"
        filters = f"{gain},{filters}" if filters is not None else gain
    input_args = (
        *_INPUT_OPTIONS,
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
    )
    filter_args = () if filters is None else ("-af", filters, "-filter_threads", "1")
    arguments = (
        *input_args,
        "-n",
        *filter_args,
        "-fflags",
        "+bitexact",
        "-flags:a",
        "+bitexact",
        *_encoder_options(plan),
        str(staging),
    )
    reference = None
    if plan.verification != "duration_and_fingerprint":
        reference = (
            *input_args,
            *filter_args,
            "-c:a",
            "pcm_s32le",
            "-f",
            "s32le",
            "pipe:1",
        )
    return ConversionEncoding(plan, arguments, reference, gain_db)


def _encoder_options(plan: ConversionAudioPlan) -> tuple[str, ...]:
    target = plan.target
    bits = plan.encoded_sample_bits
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
        return ("-c:a", "aac", *quality, "-f", "ipod")
    if target is ConversionTarget.OPUS:
        return ("-c:a", "libopus", "-b:a", f"{plan.bitrate_kbps}k", "-f", "opus")
    return ("-c:a", "libvorbis", "-q:a", str(plan.quality), "-f", "ogg")


def _sample_filters(
    plan: ConversionAudioPlan, *, source_sha256: str | None, gained: bool
) -> str | None:
    resample = plan.sample_rate_hz != plan.source_sample_rate_hz
    bits = plan.pcm_sample_bits
    if bits is None or not (plan.dither or ((resample or gained) and plan.target.lossless)):
        return f"aresample={plan.sample_rate_hz}" if resample else None
    if not plan.dither:
        # Gain and resampling may produce fractional samples at the original precision.
        return _quantization_filter(plan.sample_rate_hz, bits, plan.channels, None)
    if not isinstance(source_sha256, str) or _SHA256.fullmatch(source_sha256) is None:
        raise ConversionPlanningError("Dither requires the source's verified SHA-256.")
    return _quantization_filter(
        plan.sample_rate_hz,
        bits,
        plan.channels,
        bytes.fromhex(source_sha256),
    )


def _quantization_filter(rate: int, bits: int, channels: int, source_hash: bytes | None) -> str:
    """Quantize once, with independent, repeatable triangular dither for each channel."""

    scale = 1 << (bits - 1)
    expressions = []
    for channel in range(channels):
        dither = ""
        if source_hash is not None:
            seed_bytes = hashlib.sha256(source_hash + channel.to_bytes(2, "big")).digest()[:4]
            seed = int.from_bytes(seed_bytes, "big") or 1
            dither = f"if(eq(n,0),st(0,{seed}),0);"
        noise = "+random(0)-random(0)" if dither else ""
        scaled = f"val({channel})*{scale}+0.5{noise}"
        expressions.append(f"{dither}clip(floor({scaled}),-{scale},{scale - 1})/{scale}")
    # The inner quotes are FFmpeg filter syntax. The entire graph is a single argument.
    return f"aresample={rate}:osf=dblp,aeval=exprs='{'|'.join(expressions)}':channel_layout=same"
