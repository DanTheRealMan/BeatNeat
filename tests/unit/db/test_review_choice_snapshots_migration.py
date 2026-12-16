"""Migration and database guards for durable Review choices."""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.integration.test_review_repository import _candidate, _inspected_file
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import (
    FingerprintModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.db.review_repository import IdentificationReviewRepository

pytestmark = pytest.mark.migration_round_trip
_MIGRATION = importlib.import_module("beatneat.db.migrations.versions.0173_review_choice_snapshots")


def test_review_choice_columns_upgrade_downgrade_and_upgrade_again(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    config = _config(path)
    fields = {
        "review_decisions": "review_choices_json",
        "identification_runs": "settled_values_json",
    }
    try:
        engine.dispose()
        command.downgrade(config, _MIGRATION.down_revision)
        for table, field in fields.items():
            assert not any(
                column["name"] == field for column in sa.inspect(engine).get_columns(table)
            )
        engine.dispose()
        command.upgrade(config, _MIGRATION.revision)
        for table, field in fields.items():
            assert any(
                column["name"] == field and column["nullable"]
                for column in sa.inspect(engine).get_columns(table)
            )
    finally:
        engine.dispose()


def test_the_choice_guard_rejects_unknown_fields_and_unapproved_dates(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    song = tmp_path / "Song.mp3"
    _inspected_file(factory, song)
    with factory.begin() as session:
        review = IdentificationReviewRepository(session)
        candidate = review.replace_candidates(song, (_candidate(),))[0]
        review.approve_candidate(song, candidate.id)
    table = ReviewDecisionModel.__table__
    with engine.connect() as connection:
        recorded = dict(connection.execute(sa.select(table)).mappings().one())
    recorded.pop("sequence")
    for invalid in (
        "invalid",
        '{"keep":["audio"],"date":null}',
        '{"keep":[],"date":"1993-03-04"}',
    ):
        with engine.begin() as connection, pytest.raises(IntegrityError, match="Review choices"):
            connection.execute(
                table.insert().values(
                    **{**recorded, "id": str(uuid4()), "review_choices_json": invalid}
                )
            )

    with engine.begin() as connection:
        connection.execute(
            table.insert().values(**{**recorded, "id": str(uuid4()), "review_choices_json": None})
        )
    with factory() as session:
        legacy = IdentificationReviewRepository(session).get_approved_decision(song, candidate.id)
    assert legacy is not None and legacy.keep_current_text_fields is None
    engine.dispose()


def _config(path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    return config


@pytest.mark.parametrize("statistics", ["absent", "fresh", "stale"])
def test_the_migration_fills_only_current_completed_settled_research(
    tmp_path: Path, statistics: str
) -> None:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)
    ready = tmp_path / "Already identified.mp3"
    undecided = tmp_path / "Still in review.mp3"
    for song in (ready, undecided):
        _inspected_file(factory, song)
    try:
        with factory.begin() as session:
            settled = session.scalar(
                sa.select(InventoryRecordModel).where(InventoryRecordModel.path == str(ready))
            )
            pending = session.scalar(
                sa.select(InventoryRecordModel).where(InventoryRecordModel.path == str(undecided))
            )
            assert settled is not None and pending is not None
            now = datetime.now(UTC)
            fingerprint = FingerprintModel(
                algorithm="synthetic",
                algorithm_version="0",
                duration_ms=1000,
                fingerprint_payload="synthetic",
                fingerprint_digest="0",
                generated_at=now,
            )
            session.add(fingerprint)
            session.flush()
            current_id, old_id, pending_id = (str(uuid4()) for _ in range(3))
            for run_id, inventory in (
                (current_id, settled),
                (old_id, settled),
                (pending_id, pending),
            ):
                session.add(
                    IdentificationRunModel(
                        id=run_id,
                        inventory_record_id=inventory.id,
                        fingerprint_id=fingerprint.id,
                        source_size_bytes=inventory.size_bytes,
                        source_modified_time_ns=inventory.modified_time_ns,
                        resolver_version="synthetic",
                        scoring_policy_version="synthetic",
                        status="completed",
                        created_at=now,
                    )
                )
            session.flush()
            settled.current_identification_run_id = current_id
            pending.current_identification_run_id = pending_id
            settled.review_state = "not_ready"
            settled.identification_state = "identified"
            settled.date = "1987-11-01"
            pending.review_state = "required"
        engine.dispose()
        config = _config(path)
        command.downgrade(config, _MIGRATION.down_revision)
        if statistics != "absent":
            with engine.begin() as connection:
                connection.exec_driver_sql("ANALYZE")
                if statistics == "stale":
                    connection.exec_driver_sql("UPDATE sqlite_stat1 SET stat = '2 1'")
            engine.dispose()
        plan: list[str] = []

        def plan_backfill(connection, _cursor, sql, parameters, _context, _many):
            if sql.lstrip().startswith("UPDATE identification_runs AS run"):
                plan.extend(
                    row[3]
                    for row in connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, parameters)
                )

        sa.event.listen(sa.Engine, "before_cursor_execute", plan_backfill)
        try:
            command.upgrade(config, _MIGRATION.revision)
        finally:
            sa.event.remove(sa.Engine, "before_cursor_execute", plan_backfill)
        assert any("SEARCH run " in step and "(id=?)" in step for step in plan), plan
        assert not any("SCAN i" in step or "SCAN run" in step for step in plan), plan
        with factory() as session:
            snapshots = dict(
                session.execute(
                    sa.select(IdentificationRunModel.id, IdentificationRunModel.settled_values_json)
                )
                .tuples()
                .all()
            )
        assert snapshots[old_id] is None
        assert snapshots[pending_id] is None
        snapshot = snapshots[current_id]
        assert snapshot is not None
        assert json.loads(snapshot) == [
            "Current title",
            "Current artist",
            "Current compilation",
            "1987-11-01",
            None,
            None,
            None,
            None,
        ]
    finally:
        engine.dispose()


def test_downgrade_refuses_to_discard_saved_keep_choices(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    engine = create_database(path)
    factory = create_session_factory(engine)
    song = tmp_path / "Song.mp3"
    _inspected_file(factory, song)
    try:
        with factory.begin() as session:
            review = IdentificationReviewRepository(session)
            candidate = review.replace_candidates(song, (_candidate(),))[0]
            review.approve_candidate(song, candidate.id)
        table = ReviewDecisionModel.__table__
        with engine.begin() as connection:
            recorded = dict(connection.execute(sa.select(table)).mappings().one())
            recorded.pop("sequence")
            decision_id = str(uuid4())
            connection.execute(
                table.insert().values(
                    **{
                        **recorded,
                        "id": decision_id,
                        "review_choices_json": '{"keep":["title"],"date":null}',
                    }
                )
            )
        engine.dispose()
        with pytest.raises(RuntimeError, match="discard saved Review choices"):
            command.downgrade(_config(path), _MIGRATION.down_revision)
        with engine.connect() as connection:
            assert (
                connection.scalar(
                    sa.select(table.c.review_choices_json).where(table.c.id == decision_id)
                )
                == '{"keep":["title"],"date":null}'
            )
    finally:
        engine.dispose()
