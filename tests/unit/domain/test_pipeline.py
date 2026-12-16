"""Explicit identification pipeline state behavior."""

import pytest

from beatneat.domain.pipeline import (
    ConfidenceBand,
    FingerprintState,
    IdentificationState,
    MetadataState,
    PipelineState,
    ProviderLookupState,
    ReviewState,
    confidence_band_for,
    release_confidence_band_for,
)


def test_inspected_file_defaults_do_not_claim_fingerprint_or_identification() -> None:
    """Reading tags is visibly distinct from fingerprinting and identification."""
    state = PipelineState.inspected()

    assert state.metadata is MetadataState.READ
    assert state.fingerprint is FingerprintState.NOT_STARTED
    assert state.provider_lookup is ProviderLookupState.NOT_STARTED
    assert state.identification is IdentificationState.NOT_STARTED
    assert state.review is ReviewState.NOT_READY
    assert state.confidence_score is None
    assert state.confidence_band is ConfidenceBand.UNMATCHED


def test_provider_lookup_states_do_not_claim_identification() -> None:
    state = PipelineState(
        metadata=MetadataState.READ,
        fingerprint=FingerprintState.READY,
        provider_lookup=ProviderLookupState.COMPLETED,
    )

    assert state.provider_lookup is ProviderLookupState.COMPLETED
    assert state.identification is IdentificationState.NOT_STARTED


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.97, ConfidenceBand.CERTAIN),
        (0.95, ConfidenceBand.CERTAIN),
        (0.94, ConfidenceBand.LIKELY),
        (0.80, ConfidenceBand.LIKELY),
        (0.79, ConfidenceBand.REVIEW),
        (0.55, ConfidenceBand.REVIEW),
        (0.54, ConfidenceBand.UNMATCHED),
        (0.0, ConfidenceBand.UNMATCHED),
        (None, ConfidenceBand.UNMATCHED),
    ],
)
def test_confidence_bands_are_explicit_and_conservative(
    score: float | None, expected: ConfidenceBand
) -> None:
    assert confidence_band_for(score) is expected


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0.49, ConfidenceBand.CERTAIN),
        (0.48, ConfidenceBand.CERTAIN),
        (0.47, ConfidenceBand.LIKELY),
        (0.44, ConfidenceBand.LIKELY),
        (0.43, ConfidenceBand.REVIEW),
        (0.33, ConfidenceBand.REVIEW),
        (0.32, ConfidenceBand.UNMATCHED),
        (None, ConfidenceBand.UNMATCHED),
    ],
)
def test_release_confidence_bands_use_release_policy_calibration(
    score: float | None, expected: ConfidenceBand
) -> None:
    assert release_confidence_band_for(score) is expected


@pytest.mark.parametrize("score", [-0.01, 1.01])
def test_confidence_scores_outside_unit_interval_are_rejected(score: float) -> None:
    with pytest.raises(ValueError, match="between 0 and 1"):
        PipelineState(confidence_score=score)
