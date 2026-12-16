"""The durable reviewer decision tables and the inventory path history (migration 0066, 0.7.70).

The repository's transitions and the SQL insert trigger agree for every state and event, the
tables can never be updated or deleted, the shape checks refuse malformed rows, the history is
backfilled from committed file transactions (chains followed to the record that holds the file
now), and the migration round-trips, refusing a downgrade over recorded decisions.
"""

from __future__ import annotations

import itertools
import json
import os
import uuid
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError

from beatneat.db.engine import (
    create_database,
    create_session_factory,
    register_sqlite_validation_functions,
)
from beatneat.db.inventory_path_history import resolve_inventory_path
from beatneat.db.models import InventoryRecordModel
from beatneat.db.reviewer_decision_repository import (
    EVENT_TYPES,
    KINDS,
    STATUSES,
    TRANSITIONS,
    ReviewerDecisionRepository,
)

PREVIOUS = "0065_plex_artist_repair_events"
REVISION = "0066_reviewer_decisions"
_AT = "2026-10-15 00:00:00"


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _normalized(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _add_inventory(connection: object, path: str, *, status: str = "ok") -> int:
    normalized = _normalized(path)
    result = connection.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO inventory_records (path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, artwork_count) VALUES (:p, :n, :f, 10, 1, "
            ":s, :at, 0)"
        ),
        {"p": path, "n": normalized, "f": Path(path).name, "s": status, "at": _AT},
    )
    return int(result.lastrowid)


def _insert_decision(session: object, *, kind: str = "hold", **values: object) -> str:
    decision_id = str(uuid.uuid4())
    row = {
        "id": decision_id,
        "inventory_record_id": 1,
        "kind": kind,
        "release_id": None,
        "recording_id": None,
        "document": "{}",
        "note": "n",
        "path": "C:/Music/a.mp3",
        "source_size_bytes": 1,
        "source_modified_time_ns": 1,
        "decided_at": _AT,
        **values,
    }
    session.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO reviewer_decisions (id, inventory_record_id, kind, release_id, "
            "recording_id, document, note, path, source_size_bytes, source_modified_time_ns, "
            "decided_at) VALUES (:id, :inventory_record_id, :kind, :release_id, :recording_id, "
            ":document, :note, :path, :source_size_bytes, :source_modified_time_ns, :decided_at)"
        ),
        row,
    )
    return decision_id


def _insert_event(session: object, decision_id: str, event: str) -> None:
    session.execute(  # type: ignore[attr-defined]
        text(
            "INSERT INTO reviewer_decision_events (decision_id, event, reason, message, details, "
            "occurred_at) VALUES (:d, :e, 'test', 'm', '{}', :at)"
        ),
        {"d": decision_id, "e": event, "at": _AT},
    )


@pytest.fixture
def database(tmp_path: Path) -> object:
    engine = create_database(tmp_path / "inventory.sqlite3")
    session_factory = create_session_factory(engine)
    with session_factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, artwork_count) VALUES (1, "
                "'C:/Music/a.mp3', :n, 'a.mp3', 1, 1, 'ok', :at, 0)"
            ),
            {"at": _AT, "n": _normalized("C:/Music/a.mp3")},
        )
    return session_factory


def _path_to(state: str) -> list[str]:
    return {"active": [], "stale": ["stale"], "superseded": ["superseded"], "revoked": ["revoked"]}[
        state
    ]


def test_python_and_sql_agree_on_every_transition(database: object) -> None:
    session_factory = database
    assert {event for _state, event in TRANSITIONS} == EVENT_TYPES
    assert {state for state, _event in TRANSITIONS} == {"active", "stale"}
    for state, event in itertools.product(STATUSES, sorted(EVENT_TYPES)):
        legal = (state, event) in TRANSITIONS
        with session_factory.begin() as session:  # type: ignore[attr-defined]
            python_id = _insert_decision(session, kind="candidate", release_id=str(uuid.uuid4()))
            sql_id = _insert_decision(session, kind="candidate", release_id=str(uuid.uuid4()))
            for prefix in _path_to(state):
                _insert_event(session, python_id, prefix)
                _insert_event(session, sql_id, prefix)
        try:
            with session_factory.begin() as session:  # type: ignore[attr-defined]
                ReviewerDecisionRepository(session).append_event(
                    python_id, event, reason="test", message="m"
                )
            python_ok = True
        except ValueError:
            python_ok = False
        try:
            with session_factory.begin() as session:  # type: ignore[attr-defined]
                _insert_event(session, sql_id, event)
            sql_ok = True
        except DBAPIError:
            sql_ok = False
        assert (python_ok, sql_ok) == (legal, legal), (state, event)


