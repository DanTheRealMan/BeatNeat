"""An older program must decline a newer library without making any change to it."""

from contextlib import closing

import pytest

from beatneat import cli
from beatneat.db import sqlite_library
from beatneat.db.engine import create_database
from beatneat.platform_paths import AppPaths

NOTICE = (
    "This library was last used by a newer BeatNeat. Open it with that version, or go back "
    "with the backup from before the update."
)
UNKNOWN = "9999_future_revision"


def stamp(database, revision=UNKNOWN):
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite_library.connect(database)) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num TEXT NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES (?)", (revision,))
        connection.commit()


@pytest.mark.parametrize("wal", [False, True])
def test_refuse_the_unknown_revision_before_migrating_or_setting_wal(tmp_path, wal, monkeypatch):
    from alembic import command

    database = tmp_path / "library.sqlite3"
    if wal:
        create_database(database).dispose()
        with closing(sqlite_library.connect(database)) as connection:
            connection.execute("UPDATE alembic_version SET version_num = ?", (UNKNOWN,))
            connection.commit()
    else:
        stamp(database)
    backup = tmp_path / "inventory-before-upgrade.sqlite3"
    backup.write_bytes(b"untouched synthetic backup")
    before = database.read_bytes()
    monkeypatch.setattr(command, "upgrade", lambda *_: pytest.fail("A migration was attempted"))
    with pytest.raises(RuntimeError) as refused:
        create_database(database)
    assert str(refused.value) == NOTICE
    assert database.read_bytes() == before
    assert backup.read_bytes() == b"untouched synthetic backup"


@pytest.mark.parametrize(
    ("command", "code"),
    [
        (["automation", "status"], 2),
        (["automation", "api", "--port", "19242"], 2),
        (["automation", "mcp"], 2),
        (["doctor"], 1),
        (["integrity-check"], 1),
    ],
)
def test_commands_give_the_same_reason_without_raw_revision(
    command, code, tmp_path, monkeypatch, capsys
):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    stamp(paths.database_path)
    before = paths.database_path.read_bytes()
    assert cli.main(command) == code
    out, err = capsys.readouterr()
    assert NOTICE in out + err
    assert UNKNOWN not in out + err and str(tmp_path) not in out + err
    assert paths.database_path.read_bytes() == before


def test_damaged_or_ambiguous_database_keeps_its_own_diagnosis(tmp_path, monkeypatch, capsys):
    paths = AppPaths.from_base(tmp_path)
    monkeypatch.setattr(AppPaths, "from_platform", classmethod(lambda cls: paths))
    stamp(paths.database_path)
    assert cli.main(["doctor"]) == 1
    assert NOTICE in capsys.readouterr().out
    with closing(sqlite_library.connect(paths.database_path)) as connection:
        connection.execute("INSERT INTO alembic_version VALUES ('9998_another_head')")
        connection.commit()
    assert cli.main(["doctor"]) == 1
    assert capsys.readouterr().out.endswith("database: failed\nintegrity: failed\n")
    paths.database_path.write_bytes(b"damaged database")
    assert cli.main(["doctor"]) == 1
    assert capsys.readouterr().out.endswith("database: failed\nintegrity: failed\n")


@pytest.mark.parametrize(
    "revision",
    ["", "0000_unknown", "future_schema", "9999", "9999___", "9999_bad/path", b"9999_future"],
)
def test_invalid_or_earlier_stamp_does_not_claim_a_newer_version(tmp_path, revision):
    from beatneat.application.diagnostics import inspect_application_database

    database = tmp_path / "library.sqlite3"
    stamp(database, revision)
    diagnostics = inspect_application_database(database)
    assert diagnostics.status == "failed" and not diagnostics.newer_library
