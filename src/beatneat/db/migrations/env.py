"""Alembic runtime environment for in-package SQLite migrations."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from logging.config import fileConfig
from typing import Any

from alembic import context
from alembic.script.revision import RevisionError
from sqlalchemy import engine_from_config, event, pool
from sqlalchemy.engine import Connection

from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions
from beatneat.db.models import Base
from beatneat.db.ui_state_repository import FIRST_START_KEY

config = context.config
target_metadata = Base.metadata

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def run_migrations_offline() -> None:
    """Run migrations without a live connection."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against either a supplied connection or a created engine."""
    connection = config.attributes.get("connection")
    if connection is not None:
        _run_online_migrations(connection)
        return

    options: dict[str, Any] = {}
    url = config.get_main_option("sqlalchemy.url") or ""
    if url.startswith("sqlite"):
        # 0.7.95: the process's SQLite library (db/sqlite_library).
        sqlite_library.activate(sqlite_library.folder_of_database(url))
        options["module"] = sqlite_library.dbapi()
        options["connect_args"] = {"factory": sqlite_library.connection_factory(options["module"])}
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        **options,
    )
    with connectable.connect() as created_connection:
        _run_online_migrations(created_connection)


def _run_online_migrations(connection: Connection) -> None:
    """Run migrations with SQLite FK rebuild safety on the exact DBAPI connection.

    Python's SQLite module opens a transaction before a data change only, so it committed each
    CREATE at once and the revision at the end of the step. A program that was stopped in between
    met its own table at every later start (0.9.10). Each revision is therefore one real
    transaction, its schema, rows and stamp together. A new library is one as a whole, and so is
    a run inside a transaction of the caller, which Alembic doesn't divide.
    """
    sqlite = connection.dialect.name == "sqlite"
    if not sqlite:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return

    restore_foreign_keys = False
    dbapi_connection = connection.connection.driver_connection
    if dbapi_connection is None:
        raise RuntimeError("SQLite DBAPI connection is unavailable for migration.")
    register_sqlite_validation_functions(dbapi_connection)
    dbapi_connection.commit()
    cursor = dbapi_connection.cursor()
    try:
        tables = "SELECT 1 FROM sqlite_master WHERE type = 'table' LIMIT 1"
        cursor.execute(tables)
        fresh = cursor.fetchone() is None
        cursor.execute("PRAGMA foreign_keys")
        restore_foreign_keys = bool(cursor.fetchone()[0])
        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.execute("PRAGMA foreign_keys")
        if cursor.fetchone()[0] != 0:
            raise RuntimeError(
                "SQLite foreign-key enforcement could not be suspended for migration."
            )
    finally:
        cursor.close()

    by_revision = not fresh and not connection.in_transaction()
    try:
        if not by_revision:
            # A crash leaves either an empty library or its complete schema and guide together.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            if fresh and connection.exec_driver_sql(tables).first() is not None:
                raise RuntimeError("The library changed while it was opening. Try again.")
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            on_version_apply=config.attributes.get("startup_version_applied"),
        )
        writes = not context.get_context().opts.get("dont_mutate")
        with (
            _real_transactions(connection) if by_revision and writes else nullcontext(),
            context.begin_transaction(),
        ):
            _refuse_downgrade_first(connection)
            take_away_leftovers = config.attributes.get("take_away_leftovers")
            if take_away_leftovers is not None:
                # In the transaction of the revision that makes them again (db/engine.py).
                take_away_leftovers(connection)
            context.run_migrations()
            if (
                fresh
                and set(context.get_context().get_current_heads())
                == set(context.script.get_heads())
                and connection.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'app_settings'"
                ).first()
            ):
                # A direct migration to a historical revision is not a new current library.
                connection.exec_driver_sql(
                    "INSERT INTO app_settings (key, value, updated_at) "
                    "VALUES (?, 'waiting', CURRENT_TIMESTAMP)",
                    (FIRST_START_KEY,),
                )
        if by_revision:
            connection.commit()
        elif not fresh:
            dbapi_connection.commit()
        # 0.7.69: the application upgrade (db/engine.py) runs this whole-database check once
        # itself after the migrations; a direct Alembic run (tests, the alembic CLI) still does.
        if config.attributes.get("foreign_key_check") != "caller":
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA foreign_key_check")
                if cursor.fetchall():
                    raise RuntimeError("SQLite foreign-key validation failed after migration.")
            finally:
                cursor.close()
        if fresh:
            dbapi_connection.commit()
    except BaseException:
        if by_revision:
            connection.rollback()
        dbapi_connection.rollback()
        raise
    finally:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(
                "PRAGMA foreign_keys=ON" if restore_foreign_keys else "PRAGMA foreign_keys=OFF"
            )
            cursor.execute("PRAGMA foreign_keys")
            expected = 1 if restore_foreign_keys else 0
            if cursor.fetchone()[0] != expected:
                raise RuntimeError("SQLite foreign-key enforcement could not be restored.")
        finally:
            cursor.close()


@contextmanager
def _real_transactions(connection: Connection) -> Iterator[None]:
    """Begin every transaction of ``connection`` for real, with SQLite's write lock at once.

    Alembic begins one for each revision (the first already when it reads the stored one) and
    commits it after the stamp. IMMEDIATE waits for another writer before the first change,
    never in the middle of a revision.
    """

    def begin(connection: Connection) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    event.listen(connection, "begin", begin)
    try:
        yield
    finally:
        event.remove(connection, "begin", begin)


def _refuse_downgrade_first(connection: Connection) -> None:
    """0.8.62 (T0998): check every refusal of a downgrade before its first step runs.

    Each step commits on its own, so a refusal at a later step (0136's kept browser Apply
    consents) left the database at an intermediate revision, the steps before it (0140 and
    0137) already undone. A migration whose module defines
    ``refuse_downgrade(bind)`` is checked here for every step the downgrade will take, newest
    first; an upgrade takes no downgrade step and checks nothing."""

    migration_context = context.get_context()
    destination = migration_context.opts.get("destination_rev")
    heads = migration_context.get_current_heads()
    if destination is None or not heads:
        return
    try:
        steps = list(
            context.script.iterate_revisions(heads, destination, select_for_downgrade=True)
        )
    except RevisionError:  # an upgrade (or a destination the run itself refuses)
        return
    for step in steps:
        refuse = getattr(step.module, "refuse_downgrade", None)
        if callable(refuse):
            refuse(connection)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
