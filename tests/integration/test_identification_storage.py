"""Normalized fingerprint and identification-run persistence contracts."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import HEAD_REVISION

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import ProviderArtistAliasModel
from beatneat.db.repositories import InventoryRepository, normalize_path
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem


def test_provider_retry_backoff_is_durable_exponential_and_queryable(tmp_path: Path) -> None:
    now = datetime(2026, 8, 30, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        first = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        work.finish_provider_lookup(
            first.id,
            attempt_id=first.attempt_id,
            status="failed_retryable",
            error="temporary provider failure [network]",
            now=now,
        )
        first_retry_at = work.next_provider_retry_at(fingerprint.id)
        assert first_retry_at is not None
        assert now + timedelta(seconds=30) <= first_retry_at <= now + timedelta(seconds=35)
        assert work.list_provider_retries(now=now, due_only=True) == ()
        due_retry = work.list_provider_retries(now=first_retry_at, due_only=True)[0]
        assert due_retry.path == str(path)
        assert due_retry.priority_score == 44
        assert "album missing" in due_retry.priority_reason
        assert due_retry.failure_kind == "network"
        assert (
            work.list_provider_retries(
                now=first_retry_at,
                due_only=True,
                normalized_paths=(normalize_path(tmp_path / "different.mp3"),),
            )
            == ()
        )
        assert work.list_provider_retries(
            now=first_retry_at,
            due_only=True,
            normalized_paths=(normalize_path(path),),
        ) == (due_retry,)
        assert (
            work.list_provider_retries(
                now=first_retry_at,
                due_only=True,
                included_providers=(),
            )
            == ()
        )
        assert work.list_provider_retries(
            now=first_retry_at,
            due_only=True,
            included_providers=("AcoustID",),
        ) == (due_retry,)
        assert work.provider_retry_provider_names(now=first_retry_at, due_only=True) == (
            "acoustid",
        )
        assert work.provider_retry_path_counts(now=now) == (1, 0)
        assert work.provider_retry_path_counts(now=first_retry_at) == (1, 1)
        assert work.provider_retry_failure_kind_counts() == {"network": 1}

        second = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=first_retry_at,
        )
        work.finish_provider_lookup(
            second.id,
            attempt_id=second.attempt_id,
            status="failed_retryable",
            error="MusicBrainz search failed with HTTP network error.",
            now=first_retry_at,
        )
        second_retry_at = work.next_provider_retry_at(fingerprint.id)
        assert second_retry_at is not None
        legacy_network_retry = work.list_provider_retries(
            now=second_retry_at,
            due_only=True,
        )[0]
        assert legacy_network_retry.failure_kind == "network"
        assert work.provider_retry_failure_kind_counts() == {"network": 1}

        third = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=second_retry_at,
        )
        work.finish_provider_lookup(
            third.id,
            attempt_id=third.attempt_id,
            status="failed_retryable",
            error="Identification was interrupted by application shutdown and can be retried.",
            now=second_retry_at,
        )
        third_retry_at = work.next_provider_retry_at(fingerprint.id)
        assert third_retry_at is not None
        interrupted_retry = work.list_provider_retries(now=third_retry_at, due_only=True)[0]
        assert interrupted_retry.failure_kind == "cancelled"
        assert work.provider_retry_failure_kind_counts() == {"cancelled": 1}
        session.commit()

    first_delay = first_retry_at - now
    second_delay = second_retry_at - first_retry_at
    assert second_delay >= first_delay * 2


def test_provider_artist_alias_graph_persists_names_by_stable_identity(tmp_path: Path) -> None:
    now = datetime(2026, 8, 31, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=None,
            provider="musicbrainz",
            result_kind="recording",
            external_id="12345678-1234-4234-9234-123456789abc",
            payload={
                "artist_identities": [
                    {
                        "artist_id": "11111111-1111-4111-8111-111111111111",
                        "credited_name": "Little Peggy March",
                        "canonical_name": "Peggy March",
                        "sort_name": "March, Peggy",
                        "aliases": ["Peggy March"],
                    }
                ]
            },
            from_cache=False,
            retrieved_at=now,
        )
        session.commit()
        aliases = work.provider_artist_aliases(
            provider="musicbrainz",
            provider_artist_ids=("11111111-1111-4111-8111-111111111111",),
        )
        reverse_aliases = work.provider_artist_aliases_for_name(
            provider="musicbrainz",
            alias="Peggy & March",
        )

    assert aliases == ("Little Peggy March", "March, Peggy", "Peggy March")
    assert reverse_aliases == ()


def test_only_a_newer_answer_can_refresh_a_provider_artist_spelling(tmp_path: Path) -> None:
    tick = datetime(2026, 8, 31, tzinfo=UTC)
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with factory.begin() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3", size_bytes=10, modified_time_ns=20, status="ok"
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=tick,
        )
        run_id = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=tick,
        ).id

    def answer(at: datetime, spelling: str) -> tuple[str, ...]:
        with factory.begin() as session:
            work = IdentificationWorkRepository(session)
            work.store_provider_result(
                identification_run_id=run_id,
                provider_lookup_job_id=None,
                provider="musicbrainz",
                result_kind="recording",
                external_id="recording",
                payload={
                    "artist_identities": [
                        {"artist_id": "group", "credited_name": "A and B", "aliases": [spelling]}
                    ]
                },
                from_cache=False,
                retrieved_at=at,
            )
            return work.provider_artist_aliases(
                provider="musicbrainz", provider_artist_ids=("group",)
            )

    # The last spelling in one answer wins. Separate answers can arrive out of order,
    # even with an identical retrieval time supplied by the provider's clock.
    assert answer(tick, "A & B") == ("A & B",)
    assert answer(tick, "A + B") == ("A & B",)
    assert answer(tick - timedelta(microseconds=1), "A + B") == ("A & B",)
    assert answer(tick + timedelta(microseconds=1), "A + B") == ("A + B",)
    assert answer(tick, "A & B") == ("A + B",)


def test_provider_artist_alias_reverse_lookup_requires_one_stable_identity(tmp_path: Path) -> None:
    now = datetime(2026, 9, 1, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory.begin() as session:
        session.add_all(
            [
                ProviderArtistAliasModel(
                    provider="musicbrainz",
                    provider_artist_id="artist-1",
                    normalized_alias="theyoungrascals",
                    alias="The Young Rascals",
                    retrieved_at=now,
                ),
                ProviderArtistAliasModel(
                    provider="musicbrainz",
                    provider_artist_id="artist-1",
                    normalized_alias="therascals",
                    alias="The Rascals",
                    retrieved_at=now,
                ),
            ]
        )
    with session_factory() as session:
        work = IdentificationWorkRepository(session)
        assert work.provider_artist_aliases_for_name(
            provider="musicbrainz", alias="The Young Rascals"
        ) == ("The Rascals", "The Young Rascals")

    with session_factory.begin() as session:
        session.add(
            ProviderArtistAliasModel(
                provider="musicbrainz",
                provider_artist_id="artist-2",
                normalized_alias="theyoungrascals",
                alias="The Young Rascals",
                retrieved_at=now,
            )
        )
    with session_factory() as session:
        assert (
            IdentificationWorkRepository(session).provider_artist_aliases_for_name(
                provider="musicbrainz", alias="The Young Rascals"
            )
            == ()
        )


@pytest.mark.parametrize(
    "delete_statement",
    (
        "delete from provider_lookup_jobs",
        "delete from identification_runs",
        "delete from inventory_records",
        "delete from provider_lookup_attempts",
        "delete from provider_results",
        "delete from candidate_evidence",
        "delete from identification_candidates",
    ),
)
def test_normalized_history_anchors_cannot_be_hard_deleted(
    tmp_path: Path, delete_statement: str
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    path = tmp_path / "song.mp3"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=path,
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        work.finish_provider_lookup(
            job.id,
            attempt_id=job.attempt_id,
            status="no_match",
            now=now,
        )
        work.store_provider_result(
            identification_run_id=run.id,
            provider_lookup_job_id=job.id,
            provider="acoustid",
            result_kind="fingerprint_match",
            external_id="aid-1",
            payload={"score": 0.9},
            from_cache=False,
            retrieved_at=now,
        )
        IdentificationReviewRepository(session).replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="acoustid+musicbrainz",
                    provider_recording_id="recording-1",
                    provider_release_id=None,
                    title="Candidate",
                    artist="Artist",
                    album=None,
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.8,
                    rank=1,
                    query_summary="Synthetic immutable-history candidate.",
                    retrieved_at=now,
                    evidence=(
                        EvidenceItem(
                            source="AcoustID",
                            kind="fingerprint",
                            supports=True,
                            weight=0.8,
                            summary="Synthetic evidence.",
                            source_url=None,
                            retrieved_at=now,
                        ),
                    ),
                ),
            ),
            identification_run_id=run.id,
        )
        session.commit()

        with pytest.raises(IntegrityError, match="history"):
            session.execute(text(delete_statement))
            session.commit()
        session.rollback()

        assert session.execute(text("select count(*) from inventory_records")).scalar_one() == 1
        assert session.execute(text("select count(*) from identification_runs")).scalar_one() == 1
        assert session.execute(text("select count(*) from provider_lookup_jobs")).scalar_one() == 1
        assert (
            session.execute(text("select count(*) from provider_lookup_attempts")).scalar_one() == 1
        )
        assert session.execute(text("select count(*) from provider_results")).scalar_one() == 1
        assert (
            session.execute(text("select count(*) from identification_candidates")).scalar_one()
            == 1
        )
        assert session.execute(text("select count(*) from candidate_evidence")).scalar_one() == 1


@pytest.mark.parametrize("anchor", ("fingerprint", "identification_run"))
def test_childless_normalized_history_anchors_cannot_be_hard_deleted(
    tmp_path: Path, anchor: str
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "childless.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="childless-fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        if anchor == "identification_run":
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version="anchor-test",
                scoring_policy_version="anchor-test",
                now=now,
            )
            delete_statement = "delete from identification_runs where id = :anchor_id"
            anchor_id: object = run.id
        else:
            delete_statement = "delete from fingerprints where id = :anchor_id"
            anchor_id = fingerprint.id
        session.commit()

        with pytest.raises(IntegrityError, match="history"):
            session.execute(text(delete_statement), {"anchor_id": anchor_id})
            session.commit()
        session.rollback()


def test_normalized_identification_schema_is_additive_and_conservative(tmp_path: Path) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    session_factory = create_session_factory(engine)
    song = tmp_path / "song.mp3"
    with session_factory() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song,
            size_bytes=10,
            modified_time_ns=20,
            status="pending",
        )
        session.commit()

    tables = set(inspect(engine).get_table_names())
    inventory_columns = {
        column["name"] for column in inspect(engine).get_columns("inventory_records")
    }
    with engine.connect() as connection:
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()
        row_count = connection.execute(text("select count(*) from inventory_records")).scalar_one()
        defaults = connection.execute(
            text(
                """
                select provider_lookup_state, recording_confidence_band,
                       release_confidence_score, release_confidence_band
                from inventory_records
                """
            )
        ).one()

    assert {
        "fingerprints",
        "identification_runs",
        "provider_lookup_jobs",
        "provider_results",
    } <= tables
    assert {
        "provider_lookup_state",
        "current_fingerprint_id",
        "current_identification_run_id",
        "recording_confidence_band",
        "release_confidence_score",
        "release_confidence_band",
        "pipeline_updated_at",
    } <= inventory_columns
    assert revision == HEAD_REVISION
    assert row_count == 1
    assert tuple(defaults) == ("not_started", "unmatched", None, "unmatched")


def test_fingerprint_persistence_rejects_boolean_duration(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        with pytest.raises(ValueError, match="positive finite"):
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload="fingerprint",
                duration_seconds=True,
                generated_at=datetime(2026, 7, 25, tzinfo=UTC),
            )


def test_attach_fingerprint_rejects_oversized_payload(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )

        with pytest.raises(ValueError, match="at most 1000000"):
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload="A" * 1_000_001,
                duration_seconds=180,
                generated_at=datetime(2026, 7, 25, tzinfo=UTC),
            )


def test_fingerprints_and_provider_work_are_deduplicated_without_raw_cache_keys(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        first = inventory.upsert_discovered_file(
            path=tmp_path / "first.mp3",
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        second = inventory.upsert_discovered_file(
            path=tmp_path / "second.mp3",
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        first_fingerprint = work.attach_fingerprint(
            inventory_record_id=first.id,
            fingerprint_payload="AQAA-long-raw-fingerprint",
            duration_seconds=181.25,
            generated_at=now,
        )
        second_fingerprint = work.attach_fingerprint(
            inventory_record_id=second.id,
            fingerprint_payload="AQAA-long-raw-fingerprint",
            duration_seconds=181.25,
            generated_at=now,
        )
        first_job = work.enqueue_provider_lookup(
            fingerprint_id=first_fingerprint.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="AcoustID fingerprint lookup (credentials omitted)",
            now=now,
        )
        second_job = work.enqueue_provider_lookup(
            fingerprint_id=second_fingerprint.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="AcoustID fingerprint lookup (credentials omitted)",
            now=now,
        )
        session.commit()

    assert first_fingerprint.id == second_fingerprint.id
    assert first_job.id == second_job.id
    assert len(first_job.lookup_key) == 64
    assert "AQAA" not in first_job.lookup_key
    with engine.connect() as connection:
        assert connection.execute(text("select count(*) from fingerprints")).scalar_one() == 1
        assert (
            connection.execute(text("select count(*) from provider_lookup_jobs")).scalar_one() == 1
        )
        projection = connection.execute(
            text(
                """
                select fingerprint_state, provider_lookup_state, current_fingerprint_id
                from inventory_records order by id
                """
            )
        ).all()
    assert projection == [
        ("ready", "queued", first_fingerprint.id),
        ("ready", "queued", first_fingerprint.id),
    ]


def test_identification_run_captures_immutable_file_snapshot_without_claiming_result(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=1234,
            modified_time_ns=5678,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=90,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        with pytest.raises(ValueError, match="credentials"):
            work.store_provider_result(
                identification_run_id=run.id,
                provider_lookup_job_id=None,
                provider="musicbrainz",
                result_kind="recording",
                external_id="synthetic-recording",
                payload={"headers": {"Authorization": "Bearer synthetic"}},
                from_cache=False,
                retrieved_at=now,
            )
        with pytest.raises(ValueError, match="credentials"):
            work.store_provider_result(
                identification_run_id=run.id,
                provider_lookup_job_id=None,
                provider="musicbrainz",
                result_kind="recording",
                external_id="synthetic-recording",
                payload={"matrix": [[{"accessToken": "synthetic"}]]},
                from_cache=False,
                retrieved_at=now,
            )
        session.commit()

    assert run.fingerprint_id == fingerprint.id
    assert run.source_size_bytes == 1234
    assert run.source_modified_time_ns == 5678
    assert run.status == "queued"
    with engine.connect() as connection:
        projection = connection.execute(
            text(
                """
                select current_identification_run_id, provider_lookup_state,
                       identification_state, confidence_score, review_state
                from inventory_records
                """
            )
        ).one()
    assert tuple(projection) == (run.id, "queued", "queued", None, "not_ready")


def test_changed_file_resets_current_identification_but_preserves_history(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    path = tmp_path / "song.mp3"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory_repository = InventoryRepository(session)
        inventory = inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="old-fingerprint",
            duration_seconds=90,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        inventory_repository.upsert_discovered_file(
            path=path,
            size_bytes=101,
            modified_time_ns=201,
            status="pending",
        )
        session.commit()

    with engine.connect() as connection:
        projection = connection.execute(
            text(
                """
                select current_fingerprint_id, current_identification_run_id, fingerprint,
                       fingerprint_state, provider_lookup_state, identification_state,
                       confidence_score, review_state, candidate_count
                from inventory_records
                """
            )
        ).one()
        historical_runs = (
            connection.execute(text("select id from identification_runs")).scalars().all()
        )
    assert tuple(projection) == (
        None,
        None,
        None,
        "not_started",
        "not_started",
        "not_started",
        None,
        "not_ready",
        0,
    )
    assert historical_runs == [run.id]


def test_stale_run_enqueue_does_not_overwrite_current_projection(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=90,
            generated_at=now,
        )
        stale_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        current_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        session.execute(
            text(
                "update inventory_records set provider_lookup_state = 'no_match' "
                "where id = :inventory_id"
            ),
            {"inventory_id": inventory.id},
        )
        work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=stale_run.id,
            provider="musicbrainz",
            lookup_kind="recording",
            lookup_identity="12345678-1234-4234-9234-123456789abc",
            request_summary="stale run lookup",
            now=now,
        )
        session.commit()
        projection = session.execute(
            text(
                "select current_identification_run_id, provider_lookup_state "
                "from inventory_records where id = :inventory_id"
            ),
            {"inventory_id": inventory.id},
        ).one()

    assert tuple(projection) == (current_run.id, "no_match")


def test_source_change_makes_legacy_review_candidate_unapprovable(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(
            path,
            (
                CandidateProposal(
                    provider="synthetic",
                    provider_recording_id="recording-1",
                    provider_release_id=None,
                    title="Candidate",
                    artist="Artist",
                    album=None,
                    release_group_id=None,
                    release_date=None,
                    original_release_date=None,
                    edition=None,
                    source_url=None,
                    confidence_score=0.8,
                    rank=1,
                    query_summary="Legacy proposal before source change.",
                    retrieved_at=now,
                    evidence=(),
                ),
            ),
        )[0]
        inventory.upsert_discovered_file(
            path=path,
            size_bytes=101,
            modified_time_ns=201,
            status="ok",
        )
        session.commit()

        with pytest.raises(ValueError, match="no longer actionable"):
            review.approve_candidate(path, candidate.id)


def test_new_successful_fingerprint_invalidates_current_projection_but_preserves_run(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    now = datetime(2026, 7, 25, tzinfo=UTC)
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=100,
            modified_time_ns=200,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        first = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="old-fingerprint",
            duration_seconds=90,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        second = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="new-fingerprint",
            duration_seconds=91,
            generated_at=now,
        )
        session.commit()
        projection = session.execute(
            text(
                "select current_fingerprint_id, current_identification_run_id, "
                "provider_lookup_state, identification_state, review_state, candidate_count "
                "from inventory_records where id = :inventory_id"
            ),
            {"inventory_id": inventory.id},
        ).one()
        historical_runs = (
            session.execute(text("select id from identification_runs")).scalars().all()
        )

    assert first.id != second.id
    assert tuple(projection) == (second.id, None, "not_started", "not_started", "not_ready", 0)
    assert historical_runs == [run.id]


def test_recover_interrupted_identification_terminalizes_current_work(tmp_path: Path) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        session.commit()

    with session_factory() as session:
        recovered = IdentificationWorkRepository(session).recover_interrupted(now=now)
        session.commit()
    assert recovered == 1
    with session_factory() as session:
        assert IdentificationWorkRepository(session).recover_interrupted(now=now) == 0

    with session_factory() as session:
        run_row = session.execute(
            text(
                "select status, final_disposition, summary, completed_at "
                "from identification_runs where id = :id"
            ),
            {"id": run.id},
        ).one()
        attempt_row = session.execute(
            text("select status, error, completed_at from provider_lookup_attempts where id = :id"),
            {"id": job.attempt_id},
        ).one()
        job_row = session.execute(
            text("select status, last_error from provider_lookup_jobs where id = :id"),
            {"id": job.id},
        ).one()
        inventory_row = InventoryRepository(session).get_by_path(tmp_path / "song.mp3")
    summary = "Identification was interrupted by application shutdown and can be retried."
    assert tuple(run_row[:3]) == ("failed", "failed_retryable", summary)
    assert run_row.completed_at is not None
    assert tuple(attempt_row[:2]) == ("failed_retryable", summary)
    assert attempt_row.completed_at is not None
    assert tuple(job_row) == ("failed_retryable", summary)
    assert inventory_row is not None
    assert inventory_row.identification_state.value == "failed"
    assert inventory_row.provider_lookup_state.value == "failed_retryable"


def test_recover_interrupted_fingerprint_requeues_only_running_identity(tmp_path: Path) -> None:
    now = datetime(2026, 8, 3, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    running_path = tmp_path / "running.mp3"
    ready_path = tmp_path / "ready.mp3"
    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=running_path,
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        inventory.mark_fingerprint_running(running_path)
        ready = inventory.upsert_discovered_file(
            path=ready_path,
            size_bytes=11,
            modified_time_ns=21,
            status="ok",
        )
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=ready.id,
            fingerprint_payload="completed-fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        session.commit()

    with session_factory() as session:
        assert IdentificationWorkRepository(session).recover_interrupted(now=now) == 1
        session.commit()

    with session_factory() as session:
        running = InventoryRepository(session).get_by_path(running_path)
        ready = InventoryRepository(session).get_by_path(ready_path)
    assert running is not None and running.fingerprint_state.value == "queued"
    assert running.unresolved_reason is not None and "queued to retry" in running.unresolved_reason
    assert ready is not None and ready.fingerprint_state.value == "ready"


def test_terminal_provider_attempt_rejects_reopen_and_duplicate_finish_without_job_mutation(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        work.mark_provider_lookup_running(
            job.id,
            attempt_id=job.attempt_id,
            identification_run_id=run.id,
            now=now,
        )
        work.finish_provider_lookup(
            job.id,
            attempt_id=job.attempt_id,
            status="succeeded",
            now=now,
        )
        session.commit()

        with pytest.raises(ValueError, match="already terminal"):
            work.mark_provider_lookup_running(
                job.id,
                attempt_id=job.attempt_id,
                identification_run_id=run.id,
                now=now,
            )
        session.commit()
        after_reopen = session.execute(
            text(
                "select j.status, j.attempt_count, j.last_error, a.status, a.completed_at "
                "from provider_lookup_jobs j join provider_lookup_attempts a "
                "on a.provider_lookup_job_id = j.id where j.id = :id"
            ),
            {"id": job.id},
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="failed_terminal",
                error="duplicate terminalization",
                now=now,
            )
        session.commit()
        after_duplicate = session.execute(
            text(
                "select j.status, j.attempt_count, j.last_error, a.status, a.completed_at "
                "from provider_lookup_jobs j join provider_lookup_attempts a "
                "on a.provider_lookup_job_id = j.id where j.id = :id"
            ),
            {"id": job.id},
        ).one()

        before_shared_reopen = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()
        with pytest.raises(ValueError, match="already terminal"):
            work.mark_provider_lookup_running(
                job.id,
                attempt_id=None,
                identification_run_id=run.id,
                now=now,
            )
        session.commit()
        after_shared_reopen = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.finish_provider_lookup(
                job.id,
                attempt_id=None,
                status="failed_terminal",
                error="duplicate terminalization",
                now=now,
            )
        session.commit()
        after_shared_finish = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()

    assert tuple(after_reopen[:4]) == ("succeeded", 1, None, "succeeded")
    assert after_reopen.completed_at is not None
    assert tuple(after_duplicate) == tuple(after_reopen)
    assert tuple(after_shared_reopen) == tuple(before_shared_reopen)
    assert tuple(after_shared_finish) == tuple(before_shared_reopen)


def test_terminal_identification_run_rejects_reopen_and_refinish_without_projection_mutation(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="unresolved",
            summary="Identification completed without an actionable candidate.",
            now=now,
        )
        session.commit()

        before_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        before_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.mark_identification_running(run.id, now=now)
        session.commit()
        after_reopen_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        after_reopen_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.finish_identification_run(
                run.id,
                status="failed",
                final_disposition="failed_terminal",
                summary="Duplicate terminalization must not mutate history.",
                now=now,
            )
        session.commit()
        after_refinish_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        after_refinish_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()

    assert tuple(after_reopen_run) == tuple(before_run)
    assert tuple(after_reopen_inventory) == tuple(before_inventory)
    assert tuple(after_refinish_run) == tuple(before_run)
    assert tuple(after_refinish_inventory) == tuple(before_inventory)


def test_terminal_identification_run_rejects_new_provider_work_without_mutation(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        shared_job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        work.finish_identification_run(
            run.id,
            status="completed",
            final_disposition="unresolved",
            summary="Identification completed without an actionable candidate.",
            now=now,
        )
        session.commit()

        before_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        before_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()
        before_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": shared_job.id}
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.mark_provider_lookup_running(
                shared_job.id,
                attempt_id=None,
                identification_run_id=run.id,
                now=now,
            )
        session.commit()

        with pytest.raises(ValueError, match="already terminal"):
            work.enqueue_provider_lookup(
                fingerprint_id=fingerprint.id,
                identification_run_id=run.id,
                provider="acoustid",
                lookup_kind="fingerprint",
                request_summary="credential-free summary",
                now=now,
            )
        session.commit()

        with pytest.raises(ValueError, match="already terminal"):
            work.store_provider_result(
                identification_run_id=run.id,
                provider_lookup_job_id=None,
                provider="acoustid",
                result_kind="fingerprint_match",
                external_id="result-id",
                payload={"score": 0.9},
                from_cache=False,
                retrieved_at=now,
            )
        session.commit()

        after_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        after_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()
        after_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": shared_job.id}
        ).one()
        attempt_count = session.execute(
            text("select count(*) from provider_lookup_attempts where identification_run_id = :id"),
            {"id": run.id},
        ).scalar_one()
        result_count = session.execute(
            text("select count(*) from provider_results where identification_run_id = :id"),
            {"id": run.id},
        ).scalar_one()

    assert tuple(after_run) == tuple(before_run)
    assert tuple(after_inventory) == tuple(before_inventory)
    assert tuple(after_job) == tuple(before_job)
    assert attempt_count == 0
    assert result_count == 0


def test_identification_run_rejects_terminalization_with_pending_provider_attempts(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        session.commit()

        before_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        before_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()
        before_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()
        before_attempt = session.execute(
            text("select * from provider_lookup_attempts where id = :id"),
            {"id": job.attempt_id},
        ).one()

        with pytest.raises(ValueError, match="pending provider attempts"):
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition="unresolved",
                summary="Run must not finish before its provider work.",
                now=now,
            )
        session.commit()

        after_run = session.execute(
            text("select * from identification_runs where id = :id"), {"id": run.id}
        ).one()
        after_inventory = session.execute(
            text("select * from inventory_records where id = :id"), {"id": inventory.id}
        ).one()
        after_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()
        after_attempt = session.execute(
            text("select * from provider_lookup_attempts where id = :id"),
            {"id": job.attempt_id},
        ).one()

    assert tuple(after_run) == tuple(before_run)
    assert tuple(after_inventory) == tuple(before_inventory)
    assert tuple(after_job) == tuple(before_job)
    assert tuple(after_attempt) == tuple(before_attempt)


def test_provider_attempt_rejects_finish_when_parent_run_is_terminal(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        inventory = InventoryRepository(session).upsert_discovered_file(
            path=tmp_path / "song.mp3",
            size_bytes=10,
            modified_time_ns=20,
            status="ok",
        )
        work = IdentificationWorkRepository(session)
        fingerprint = work.attach_fingerprint(
            inventory_record_id=inventory.id,
            fingerprint_payload="fingerprint",
            duration_seconds=10,
            generated_at=now,
        )
        run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=run.id,
            provider="acoustid",
            lookup_kind="fingerprint",
            request_summary="credential-free summary",
            now=now,
        )
        session.execute(
            text(
                "update identification_runs set status = 'completed', "
                "final_disposition = 'unresolved', summary = 'forced terminal state', "
                "completed_at = :now where id = :id"
            ),
            {"id": run.id, "now": now.isoformat()},
        )
        session.commit()

        before_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()
        before_attempt = session.execute(
            text("select * from provider_lookup_attempts where id = :id"),
            {"id": job.attempt_id},
        ).one()

        with pytest.raises(ValueError, match="already terminal"):
            work.finish_provider_lookup(
                job.id,
                attempt_id=job.attempt_id,
                status="succeeded",
                now=now,
            )
        session.commit()

        after_job = session.execute(
            text("select * from provider_lookup_jobs where id = :id"), {"id": job.id}
        ).one()
        after_attempt = session.execute(
            text("select * from provider_lookup_attempts where id = :id"),
            {"id": job.attempt_id},
        ).one()

    assert tuple(after_job) == tuple(before_job)
    assert tuple(after_attempt) == tuple(before_attempt)
