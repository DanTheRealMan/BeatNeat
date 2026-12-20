"""0.7.46: the artist-name authority and its journal (migration 0063).

The seed override (Bachman<U+2013>Turner Overdrive, a reviewed decision), overrides that always
win over recorded spellings, the journal's transitions agreeing between Python and the SQL
trigger, append-only enforcement, and the migration round trip that refuses to discard
decisions.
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

from beatneat.db.artist_name_repository import (
    EVENT_TYPES,
    FIRST_EVENTS,
    OPERATION_KINDS,
    TRANSITIONS,
    ArtistNameAuthorityStore,
    ArtistNameEventStore,
)
from beatneat.db.engine import create_database, create_session_factory
from beatneat.domain.artist_names import artist_spelling_key

PREVIOUS = "0062_plex_playlist_carry_events"
REVISION = "0063_artist_name_authority"
BTO = "Bachman\u2013Turner Overdrive"


@pytest.fixture
def factory(tmp_path: Path):  # type: ignore[no-untyped-def]
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def test_the_seed_is_the_en_dash_override(factory) -> None:  # type: ignore[no-untyped-def]
    store = ArtistNameAuthorityStore(factory)

    entry = store.canonical_for_key(artist_spelling_key("Bachman Turner Overdrive"))

    assert entry is not None
    assert (entry.canonical_name, entry.source, entry.is_override) == (BTO, "user_override", True)
    assert entry.spelling_key == "bachmanturneroverdrive" == artist_spelling_key(BTO)
    assert [item.spelling_key for item in store.entries(overrides_only=True)] == [
        "bachmanturneroverdrive"
    ]


def test_overrides_win_over_recorded_spellings_and_undo_forgets_only_its_own(  # type: ignore[no-untyped-def]
    factory,
) -> None:
    store = ArtistNameAuthorityStore(factory)
    operation = "a" * 32
    recorded = store.record(
        [
            ("blink182", "blink\u2010182", "plex", None, "plex://artist/x"),
            ("bachmanturneroverdrive", "Bachman-Turner Overdrive", "plex", None, None),
            ("eagles", "Eagles", "user_override", None, None),  # never recorded as override
        ],
        operation_id=operation,
    )
    assert recorded == 1
    assert store.canonical_for_key("bachmanturneroverdrive").canonical_name == BTO  # type: ignore[union-attr]
    assert store.canonical_for_key("eagles") is None
    blink = store.canonical_for_key("blink182")
    assert blink is not None and (blink.source, blink.operation_id) == ("plex", operation)

    previous, current = store.set_override("blink182", "Blink\u2010182", note="reviewer")
    assert previous is not None and previous.source == "plex"
    assert (current.canonical_name, current.source, current.note) == (
        "Blink\u2010182",
        "user_override",
        "reviewer",
    )
    assert current.plex_guid == "plex://artist/x"  # the evidence stays with the override
    assert store.forget(operation) == 0  # an override is never forgotten by an Undo
    assert store.remove_override("blink182") is not None
    assert store.canonical_for_key("blink182") is None
    assert store.remove_override("blink182") is None

    store.record([("acdc", "AC/DC", "majority", None, None)], operation_id="b" * 32)
    assert store.forget("b" * 32) == 1 and store.canonical_for_key("acdc") is None
    for bad_key, bad_name in (("two words", "X"), ("", "X"), ("acdc", " "), ("acdc", "x" * 501)):
        with pytest.raises(ValueError):
            store.set_override(bad_key, bad_name)
    with factory.begin() as session, pytest.raises(DBAPIError):
        session.execute(
            text(
                "INSERT INTO artist_name_authority (spelling_key, canonical_name, source, "
                "updated_at) VALUES ('x', 'X', 'guess', :at)"
            ),
            {"at": datetime(2026, 10, 3, tzinfo=UTC)},
        )


def _path_to(kind: str, event_type: str) -> list[str]:
    queue = deque([[first] for first in sorted(FIRST_EVENTS[kind])])
    while queue:
        sequence = queue.popleft()
        if sequence[-1] == event_type:
            return sequence
        queue.extend(
            [*sequence, after]
            for before, after in sorted(TRANSITIONS[kind])
            if before == sequence[-1]
        )
    return []


def _insert(factory, operation_id: str, index: int, kind: str, event_type: str) -> None:  # type: ignore[no-untyped-def]
    with factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO artist_name_events (operation_id, event_index, operation_kind, "
                "event_type, subject, payload_document, occurred_at) VALUES (:o, :i, :k, :t, "
                "'k:eagles', '{\"message\":\"m\"}', :at)"
            ),
            {
                "o": operation_id,
                "i": index,
                "k": kind,
                "t": event_type,
                "at": datetime(2026, 10, 3, tzinfo=UTC),
            },
        )


def test_python_and_sql_agree_on_every_journal_transition(factory) -> None:  # type: ignore[no-untyped-def]
    store = ArtistNameEventStore(factory)
    counter = itertools.count(1)
    checked = 0
    for kind in sorted(OPERATION_KINDS):
        reachable = {first for first in FIRST_EVENTS[kind]} | {
            after for _before, after in TRANSITIONS[kind]
        }
        for before, after in itertools.product(sorted(reachable), sorted(EVENT_TYPES)):
            prefix = _path_to(kind, before)
            assert prefix, (kind, before)
            python_id, sql_id = f"{next(counter):032x}", f"{next(counter):032x}"
            for event_type in prefix:
                store.append(
                    operation_id=python_id,
                    operation_kind=kind,  # type: ignore[arg-type]
                    event_type=event_type,  # type: ignore[arg-type]
                    subject="k:eagles",
                    message="m",
                )
            for index, event_type in enumerate(prefix, start=1):
                _insert(factory, sql_id, index, kind, event_type)
            legal = (before, after) in TRANSITIONS[kind]
            try:
                store.append(
                    operation_id=python_id,
                    operation_kind=kind,  # type: ignore[arg-type]
                    event_type=after,  # type: ignore[arg-type]
                    subject="k:eagles",
                    message="m",
                )
                python_ok = True
            except ValueError:
                python_ok = False
            try:
                _insert(factory, sql_id, len(prefix) + 1, kind, after)
                sql_ok = True
            except DBAPIError:
                sql_ok = False
            assert (python_ok, sql_ok) == (legal, legal), (kind, before, after)
            checked += 1
    assert checked > 30


def test_the_journal_is_append_only_and_folds_operations(factory) -> None:  # type: ignore[no-untyped-def]
    store = ArtistNameEventStore(factory)
    unify = "1" * 32
    store.append(
        operation_id=unify,
        operation_kind="unify",
        event_type="STARTED",
        subject="2 file(s): k:eagles",
        message="m",
        details={"files": [{"path": "M:/a.mp3"}]},
    )
    store.append(
        operation_id=unify,
        operation_kind="unify",
        event_type="WRITTEN",
        subject="2 file(s): k:eagles",
        message="written",
        details={"file_operation_ids": ["f" * 32]},
    )
    merge = "2" * 32
    store.append(
        operation_id=merge,
        operation_kind="plex_artist_merge",
        event_type="STARTED",
        subject="eagles",
        message="m",
    )
    recent = store.list_recent(limit=10)
    assert [item.operation_id for item in recent] == [merge, unify]
    assert recent[1].details["file_operation_ids"] == ["f" * 32]
    assert recent[1].details["files"] == [{"path": "M:/a.mp3"}]
    assert recent[0].interrupted and recent[1].interrupted
    assert [item.operation_id for item in store.list_recent(kinds=["unify"])] == [unify]
    for statement in (
        "UPDATE artist_name_events SET event_type = 'FAILED'",
        "DELETE FROM artist_name_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"), factory.begin() as session:
            session.execute(text(statement))
    with pytest.raises(ValueError, match="kind cannot change"):
        store.append(
            operation_id=unify,
            operation_kind="unify_undo",
            event_type="COMPLETED",
            subject="2 file(s): k:eagles",
            message="m",
        )
    with pytest.raises(ValueError, match="subject cannot change"):
        store.append(
            operation_id=unify,
            operation_kind="unify",
            event_type="COMPLETED",
            subject="other",
            message="m",
        )
    with pytest.raises(ValueError, match="256 KB"):
        store.append(
            operation_id="3" * 32,
            operation_kind="override",
            event_type="SET",
            subject="eagles",
            message="m",
            details={"blob": "x" * 300_000},
        )
    with pytest.raises(ValueError, match="32 lowercase hex"):
        store.events("nope")


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


@pytest.mark.migration_round_trip
def test_migration_round_trip_refuses_to_discard_decisions(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "artist_name_authority" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        tables = set(inspect(engine).get_table_names())
        triggers = {
            row[0]
            for row in connection.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'artist%'"
                )
            )
        }
        seed = connection.execute(
            text("SELECT canonical_name, source FROM artist_name_authority")
        ).all()
    engine.dispose()
    assert {"artist_name_authority", "artist_name_events"} <= tables
    assert triggers == {
        "artist_name_events_insert_guard",
        "artist_name_events_update_guard",
        "artist_name_events_delete_guard",
    }
    assert [tuple(row) for row in seed] == [(BTO, "user_override")]

    command.downgrade(config, PREVIOUS)  # only the seed: nothing to lose
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "artist_name_authority" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    ArtistNameAuthorityStore(create_session_factory(engine)).set_override("eagles", "Eagles")
    engine.dispose()
    with pytest.raises(RuntimeError, match="decisions or their journal are present"):
        command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    engine.dispose()
    assert revision == REVISION
