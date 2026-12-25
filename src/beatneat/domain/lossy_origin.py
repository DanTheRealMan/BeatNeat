"""Conservative origin verdicts from measured spectral and sample facts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from beatneat.domain.audio_quality import (
    LOSSLESS_FULL_BAND_SHARE,
    QualityProfile,
    QualitySettings,
    Transcode,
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


def _usable(profile: QualityProfile) -> bool:
    """Whether enough clean audio was measured to say anything about its origin."""

    decoded = profile.decoded
    return not (
        decoded is None
        or profile.header.drm
        or decoded.seconds < 3
        or decoded.decode_errors
        or decoded.md5_ok is False
        or decoded.rms_dbfs is None
        or decoded.rms_dbfs < -55
    )


def assess_origin(profile: QualityProfile, sensitivity: str) -> OriginAssessment:
    """Judge an audio quality measurement under the existing transcode sensitivity."""
    header, decoded = profile.header, profile.decoded
    cutoff = None if decoded is None else decoded.cutoff_hz
    if decoded is None or not _usable(profile):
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


def cutoffs_decide(settings: QualitySettings) -> bool:
    """Whether a measured cutoff may decide between copies. Not under *Transcode sensitivity*
    Off, nor with the authenticity factor taken out."""

    return settings.transcode_sensitivity != "off" and (
        not settings.detailed or "authenticity" in settings.factors
    )


def early_end(profile: QualityProfile | None, settings: QualitySettings | None) -> Transcode | None:
    """The sharp cutoff at which a lossless file's audio ends early, when there is one.

    A hint and never proof: a decoded MP3 ends like this, and so do many old recordings. So the
    file stays lossless. It never ranks behind a lossy copy for it, and a person decides before
    another copy goes for it. Only an analysed file has one, and only where cutoffs may decide
    (:func:`cutoffs_decide`).
    """

    if settings is None or profile is None or profile.decoded is None:
        return None
    if not profile.header.lossless or not cutoffs_decide(settings):
        return None
    sensitivity = settings.transcode_sensitivity
    if assess_origin(profile, sensitivity).verdict != "probably_lossy_origin":
        return None
    return transcode_assessment(profile.header, profile.decoded, sensitivity)


def resolution_is_real(profile: QualityProfile | None, sensitivity: str) -> bool:
    """Whether a lossless file's bit depth and sample rate were measured to hold real detail.

    A lossy source, a file never analysed and one whose band stops early prove nothing: a decoded
    MP3 or AAC fills 24 bits too. Up to 48 kHz the band has to reach the format's end; above that,
    audio beyond the lower rates' band is the proof.
    """

    if profile is None or profile.decoded is None:
        return False
    header, decoded = profile.header, profile.decoded
    if assess_origin(profile, sensitivity).verdict in {"probably_lossy_origin", "upsampled"}:
        return False
    rate, cutoff = header.sample_rate, decoded.cutoff_hz
    if not _usable(profile) or rate is None or cutoff is None or not decoded.effective_bits:
        return False
    if effective_sample_rate(header, decoded) != rate:
        return False
    return rate > 48_000 or cutoff >= rate / 2 * LOSSLESS_FULL_BAND_SHARE
