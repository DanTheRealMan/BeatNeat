"""The append-only Plex playlist carry journal (migration 0062, 0.7.45).

The repository's transitions and the SQL insert trigger agree for every pair of event types, the
journal can never be updated or deleted, carries fold to their current state, and the migration
round-trips (refusing a downgrade over captured memberships).
"""

from __future__ import annotations

import itertools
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
from beatneat.db.plex_playlist_carry_repository import (
    EVENT_TYPES,
    OPEN_EVENTS,
    TERMINAL_EVENTS,
    TRANSITIONS,
    NewPlexPlaylistCarryEvent,
    PlexPlaylistCarryStore,
)
from beatneat.domain.plex_playlist_carry import PlaylistMembership

PREVIOUS = "0061_plex_album_merge_events"
# Pinned: later revisions (0063, artist-name authority) sit above this one.
REVISION = "0062_plex_playlist_carry_events"
SOURCE = r"M:\Music\Main Library\Billboard Hot 100 Singles 1980\23 Still.mp3"
MEMBERSHIP = PlaylistMembership(
    playlist_key="143136",
    playlist_title="Mellow",
    playlist_item_id=335,
    position=50,
    rating_key="64637",
    guid="local://64637",
    before_item_ids=(334, 333),
    after_item_ids=(336,),
)


def _path_to(event_type: str) -> list[str]:
    queue = deque([["CAPTURED"]])
    while queue:
        sequence = queue.popleft()
        if sequence[-1] == event_type:
            return sequence
        queue.extend(
            [*sequence, after] for before, after in sorted(TRANSITIONS) if before == sequence[-1]
        )
    raise AssertionError(f"{event_type} is unreachable")


@pytest.fixture
def store(tmp_path: Path) -> PlexPlaylistCarryStore:
    engine = create_database(tmp_path / "inventory.sqlite3")
    return PlexPlaylistCarryStore(create_session_factory(engine))


def _insert(
    store: PlexPlaylistCarryStore,
    carry_id: str,
    index: int,
    event_type: str,
    *,
    successor: str | None = "M:\\Music\\Commodores - Still.mp3",
    source: str = SOURCE,
) -> None:
    with store._session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO plex_playlist_carry_events (carry_id, event_index, event_type, "
                "source_path, successor_path, playlist_key, payload_document, occurred_at) "
                "VALUES (:c, :i, :t, :s, :n, '143136', '{\"message\":\"m\"}', :at)"
            ),
            {
                "c": carry_id,
                "i": index,
                "t": event_type,
                "s": source,
                "n": successor,
                "at": datetime(2026, 10, 3, tzinfo=UTC),
            },
        )


def _captured(carry_id: str, successor: str | None = None) -> NewPlexPlaylistCarryEvent:
    return NewPlexPlaylistCarryEvent(
        carry_id=carry_id,
        event_type="CAPTURED",
        message="Entry 50 of Mellow recorded.",
        source_path=SOURCE,
        playlist_key="143136",
        successor_path=successor,
        details={"membership": MEMBERSHIP.document(), "operation_kind": "review.apply"},
    )


def test_states_are_reachable_and_terminal() -> None:
    assert {state for state in EVENT_TYPES if _path_to(state)} == EVENT_TYPES
    assert not any(before in TERMINAL_EVENTS for before, _after in TRANSITIONS)
    assert {"CAPTURED", "RETARGETED", "FAILED"} == OPEN_EVENTS


def test_python_and_sql_agree_on_every_transition(store: PlexPlaylistCarryStore) -> None:
    for number, (before, after) in enumerate(itertools.product(sorted(EVENT_TYPES), repeat=2)):
        carry_id = f"{number:032x}"
        path = _path_to(before)
        for index, event_type in enumerate(path, start=1):
            _insert(store, carry_id, index, event_type)
        legal = (before, after) in TRANSITIONS
        try:
            _insert(store, carry_id, len(path) + 1, after)
        except DBAPIError as exc:
            assert not legal, (before, after, str(exc))
        else:
            assert legal, (before, after)


