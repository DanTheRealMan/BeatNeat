"""Migration 0075_portable_guards_indexes (0.7.94 part A): the operation-run update guard in SQL
every supported SQLite accepts (literal RAISE messages), databases the 0.7.78 expression form
created converge on it, the guard decides exactly as before, and the revision round-trips."""

from __future__ import annotations

import re
import uuid
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from beatneat.db import sqlite_library
from beatneat.db.operation_run_repository import OperationRunRepository

PREVIOUS = "0074_plex_repair_journals"
REVISION = "0075_portable_guards_indexes"
_AT = "2026-11-01T12:00:00.000000+00:00"
_STATUSES = ("queued", "running", "paused", "completed", "failed", "cancelled", "interrupted")
_TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
# The 0.7.78 form of the transition branch (needs SQLite 3.47+: an expression as RAISE's message).
_LEGACY_FOLLOWS = {
    "queued": "'queued','paused'",
    "running": "'queued','running'",
    "paused": "'queued','running','paused'",
    "completed": "'running'",
    "failed": "'queued','running'",
    "cancelled": "'queued','running','paused'",
    "interrupted": "'queued','running'",
}
_LITERAL_RAISE = re.compile(r"RAISE\s*\(\s*ABORT\s*,\s*'(?:[^']|'')*'\s*\)", re.IGNORECASE)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _guard_sql(database_path: Path) -> str:
    with sqlite_library.connect(database_path) as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' "
            "AND name = 'operation_runs_update_guard'"
        ).fetchone()
    assert row is not None
    return str(row[0])


def _legacy_guard() -> str:
    transitions = " ".join(
        f"WHEN NEW.status = '{status}' AND OLD.status NOT IN ({follows}) THEN "
        f"RAISE(ABORT, 'an operation run cannot become {status} from ' || OLD.status)"
        for status, follows in _LEGACY_FOLLOWS.items()
    )
    return f"""
        CREATE TRIGGER operation_runs_update_guard BEFORE UPDATE ON operation_runs
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN OLD.status IN ('completed','failed','cancelled','interrupted')
                THEN RAISE(ABORT, 'a finished operation run never changes') END;
            SELECT CASE WHEN NEW.run_id != OLD.run_id OR NEW.operation != OLD.operation
                OR NEW.submitted_at != OLD.submitted_at
                THEN RAISE(ABORT, 'an operation run keeps its identity') END;
            SELECT CASE {transitions} END;
        END
        """


def _insert(connection: object, status: str = "queued") -> str:
    run_id = uuid.uuid4().hex
    OperationRunRepository(connection).insert(  # type: ignore[arg-type]
        run_id=run_id,
        operation="library.deep_research",
        lane="research",
        status=status,
        transport="http",
        arguments={},
        items=(),
        owner="host:1:abcd",
        owner_process_id=1,
        now=_AT,
    )
    return run_id


def _assert_portable(sql: str) -> None:
    raises = re.findall(r"RAISE\s*\(", sql, flags=re.IGNORECASE)
    literals = _LITERAL_RAISE.findall(sql)
    assert raises and len(raises) == len(literals), sql
    assert "||" not in sql


def _set_status(connection: object, run_id: str, old: str, new: str) -> None:
    """Move a run from ``old`` to ``new`` with raw SQL (the trigger decides, not the repository)."""

    finished = "'" + _AT + "'" if new in _TERMINAL else "NULL"
    error = '\'{"message": "m"}\'' if new == "failed" else "NULL"
    started = "NULL" if new == "queued" else f"'{_AT}'"
    connection.execute(  # type: ignore[attr-defined]
        text(
            f"UPDATE operation_runs SET status = :new, finished_at = {finished}, "  # nosec B608
            f"error_document = {error}, started_at = {started}, "
            "segment = CASE WHEN :new = 'queued' THEN segment + 1 ELSE segment END "
            "WHERE run_id = :run_id AND status = :old"
        ),
        {"new": new, "old": old, "run_id": run_id},
    )


@pytest.mark.migration_round_trip
def test_the_guard_is_portable_round_trips_and_decides_as_before(tmp_path: Path) -> None:
    database_path = tmp_path / "round-trip.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    _assert_portable(_guard_sql(database_path))  # 0067 itself now creates the portable form
    command.upgrade(config, REVISION)
    _assert_portable(_guard_sql(database_path))
    command.downgrade(config, PREVIOUS)
    _assert_portable(_guard_sql(database_path))  # the downgrade keeps the portable guard
    command.upgrade(config, REVISION)
    sql = _guard_sql(database_path)
    _assert_portable(sql)

    engine = create_engine(f"sqlite:///{database_path}", future=True)
    try:
        in_progress = [status for status in _STATUSES if status not in _TERMINAL]
        refused = 0
        for old in in_progress:
            for new in _STATUSES:
                with engine.begin() as connection:
                    run_id = _insert(connection, "running" if old == "running" else "queued")
                    if old == "paused":
                        _set_status(connection, run_id, "queued", "paused")
                if old in _LEGACY_FOLLOWS[new]:
                    with engine.begin() as connection:
                        _set_status(connection, run_id, old, new)
                    continue
                refused += 1
                with pytest.raises(IntegrityError) as raised, engine.begin() as connection:
                    _set_status(connection, run_id, old, new)
                assert f"an operation run cannot become {new} from {old}" in str(raised.value)
        assert refused == 6
        with engine.begin() as connection:
            run_id = _insert(connection, "running")
            _set_status(connection, run_id, "running", "completed")
        with (
            pytest.raises(IntegrityError, match="a finished operation run never changes"),
            engine.begin() as connection,
        ):
            _set_status(connection, run_id, "completed", "failed")
    finally:
        engine.dispose()


