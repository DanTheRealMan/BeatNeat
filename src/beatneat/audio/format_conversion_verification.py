"""Verification requirements for decoded source/reference PCM and staged conversion output."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from beatneat.audio.channel_proof import MP3_LEAD_BELOW_HZ, MP3_LEAD_SAMPLES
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
    ConversionPlanningError,
    ConversionTarget,
    ConversionVerification,
)
from beatneat.domain.sound_plan import resampled_length

_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_ENCODER_DELAY_ITEMS: Final = 2
# Chromaprint's FFT windows need audio on either side of the items they report. Leave room
# for this fixed edge effect while refusing a prefix fingerprint of a longer complete decode.
_FINGERPRINT_EDGE_SECONDS: Final = 3.5
_ANOTHER_LENGTH: Final = "The converted audio has a different decoded duration."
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
# How many samples a lossy file may have fewer or more than its song. An encoder fills its last
# packet up, and not every file can say where in it the song ends. FFmpeg's own decoder keeps the
# last 24 samples of an Opus file for speech to itself, half a thousandth of a second.
_ENDS: Final = {
    ConversionTarget.AAC: (0, 1_024),
    ConversionTarget.MP3: (0, 47),
    ConversionTarget.OPUS: (24, 0),
}
# FFmpeg 4.4 plays an Ogg file up to the end of its last packet, although the file says where the
# song ends. An M4A file it wrote says its length in thousandths of a second.
_LAST_PACKET: Final = 1_024
_THOUSANDTHS: Final = 1_000
# A WAV or AIFF file says its size in 32 bits. Its tags and its cover need some room as well.
_LARGEST_BYTES: Final = 2**32 - 2**24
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


class NoFingerprintProofError(ConversionVerificationError):
    """The fingerprints can't tell: a very short or very even song, or one that was not read
    to its end."""


NO_PROOF: Final = (
    "The song is too short or too even to prove the new file at this quality. Choose a higher one."
)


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
    song: DecodedAudio | None = None,
    same_wave: Callable[[], bool] | None = None,
) -> ConversionAudioVerification:
    """Reject a stage whose actual stream or complete decode does not fit the preview.

    The transaction obtains these facts from stable input and staged output. For transformed
    audio it supplies the independent PCM of what went into the encoder as ``source_pcm``.
    All other cases use a complete, unfiltered source decode. Both are normalized to s32le.
    ``song`` is that unfiltered decode: a broken filter cuts the reference and the stage alike.
    ``same_wave`` compares the waves. It decides where a fingerprint can't: for a song under about
    3 seconds, a steady tone or a few clicks.
    """

    require_target_shape(plan, output_probe)
    transformed = plan.verification == "identical_transformed_pcm" or (
        plan.verification == "duration_and_fingerprint"
        and source_pcm.sample_rate == plan.sample_rate_hz
    )
    reference_rate = plan.sample_rate_hz if transformed else plan.source_sample_rate_hz
    _require_clean_pcm(source_pcm, reference_rate, plan.channels)
    _require_clean_pcm(output_pcm, plan.decoded_sample_rate_hz, plan.channels)
    difference = abs(source_pcm.seconds - output_pcm.seconds)
    if song is not None:
        _require_clean_pcm(song, plan.source_sample_rate_hz, plan.channels)
        difference = max(difference, abs(song.seconds - output_pcm.seconds))
    # AAC stores whole 1024-sample packets. Allow at most one final packet when the
    # container cannot signal the last partial packet, including at low source rates.
    tolerance = DURATION_TOLERANCE_SECONDS
    if plan.target.lossless and song is not None:
        tolerance = 2 / plan.decoded_sample_rate_hz
    if plan.target is ConversionTarget.AAC:
        tolerance = max(tolerance, 1024 / plan.decoded_sample_rate_hz)
    if plan.target is ConversionTarget.MP3 and plan.decoded_sample_rate_hz < MP3_LEAD_BELOW_HZ:
        tolerance += MP3_LEAD_SAMPLES / plan.decoded_sample_rate_hz
    fingerprint_error = None
    if plan.verification == "duration_and_fingerprint":
        if difference > tolerance:
            raise ConversionVerificationError(_ANOTHER_LENGTH)
        if says_enough(source_fingerprint, source_pcm.seconds) and says_enough(
            output_fingerprint, output_pcm.seconds
        ):
            fingerprint_error = _matching_fingerprint_error(source_fingerprint, output_fingerprint)
        elif same_wave is None or not same_wave():
            raise ConversionVerificationError(TOO_SHORT_OR_STEADY)
    elif output_pcm.sha256 != source_pcm.sha256 or output_pcm.byte_count != source_pcm.byte_count:
        raise ConversionVerificationError("The decoded PCM does not match its exact reference.")
    elif difference > tolerance:
        raise ConversionVerificationError(_ANOTHER_LENGTH)
    return ConversionAudioVerification(
        method=plan.verification,
        source_frames=(song or source_pcm).sample_frames,
        output_frames=output_pcm.sample_frames,
        output_pcm_sha256=output_pcm.sha256,
        duration_difference_seconds=difference,
        fingerprint_bit_error_rate=fingerprint_error,
    )


def has_length_of(
    plan: ConversionAudioPlan,
    samples: int,
    sample_rate_hz: int,
    found: int,
    said_seconds: float | None = None,
) -> bool:
    """Whether a new file with ``found`` samples is as long as the song that went into it.

    ``said_seconds`` is the length the file itself says. An older FFmpeg needs it."""

    rate = plan.decoded_sample_rate_hz
    expected = resampled_length(samples, sample_rate_hz, rate)
    found -= run_in_of(plan, expected, found)
    fewer, more = _ENDS.get(plan.target, (0, 0))
    said = said_seconds or 0.0
    if plan.target is ConversionTarget.OGG_VORBIS and round(said * rate) == expected:
        more = _LAST_PACKET
    whole = abs(said * _THOUSANDTHS - round(said * _THOUSANDTHS)) < 1e-3
    if plan.target is ConversionTarget.AAC and whole and said * rate >= expected:
        fewer = rate // (2 * _THOUSANDTHS)
    return expected - fewer <= found <= expected + more


def run_ins(plan: ConversionAudioPlan) -> tuple[int, ...]:
    """How many samples of silence a new file may have before the song."""

    low = plan.decoded_sample_rate_hz < MP3_LEAD_BELOW_HZ
    return (0, MP3_LEAD_SAMPLES) if low and plan.target is ConversionTarget.MP3 else (0,)


def run_in_of(plan: ConversionAudioPlan, expected: float, found: int) -> int:
    """Which of :func:`run_ins` a new file of ``found`` samples has. Only its length tells.

    Whoever compares its sound takes so many samples off at the start."""

    return next((lead for lead in run_ins(plan)[1:] if found - expected >= lead - 1), 0)


def refuse_too_large(plan: ConversionAudioPlan, samples: float) -> None:
    """Refuse a song that a WAV or AIFF file can't hold, before hours of it are written."""

    if plan.target in {ConversionTarget.WAV, ConversionTarget.AIFF} and (
        samples * plan.channels * (plan.encoded_sample_bits or 0) / 8 > _LARGEST_BYTES
    ):
        raise ConversionPlanningError(
            f"The new file would be larger than 4 GB, which {plan.target.value.upper()} files "
            "can't be. Choose FLAC."
        )