def test_the_journal_is_append_only_and_shape_checked(store: PlexPlaylistCarryStore) -> None:
    store.append(_captured("a" * 32))
    for statement in (
        "UPDATE plex_playlist_carry_events SET event_type = 'CARRIED'",
        "DELETE FROM plex_playlist_carry_events",
    ):
        with (
            pytest.raises(DBAPIError, match="append-only"),
            store._session_factory.begin() as session,
        ):
            session.execute(text(statement))
    with pytest.raises(DBAPIError, match="needs its successor"):
        _insert(store, "b" * 32, 1, "CAPTURED", successor=None)
        _insert(store, "b" * 32, 2, "CARRIED", successor=None)
    with pytest.raises(DBAPIError, match="illegal"):
        _insert(store, "c" * 32, 1, "CAPTURED")
        _insert(store, "c" * 32, 2, "RETARGETED", source="M:\\elsewhere.mp3")
    with pytest.raises(DBAPIError, match="not contiguous"):
        _insert(store, "d" * 32, 2, "CAPTURED")
    with pytest.raises(ValueError, match="must begin with CAPTURED"):
        store.append(NewPlexPlaylistCarryEvent(carry_id="e" * 32, event_type="FAILED", message="m"))
    with pytest.raises(ValueError, match="successor path"):
        store.append(
            NewPlexPlaylistCarryEvent(carry_id="a" * 32, event_type="RETARGETED", message="m")
        )
    with pytest.raises(ValueError, match="cannot change"):
        store.append(
            NewPlexPlaylistCarryEvent(
                carry_id="a" * 32,
                event_type="ABANDONED",
                message="m",
                playlist_key="999",
            )
        )


def test_carries_fold_to_their_current_state(store: PlexPlaylistCarryStore) -> None:
    store.append_many([_captured("a" * 32), _captured("b" * 32, successor="M:\\kept.mp3")])
    store.append(
        NewPlexPlaylistCarryEvent(
            carry_id="a" * 32,
            event_type="RETARGETED",
            successor_path="M:\\Music\\Commodores - Still.mp3",
            message="moved",
        )
    )
    store.append(
        NewPlexPlaylistCarryEvent(carry_id="a" * 32, event_type="FAILED", message="not in Plex yet")
    )
    store.append(
        NewPlexPlaylistCarryEvent(
            carry_id="b" * 32,
            event_type="CARRIED",
            message="replaced",
            details={"action": "replaced", "new_playlist_item_id": 4600},
        )
    )

    (open_carry,) = store.open_carries()
    assert open_carry.carry_id == "a" * 32
    assert (open_carry.state, open_carry.attempts) == ("FAILED", 1)
    assert open_carry.successor_path == "M:\\Music\\Commodores - Still.mp3"
    assert open_carry.membership == MEMBERSHIP
    assert open_carry.operation_kind == "review.apply"
    (carried,) = store.list_recent(states=("CARRIED",))
    assert carried.successor_path == "M:\\kept.mp3"
    assert carried.outcome["new_playlist_item_id"] == 4600
    assert carried.document()["playlist_title"] == "Mellow"
    with pytest.raises(ValueError, match="between 1 and 5000"):
        store.list_recent(limit=0)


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
    assert "plex_playlist_carry_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        triggers = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' "
                    "AND name LIKE 'plex_playlist%'"
                )
            )
        }
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert revision == REVISION
    assert triggers == {
        "plex_playlist_carry_events_insert_guard",
        "plex_playlist_carry_events_update_guard",
        "plex_playlist_carry_events_delete_guard",
    }
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "plex_playlist_carry_events" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    PlexPlaylistCarryStore(create_session_factory(engine)).append(_captured("f" * 32))
    engine.dispose()
    with pytest.raises(RuntimeError, match="carry history is present"):
        command.downgrade(config, PREVIOUS)
