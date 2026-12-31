"""A stopped upgrade never locks a person out of the library (0.9.10).

Until 0.9.9 each CREATE of a revision was committed at once and its stamp only at the end. A
program that was stopped in between met its own table at every later start.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from tests.migration_head import HEAD_REVISION, migration_scripts

import beatneat.db.engine as engine_module
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.db.interrupted_upgrade import InterruptedUpgradeError

_FIRST = "0186_album_cover_groups"  # 0.9.0, the first public version
_STEPS = [
    (str(step.down_revision), step.revision)
    for step in reversed(list(migration_scripts().iterate_revisions("heads", _FIRST)))
]
_BEFORE = {revision: previous for previous, revision in _STEPS}
# The revisions that could leave a part behind in 0.9.1 to 0.9.9.
_LEFT_PARTS = [
    "0188_audio_trim_findings",
    "0189_folder_rest_events",
    "0190_m3u_previews",
    "0191_file_comparisons",
    "0192_lyric_exports",
    "0193_rename_batches",
    "0194_move_journal",
    "0195_rename_move_receipts",
]

type _Objects = dict[tuple[str, str], tuple[str, str]]


def _objects(path: Path) -> _Objects:
    """Every object with its table and definition, in the order they were made."""

    with closing(sqlite_library.connect(path)) as db:
        return {
            (kind, name): (table, " ".join((sql or "").split()))
            for kind, name, table, sql in db.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid"
            )
        }


def _state(path: Path) -> tuple[_Objects, dict[str, list[tuple[object, ...]]]]:
    objects = _objects(path)
    with closing(sqlite_library.connect(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        return objects, {
            name: sorted(db.execute(f'SELECT * FROM "{name}"').fetchall(), key=repr)
            for kind, name in objects
            if kind == "table"
        }


def _run(path: Path, *statements: str) -> None:
    with closing(sqlite_library.connect(path)) as db:
        for statement in statements:
            db.execute(statement)
        db.commit()


@pytest.fixture(scope="module")
def stages(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """One small library at every revision from 0.9.0 to now."""

    folder = tmp_path_factory.mktemp("stages")
    path = folder / "library.sqlite3"
    config = Config()
    config.set_main_option("script_location", migration_scripts().dir)
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    made = {}
    for revision in (_FIRST, *(step[1] for step in _STEPS)):
        command.upgrade(config, revision)
        if revision == _FIRST:
            _run(
                path,
                "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
                "modified_time_ns, status, artwork_count, discovered_at) "
                "VALUES (1, 'a.mp3', 'a.mp3', 'a.mp3', 10, 20, 'ok', 0, '2026-01-01')",
            )
        made[revision] = folder / f"{revision}.sqlite3"
        shutil.copyfile(path, made[revision])
    return made


def _library(stages: dict[str, Path], revision: str, folder: Path) -> Path:
    return Path(shutil.copyfile(stages[revision], folder / "inventory.sqlite3"))


def _made_by(stages: dict[str, Path], revision: str) -> list[tuple[str, str]]:
    before = _objects(stages[_BEFORE[revision]])
    return [
        key
        for key in _objects(stages[revision])
        if key not in before and not key[1].startswith("sqlite_")
    ]


def _leave_parts(stages: dict[str, Path], revision: str, folder: Path, count: int) -> Path:
    """A library as 0.9.9 left it after ``count`` statements of ``revision``."""

    path = _library(stages, _BEFORE[revision], folder)
    made = _objects(stages[revision])
    _run(path, *(made[key][1] for key in _made_by(stages, revision)[:count]))
    return path


_CHILD = r"""
import os, sys
root, path, stop = sys.argv[1:]
for name in ("LOCALAPPDATA", "APPDATA", "HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[name] = root
if sys.platform == "win32":
    from platformdirs import windows
    windows.get_win_folder = lambda *_args, **_kw: root
from sqlalchemy import event
from sqlalchemy.engine import Engine
from beatneat.db.engine import create_database

def ending(_connection, _cursor, statement, *_rest):
    if stop and statement.lstrip().startswith(stop):
        os._exit(31)

event.listen(Engine, "after_cursor_execute", ending)
create_database(path)
"""


def _other_process(path: Path, stop: str = "") -> int:
    """Open the library in a real process, which ends itself right after ``stop``."""

    ended = subprocess.run(
        [sys.executable, "-c", _CHILD, str(path.parent / "home"), str(path), stop],
        capture_output=True,
        text=True,
        timeout=120,
        env=os.environ | {"PYTHONPATH": os.pathsep.join(sys.path)},
    )
    assert ended.returncode in {0, 31}, ended.stderr
    return ended.returncode


@pytest.mark.parametrize(
    ("start", "stop"),
    [
        (_FIRST, "CREATE TABLE audio_trim_scans"),
        ("0191_file_comparisons", "CREATE TABLE lyric_export_events"),
        ("0192_lyric_exports", "CREATE TRIGGER rename_batch_receipts_delete_guard"),
        ("0197_decode_generation", "ALTER TABLE identification_runs"),
        ("0201_conversion_settled_later", "CREATE TABLE file_comparison_decisions"),
    ],
)
def test_a_start_goes_on_after_the_process_ended_in_a_revision(
    stages: dict[str, Path], tmp_path: Path, start: str, stop: str
) -> None:
    path = _library(stages, start, tmp_path)
    assert _other_process(path, stop) == 31
    with closing(sqlite_library.connect(path)) as db:
        stamp = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    # Nothing of the unfinished revision is there.
    assert _state(path) == _state(stages[stamp])
    assert stamp != HEAD_REVISION
    create_database(path).dispose()
    assert _state(path) == _state(stages[HEAD_REVISION])


@pytest.mark.parametrize("revision", _LEFT_PARTS)
@pytest.mark.parametrize("parts", ["first", "all"])
def test_a_library_that_an_earlier_version_left_in_a_revision_opens(
    stages: dict[str, Path], tmp_path: Path, revision: str, parts: str
) -> None:
    count = 1 if parts == "first" else len(_made_by(stages, revision))
    path = _leave_parts(stages, revision, tmp_path, count)
    create_database(path).dispose()
    assert _state(path) == _state(stages[HEAD_REVISION])


def test_every_change_of_an_upgrade_is_in_its_revisions_transaction(
    stages: dict[str, Path], tmp_path: Path
) -> None:
    path = _library(stages, _FIRST, tmp_path)
    outside = []
    changes = 0

    def look(connection, _cursor, statement, *_rest) -> None:
        nonlocal changes
        word = statement.split(None, 1)[0].upper()
        if word in {"CREATE", "ALTER", "DROP", "INSERT", "UPDATE", "DELETE", "REPLACE"}:
            changes += 1
            if not connection.connection.driver_connection.in_transaction:
                outside.append(statement[:80])

    event.listen(Engine, "after_cursor_execute", look)
    try:
        create_database(path).dispose()
    finally:
        event.remove(Engine, "after_cursor_execute", look)
    assert changes > 60
    assert outside == []


_ROW = (
    "INSERT INTO plex_m3u_previews VALUES "
    f"('{'a' * 64}', '{'b' * 32}.{'c' * 64}', 1, '{{\"kept\": 1}}')"
)


@pytest.mark.parametrize(
    ("revision", "count", "changes"),
    [
        pytest.param("0190_m3u_previews", 1, [_ROW], id="a row of a person"),
        pytest.param(
            "0190_m3u_previews",
            0,
            ["CREATE TABLE plex_m3u_previews (source_key TEXT)"],
            id="another table of that name",
        ),
        pytest.param(
            "0190_m3u_previews",
            0,
            ["CREATE VIEW plex_m3u_previews AS SELECT 1 AS source_key"],
            id="a view of that name",
        ),
        pytest.param(
            "0192_lyric_exports",
            2,
            ["CREATE INDEX my_own ON lyric_export_events(digest)"],
            id="an index of somebody else",
        ),
        pytest.param(
            "0197_decode_generation",
            0,
            ["ALTER TABLE decode_verifications ADD COLUMN generation INTEGER"],
            id="a column that is already there",
        ),
    ],
)
def test_in_doubt_nothing_changes_and_the_backup_is_named(
    stages: dict[str, Path], tmp_path: Path, revision: str, count: int, changes: list[str]
) -> None:
    path = _leave_parts(stages, revision, tmp_path, count)
    # A later start of the stopped library made a backup too: that one can't help.
    good = tmp_path / "inventory-before-upgrade-1.sqlite3"
    shutil.copyfile(stages[_FIRST], good)
    _run(path, *changes)
    later = tmp_path / "inventory-before-upgrade-2.sqlite3"
    shutil.copyfile(path, later)
    os.utime(good, (1_000, 1_000))
    before = _state(path)
    files = {item.name: item.read_bytes() for item in (good, later)}

    for _start in range(2):
        with pytest.raises(InterruptedUpgradeError) as refused:
            create_database(path)
        assert "so it changed none of it. Go back with the backup" in str(refused.value)
        assert str(refused.value).endswith(f"before the update: {good}")
        assert isinstance(refused.value.__cause__, OperationalError)
        assert _state(path) == before
    assert {item.name: item.read_bytes() for item in (good, later)} == files
    assert {item.name for item in tmp_path.glob("inventory-*")} == set(files)


def test_without_a_backup_beside_the_library_the_sentence_names_none(
    stages: dict[str, Path], tmp_path: Path
) -> None:
    path = _leave_parts(stages, "0190_m3u_previews", tmp_path, 1)
    _run(path, _ROW)
    (tmp_path / "inventory-before-upgrade-damaged.sqlite3").write_bytes(b"no database")
    with pytest.raises(InterruptedUpgradeError, match=r"backup from before the update\.$"):
        create_database(path)


def test_a_program_that_holds_the_library_stops_the_upgrade_before_any_change(
    stages: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _library(stages, _FIRST, tmp_path)
    before = _state(path)
    monkeypatch.setattr(engine_module, "_SQLITE_BUSY_TIMEOUT_MILLISECONDS", 200)
    with closing(sqlite_library.connect(path)) as other:
        other.execute("PRAGMA journal_mode=WAL")
        other.execute("BEGIN IMMEDIATE")
        with pytest.raises(OperationalError, match="database is locked"):
            create_database(path)
        other.rollback()
    assert _state(path) == before
    create_database(path).dispose()
    assert _state(path) == _state(stages[HEAD_REVISION])


@pytest.mark.parametrize("start", [_FIRST, "0195_rename_move_receipts"])
def test_two_programs_that_upgrade_at_once_both_open_the_library(
    stages: dict[str, Path], tmp_path: Path, start: str
) -> None:
    """The other program finishes while this one is between two revisions."""

    path = _library(stages, start, tmp_path)
    begun = 0

    def other_program(_connection, _cursor, statement, *_rest) -> None:
        nonlocal begun
        if statement != "BEGIN IMMEDIATE":
            return
        with closing(sqlite_library.connect(path)) as db:
            stamp = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        if stamp != start and not begun:
            begun += 1
            assert _other_process(path) == 0

    event.listen(Engine, "before_cursor_execute", other_program)
    try:
        create_database(path).dispose()
    finally:
        event.remove(Engine, "before_cursor_execute", other_program)
    assert begun == 1
    assert _state(path) == _state(stages[HEAD_REVISION])


@pytest.mark.parametrize("room", [0, 5, 20, 45])
def test_a_full_disk_leaves_a_whole_revision_and_the_next_start_goes_on(
    stages: dict[str, Path], tmp_path: Path, room: int
) -> None:
    path = _library(stages, _FIRST, tmp_path)

    def fill(connection, _record) -> None:
        pages = connection.execute("PRAGMA page_count").fetchone()[0]
        connection.execute(f"PRAGMA max_page_count={pages + room}")

    event.listen(Engine, "connect", fill)
    try:
        with pytest.raises(OperationalError, match="full"):
            create_database(path)
    finally:
        event.remove(Engine, "connect", fill)
    with closing(sqlite_library.connect(path)) as db:
        stamp = db.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert _state(path) == _state(stages[stamp])
    create_database(path).dispose()
    assert _state(path) == _state(stages[HEAD_REVISION])
