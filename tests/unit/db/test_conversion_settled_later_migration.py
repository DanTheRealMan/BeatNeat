"""Migration 0201 (0.9.9), on the real chain: a later start may settle a conversion that an earlier
one could not. The guard and the repository allow the same steps, the downgrade puts the former
guard back and keeps every event, and an upgrade after it works again."""

from __future__ import annotations

import dataclasses
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _check_spec, _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.format_conversion_repository import FORMAT_CONVERSION_SPEC

pytestmark = pytest.mark.migration_round_trip
_NAME = "conversion_settled_later"
_LATER = {
    ("RECOVERY_REQUIRED", "STAGED"),
    ("RECOVERY_REQUIRED", "FAILED"),
    ("RECOVERY_REQUIRED", "RECOVERY_REQUIRED"),
    ("UNDO_FAILED", "UNDO_FAILED"),
}


def _revisions() -> tuple[str, str]:
    (found,) = [
        script for script in migration_scripts().walk_revisions() if script.revision.endswith(_NAME)
    ]
    assert isinstance(found.down_revision, str)
    return found.down_revision, found.revision


def _count(path: Path) -> int:
    with closing(sqlite_library.connect(path)) as connection:
        return int(
            connection.execute("SELECT count(*) FROM format_conversion_events").fetchone()[0]
        )


def test_the_guard_allows_what_the_repository_does_and_goes_back(tmp_path: Path) -> None:
    path = tmp_path / "conversion.sqlite3"
    config, (previous, revision) = _config(path), _revisions()
    before = dataclasses.replace(
        FORMAT_CONVERSION_SPEC, transitions=FORMAT_CONVERSION_SPEC.transitions - _LATER
    )
    assert before.transitions | _LATER == FORMAT_CONVERSION_SPEC.transitions
    for target, spec in ((revision, FORMAT_CONVERSION_SPEC), (previous, before)):
        (command.upgrade if target == revision else command.downgrade)(config, target)
        with closing(sqlite_library.connect(path)) as connection, connection:
            _check_spec(connection, spec)
            connection.rollback()
    command.upgrade(config, revision)
    assert _count(path) == 0


def test_the_downgrade_keeps_what_a_later_start_noted(tmp_path: Path) -> None:
    path = tmp_path / "conversion.sqlite3"
    config, (previous, revision) = _config(path), _revisions()
    command.upgrade(config, revision)
    statement = (
        "INSERT INTO format_conversion_events (conversion_id, event_index, event_type, run_id, "
        "source_path, payload_document, occurred_at) "
        'VALUES (?, ?, ?, ?, ?, \'{"message":"Synthetic."}\', CURRENT_TIMESTAMP)'
    )
    steps = ("STARTED", "STAGED", "RECOVERY_REQUIRED", "STAGED", "COMMITTED")
    with closing(sqlite_library.connect(path)) as connection, connection:
        for index, step in enumerate(steps, start=1):
            connection.execute(statement, ("a" * 32, index, step, "b" * 32, "C:/Tape.wav"))
        for index, step in enumerate(steps[:3], start=1):
            connection.execute(statement, ("c" * 32, index, step, "b" * 32, "C:/Other.wav"))
    command.downgrade(config, previous)
    assert _count(path) == 8
    with closing(sqlite_library.connect(path)) as connection:
        with pytest.raises(_errors(), match="illegal format conversion transition"):
            connection.execute(statement, ("c" * 32, 4, "FAILED", "b" * 32, "C:/Other.wav"))
        with pytest.raises(_errors(), match="append-only"):
            connection.execute("DELETE FROM format_conversion_events")
    command.upgrade(config, revision)
    with closing(sqlite_library.connect(path)) as connection, connection:
        connection.execute(statement, ("c" * 32, 4, "FAILED", "b" * 32, "C:/Other.wav"))
    assert _count(path) == 9
