"""Migration 0081_poster_riff_repairs (0.8.1), on the real chain: the Plex poster repair and
RIFF-wrapped MP3 repair journals, their transition guards (equal to the specs), and a downgrade
that refuses to discard history."""

from __future__ import annotations

import sqlite3
from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from tests.unit.db.test_v0797b_mp2_agent_match_migration import as_before_0165

from beatneat.db import sqlite_library
from beatneat.db.media_repair_journal import RIFF_MP3_REPAIR_SPEC
from beatneat.db.plex_repair_journal import PLEX_POSTER_REPAIR_SPEC, JournalSpec

PREVIOUS = "0080_unsupported_media_files"
REVISION = "0081_poster_riff_repairs"
_AT = "2026-11-05T12:00:00+00:00"
_RUN = "a" * 32


def _errors() -> tuple[type[BaseException], ...]:
    """The bundled SQLite (pysqlite3) and the standard library raise their own errors; the
    active library is known once a connection was made."""

    return sqlite_library.error_types(sqlite3.DatabaseError)


def _config(database_path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    return config


def _insert(
    connection: sqlite3.Connection, spec: JournalSpec, entry: str, index: int, event: str
) -> None:
    connection.execute(
        f"INSERT INTO {spec.table} ({spec.entry_column}, event_index, event_type, run_id, "  # nosec B608
        f"{spec.scope_column}, payload_document, occurred_at) VALUES (?, ?, ?, ?, 'scope', ?, ?)",
        (entry, index, event, _RUN, '{"message": "event"}', _AT),
    )


def _check_spec(connection: sqlite3.Connection, spec: JournalSpec) -> None:
    """Every legal transition is accepted and every other pair refused by the trigger."""

    counter = 0
    for first in sorted(spec.event_types):
        for second in sorted(spec.event_types):
            counter += 1
            entry = f"{counter:032x}"
            path = _path_to(spec, first)
            if path is None:
                continue
            for index, event in enumerate(path, start=1):
                _insert(connection, spec, entry, index, event)
            legal = (first, second) in spec.transitions
            try:
                _insert(connection, spec, entry, len(path) + 1, second)
                accepted = True
            except _errors():
                accepted = False
            assert accepted is legal, (spec.table, first, second)


def _path_to(spec: JournalSpec, state: str) -> list[str] | None:
    """A legal event sequence from STARTED ending in ``state`` (breadth first)."""

    paths = [["STARTED"]]
    seen = {"STARTED"}
    while paths:
        path = paths.pop(0)
        if path[-1] == state:
            return path
        for first, second in sorted(spec.transitions):
            if first == path[-1] and second not in seen:
                seen.add(second)
                paths.append([*path, second])
    return None


@pytest.mark.migration_round_trip
def test_0081_journals_guards_and_downgrade(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    config = _config(database)
    command.upgrade(config, PREVIOUS)
    command.upgrade(config, REVISION)
    connection = sqlite_library.connect(database)
    try:
        for spec in (PLEX_POSTER_REPAIR_SPEC, as_before_0165(RIFF_MP3_REPAIR_SPEC)):
            _check_spec(connection, spec)
            with pytest.raises(_errors(), match="append-only"):
                connection.execute(f"UPDATE {spec.table} SET event_index = 9")  # nosec B608
            with pytest.raises(_errors(), match="append-only"):
                connection.execute(f"DELETE FROM {spec.table}")  # nosec B608
            with pytest.raises(_errors(), match="invalid initial state"):
                _insert(connection, spec, "f" * 32, 1, "FAILED")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(RuntimeError, match="discard that history"):
        command.downgrade(config, PREVIOUS)

    empty = tmp_path / "empty.sqlite3"
    empty_config = _config(empty)
    command.upgrade(empty_config, REVISION)
    command.downgrade(empty_config, PREVIOUS)
    connection = sqlite_library.connect(empty)
    try:
        tables = {
            str(row[0])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    finally:
        connection.close()
    assert "plex_poster_repair_events" not in tables
    assert "riff_mp3_repair_events" not in tables
    command.upgrade(empty_config, REVISION)
