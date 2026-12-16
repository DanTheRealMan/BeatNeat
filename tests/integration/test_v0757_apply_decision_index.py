"""0.7.57: file Apply events are found by their Review decision through an index.

Example (read-only measurement): every metadata Apply asked twice whether its decision already
had a live or committed Apply, once in ``latest_blocking_apply_for_decision`` and once in the
trigger ``trg_file_apply_single_live_decision`` when its intent was inserted. Both parsed every
file Apply payload (216,502 events, 710 MB): 1.37 s and 1.30 s of each file of a 256-file
release-id repair, about 4.1 s a file. Migration 0064 indexes exactly the expression both
compare; the first test proves that revision's round trip.

0.8.36 (part JX, migration 0096): every payload is stored compressed since 0.8.31, so that
expression index held NULL for every event; the lookup and the trigger read the decision column
(``ix_file_event_apply_decision_id``) instead, and the second test proves the head uses it.
"""

from __future__ import annotations

import importlib
import json
import re
import uuid
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, text

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.file_transaction_repository import FileTransactionEventStore

PREVIOUS = "0063_artist_name_authority"
# 0.7.62: later revisions follow; this contract upgrades to its own revision.
REVISION = "0064_file_apply_decision_index"
INDEX = "ix_file_event_apply_decision"
APPLY_DECISION_EXPRESSION = importlib.import_module(
    f"beatneat.db.migrations.versions.{REVISION}"
).DECISION_EXPRESSION
# 0.8.36 (part JX): the head's decision index.
COLUMN_INDEX = "ix_file_event_apply_decision_id"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _index_sql(engine: Engine) -> str | None:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = :name"),
            {"name": INDEX},
        ).first()
    return None if row is None else str(row[0])


def _normalized(sql: str) -> str:
    return re.sub(r"\s+", "", sql).replace("prior.", "")


@pytest.mark.migration_round_trip
def test_the_migration_round_trips_and_indexes_the_compared_expression(tmp_path: Path) -> None:
    database_path = tmp_path / "decision-index.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _index_sql(engine) is None
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    created = _index_sql(engine)
    assert created is not None
    assert _normalized(APPLY_DECISION_EXPRESSION) in _normalized(created)
    assert "WHERE transaction_kind = 'file_apply'" in created
    with engine.connect() as connection:
        trigger = str(
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
                    "AND name = 'trg_file_apply_single_live_decision'"
                )
            ).scalar_one()
        )
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    # The trigger compares exactly the indexed expression (its alias aside).
    assert _normalized(APPLY_DECISION_EXPRESSION) in _normalized(trigger)
    assert revision == REVISION
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _index_sql(engine) is None
    engine.dispose()
    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert _index_sql(engine) == created
    engine.dispose()


def test_the_decision_lookup_and_the_single_live_apply_trigger_use_the_column_index(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    factory = create_session_factory(engine)
    statements: list[tuple[str, object]] = []

    def capture(*arguments: object) -> None:
        statements.append((str(arguments[2]), arguments[3]))

    event.listen(engine, "before_cursor_execute", capture)
    assert (
        FileTransactionEventStore(factory).latest_blocking_apply_for_decision(str(uuid.uuid4()))
        is None
    )
    event.remove(engine, "before_cursor_execute", capture)
    lookups = [item for item in statements if "file_transaction_events" in item[0]]
    assert lookups
    with engine.connect() as connection:
        for statement, parameters in lookups:
            plan = " ".join(
                str(row[3])
                for row in connection.exec_driver_sql(
                    "EXPLAIN QUERY PLAN " + statement,
                    parameters,  # type: ignore[arg-type]
                ).all()
            )
            assert f"INDEX {COLUMN_INDEX} " in plan, (statement, plan)
            assert "<expr>" not in plan, (statement, plan)
        trigger = str(
            connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
                    "AND name = 'trg_file_apply_single_live_decision'"
                )
            ).scalar_one()
        )
        exists = trigger[trigger.index("EXISTS (") + len("EXISTS (") : trigger.index(") THEN")]
        query = (
            "EXPLAIN QUERY PLAN SELECT EXISTS ("
            + exists.replace("NEW.payload_document", ":payload")
            .replace("NEW.payload_compressed", "NULL")
            .replace("NEW.operation_id", ":operation")
            + ")"
        )
        payload = json.dumps({"manifest_document": json.dumps({"decision_id": str(uuid.uuid4())})})
        plan = " ".join(
            str(row[3])
            for row in connection.execute(
                text(query), {"payload": payload, "operation": "0" * 32}
            ).all()
        )
    assert f"SEARCH prior USING INDEX {COLUMN_INDEX} (manifest_decision_id=?)" in plan, plan
    assert "SCAN prior" not in plan, plan
    engine.dispose()
