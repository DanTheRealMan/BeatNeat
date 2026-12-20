"""The append-only lossless conversion journal (migration 0058, 0.7.42).

The repository's transition table and the SQL insert trigger must agree for every pair of event
types; the journal can never be updated or deleted, and the migration round-trips.
"""

from __future__ import annotations

import itertools
import json
from collections import deque
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.lossless_conversion_repository import (
    EVENT_TYPES,
    FIRST_EVENTS,
    INTERRUPTED_HEADS,
    TRANSITIONS,
    LosslessConversionEventStore,
    fold_operation,
)


def _path_to(event_type: str) -> list[str]:
    """A legal event sequence ending in ``event_type`` (breadth-first over TRANSITIONS)."""

    queue = deque([[first] for first in sorted(FIRST_EVENTS)])
    while queue:
        sequence = queue.popleft()
        if sequence[-1] == event_type:
            return sequence
        queue.extend(
            [*sequence, after] for before, after in sorted(TRANSITIONS) if before == sequence[-1]
        )
    raise AssertionError(f"{event_type} is unreachable")


@pytest.fixture
def store(tmp_path: Path) -> LosslessConversionEventStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return LosslessConversionEventStore(create_session_factory(engine))


def _insert(
    store: LosslessConversionEventStore,
    operation_id: str,
    index: int,
    event_type: str,
    *,
    source: str = "C:/m/a.wav",
    payload: str = '{"message":"m"}',
) -> None:
    with store._session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO lossless_conversion_events (operation_id, event_index, event_type, "
                "source_path, payload_document, occurred_at) VALUES (:o, :i, :t, :s, :p, :at)"
            ),
            {
                "o": operation_id,
                "i": index,
                "t": event_type,
                "s": source,
                "p": payload,
                "at": datetime(2026, 10, 3, tzinfo=UTC),
            },
        )


def test_every_state_is_reachable_and_heads_are_classified() -> None:
    assert {after for _before, after in TRANSITIONS} | FIRST_EVENTS == EVENT_TYPES
    for event_type in EVENT_TYPES:
        assert _path_to(event_type)[-1] == event_type
    terminal = {"BLOCKED", "FAILED", "UNDONE"}
    assert not any(before in terminal for before, _after in TRANSITIONS)
    assert INTERRUPTED_HEADS.isdisjoint(terminal | {"COMPLETED", "UNDO_FAILED"})


def test_python_and_sql_agree_on_every_transition(store: LosslessConversionEventStore) -> None:
    counter = itertools.count(1)
    for before, after in itertools.product(sorted(EVENT_TYPES), repeat=2):
        prefix = _path_to(before)
        python_id = f"{next(counter):032x}"
        sql_id = f"{next(counter):032x}"
        for event_type in prefix:
            store.append(
                operation_id=python_id, event_type=event_type, source_path="a", message="m"
            )  # type: ignore[arg-type]
        for index, event_type in enumerate(prefix, start=1):
            _insert(store, sql_id, index, event_type, source="a")
        legal = (before, after) in TRANSITIONS
        try:
            store.append(operation_id=python_id, event_type=after, source_path="a", message="m")  # type: ignore[arg-type]
            python_ok = True
        except ValueError:
            python_ok = False
        try:
            _insert(store, sql_id, len(prefix) + 1, after, source="a")
            sql_ok = True
        except DBAPIError:
            sql_ok = False
        assert (python_ok, sql_ok) == (legal, legal), (before, after)


def test_the_journal_is_append_only_and_shape_checked(store: LosslessConversionEventStore) -> None:
    operation_id = "a" * 32
    store.append(operation_id=operation_id, event_type="STARTED", source_path="s", message="m")
    for statement in (
        "UPDATE lossless_conversion_events SET event_type = 'FAILED'",
        "DELETE FROM lossless_conversion_events",
    ):
        with (
            pytest.raises(DBAPIError, match="append-only"),
            store._session_factory.begin() as session,
        ):
            session.execute(text(statement))
    with pytest.raises(DBAPIError, match="initial state"):
        _insert(store, "b" * 32, 1, "COMPLETED")
    with pytest.raises(DBAPIError, match="contiguous"):
        _insert(store, operation_id, 3, "VERIFIED", source="s")
    with pytest.raises(DBAPIError, match="illegal"):
        _insert(store, operation_id, 2, "VERIFIED", source="another source")
    for payload in ('{"no":"message"}', "[1]", "not json"):
        with pytest.raises(DBAPIError):
            _insert(store, "c" * 32, 1, "STARTED", payload=payload)
    with pytest.raises(DBAPIError):
        _insert(store, "NOT-HEX" + "0" * 25, 1, "STARTED")
    with pytest.raises(ValueError, match="32 lowercase hex"):
        store.append(operation_id="xyz", event_type="STARTED", source_path="s", message="m")
    with pytest.raises(ValueError, match="cannot change"):
        store.append(operation_id=operation_id, event_type="FAILED", source_path="t", message="m")
    with pytest.raises(ValueError, match="begin with STARTED"):
        store.append(operation_id="d" * 32, event_type="FAILED", source_path="s", message="m")
    with pytest.raises(ValueError, match="Unknown"):
        store.append(operation_id="d" * 32, event_type="NOPE", source_path="s", message="m")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="source path"):
        store.append(operation_id="d" * 32, event_type="STARTED", source_path="", message="m")


