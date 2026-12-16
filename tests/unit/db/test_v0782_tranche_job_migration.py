"""Migration 0071_tranche_jobs (0.7.82 part A): round trip, guards and the downgrade refusal."""

from __future__ import annotations

import uuid
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from beatneat.db.tranche_repository import TrancheJobRepository

PREVIOUS = "0070_foreign_key_child_indexes"
REVISION = "0071_tranche_jobs"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _engine(database_path: Path) -> Engine:
    engine = create_engine(f"sqlite:///{database_path}", future=True)

    @event.listens_for(engine, "connect")
    def _foreign_keys(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def _insert(session: Session, *, items: int = 2) -> str:
    tranche_id = uuid.uuid4().hex
    TrancheJobRepository(session).insert(
        tranche_id=tranche_id,
        name="test",
        document_sha256="a" * 64,
        settings={"pilot_size": 1, "batch_size": 250, "gate_max_failures": 0},
        steps={"freeze": {"status": "pending"}, "receipt": {"status": "pending"}},
        items=[
            {
                "index": index,
                "path": f"C:/music/{index}.mp3",
                "current_path": f"C:/music/{index}.mp3",
                "inventory_record_id": None,
                "decision": "automatic",
                "pilot": index == 0,
            }
            for index in range(items)
        ],
    )
    return tranche_id


@pytest.mark.migration_round_trip
def test_migration_round_trip_guards_and_downgrade_refusal(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    command.upgrade(config, REVISION)
    engine = _engine(database_path)
    tables = set(inspect(engine).get_table_names())
    assert {"tranche_jobs", "tranche_job_items"} <= tables
    indexes = {item["name"] for item in inspect(engine).get_indexes("tranche_job_items")}
    # 0.7.81: every foreign-key child column has an index.
    assert "ix_tranche_job_item_inventory_record" in indexes
    foreign_keys = {
        item["referred_table"]: item["options"].get("ondelete")
        for item in inspect(engine).get_foreign_keys("tranche_job_items")
    }
    assert foreign_keys == {"tranche_jobs": "CASCADE", "inventory_records": "SET NULL"}
    with Session(engine) as session, session.begin():
        tranche_id = _insert(session)
        repository = TrancheJobRepository(session)
        repository.update_item(tranche_id, 0, state="written", outcome="applied")
        repository.update(tranche_id, status="running", step="write")
    # A job in progress keeps its items.
    with (
        pytest.raises(IntegrityError, match="in progress are kept"),
        Session(engine) as session,
        session.begin(),
    ):
        session.execute(
            text("DELETE FROM tranche_job_items WHERE tranche_id = :id"), {"id": tranche_id}
        )
    with (
        pytest.raises(IntegrityError, match="may be deleted"),
        Session(engine) as session,
        session.begin(),
    ):
        session.execute(text("DELETE FROM tranche_jobs WHERE tranche_id = :id"), {"id": tranche_id})
    # Shape: an unknown status, a completed job without a receipt.
    with (
        pytest.raises(IntegrityError),
        Session(engine) as session,
        session.begin(),
    ):
        TrancheJobRepository(session).update(tranche_id, status="exploded")
    with (
        pytest.raises(IntegrityError),
        Session(engine) as session,
        session.begin(),
    ):
        TrancheJobRepository(session).update(
            tranche_id, status="completed", finished_at="2026-10-24T00:00:00+00:00"
        )
    with Session(engine) as session, session.begin():
        TrancheJobRepository(session).update(
            tranche_id,
            status="completed",
            receipt={"item_count": 2},
            finished_at="2026-10-24T00:00:00+00:00",
        )
    # A completed job and its items never change.
    with (
        pytest.raises(IntegrityError, match="never changes"),
        Session(engine) as session,
        session.begin(),
    ):
        TrancheJobRepository(session).update(tranche_id, name="renamed")
    with (
        pytest.raises(IntegrityError, match="never change"),
        Session(engine) as session,
        session.begin(),
    ):
        TrancheJobRepository(session).update_item(tranche_id, 1, state="written")
    with Session(engine) as session:
        repository = TrancheJobRepository(session)
        job = repository.get(tranche_id)
        assert job is not None and job.status == "completed" and job.item_count == 2
        assert repository.find_by_document("a" * 64) == job
        assert [item.state for item in repository.items(tranche_id)] == ["written", "pending"]
        assert repository.item_counts(tranche_id)["state"] == {"pending": 1, "written": 1}
    engine.dispose()

    with pytest.raises(RuntimeError, match="Tranche jobs are present"):
        command.downgrade(config, PREVIOUS)
    engine = _engine(database_path)
    with Session(engine) as session, session.begin():
        session.execute(text("DELETE FROM tranche_jobs"))
        assert session.execute(text("SELECT count(*) FROM tranche_job_items")).scalar_one() == 0
    engine.dispose()
    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "tranche_jobs" not in inspect(engine).get_table_names()
    engine.dispose()
