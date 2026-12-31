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


# Stored in the Library's unresolved_reason. A later write can update the file
# facts without settling whether the recording is still the one reviewed.
RECORDING_CHECK_PENDING = "The file changed outside BeatNeat since approval. Check the recording."
RECORDING_LENGTH_RETAINED = (
    "The file changed outside BeatNeat since approval. "
    "Its length is unchanged. Check the recording."
)
_LISTEN = "Listen to it and approve it again."
RECORDING_UNKNOWN = (
    "This file changed outside BeatNeat after you approved it, and its sound can't be compared. "
    + _LISTEN
)
RECORDING_DIFFERENT = "This file sounds different from the one you approved. " + _LISTEN
# A cover or Rename may also follow an outside edit before the first approval.
LOOKING_UP = "Being looked up again"
PROPOSAL_CHECK_PENDING = (
    "The file changed outside BeatNeat after this proposal. Check the recording."
)
PROPOSAL_LENGTH_RETAINED = (
    "The file changed outside BeatNeat after this proposal. "
    "Its length is unchanged. Check the recording."
)
_CHECK_PROPOSAL = "Listen to it before approving this proposal."
_PROPOSAL_UNKNOWN = (
    "The file changed outside BeatNeat and its sound can't be compared. " + _CHECK_PROPOSAL
)
_PROPOSAL_DIFFERENT = (
    "This file sounds different from the one this proposal describes. " + _CHECK_PROPOSAL
)
# A Full Auto hold is still a pending check. Preserve the same length evidence
# for a later manual preview, and remember that the listener was already told.
_SAME_LENGTH = " Its length is unchanged."
_PROPOSAL_HOLDS = (_PROPOSAL_UNKNOWN, _PROPOSAL_DIFFERENT)
RECORDING_HOLDS = (RECORDING_UNKNOWN, RECORDING_DIFFERENT, *_PROPOSAL_HOLDS)
RECORDING_RETAINED = (
    RECORDING_LENGTH_RETAINED,
    PROPOSAL_LENGTH_RETAINED,
    *(s + _SAME_LENGTH for s in RECORDING_HOLDS),
)
RECORDING_CHECK_REASONS = (
    LOOKING_UP,
    RECORDING_CHECK_PENDING,
    PROPOSAL_CHECK_PENDING,
    *RECORDING_RETAINED,
    *RECORDING_HOLDS,
)
PROPOSAL_CHECK_REASONS = (
    LOOKING_UP,
    PROPOSAL_CHECK_PENDING,
    PROPOSAL_LENGTH_RETAINED,
    *_PROPOSAL_HOLDS,
    *(s + _SAME_LENGTH for s in _PROPOSAL_HOLDS),
)


def recording_messages(reason: str | None) -> tuple[str, str]:
    """The inconclusive and different outcomes for this comparison."""
    if reason in PROPOSAL_CHECK_REASONS:
        return _PROPOSAL_HOLDS
    return RECORDING_UNKNOWN, RECORDING_DIFFERENT


def recording_hold(message: str, previous: str | None) -> str:
    return message + _SAME_LENGTH if previous in RECORDING_RETAINED else message


def recording_check_after_write(
    previous: str | None, *, approved: bool, changed: bool, retained: bool
) -> str:
    """Keep one warning through audio-preserving writes until the source changes again."""
    if not changed:
        for message in recording_messages(previous):
            if previous == recording_hold(message, previous):
                return message + _SAME_LENGTH if retained else message
    if previous in PROPOSAL_CHECK_REASONS or (
        not approved and previous not in RECORDING_CHECK_REASONS
    ):
        return PROPOSAL_LENGTH_RETAINED if retained else PROPOSAL_CHECK_PENDING
    return RECORDING_LENGTH_RETAINED if retained else RECORDING_CHECK_PENDING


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
