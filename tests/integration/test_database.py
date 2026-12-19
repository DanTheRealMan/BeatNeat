"""SQLite persistence behavior tests."""

import importlib
import json
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Column, Engine, Integer, Table, create_engine, event, inspect, text
from sqlalchemy.orm import Session
from tests.migration_head import HEAD_REVISION

from beatneat.db import sqlite_library
from beatneat.db.engine import (
    create_database,
    create_session_factory,
    managed_session,
    sqlite_journal_mode,
)
from beatneat.db.models import Base, ProviderCacheEntryModel, ScanJobModel
from beatneat.db.repositories import (
    InventoryRepository,
    ProviderCacheRepository,
    RootRepository,
    ScanJobRepository,
)
from beatneat.db.written_twin_repository import WrittenTwinRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.pipeline import ReviewState
from beatneat.domain.scope import OperationScope, ScanRoot


def _migration_config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


@pytest.mark.parametrize(
    ("name", "decoded"), [("library%%20copy", "library% copy"), ("library%20copy", "library copy")]
)
def test_literal_database_filename_is_not_url_decoded(
    tmp_path: Path, name: str, decoded: str
) -> None:
    requested = tmp_path / f"{name}.sqlite3"
    alternate = tmp_path / f"{decoded}.sqlite3"
    engine = create_database(requested)
    try:
        assert not alternate.exists()
        assert requested.is_file()
        assert engine.url.database == str(requested)
    finally:
        engine.dispose()
    reopened = create_database(str(requested))
    try:
        assert reopened.url.database == str(requested)
        assert not alternate.exists()
    finally:
        reopened.dispose()


def test_create_database_applies_alembic_head_to_fresh_database(tmp_path: Path) -> None:
    """Fresh SQLite files are stamped by the packaged migration environment."""
    engine = create_database(tmp_path / "inventory.sqlite3")

    table_names = set(inspect(engine).get_table_names())
    with engine.connect() as connection:
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()

    assert revision == HEAD_REVISION
    assert "ix_identification_runs_fingerprint_status" in {
        item["name"] for item in inspect(engine).get_indexes("identification_runs")
    }
    assert "ix_inventory_records_current_fingerprint" in {
        item["name"] for item in inspect(engine).get_indexes("inventory_records")
    }
    assert inspect(engine).get_pk_constraint("review_execution_snapshots")[
        "constrained_columns"
    ] == ["manifest_id"]
    assert {
        "alembic_version",
        "scan_roots",
        "inventory_records",
        "scan_jobs",
        "provider_cache_entries",
        "provider_artist_aliases",
        "provider_lookup_attempts",
        "mutation_journal",
        "review_decisions",
        "artwork_transaction_events",
        "bulk_file_transaction_events",
        "duplicate_recovery_events",
    } <= table_names


@pytest.mark.migration_round_trip
def test_fingerprint_reuse_index_upgrade_downgrade_round_trip(tmp_path: Path) -> None:
    """The additive cohort lookup index can be removed and recreated without schema drift."""

    database_path = tmp_path / "fingerprint-index.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0049_review_decision_origin")

    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "ix_identification_runs_fingerprint_status" not in {
        item["name"] for item in inspect(engine).get_indexes("identification_runs")
    }
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "ix_identification_runs_fingerprint_status" in {
        item["name"] for item in inspect(engine).get_indexes("identification_runs")
    }
    engine.dispose()

    command.downgrade(config, "0049_review_decision_origin")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "ix_identification_runs_fingerprint_status" not in {
        item["name"] for item in inspect(engine).get_indexes("identification_runs")
    }
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()
        query_plan = connection.exec_driver_sql(
            "EXPLAIN QUERY PLAN "
            "SELECT candidate.id FROM identification_candidates AS candidate "
            "JOIN identification_runs AS run ON run.id = candidate.identification_run_id "
            "WHERE run.fingerprint_id = ? AND run.status = 'completed'",
            (1,),
        ).all()
    assert revision == HEAD_REVISION
    assert "ix_identification_runs_fingerprint_status" in {
        item["name"] for item in inspect(engine).get_indexes("identification_runs")
    }
    assert any("ix_identification_runs_fingerprint_status" in str(row[3]) for row in query_plan)
    engine.dispose()


