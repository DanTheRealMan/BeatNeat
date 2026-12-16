"""The append-only Plex duplicate-album merge journal (migration 0061, 0.7.44).

The repository's transitions and the SQL insert trigger agree for every pair of event types, the
journal can never be updated or deleted, and the migration round-trips (refusing a downgrade over
recorded merges).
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
from beatneat.db.plex_album_merge_repository import (
    EVENT_TYPES,
    FIRST_EVENTS,
    INTERRUPTED_HEADS,
    TERMINAL_EVENTS,
    TRANSITIONS,
    PlexAlbumMergeEventStore,
)

PREVIOUS = "0060_duplicate_recovery_lookup_indexes"
# 0.7.46: later revisions follow; this contract upgrades to its own revision.
REVISION = "0061_plex_album_merge_events"
GROUP = "10146:revolver"


def _path_to(event_type: str) -> list[str]:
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
def store(tmp_path: Path) -> PlexAlbumMergeEventStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return PlexAlbumMergeEventStore(create_session_factory(engine))


def _insert(
    store: PlexAlbumMergeEventStore,
    operation_id: str,
    index: int,
    event_type: str,
    *,
    group: str = GROUP,
    payload: str = '{"message":"m"}',
) -> None:
    with store._session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO plex_album_merge_events (operation_id, event_index, event_type, "
                "group_id, payload_document, occurred_at) VALUES (:o, :i, :t, :g, :p, :at)"
            ),
            {
                "o": operation_id,
                "i": index,
                "t": event_type,
                "g": group,
                "p": payload,
                "at": datetime(2026, 10, 3, tzinfo=UTC),
            },
        )


def test_states_are_reachable_and_terminal() -> None:
    assert {after for _before, after in TRANSITIONS} | FIRST_EVENTS == EVENT_TYPES
    assert not any(before in TERMINAL_EVENTS for before, _after in TRANSITIONS)
    assert {"STARTED", "MERGED"} == INTERRUPTED_HEADS


def test_python_and_sql_agree_on_every_transition(store: PlexAlbumMergeEventStore) -> None:
    counter = itertools.count(1)
    for before, after in itertools.product(sorted(EVENT_TYPES), repeat=2):
        prefix = _path_to(before)
        python_id = f"{next(counter):032x}"
        sql_id = f"{next(counter):032x}"
        for event_type in prefix:
            store.append(operation_id=python_id, event_type=event_type, group_id=GROUP, message="m")  # type: ignore[arg-type]
        for index, event_type in enumerate(prefix, start=1):
            _insert(store, sql_id, index, event_type)
        legal = (before, after) in TRANSITIONS
        try:
            store.append(operation_id=python_id, event_type=after, group_id=GROUP, message="m")  # type: ignore[arg-type]
            python_ok = True
        except ValueError:
            python_ok = False
        try:
            _insert(store, sql_id, len(prefix) + 1, after)
            sql_ok = True
        except DBAPIError:
            sql_ok = False
        assert (python_ok, sql_ok) == (legal, legal), (before, after)


def test_the_journal_is_append_only_and_shape_checked(store: PlexAlbumMergeEventStore) -> None:
    operation_id = "a" * 32
    store.append(operation_id=operation_id, event_type="STARTED", group_id=GROUP, message="m")
    for statement in (
        "UPDATE plex_album_merge_events SET event_type = 'FAILED'",
        "DELETE FROM plex_album_merge_events",
    ):
        with (
            pytest.raises(DBAPIError, match="append-only"),
            store._session_factory.begin() as session,
        ):
            session.execute(text(statement))
    with pytest.raises(DBAPIError, match="initial state"):
        _insert(store, "b" * 32, 1, "VERIFIED")
    with pytest.raises(DBAPIError, match="contiguous"):
        _insert(store, operation_id, 3, "MERGED")
    with pytest.raises(DBAPIError, match="illegal"):
        _insert(store, operation_id, 2, "MERGED", group="1:another")
    for payload in ('{"no":"message"}', "[1]", "not json"):
        with pytest.raises(DBAPIError):
            _insert(store, "c" * 32, 1, "STARTED", payload=payload)
    with pytest.raises(ValueError, match="32 lowercase hex"):
        store.append(operation_id="xyz", event_type="STARTED", group_id=GROUP, message="m")
    with pytest.raises(ValueError, match="group cannot change"):
        store.append(operation_id=operation_id, event_type="MERGED", group_id="1:x", message="m")
    with pytest.raises(ValueError, match="begin with STARTED"):
        store.append(operation_id="d" * 32, event_type="MERGED", group_id=GROUP, message="m")
    with pytest.raises(ValueError, match="group id"):
        store.append(operation_id="d" * 32, event_type="STARTED", group_id="", message="m")
    with pytest.raises(ValueError, match="256 KB"):
        store.append(
            operation_id="e" * 32,
            event_type="STARTED",
            group_id=GROUP,
            message="m",
            details={"blob": "x" * 300_000},
        )


def test_operations_fold_and_interrupted_merges_are_named(
    store: PlexAlbumMergeEventStore,
) -> None:
    done = "1" * 32
    details = {
        "batch_id": "f" * 32,
        "artist": "The Beatles",
        "title": "Revolver",
        "primary_rating_key": "36895",
        "duplicate_rating_keys": ["96595", "149843"],
        "expected_track_count": 42,
        "containers": [{"rating_key": "36895", "track_rating_keys": ["1"]}],
    }
    store.append(
        operation_id=done, event_type="STARTED", group_id=GROUP, message="m", details=details
    )
    store.append(operation_id=done, event_type="MERGED", group_id=GROUP, message="merged")
    store.append(operation_id=done, event_type="VERIFIED", group_id=GROUP, message="verified")
    stopped = "2" * 32
    store.append(operation_id=stopped, event_type="STARTED", group_id="285841:x", message="m")
    store.append(operation_id=stopped, event_type="MERGED", group_id="285841:x", message="m")

    recent = store.list_recent(limit=10)
    assert [item.operation_id for item in recent] == [stopped, done]
    verified = recent[1]
    assert (verified.state, verified.primary_rating_key, verified.duplicate_rating_keys) == (
        "VERIFIED",
        "36895",
        ("96595", "149843"),
    )
    assert verified.interrupted is False and verified.expected_track_count == 42
    assert verified.document()["undo_available"] is False
    assert recent[0].interrupted is True
    assert store.interrupted_operation_ids() == (stopped,)
    assert [item.operation_id for item in store.list_recent(group_id=GROUP)] == [done]
    with pytest.raises(ValueError, match="between 1 and 1000"):
        store.list_recent(limit=0)
    with store._session_factory() as session:
        document = (
            session.execute(
                text("SELECT payload_document FROM plex_album_merge_events WHERE event_index = 1")
            )
            .scalars()
            .first()
        )
    assert json.loads(str(document))["details"]["artist"] == "The Beatles"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


@pytest.mark.migration_round_trip
def test_migration_upgrade_downgrade_round_trip(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "plex_album_merge_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        assert "plex_album_merge_events" in inspect(engine).get_table_names()
        triggers = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND name LIKE 'plex_album%'"
                )
            )
        }
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert revision == REVISION
    assert triggers == {
        "plex_album_merge_events_insert_guard",
        "plex_album_merge_events_update_guard",
        "plex_album_merge_events_delete_guard",
    }
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "plex_album_merge_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    PlexAlbumMergeEventStore(create_session_factory(engine)).append(
        operation_id="f" * 32, event_type="STARTED", group_id=GROUP, message="m"
    )
    engine.dispose()
    with pytest.raises(RuntimeError, match="merge history is present"):
        command.downgrade(config, PREVIOUS)
