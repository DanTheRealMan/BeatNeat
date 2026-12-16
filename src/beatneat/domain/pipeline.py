"""Conservative, explicit state vocabulary for recording identification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class MetadataState(StrEnum):
    """Progress of read-only embedded metadata inspection."""

    PENDING = "pending"
    READING = "reading"
    READ = "read"
    FAILED = "failed"


class FingerprintState(StrEnum):
    """Progress of local Chromaprint fingerprint generation."""

    NOT_STARTED = "not_started"
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    BLOCKED = "blocked"
    FAILED = "failed"
    # 0.7.96 part B: a clip shorter than 3 s, which Chromaprint cannot fingerprint;
    # it carries the source-bound "unavailable" anchor like a failed fingerprint, so research
    # works from its tags, but it is no failure (``fingerprint_too_short``).
    TOO_SHORT = "too_short"


class ProviderLookupState(StrEnum):
    """Progress of external fingerprint and metadata provider queries."""

    NOT_STARTED = "not_started"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    NO_MATCH = "no_match"
    BLOCKED = "blocked"
    FAILED_RETRYABLE = "failed_retryable"
    FAILED_TERMINAL = "failed_terminal"


class IdentificationState(StrEnum):
    """Progress of provider lookup and evidence-based candidate selection."""

    NOT_STARTED = "not_started"
    QUEUED = "queued"
    QUERYING = "querying"
    IDENTIFIED = "identified"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED = "unresolved"
    BLOCKED = "blocked"
    FAILED = "failed"


class ReviewState(StrEnum):
    """Human review lifecycle for a proposed identification."""

    NOT_READY = "not_ready"
    REQUIRED = "required"
    APPROVED = "approved"
    REJECTED = "rejected"


class ConfidenceBand(StrEnum):
    """User-facing confidence category derived from calibrated evidence."""

    CERTAIN = "certain"
    LIKELY = "likely"
    REVIEW = "review"
    UNMATCHED = "unmatched"


def confidence_band_for(score: float | None) -> ConfidenceBand:
    """Map a normalized score to conservative initial confidence bands."""
    if score is None or score < 0.55:
        return ConfidenceBand.UNMATCHED
    if score < 0.80:
        return ConfidenceBand.REVIEW
    if score < 0.95:
        return ConfidenceBand.LIKELY
    return ConfidenceBand.CERTAIN


def release_confidence_band_for(score: float | None) -> ConfidenceBand:
    """Map release-policy scores using the policy's deliberately narrow range.

    Release confidence is calibrated independently from recording identity and is capped near
    0.49. Reusing the recording thresholds therefore mislabeled even independently verified
    original releases as unmatched.
    """

    if score is None or score < 0.33:
        return ConfidenceBand.UNMATCHED
    if score < 0.44:
        return ConfidenceBand.REVIEW
    if score < 0.48:
        return ConfidenceBand.LIKELY
    return ConfidenceBand.CERTAIN


@dataclass(frozen=True, slots=True)
class PipelineState:
    """One file's independently visible metadata and identification stages."""

    metadata: MetadataState = MetadataState.PENDING
    fingerprint: FingerprintState = FingerprintState.NOT_STARTED
    provider_lookup: ProviderLookupState = ProviderLookupState.NOT_STARTED
    identification: IdentificationState = IdentificationState.NOT_STARTED
    review: ReviewState = ReviewState.NOT_READY
    confidence_score: float | None = None
    unresolved_reason: str | None = None

    def __post_init__(self) -> None:
        if self.confidence_score is not None and not 0.0 <= self.confidence_score <= 1.0:
            raise ValueError("Confidence score must be between 0 and 1.")

    @classmethod
    def inspected(cls) -> PipelineState:
        """Return the honest state after tags were read but no identification work ran."""
        return cls(metadata=MetadataState.READ)

    @property
    def confidence_band(self) -> ConfidenceBand:
        """Return the conservative user-facing band for the current score."""
        return confidence_band_for(self.confidence_score)