@pytest.mark.migration_round_trip
def test_provider_retry_inventory_join_index_upgrade_downgrade_round_trip(
    tmp_path: Path,
) -> None:
    """The provider retry queue joins current inventory by an indexed fingerprint."""

    database_path = tmp_path / "provider-retry-index.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0050_identification_fingerprint_reuse_index")

    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "ix_inventory_records_current_fingerprint" not in {
        item["name"] for item in inspect(engine).get_indexes("inventory_records")
    }
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        query_plan = connection.exec_driver_sql(
            "EXPLAIN QUERY PLAN "
            "SELECT inventory.path FROM provider_lookup_jobs AS job "
            "JOIN inventory_records AS inventory "
            "ON inventory.current_fingerprint_id = job.fingerprint_id "
            "WHERE job.status = 'failed_retryable' "
            "AND job.next_attempt_at IS NOT NULL",
        ).all()
    assert "ix_inventory_records_current_fingerprint" in {
        item["name"] for item in inspect(engine).get_indexes("inventory_records")
    }
    assert any("ix_inventory_records_current_fingerprint" in str(row[3]) for row in query_plan)
    engine.dispose()

    command.downgrade(config, "0050_identification_fingerprint_reuse_index")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "ix_inventory_records_current_fingerprint" not in {
        item["name"] for item in inspect(engine).get_indexes("inventory_records")
    }
    engine.dispose()


_WRITTEN_TWIN_INDEXES = {
    # 0.8.x (part Z, migration 0091): a compressed event's source facts are indexed columns.
    # 0.8.36 (part JX, migration 0096): every event has them, and the JSON expression indexes of
    # 0056 (NULL for every compressed payload) are gone.
    "file_transaction_events": {
        "ix_file_event_committed_apply_before",
        "ix_file_event_undo_parent",
    },
    "artwork_transaction_events": {
        "ix_artwork_event_committed_apply_before",
        "ix_artwork_event_undo_parent",
    },
    "audio_repair_receipts": {"ix_audio_repair_receipts_before"},
}


def _written_twin_indexes(engine: Engine) -> set[str]:
    # SQLAlchemy does not reflect expression indexes; SQLite's catalog lists every index.
    with engine.connect() as connection:
        names = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).scalars()
        return set(names) & set().union(*_WRITTEN_TWIN_INDEXES.values())


@pytest.mark.migration_round_trip
def test_written_twin_lookup_indexes_round_trip_and_serve_every_lookup(tmp_path: Path) -> None:
    """0.7.36: the written-twin lookups read the new indexes, never every event payload."""

    database_path = tmp_path / "written-twin-index.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0055_transaction_event_time_indexes")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _written_twin_indexes(engine) == set()
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    expected = set().union(*_WRITTEN_TWIN_INDEXES.values())
    assert _written_twin_indexes(engine) == expected
    statements: list[tuple[str, object]] = []

    def capture(*arguments: object) -> None:
        statements.append((str(arguments[2]), arguments[3]))

    event.listen(engine, "before_cursor_execute", capture)
    with Session(engine) as session:
        repository = WrittenTwinRepository(session)
        assert repository.has_events_from_size(4_000_000) is False
        assert repository.events_from(4_000_000, "a" * 64) == ()
        assert repository._undone("file_transaction_events", "file_undo", [("a" * 32,)]) == set()
        assert (
            repository._undone("artwork_transaction_events", "artwork_undo", [("a" * 32,)]) == set()
        )
    event.remove(engine, "before_cursor_execute", capture)
    used: set[str] = set()
    with engine.connect() as connection:
        for statement, parameters in statements:
            if not statement.lstrip().upper().startswith("SELECT"):
                continue
            plan = " ".join(
                str(row[3])
                for row in connection.exec_driver_sql(
                    "EXPLAIN QUERY PLAN " + statement,
                    parameters,  # type: ignore[arg-type]
                ).all()
            )
            index = next((name for name in expected if name in plan), None)
            assert index is not None, (statement, plan)
            used.add(index)
    assert used == expected
    engine.dispose()

    command.downgrade(config, "0055_transaction_event_time_indexes")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _written_twin_indexes(engine) == set()
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _written_twin_indexes(engine) == expected
    engine.dispose()


