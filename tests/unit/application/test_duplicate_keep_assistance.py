"""Explainable duplicate keep-assistance tests."""

from pathlib import Path

from beatneat.application.duplicate_service import (
    DuplicateCandidateMember,
    _assess_keep_candidates,
)


def _member(
    identity: int,
    *,
    bitrate: int | None,
    sample_rate: int | None = 44_100,
    duration: float | None = 180.0,
    title: str | None = "Title",
    artist: str | None = "Artist",
    album: str | None = "Album",
    artwork_count: int = 1,
    size_bytes: int = 1_000,
) -> DuplicateCandidateMember:
    fixture_root = (Path.cwd() / "synthetic-duplicate-candidates").resolve()
    return DuplicateCandidateMember(
        inventory_record_id=identity,
        path=fixture_root / f"track-{identity}.mp3",
        size_bytes=size_bytes,
        modified_time_ns=identity,
        duration_seconds=duration,
        bitrate=bitrate,
        sample_rate=sample_rate,
        channels=2,
        title=title,
        artist=artist,
        album=album,
        artwork_count=artwork_count,
        metadata_state="read",
    )


def test_keep_assistance_recommends_unique_stronger_evidence() -> None:
    stronger = _member(1, bitrate=320_000, size_bytes=5_000)
    weaker = _member(
        2,
        bitrate=128_000,
        sample_rate=32_000,
        title=None,
        artist=None,
        album=None,
        artwork_count=0,
    )

    assessments = _assess_keep_candidates((stronger, weaker), reference_duration_ms=180_000)
    by_id = {item.inventory_record_id: item for item in assessments}

    assert by_id[1].recommended
    assert by_id[1].rank == 1
    assert by_id[1].score > by_id[2].score
    assert any("Bitrate 320" in reason for reason in by_id[1].reasons)
    assert not any(item.source_removal_authorized for item in assessments)


def test_keep_assistance_surfaces_ties_without_arbitrary_recommendation() -> None:
    first = _member(1, bitrate=192_000)
    second = _member(2, bitrate=192_000)

    assessments = _assess_keep_candidates((first, second), reference_duration_ms=180_000)

    assert all(item.tied_best for item in assessments)
    assert all(item.rank == 1 for item in assessments)
    assert not any(item.recommended for item in assessments)


def test_keep_score_explains_unknown_technical_and_metadata_evidence() -> None:
    unknown = _member(
        1,
        bitrate=None,
        sample_rate=None,
        duration=None,
        title=None,
        artist=None,
        album=None,
        artwork_count=0,
    )
    known = _member(2, bitrate=128_000)

    assessment = _assess_keep_candidates((unknown, known), reference_duration_ms=180_000)[0]

    assert any("unknown" in reason.casefold() for reason in assessment.reasons)
    assert any("metadata completeness" in reason for reason in assessment.reasons)
