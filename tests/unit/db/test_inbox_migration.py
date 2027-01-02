"""Migration 0210: folders that exist prepare only, and permission history can't be rewritten."""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.diagnostics import newer_library
from beatneat.db import sqlite_library
from beatneat.installer.native_backup import packaged_revision

pytestmark = pytest.mark.migration_round_trip
OLD = "0209_moved_music_folders"
NEW = "0210_inbox"


def _save(path: Path, document: str) -> None:
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute(
            "INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
            ("user-settings-v1", document, "2026-12-31 00:00:00"),
        )


def _folders(path: Path) -> list[tuple[str, dict[str, object], str]]:
    with closing(sqlite_library.connect(path)) as db:
        rows = db.execute("SELECT path, own, asked FROM inbox_folders ORDER BY id").fetchall()
    return [(row[0], json.loads(row[1]), row[2]) for row in rows]


@pytest.mark.parametrize("count", (0, 1, 32))
@pytest.mark.parametrize(("schedule", "clock"), (("hourly", "04:30"), ("daily", "03:00")))
def test_folders_that_exist_prepare_only_and_keep_their_time(
    tmp_path: Path, count: int, schedule: str, clock: str
) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    names = [str(tmp_path / f"Inbox {number}") for number in range(count)]
    _save(
        path,
        json.dumps(
            {
                "intake_folders": names,
                "intake_check_schedule": schedule,
                "intake_check_time": clock,
            }
        ),
    )
    command.upgrade(config, NEW)
    assert (packaged_revision() or "") >= NEW
    assert newer_library([(NEW,)]) is None
    own = {"check_schedule": schedule, "check_time": clock, "mode": "prepare_only"}
    expected = [(name, own, "{}") for name in names]
    assert _folders(path) == expected
    # Back and forth again: the same folders, once each.
    command.downgrade(config, OLD)
    command.upgrade(config, NEW)
    assert _folders(path) == expected


@pytest.mark.parametrize(
    "document",
    (
        "{",
        "[]",
        '{"intake_folders": "x"}',
        '{"intake_folders": [1, "", null]}',
        '{"intake_check_schedule": "daily"}',
    ),
)
def test_settings_that_cannot_be_read_do_not_stop_the_update(tmp_path: Path, document: str) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    _save(path, document)
    command.upgrade(config, NEW)
    assert _folders(path) == []


def test_two_spellings_and_unknown_times_become_one_careful_folder(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, OLD)
    folder = str(tmp_path / "Inbox")
    _save(
        path,
        json.dumps(
            {
                "intake_folders": [folder, f"{folder}/../Inbox"],
                "intake_check_schedule": "every minute",
                "intake_check_time": 7,
            }
        ),
    )
    command.upgrade(config, NEW)
    own = {"check_schedule": "daily", "check_time": "03:00", "mode": "prepare_only"}
    assert _folders(path) == [(folder, own, "{}")]


def test_permission_history_is_only_added_to(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, NEW)
    insert = (
        "INSERT INTO standing_permissions (owner_kind, owner_key, action, confirmation_id, choices)"
        " VALUES (?, ?, ?, ?, ?)"
    )
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("INSERT INTO inbox_folders (path_key, path) VALUES ('a', 'A')")

        def refused(*values: object) -> None:
            with pytest.raises(_errors()):
                db.execute(insert, values)

        refused("script", "1", "given", "a" * 64, "{}")  # nobody else can hold one yet
        refused("inbox folder", "2", "given", "a" * 64, "{}")  # there is no such folder
        refused("inbox folder", "1", "withdrawn", "", "")  # nothing was given
        refused("inbox folder", "1", "given", "short", "{}")
        refused("inbox folder", "1", "given", "a" * 64, "")
        refused("inbox folder", "1", "renewed", "a" * 64, "{}")
        db.execute(insert, ("inbox folder", "1", "given", "a" * 64, "{}"))
        refused("inbox folder", "1", "given", "a" * 64, "{}")  # used twice
        refused("inbox folder", "1", "withdrawn", "b" * 64, "{}")
        db.execute(insert, ("inbox folder", "1", "withdrawn", "", ""))
        refused("inbox folder", "1", "ended", "", "")
        for statement in (
            "UPDATE standing_permissions SET action='given'",
            "DELETE FROM standing_permissions",
            "INSERT OR REPLACE INTO standing_permissions SELECT * FROM standing_permissions",
        ):
            with pytest.raises(_errors()):
                db.execute(statement)
    with pytest.raises(RuntimeError, match="permission"):
        command.downgrade(config, OLD)


def test_one_place_holds_one_song_on_its_way(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    command.upgrade(_config(path), NEW)
    insert = (
        "INSERT INTO inbox_arrivals (folder, path_key, path, size_bytes, modified_time_ns, step,"
        " state, reason, landed, changed) VALUES (1, 'a/x', 'A/x', ?, 1, ?, ?, ?, 1, 1)"
    )
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("INSERT INTO inbox_folders (path_key, path) VALUES ('a', 'A')")
        for values in (
            (-1, "landed", "arriving", ""),
            (1, "Name and folder", "arriving", ""),
            (1, "landed", "gone", ""),
            (1, "landed", "waits", "A sentence for people."),
        ):
            with pytest.raises(_errors()):
                db.execute(insert, values)
        db.execute(insert, (1, "playlist", "filed", ""))
        db.execute(insert, (1, "landed", "arriving", ""))
        with pytest.raises(_errors()):
            db.execute(insert, (1, "landed", "waits", "not_sure"))


@pytest.mark.parametrize("state", ("undone", "filed", "removed_as_copy"))
def test_an_older_version_must_not_forget_what_became_of_a_song(tmp_path: Path, state: str) -> None:
    """Without the mark "undone", the next check would take the song again."""

    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, NEW)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("INSERT INTO inbox_folders (path_key, path) VALUES ('a', 'A')")
        db.execute(
            "INSERT INTO inbox_arrivals (folder, path_key, path, size_bytes, modified_time_ns,"
            " step, state, landed, changed) VALUES (1, 'a/x', 'A/x', 1, 1, 'file', ?, 1, 1)",
            (state,),
        )
    with pytest.raises(RuntimeError, match="songs"):
        command.downgrade(config, OLD)
    with closing(sqlite_library.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM inbox_arrivals").fetchone() == (1,)
