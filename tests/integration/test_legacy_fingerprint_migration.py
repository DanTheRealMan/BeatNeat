"""Migration of legacy fingerprint projections into normalized history."""

from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Column, Connection, DefaultClause, create_engine, inspect, text
from sqlalchemy.schema import CreateColumn
from tests.migration_head import HEAD_REVISION

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository


def _alembic_config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _add_the_columns_todays_model_maps(connection: Connection) -> tuple[str, ...]:
    """Add each ``inventory_records`` column the ORM maps and the table lacks; return them.

    The ORM selects every column it maps, so a fixture that seeds an old revision through it
    needs the columns later revisions added (audio integrity in 0025 up to the outside-change
    time in 0130). They are read off the model, so a new column can't leave the fixture behind
    (0.8.60's 0130 did, in Linux CI's stateful lane). A NOT NULL column without a server default
    is added nullable, as SQLite adds no NOT NULL column without a default.
    """

    present = {
        str(row[1]) for row in connection.execute(text("pragma table_info(inventory_records)"))
    }
    added: list[str] = []
    for column in InventoryRecordModel.metadata.tables["inventory_records"].columns:
        if column.name in present:
            continue
        default = column.server_default
        server_default = DefaultClause(default.arg) if isinstance(default, DefaultClause) else None
        temporary = Column(
            column.name,
            column.type,
            nullable=column.nullable or server_default is None,
            server_default=server_default,
        )
        definition = CreateColumn(temporary).compile(dialect=connection.dialect)
        connection.execute(text(f"alter table inventory_records add column {definition}"))
        added.append(column.name)
    return tuple(added)


