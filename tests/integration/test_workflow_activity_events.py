"""Durable visible outcomes for operations that may fail before transaction intent."""

from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore


def test_workflow_activity_records_preflight_failure_and_is_append_only(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = WorkflowActivityEventStore(session_factory)

    event = store.append(
        operation_id="0123456789abcdef0123456789abcdef",
        operation_kind="metadata_apply",
        event_type="FAILED",
        source_path=tmp_path / "song.mp3",
        message="Source no longer belongs to an available library root.",
    )

    assert event.event_type == "FAILED"
    assert store.list_recent(limit=1) == (event,)
    with session_factory.begin() as session, pytest.raises(IntegrityError, match="append-only"):
        session.execute(text("update workflow_activity_events set event_type = 'BLOCKED'"))


def test_workflow_activity_appends_one_terminal_transition_under_the_same_identity(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    store = WorkflowActivityEventStore(session_factory)
    operation_id = "fedcba9876543210fedcba9876543210"
    source = "3 selected Library files"

    started = store.append(
        operation_id=operation_id,
        operation_kind="research",
        event_type="STARTED",
        source_path=source,
        message="Identification started.",
    )
    completed = store.append(
        operation_id=operation_id,
        operation_kind="research",
        event_type="COMPLETED",
        source_path=source,
        message="Identification completed.",
    )

    assert (started.event_index, completed.event_index) == (0, 1)
    assert store.list_recent(limit=2) == (completed, started)
    with pytest.raises(ValueError, match="terminal outcome"):
        store.append(
            operation_id=operation_id,
            operation_kind="research",
            event_type="FAILED",
            source_path=source,
            message="Impossible second terminal event.",
        )
    with session_factory.begin() as session, pytest.raises(IntegrityError):
        session.execute(
            text(
                "insert into workflow_activity_events "
                "(operation_id, event_index, operation_kind, event_type, source_path, "
                "message, occurred_at) values "
                "(:operation_id, 1, 'research', 'FAILED', :source, 'duplicate', :now)"
            ),
            {"operation_id": operation_id, "source": source, "now": datetime.now(UTC)},
        )


def test_workflow_activity_records_backup_clear_progress_as_one_operation(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "backup-clear.sqlite3"))
    store = WorkflowActivityEventStore(session_factory)
    operation_id = "b" * 32
    source = tmp_path / "backups"

    started = store.append(
        operation_id=operation_id,
        operation_kind="backup_clear",
        event_type="STARTED",
        source_path=source,
        message="Clearing 12 reviewed backup files.",
    )
    completed = store.append(
        operation_id=operation_id,
        operation_kind="backup_clear",
        event_type="COMPLETED",
        source_path=source,
        message="Deleted permanently: 12 files cleared.",
    )

    assert store.list_recent(limit=2) == (completed, started)


def test_workflow_activity_estimates_comparable_completed_operation_history(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "timing.sqlite3"))
    store = WorkflowActivityEventStore(session_factory)
    base = datetime(2026, 8, 15, tzinfo=UTC)
    samples = (("1" * 32, 10, 100), ("2" * 32, 5, 100), ("3" * 32, 2, 200))
    for offset, (operation_id, count, duration) in enumerate(samples):
        started_at = base + timedelta(minutes=offset * 10)
        scope = f"{count} selected Library files"
        store.append(
            operation_id=operation_id,
            operation_kind="research",
            event_type="STARTED",
            source_path=scope,
            message=f"Identification started for {count} selected Library file(s).",
            occurred_at=started_at,
        )
        store.append(
            operation_id=operation_id,
            operation_kind="research",
            event_type="COMPLETED",
            source_path=scope,
            message="Identification complete.",
            occurred_at=started_at + timedelta(seconds=duration),
        )

    # Per-file samples are 10, 20, and 100 seconds; the median resists one slow outlier.
    assert store.historical_seconds_per_item("identify") == 20.0
    assert store.historical_seconds_per_item("deep_research") is None


def test_workflow_activity_uses_completed_pipeline_deep_research_throughput(
    tmp_path: Path,
) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "timing.sqlite3"))
    store = WorkflowActivityEventStore(session_factory)
    started_at = datetime(2026, 8, 23, tzinfo=UTC)
    operation_id = "4" * 32
    store.append(
        operation_id=operation_id,
        operation_kind="research",
        event_type="STARTED",
        source_path="65 selected Library files",
        message="Automated processing started for 65 selected Library file(s).",
        occurred_at=started_at,
    )
    store.append(
        operation_id=operation_id,
        operation_kind="research",
        event_type="COMPLETED",
        source_path="65 selected Library files",
        message="65 audited; 8 deeply researched; 12 artwork candidates retained.",
        occurred_at=started_at + timedelta(minutes=16),
    )

    assert store.historical_seconds_per_item("deep_research") == 120.0


@pytest.mark.migration_round_trip
def test_workflow_activity_transition_migration_preserves_legacy_rows_and_round_trips(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "migration.sqlite3"
    url = f"sqlite:///{database_path}"
    config = Config()
    config.set_main_option(
        "script_location",
        str(resources.files("beatneat.db.migrations")),
    )
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "head")
    command.downgrade(config, "0029_workflow_activity_events")
    engine = create_engine(url, future=True)
    assert "event_index" not in {
        column["name"] for column in inspect(engine).get_columns("workflow_activity_events")
    }
    with engine.begin() as connection:
        connection.execute(
            text(
                "insert into workflow_activity_events "
                "(operation_id, operation_kind, event_type, source_path, message, occurred_at) "
                "values (:operation_id, 'research', 'COMPLETED', 'one file', "
                "'legacy event', :now)"
            ),
            {
                "operation_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "now": datetime.now(UTC),
            },
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("select event_index from workflow_activity_events")
            ).scalar_one()
            == 0
        )
    command.downgrade(config, "0029_workflow_activity_events")
    command.upgrade(config, "head")
    assert "event_index" in {
        column["name"] for column in inspect(engine).get_columns("workflow_activity_events")
    }
