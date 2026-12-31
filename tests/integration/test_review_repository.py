"""Database-backed, read-only identification review workflow."""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text

import beatneat.db.review_repository as review_repository
from beatneat.application.proposal_quality import (
    proposal_has_filename_identity_conflict,
    repeats_researched_song,
)
from beatneat.config import UserSettings
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel, ProviderArtistAliasModel
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.pipeline import IdentificationState, ReviewState


@pytest.mark.parametrize(
    ("title", "genre", "cleared", "changes", "genre_reads"),
    [
        ("New title", "Rock; Jazz", (), True, 0),
        ("Title", "Rock;Pop", (), False, 2),
        ("Title", None, ("genre",), True, 1),
        ("Title", None, (), False, 0),
    ],
)
def test_review_reads_genres_only_when_they_can_decide_a_change(
    monkeypatch: pytest.MonkeyPatch,
    title: str,
    genre: str | None,
    cleared: tuple[str, ...],
    changes: bool,
    genre_reads: int,
) -> None:
    split = review_repository.split_genre_values
    reads = 0

    def counted(values):
        nonlocal reads
        reads += 1
        return split(values)

    monkeypatch.setattr(review_repository, "split_genre_values", counted)
    inventory = InventoryRecordModel(title="Title", artist="Artist", genre="Rock; Pop")
    assert (
        review_repository._effective_metadata_changes(
            inventory,
            title=title,
            artist="Artist",
            album=None,
            date=None,
            genre=genre,
            composer=None,
            producer=None,
            publisher=None,
            cleared_fields=cleared,
        )
        is changes
    )
    assert reads == genre_reads


@pytest.mark.skipif(os.name != "nt", reason="Windows drive and UNC path syntax")
@pytest.mark.parametrize(
    ("path", "constructs"),
    [
        (r"C:\Library\Song.mp3", 0),
        (r"C:\Library\..\Song.mp3", 0),
        (r"D:\Cr" + "\u00e8" + r"me\Song.mp3", 0),
        (r"C:\Library\.\Song.mp3", 1),
        (r"C:\Library\\Song.mp3", 1),
        (r"C:/Library/Song.mp3", 1),
        (r"C:Song.mp3", 1),
        (r"\\server\share\Song.mp3", 1),
        (r"\\?\C:\Library\Song.mp3", 1),
        ("C:\\Library\\", 1),
        (r"C:\Library\.", 1),
    ],
)
def test_review_path_keys_preserve_path_semantics_without_building_ordinary_paths(
    monkeypatch: pytest.MonkeyPatch, path: str, constructs: int
) -> None:
    seen: list[str] = []

    def counted(value: str) -> Path:
        seen.append(value)
        return Path(value)

    monkeypatch.setattr(review_repository, "Path", counted)
    assert review_repository._queue_path_key(path) == review_repository.normalize_path(Path(path))
    assert len(seen) == constructs


def _inspected_file(session_factory, path: Path) -> None:  # type: ignore[no-untyped-def]
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=100,
            modified_time_ns=1,
            status="pending",
        )
        inventory.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Current title",
            artist="Current artist",
            album="Current compilation",
            album_artist=None,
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
        session.commit()