@pytest.mark.migration_round_trip
def test_legacy_ready_fingerprints_are_normalized_and_inconsistent_rows_reset(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    config = _alembic_config(database_path)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0005_backfill_metadata_state")
        connection.execute(
            text(
                """
                insert into inventory_records (
                    path, normalized_path, filename, size_bytes, modified_time_ns, status,
                    discovered_at, artwork_count, metadata_state, fingerprint_state,
                    fingerprint, fingerprint_duration_seconds, fingerprinted_at,
                    identification_state, confidence_score, review_state, candidate_count,
                    identified_at
                ) values
                    ('valid.mp3', 'valid.mp3', 'valid.mp3', 1, 1, 'ok', CURRENT_TIMESTAMP,
                     0, 'read', 'ready', '  AQAA-legacy  ', 181.25, CURRENT_TIMESTAMP,
                     'identified', 0.97, 'needs_review', 2, CURRENT_TIMESTAMP),
                    ('invalid.mp3', 'invalid.mp3', 'invalid.mp3', 1, 1, 'ok', CURRENT_TIMESTAMP,
                     0, 'read', 'ready', '   ', NULL, CURRENT_TIMESTAMP,
                     'identified', 0.88, 'needs_review', 1, CURRENT_TIMESTAMP)
                """
            )
        )
    engine.dispose()

    upgraded = create_database(database_path)
    with upgraded.connect() as connection:
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()
        fingerprints = connection.execute(
            text(
                """
                select algorithm, algorithm_version, duration_ms, fingerprint_payload
                from fingerprints
                """
            )
        ).all()
        records = connection.execute(
            text(
                """
                select filename, fingerprint_state, fingerprint, current_fingerprint_id,
                       provider_lookup_state, identification_state, confidence_score,
                       review_state, candidate_count, identified_at
                from inventory_records order by filename
                """
            )
        ).all()

    assert revision == HEAD_REVISION
    assert fingerprints == [("chromaprint", "1", 181250, "AQAA-legacy")]
    invalid, valid = records
    assert tuple(invalid) == (
        "invalid.mp3",
        "not_started",
        None,
        None,
        "not_started",
        "not_started",
        None,
        "not_ready",
        0,
        None,
    )
    assert valid[0:4] == ("valid.mp3", "not_started", None, None)
    assert tuple(valid[4:]) == ("not_started", "not_started", None, "not_ready", 0, None)


def test_current_projection_and_candidate_run_links_have_foreign_keys(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    inspector = inspect(engine)

    inventory_foreign_keys = {
        (tuple(foreign_key["constrained_columns"]), foreign_key["referred_table"])
        for foreign_key in inspector.get_foreign_keys("inventory_records")
    }
    candidate_foreign_keys = {
        (tuple(foreign_key["constrained_columns"]), foreign_key["referred_table"])
        for foreign_key in inspector.get_foreign_keys("identification_candidates")
    }

    assert (("current_fingerprint_id",), "fingerprints") in inventory_foreign_keys
    assert (("current_identification_run_id",), "identification_runs") in inventory_foreign_keys
    assert (("identification_run_id",), "identification_runs") in candidate_foreign_keys


@pytest.mark.migration_round_trip
def test_0010_upgrade_and_downgrade_preserve_populated_identification_history(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    config = _alembic_config(database_path)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0009_history_delete_guards")
        # This historical fixture uses today's ORM to seed revision 0009. Add the
        # projection columns later revisions added temporarily, then remove them before
        # exercising the real forward migration below.
        added = _add_the_columns_todays_model_maps(connection)
        connection.execute(
            text("ALTER TABLE identification_runs ADD COLUMN settled_values_json TEXT")
        )
        # 0.9.8 (0198): the Deep Research outcome kind, mapped by today's model too.
        connection.execute(text("ALTER TABLE identification_runs ADD COLUMN summary_kind TEXT"))
    assert added, "revision 0009 already holds every inventory column the ORM maps"
    config.attributes.pop("connection", None)

    now = datetime(2026, 7, 25, tzinfo=UTC)
    session_factory = create_session_factory(engine)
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
            fingerprint_payload="historical-fingerprint",
            duration_seconds=10,
            generated_at=now,
            algorithm_version="1",
        )
        linked_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="1",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        job = work.enqueue_provider_lookup(
            fingerprint_id=fingerprint.id,
            identification_run_id=linked_run.id,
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
            identification_run_id=linked_run.id,
            provider_lookup_job_id=job.id,
            provider="acoustid",
            result_kind="fingerprint_match",
            external_id="aid-1",
            payload={"score": 0.9},
            from_cache=False,
            retrieved_at=now,
        )
        childless_run = work.begin_identification_run(
            inventory_record_id=inventory.id,
            resolver_version="2",
            scoring_policy_version="conservative-v1",
            now=now,
        )
        assert childless_run.id
        session.commit()
    with engine.begin() as connection:
        for column in reversed(added):
            connection.execute(text(f"alter table inventory_records drop column {column}"))
        connection.execute(text("ALTER TABLE identification_runs DROP COLUMN summary_kind"))
        connection.execute(text("ALTER TABLE identification_runs DROP COLUMN settled_values_json"))
    engine.dispose()
    upgraded_engine = create_database(database_path)
    with upgraded_engine.connect() as connection:
        assert connection.execute(text("pragma foreign_keys")).scalar_one() == 1
        assert connection.execute(text("pragma foreign_key_check")).all() == []
        assert connection.execute(text("select version_num from alembic_version")).scalar_one() == (
            HEAD_REVISION
        )
        assert connection.execute(text("select count(*) from inventory_records")).scalar_one() == 1
        assert connection.execute(text("select count(*) from fingerprints")).scalar_one() == 1
        assert (
            connection.execute(text("select count(*) from identification_runs")).scalar_one() == 2
        )
        assert (
            connection.execute(text("select count(*) from provider_lookup_attempts")).scalar_one()
            == 1
        )
        assert connection.execute(text("select count(*) from provider_results")).scalar_one() == 1
        assert (
            connection.execute(
                text("select current_identification_run_id from inventory_records")
            ).scalar_one()
            is None
        )
    with upgraded_engine.connect() as migration_connection:
        assert migration_connection.execute(text("pragma foreign_keys")).scalar_one() == 1
        migration_connection.commit()
        config.attributes["connection"] = migration_connection
        command.downgrade(config, "0009_history_delete_guards")
        config.attributes.pop("connection", None)
        assert migration_connection.execute(text("pragma foreign_keys")).scalar_one() == 1
        assert migration_connection.execute(text("pragma foreign_key_check")).all() == []
    upgraded_engine.dispose()

    inspection_engine = create_engine(f"sqlite:///{database_path}", future=True)
    with inspection_engine.connect() as connection:
        assert connection.execute(text("select count(*) from inventory_records")).scalar_one() == 1
        assert connection.execute(text("select count(*) from fingerprints")).scalar_one() == 1
        assert (
            connection.execute(text("select count(*) from identification_runs")).scalar_one() == 2
        )
        assert (
            connection.execute(text("select count(*) from provider_lookup_attempts")).scalar_one()
            == 1
        )
        assert connection.execute(text("select count(*) from provider_results")).scalar_one() == 1
    inspection_engine.dispose()
