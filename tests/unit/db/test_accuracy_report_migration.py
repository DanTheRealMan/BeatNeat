"""Migration 0122: the accuracy reports and the refitted models migrate on their own."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.application.evidence_confidence import default_model
from beatneat.application.evidence_confidence_refit import active_model
from beatneat.db.accuracy_report_repository import AccuracyReportRepository
from beatneat.db.engine import create_database, create_session_factory

_REVISION = "0122_accuracy_reports"
_MODEL_ROW = (
    "INSERT INTO evidence_confidence_models (id, name, status, based_on, examples, document, "
    "metrics, created_at, applied_at, operation_id) VALUES (:id, :name, :status, 'shipped', 3, "
    ":document, '{}', '2026-12-01T04:00:00+00:00', :applied, :operation)"
)


def _report(report_id: str) -> dict[str, object]:
    return {
        "id": report_id,
        "created_at": "2026-12-01T04:00:00+00:00",
        "window_days": 30,
        "model": "shipped",
        "confident": {"count": 40, "right": 38},
        "falls_behind": False,
        "refit": {"suggested": False},
    }


def test_the_migration_round_trips_and_guards_its_rows(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    scripts = migration_scripts()
    revision = scripts.get_revision(_REVISION)
    assert revision is not None and revision.down_revision == "0121_mood_axes"
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    try:
        with factory.begin() as session:
            AccuracyReportRepository(session).save(_report("a" * 32))
        with factory() as session:
            assert AccuracyReportRepository(session).latest() == json.loads(
                json.dumps(_report("a" * 32))
            )
        # One active model at most, and a previewed row is never applied.
        document = json.dumps(default_model().document())
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.execute(
                text(_MODEL_ROW),
                {
                    "id": "b" * 32,
                    "name": "previewed",
                    "status": "previewed",
                    "document": document,
                    "applied": "2026-12-01T04:00:00+00:00",
                    "operation": "c" * 32,
                },
            )
        with factory.begin() as session:
            for row_id, operation in (("d" * 32, "e" * 32),):
                session.execute(
                    text(_MODEL_ROW),
                    {
                        "id": row_id,
                        "name": "refitted",
                        "status": "active",
                        "document": json.dumps({**default_model().document(), "name": "refitted"}),
                        "applied": "2026-12-01T04:00:00+00:00",
                        "operation": operation,
                    },
                )
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.execute(
                text(_MODEL_ROW),
                {
                    "id": "f" * 32,
                    "name": "second",
                    "status": "active",
                    "document": document,
                    "applied": "2026-12-01T04:00:00+00:00",
                    "operation": "0" * 32,
                },
            )
        with factory() as session:
            assert active_model(session).name == "refitted"
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not inspect(engine).has_table("accuracy_reports")
        assert not inspect(engine).has_table("evidence_confidence_models")
        # Without the tables the shipped model applies.
        with factory() as session:
            assert active_model(session).name == default_model().name
        engine.dispose()
        command.upgrade(config, _REVISION)
        with factory() as session:
            assert AccuracyReportRepository(session).count() == 0
            assert session.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()