def _candidate() -> CandidateProposal:
    return CandidateProposal(
        provider="musicbrainz",
        provider_recording_id="recording-123",
        provider_release_id="release-456",
        title="Canonical title",
        artist="Canonical artist",
        album="Original LP",
        release_group_id="group-789",
        release_date="1974-09-13",
        original_release_date="1974-09-13",
        edition="US vinyl · Label ABC · CAT-100",
        source_url="https://musicbrainz.org/release/release-456",
        confidence_score=0.91,
        recording_confidence_score=0.91,
        release_confidence_score=0.31,
        rank=1,
        query_summary="Chromaprint recording match enriched with release chronology.",
        retrieved_at=datetime(2026, 7, 25, 12, 0, tzinfo=UTC),
        evidence=(
            EvidenceItem(
                source="AcoustID",
                kind="fingerprint",
                supports=True,
                weight=0.72,
                summary="Fingerprint lookup returned recording-123.",
                source_url="https://acoustid.org/track/example",
                retrieved_at=datetime(2026, 7, 25, 11, 59, tzinfo=UTC),
            ),
            EvidenceItem(
                source="MusicBrainz",
                kind="existing_tag_conflict",
                supports=False,
                weight=0.18,
                summary="Existing album is a later compilation, not the original LP.",
                source_url="https://musicbrainz.org/release-group/group-789",
                retrieved_at=datetime(2026, 7, 25, 12, 0, tzinfo=UTC),
            ),
        ),
    )


def test_review_repository_persists_explainable_candidate_dossier(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)

    with session_factory() as session:
        stored = IdentificationReviewRepository(session).replace_candidates(song, (_candidate(),))
        session.commit()

    assert len(stored) == 1
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        dossier = review.get_dossier(stored[0].id)

    assert len(queue) == 1
    assert queue[0].current_title == "Current title"
    assert queue[0].current_album == "Current compilation"
    assert queue[0].proposed_title == "Canonical title"
    assert queue[0].proposed_album == "Original LP"
    assert queue[0].current_date is None
    assert queue[0].proposed_date == "1974-09-13"
    assert queue[0].confidence_score == 0.91
    assert dossier is not None
    assert dossier.candidate.original_release_date == "1974-09-13"
    assert dossier.candidate.edition == "US vinyl · Label ABC · CAT-100"
    assert [item.supports for item in dossier.evidence] == [True, False]
    assert dossier.evidence[0].source == "AcoustID"
    assert dossier.candidate.retrieved_at.tzinfo is UTC


def test_reconcile_reopens_stale_no_change_candidate_after_tag_drift(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Golden Earring - Vanilla Queen.mp3"
    _inspected_file(session_factory, song)
    proposal = replace(
        _candidate(),
        title="Current title",
        artist="Current artist",
        album="Current compilation",
        release_date="1973-07-01",
        original_release_date="1973-07-01",
        release_confidence_score=0.49,
    )
    with session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1973-07-01' WHERE path = :path"),
            {"path": str(song)},
        )
        IdentificationReviewRepository(session).replace_candidates(
            song, (proposal,), review_required=False
        )
    with session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '2021' WHERE path = :path"),
            {"path": str(song)},
        )

    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        assert review.reconcile_current_candidate_review_state(song)
        assert not review.reconcile_current_candidate_review_state(song)

    with session_factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)

    assert len(queue) == 1
    assert queue[0].review_state == ReviewState.REQUIRED.value
    assert queue[0].current_date == "2021"
    assert queue[0].proposed_date == "1973-07-01"


def test_primary_only_policy_projects_legacy_featured_credit_across_review_and_approval(
    tmp_path: Path,
) -> None:
    """Changing the preference must also govern candidates already stored in the queue."""

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "featured.mp3"
    _inspected_file(session_factory, song)
    proposal = replace(_candidate(), artist="Primary Artist featuring Guest Artist")

    with session_factory.begin() as session:
        UserSettingsRepository(session).save(
            UserSettings(featured_artist_policy="include_featured")
        )
        candidate = IdentificationReviewRepository(session).replace_candidates(song, (proposal,))[0]
    assert candidate.artist == "Primary Artist feat. Guest Artist"

    with session_factory.begin() as session:
        UserSettingsRepository(session).save(UserSettings(featured_artist_policy="primary_only"))

    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        current = review.list_current_candidates(song, limit=25)
        dossier = review.get_dossier(candidate.id)
        review.approve_candidate(song, candidate.id)
        decision = review.get_approved_decision(song, candidate.id)

    assert queue[0].proposed_artist == "Primary Artist"
    assert current[0].artist == "Primary Artist"
    assert dossier is not None and dossier.candidate.artist == "Primary Artist"
    assert decision is not None and decision.proposed_artist == "Primary Artist"