def test_migration_stamps_existing_development_database_without_deleting_rows(
    tmp_path: Path,
) -> None:
    """An unstamped development DB with existing tables keeps user inventory data."""
    database_path = tmp_path / "inventory.sqlite3"
    with sqlite_library.connect(database_path) as connection:
        connection.executescript(
            """
            create table scan_roots (
                id integer primary key,
                path text not null,
                normalized_path text not null,
                recursive boolean not null default 1,
                available boolean not null default 1,
                last_scan_started_at datetime,
                last_scan_finished_at datetime,
                last_error text,
                constraint uq_scan_roots_normalized_path unique (normalized_path)
            );
            create table inventory_records (
                id integer primary key,
                path text not null,
                normalized_path text not null,
                filename text not null,
                size_bytes integer not null,
                modified_time_ns integer not null,
                status varchar(32) not null default 'pending',
                error_message text,
                discovered_at datetime not null,
                inspected_at datetime,
                title text,
                artist text,
                album_artist text,
                album text,
                track_number integer,
                track_total integer,
                disc_number integer,
                disc_total integer,
                year integer,
                date varchar(32),
                genre text,
                artwork_count integer not null default 0,
                duration_seconds float,
                bitrate integer,
                sample_rate integer,
                channels integer
            );
            insert into scan_roots (path, normalized_path, recursive, available)
            values ('C:/Music', 'c:/music', 1, 1);
            insert into inventory_records (
                path, normalized_path, filename, size_bytes, modified_time_ns, status,
                discovered_at, artwork_count
            )
            values ('C:/Music/song.mp3', 'c:/music/song.mp3', 'song.mp3', 10, 100, 'ok',
                '2026-07-25 00:00:00', 0);
            """
        )

    engine = create_database(database_path)

    with engine.connect() as connection:
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()
        root_count = connection.execute(text("select count(*) from scan_roots")).scalar_one()
        inventory_count = connection.execute(
            text("select count(*) from inventory_records")
        ).scalar_one()
    assert revision == HEAD_REVISION
    assert root_count == 1
    assert inventory_count == 1
    inventory_indexes = {item["name"] for item in inspect(engine).get_indexes("inventory_records")}
    assert {"ix_inventory_records_filename", "ix_inventory_records_status"} <= inventory_indexes


