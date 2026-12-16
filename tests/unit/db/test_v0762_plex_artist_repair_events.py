"""The append-only Plex artist repair journal (migration 0065, 0.7.62).

The repository's transitions and the SQL insert trigger agree for every pair of event types, the
journal can never be updated or deleted, operations fold into their state (steps done, Undo
availability) and the migration round-trips (refusing a downgrade over recorded repairs).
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
from beatneat.db.plex_artist_repair_repository import (
    EVENT_TYPES,
    FIRST_EVENTS,
    INTERRUPTED_HEADS,
    TERMINAL_EVENTS,
    TRANSITIONS,
    UNDOABLE_HEADS,
    PlexArtistRepairEventStore,
)

PREVIOUS = "0064_file_apply_decision_index"
REVISION = "0065_plex_artist_repair_events"
ARTIST = "185471"


def _path_to(event_type: str) -> list[str]:
    queue = deque([[first] for first in sorted(FIRST_EVENTS)])
    while queue:
        sequence = queue.popleft()
        if sequence[-1] == event_type:
            return sequence
        queue.extend(
            [*sequence, after]
            for before, after in sorted(TRANSITIONS)
            if before == sequence[-1] and after not in sequence
        )
    raise AssertionError(f"{event_type} is unreachable")


@pytest.fixture
def store(tmp_path: Path) -> PlexArtistRepairEventStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return PlexArtistRepairEventStore(create_session_factory(engine))


def _insert(
    store: PlexArtistRepairEventStore,
    operation_id: str,
    index: int,
    event_type: str,
    *,
    artist: str = ARTIST,
    payload: str = '{"message":"m"}',
) -> None:
    with store._session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO plex_artist_repair_events (operation_id, event_index, event_type, "
                "artist_rating_key, payload_document, occurred_at) VALUES (:o, :i, :t, :a, :p, "
                ":at)"
            ),
            {
                "o": operation_id,
                "i": index,
                "t": event_type,
                "a": artist,
                "p": payload,
                "at": datetime(2026, 10, 7, tzinfo=UTC),
            },
        )


def test_states_are_reachable_and_undo_starts_from_an_outcome() -> None:
    assert {after for _before, after in TRANSITIONS} | FIRST_EVENTS == EVENT_TYPES
    assert not any(before in TERMINAL_EVENTS for before, _after in TRANSITIONS)
    assert {before for before, after in TRANSITIONS if after == "UNDO_STARTED"} == UNDOABLE_HEADS
    assert {"STARTED", "STEP", "UNDO_STARTED"} == INTERRUPTED_HEADS


def test_python_and_sql_agree_on_every_transition(store: PlexArtistRepairEventStore) -> None:
    counter = itertools.count(1)
    for before, after in itertools.product(sorted(EVENT_TYPES), repeat=2):
        prefix = _path_to(before)
        python_id = f"{next(counter):032x}"
        sql_id = f"{next(counter):032x}"
        for event_type in prefix:
            store.append(
                operation_id=python_id,
                event_type=event_type,  # type: ignore[arg-type]
                artist_rating_key=ARTIST,
                message="m",
            )
        for index, event_type in enumerate(prefix, start=1):
            _insert(store, sql_id, index, event_type)
        legal = (before, after) in TRANSITIONS
        try:
            store.append(
                operation_id=python_id,
                event_type=after,  # type: ignore[arg-type]
                artist_rating_key=ARTIST,
                message="m",
            )
            python_ok = True
        except ValueError:
            python_ok = False
        try:
            _insert(store, sql_id, len(prefix) + 1, after)
            sql_ok = True
        except DBAPIError:
            sql_ok = False
        assert (python_ok, sql_ok) == (legal, legal), (before, after)


def test_the_journal_is_append_only_and_shape_checked(store: PlexArtistRepairEventStore) -> None:
    operation_id = "a" * 32
    store.append(
        operation_id=operation_id, event_type="STARTED", artist_rating_key=ARTIST, message="m"
    )
    for statement in (
        "UPDATE plex_artist_repair_events SET event_type = 'FAILED'",
        "DELETE FROM plex_artist_repair_events",
    ):
        with (
            pytest.raises(DBAPIError, match="append-only"),
            store._session_factory.begin() as session,
        ):
            session.execute(text(statement))
    with pytest.raises(DBAPIError, match="initial state"):
        _insert(store, "b" * 32, 1, "VERIFIED")
    with pytest.raises(DBAPIError, match="contiguous"):
        _insert(store, operation_id, 3, "STEP")
    with pytest.raises(DBAPIError, match="illegal"):
        _insert(store, operation_id, 2, "STEP", artist="999")
    for payload in ('{"no":"message"}', "[1]", "not json"):
        with pytest.raises(DBAPIError):
            _insert(store, "c" * 32, 1, "STARTED", payload=payload)
    with pytest.raises(DBAPIError):
        _insert(store, "c" * 32, 1, "STARTED", artist="1 2")
    with pytest.raises(ValueError, match="32 lowercase hex"):
        store.append(
            operation_id="xyz", event_type="STARTED", artist_rating_key=ARTIST, message="m"
        )
    with pytest.raises(ValueError, match="item cannot change"):
        store.append(
            operation_id=operation_id, event_type="STEP", artist_rating_key="1", message="m"
        )
    with pytest.raises(ValueError, match="begin with STARTED"):
        store.append(
            operation_id="d" * 32, event_type="STEP", artist_rating_key=ARTIST, message="m"
        )
    with pytest.raises(ValueError, match="rating key"):
        store.append(
            operation_id="d" * 32, event_type="STARTED", artist_rating_key="a/b", message="m"
        )
    with pytest.raises(ValueError, match="1 MB"):
        store.append(
            operation_id="e" * 32,
            event_type="STARTED",
            artist_rating_key=ARTIST,
            message="m",
            details={"blob": "x" * 1_100_000},
        )


def test_operations_fold_steps_undo_and_interruptions(store: PlexArtistRepairEventStore) -> None:
    done = "1" * 32
    batch = "f" * 32
    store.append(
        operation_id=done,
        event_type="STARTED",
        artist_rating_key=ARTIST,
        message="m",
        details={
            "batch_id": batch,
            "class": "title_differs",
            "before": {"title": "JA-Z", "guid": "plex://artist/1"},
            "steps": [{"kind": "retitle", "title": "Jay-Z"}],
        },
    )
    store.append(
        operation_id=done,
        event_type="STEP",
        artist_rating_key=ARTIST,
        message="retitled",
        details={"step": {"kind": "retitle", "title_before": "JA-Z", "title_after": "Jay-Z"}},
    )
    store.append(operation_id=done, event_type="VERIFIED", artist_rating_key=ARTIST, message="v")
    refile_only = "2" * 32
    store.append(
        operation_id=refile_only,
        event_type="STARTED",
        artist_rating_key="7",
        message="m",
        details={"batch_id": batch},
    )
    store.append(
        operation_id=refile_only,
        event_type="STEP",
        artist_rating_key="7",
        message="m",
        details={"step": {"kind": "refile", "tracks": []}},
    )
    store.append(
        operation_id=refile_only, event_type="VERIFIED", artist_rating_key="7", message="v"
    )
    stopped = "3" * 32
    store.append(operation_id=stopped, event_type="STARTED", artist_rating_key="9", message="m")

    recent = store.list_recent(limit=10)
    assert [item.operation_id for item in recent] == [stopped, refile_only, done]
    repaired = recent[2]
    assert repaired.state == "VERIFIED" and repaired.item_class == "title_differs"
    assert repaired.before["title"] == "JA-Z" and repaired.batch_id == batch
    assert [step["kind"] for step in repaired.steps_done] == ["retitle"]
    assert repaired.undo_available is True
    assert recent[1].undo_available is False  # a re-file is not undone
    assert recent[0].interrupted is True and recent[0].undo_available is False
    assert store.interrupted_operation_ids() == (stopped,)
    assert [item.operation_id for item in store.list_recent(artist_rating_key=ARTIST)] == [done]
    assert {item.operation_id for item in store.list_recent(batch_id=batch)} == {done, refile_only}

    store.append(
        operation_id=done, event_type="UNDO_STARTED", artist_rating_key=ARTIST, message="u"
    )
    store.append(operation_id=done, event_type="UNDONE", artist_rating_key=ARTIST, message="u")
    undone = store.operation(done)
    assert undone is not None and undone.state == "UNDONE"
    assert undone.steps_done == () and undone.undo_available is False
    assert undone.document()["undo_available"] is False
    with pytest.raises(ValueError, match="between 1 and 1000"):
        store.list_recent(limit=0)
    with store._session_factory() as session:
        document = (
            session.execute(
                text(
                    "SELECT payload_document FROM plex_artist_repair_events WHERE "
                    "event_index = 1 AND operation_id = :o"
                ),
                {"o": done},
            )
            .scalars()
            .first()
        )
    assert json.loads(str(document))["details"]["before"]["title"] == "JA-Z"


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
    assert "plex_artist_repair_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        assert "plex_artist_repair_events" in inspect(engine).get_table_names()
        triggers = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND name LIKE 'plex_artist%'"
                )
            )
        }
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert revision == REVISION
    assert triggers == {
        "plex_artist_repair_events_insert_guard",
        "plex_artist_repair_events_update_guard",
        "plex_artist_repair_events_delete_guard",
    }
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "plex_artist_repair_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    PlexArtistRepairEventStore(create_session_factory(engine)).append(
        operation_id="f" * 32, event_type="STARTED", artist_rating_key=ARTIST, message="m"
    )
    engine.dispose()
    with pytest.raises(RuntimeError, match="repair history is present"):
        command.downgrade(config, PREVIOUS)
