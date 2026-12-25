"""Pure encoder and verification decisions for the format conversion planner."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal


class ConversionPlanningError(ValueError):
    """A conversion cannot follow the chosen format, quality or audio limits."""


class ConversionTarget(StrEnum):
    FLAC = "flac"
    ALAC = "alac"
    WAV = "wav"
    AIFF = "aiff"
    MP3 = "mp3"
    AAC = "aac"
    OPUS = "opus"
    OGG_VORBIS = "ogg_vorbis"

    @property
    def lossless(self) -> bool:
        return self in {self.FLAC, self.ALAC, self.WAV, self.AIFF}

    @property
    def suffix(self) -> str:
        if self in {self.ALAC, self.AAC}:
            return ".m4a"
        if self is self.OGG_VORBIS:
            return ".ogg"
        return f".{self.value}"


class Mp3Preset(StrEnum):
    V0 = "v0"
    V2 = "v2"
    CBR_320 = "cbr_320"


type ConversionVerification = Literal[
    "identical_pcm", "identical_transformed_pcm", "duration_and_fingerprint"
]


@dataclass(frozen=True, slots=True)
class ConversionSourceAudio:
    """Facts about decoded audio obtained from a probe of the source stream.

    ``sample_bits`` is the meaningful integer PCM precision. It can be absent for a lossy
    source. A container name alone does not establish lossless audio or its precision.
    """

    sample_rate_hz: int
    channels: int
    sample_bits: int | None
    lossless: bool


@dataclass(frozen=True, slots=True)
class ConversionOptions:
    target: ConversionTarget
    quality: int | float | None = None
    bitrate_kbps: int | None = None
    mp3_preset: Mp3Preset | None = None
    sample_rate_cap_hz: int | None = None
    sample_bits_cap: int | None = None


@dataclass(frozen=True, slots=True)
class ConversionAudioPlan:
    """Encoder settings and the evidence the staged output must satisfy."""

    target: ConversionTarget
    source_sample_rate_hz: int
    sample_rate_hz: int
    decoded_sample_rate_hz: int
    channels: int
    pcm_sample_bits: int | None
    encoded_sample_bits: int | None
    dither: bool
    verification: ConversionVerification
    quality: int | float | None = None
    bitrate_kbps: int | None = None
    mp3_preset: Mp3Preset | None = None
    warning: str | None = None
    playback_note: str | None = None

    @property
    def verification_description(self) -> str:
        if self.verification == "identical_pcm":
            return "Exact copy of the source audio."
        if self.verification == "identical_transformed_pcm":
            return (
                f"Exact copy of the {self.pcm_sample_bits}-bit/"
                f"{self.sample_rate_hz / 1_000:g} kHz version."
            )
        return "Matching audio length and fingerprint."


_MP3_RATES: Final = (8_000, 11_025, 12_000, 16_000, 22_050, 24_000, 32_000, 44_100, 48_000)
_AAC_RATES: Final = (7_350, *_MP3_RATES, 64_000, 88_200, 96_000)
_OPUS_RATES: Final = (8_000, 12_000, 16_000, 24_000, 48_000)
_SUPPORTED_CAP_DEPTHS: Final = (8, 16, 24, 32)
_MAX_CHANNELS: Final = {
    ConversionTarget.FLAC: 8,
    ConversionTarget.ALAC: 8,
    ConversionTarget.WAV: 64,
    ConversionTarget.AIFF: 64,
    ConversionTarget.MP3: 2,
    ConversionTarget.AAC: 8,
    ConversionTarget.OPUS: 8,
    ConversionTarget.OGG_VORBIS: 8,
}


def plan_conversion_audio(
    source: ConversionSourceAudio, options: ConversionOptions
) -> ConversionAudioPlan:
    """Resolve the format and caps, including the encoder and decoder rates for Opus."""

    if type(source.sample_rate_hz) is not int or source.sample_rate_hz < 1:
        raise ConversionPlanningError("The source sample rate could not be verified.")
    if not isinstance(options.target, ConversionTarget):
        raise ConversionPlanningError("Choose a supported conversion format.")
    target = options.target
    if type(source.channels) is not int or not 1 <= source.channels <= _MAX_CHANNELS[target]:
        raise ConversionPlanningError(f"{target.value.upper()} cannot keep the source channels.")
    if type(source.lossless) is not bool:
        raise ConversionPlanningError("The source codec could not be verified.")
    bits = source.sample_bits
    if bits is None and source.lossless:
        raise ConversionPlanningError("The source PCM precision could not be verified.")
    if bits is not None and (type(bits) is not int or not 1 <= bits <= 32):
        raise ConversionPlanningError("The source PCM precision is outside the supported range.")
    if options.sample_bits_cap is not None and (
        type(options.sample_bits_cap) is not int
        or options.sample_bits_cap not in _SUPPORTED_CAP_DEPTHS
    ):
        raise ConversionPlanningError("Choose an 8, 16, 24 or 32-bit sample-depth cap.")

    quality, bitrate, mp3_preset = _encoder_quality(options)
    sample_rate = _encoder_sample_rate(source.sample_rate_hz, options, mp3_preset)
    sample_bits = _pcm_precision(source.sample_bits, options)
    encoded_bits = _encoded_precision(target, sample_bits)
    if (
        encoded_bits is not None
        and options.sample_bits_cap is not None
        and encoded_bits > options.sample_bits_cap
    ):
        raise ConversionPlanningError(
            f"{target.value.upper()} cannot store this audio within the "
            f"{options.sample_bits_cap}-bit cap."
        )
    dither = sample_bits is not None and (
        (bits is not None and sample_bits < bits)
        or (bits is None and options.sample_bits_cap is not None and sample_bits < 24)
    )
    verification: ConversionVerification = "duration_and_fingerprint"
    if source.lossless and target.lossless:
        if sample_rate == source.sample_rate_hz and not dither:
            verification = "identical_pcm"
        else:
            verification = "identical_transformed_pcm"

    warning = None
    if not source.lossless:
        warning = (
            "Same audio, bigger file."
            if target.lossless
            else "Converting between lossy formats re-encodes the sound, so quality is lost."
        )
    return ConversionAudioPlan(
        target=target,
        source_sample_rate_hz=source.sample_rate_hz,
        sample_rate_hz=sample_rate,
        decoded_sample_rate_hz=48_000 if target is ConversionTarget.OPUS else sample_rate,
        channels=source.channels,
        pcm_sample_bits=sample_bits,
        encoded_sample_bits=encoded_bits,
        dither=dither,
        verification=verification,
        quality=quality,
        bitrate_kbps=bitrate,
        mp3_preset=mp3_preset,
        warning=warning,
        playback_note=(
            "Opus always works at 48 kHz. That adds no detail to the sound."
            if target is ConversionTarget.OPUS
            else None
        ),
    )


def _encoder_quality(
    options: ConversionOptions,
) -> tuple[int | float | None, int | None, Mp3Preset | None]:
    target = options.target
    quality = options.quality
    bitrate = options.bitrate_kbps
    preset = options.mp3_preset
    if preset is not None and (
        target is not ConversionTarget.MP3 or not isinstance(preset, Mp3Preset)
    ):
        raise ConversionPlanningError("Choose an MP3 preset for the MP3 format.")
    if bitrate is not None:
        if target not in {ConversionTarget.AAC, ConversionTarget.OPUS} or quality is not None:
            raise ConversionPlanningError("Choose a bitrate or a quality value for this format.")
        low, high = (6, 510) if target is ConversionTarget.OPUS else (16, 320)
        if type(bitrate) is not int or not low <= bitrate <= high:
            raise ConversionPlanningError(f"Choose a bitrate from {low} to {high} kbps.")
        return None, bitrate, None
    if target is ConversionTarget.MP3:
        if quality is not None:
            raise ConversionPlanningError("Choose the V0, V2 or CBR 320 MP3 preset.")
        return None, None, preset or Mp3Preset.V2
    if target is ConversionTarget.FLAC:
        if quality is not None and (type(quality) is not int or not 0 <= quality <= 8):
            raise ConversionPlanningError("Choose a FLAC compression level from 0 to 8.")
        return 8 if quality is None else quality, None, None
    if target is ConversionTarget.OPUS and quality is None:
        return None, 128, None
    if target in {ConversionTarget.AAC, ConversionTarget.OGG_VORBIS}:
        min_quality, max_quality = (0.1, 5.0) if target is ConversionTarget.AAC else (-1.0, 10.0)
        if quality is not None and (
            type(quality) not in {int, float}
            or not min_quality <= quality <= max_quality
            or not math.isfinite(quality)
        ):
            raise ConversionPlanningError(
                f"Choose a quality value from {min_quality:g} to {max_quality:g}."
            )
        default = 2 if target is ConversionTarget.AAC else 5
        return default if quality is None else quality, None, None
    if quality is not None:
        raise ConversionPlanningError("This format takes sample caps without a quality value.")
    return None, None, None


def _encoder_sample_rate(
    source_rate: int, options: ConversionOptions, mp3_preset: Mp3Preset | None
) -> int:
    cap = options.sample_rate_cap_hz
    if cap is not None and (type(cap) is not int or cap < 1):
        raise ConversionPlanningError("The sample rate cap must be a positive number of Hz.")
    maximum = source_rate if cap is None else min(source_rate, cap)
    supported: tuple[int, ...] | None = None
    if options.target is ConversionTarget.MP3:
        supported = _MP3_RATES[-3:] if mp3_preset is Mp3Preset.CBR_320 else _MP3_RATES
    elif options.target is ConversionTarget.AAC:
        supported = _AAC_RATES
    elif options.target is ConversionTarget.OPUS:
        supported = _OPUS_RATES
    if supported is None or maximum in supported:
        return maximum
    if options.target is ConversionTarget.OPUS:
        # 0.9.9: the next higher rate, for 44.1 kHz too. The next lower one, 24 kHz, cut off
        # everything above 12 kHz.
        return next((rate for rate in supported if rate >= maximum), supported[-1])
    if cap is not None:
        rate = max((rate for rate in supported if rate <= maximum), default=0)
        if rate:
            return rate
    raise ConversionPlanningError(
        f"{options.target.value.upper()} has no supported sample rate for this source and choice."
    )


def _pcm_precision(source_bits: int | None, options: ConversionOptions) -> int | None:
    cap = options.sample_bits_cap
    if source_bits is None:
        return min(24, cap) if cap is not None else (24 if options.target.lossless else None)
    return min(source_bits, cap) if cap is not None else source_bits


def _encoded_precision(target: ConversionTarget, pcm_bits: int | None) -> int | None:
    if not target.lossless or pcm_bits is None:
        return None
    # The FLAC and ALAC encoders used here carry integer PCM in 16 or 24 bits. Expanding a
    # narrower signal to the next representation preserves every bit of the source audio.
    widths = (
        (16, 24) if target in {ConversionTarget.FLAC, ConversionTarget.ALAC} else (8, 16, 24, 32)
    )
    for width in widths:
        if pcm_bits <= width:
            return width
    raise ConversionPlanningError(
        f"{target.value.upper()} cannot keep this PCM precision. Choose a lower sample depth cap."
    )