def test_initial_migration_does_not_create_models_added_after_revision(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Historical migrations remain immutable when runtime ORM metadata later grows."""
    migration = importlib.import_module("beatneat.db.migrations.versions.0001_phase_1_foundation")
    future_table = Table(
        "future_phase_table",
        Base.metadata,
        Column("id", Integer, primary_key=True),
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'immutable.sqlite3'}", future=True)

    try:
        with engine.begin() as connection:
            monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
            migration.upgrade()
            assert "future_phase_table" not in inspect(connection).get_table_names()
    finally:
        Base.metadata.remove(future_table)


def test_migration_revision_upgrade_and_downgrade_create_phase_1_tables(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The packaged revision can create and drop the Phase 1 schema directly."""
    migration = importlib.import_module("beatneat.db.migrations.versions.0001_phase_1_foundation")
    engine = create_engine(f"sqlite:///{tmp_path / 'revision.sqlite3'}", future=True)

    with engine.begin() as connection:
        monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
        migration.upgrade()
        assert "scan_jobs" in inspect(connection).get_table_names()

        migration.downgrade()
        assert "scan_jobs" not in inspect(connection).get_table_names()


def test_provider_artist_alias_backfill_reuses_retained_historical_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Existing MusicBrainz payloads populate the alias graph once without collisions."""

    migration = importlib.import_module(
        "beatneat.db.migrations.versions.0048_backfill_provider_artist_aliases"
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'alias-backfill.sqlite3'}", future=True)
    older = datetime(2026, 1, 1, tzinfo=UTC)
    newer = datetime(2026, 2, 1, tzinfo=UTC)
    payload = {
        "artist_identities": [
            {
                "artist_id": "artist-1",
                "credited_name": "The Artist",
                "canonical_name": "Artist",
                "sort_name": "Artist, The",
                "aliases": ["Artist & Friends"],
            }
        ]
    }
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "create table provider_results (provider text, payload text, retrieved_at datetime)"
        )
        connection.exec_driver_sql(
            "create table provider_artist_aliases ("
            "provider text not null, provider_artist_id text not null, "
            "normalized_alias text not null, alias text not null, retrieved_at datetime not null, "
            "primary key (provider, provider_artist_id, normalized_alias))"
        )
        connection.execute(
            text(
                "insert into provider_results (provider, payload, retrieved_at) "
                "values (:provider, :payload, :retrieved_at)"
            ),
            [
                {
                    "provider": "musicbrainz",
                    "payload": json.dumps(payload),
                    "retrieved_at": older,
                },
                {
                    "provider": "musicbrainz",
                    "payload": json.dumps(
                        {
                            "artist_identities": [
                                {
                                    "artist_id": "artist-1",
                                    "credited_name": "THE ARTIST",
                                    "aliases": [],
                                }
                            ]
                        }
                    ),
                    "retrieved_at": newer,
                },
                {"provider": "musicbrainz", "payload": "not-json", "retrieved_at": newer},
                {"provider": "other", "payload": json.dumps(payload), "retrieved_at": newer},
            ],
        )
        monkeypatch.setattr(migration.op, "get_bind", lambda: connection)
        migration.upgrade()
        migration.upgrade()
        rows = connection.execute(
            text(
                "select normalized_alias, alias from provider_artist_aliases "
                "order by normalized_alias"
            )
        ).all()

    assert rows == [
        ("artist", "Artist"),
        ("artistandfriends", "Artist & Friends"),
        ("artistthe", "Artist, The"),
        ("theartist", "THE ARTIST"),
    ]


def test_file_database_uses_wal_and_persists_roots_across_reopen(tmp_path: Path) -> None:
    """A real SQLite file uses WAL and keeps selected roots after restart."""
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        roots = RootRepository(session)
        roots.upsert_root(ScanRoot(tmp_path / "Music", recursive=True), available=True)
        session.commit()

    engine.dispose()
    reopened = create_database(database_path)
    assert sqlite_journal_mode(reopened) == "wal"
    with reopened.connect() as connection:
        assert connection.execute(text("PRAGMA busy_timeout")).scalar_one() == 60_000

    with create_session_factory(reopened)() as session:
        rows = RootRepository(session).list_roots()

    assert len(rows) == 1
    assert rows[0].path == tmp_path / "Music"
    assert rows[0].recursive is True
    assert rows[0].available is True


def test_inventory_upsert_updates_existing_path_without_duplication(tmp_path: Path) -> None:
    """Repeat scans update size and mtime for a path instead of adding duplicates."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    path = tmp_path / "song.mp3"

    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path, size_bytes=10, modified_time_ns=100, status="pending"
        )
        inventory.upsert_discovered_file(
            path=path, size_bytes=12, modified_time_ns=200, status="pending"
        )
        session.commit()

    with session_factory() as session:
        rows = InventoryRepository(session).list_page(limit=10, offset=0)

    assert len(rows) == 1
    assert rows[0].path == path
    assert rows[0].size_bytes == 12
    assert rows[0].modified_time_ns == 200


