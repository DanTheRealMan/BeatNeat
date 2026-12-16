"""Verification requirements for decoded source/reference PCM and staged conversion output."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Final

from beatneat.audio.decoded_audio import DecodedAudio
from beatneat.audio.lossless_codec import AudioStreamFacts
from beatneat.audio.mp2_conversion import DURATION_TOLERANCE_SECONDS
from beatneat.domain.chromaprint import (
    CONTAINMENT_MIN_ITEMS,
    CONTAINMENT_MIN_VARIETY,
    MATCH_BIT_ERROR_RATE,
    SECONDS_PER_ITEM,
    decompress_fingerprint,
    fingerprint_bit_error_rate,
)
from beatneat.domain.format_conversion import (
    ConversionAudioPlan,
    ConversionTarget,
    ConversionVerification,
)

_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_ENCODER_DELAY_ITEMS: Final = 2
# Chromaprint's FFT windows need audio on either side of the items they report. Leave room
# for this fixed edge effect while refusing a prefix fingerprint of a longer complete decode.
_FINGERPRINT_EDGE_SECONDS: Final = 3.5
_CONTAINERS: Final = {
    ConversionTarget.FLAC: "flac",
    ConversionTarget.ALAC: "mov",
    ConversionTarget.WAV: "wav",
    ConversionTarget.AIFF: "aiff",
    ConversionTarget.MP3: "mp3",
    ConversionTarget.AAC: "mov",
    ConversionTarget.OPUS: "ogg",
    ConversionTarget.OGG_VORBIS: "ogg",
}
_CODECS: Final = {
    ConversionTarget.FLAC: "flac",
    ConversionTarget.ALAC: "alac",
    ConversionTarget.MP3: "mp3",
    ConversionTarget.AAC: "aac",
    ConversionTarget.OPUS: "opus",
    ConversionTarget.OGG_VORBIS: "vorbis",
}


class ConversionVerificationError(RuntimeError):
    """The stage failed verification and cannot be promoted."""


@dataclass(frozen=True, slots=True)
class ConversionAudioVerification:
    """Evidence of a clean decode and either PCM identity or duration and fingerprint parity."""

    method: ConversionVerification
    source_frames: int
    output_frames: int
    output_pcm_sha256: str
    duration_difference_seconds: float
    fingerprint_bit_error_rate: float | None = None
    output_true_peak_dbtp: float | None = None


def verified_leveling_peak_dbtp(peak: float) -> float:
    """Require a stage's reported peak to fit the ceiling even at the rounding limit."""

    if not math.isfinite(peak) or peak < 0:
        raise ConversionVerificationError("The staged audio's true peak could not be measured.")
    # The R128 metadata reports linear peaks to three decimal places.
    upper_bound = 20 * math.log10(math.nextafter(peak + 0.0005, math.inf))
    if upper_bound > -1:
        raise ConversionVerificationError("The staged audio's true peak is above -1 dBTP.")
    return upper_bound


def verify_converted_audio(
    plan: ConversionAudioPlan,
    output_probe: AudioStreamFacts,
    source_pcm: DecodedAudio,
    output_pcm: DecodedAudio,
    *,
    source_fingerprint: str | None = None,
    output_fingerprint: str | None = None,
) -> ConversionAudioVerification:
    """Reject a stage whose actual stream or complete decode does not fit the preview.

    The transaction obtains these facts from stable input and staged output. For transformed
    lossless audio it supplies the independent requested-format PCM reference as ``source_pcm``.
    All other cases use a complete, unfiltered source decode. Both are normalized to s32le.
    """

    _require_target_shape(plan, output_probe)
    reference_rate = (
        plan.sample_rate_hz
        if plan.verification == "identical_transformed_pcm"
        else plan.source_sample_rate_hz
    )
    _require_clean_pcm(source_pcm, reference_rate, plan.channels)
    _require_clean_pcm(output_pcm, plan.decoded_sample_rate_hz, plan.channels)
    difference = abs(source_pcm.seconds - output_pcm.seconds)
    fingerprint_error = None
    if plan.verification == "duration_and_fingerprint":
        # AAC stores whole 1024-sample packets. Allow at most one final packet when the
        # container cannot signal the last partial packet, including at low source rates.
        tolerance = DURATION_TOLERANCE_SECONDS
        if plan.target is ConversionTarget.AAC:
            tolerance = max(tolerance, 1024 / plan.decoded_sample_rate_hz)
        if difference > tolerance:
            raise ConversionVerificationError(
                "The converted audio has a different decoded duration."
            )
        fingerprint_error = _matching_fingerprint_error(
            source_fingerprint, output_fingerprint, source_pcm.seconds, output_pcm.seconds
        )
    elif output_pcm.sha256 != source_pcm.sha256 or output_pcm.byte_count != source_pcm.byte_count:
        raise ConversionVerificationError("The decoded PCM does not match its exact reference.")
    return ConversionAudioVerification(
        method=plan.verification,
        source_frames=source_pcm.sample_frames,
        output_frames=output_pcm.sample_frames,
        output_pcm_sha256=output_pcm.sha256,
        duration_difference_seconds=difference,
        fingerprint_bit_error_rate=fingerprint_error,
    )


