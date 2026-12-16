"""Conservative origin verdicts from measured spectral and sample facts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from beatneat.domain.audio_quality import (
    LOSSLESS_FULL_BAND_SHARE,
    QualityProfile,
    effective_sample_rate,
    transcode_assessment,
)

type OriginVerdict = Literal[
    "genuine_lossless", "probably_lossy_origin", "upsampled", "padded_bit_depth", "uncertain"
]
type Confidence = Literal["high", "moderate", "low"]

ORIGIN_LABELS: Final[dict[OriginVerdict, str]] = {
    "genuine_lossless": "Genuine lossless",
    "probably_lossy_origin": "Probably lossy origin",
    "upsampled": "Upsampled",
    "padded_bit_depth": "Padded bit depth",
    "uncertain": "Uncertain",
}


@dataclass(frozen=True, slots=True)
class OriginAssessment:
    verdict: OriginVerdict
    confidence: Confidence
    cutoff_hz: float | None
    evidence: str


def assess_origin(profile: QualityProfile, sensitivity: str) -> OriginAssessment:
    """Judge an audio quality measurement under the existing transcode sensitivity."""
    header, decoded = profile.header, profile.decoded
    cutoff = None if decoded is None else decoded.cutoff_hz
    if (
        decoded is None
        or header.drm
        or decoded.seconds < 3
        or decoded.decode_errors
        or decoded.md5_ok is False
        or decoded.rms_dbfs is None
        or decoded.rms_dbfs < -55
    ):
        return OriginAssessment("uncertain", "low", cutoff, "There is too little usable audio.")
    transcode = transcode_assessment(header, decoded, sensitivity)
    if transcode is not None and transcode.suspected:
        return OriginAssessment(
            "probably_lossy_origin",
            "moderate",
            cutoff,
            "A sharp cutoff lies well below the band expected for the format and bit rate.",
        )
    rate = header.sample_rate
    effective_rate = effective_sample_rate(header, decoded)
    if (
        header.lossless
        and rate is not None
        and effective_rate is not None
        and effective_rate < rate
        and cutoff is not None
        and cutoff >= 20_000
        and decoded.sharp_cutoff
    ):
        return OriginAssessment(
            "upsampled",
            "moderate",
            cutoff,
            f"The sharp cutoff is consistent with {effective_rate:,} Hz in a {rate:,} Hz file.",
        )
    bits = header.bits_per_sample
    if (
        header.lossless
        and bits is not None
        and decoded.effective_bits is not None
        and 0 < decoded.effective_bits <= bits - 4
    ):
        return OriginAssessment(
            "padded_bit_depth",
            "high",
            cutoff,
            f"The samples use {decoded.effective_bits} of the {bits} stored bits.",
        )
    if (
        header.lossless
        and rate is not None
        and cutoff is not None
        and cutoff >= rate / 2 * LOSSLESS_FULL_BAND_SHARE
        and bits is not None
        and decoded.effective_bits is not None
        and decoded.effective_bits >= bits - 1
    ):
        return OriginAssessment(
            "genuine_lossless",
            "moderate",
            cutoff,
            "The measured frequency band and sample depth fit the stored lossless format.",
        )
    return OriginAssessment(
        "uncertain", "low", cutoff, "The measured audio does not establish a reliable origin."
    )