def test_inventory_filter_scopes_current_roots_files_and_availability(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    recursive_root = tmp_path / "recursive"
    flat_root = tmp_path / "flat"
    explicit = tmp_path / "single.m4a"
    records = (
        (recursive_root / "top.mp3", "ok"),
        (recursive_root / "child" / "nested.m4a", "ok"),
        (flat_root / "top.mp3", "ok"),
        (flat_root / "child" / "nested.mp3", "ok"),
        (explicit, "ok"),
        (recursive_root / "removed.mp3", "unavailable"),
        (tmp_path / "historical" / "other.mp3", "ok"),
    )
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for path, status in records:
            repository.upsert_discovered_file(
                path=path,
                size_bytes=10,
                modified_time_ns=100,
                status=status,
            )

    inventory_filter = InventoryFilter(
        scope_roots=(
            ScanRoot(recursive_root, recursive=True),
            ScanRoot(flat_root, recursive=False),
        ),
        scope_files=(explicit,),
        scope_required=True,
        include_unavailable=False,
    )
    with session_factory() as session:
        repository = InventoryRepository(session)
        page = repository.list_page(limit=20, offset=0, inventory_filter=inventory_filter)

    assert {record.path for record in page} == {
        recursive_root / "top.mp3",
        recursive_root / "child" / "nested.m4a",
        flat_root / "top.mp3",
        explicit,
    }


def test_audio_integrity_projection_is_invalidated_when_source_identity_changes(
    tmp_path: Path,
) -> None:
    """A result for old bytes cannot remain current after a later discovery snapshot."""
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    path = tmp_path / "song.mp3"

    with session_factory() as session:
        inventory = InventoryRepository(session)
        record = inventory.upsert_discovered_file(
            path=path, size_bytes=10, modified_time_ns=100, status="ok"
        )
        assert inventory.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=10,
            expected_modified_time_ns=100,
            state="attention",
            summary="One structural warning",
            findings_document='[{"code":"test","severity":"attention"}]',
            audit_version="test-v1",
            checked_at=datetime.now(UTC),
        )
        session.commit()

    with session_factory() as session:
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=path, size_bytes=11, modified_time_ns=101, status="ok"
        )
        session.commit()

    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)

    assert record is not None
    assert record.audio_integrity_state == "not_checked"
    assert record.audio_integrity_summary is None
    assert record.audio_integrity_checked_at is None