def test_approval_never_turns_missing_candidate_fields_into_tag_deletions(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "partial-proposal.mp3"
    _inspected_file(session_factory, song)
    with session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1984', genre = 'Rock' WHERE path = :path"),
            {"path": str(song)},
        )
    partial = replace(
        _candidate(),
        album=None,
        release_date=None,
        original_release_date=None,
        genre=None,
        composer=None,
        producer=None,
        publisher=None,
    )
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (partial,))[0]
        review.approve_candidate(song, candidate.id)

    with session_factory() as session:
        decision = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)

    assert decision is not None
    assert decision.proposed_album == "Current compilation"
    assert decision.proposed_date == "1984"
    assert decision.proposed_genre == "Rock"


def test_review_repository_lists_current_candidates_with_separate_confidence(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    alternative = replace(
        _candidate(),
        provider_release_id="release-alternative",
        title="Alternative edition",
        confidence_score=0.78,
        recording_confidence_score=0.88,
        release_confidence_score=0.74,
        rank=2,
    )
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        review.replace_candidates(song, (_candidate(), alternative))
        session.commit()

    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(song, limit=25)

    assert [candidate.rank for candidate in candidates] == [1, 2]
    assert [candidate.title for candidate in candidates] == [
        "Canonical title",
        "Alternative edition",
    ]
    assert candidates[0].recording_confidence_score == 0.91
    assert candidates[0].release_confidence_score == 0.31
    assert candidates[1].recording_confidence_score == 0.88
    assert candidates[1].release_confidence_score == 0.74


def test_legacy_review_projection_promotes_verified_original_album_without_rewriting_audit_rank(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "The Motels - Only The Lonely.mp3"
    now = datetime(2026, 8, 9, tzinfo=UTC)
    _inspected_file(session_factory, song)
    compilation = replace(
        _candidate(),
        provider_recording_id="compilation-recording",
        provider_release_id="compilation-release",
        album="Soft Love, Volume 3",
        release_group_id="compilation-group",
        original_release_date="1998",
        confidence_score=0.984,
        recording_confidence_score=0.984,
        release_confidence_score=0.41,
        rank=1,
    )
    albumless = replace(
        _candidate(),
        provider_recording_id="albumless-recording",
        provider_release_id=None,
        album=None,
        release_group_id=None,
        release_date=None,
        original_release_date=None,
        edition=None,
        confidence_score=0.986,
        recording_confidence_score=0.986,
        release_confidence_score=None,
        rank=2,
    )
    original = replace(
        _candidate(),
        provider_recording_id="original-recording",
        provider_release_id="original-release",
        album="All Four One",
        release_group_id="original-group",
        original_release_date="1982",
        confidence_score=0.941,
        recording_confidence_score=0.941,
        release_confidence_score=0.49,
        rank=3,
    )
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=197,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v2-earliest_album",
            now=now,
        )
        IdentificationReviewRepository(session).replace_candidates(
            song,
            (compilation, albumless, original),
            identification_run_id=run.id,
        )
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidates = review.list_current_candidates(song, limit=25)
        queue = review.list_queue(limit=25, offset=0)

    assert [(candidate.rank, candidate.album) for candidate in candidates] == [
        (3, "All Four One"),
        (2, None),
        (1, "Soft Love, Volume 3"),
    ]
    assert len(queue) == 1
    assert queue[0].top_candidate_id == candidates[0].id
    assert queue[0].proposed_album == "All Four One"


def test_legacy_compilation_only_run_is_not_presented_as_an_original_album(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "legacy-compilation.mp3"
    now = datetime(2026, 8, 9, tzinfo=UTC)
    _inspected_file(session_factory, song)
    compilation = replace(
        _candidate(),
        album="Greatest Hits of the 80s",
        release_confidence_score=0.41,
        confidence_score=0.99,
        recording_confidence_score=0.99,
    )
    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v2-earliest_album",
            now=now,
        )
        IdentificationReviewRepository(session).replace_candidates(
            song, (compilation,), identification_run_id=run.id
        )
        session.commit()

    with session_factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=25, offset=0)

    assert queue == []