@pytest.mark.skipif(
    sqlite_library.sqlite_version_info() < (3, 47, 0),
    reason="the 0.7.78 expression form needs SQLite 3.47+ to be created at all",
)
def test_a_database_with_the_expression_form_converges_on_the_portable_guard(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "legacy.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    with sqlite_library.connect(database_path) as connection:
        connection.execute("DROP TRIGGER operation_runs_update_guard")
        connection.execute(_legacy_guard())
    assert "|| OLD.status" in _guard_sql(database_path)

    command.upgrade(config, REVISION)

    sql = _guard_sql(database_path)
    _assert_portable(sql)
    engine = create_engine(f"sqlite:///{database_path}", future=True)
    try:
        with engine.begin() as connection:
            run_id = _insert(connection, "queued")
        with (
            pytest.raises(IntegrityError, match="cannot become completed from queued"),
            engine.begin() as connection,
        ):
            _set_status(connection, run_id, "queued", "completed")
    finally:
        engine.dispose()


# ---- F3: the scan indexes and the refusal memory table ---

_DOCUMENT_ENTRIES = {
    "library.full_auto\nc:/music/a.mp3": {
        "operation": "library.full_auto",
        "item": "c:/music/a.mp3",
        "code": "write_refused",
        "identity": "1000:2000",
        "message": "The tag writer refused this file.",
        "first_seen": "2026-10-30T10:00:00+00:00",
        "last_seen": "2026-10-31T10:00:00.250000+00:00",
        "count": 3,
    },
    "library.duplicates.remove\n5f0e": {
        "operation": "library.duplicates.remove",
        "item": "5f0e",
        "code": "target_collision",
        "identity": "x" * 24,
        "message": None,
        "first_seen": "2026-10-31T11:00:00+00:00",
        "last_seen": "2026-10-31T11:00:00+00:00",
        "count": 1,
        "detail": {"members": ["a", "b"], "reason": "occupied"},
    },
    "bad entry": "not an object",
}


@pytest.mark.migration_round_trip
def test_the_refusal_memory_moves_into_its_table_and_back(tmp_path: Path) -> None:
    import json

    database_path = tmp_path / "memory.sqlite3"
    config = _config(database_path)
    command.upgrade(config, PREVIOUS)
    with sqlite_library.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
            (
                "batch-refusal-memory-v1",
                json.dumps({"version": 1, "entries": _DOCUMENT_ENTRIES}),
                "2026-10-31 11:00:00.000000",
            ),
        )

    command.upgrade(config, REVISION)

    with sqlite_library.connect(database_path) as connection:
        connection.row_factory = sqlite_library.dbapi().Row
        rows = {
            (row["operation"], row["item"]): dict(row)
            for row in connection.execute("SELECT * FROM batch_refusal_memory")
        }
        document = connection.execute(
            "SELECT value FROM app_settings WHERE key = 'batch-refusal-memory-v1'"
        ).fetchone()
        indexes = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
    assert document is None  # the 5.3 MB document is gone
    assert set(rows) == {
        ("library.full_auto", "c:/music/a.mp3"),
        ("library.duplicates.remove", "5f0e"),
    }
    first = rows[("library.full_auto", "c:/music/a.mp3")]
    assert (first["code"], first["identity"], first["count"]) == ("write_refused", "1000:2000", 3)
    assert first["first_seen"] == "2026-10-30T10:00:00+00:00"
    assert first["last_seen"] == "2026-10-31T10:00:00.250000+00:00"
    assert first["message"] == "The tag writer refused this file."
    second = rows[("library.duplicates.remove", "5f0e")]
    assert json.loads(second["detail_document"]) == {"members": ["a", "b"], "reason": "occupied"}
    assert second["message"] is None
    assert {
        "ix_candidates_applied_release_group",
        "ix_inventory_artist_lower",
        "ix_review_decisions_record_sequence",
        "ix_artwork_snapshots_source_path",
        "ix_provider_aliases_alias",
        "ix_batch_refusal_memory_last_seen",
    } <= indexes

    command.downgrade(config, PREVIOUS)

    with sqlite_library.connect(database_path) as connection:
        restored = json.loads(
            connection.execute(
                "SELECT value FROM app_settings WHERE key = 'batch-refusal-memory-v1'"
            ).fetchone()[0]
        )
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    assert "batch_refusal_memory" not in tables
    expected = {key: value for key, value in _DOCUMENT_ENTRIES.items() if key != "bad entry"}
    assert restored == {"version": 1, "entries": expected}
    command.upgrade(config, REVISION)
    with sqlite_library.connect(database_path) as connection:
        assert connection.execute("SELECT count(*) FROM batch_refusal_memory").fetchone()[0] == 2