def _require_target_shape(plan: ConversionAudioPlan, probe: AudioStreamFacts) -> None:
    expected_depth = plan.encoded_sample_bits
    codec = _CODECS.get(plan.target)
    if plan.target in {ConversionTarget.WAV, ConversionTarget.AIFF}:
        if expected_depth == 8:
            codec = "pcm_u8" if plan.target is ConversionTarget.WAV else "pcm_s8"
        else:
            endian = "le" if plan.target is ConversionTarget.WAV else "be"
            codec = f"pcm_s{expected_depth}{endian}"
    if probe.codec_name != codec or _CONTAINERS[plan.target] not in (probe.format_name or "").split(
        ","
    ):
        raise ConversionVerificationError("The staged file uses a different audio format.")
    if probe.sample_rate != plan.decoded_sample_rate_hz or probe.channels != plan.channels:
        raise ConversionVerificationError(
            "The staged file has a different sample rate or channels."
        )
    if expected_depth is not None and probe.bits_per_sample != expected_depth:
        raise ConversionVerificationError("The staged file has a different PCM depth.")


def _require_clean_pcm(pcm: DecodedAudio, rate: int, channels: int) -> None:
    if rate < 1 or channels < 1 or pcm.sample_rate != rate or pcm.channels != channels:
        raise ConversionVerificationError("The decoded sample rate or channels do not match.")
    if (
        not pcm.clean
        or pcm.sample_bytes != 4
        or pcm.byte_count % (4 * channels)
        or _SHA256.fullmatch(pcm.sha256) is None
    ):
        raise ConversionVerificationError("The full PCM decode could not be verified.")


def _matching_fingerprint_error(
    source: str | None, output: str | None, source_seconds: float, output_seconds: float
) -> float:
    first = decompress_fingerprint(source) if source else None
    second = decompress_fingerprint(output) if output else None
    if first is None or second is None or first.algorithm != second.algorithm:
        raise ConversionVerificationError("A matching acoustic fingerprint could not be verified.")
    first_count, second_count = len(first.items), len(second.items)
    if first_count < _covered_items(source_seconds) or second_count < _covered_items(
        output_seconds
    ):
        raise ConversionVerificationError("The fingerprints must cover the whole decoded duration.")
    minimum = min(first_count, second_count)
    if (
        minimum < CONTAINMENT_MIN_ITEMS
        or abs(first_count - second_count) > _ENCODER_DELAY_ITEMS
        or len(set(first.items)) < first_count * CONTAINMENT_MIN_VARIETY
        or len(set(second.items)) < second_count * CONTAINMENT_MIN_VARIETY
    ):
        raise ConversionVerificationError("The acoustic fingerprints cannot prove a full match.")
    comparison = fingerprint_bit_error_rate(
        first.items,
        second.items,
        max_offset=_ENCODER_DELAY_ITEMS,
        min_overlap=max(CONTAINMENT_MIN_ITEMS, minimum - _ENCODER_DELAY_ITEMS),
    )
    if comparison is None or comparison.bit_error_rate > MATCH_BIT_ERROR_RATE:
        raise ConversionVerificationError("The converted audio has a different fingerprint.")
    return comparison.bit_error_rate


def _covered_items(seconds: float) -> int:
    return math.floor(max(0.0, seconds - _FINGERPRINT_EDGE_SECONDS) / SECONDS_PER_ITEM)