def test_inventory_review_state_count_requires_typed_state(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        inventory = InventoryRepository(session)
        assert inventory.count_review_state(ReviewState.APPROVED) == 0
        with pytest.raises(TypeError, match="typed ReviewState"):
            inventory.count_review_state("approved")  # type: ignore[arg-type]


def test_stale_running_scan_jobs_recover_after_reopen(tmp_path: Path) -> None:
    """Running jobs survive engine disposal and stale ones recover as interrupted."""
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    session_factory = create_session_factory(engine)
    scope = OperationScope(
        roots=(ScanRoot(tmp_path / "Music", recursive=False),),
        selected_files=(tmp_path / "single.mp3",),
    )

    with session_factory() as session:
        jobs = ScanJobRepository(session)
        created = jobs.create_queued(scope)
        jobs.mark_running(
            created.id,
            now=datetime.now(UTC) - timedelta(hours=2),
        )
        session.commit()

    engine.dispose()
    reopened = create_database(database_path)

    with create_session_factory(reopened)() as session:
        recovered = ScanJobRepository(session).recover_stale_running(
            stale_before=datetime.now(UTC) - timedelta(hours=1)
        )
        session.commit()

    with create_session_factory(reopened)() as session:
        jobs = ScanJobRepository(session)
        row = jobs.get(created.id)

    assert recovered == 1
    assert row is not None
    assert row.status == "interrupted"
    assert row.scope_snapshot == {
        "roots": [{"path": str(tmp_path / "Music"), "recursive": False}],
        "selected_files": [str(tmp_path / "single.mp3")],
    }


def test_scan_job_progress_finish_and_unknown_job_errors(tmp_path: Path) -> None:
    """Scan job repositories update counters, terminal state, and reject unknown IDs."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    finished_at = datetime.now(UTC)

    with session_factory() as session:
        jobs = ScanJobRepository(session)
        created = jobs.create_queued(OperationScope(roots=(ScanRoot(tmp_path),)))
        jobs.update_progress(
            created.id,
            files_seen=5,
            files_completed=4,
            error_count=1,
            last_error="bad frame",
            now=finished_at - timedelta(minutes=1),
        )
        jobs.finish(created.id, status="failed", last_error="bad frame", now=finished_at)
        with pytest.raises(ValueError, match="Unknown scan job"):
            jobs.mark_running("missing")
        session.commit()

    with session_factory() as session:
        row = ScanJobRepository(session).get(created.id)

    assert row is not None
    assert row.status == "failed"
    assert row.files_seen == 5
    assert row.files_completed == 4
    assert row.error_count == 1
    assert row.finished_at == finished_at
    assert row.last_error == "bad frame"


def test_recent_scan_jobs_sort_globally_before_limit(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    with session_factory() as session:
        jobs = ScanJobRepository(session)
        slow = jobs.create_queued(OperationScope(roots=(ScanRoot(tmp_path / "slow"),)))
        fast = jobs.create_queued(OperationScope(roots=(ScanRoot(tmp_path / "fast"),)))
        jobs.update_progress(
            slow.id, files_seen=10, files_completed=2, error_count=0, last_error=None
        )
        jobs.update_progress(
            fast.id, files_seen=10, files_completed=9, error_count=0, last_error=None
        )
        session.commit()

    with session_factory() as session:
        first = ScanJobRepository(session).list_recent(limit=1, sort_column=2, descending=False)
        last = ScanJobRepository(session).list_recent(limit=1, sort_column=2, descending=True)

    assert first[0].id == slow.id
    assert last[0].id == fast.id

    with session_factory() as session, pytest.raises(ValueError, match="sort column"):
        ScanJobRepository(session).list_recent(sort_column=6)


def test_scan_job_repository_rejects_unknown_persisted_status(tmp_path: Path) -> None:
    """Corrupt scan job statuses fail loudly at the repository boundary."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    now = datetime.now(UTC)

    with session_factory() as session:
        session.add(
            ScanJobModel(
                id="bad-status",
                scope_snapshot='{"roots":[],"selected_files":["C:/one.mp3"]}',
                status="bogus",
                files_seen=0,
                files_completed=0,
                error_count=0,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()

    with session_factory() as session, pytest.raises(ValueError, match="Unknown scan job status"):
        ScanJobRepository(session).get("bad-status")


def test_provider_cache_get_upsert_expiry_and_secret_rejection(tmp_path: Path) -> None:
    """Provider cache stores non-secret payloads by provider/key and ignores expired rows."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    retrieved_at = datetime.now(UTC)

    with session_factory() as session:
        cache = ProviderCacheRepository(session)
        with pytest.raises(ValueError, match="credential"):
            cache.upsert(
                provider="acoustid",
                key="fingerprint:secret",
                payload={"acoustid_client_key": "synthetic-secret"},
                retrieved_at=retrieved_at,
                expires_at=None,
            )
        for payload in (
            {"apiKey": "synthetic-secret"},
            {"matrix": [[{"authorization": "synthetic-secret"}]]},
            {"tuple": ({"clientSecret": "synthetic-secret"},)},
        ):
            with pytest.raises(ValueError, match="credential"):
                cache.upsert(
                    provider="acoustid",
                    key="fingerprint:secret",
                    payload=payload,
                    retrieved_at=retrieved_at,
                    expires_at=None,
                )
        cache.upsert(
            provider="acoustid",
            key="fingerprint:abc",
            payload={"matches": [{"recording_id": "mbid-1"}]},
            retrieved_at=retrieved_at,
            expires_at=retrieved_at + timedelta(hours=1),
        )
        cache.upsert(
            provider="acoustid",
            key="fingerprint:abc",
            payload={"matches": [{"recording_id": "mbid-2"}]},
            retrieved_at=retrieved_at + timedelta(minutes=1),
            expires_at=retrieved_at + timedelta(hours=1),
        )
        session.commit()

    with session_factory() as session:
        cache = ProviderCacheRepository(session)
        hit = cache.get(
            provider="acoustid",
            key="fingerprint:abc",
            now=retrieved_at + timedelta(minutes=2),
        )
        expired = cache.get(
            provider="acoustid",
            key="fingerprint:abc",
            now=retrieved_at + timedelta(hours=2),
        )

    assert hit is not None
    assert hit.payload == {"matches": [{"recording_id": "mbid-2"}]}
    assert hit.retrieved_at == retrieved_at + timedelta(minutes=1)
    assert expired is None


def test_migration_0015_removes_only_legacy_musicbrainz_cache_rows(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Raw legacy MusicBrainz cache rows are purged without touching normalized caches."""
    migration = importlib.import_module(
        "beatneat.db.migrations.versions.0015_normalized_provider_caches"
    )
    engine = create_database(tmp_path / "inventory.sqlite3")

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                insert into provider_cache_entries (
                    provider, cache_key, payload, retrieved_at, expires_at
                ) values
                    ('musicbrainz', 'recording:legacy', '{"id":"legacy"}',
                        '2026-07-26 00:00:00', null),
                    ('musicbrainz', 'recording:normalized-v1:current', '{"id":"current"}',
                        '2026-07-26 00:00:00', null),
                    ('acoustid', 'fingerprint:recordings-only-v1:current',
                        '{"status":"ok","results":[]}', '2026-07-26 00:00:00', null)
                """
            )
        )
        monkeypatch.setattr(
            migration.op,
            "execute",
            lambda statement: connection.execute(text(statement)),
        )

        migration.upgrade()
        keys_after_upgrade = set(
            connection.execute(
                text("select provider || ':' || cache_key from provider_cache_entries")
            ).scalars()
        )
        migration.downgrade()
        keys_after_downgrade = set(
            connection.execute(
                text("select provider || ':' || cache_key from provider_cache_entries")
            ).scalars()
        )

    assert keys_after_upgrade == {
        "musicbrainz:recording:normalized-v1:current",
        "acoustid:fingerprint:recordings-only-v1:current",
    }
    assert keys_after_downgrade == keys_after_upgrade


def test_provider_cache_missing_rows_and_nested_secret_payloads(tmp_path: Path) -> None:
    """Provider cache misses cleanly and rejects credential-like nested payload keys."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    with session_factory() as session:
        cache = ProviderCacheRepository(session)

        assert cache.get(provider="musicbrainz", key="missing") is None
        with pytest.raises(ValueError, match="credential"):
            cache.upsert(
                provider="musicbrainz",
                key="release:abc",
                payload={"matches": [{"credentials": "raw-secret"}]},
            )


def test_provider_cache_repository_rejects_non_object_payload_rows(tmp_path: Path) -> None:
    """Corrupt cache rows that decode outside JSON objects fail loudly."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    now = datetime.now(UTC)

    with session_factory() as session:
        session.add(
            ProviderCacheEntryModel(
                provider="musicbrainz",
                cache_key="release:bad",
                payload="[]",
                retrieved_at=now,
                expires_at=None,
            )
        )
        session.commit()

    with session_factory() as session, pytest.raises(ValueError, match="decode to an object"):
        ProviderCacheRepository(session).get(provider="musicbrainz", key="release:bad")


def test_managed_session_commits_and_rolls_back(tmp_path: Path) -> None:
    """The session helper makes short transaction outcomes explicit."""
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)

    with managed_session(session_factory) as session:
        RootRepository(session).upsert_root(ScanRoot(tmp_path / "committed"), available=False)

    with pytest.raises(RuntimeError), managed_session(session_factory) as session:
        RootRepository(session).upsert_root(ScanRoot(tmp_path / "rolled-back"), available=False)
        raise RuntimeError("abort")

    with session_factory() as session:
        paths = {row.path.name for row in RootRepository(session).list_roots()}
    assert paths == {"committed"}
