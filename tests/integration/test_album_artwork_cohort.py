"""Exact album artwork cohort integration tests."""

from datetime import UTC, datetime
from pathlib import Path

from beatneat.application.album_artwork_cohort import (
    AlbumArtworkCohortService,
    bind_artwork_cohort_primary,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal


def _proposal(*, title: str, artist: str, album: str) -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz",
        provider_recording_id=title,
        provider_release_id=f"release-{title}",
        title=title,
        artist=artist,
        album=album,
        release_group_id=f"group-{album}",
        release_date="1981",
        original_release_date="1981",
        edition="Original album",
        source_url="https://musicbrainz.org/",
        confidence_score=0.91,
        recording_confidence_score=0.91,
        release_confidence_score=0.81,
        rank=1,
        query_summary="Exact original-album evidence.",
        retrieved_at=datetime(2026, 8, 18, tzinfo=UTC),
    )


def test_album_artwork_cohort_matches_album_and_owner_with_source_first(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "02.mp3"
    sibling = tmp_path / "01.mp3"
    wrong_artist = tmp_path / "other.mp3"
    for path in (source, sibling, wrong_artist):
        path.write_bytes(b"audio")
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for path, artist in (
            (source, "The Band"),
            (sibling, "THE BAND"),
            (wrong_artist, "Another Band"),
        ):
            repository.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="pending",
            )
            repository.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=path.stem,
                artist=artist,
                album="  The\N{ZERO WIDTH SPACE} Album  ",
                album_artist=artist,
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )

    cohort = AlbumArtworkCohortService(session_factory, page_size=1).resolve(
        source, album="The Album", artist="The Band"
    )

    assert cohort.paths == (source.resolve(), sibling.resolve())


def test_album_artwork_cohort_requires_both_album_and_owner(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "song.mp3"

    cohort = AlbumArtworkCohortService(session_factory).resolve(
        source, album="Shared title", artist=None
    )

    assert cohort.paths == (source.resolve(),)


def test_changed_artwork_source_rebinds_old_cohort_identity_and_stays_first(
    tmp_path: Path,
) -> None:
    old_source = tmp_path / "old name.mp3"
    new_source = tmp_path / "new name.mp3"
    lexical_old_source = tmp_path / "unused" / ".." / old_source.name
    sibling = tmp_path / "sibling.mp3"

    rebound = bind_artwork_cohort_primary(
        new_source,
        (sibling, lexical_old_source, sibling),
        replaced_source=old_source,
    )

    assert rebound == (new_source.resolve(), sibling.resolve())


def test_album_artwork_cohort_includes_matching_current_review_proposals(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    proposed_sibling = tmp_path / "proposed-sibling.mp3"
    unrelated = tmp_path / "unrelated.mp3"
    for path in (source, proposed_sibling, unrelated):
        path.write_bytes(b"audio")
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        for path, current_album in (
            (source, "Old album"),
            (proposed_sibling, "Different old album"),
            (unrelated, "Another album"),
        ):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="pending",
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=path.stem,
                artist="The Band",
                album=current_album,
                album_artist="The Band",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
        review.replace_candidates(
            source,
            (_proposal(title="Source", artist="The Band", album="Original Album"),),
        )
        review.replace_candidates(
            proposed_sibling,
            (_proposal(title="Sibling", artist="The Band", album="Original Album"),),
        )
        review.replace_candidates(
            unrelated,
            (_proposal(title="Other", artist="Another Band", album="Original Album"),),
        )

    cohort = AlbumArtworkCohortService(session_factory).resolve(
        source,
        album="Original Album",
        artist="The Band",
    )

    assert cohort.paths == (source.resolve(), proposed_sibling.resolve())


def test_album_artwork_cohort_falls_back_to_current_source_album_identity(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    sibling = tmp_path / "sibling.mp3"
    for path in (source, sibling):
        path.write_bytes(b"audio")
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        for path in (source, sibling):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="pending",
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=path.stem,
                artist="The Band",
                album="Current Album",
                album_artist="The Band",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )

    cohort = AlbumArtworkCohortService(session_factory).resolve(
        source,
        album=None,
        artist=None,
    )

    assert cohort.album == "Current Album"
    assert cohort.artist == "The Band"
    assert cohort.paths == (source.resolve(), sibling.resolve())


def test_album_artwork_cohort_uses_bounded_inventory_identity_lookup(
    tmp_path: Path, monkeypatch
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    sibling = tmp_path / "sibling.mp3"
    for path in (source, sibling):
        path.write_bytes(b"audio")
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        for path in (source, sibling):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="pending",
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=path.stem,
                artist="The Band",
                album="Fast Album",
                album_artist="The Band",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )

    def reject_full_inventory_walk(*_args, **_kwargs):
        raise AssertionError("exact album lookup must not materialize the full inventory")

    monkeypatch.setattr(InventoryRepository, "list_page", reject_full_inventory_walk)

    cohort = AlbumArtworkCohortService(session_factory).resolve(
        source,
        album="Fast Album",
        artist="The Band",
    )

    assert cohort.paths == (source.resolve(), sibling.resolve())


def test_candidate_bound_cohort_refuses_collection_and_effective_album_substitution(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    source = tmp_path / "source.mp3"
    sibling = tmp_path / "sibling.mp3"
    for path in (source, sibling):
        path.write_bytes(b"audio")
    with session_factory.begin() as session:
        inventory = InventoryRepository(session)
        review = IdentificationReviewRepository(session)
        for path in (source, sibling):
            inventory.upsert_discovered_file(
                path=path,
                size_bytes=path.stat().st_size,
                modified_time_ns=path.stat().st_mtime_ns,
                status="pending",
            )
            inventory.mark_inspected(
                path=path,
                status="ok",
                error_message=None,
                title=path.stem,
                artist="The Band",
                album="The Best of The Band",
                album_artist="The Band",
                track_number=None,
                track_total=None,
                disc_number=None,
                disc_total=None,
                year=None,
                date=None,
                genre=None,
                artwork_count=0,
                duration_seconds=None,
                bitrate=None,
                sample_rate=None,
                channels=None,
            )
        candidate = review.replace_candidates(
            source,
            (_proposal(title="Source", artist="The Band", album="The Best of The Band"),),
        )[0]

    service = AlbumArtworkCohortService(session_factory)
    collection = service.resolve_candidate(source, candidate)
    substituted = service.resolve_candidate(
        source,
        candidate,
        album="Another Album",
        artist="The Band",
    )

    assert not collection.shareable
    assert collection.paths == (source.resolve(),)
    assert "Collection-like" in collection.scope_reason
    assert not substituted.shareable
    assert substituted.paths == (source.resolve(),)
    assert "differs" in substituted.scope_reason