def test_operations_fold_into_their_current_state(store: LosslessConversionEventStore) -> None:
    converted = "1" * 32
    for event_type, details in (
        ("STARTED", {"target_path": "C:/m/a.flac"}),
        ("VERIFIED", None),
        ("PROMOTED", None),
        ("ORIGINAL_RECOVERY_INTENT", None),
        ("ORIGINAL_RECOVERED", {"recovery_path": "R:/a.wav"}),
        ("COMPLETED", {"outcome": "converted"}),
    ):
        store.append(
            operation_id=converted,
            event_type=event_type,  # type: ignore[arg-type]
            source_path="C:/m/a.wav",
            message=f"{event_type}\n  message",
            details=details,
        )
    blocked = "2" * 32
    store.append(
        operation_id=blocked,
        event_type="BLOCKED",
        source_path="C:/m/b.wav",
        message="taken",
        details={"outcome": "collision", "target_path": "C:/m/b.flac"},
    )
    interrupted = "3" * 32
    store.append(operation_id=interrupted, event_type="STARTED", source_path="c", message="m")

    recent = store.list_recent(limit=10)

    assert [item.operation_id for item in recent] == [interrupted, blocked, converted]
    done = recent[2]
    assert (done.state, done.outcome, done.undo_available) == ("COMPLETED", "converted", True)
    assert done.original_replaced is True and done.original_recovery_path == "R:/a.wav"
    assert done.target_path == "C:/m/a.flac" and done.event_count == 6
    assert done.message == "COMPLETED message"
    assert (recent[1].state, recent[1].outcome, recent[1].undo_available) == (
        "BLOCKED",
        "collision",
        False,
    )
    assert store.interrupted_operation_ids() == (interrupted,)
    assert store.operation("4" * 32) is None
    with pytest.raises(ValueError, match="between 1 and 1000"):
        store.list_recent(limit=0)
    for event_type in ("UNDO_STARTED", "ORIGINAL_RESTORED", "FLAC_RECOVERED", "UNDONE"):
        store.append(
            operation_id=converted,
            event_type=event_type,  # type: ignore[arg-type]
            source_path="C:/m/a.wav",
            message="m",
            details={"recovery_path": "R:/a.flac"} if event_type == "FLAC_RECOVERED" else None,
        )
    undone = fold_operation(store.events(converted))
    assert (undone.state, undone.outcome, undone.original_replaced) == ("UNDONE", "undone", False)
    assert undone.flac_recovery_path == "R:/a.flac" and undone.undo_available is False


def test_oversized_details_are_bounded(store: LosslessConversionEventStore) -> None:
    event = store.append(
        operation_id="e" * 32,
        event_type="STARTED",
        source_path="s",
        message="x" * 10_000,
        details={"blob": "y" * 70_000},
    )
    assert len(event.message) == 4096
    with store._session_factory() as session:
        document = session.execute(
            text("SELECT payload_document FROM lossless_conversion_events")
        ).scalar_one()
    assert json.loads(document)["details"] == {"truncated": True}


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


@pytest.mark.migration_round_trip
def test_migration_upgrade_downgrade_round_trip(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, "0057_artwork_recovery_roll_forward")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "lossless_conversion_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "lossless_conversion_events" in inspect(engine).get_table_names()
    triggers = {
        row[0]
        for row in engine.connect().execute(
            text("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'lossless%'")
        )
    }
    assert triggers == {
        "lossless_conversion_events_insert_guard",
        "lossless_conversion_events_update_guard",
        "lossless_conversion_events_delete_guard",
        "lossless_conversion_playlist_event_insert_guard",
        "lossless_conversion_playlist_checkpoint_insert_guard",
        "lossless_conversion_playlist_checkpoint_update_guard",
        "lossless_conversion_playlist_checkpoint_delete_guard",
    }
    engine.dispose()

    command.downgrade(config, "0057_artwork_recovery_roll_forward")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "lossless_conversion_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, "head")
    store = LosslessConversionEventStore(
        create_session_factory(create_engine(f"sqlite:///{database_path}", future=True))
    )
    store.append(operation_id="f" * 32, event_type="STARTED", source_path="s", message="m")
    with pytest.raises(RuntimeError, match="history is present"):
        command.downgrade(config, "0057_artwork_recovery_roll_forward")