def test_approving_candidate_records_selection_but_does_not_mutate_current_tags(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidate(song, candidate.id)
        session.commit()

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
        review = IdentificationReviewRepository(session)
        dossier = review.get_dossier(candidate.id)
        queue = review.list_queue(limit=50, offset=0)
        confidence = session.execute(
            text(
                "select confidence_score, recording_confidence_band, "
                "release_confidence_score, release_confidence_band from inventory_records"
            )
        ).one()

    assert record is not None
    assert record.title == "Current title"
    assert record.album == "Current compilation"
    assert record.identification_state is IdentificationState.IDENTIFIED
    assert record.review_state is ReviewState.APPROVED
    assert record.confidence_score == 0.91
    assert tuple(confidence) == (0.91, "likely", 0.31, "unmatched")
    assert len(queue) == 1
    assert queue[0].review_state == "approved"
    assert queue[0].top_candidate_id == candidate.id
    assert dossier is not None
    assert dossier.candidate.status == "selected"


def test_current_approved_candidate_can_receive_fresh_immutable_authority(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidate(song, candidate.id)
        first = review.get_approved_decision(song, candidate.id)
        assert first is not None
        review.renew_approved_candidates(
            (review_repository.ReviewDecisionTarget(song, candidate.id),)
        )
        second = review.get_approved_decision(song, candidate.id)

    assert second is not None
    assert second.id != first.id
    assert second.proposed_title == first.proposed_title
    assert second.proposed_album == first.proposed_album
    with session_factory() as session:
        count = session.execute(
            text("SELECT count(*) FROM review_decisions WHERE candidate_id = :candidate_id"),
            {"candidate_id": candidate.id},
        ).scalar_one()
        projected = session.execute(
            review_repository._approval_values_of_candidates(),
            {"candidate_ids": json.dumps([candidate.id, candidate.id, "missing"])},
        ).all()
    assert count == 2
    assert [decision.id for decision in projected] == [second.id]


def test_approved_keep_current_values_remain_no_changes_after_queue_reload(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "keep-current.mp3"
    _inspected_file(session_factory, song)
    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidates(
            (review_repository.ReviewDecisionTarget(song, candidate.id),),
            values_by_candidate={
                candidate.id: review_repository.ReviewDecisionValues(
                    title="Current title",
                    artist="Current artist",
                    album="Current compilation",
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )

    with session_factory() as session:
        item = IdentificationReviewRepository(session).list_queue(limit=50, offset=0)[0]

    assert item.review_state == ReviewState.APPROVED.value
    assert item.effective_change_state == "no_changes"
    assert item.proposed_title == "Current title"
    assert item.proposed_artist == "Current artist"
    assert item.proposed_album == "Current compilation"


def test_fresh_apply_authority_materializes_legacy_preserve_current_values(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "legacy-approved.mp3"
    _inspected_file(session_factory, song)
    with session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1984', genre = 'Jazz' WHERE path = :path"),
            {"path": str(song)},
        )
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (replace(_candidate(), album=None),))[0]
        review.approve_candidates(
            (review_repository.ReviewDecisionTarget(song, candidate.id),),
            values_by_candidate={
                candidate.id: review_repository.ReviewDecisionValues(
                    title="Canonical title",
                    artist="Canonical artist",
                    album=None,
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )
        legacy = review.get_approved_decision(song, candidate.id)
        assert legacy is not None and legacy.proposed_album is None
        review.renew_approved_candidates(
            (review_repository.ReviewDecisionTarget(song, candidate.id),)
        )

    with session_factory() as session:
        renewed = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)

    assert renewed is not None
    assert renewed.id != legacy.id
    assert renewed.proposed_album == "Current compilation"
    assert renewed.proposed_date == "1984"
    assert renewed.proposed_genre == "Jazz"


def test_applied_candidate_is_history_only_after_file_identity_changes(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidates(
            (review_repository.ReviewDecisionTarget(song, candidate.id),),
            values_by_candidate={
                candidate.id: review_repository.ReviewDecisionValues(
                    title="Current title",
                    artist="Current artist",
                    album="Current compilation",
                    date=None,
                    genre=None,
                    composer=None,
                    producer=None,
                    publisher=None,
                )
            },
        )
        decision = review.get_approved_decision(song, candidate.id)
        assert decision is not None
        review.mark_decision_applied(song, decision_id=decision.id)
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=101,
            modified_time_ns=2,
            status="ok",
            observed_by_scan=True,
        )
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        candidates = review.list_current_candidates(song, limit=25)
        assert review.count_applied() == 0
        assert queue == []
        assert review.list_queue_page(limit=10, state="applied") == []
        assert candidates == []
        assert review.leading_candidates([decision.inventory_record_id]) == {}
        (history,) = review.list_decision_history(limit=10, offset=0)

    assert history.id == decision.id
    assert history.candidate_id == candidate.id
    assert history.proposed_title == "Current title"
    assert history.proposed_artist == "Current artist"
    assert history.proposed_album == "Current compilation"


def test_new_proposal_replaces_applied_history_as_the_only_actionable_candidate(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        historical = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidate(song, historical.id)
        decision = review.get_approved_decision(song, historical.id)
        assert decision is not None
        review.mark_decision_applied(song, decision_id=decision.id)
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=101,
            modified_time_ns=2,
            status="ok",
        )
        current = review.replace_candidates(
            song,
            (replace(_candidate(), title="New current proposal", album="New original album"),),
        )[0]
        session.commit()

    with session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        candidates = review.list_current_candidates(song, limit=25)
        review.approve_candidate(song, current.id)

    assert len(queue) == 1
    assert queue[0].top_candidate_id == current.id
    assert queue[0].candidate_status == "proposed"
    assert [value.id for value in candidates] == [current.id]


def test_keep_unresolved_rejects_candidates_and_preserves_reason(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.keep_unresolved(
            song, candidate.id, reason="Evidence conflicts; retain current tags."
        )
        session.commit()

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
        review = IdentificationReviewRepository(session)
        dossier = review.get_dossier(candidate.id)
        queue = review.list_queue(limit=50, offset=0)
        history = review.list_decision_history(limit=50, offset=0)
        confidence = session.execute(
            text(
                "select confidence_score, recording_confidence_band, "
                "release_confidence_score, release_confidence_band from inventory_records"
            )
        ).one()

    assert record is not None
    assert record.identification_state is IdentificationState.UNRESOLVED
    assert record.review_state is ReviewState.REJECTED
    assert record.unresolved_reason == "Evidence conflicts; retain current tags."
    assert tuple(confidence) == (None, "unmatched", None, "unmatched")
    assert queue == []
    assert dossier is not None
    assert dossier.candidate.status == "rejected"
    assert len(history) == 1
    assert history[0].decision == "kept_unresolved"
    assert history[0].reason == "Evidence conflicts; retain current tags."


def test_bulk_approval_records_all_decisions_without_mutating_current_tags(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = (tmp_path / "one.mp3", tmp_path / "two.mp3")
    for song in songs:
        _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidates = tuple(review.replace_candidates(song, (_candidate(),))[0] for song in songs)
        targets = tuple(
            review_repository.ReviewDecisionTarget(path=song, candidate_id=candidate.id)
            for song, candidate in zip(songs, candidates, strict=True)
        )
        assert review.approve_candidates(targets) == 2
        session.commit()

    with session_factory() as session:
        records = tuple(InventoryRepository(session).get_by_path(song) for song in songs)
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        assert len(queue) == 2
        assert all(item.review_state == "approved" for item in queue)
        assert review.count_decision_history() == 2
        history = review.list_decision_history(limit=50, offset=0)

    assert all(record is not None for record in records)
    assert all(record.title == "Current title" for record in records if record is not None)
    assert all(
        record.review_state is ReviewState.APPROVED for record in records if record is not None
    )
    assert len(history) == 2
    assert len({decision.batch_id for decision in history}) == 1
    assert {decision.decision for decision in history} == {"approved"}
    assert {decision.path for decision in history} == set(songs)
    assert {decision.proposed_title for decision in history} == {"Canonical title"}


def test_bulk_decision_preflight_rejects_stale_batch_without_partial_changes(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    songs = (tmp_path / "stale.mp3", tmp_path / "actionable.mp3")
    for song in songs:
        _inspected_file(session_factory, song)
    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        candidates = tuple(review.replace_candidates(song, (_candidate(),))[0] for song in songs)
        review.approve_candidate(songs[0], candidates[0].id)
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        targets = (
            review_repository.ReviewDecisionTarget(path=songs[1], candidate_id=candidates[1].id),
            review_repository.ReviewDecisionTarget(path=songs[0], candidate_id=candidates[0].id),
        )
        with pytest.raises(ValueError, match="no longer actionable"):
            review.keep_unresolved_candidates(
                targets,
                reason="Bulk evidence conflict; retain current tags.",
            )

    with session_factory() as session:
        actionable = InventoryRepository(session).get_by_path(songs[1])
        dossier = IdentificationReviewRepository(session).get_dossier(candidates[1].id)

    assert actionable is not None
    assert actionable.review_state is ReviewState.REQUIRED
    assert dossier is not None
    assert dossier.candidate.status == "proposed"


def test_reidentification_preserves_historical_dossiers_and_queues_only_current_run(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    now = datetime(2026, 7, 25, 12, 0, tzinfo=UTC)
    _inspected_file(session_factory, song)

    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        first_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        review = IdentificationReviewRepository(session)
        normalized_candidate = replace(_candidate(), release_confidence_score=0.49)
        first = review.replace_candidates(
            song,
            (normalized_candidate,),
            identification_run_id=first_run.id,
        )[0]
        work.finish_identification_run(
            first_run.id,
            status="completed",
            final_disposition="review_required",
            summary="First run requires review.",
            now=now,
        )
        second_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        prior = review.previous_research_lead(song, run_id=second_run.id)
        assert prior is not None and prior.id == first.id
        assert repeats_researched_song(normalized_candidate, prior)
        assert not repeats_researched_song(
            replace(normalized_candidate, provider_recording_id="other-song"), prior
        )
        second = review.replace_candidates(
            song,
            (normalized_candidate,),
            identification_run_id=second_run.id,
        )[0]
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        queue = review.list_queue(limit=50, offset=0)
        first_dossier = review.get_dossier(first.id)
        second_dossier = review.get_dossier(second.id)
        counts = session.execute(
            text(
                "select (select count(*) from identification_candidates), "
                "(select count(*) from candidate_evidence)"
            )
        ).one()

    assert tuple(counts) == (2, 4)
    assert first_dossier is not None
    assert second_dossier is not None
    assert len(queue) == 1
    assert queue[0].top_candidate_id == second.id


def test_stale_keep_unresolved_cannot_reject_a_newer_current_run(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "Song.mp3"
    now = datetime(2026, 7, 25, 12, 0, tzinfo=UTC)
    _inspected_file(session_factory, song)

    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        first_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        review = IdentificationReviewRepository(session)
        stale_candidate = review.replace_candidates(
            song, (_candidate(),), identification_run_id=first_run.id
        )[0]
        second_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        current_candidate = review.replace_candidates(
            song, (_candidate(),), identification_run_id=second_run.id
        )[0]
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        with pytest.raises(ValueError, match="does not belong"):
            review.keep_unresolved(
                song,
                stale_candidate.id,
                reason="Stale user action must not reject a newer proposal.",
            )
        session.rollback()

    with session_factory() as session:
        projection = session.execute(
            text(
                "select current_identification_run_id, review_state "
                "from inventory_records where normalized_path = :path"
            ),
            {"path": review_repository.normalize_path(song)},
        ).one()
        statuses = dict(
            session.execute(text("select id, status from identification_candidates")).all()
        )

    assert tuple(projection) == (second_run.id, ReviewState.REQUIRED.value)
    assert statuses[stale_candidate.id] == "proposed"
    assert statuses[current_candidate.id] == "proposed"


def test_normalized_run_dossier_cannot_be_replaced(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    song = tmp_path / "song.mp3"
    now = datetime(2026, 7, 25, 12, 0, tzinfo=UTC)
    _inspected_file(session_factory, song)

    with session_factory() as session:
        inventory = InventoryRepository(session).get_by_path(song)
        assert inventory is not None
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        review = IdentificationReviewRepository(session)
        original = review.replace_candidates(song, (_candidate(),), identification_run_id=run.id)[0]
        session.commit()

    with session_factory() as session:
        review = IdentificationReviewRepository(session)
        with pytest.raises(ValueError, match="immutable"):
            review.replace_candidates(song, (_candidate(),), identification_run_id=run.id)
        session.rollback()
        dossier = review.get_dossier(original.id)
        counts = session.execute(
            text(
                "select (select count(*) from identification_candidates), "
                "(select count(*) from candidate_evidence)"
            )
        ).one()

    assert dossier is not None
    assert tuple(counts) == (1, 2)


def test_a_year_only_proposal_keeps_the_finer_file_date(tmp_path: Path) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    _inspected_file(factory, path)
    proposal = replace(
        _candidate(),
        title="Current title",
        artist="Current artist",
        album="Current compilation",
        release_date="1987",
        original_release_date="1987",
    )
    with factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET date = '1987-11-01' WHERE path = :path"),
            {"path": str(path)},
        )
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(path, (proposal,))[0]
        row = review.get_queue_item(path)
        why = review.why_document(candidate.id)
        review.approve_candidate(path, candidate.id)
        decision = review.get_approved_decision(path, candidate.id)

    assert row is not None
    assert row.proposed_date == "1987-11-01"
    assert row.effective_change_state == "no_changes"
    assert why is not None
    assert any("kept the file" in (step.detail or "").casefold() for step in why.steps)
    assert candidate.original_release_date == "1987"
    assert decision is not None and decision.proposed_date == "1987-11-01"


@pytest.mark.parametrize("ambiguous", [False, True])
def test_review_uses_only_a_unique_provider_alias_for_a_filename(
    tmp_path: Path, ambiguous: bool
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "TG - Wind on Glass.mp3"
    _inspected_file(factory, path)
    proposal = replace(_candidate(), title="Wind on Glass", artist="The Glass Harbor")
    with factory.begin() as session:
        aliases = [("glass", "theglassharbor", "The Glass Harbor"), ("glass", "tg", "TG")]
        if ambiguous:
            aliases.append(("tallow", "tg", "TG"))
        for identity, key, name in aliases:
            session.add(
                ProviderArtistAliasModel(
                    provider="musicbrainz",
                    provider_artist_id=identity,
                    normalized_alias=key,
                    alias=name,
                    retrieved_at=proposal.retrieved_at,
                )
            )
        review = IdentificationReviewRepository(session)
        review.replace_candidates(path, (proposal,))
        queue = review.get_queue_item(path)
    assert queue is not None
    assert proposal_has_filename_identity_conflict(queue) is ambiguous
