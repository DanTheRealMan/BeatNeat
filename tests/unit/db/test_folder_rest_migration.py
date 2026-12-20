"""Migration 0189: what moved along with a whole album (0.9.2)."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

_REVISION = "0189_folder_rest_events"
_BEFORE = "0188_audio_trim_findings"
_OPERATION, _PARENT = "a" * 32, "b" * 32


def _insert(connection: object, index: int, phase: str, **changed: object) -> None:
    values = {
        "operation_id": _OPERATION,
        "event_index": index,
        "parent_operation_id": _PARENT,
        "phase": phase,
        "plan_document": '{"folders": []}' if index == 1 else "{}",
        "details_document": "{}",
        "occurred_at": 1,
        **changed,
    }
    connection.execute(  # type: ignore[attr-defined]
        f"INSERT INTO folder_rest_events ({', '.join(values)}) "
        f"VALUES ({', '.join('?' for _ in values)})",
        tuple(values.values()),
    )


def test_the_events_of_an_album_follow_one_another_and_stay(tmp_path: Path) -> None:
    database = tmp_path / "library.sqlite3"
    config = _config(database)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(database)) as connection:
        left = "SELECT count(*) FROM sqlite_master WHERE name LIKE '%folder_rest%'"
        assert connection.execute(left).fetchone()[0] == 0
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(database)) as connection, connection:
        for changed in (
            {"phase": "DONE"},
            {"phase": "MOVED"},
            {"event_index": 0},
            {"event_index": 2},
            {"operation_id": "A" * 32},
            {"operation_id": _PARENT},
            {"parent_operation_id": "b"},
            {"plan_document": "[]"},
            {"plan_document": "{"},
            {"details_document": ""},
            {"details_document": '{"names": "' + "x" * 1_048_576 + '"}'},
            {"occurred_at": 0},
        ):
            with pytest.raises(_errors()):
                _insert(connection, 1, **{"phase": "PLANNED", **changed})
        _insert(connection, 1, "PLANNED")
        # One operation for each write.
        with pytest.raises(_errors()):
            _insert(connection, 1, "PLANNED", operation_id="c" * 32)
        with pytest.raises(_errors()):  # no file moves before the journal has the step
            _insert(connection, 2, "PLAYLISTS")
        steps = ("MOVING", "PLAYLISTS", "PLAYLISTS", "MOVING", "MOVING", "MOVED")
        steps += ("UNDO_PLANNED", "PLANNED", "MOVING", "MOVED")
        refused = {
            "PLAYLISTS": ("UNDO_PLANNED", "UNDONE", "PLANNED", "ABANDONED", "KEPT"),
            "MOVED": ("MOVED", "UNDONE", "PLAYLISTS", "PLANNED", "ABANDONED", "KEPT"),
            "UNDO_PLANNED": ("MOVED", "MOVING", "PLAYLISTS", "ABANDONED", "UNDO_PLANNED", "KEPT"),
            "PLANNED": ("UNDONE", "UNDO_PLANNED", "PLANNED", "KEPT", "MOVED", "PLAYLISTS"),
            "MOVING": ("UNDO_PLANNED", "UNDONE", "PLANNED", "ABANDONED", "KEPT"),
        }
        for index, phase in enumerate((*steps, "UNDO_PLANNED", "UNDONE"), start=2):
            with pytest.raises(_errors()):  # the plan is in the first event only
                _insert(connection, index, phase, plan_document='{"folders": []}')
            _insert(connection, index, phase)
            for wrong in refused.get(phase, ()):
                with pytest.raises(_errors()):
                    _insert(connection, index + 1, wrong)
        for change in (
            "UPDATE folder_rest_events SET phase='KEPT'",
            "DELETE FROM folder_rest_events",
        ):
            with pytest.raises(_errors()):
                connection.execute(change)
    with pytest.raises(RuntimeError, match="its Undo"):
        command.downgrade(config, _BEFORE)