@pytest.mark.parametrize("kind", ["keep", "hold", "reject", "cover"])
def test_only_candidate_and_values_decisions_are_approved(database: object, kind: str) -> None:
    session_factory = database
    release = str(uuid.uuid4()) if kind == "reject" else None
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        decision_id = _insert_decision(session, kind=kind, release_id=release)
    with (
        pytest.raises(DBAPIError, match="never approved or closed"),
        session_factory.begin() as session,  # type: ignore[attr-defined]
    ):
        _insert_event(session, decision_id, "approved")
    closed_ok = kind == "keep"
    try:
        with session_factory.begin() as session:  # type: ignore[attr-defined]
            _insert_event(session, decision_id, "closed")
        assert closed_ok
    except DBAPIError:
        assert not closed_ok


def test_the_tables_are_append_only_and_shape_checked(database: object) -> None:
    session_factory = database
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        decision_id = _insert_decision(session)
        session.execute(
            text(
                "INSERT INTO inventory_path_history (inventory_record_id, normalized_path, path, "
                "reason, recorded_at) VALUES (1, 'x', 'x', 'apply', :at)"
            ),
            {"at": _AT},
        )
        _insert_event(session, decision_id, "stale")
    for statement in (
        "UPDATE reviewer_decisions SET note = 'x'",
        "DELETE FROM reviewer_decisions",
        "UPDATE reviewer_decision_events SET reason = 'x'",
        "DELETE FROM reviewer_decision_events",
        "UPDATE inventory_path_history SET path = 'y'",
        "DELETE FROM inventory_path_history",
    ):
        with (
            pytest.raises(DBAPIError, match="append-only"),
            session_factory.begin() as session,  # type: ignore[attr-defined]
        ):
            session.execute(text(statement))
    bad_rows = [
        {"kind": "approve"},
        {"kind": "candidate"},  # a candidate names its release
        {"kind": "reject", "release_id": "not-a-uuid"},
        {"kind": "hold", "release_id": str(uuid.uuid4())},
        {"kind": "hold", "recording_id": str(uuid.uuid4())},
        {"kind": "candidate", "release_id": str(uuid.uuid4()).upper()},
        {"note": " "},
        {"note": "x" * 501},
        {"document": "[]"},
        {"document": "not json"},
        {"inventory_record_id": 0},
    ]
    for values in bad_rows:
        with (
            pytest.raises(DBAPIError),
            session_factory.begin() as session,  # type: ignore[attr-defined]
        ):
            _insert_decision(session, **values)
    with (
        pytest.raises(DBAPIError),
        session_factory.begin() as session,  # type: ignore[attr-defined]
    ):
        session.execute(
            text(
                "INSERT INTO inventory_path_history (inventory_record_id, normalized_path, path, "
                "reason, recorded_at) VALUES (1, 'x', 'x', 'moved', :at)"
            ),
            {"at": _AT},
        )
    # An event of an unknown decision is refused (foreign key).
    with (
        pytest.raises(DBAPIError),
        session_factory.begin() as session,  # type: ignore[attr-defined]
    ):
        _insert_event(session, str(uuid.uuid4()), "revoked")
    assert set(KINDS) == {"keep", "hold", "values", "candidate", "reject", "cover"}


def test_the_repository_refuses_malformed_decisions(database: object) -> None:
    session_factory = database
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        inventory = session.get(InventoryRecordModel, 1)
        repository = ReviewerDecisionRepository(session)
        for kind, options, message in (
            ("keep", {"note": " "}, "note"),
            ("approve", {"note": "n"}, "kind must be one of"),
            ("candidate", {"note": "n"}, "names its MusicBrainz release_id"),
            ("reject", {"note": "n", "release_id": "123"}, "a UUID"),
            ("hold", {"note": "n", "release_id": str(uuid.uuid4())}, "takes no release_id"),
            ("keep", {"note": "n", "recording_id": str(uuid.uuid4())}, "takes no recording_id"),
            ("cover", {"note": "n", "document": {"blob": "x" * 70_000}}, "64 KB"),
        ):
            with pytest.raises(ValueError, match=message):
                repository.record(inventory, kind=kind, **options)  # type: ignore[arg-type]
        decision = repository.record(
            inventory, kind="reject", note="n", release_id=str(uuid.uuid4()).upper()
        )
        assert decision.release_id == decision.release_id.lower()


@pytest.mark.migration_round_trip
def test_migration_round_trip_and_downgrade_refusal(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    assert "reviewer_decisions" not in inspect(engine).get_table_names()
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        tables = set(inspect(engine).get_table_names())
        triggers = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'trigger'")
            )
        }
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    assert revision == REVISION
    assert {"reviewer_decisions", "reviewer_decision_events", "inventory_path_history"} <= tables
    assert {
        "reviewer_decisions_update_guard",
        "reviewer_decisions_delete_guard",
        "reviewer_decision_events_update_guard",
        "reviewer_decision_events_delete_guard",
        "reviewer_decision_events_insert_guard",
        "inventory_path_history_update_guard",
        "inventory_path_history_delete_guard",
    } <= triggers
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    tables = set(inspect(engine).get_table_names())
    assert not tables & {"reviewer_decisions", "reviewer_decision_events", "inventory_path_history"}
    engine.dispose()

    command.upgrade(config, REVISION)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        _insert_decision(connection)
    engine.dispose()
    with pytest.raises(RuntimeError, match="Reviewer decisions are present"):
        command.downgrade(config, PREVIOUS)


