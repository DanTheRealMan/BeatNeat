"""Conservative provider-backed identification orchestration."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pytest import MonkeyPatch
from sqlalchemy import text

from beatneat.application.identification_service import (
    IdentificationService,
    _as_utc,
    _duration_materially_conflicts,
    _is_valid_release_date,
    _proposal_matches_current_metadata,
    _recording_evidence,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal
from beatneat.providers.acoustid import AcoustIdLookup, AcoustIdMatch, ProviderBlockedError
from beatneat.providers.http import (
    ProviderHttpError,
    ProviderResponseError,
    provider_http_error_summary,
)
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease

_RECORDING_ID = "12345678-1234-4234-9234-123456789abc"
_SECOND_RECORDING_ID = "22345678-1234-4234-9234-123456789abc"
_RELEASE_ID = "87654321-4321-4321-8321-cba987654321"
_ACOUSTID_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


class FakeAcoustId:
    def __init__(self, result: AcoustIdLookup) -> None:
        self.result = result

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        assert fingerprint == "fingerprint"
        assert duration_seconds == 181
        return self.result


class FakeMusicBrainz:
    def __init__(self, result: MusicBrainzRecording) -> None:
        self.result = result

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        assert recording_id == _RECORDING_ID
        return self.result


class RecordingMusicBrainz:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.calls: list[str] = []

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        self.calls.append(recording_id)
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Candidate",
            artist_credit="Candidate Artist",
            duration_ms=181000,
            releases=(),
            retrieved_at=self.now,
            from_cache=False,
        )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"minimum_candidate_score": -0.01}, "threshold"),
        ({"minimum_candidate_score": 1.01}, "threshold"),
        ({"maximum_candidates": 0}, "candidate slot"),
        (
            {"maximum_candidates": 2, "maximum_recording_lookups": 0},
            "recording lookups",
        ),
        (
            {"maximum_candidates": 2, "maximum_recording_lookups": 3},
            "recording lookups",
        ),
        ({"high_confidence_threshold": -0.01}, "High-confidence threshold"),
        ({"high_confidence_threshold": 1.01}, "High-confidence threshold"),
        ({"original_album_policy": "newest_release"}, "original-album policy"),
    ],
)
def test_identification_configuration_rejects_unsafe_bounds(
    tmp_path: Path, options: dict[str, object], message: str
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))

    with pytest.raises(ValueError, match=message):
        IdentificationService(
            session_factory=session_factory,
            acoustid=None,  # type: ignore[arg-type]
            musicbrainz=None,  # type: ignore[arg-type]
            now=lambda: datetime(2026, 7, 25, tzinfo=UTC),
            **options,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, True),
        ("2020", True),
        ("2020-02", True),
        ("2020-02-29", True),
        (2020, False),
        ("20", False),
        ("2020/01", False),
        ("0000", False),
        ("2020-13", False),
        ("2021-02-29", False),
    ],
)
def test_musicbrainz_partial_release_dates_are_strictly_validated(
    value: object, expected: bool
) -> None:
    assert _is_valid_release_date(value) is expected


def test_provider_error_and_naive_timestamp_fallbacks_are_user_safe() -> None:
    assert (
        provider_http_error_summary(
            "MusicBrainz",
            "request",
            ProviderHttpError("offline", status=None, retryable=True),
        )
        == "MusicBrainz request failed with a network transport error [network]"
    )
    naive = datetime(2026, 7, 25, 12, 30)
    assert _as_utc(naive) == naive.replace(tzinfo=UTC)


def test_material_song_length_disagreement_is_a_strong_identity_conflict() -> None:
    assert not _duration_materially_conflicts(181.0, 181_000)
    assert not _duration_materially_conflicts(181.0, 192_000)
    assert _duration_materially_conflicts(181.0, 230_000)
    assert not _duration_materially_conflicts(None, 230_000)


def test_identification_service_persists_ranked_explainable_dossier_without_mutation(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        inventory = inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        inventory_repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Canonical Song",
            artist="Canonical Artist",
            album="Later Compilation",
            album_artist=None,
            track_number=4,
            track_total=20,
            disc_number=1,
            disc_total=1,
            year=1999,
            date="1999",
            genre="Rock",
            artwork_count=1,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id=_ACOUSTID_ID,
                    score=0.94,
                    recording_ids=(_RECORDING_ID,),
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )
    musicbrainz = FakeMusicBrainz(
        MusicBrainzRecording(
            recording_id=_RECORDING_ID,
            title="Canonical Song",
            artist_credit="Canonical Artist",
            duration_ms=181000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="Original LP",
                    date="1974-09-13",
                    country="US",
                    status="Official",
                    release_group_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                    release_group_title="Original LP",
                    release_group_first_release_date="1974-09-13",
                    secondary_types=(),
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )
    service = IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
    )
    stages: list[str] = []
    service.set_progress_callback(stages.append)
    outcome = service.identify(path)

    assert outcome.disposition == "review_required"
    assert outcome.candidate_count == 1
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
        dossier = IdentificationReviewRepository(session).get_dossier(queue[0].top_candidate_id)
        jobs = session.execute(
            text("select provider, status from provider_lookup_jobs order by provider")
        ).all()
        results = session.execute(
            text(
                "select provider, result_kind, external_id from provider_results "
                "order by provider, external_id"
            )
        ).all()
        confidence = session.execute(
            text(
                "select recording_confidence_score, release_confidence_score "
                "from identification_candidates"
            )
        ).one()
    assert record is not None
    assert record.title == "Canonical Song"
    assert record.album == "Later Compilation"
    assert record.provider_lookup_state.value == "completed"
    assert record.review_state.value == "required"
    assert dossier is not None
    assert dossier.candidate.provider_recording_id == _RECORDING_ID
    assert dossier.candidate.provider_release_id == _RELEASE_ID
    assert dossier.candidate.album == "Original LP"
    assert dossier.candidate.original_release_date == "1974-09-13"
    assert {item.source for item in dossier.evidence} == {
        "AcoustID",
        "MusicBrainz",
        "Existing tags",
    }
    assert all(
        item.source_url is None or item.source_url.startswith("https://")
        for item in dossier.evidence
    )
    assert [tuple(row) for row in jobs] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "succeeded"),
    ]
    assert [tuple(row) for row in results] == [
        ("acoustid", "fingerprint_match", _ACOUSTID_ID),
        ("musicbrainz", "recording", _RECORDING_ID),
    ]
    assert confidence.recording_confidence_score > 0.85
    assert 0 < confidence.release_confidence_score < 0.50
    assert stages == [
        "AcoustID fingerprint lookup",
        "MusicBrainz recording 1 of 1 and original-album chronology",
        "Ranking original-album evidence",
        "Saving identification evidence",
    ]
    mismatched_score, mismatched_evidence = _recording_evidence(
        record,
        0.99,
        replace(musicbrainz.result, duration_ms=250_000),
    )
    assert mismatched_score == 0.0
    assert any(item.kind == "duration_integrity" for item in mismatched_evidence)

    fingerprint_duration_record = replace(
        record,
        duration_seconds=None,
        fingerprint_duration_seconds=181.0,
    )
    fingerprint_duration_score, fingerprint_duration_evidence = _recording_evidence(
        fingerprint_duration_record,
        0.99,
        replace(musicbrainz.result, duration_ms=250_000),
    )
    assert fingerprint_duration_score == 0.0
    assert any(item.kind == "duration_integrity" for item in fingerprint_duration_evidence)


def test_identification_rejects_fingerprint_candidate_that_conflicts_with_explicit_filename(
    tmp_path: Path,
) -> None:
    """A plausible fingerprint alone must not override a strong Artist - Title filename cue."""

    now = datetime(2026, 8, 19, tzinfo=UTC)
    path = tmp_path / "Expected Artist - Expected Song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "filename-guard.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=None,
            artist=None,
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.96, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=FakeMusicBrainz(
            MusicBrainzRecording(
                recording_id=_RECORDING_ID,
                title="Wrong Song",
                artist_credit="Wrong Artist",
                duration_ms=181000,
                releases=(
                    MusicBrainzRelease(
                        release_id=_RELEASE_ID,
                        title="Wrong Album",
                        date="1980",
                        country="US",
                        status="Official",
                        release_group_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                        release_group_title="Wrong Album",
                        release_group_first_release_date="1980",
                        secondary_types=(),
                    ),
                ),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:
        queue = IdentificationReviewRepository(session).list_queue(limit=10, offset=0)
        inventory = InventoryRepository(session).get_by_path(path)
    assert outcome.disposition == "unresolved"
    assert outcome.candidate_count == 0
    assert "filename" in outcome.summary.casefold()
    assert queue == []
    assert inventory is not None and inventory.review_state.value == "not_ready"


@pytest.mark.parametrize("exact_tags", (True, False), ids=("exact", "spelling-differs"))
def test_identification_hides_only_exact_matches_from_review(
    tmp_path: Path, exact_tags: bool
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "already-canonical.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        inventory = inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        inventory_repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Canonical Song",
            artist="Canonical Artist",
            album="Original LP",
            album_artist=None,
            track_number=1,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=1974,
            date="1974-09-13",
            genre="Rock",
            artwork_count=1,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(AcoustIdMatch(_ACOUSTID_ID, 0.94, (_RECORDING_ID,)),),
            retrieved_at=now,
            from_cache=False,
        )
    )
    musicbrainz = FakeMusicBrainz(
        MusicBrainzRecording(
            recording_id=_RECORDING_ID,
            title="Canonical Song" if exact_tags else "  canonical   song ",
            artist_credit="Canonical Artist" if exact_tags else "CANONICAL ARTIST",
            duration_ms=181000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="Original LP",
                    date="1974-09-13",
                    country="US",
                    status="Official",
                    release_group_id="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
                    release_group_title="Original LP",
                    release_group_first_release_date="1974-09-13",
                    secondary_types=(),
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:
        repository = IdentificationReviewRepository(session)
        queue = repository.list_queue(limit=10, offset=0)
        candidates = repository.list_current_candidates(path, limit=10)
        inventory = InventoryRepository(session).get_by_path(path)
    assert outcome.disposition == ("current_metadata" if exact_tags else "review_required")
    assert outcome.candidate_count == 1
    assert len(queue) == (0 if exact_tags else 1)
    assert len(candidates) == 1
    assert inventory is not None
    assert inventory.review_state.value == ("not_ready" if exact_tags else "required")
    assert inventory.identification_state.value == "identified"


def test_current_metadata_comparison_uses_persisted_researched_credits(tmp_path: Path) -> None:
    now = datetime(2026, 8, 16, tzinfo=UTC)
    path = tmp_path / "same-credits.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "credits.sqlite3"))
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Title",
            artist="Artist",
            album="Album",
            album_artist="Artist",
            track_number=1,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=2000,
            date="2000",
            genre="Rock",
            composer="Composer",
            producer="Producer",
            publisher="Publisher",
            artwork_count=1,
            duration_seconds=180.0,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        inventory = repository.get_by_path(path)
    assert inventory is not None
    matching = CandidateProposal(
        provider="structured-catalog",
        provider_recording_id="recording",
        provider_release_id="release",
        title="Title",
        artist="Artist",
        album="Album",
        release_group_id="group",
        release_date="2000",
        original_release_date="2000",
        edition=None,
        source_url=None,
        confidence_score=0.9,
        rank=1,
        query_summary="Synthetic complete comparison.",
        retrieved_at=now,
        evidence=(),
        genre="Rock",
        composer="Composer",
        producer="Producer",
        publisher="Publisher",
    )

    assert _proposal_matches_current_metadata(matching, inventory)
    assert not _proposal_matches_current_metadata(
        replace(matching, composer="Different Composer"),
        inventory,
    )


class BlockedAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise ProviderBlockedError("AcoustID credential is not configured.")


def test_identification_service_persists_blocked_provider_prerequisite(tmp_path: Path) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=BlockedAcoustId(),
        musicbrainz=FakeMusicBrainz,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "blocked"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        lookup_status = session.execute(
            text("select status from provider_lookup_jobs")
        ).scalar_one()
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "blocked"
    assert record.identification_state.value == "blocked"
    assert record.review_state.value == "not_ready"
    assert "credential" in (record.unresolved_reason or "").lower()
    assert lookup_status == "blocked"
    assert tuple(run) == ("blocked", "blocked")


class FailingAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise ProviderHttpError("Provider returned HTTP 503.", status=503, retryable=True)


class MalformedAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise ProviderResponseError("AcoustID returned malformed data.")


def test_identification_service_terminally_fails_malformed_acoustid_response(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=MalformedAcoustId(),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        lookup = session.execute(text("select status, last_error from provider_lookup_jobs")).one()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "failed_terminal"
    assert record.identification_state.value == "failed"
    assert tuple(lookup) == ("failed_terminal", "AcoustID returned an invalid response.")
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None


def test_identification_service_persists_retryable_provider_failure(tmp_path: Path) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=FailingAcoustId(),
        musicbrainz=FakeMusicBrainz,
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_retryable"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        lookup = session.execute(
            text("select status, last_http_status from provider_lookup_jobs")
        ).one()
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "failed_retryable"
    assert record.identification_state.value == "failed"
    assert record.review_state.value == "not_ready"
    assert tuple(lookup) == ("failed_retryable", 503)
    assert tuple(run) == ("failed", "failed_retryable")


class FailingMusicBrainz:
    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        raise ProviderHttpError("Provider returned HTTP 503.", status=503, retryable=True)


class MalformedMusicBrainz:
    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        raise ProviderResponseError("MusicBrainz returned malformed data.")


def test_identification_service_terminally_fails_malformed_musicbrainz_response(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(
                    AcoustIdMatch(
                        acoustid_id=_ACOUSTID_ID,
                        score=0.94,
                        recording_ids=(_RECORDING_ID,),
                    ),
                ),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=MalformedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    assert outcome.candidate_count == 0
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        jobs = session.execute(
            text("select provider, status from provider_lookup_jobs order by provider")
        ).all()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "partial"
    assert record.identification_state.value == "failed"
    assert [tuple(row) for row in jobs] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "failed_terminal"),
    ]
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None


def test_identification_service_does_not_invent_candidate_when_enrichment_fails(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(
                    AcoustIdMatch(
                        acoustid_id=_ACOUSTID_ID,
                        score=0.94,
                        recording_ids=(_RECORDING_ID,),
                    ),
                ),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=FailingMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_retryable"
    assert outcome.candidate_count == 0
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        jobs = session.execute(
            text("select provider, status from provider_lookup_jobs order by provider")
        ).all()
        candidate_count = session.execute(
            text("select count(*) from identification_candidates")
        ).scalar_one()
    assert record is not None
    assert record.provider_lookup_state.value == "partial"
    assert record.identification_state.value == "failed"
    assert [tuple(row) for row in jobs] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "failed_retryable"),
    ]
    assert candidate_count == 0


class UnexpectedMusicBrainz:
    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        raise AssertionError("MusicBrainz must not run when AcoustID returns no matches.")


def test_identification_service_persists_no_match_as_unresolved(tmp_path: Path) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=FakeAcoustId(AcoustIdLookup(matches=(), retrieved_at=now, from_cache=False)),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    assert outcome.candidate_count == 0
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        lookup_status = session.execute(
            text("select status from provider_lookup_jobs")
        ).scalar_one()
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "no_match"
    assert record.identification_state.value == "unresolved"
    assert record.review_state.value == "not_ready"
    assert lookup_status == "no_match"
    assert tuple(run) == ("completed", "unresolved")


def test_repeated_identification_preserves_per_run_provider_attempt_history(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    service = IdentificationService(
        session_factory=session_factory,
        acoustid=FakeAcoustId(AcoustIdLookup(matches=(), retrieved_at=now, from_cache=True)),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    )
    first = service.identify(path)
    second = service.identify(path)

    with session_factory() as session:
        job_count = session.execute(text("select count(*) from provider_lookup_jobs")).scalar_one()
        attempts = session.execute(
            text(
                "select identification_run_id, status, completed_at "
                "from provider_lookup_attempts order by id"
            )
        ).all()
    assert job_count == 1
    assert {row.identification_run_id for row in attempts} == {first.run_id, second.run_id}
    assert [row.status for row in attempts] == ["no_match", "no_match"]
    assert all(row.completed_at is not None for row in attempts)


class RescanningAcoustId:
    def __init__(self, *, session_factory: object, path: Path, result: AcoustIdLookup) -> None:
        self._session_factory = session_factory
        self._path = path
        self._result = result

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        with self._session_factory() as session:  # type: ignore[operator]
            InventoryRepository(session).upsert_discovered_file(
                path=self._path,
                size_bytes=9999,
                modified_time_ns=9999,
                status="ok",
            )
            session.commit()
        return self._result


def test_identification_service_does_not_restore_projection_after_source_change(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=RescanningAcoustId(
            session_factory=session_factory,
            path=path,
            result=AcoustIdLookup(matches=(), retrieved_at=now, from_cache=False),
        ),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "stale_source"
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
        candidate_count = session.execute(
            text("select count(*) from identification_candidates")
        ).scalar_one()
    assert record is not None
    assert record.current_fingerprint_id is None
    assert record.fingerprint_state.value == "not_started"
    assert record.provider_lookup_state.value == "not_started"
    assert record.identification_state.value == "not_started"
    assert record.review_state.value == "not_ready"
    assert tuple(run[:2]) == ("superseded", "stale_source")
    assert run.completed_at is not None
    assert candidate_count == 0


class RescanningBlockedAcoustId:
    def __init__(self, *, session_factory: object, path: Path) -> None:
        self._session_factory = session_factory
        self._path = path

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        del fingerprint, duration_seconds
        with self._session_factory() as session:  # type: ignore[operator]
            InventoryRepository(session).upsert_discovered_file(
                path=self._path,
                size_bytes=4321,
                modified_time_ns=8765,
                status="ok",
            )
            session.commit()
        raise ProviderBlockedError("AcoustID client key is not configured.")


def test_blocked_stale_run_does_not_overwrite_rescan_projection(tmp_path: Path) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=RescanningBlockedAcoustId(session_factory=session_factory, path=path),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:
        projection = session.execute(
            text(
                "select fingerprint_state, provider_lookup_state, identification_state, "
                "current_identification_run_id from inventory_records"
            )
        ).one()
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
        attempt = session.execute(
            text("select status, completed_at from provider_lookup_attempts")
        ).one()
    assert outcome.disposition == "stale_source"
    assert tuple(projection) == ("not_started", "not_started", "not_started", None)
    assert tuple(run) == ("superseded", "stale_source")
    assert attempt.status == "blocked"
    assert attempt.completed_at is not None


class CrashingAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise RuntimeError("synthetic unexpected provider crash")


class CrashingMusicBrainz:
    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        raise RuntimeError("synthetic unexpected provider crash")


def _prepare_identification(tmp_path: Path) -> tuple[object, Path, datetime]:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()
    return session_factory, path, now


def test_unexpected_acoustid_crash_is_durably_terminal(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=CrashingAcoustId(),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        attempt = session.execute(
            text("select status, completed_at from provider_lookup_attempts")
        ).one()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
    assert attempt.status == "failed_terminal"
    assert attempt.completed_at is not None
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None


def test_unexpected_musicbrainz_crash_is_durably_terminal(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.94, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=CrashingMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        attempts = session.execute(
            text(
                "select provider_lookup_jobs.provider, provider_lookup_attempts.status, "
                "provider_lookup_attempts.completed_at from provider_lookup_attempts join "
                "provider_lookup_jobs on provider_lookup_jobs.id = "
                "provider_lookup_attempts.provider_lookup_job_id "
                "order by provider_lookup_jobs.provider"
            )
        ).all()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
    assert [(row.provider, row.status) for row in attempts] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "failed_terminal"),
    ]
    assert all(row.completed_at is not None for row in attempts)
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None


class BlankMusicBrainz:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="   ",
            artist_credit="",
            duration_ms=181000,
            releases=(),
            retrieved_at=self._now,
            from_cache=False,
        )


def test_blank_musicbrainz_record_is_rejected_before_attempt_succeeds(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.94, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=BlankMusicBrainz(now),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        attempts = session.execute(
            text(
                "select provider_lookup_jobs.provider, provider_lookup_attempts.status "
                "from provider_lookup_attempts join provider_lookup_jobs on "
                "provider_lookup_jobs.id = provider_lookup_attempts.provider_lookup_job_id "
                "order by provider_lookup_jobs.provider"
            )
        ).all()
    assert [tuple(row) for row in attempts] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "failed_terminal"),
    ]


class OversizedAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        return AcoustIdLookup(
            matches=(AcoustIdMatch("a" * 129, 0.9, ()),),
            retrieved_at=datetime(2026, 7, 25, tzinfo=UTC),
            from_cache=False,
        )


def test_identification_service_terminally_fails_invalid_acoustid_result_object(
    tmp_path: Path,
) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=OversizedAcoustId(),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        record = InventoryRepository(session).get_by_path(path)
        job = session.execute(text("select status from provider_lookup_jobs")).scalar_one()
        attempt = session.execute(text("select status from provider_lookup_attempts")).scalar_one()
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
    assert record is not None
    assert record.provider_lookup_state.value == "failed_terminal"
    assert job == "failed_terminal"
    assert attempt == "failed_terminal"
    assert tuple(run) == ("failed", "failed_terminal")


class LeakingAcoustId:
    def __init__(self, credential: str) -> None:
        self._credential = credential

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise ProviderResponseError(f"malformed provider response: {self._credential}")


def test_provider_exception_text_cannot_enter_durable_identification_state(tmp_path: Path) -> None:
    credential = "synthetic-client-credential"
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=LeakingAcoustId(credential),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:  # type: ignore[operator]
        persisted = session.execute(
            text(
                "select provider_lookup_jobs.last_error, provider_lookup_attempts.error, "
                "identification_runs.summary, inventory_records.unresolved_reason "
                "from provider_lookup_jobs join provider_lookup_attempts on "
                "provider_lookup_attempts.provider_lookup_job_id = provider_lookup_jobs.id "
                "join identification_runs on identification_runs.id = "
                "provider_lookup_attempts.identification_run_id join inventory_records on "
                "inventory_records.id = identification_runs.inventory_record_id"
            )
        ).one()

    assert outcome.disposition == "failed_terminal"
    assert credential not in outcome.summary
    assert all(credential not in (value or "") for value in persisted)


class MalformedTimestampAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        return AcoustIdLookup(
            matches=(),
            retrieved_at="not-a-datetime",  # type: ignore[arg-type]
            from_cache=False,
        )


def test_malformed_acoustid_timestamp_is_durably_terminal(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=MalformedTimestampAcoustId(),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        job = session.execute(text("select status from provider_lookup_jobs")).scalar_one()
        attempt = session.execute(text("select status from provider_lookup_attempts")).scalar_one()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
        record = InventoryRepository(session).get_by_path(path)
    assert job == "failed_terminal"
    assert attempt == "failed_terminal"
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None
    assert record is not None
    assert record.identification_state.value == "failed"


class CredentialIdAcoustId:
    def __init__(self, credential: str, now: datetime) -> None:
        self._credential = credential
        self._now = now

    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        return AcoustIdLookup(
            matches=(AcoustIdMatch(self._credential, 0.9, ()),),
            retrieved_at=self._now,
            from_cache=False,
        )


def test_non_uuid_adapter_identifier_cannot_enter_provider_results(tmp_path: Path) -> None:
    credential = "synthetic-client-credential"
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=CredentialIdAcoustId(credential, now),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:  # type: ignore[operator]
        result_count = session.execute(text("select count(*) from provider_results")).scalar_one()
    assert outcome.disposition == "failed_terminal"
    assert result_count == 0


class MalformedReleaseMusicBrainz:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Song",
            artist_credit="Artist",
            duration_ms=181000,
            releases=("not-a-release",),  # type: ignore[arg-type]
            retrieved_at=self._now,
            from_cache=False,
        )


def test_malformed_musicbrainz_release_is_durably_terminal(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.9, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=MalformedReleaseMusicBrainz(now),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "failed_terminal"
    with session_factory() as session:  # type: ignore[operator]
        attempts = session.execute(
            text(
                "select provider_lookup_jobs.provider, provider_lookup_attempts.status "
                "from provider_lookup_attempts join provider_lookup_jobs on "
                "provider_lookup_jobs.id = provider_lookup_attempts.provider_lookup_job_id "
                "order by provider_lookup_jobs.provider"
            )
        ).all()
        run = session.execute(
            text("select status, final_disposition, completed_at from identification_runs")
        ).one()
    assert [tuple(row) for row in attempts] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "failed_terminal"),
    ]
    assert tuple(run[:2]) == ("failed", "failed_terminal")
    assert run.completed_at is not None


class MalformedReleaseDateMusicBrainz:
    def __init__(self, now: datetime, credential: str) -> None:
        self._now = now
        self._credential = credential

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        return MusicBrainzRecording(
            recording_id=recording_id,
            title="Song",
            artist_credit="Artist",
            duration_ms=181000,
            releases=(
                MusicBrainzRelease(
                    release_id=_RELEASE_ID,
                    title="Album",
                    date={"client_secret": self._credential},  # type: ignore[arg-type]
                    country="US",
                    status="Official",
                    release_group_id=None,
                    release_group_title=None,
                    release_group_first_release_date=None,
                    secondary_types=(),
                ),
            ),
            retrieved_at=self._now,
            from_cache=False,
        )


def test_malformed_release_date_is_terminal_before_any_durable_write(tmp_path: Path) -> None:
    credential = "synthetic-adapter-private-material"
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.9, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=MalformedReleaseDateMusicBrainz(now, credential),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:  # type: ignore[operator]
        durable_values = session.execute(
            text(
                "select provider_lookup_jobs.last_error, provider_lookup_attempts.error, "
                "identification_runs.summary, inventory_records.unresolved_reason "
                "from provider_lookup_jobs join provider_lookup_attempts on "
                "provider_lookup_attempts.provider_lookup_job_id = provider_lookup_jobs.id "
                "join identification_runs on identification_runs.id = "
                "provider_lookup_attempts.identification_run_id join inventory_records on "
                "inventory_records.id = identification_runs.inventory_record_id"
            )
        ).all()
        musicbrainz_payloads = session.execute(
            text("select payload from provider_results where provider = 'musicbrainz'")
        ).scalars()

    assert outcome.disposition == "failed_terminal"
    assert credential not in " ".join(
        str(value) for row in durable_values for value in row if value is not None
    )
    assert all(credential not in payload for payload in musicbrainz_payloads)


def test_new_run_committed_after_current_check_keeps_its_projection(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    original_check = IdentificationWorkRepository.identification_run_is_current
    newer_run_ids: list[str] = []

    def inject_newer_run(repository: IdentificationWorkRepository, run_id: str) -> bool:
        was_current = original_check(repository, run_id)
        if was_current and not newer_run_ids:
            with session_factory() as session:  # type: ignore[operator]
                inventory = InventoryRepository(session).get_by_path(path)
                assert inventory is not None
                newer = IdentificationWorkRepository(session).begin_identification_run(
                    inventory_record_id=inventory.id,
                    resolver_version="race-regression",
                    scoring_policy_version="race-regression",
                    now=now,
                )
                session.commit()
                newer_run_ids.append(newer.id)
        return was_current

    monkeypatch.setattr(
        IdentificationWorkRepository,
        "identification_run_is_current",
        inject_newer_run,
    )
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(AcoustIdLookup(matches=(), retrieved_at=now, from_cache=False)),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    with session_factory() as session:  # type: ignore[operator]
        inventory = InventoryRepository(session).get_by_path(path)
        assert inventory is not None
        current_run_id = session.execute(
            text("select current_identification_run_id from inventory_records where path = :path"),
            {"path": str(path)},
        ).scalar_one()
        older_run = session.execute(
            text("select status, final_disposition from identification_runs where id = :run_id"),
            {"run_id": outcome.run_id},
        ).one()
    assert newer_run_ids
    assert outcome.disposition == "stale_source"
    assert tuple(older_run) == ("superseded", "stale_source")
    assert current_run_id == newer_run_ids[0]
    assert inventory.provider_lookup_state.value == "queued"
    assert inventory.identification_state.value == "queued"
    assert inventory.review_state.value == "not_ready"


def test_identification_service_expands_low_confidence_musicbrainz_fanout_until_exhausted(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()
    recording_ids = tuple(f"00000000-0000-4000-8000-{index:012d}" for index in range(12))
    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id="00000000-0000-4000-8000-100000000000",
                    score=0.50,
                    recording_ids=recording_ids[:6],
                ),
                AcoustIdMatch(
                    acoustid_id="00000000-0000-4000-8000-200000000000",
                    score=0.99,
                    recording_ids=recording_ids[6:],
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )
    musicbrainz = RecordingMusicBrainz(now)

    IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
        maximum_candidates=10,
    ).identify(path)

    assert musicbrainz.calls == [*recording_ids[6:], *recording_ids[:4]]


def test_identification_service_stops_fanout_after_first_high_confidence_candidate(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        inventory = inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        inventory_repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Candidate",
            artist="Candidate Artist",
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()
    recording_ids = tuple(f"00000000-0000-4000-8000-{index:012d}" for index in range(5))
    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(AcoustIdMatch(_ACOUSTID_ID, 0.99, recording_ids),),
            retrieved_at=now,
            from_cache=False,
        )
    )

    class OriginalAlbumMusicBrainz(RecordingMusicBrainz):
        def recording(
            self, recording_id: str, *, is_cancelled: object = None
        ) -> MusicBrainzRecording:
            self.calls.append(recording_id)
            return MusicBrainzRecording(
                recording_id=recording_id,
                title="Candidate",
                artist_credit="Candidate Artist",
                duration_ms=181000,
                releases=(
                    MusicBrainzRelease(
                        release_id=_RELEASE_ID,
                        title="Original Album",
                        date="1981",
                        country="US",
                        status="Official",
                        release_group_id="11111111-1111-4111-8111-111111111111",
                        release_group_title="Original Album",
                        release_group_first_release_date="1981",
                        secondary_types=(),
                        primary_type="Album",
                    ),
                ),
                retrieved_at=self.now,
                from_cache=False,
            )

    musicbrainz = OriginalAlbumMusicBrainz(now)

    IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
        maximum_candidates=5,
    ).identify(path)

    assert musicbrainz.calls == [recording_ids[0]]
    with session_factory() as session:
        musicbrainz_attempts = session.execute(
            text(
                "select count(*) from provider_lookup_attempts a "
                "join provider_lookup_jobs j on j.id = a.provider_lookup_job_id "
                "where j.provider = 'musicbrainz'"
            )
        ).scalar_one()
    assert musicbrainz_attempts == 1


def test_identification_keeps_albumless_recording_match_out_of_review(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "ABBA - Knowing Me, Knowing You.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "albumless.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Knowing Me, Knowing You",
            artist="ABBA",
            album="The Greatest Hits Of 1977",
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()
    recording_id = "599a724f-bcc4-4f18-a15d-ce102dab48cd"
    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(AcoustIdMatch(_ACOUSTID_ID, 0.99, (recording_id,)),),
            retrieved_at=now,
            from_cache=False,
        )
    )

    class AlbumlessMusicBrainz:
        def recording(
            self, requested_id: str, *, is_cancelled: object = None
        ) -> MusicBrainzRecording:
            assert requested_id == recording_id
            return MusicBrainzRecording(
                recording_id=requested_id,
                title="Knowing Me, Knowing You",
                artist_credit="ABBA",
                duration_ms=181000,
                releases=(),
                retrieved_at=now,
                from_cache=False,
            )

    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=AlbumlessMusicBrainz(),
        now=lambda: now,
    ).identify(path)

    assert outcome.disposition == "unresolved"
    assert outcome.candidate_count == 0
    assert "Deep Research" in outcome.summary
    with session_factory() as session:
        assert IdentificationReviewRepository(session).list_queue(limit=25, offset=0) == []


def test_identification_promotes_phil_seymour_original_album_over_compilation_recording(
    tmp_path: Path,
) -> None:
    """A high-scoring compilation recording cannot stop original-album enrichment."""

    now = datetime(2026, 8, 9, tzinfo=UTC)
    path = tmp_path / "Phil Seymour - Precious To Me.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "phil.sqlite3"))
    with session_factory() as session:
        repository = InventoryRepository(session)
        inventory = repository.upsert_discovered_file(
            path=path, size_bytes=1234, modified_time_ns=5678, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Precious to Me",
            artist="Phil Seymour",
            album=None,
            album_artist=None,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date=None,
            genre=None,
            artwork_count=0,
            duration_seconds=172,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=172,
            generated_at=now,
        )
        session.commit()

    compilation_id = "37839fee-5650-425f-b7d7-f6ef80130bdf"
    original_id = "c8ab5183-0950-4638-a72a-f7e3d8fb1a05"

    class PreciousToMeMusicBrainz:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def recording(
            self, recording_id: str, *, is_cancelled: object = None
        ) -> MusicBrainzRecording:
            self.calls.append(recording_id)
            if recording_id == compilation_id:
                release = MusicBrainzRelease(
                    release_id="4719258d-b204-4846-a190-04a301207905",
                    title="Wired for Sound: The 80's",
                    date="2013",
                    country="AU",
                    status="Official",
                    release_group_id="929572b1-ff8b-486e-b2ad-c4d030315b11",
                    release_group_title="Wired for Sound: The 80's",
                    release_group_first_release_date="2013",
                    secondary_types=("Compilation",),
                    primary_type="Album",
                )
                duration_ms = 172000
            else:
                release = MusicBrainzRelease(
                    release_id="6da0f15a-0905-4c07-ac1c-13b0e4e71e16",
                    title="Phil Seymour",
                    date="1980",
                    country="US",
                    status="Official",
                    release_group_id="da9dcedd-585a-41cd-9a1c-c5363fe2c972",
                    release_group_title="Phil Seymour",
                    release_group_first_release_date="1980",
                    secondary_types=(),
                    primary_type="Album",
                )
                duration_ms = 171160
            return MusicBrainzRecording(
                recording_id=recording_id,
                title="Precious to Me",
                artist_credit="Phil Seymour",
                duration_ms=duration_ms,
                releases=(release,),
                retrieved_at=now,
                from_cache=False,
            )

    musicbrainz = PreciousToMeMusicBrainz()

    class PreciousToMeAcoustId:
        def lookup(self, **_kwargs: object) -> AcoustIdLookup:
            return AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.978, (compilation_id, original_id)),),
                retrieved_at=now,
                from_cache=False,
            )

    acoustid = PreciousToMeAcoustId()
    outcome = IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
        maximum_candidates=2,
    ).identify(path)

    assert outcome.disposition == "review_required"
    assert musicbrainz.calls == [compilation_id, original_id]
    with session_factory() as session:
        candidates = IdentificationReviewRepository(session).list_current_candidates(path, limit=10)
    assert candidates[0].album == "Phil Seymour"
    assert candidates[0].provider_recording_id == original_id
    assert "Wired for Sound: The 80's" not in {candidate.album for candidate in candidates}


def test_identification_cancellation_stops_musicbrainz_fanout_and_terminalizes_pending_work(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=181,
            generated_at=now,
        )
        session.commit()

    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id=_ACOUSTID_ID,
                    score=0.94,
                    recording_ids=(_RECORDING_ID, _SECOND_RECORDING_ID),
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )
    musicbrainz = RecordingMusicBrainz(now)
    service = IdentificationService(
        session_factory=session_factory,
        acoustid=acoustid,
        musicbrainz=musicbrainz,
        now=lambda: now,
    )

    outcome = service.identify(path, is_cancelled=lambda: bool(musicbrainz.calls))

    assert outcome.disposition == "cancelled"
    assert musicbrainz.calls == [_RECORDING_ID]
    with session_factory() as session:
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
        attempts = session.execute(
            text(
                "select j.provider, a.status from provider_lookup_attempts a "
                "join provider_lookup_jobs j on j.id = a.provider_lookup_job_id "
                "order by j.provider, j.lookup_key"
            )
        ).all()
        candidate_count = session.execute(
            text("select count(*) from identification_candidates")
        ).scalar_one()
        record = InventoryRepository(session).get_by_path(path)
    assert tuple(run) == ("blocked", "cancelled")
    assert sorted(tuple(row) for row in attempts) == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "succeeded"),
    ]
    assert candidate_count == 0
    assert record is not None
    assert record.identification_state.value == "blocked"


class CancellingAcoustId:
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: object = None,
    ) -> AcoustIdLookup:
        raise ProviderHttpError("Provider request was cancelled.", status=None, retryable=False)


class CancellingMusicBrainz:
    def __init__(self, cancellation_state: list[bool]) -> None:
        self._cancellation_state = cancellation_state

    def recording(self, recording_id: str, *, is_cancelled: object = None) -> MusicBrainzRecording:
        self._cancellation_state[0] = True
        raise ProviderHttpError("Provider request was cancelled.", status=None, retryable=False)


def test_acoustid_transport_cancellation_terminalizes_run_as_cancelled(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=CancellingAcoustId(),
        musicbrainz=UnexpectedMusicBrainz(),
        now=lambda: now,
    ).identify(path, is_cancelled=lambda: True)

    assert outcome.disposition == "cancelled"
    with session_factory() as session:  # type: ignore[operator]
        run = session.execute(
            text("select status, final_disposition from identification_runs")
        ).one()
        lookup_status = session.execute(
            text("select status from provider_lookup_jobs where provider = 'acoustid'")
        ).scalar_one()
    assert tuple(run) == ("blocked", "cancelled")
    assert lookup_status == "blocked"


def test_musicbrainz_transport_cancellation_does_not_persist_failure(tmp_path: Path) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    cancellation_state = [False]
    acoustid = FakeAcoustId(
        AcoustIdLookup(
            matches=(
                AcoustIdMatch(
                    acoustid_id=_ACOUSTID_ID,
                    score=0.94,
                    recording_ids=(_RECORDING_ID,),
                ),
            ),
            retrieved_at=now,
            from_cache=False,
        )
    )
    outcome = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=acoustid,
        musicbrainz=CancellingMusicBrainz(cancellation_state),
        now=lambda: now,
    ).identify(path, is_cancelled=lambda: cancellation_state[0])

    assert outcome.disposition == "cancelled"
    with session_factory() as session:  # type: ignore[operator]
        jobs = session.execute(
            text("select provider, status from provider_lookup_jobs order by provider")
        ).all()
    assert [tuple(row) for row in jobs] == [
        ("acoustid", "succeeded"),
        ("musicbrainz", "blocked"),
    ]


def test_legacy_user_edition_policy_is_safely_normalized_and_excludes_compilations(
    tmp_path: Path,
) -> None:
    session_factory, path, now = _prepare_identification(tmp_path)
    with session_factory() as session:  # type: ignore[operator]
        InventoryRepository(session).mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title="Canonical Song",
            artist="Canonical Artist",
            album="Later Compilation",
            album_artist=None,
            track_number=1,
            track_total=10,
            disc_number=1,
            disc_total=1,
            year=1999,
            date="1999",
            genre="Rock",
            artwork_count=0,
            duration_seconds=181,
            bitrate=320000,
            sample_rate=44100,
            channels=2,
        )
        session.commit()

    releases = (
        MusicBrainzRelease(
            release_id="00000000-0000-4000-8000-000000000001",
            title="Original LP",
            date="1974-09-13",
            country="US",
            status="Official",
            release_group_id="10000000-0000-4000-8000-000000000001",
            release_group_title="Original LP",
            release_group_first_release_date="1974-09-13",
            secondary_types=(),
            primary_type="Album",
        ),
        MusicBrainzRelease(
            release_id="00000000-0000-4000-8000-000000000002",
            title="Original Single",
            date="1973-12-01",
            country="US",
            status="Official",
            release_group_id="10000000-0000-4000-8000-000000000002",
            release_group_title="Original Single",
            release_group_first_release_date="1973-12-01",
            secondary_types=(),
            primary_type="Single",
        ),
        MusicBrainzRelease(
            release_id="00000000-0000-4000-8000-000000000003",
            title="Later Compilation",
            date="1999-01-01",
            country="US",
            status="Official",
            release_group_id="10000000-0000-4000-8000-000000000003",
            release_group_title="Later Compilation",
            release_group_first_release_date="1999-01-01",
            secondary_types=("Compilation",),
            primary_type="Album",
        ),
        MusicBrainzRelease(
            release_id="00000000-0000-4000-8000-000000000004",
            title="Unrelated Reissue",
            date="2005-01-01",
            country="GB",
            status="Official",
            release_group_id="10000000-0000-4000-8000-000000000004",
            release_group_title="Unrelated Reissue",
            release_group_first_release_date="2005-01-01",
            secondary_types=(),
            primary_type="Album",
        ),
    )
    service = IdentificationService(
        session_factory=session_factory,  # type: ignore[arg-type]
        acoustid=FakeAcoustId(
            AcoustIdLookup(
                matches=(AcoustIdMatch(_ACOUSTID_ID, 0.94, (_RECORDING_ID,)),),
                retrieved_at=now,
                from_cache=False,
            )
        ),
        musicbrainz=FakeMusicBrainz(
            MusicBrainzRecording(
                recording_id=_RECORDING_ID,
                title="Canonical Song",
                artist_credit="Canonical Artist",
                duration_ms=181000,
                releases=releases,
                retrieved_at=now,
                from_cache=False,
            )
        ),
        now=lambda: now,
        original_album_policy="prefer_user_edition",
    )

    outcome = service.identify(path)

    with session_factory() as session:  # type: ignore[operator]
        candidates = session.execute(
            text("select album, rank from identification_candidates order by rank")
        ).all()
        scoring_policy = session.execute(
            text("select scoring_policy_version from identification_runs")
        ).scalar_one()
    assert outcome.candidate_count == 2
    assert tuple(candidates[0]) == ("Original LP", 1)
    assert "Later Compilation" not in {row[0] for row in candidates}
    assert "Original Single" not in {row[0] for row in candidates}
    assert len(candidates) == 2
    assert scoring_policy == "conservative-v4-earliest_album-primary_only-feat"
