"""Pure encoder and verification decisions for the format conversion planner."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any, Final, Literal

DAMAGED_SONG = "This file is damaged. Try Repair files first."
CONVERSION_IO_ERROR = (
    "BeatNeat could not read or write the file. Check the folder permissions and free space."
)


_QUOTED = r"""(?:'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")"""
# What Python writes for an error of the system, as a part of a longer text.
_SYSTEM_ERROR: Final = re.compile(
    r"\[(?:WinError|Errno) -?\d+\] ."
    rf"""(?:[^'":]*: {_QUOTED}(?: -> {_QUOTED})?|[^'"]*?(?= [A-Z]|$))"""
)


def left_as_changed(answer: Mapping[str, Any]) -> bool:
    """0.9.10: whether an Undo ended a stopped write without the original at its place: another
    program had saved or replaced the song meanwhile, so that file stays."""

    outcome = answer.get("outcome")
    return (
        answer.get("state") == "FAILED"
        and isinstance(outcome, Mapping)
        and outcome.get("settlement") == "changed"
    )


def conversion_error(error: BaseException | str) -> str:
    """The error in plain words. The row of a write that waits also says where the original and the
    new file are: those sentences stay, also when they name a hidden copy."""

    if isinstance(error, OSError):
        return CONVERSION_IO_ERROR
    message = _SYSTEM_ERROR.sub(CONVERSION_IO_ERROR, str(error))
    rest = re.sub(r'"[^"]*"', "", message)
    if any(part in rest for part in ("[WinError", "[Errno", ".convert-")):
        return CONVERSION_IO_ERROR
    return message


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


def ordinary_layout(target: ConversionTarget, speakers: tuple[str, ...]) -> str | None:
    """The explicit output mask when the encoder must relabel unusual mono or stereo."""
    if target in {
        ConversionTarget.ALAC,
        ConversionTarget.MP3,
        ConversionTarget.AAC,
        ConversionTarget.OPUS,
    }:
        return {1: "mono", 2: "stereo"}.get(len(speakers))
    return None


class Mp3Preset(StrEnum):
    V0 = "v0"
    V2 = "v2"
    CBR_320 = "cbr_320"


type ConversionVerification = Literal[
    "identical_pcm", "identical_transformed_pcm", "duration_and_fingerprint"
]
type ConversionLoss = Literal["", "reduced", "lossy", "lossy_again"]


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
    # The loudspeakers the channels belong to, such as FL and FR, in their order. Empty: ordinary
    # mono or stereo, or the file doesn't say it.
    speakers: tuple[str, ...] = ()
    channel_layout: str | None = None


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
    channel_layout: str | None = None
    # 0.9.10: 0 or less. So much quieter is the lossless file of a lossy song with peaks above
    # full scale made, because it would clip otherwise.
    headroom_db: float = 0.0

    @property
    def verification_description(self) -> str:
        if self.verification == "identical_pcm":
            return "Exact copy of the source audio."
        if self.verification == "identical_transformed_pcm":
            return (
                f"Exact copy of the {self.pcm_sample_bits}-bit/"
                f"{self.sample_rate_hz / 1_000:g} kHz version."
            )
        return "Matching audio length and sound."

    @property
    def from_lossy(self) -> bool:
        """The source is a lossy file: only such a one has a warning."""

        return self.warning is not None

    @property
    def quality_loss(self) -> ConversionLoss:
        """What the new file lacks for good (0.9.10); "" when it holds the same sound."""

        if not self.target.lossless:
            return "lossy_again" if self.from_lossy else "lossy"
        smaller = self.dither or self.sample_rate_hz != self.source_sample_rate_hz
        return "reduced" if smaller else ""

    @property
    def quality_note(self) -> str:
        """:attr:`quality_loss` as a sentence."""

        rate = f"{self.sample_rate_hz / 1_000:g} kHz"
        note = {
            "": self.warning or "The new file holds the same sound.",
            "reduced": f"The sound is reduced to {self.pcm_sample_bits}-bit/{rate} for good.",
            "lossy": f"{self.target.value.upper()} is lossy, so quality is lost for good.",
            "lossy_again": "The file is lossy already. Converting it again loses more quality for "
            "good.",
        }[self.quality_loss]
        if self.headroom_db:
            note = f"{note} {-self.headroom_db:.1f} dB quieter, so it doesn't clip."
        return note


_MP3_RATES: Final = (8_000, 11_025, 12_000, 16_000, 22_050, 24_000, 32_000, 44_100, 48_000)
_AAC_RATES: Final = (7_350, *_MP3_RATES, 64_000, 88_200, 96_000)
_OPUS_RATES: Final = (8_000, 12_000, 16_000, 24_000, 48_000)
# The encoder refuses more, so a mono song gets this where a stereo one gets up to 510.
OPUS_KBPS_A_CHANNEL: Final = 256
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
    layout = source.channel_layout
    # The Vorbis mapping (also Opus family 1) assigns one speaker order per count.
    if (
        (
            target in {ConversionTarget.OPUS, ConversionTarget.OGG_VORBIS}
            and layout
            and source.channels > 2
            and layout not in {"3.0", "quad", "5.0", "5.1", "6.1", "7.1"}
        )
        or (target is ConversionTarget.AAC and layout == "7.1(wide)")
        or (target is ConversionTarget.ALAC and layout == "7.1")
        or (target is ConversionTarget.AIFF and (layout == "5.1" or source.channels in {16, 24}))
    ):
        raise ConversionPlanningError(
            "This format cannot keep the speaker positions. Try WAV instead."
        )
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
    if target is ConversionTarget.OPUS and bitrate is not None:
        bitrate = min(bitrate, OPUS_KBPS_A_CHANNEL * source.channels)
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
    if target.lossless:
        # A lossy song is decoded and stored: also there, every sample can be compared.
        if source.lossless and sample_rate == source.sample_rate_hz and not dither:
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
        channel_layout=ordinary_layout(target, source.speakers) or layout,
        pcm_sample_bits=sample_bits,
        encoded_sample_bits=encoded_bits,
        dither=dither,
        verification=verification,
        quality=quality,
        bitrate_kbps=bitrate,
        mp3_preset=mp3_preset,
        warning=warning,
        playback_note=(
            "The cap limits the Opus encoder. Players decode Opus at 48 kHz."
            if target is ConversionTarget.OPUS and options.sample_rate_cap_hz is not None
            else "Opus always works at 48 kHz. That adds no detail to the sound."
            if target is ConversionTarget.OPUS
            else None
        ),
    )