def test_the_path_history_is_backfilled_from_committed_file_transactions(tmp_path: Path) -> None:
    database_path = tmp_path / "backfill.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    music = tmp_path / "Music"
    first, renamed, final = (str(music / name) for name in ("a.mp3", "b.mp3", "c.mp3"))
    gone_source, gone_target = str(music / "d.mp3"), str(music / "e.mp3")
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        holder = _add_inventory(connection, final)
        other = _add_inventory(connection, str(music / "other.mp3"))
        # The production journal's guards check event order and full payloads; on this throwaway
        # database the journal is replaced by the columns the backfill reads, plus the two a
        # later migration's trigger names (0077), so the head's table rebuilds (0086) can
        # re-check every trigger of the schema.
        connection.execute(text("DROP TABLE file_transaction_events"))
        connection.execute(
            text(
                "CREATE TABLE file_transaction_events (sequence INTEGER PRIMARY KEY, "
                "operation_id TEXT NOT NULL, event_type TEXT NOT NULL, "
                "payload_document TEXT NOT NULL, transaction_kind TEXT, event_index INTEGER)"
            )
        )
        for index, (event_type, source, target) in enumerate(
            (
                ("COMMITTED", first, renamed),
                ("PREPARED", renamed, str(music / "never.mp3")),
                ("COMMITTED", renamed, final),
                ("COMMITTED", gone_source, gone_target),
                ("COMMITTED", other, other),
            ),
            start=1,
        ):
            connection.execute(
                text(
                    "INSERT INTO file_transaction_events (operation_id, event_type, "
                    "payload_document) VALUES (:o, :t, :p)"
                ),
                {
                    "o": f"{index:032x}",
                    "t": event_type,
                    "p": json.dumps({"source": source, "target": target}),
                },
            )
    engine.dispose()

    command.upgrade(config, REVISION)

    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT inventory_record_id, path, reason, operation_id FROM "
                "inventory_path_history ORDER BY path"
            )
        ).all()
    engine.dispose()
    assert [(row[0], row[1], row[2]) for row in rows] == [
        (holder, first, "backfill"),
        (holder, renamed, "backfill"),
    ]
    # 0.8.x (part Z): migration 0091 prepares the real journal's text only, and refuses any
    # other; the throwaway journal gives way to the real one (empty) before the head.
    _restore_real_journal(tmp_path, database_path)
    session_factory = create_session_factory(create_database(database_path))
    with session_factory() as session:
        resolved = resolve_inventory_path(session, Path(first))
        assert resolved is not None and resolved.followed
        assert resolved.path == Path(final) and resolved.inventory_record_id == holder
        assert resolve_inventory_path(session, Path(gone_source)) is None


def _restore_real_journal(tmp_path: Path, database_path: Path) -> None:
    """Replace the throwaway journal with the packaged one of ``REVISION`` (empty)."""

    reference = tmp_path / "reference.sqlite3"
    command.upgrade(_config(reference), REVISION)
    source = create_engine(f"sqlite:///{reference}", future=True)
    with source.connect() as connection:
        statements = [
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT sql FROM sqlite_master WHERE tbl_name = 'file_transaction_events' "
                    "AND sql IS NOT NULL ORDER BY type = 'table' DESC, rowid"
                )
            )
        ]
    source.dispose()
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    with engine.begin() as connection:
        # The packaged CHECK names a guard function the application registers.
        register_sqlite_validation_functions(connection.connection.driver_connection)
        connection.execute(text("DROP TABLE file_transaction_events"))
        for statement in statements:
            connection.exec_driver_sql(statement)
    engine.dispose()


def test_a_path_another_file_holds_now_resolves_to_that_file(database: object) -> None:
    session_factory = database
    with session_factory.begin() as session:  # type: ignore[attr-defined]
        session.execute(
            text(
                "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, discovered_at, artwork_count) VALUES (2, "
                "'C:/Music/b.mp3', 'c:\\music\\b.mp3', 'b.mp3', 1, 1, 'ok', :at, 0)"
            ),
            {"at": _AT},
        )
        for record_id, path in ((2, "C:/Music/a.mp3"), (1, "C:/Music/z.mp3")):
            session.execute(
                text(
                    "INSERT INTO inventory_path_history (inventory_record_id, normalized_path, "
                    "path, reason, recorded_at) VALUES (:r, :n, :p, 'apply', :at)"
                ),
                {"r": record_id, "n": _normalized(path), "p": path, "at": _AT},
            )
    with session_factory() as session:  # type: ignore[attr-defined]
        # Record 2 once left a.mp3, but record 1 holds a.mp3 now: the current holder wins.
        exact = resolve_inventory_path(session, Path("C:/Music/a.mp3"))
        assert exact is not None and exact.inventory_record_id == 1 and not exact.followed
        followed = resolve_inventory_path(session, Path("C:/Music/z.mp3"))
        assert followed is not None and followed.inventory_record_id == 1 and followed.followed
