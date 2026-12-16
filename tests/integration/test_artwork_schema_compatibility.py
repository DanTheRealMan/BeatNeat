"""Regression coverage for the legacy artwork-event schema shipped before v0.4.4."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from beatneat.application.artwork_mutation import ArtworkProvenance
from beatneat.db import sqlite_library
from beatneat.db.artwork_execution_repository import (
    ArtworkAuthorizationRepository,
    ArtworkExecutionSnapshotRepository,
)
from beatneat.db.artwork_transaction_repository import ArtworkTransactionEventStore
from beatneat.db.engine import create_database, create_session_factory


def _migration_config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option(
        "script_location",
        str(resources.files("beatneat.db.migrations")),
    )
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _legacy_payload(tmp_path: Path) -> dict[str, object]:
    return {
        "schema_version": 1,
        "source_path": str(tmp_path / "legacy.mp3"),
        "backup_path": str(tmp_path / "backup" / "legacy.mp3"),
        "staged_path": str(tmp_path / ".legacy.stage"),
        "before": {
            "size_bytes": 10,
            "modified_time_ns": 20,
            "sha256": "ab" * 32,
            "device_id": 1,
            "file_id": 2,
        },
        "after": None,
        "artwork_provenance": {
            "provider_key": "itunes",
            "provider_name": "Apple iTunes",
            "candidate_id": "legacy-artwork",
            "context_id": "legacy-candidate",
            "expected_url": "https://is1-ssl.mzstatic.com/image/legacy.jpg",
            "final_url": "https://is1-ssl.mzstatic.com/image/legacy.jpg",
            "payload_sha256": "cd" * 32,
            "provider_url": None,
        },
        "review_decision_id": "11111111-1111-4111-8111-111111111111",
        "review_candidate_id": "legacy-candidate",
        "apply_authorized": True,
    }


def _simulate_pre_v044_database(database_path: Path, tmp_path: Path) -> None:
    """Reproduce the immutable schema-version-1 CHECK left in an existing database."""

    with sqlite_library.connect(database_path) as connection:
        schema_sql = connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'artwork_transaction_events'"
        ).fetchone()[0]
        assert "json_extract(payload_document, '$.schema_version') = 2" in schema_sql
        for name in (
            "artwork_event_execution_snapshot_guard",
            "artwork_event_provider_policy_guard",
            "artwork_transaction_event_delete_guard",
            "artwork_transaction_event_update_guard",
            "artwork_transaction_event_insert_guard",
        ):
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        connection.execute("PRAGMA writable_schema=ON")
        connection.execute(
            "UPDATE sqlite_master SET sql = replace(sql, ?, ?) "
            "WHERE type = 'table' AND name = 'artwork_transaction_events'",
            (
                "json_extract(payload_document, '$.schema_version') = 2",
                "json_extract(payload_document, '$.schema_version') = 1",
            ),
        )
        connection.execute("PRAGMA writable_schema=OFF")
        schema_version = connection.execute("PRAGMA schema_version").fetchone()[0]
        connection.execute(f"PRAGMA schema_version={schema_version + 1}")
        connection.execute(
            "INSERT INTO artwork_transaction_events "
            "(operation_id, event_index, parent_operation_id, transaction_kind, event_type, "
            "payload_document, occurred_at) VALUES (?, 1, NULL, 'artwork_apply', "
            "'INTENT_RECORDED', ?, ?)",
            (
                "a" * 32,
                json.dumps(_legacy_payload(tmp_path), separators=(",", ":")),
                datetime.now(UTC).isoformat(),
            ),
        )


# 0.7.94 (part A): the whole packaged chain (to 0030, then to head) like a round trip; on the
# local matrix's busiest minutes (eight shards on one disk) it outgrew the 180 s per-test limit.
@pytest.mark.migration_round_trip
def test_upgrade_repairs_legacy_artwork_check_and_accepts_current_events(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "inventory.sqlite3"
    config = _migration_config(database_path)
    command.upgrade(config, "0030_workflow_activity_transitions")
    _simulate_pre_v044_database(database_path, tmp_path)

    command.upgrade(config, "head")
    engine = create_database(database_path)
    session_factory = create_session_factory(engine)
    source = tmp_path / "current.mp3"
    candidate_id = "candidate-current"
    provenance = ArtworkProvenance(
        provider_key="itunes",
        provider_name="Apple iTunes",
        candidate_id="artwork-current",
        context_id=candidate_id,
        expected_url="https://is1-ssl.mzstatic.com/image/current.jpg",
        final_url="https://is1-ssl.mzstatic.com/image/current.jpg",
        payload_sha256="cd" * 32,
    )
    with session_factory.begin() as session:
        authorization = ArtworkAuthorizationRepository(session).authorize(
            source=source,
            candidate_id=candidate_id,
        )
        ArtworkExecutionSnapshotRepository(session).bind(
            source=source,
            provenance=provenance,
            authorization=authorization,
        )
    payload: dict[str, object] = {
        "schema_version": 2,
        "source_path": str(source),
        "backup_path": str(tmp_path / "backup" / "current.mp3"),
        "staged_path": str(tmp_path / ".current.stage"),
        "before": {
            "size_bytes": 10,
            "modified_time_ns": 20,
            "sha256": "ef" * 32,
            "device_id": 1,
            "file_id": 2,
        },
        "after": None,
        "artwork_provenance": {
            "provider_key": provenance.provider_key,
            "provider_name": provenance.provider_name,
            "candidate_id": provenance.candidate_id,
            "context_id": provenance.context_id,
            "expected_url": provenance.expected_url,
            "final_url": provenance.final_url,
            "payload_sha256": provenance.payload_sha256,
            "provider_url": None,
        },
        "review_decision_id": authorization.decision_id,
        "review_candidate_id": authorization.review_candidate_id,
        "apply_authorized": True,
    }

    event = ArtworkTransactionEventStore(session_factory).append(
        operation_id="b" * 32,
        transaction_kind="artwork_apply",
        event_type="INTENT_RECORDED",
        payload=payload,
    )

    assert event.event_type == "INTENT_RECORDED"
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(
                    "SELECT count(*) FROM artwork_transaction_events "
                    "WHERE operation_id = :operation_id"
                ),
                {"operation_id": "a" * 32},
            ).scalar_one()
            == 1
        )
        schema_sql = connection.execute(
            text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = 'artwork_transaction_events'"
            )
        ).scalar_one()
    assert "json_extract(payload_document, '$.schema_version') = 1" in schema_sql
    assert "json_extract(payload_document, '$.schema_version') = 2" in schema_sql


@pytest.mark.migration_round_trip
def test_artwork_compatibility_migration_round_trips_current_schema(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _migration_config(database_path)

    command.upgrade(config, "head")
    command.downgrade(config, "0030_workflow_activity_transitions")
    with sqlite_library.connect(database_path) as connection:
        prior_schema = connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'artwork_transaction_events'"
        ).fetchone()[0]
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert revision == "0030_workflow_activity_transitions"
    assert "json_extract(payload_document, '$.schema_version') = 1" not in prior_schema
    assert "json_extract(payload_document, '$.schema_version') = 2" in prior_schema

    command.upgrade(config, "head")
    with sqlite_library.connect(database_path) as connection:
        current_schema = connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'table' AND name = 'artwork_transaction_events'"
        ).fetchone()[0]
    assert "json_extract(payload_document, '$.schema_version') = 1" in current_schema
    assert "json_extract(payload_document, '$.schema_version') = 2" in current_schema