def require_target_shape(plan: ConversionAudioPlan, probe: AudioStreamFacts) -> None:
    """Refuse a stage that has another format, rate, depth or number of channels than planned."""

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
    # Simple mono and stereo PCM headers can omit the standard speaker mask.
    implied = {1: "mono", 2: "stereo"}.get(plan.channels)
    if plan.channel_layout and (probe.channel_layout or implied) != plan.channel_layout:
        raise ConversionVerificationError("The new file changed the speaker positions.")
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


TOO_SHORT_OR_STEADY: Final = (
    "This song is too short or too steady to check its new file, so it stays as it is."
)


def says_enough(fingerprint: str | None, seconds: float) -> bool:
    """Whether a fingerprint covers so much decoded sound and is distinct enough to prove it."""

    print_ = decompress_fingerprint(fingerprint) if fingerprint else None
    return (
        print_ is not None
        and len(print_.items) >= max(CONTAINMENT_MIN_ITEMS, _covered_items(seconds))
        and len(set(print_.items)) >= len(print_.items) * CONTAINMENT_MIN_VARIETY
    )


def matching_fingerprint_error(
    source: str | None, output: str | None, source_seconds: float, output_seconds: float
) -> float:
    """The Sound workshop can use its sample comparison when fingerprints are inconclusive."""
    if not (says_enough(source, source_seconds) and says_enough(output, output_seconds)):
        raise NoFingerprintProofError(TOO_SHORT_OR_STEADY)
    return _matching_fingerprint_error(source, output)


def _matching_fingerprint_error(source: str | None, output: str | None) -> float:
    first = decompress_fingerprint(source) if source else None
    second = decompress_fingerprint(output) if output else None
    if first is None or second is None or first.algorithm != second.algorithm:
        raise NoFingerprintProofError("A matching acoustic fingerprint could not be verified.")
    first_count, second_count = len(first.items), len(second.items)
    minimum = min(first_count, second_count)
    if abs(first_count - second_count) > _ENCODER_DELAY_ITEMS:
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


def loses_its_fingerprint(source: str | None, output: str | None) -> bool:
    """Whether a song can be told by its fingerprint and the new file can't: silence and an even
    tone have the same item all the time."""

    first = decompress_fingerprint(source) if source else None
    second = decompress_fingerprint(output) if output else None
    if first is None or len(first.items) < CONTAINMENT_MIN_ITEMS:
        return False
    various = len(set(first.items)) / len(first.items)
    if various < CONTAINMENT_MIN_VARIETY:
        return False
    # An encoder may take a little of the variety away.
    return second is None or len(set(second.items)) < len(second.items) * various / 2


def _covered_items(seconds: float) -> int:
    return math.floor(max(0.0, seconds - _FINGERPRINT_EDGE_SECONDS) / SECONDS_PER_ITEM)
