"""0204 lets a stopped playlist change end one more way, and keeps every row there was."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from time import time
from typing import Any

import pytest
from alembic import command
from tests.migration_head import HEAD_REVISION, migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0204_playlist_versions_kept"
_BEFORE = "0203_proven_flac_decodes"
_EVENT = (
    "INSERT INTO playlist_file_events (operation_id, target_key, event_index, phase, "
    "plan_document, details_document, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
)
_KEPT = (
    "INSERT INTO playlist_versions_kept(operation_id, path, backup_path, kept_at_ns) "
    "VALUES (?, ?, ?, ?)"
)
_OTHER = '{"old_version":null,"other_version":true}'


def _plan(base: Path, name: str) -> PlaylistFilePlan:
    return PlaylistFilePlan(
        recipe_id="a" * 32,
        recipe_sha256="a" * 64,
        target=base / "Music" / name,
        library_root=base / "Music",
        backup_root=base / "Recovery",
        size_bytes=8,
        sha256="c" * 64,
        existing=None,
    )


def _row(
    plan: PlaylistFilePlan, change: str, index: int, phase: str, details: str
) -> tuple[Any, ...]:
    return change * 32, plan.target_key, index, phase, plan.serialize(), details, int(time())


def test_long_playlist_upgrade_retains_the_journal_and_guards(tmp_path: Path) -> None:
    from dataclasses import replace

    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, _REVISION)
    short = _plan(tmp_path, "Day.m3u")
    with closing(sqlite_library.connect(path)) as database, database:
        database.execute(_EVENT, _row(short, "a", 1, "PREVIEWED", "{}"))
    command.upgrade(config, HEAD_REVISION)
    command.downgrade(config, _REVISION)
    command.upgrade(config, HEAD_REVISION)
    with closing(sqlite_library.connect(path)) as database, database:
        assert (
            database.execute("SELECT plan_document FROM playlist_file_events").fetchone()[0]
            == short.serialize()
        )
        long = replace(_plan(tmp_path, "Night.m3u"), size_bytes=6_000_000)
        database.execute(_EVENT, _row(long, "b", 1, "PREVIEWED", "{}"))
        with pytest.raises(_errors()):
            database.execute("DELETE FROM playlist_file_events")
        with pytest.raises(_errors()):
            database.execute(_EVENT, _row(long, "c", 1, "COMMITTED", "{}"))
        with pytest.raises(_errors()):
            database.execute(
                _EVENT,
                (
                    *_row(long, "d", 1, "PREVIEWED", "{}")[:4],
                    long.serialize().replace("6000000", "9000000"),
                    "{}",
                    int(time()),
                ),
            )
    with pytest.raises(Exception, match="larger"):
        command.downgrade(config, _REVISION)


def test_an_update_keeps_every_change_and_lets_a_stopped_one_end(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    revision = migration_scripts().get_revision(_REVISION)
    assert revision is not None and revision.down_revision == _BEFORE
    command.upgrade(config, _BEFORE)
    stopped, waiting = _plan(tmp_path, "A.m3u"), _plan(tmp_path, "B.m3u")
    with closing(sqlite_library.connect(path)) as database, database:
        for plan, change, phases in (
            (stopped, "1", ("PREVIEWED", "INTENT_RECORDED", "RECOVERY_REQUIRED")),
            (waiting, "2", ("PREVIEWED", "INTENT_RECORDED")),
        ):
            for index, phase in enumerate(phases, 1):
                database.execute(_EVENT, _row(plan, change, index, phase, "{}"))
        with pytest.raises(_errors()):  # up to 0.9.10 it could never end
            database.execute(_EVENT, _row(stopped, "1", 4, "ABORTED", _OTHER))
        before = database.execute("SELECT * FROM playlist_file_events ORDER BY sequence").fetchall()
    command.upgrade(config, HEAD_REVISION)
    with closing(sqlite_library.connect(path)) as database, database:
        now = database.execute("SELECT * FROM playlist_file_events ORDER BY sequence").fetchall()
        assert now == before and len(now) == 5
        for phase, details in (
            ("ABORTED", "{}"),
            ("ABORTED", '{"other_version":1}'),
            ("UNDO_ABORTED", _OTHER),  # it was never written, so there is no Undo to end
            ("COMMITTED", _OTHER),
        ):
            with pytest.raises(_errors()):
                database.execute(_EVENT, _row(stopped, "1", 4, phase, details))
        database.execute(_EVENT, _row(stopped, "1", 4, "ABORTED", _OTHER))
        # The playlist is free for the next change.
        database.execute(_EVENT, _row(stopped, "3", 1, "PREVIEWED", "{}"))
        database.execute(_EVENT, _row(stopped, "3", 2, "INTENT_RECORDED", "{}"))
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as database, database:
        count = database.execute("SELECT count(*) FROM playlist_file_events").fetchone()
        assert count == (8,)
        database.execute(_EVENT, _row(stopped, "3", 3, "RECOVERY_REQUIRED", "{}"))
        with pytest.raises(_errors()):
            database.execute(_EVENT, _row(stopped, "3", 4, "ABORTED", _OTHER))
    command.upgrade(config, HEAD_REVISION)
    with closing(sqlite_library.connect(path)) as database, database:
        database.execute(_EVENT, _row(stopped, "3", 4, "ABORTED", _OTHER))


def test_the_playlists_that_were_left_are_only_added(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite"
    config = _config(path)
    command.upgrade(config, HEAD_REVISION)
    first = ("1" * 32, "A.m3u8", "A.bak", 10)
    with closing(sqlite_library.connect(path)) as database, database:
        database.execute(_KEPT, first)
        database.execute(_KEPT, ("1" * 32, "B.m3u8", None, 10))
        database.execute(_KEPT, ("2" * 32, "A.m3u8", None, 11))
        for statement, values in (
            (_KEPT, first),
            (_KEPT, ("Z" * 32, "C.m3u8", None, 12)),
            (_KEPT, ("3" * 32, "", None, 12)),
            (_KEPT, ("3" * 32, "C.m3u8", None, 0)),
            (
                "INSERT OR REPLACE INTO playlist_versions_kept VALUES (1, ?, ?, ?, ?)",
                ("3" * 32, "C.m3u8", None, 12),
            ),
            ("UPDATE playlist_versions_kept SET path='C.m3u8'", ()),
            ("DELETE FROM playlist_versions_kept", ()),
        ):
            with pytest.raises(_errors()):
                database.execute(statement, values)
        rows = database.execute(
            "SELECT operation_id, path, backup_path, kept_at_ns FROM playlist_versions_kept"
        ).fetchall()
        assert rows[0] == first and len(rows) == 3
    with pytest.raises(RuntimeError, match="another program saved them"):
        command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as database:
        kept = database.execute("SELECT count(*) FROM playlist_versions_kept").fetchone()
        assert kept == (3,)