def plan_saved_audio(
    source: ConversionSourceAudio,
    options: ConversionOptions,
    *,
    channels: int | None = None,
    lossy_source_bits: int = 16,
    raise_rate_to_hz: int | None = None,
) -> ConversionAudioPlan:
    """The format of a new file of the Sound workshop.

    ``channels``: the most it may have, for mono or stereo. ``lossy_source_bits``: the most bits
    of a lossless file made from a lossy song. ``raise_rate_to_hz``: a higher sample rate, which
    only the person asks for; a song that has it already keeps its own.

    A song at 96 kHz becomes an MP3 at 48 kHz, the most that an MP3 can have. Half or a quarter
    of the song's own rate comes first, so 88.2 kHz becomes 44.1."""

    if channels is not None and channels < source.channels:
        # Only a requested downmix changes the expected layout for the output proof.
        source = replace(
            source,
            channels=channels,
            speakers=(),
            channel_layout={1: "mono", 2: "stereo"}.get(channels),
        )
    most = _MAX_CHANNELS[options.target]
    if type(source.channels) is int and source.channels > most:
        name = options.target.value.upper()
        raise ConversionPlanningError(
            f"{name} holds {most} channels and this song has {source.channels}. "
            "Add “Mono or stereo”."
        )
    highest = {ConversionTarget.MP3: _MP3_RATES[-1], ConversionTarget.AAC: _AAC_RATES[-1]}.get(
        options.target
    )
    rate = source.sample_rate_hz
    if highest is not None and options.sample_rate_cap_hz is None and rate > highest:
        parts = (rate // part for part in (2, 4) if rate % part == 0)
        whole = (part for part in parts if part in _AAC_RATES and part <= highest)
        options = replace(options, sample_rate_cap_hz=next(whole, highest))
    if options.target.lossless and not source.lossless:
        bits = min(options.sample_bits_cap or lossy_source_bits, lossy_source_bits)
        options = replace(options, sample_bits_cap=bits)
    plan = plan_conversion_audio(source, options)
    if raise_rate_to_hz is None or raise_rate_to_hz <= plan.sample_rate_hz:
        return plan
    if not options.target.lossless:
        raise ConversionPlanningError("Only a lossless format can take a higher sample rate.")
    return replace(
        plan,
        sample_rate_hz=raise_rate_to_hz,
        decoded_sample_rate_hz=raise_rate_to_hz,
        verification=(
            "identical_transformed_pcm" if source.lossless else "duration_and_fingerprint"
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
    if options.target is ConversionTarget.OPUS and (cap is None or cap >= 48_000):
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
