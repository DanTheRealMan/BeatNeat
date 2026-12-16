"""Reference-duration anomaly evidence behavior."""

from datetime import UTC, datetime

from beatneat.application.identification_service import (
    _duration_integrity_evidence,
    _duration_materially_conflicts,
    duration_integrity_summary,
)


def test_materially_short_reference_match_is_flagged_for_listening_review() -> None:
    evidence = _duration_integrity_evidence(
        120.0,
        180_000,
        recording_id="12345678-1234-4234-9234-123456789abc",
        retrieved_at=datetime(2026, 8, 2, tzinfo=UTC),
    )

    assert evidence is not None
    assert evidence.kind == "duration_integrity"
    assert not evidence.supports
    assert "60.0 s (33.3%) shorter" in evidence.summary
    assert "Possible truncated or extended audio" in evidence.summary


def test_materially_long_reference_match_is_flagged_but_small_differences_are_not() -> None:
    anomaly = _duration_integrity_evidence(
        225.0,
        180_000,
        recording_id="12345678-1234-4234-9234-123456789abc",
        retrieved_at=datetime(2026, 8, 2, tzinfo=UTC),
    )
    within_tolerance = _duration_integrity_evidence(
        187.0,
        180_000,
        recording_id="12345678-1234-4234-9234-123456789abc",
        retrieved_at=datetime(2026, 8, 2, tzinfo=UTC),
    )

    assert anomaly is not None and "45.0 s (25.0%) longer" in anomaly.summary
    assert within_tolerance is None


def test_one_or_two_second_difference_is_explicitly_no_material_anomaly() -> None:
    for local_seconds in (178.0, 179.0, 181.0, 182.0):
        assert not _duration_materially_conflicts(local_seconds, 180_000)
        summary = duration_integrity_summary(local_seconds, 180.0)
        assert summary.startswith("No material anomaly:")
        assert "within the 14.4 s tolerance" in summary


def test_duration_summary_uses_material_vocabulary_beyond_tolerance() -> None:
    summary = duration_integrity_summary(150.0, 180.0, reference_label="expected")

    assert summary.startswith("Material duration anomaly:")
    assert "difference -30.0 s" in summary
