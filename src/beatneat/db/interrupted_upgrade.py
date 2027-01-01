"""Libraries that an earlier BeatNeat left in the middle of an upgrade (0.9.10).

Until 0.9.9 SQLite committed each CREATE of a revision at once, and the revision's stamp only at
its end. A program that was stopped in between met its own table at every later start ("table ...
already exists"). Revisions are whole transactions now (``migrations/env.py``), so this module only
helps libraries that were left like that before.

When a revision meets something that is already there, :class:`Leftovers` runs the packaged chain in
memory to learn exactly what the revision makes. The parts it finds in the library are taken away
only when each equals what the revision makes and no table holds a row. That happens in the
transaction that makes them again. In any other case nothing changes and
:class:`InterruptedUpgradeError` says what to do.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import closing, suppress
from pathlib import Path
from typing import Any, Final

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.engine import Connection
from sqlalchemy.exc import OperationalError

from beatneat.db import sqlite_library
from beatneat.db.sqlite_uri import sqlite_file_uri

# An object's place in SQLite's two name spaces, and its kind, table and definition.
type _Schema = dict[tuple[bool, str], tuple[str, str, str]]

_OBJECTS: Final = (
    "SELECT type, name, tbl_name, sql FROM sqlite_master WHERE substr(name, 1, 7) <> 'sqlite_'"
)
# The Windows program's backup beside the library (installer/native_backup.py).
_BACKUPS: Final = "inventory-before-upgrade-*.sqlite3"


class InterruptedUpgradeError(RuntimeError):
    """An earlier upgrade stopped, and what it left can't be replaced safely."""

    def __init__(self, backup: Path | None) -> None:
        self.backup = backup
        super().__init__(
            "An earlier update of this library was interrupted. BeatNeat can't tell whether what "
            "it left is safe to replace, so it changed none of it. Go back with the backup from "
            "before the update" + (f": {backup}" if backup else ".")
        )


def already_there(error: OperationalError) -> bool:
    """Whether a revision met a table, index, trigger or column that it wanted to make."""

    text = str(error.orig)
    return "already exists" in text or "duplicate column name" in text


class Leftovers:
    """What the revision after ``stamp`` makes, and how to take a part of it away again.

    ``met`` is the failure that showed it."""

    def __init__(
        self, scripts: str, stamp: str, database: Path | None, met: OperationalError
    ) -> None:
        self._stamp = stamp
        self._database = database
        self._met = met
        self._before, self._after = _around_next_revision(scripts, stamp)

    def take_away(self, connection: Connection) -> None:
        """Run under the write lock, in the transaction of the revision that follows."""

        before, after = self._before, self._after
        there = _schema(connection)
        begun = [
            key
            for key in before.keys() | after.keys()
            if before.get(key) != after.get(key) and before.get(key) != there.get(key)
        ]
        if (
            MigrationContext.configure(connection).get_current_heads() != (self._stamp,)
            or not begun
        ):
            return  # Another program finished the revision in the meantime.
        tables = {key[1] for key in begun if key in there and there[key][0] == "table"}
        if (
            # Only new parts can go away, and only as the revision makes them.
            any(key in before or there.get(key) != after.get(key) for key in begun)
            # Somebody else's index or trigger would go away with its table.
            or any(table in tables and key not in begun for key, (_, table, _) in there.items())
            or any(
                connection.exec_driver_sql(f'SELECT 1 FROM "{table}" LIMIT 1').first()  # nosec B608
                for table in tables
            )
        ):
            in_doubt = {key: there[key] for key in begun if key in there}
            raise InterruptedUpgradeError(self._backup(in_doubt)) from self._met
        for key in begun:
            kind, table, _sql = there[key]
            if kind != "table" and table not in tables:
                connection.exec_driver_sql(f'DROP {kind} "{key[1]}"')
        for table in tables:
            connection.exec_driver_sql(f'DROP TABLE "{table}"')

    def _backup(self, in_doubt: _Schema) -> Path | None:
        """The newest backup beside the library that has nothing of what is in doubt.

        A start of the stopped library may have made a backup of that state too."""

        if self._database is None or not in_doubt:
            return None
        with suppress(OSError):
            found = [
                (path.stat().st_mtime_ns, path) for path in self._database.parent.glob(_BACKUPS)
            ]
            for _time, path in sorted(found, reverse=True):
                with suppress(ValueError, *sqlite_library.error_types()):
                    uri = sqlite_file_uri(path, mode="ro", immutable="1")
                    with closing(sqlite_library.connect(uri, uri=True)) as backup:
                        names = _named(backup.execute(_OBJECTS).fetchall())
                    if (False, "alembic_version") in names and not (
                        in_doubt.items() & names.items()
                    ):
                        return path
        return None


def _named(rows: Iterable[Sequence[Any]]) -> _Schema:
    # Only the white space of a definition can differ between two versions of SQLAlchemy.
    return {
        (kind == "trigger", name.casefold()): (
            kind,
            table.casefold(),
            " ".join((sql or "").split()),
        )
        for kind, name, table, sql in rows
    }


def _schema(connection: Connection) -> _Schema:
    return _named(connection.exec_driver_sql(_OBJECTS).all())


def _around_next_revision(scripts: str, stamp: str) -> tuple[_Schema, _Schema]:
    """The schema at ``stamp`` and after the next revision, from an empty library in memory."""

    config = Config()
    config.set_main_option("script_location", scripts)
    config.attributes["foreign_key_check"] = "caller"
    steps = list(ScriptDirectory.from_config(config).iterate_revisions("heads", stamp))
    module = sqlite_library.dbapi()
    engine = create_engine(
        "sqlite://",
        module=module,
        connect_args={"factory": sqlite_library.connection_factory(module)},
    )
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, stamp)
            connection.commit()
            before = _schema(connection)
            connection.commit()
            if steps:
                command.upgrade(config, steps[-1].revision)
                connection.commit()
            return before, _schema(connection)
    finally:
        engine.dispose()
