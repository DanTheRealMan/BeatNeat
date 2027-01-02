"""SQLite engine creation and schema initialization."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import weakref
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager, suppress
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import URL, Connection, IteratorResult
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransaction, sessionmaker

from beatneat.application import phase_timing
from beatneat.application.startup_progress import StartupSpan, StartupStep, startup_step
from beatneat.db import sqlite_library
from beatneat.db.compressed_text import decode as decode_document
from beatneat.db.compressed_text import register_sql_function as register_document_function
from beatneat.db.interrupted_upgrade import InterruptedUpgradeError, Leftovers, already_there

type SessionFactory = sessionmaker[Session]

_SQLITE_BUSY_TIMEOUT_MILLISECONDS = 60_000

# 0.7.94 (part A): the oldest SQLite the schema and the application's SQL support. The Linux CI
# runners' Python 3.12 links Ubuntu 22.04's libsqlite3 (3.37.2); Windows' Python bundles a newer
# one (3.49.1 with 3.12.10). tests/unit/db/test_v0794_sqlite_portability.py scans every
# migration and SQL text for syntax and functions newer than this (an expression as RAISE's
# message needs 3.47, ``->>`` 3.38, ``concat`` 3.44 ...). 0.7.95: the bundled SQLite
# (db/sqlite_library: ``sqlite_library`` = ``bundled``) is current; this floor stays for the
# fallback to Python's own ``sqlite3`` (``python``).
MINIMUM_SQLITE_VERSION = sqlite_library.MINIMUM_SQLITE_VERSION
# Built-in SQL functions newer than the minimum that the application's SQL uses, with the
# version that added each; on an older library ``register_sqlite_validation_functions``
# installs an equivalent Python function under the same name.
SQLITE_FUNCTION_FALLBACKS: dict[str, tuple[int, int, int]] = {"octet_length": (3, 43, 0)}
# 0.7.94 (part A, F3): rows each index's statistics sample (PRAGMA analysis_limit), for every
# ANALYZE the application runs (automation/service.optimize_database and the refresh below).
ANALYSIS_LIMIT = 1000
_TABLE_NAME = re.compile(r"[a-z_][a-z0-9_]*")
_LOG = logging.getLogger(__name__)
# 0.9.10: the session factories of this process, while they are in use.
_FACTORIES: weakref.WeakSet[SessionFactory] = weakref.WeakSet()
_FACTORIES_LOCK = threading.Lock()


def _octet_length(value: object) -> int | None:
    """SQLite's ``octet_length(X)``: the bytes of X's text (UTF-8) or blob; NULL stays NULL."""

    if value is None:
        return None
    if isinstance(value, bytes):
        return len(value)
    if isinstance(value, str):
        return len(value.encode("utf-8", "surrogatepass"))
    return len(str(value).encode("utf-8"))


_FALLBACK_IMPLEMENTATIONS = {"octet_length": _octet_length}


def _document(value: object) -> object:
    """A guard's document argument as text: a compressed stored BLOB decoded (0.8.x, part Z).

    A BLOB that does not decode stays as it is, so the guard refuses it."""

    if isinstance(value, bytes):
        try:
            return decode_document(value)
        except ValueError:
            return value
    return value


def _mutation_manifest_matches_row(
    document: object, manifest_id: object, decision_id: object
) -> int:
    """Validate one canonical manifest document for SQLite's insert guard."""
    from beatneat.application.mutation_plan import deserialize_mutation_manifest

    try:
        manifest = deserialize_mutation_manifest(_document(document))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    return int(manifest.manifest_id == manifest_id and manifest.decision_id == decision_id)


def _file_transaction_payload_valid(document: object, transaction_kind: object) -> int:
    """Validate complete file-event authority and path identity for SQLite."""
    from beatneat.db.file_transaction_repository import validate_file_transaction_payload

    try:
        validate_file_transaction_payload(_document(document), transaction_kind)
    except (TypeError, ValueError):
        return 0
    return 1


def _file_undo_parent_valid(operation_id: object, document: object, parent_document: object) -> int:
    from beatneat.db.file_transaction_repository import validate_file_undo_parent

    try:
        validate_file_undo_parent(operation_id, _document(document), _document(parent_document))
    except (TypeError, ValueError):
        return 0
    return 1


def _filename_playlist_evidence_valid(
    operation_id: object, kind: object, phase: object, plan: object, document: object
) -> int:
    from beatneat.db.filename_rename_repository import validate_filename_playlist_evidence

    try:
        validate_filename_playlist_evidence(operation_id, kind, phase, plan, document)
    except (TypeError, ValueError):
        return 0
    return 1


def _removal_playlist_evidence_valid(
    operation_id: object,
    kind: object,
    source: object,
    edits: object,
    successor: object,
    document: object,
) -> int:
    from beatneat.db.duplicate_recovery_repository import validate_removal_playlist_evidence

    try:
        validate_removal_playlist_evidence(operation_id, kind, source, edits, successor, document)
    except (TypeError, ValueError):
        return 0
    return 1


def _conversion_playlist_evidence_valid(
    operation_id: object,
    phase: object,
    source: object,
    target: object,
    recovery_root: object,
    document: object,
) -> int:
    from beatneat.db.format_conversion_repository import validate_conversion_playlist_evidence

    try:
        validate_conversion_playlist_evidence(
            operation_id, phase, source, target, recovery_root, document
        )
    except (TypeError, ValueError):
        return 0
    return 1


def _artwork_undo_parent_valid(
    operation_id: object, document: object, parent_document: object
) -> int:
    from beatneat.db.artwork_transaction_repository import validate_artwork_undo_parent

    try:
        validate_artwork_undo_parent(operation_id, _document(document), _document(parent_document))
    except (TypeError, ValueError):
        return 0
    return 1


def _artwork_provenance_valid(document: object) -> int:
    """Validate provider-bound artwork URLs for SQLite's event guard."""
    from beatneat.providers.artwork_policy import provider_artwork_url_permitted

    document = _document(document)
    if not isinstance(document, str):
        return 0
    try:
        payload = json.loads(document)
        provenance = payload["artwork_provenance"]
        provider_key = provenance["provider_key"]
        expected_url = provenance["expected_url"]
        final_url = provenance["final_url"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return 0
    if (
        not isinstance(provider_key, str)
        or not isinstance(expected_url, str)
        or not isinstance(final_url, str)
    ):
        return 0
    return int(
        provider_artwork_url_permitted(provider_key, expected_url)
        and provider_artwork_url_permitted(provider_key, final_url)
    )


def _artwork_snapshot_valid(document: object) -> int:
    from beatneat.db.artwork_execution_repository import (
        validate_artwork_execution_snapshot,
    )

    try:
        validate_artwork_execution_snapshot(_document(document))
    except (TypeError, ValueError):
        return 0
    return 1


def _artwork_snapshot_matches_event(snapshot_document: object, event_document: object) -> int:
    from beatneat.db.artwork_execution_repository import artwork_snapshot_matches_event

    return int(
        artwork_snapshot_matches_event(_document(snapshot_document), _document(event_document))
    )


def register_sqlite_validation_functions(dbapi_connection: Any) -> None:
    """Install deterministic validation UDFs required by SQLite schema guards.

    0.7.94 (part A): on a SQLite library older than a fallback's version, also the portable
    equivalents of newer built-in functions the application's SQL uses
    (``SQLITE_FUNCTION_FALLBACKS``). 0.8.x (unreleased; part Z): ``mp3_cleaner_document``, the
    text of a compressed stored document (``db/compressed_text``).
    """

    from beatneat.application.genre_history.families import (
        artist_match_key,
        sql_family_weights,
        sql_genre_family,
        sql_genre_keys,
        sql_genre_rest,
        sql_genre_weights,
        sql_owner_key,
    )
    from beatneat.application.genre_taxonomy import playlist_genre_is, playlist_genre_matches
    from beatneat.db.folded_text import register_folding_functions
    from beatneat.db.review_release_projection import register_projection_functions
    from beatneat.db.review_spelling_index import register_spelling_index_functions
    from beatneat.domain.playlist_recipe_fields import playlist_text_key

    for name, added in SQLITE_FUNCTION_FALLBACKS.items():
        if sqlite_library.sqlite_version_info() < added:
            dbapi_connection.create_function(
                name, 1, _FALLBACK_IMPLEMENTATIONS[name], deterministic=True
            )
    # 0.8.x (unreleased; part Z): the text of a compressed stored document (db/compressed_text).
    register_document_function(dbapi_connection)
    register_spelling_index_functions(dbapi_connection)
    register_projection_functions(dbapi_connection)
    register_folding_functions(dbapi_connection)
    dbapi_connection.create_function(
        "mp3_cleaner_playlist_genre_match", 3, playlist_genre_matches, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_playlist_genre_is", 3, playlist_genre_is, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_playlist_text_key",
        1,
        lambda value: playlist_text_key(value) if isinstance(value, str) else None,
        deterministic=True,
    )
    # Genres over time (unreleased): a track's genres placed in families, and artist keys, as
    # the figures count them (db/genre_history_expressions).
    dbapi_connection.create_function(
        "mp3_cleaner_genre_keys", 4, sql_genre_keys, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_genre_family_weights", 5, sql_family_weights, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_genre_weights", 6, sql_genre_weights, deterministic=True
    )
    # A series' folded "Other" (a genre mark of kind rest).
    dbapi_connection.create_function(
        "mp3_cleaner_genre_rest", 7, sql_genre_rest, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_genre_family", 1, sql_genre_family, deterministic=True
    )
    dbapi_connection.create_function(
        "mp3_cleaner_artist_key", 2, artist_match_key, deterministic=True
    )
    dbapi_connection.create_function("mp3_cleaner_owner_key", 2, sql_owner_key, deterministic=True)
    dbapi_connection.create_function(
        "mp3_cleaner_manifest_matches_row",
        3,
        _mutation_manifest_matches_row,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_file_payload_valid",
        2,
        _file_transaction_payload_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_file_undo_parent_valid",
        3,
        _file_undo_parent_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_filename_playlist_evidence_valid",
        5,
        _filename_playlist_evidence_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_removal_playlist_evidence_valid",
        6,
        _removal_playlist_evidence_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_conversion_playlist_evidence_valid",
        6,
        _conversion_playlist_evidence_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_artwork_undo_parent_valid",
        3,
        _artwork_undo_parent_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_artwork_provenance_valid",
        1,
        _artwork_provenance_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_artwork_snapshot_valid",
        1,
        _artwork_snapshot_valid,
        deterministic=True,
    )
    dbapi_connection.create_function(
        "mp3_cleaner_artwork_snapshot_matches_event",
        2,
        _artwork_snapshot_matches_event,
        deterministic=True,
    )


def _sqlite_timing_started(
    _connection: object,
    _cursor: object,
    _statement: object,
    _parameters: object,
    context: Any,
    _executemany: object,
) -> None:
    if context is not None and phase_timing.current_timing() is not None:
        with suppress(AttributeError):
            context.mp3_cleaner_started = time.perf_counter()


def _sqlite_timing_finished(
    _connection: object,
    _cursor: object,
    _statement: object,
    _parameters: object,
    context: Any,
    _executemany: object,
) -> None:
    started = getattr(context, "mp3_cleaner_started", None)
    if isinstance(started, float):
        phase_timing.add_sqlite(time.perf_counter() - started)


def create_database(database_path: Path | str, *, foreign_key_check: bool = False) -> Engine:
    """Create a SQLite engine, initialize schema, and enable WAL for file databases.

    ``foreign_key_check`` (0.7.69) validates every foreign key of the whole database even when
    no migration is pending (``upgrade_database_to_head``); otherwise the check runs once, only
    after a migration was applied.
    """
    path_text = str(database_path)
    explicit_url = isinstance(database_path, str) and path_text.startswith("sqlite")
    url = path_text if explicit_url else f"sqlite:///{path_text}"
    # 0.7.95: the process's SQLite library is chosen once, before its first
    # connection, from the choice saved beside the database (db/sqlite_library).
    sqlite_library.activate(sqlite_library.folder_of_database(url))
    module = sqlite_library.dbapi()
    # SQLAlchemy 2.1 URL-decodes database names in strings. A literal filename must
    # reach SQLite unchanged, including any percent escapes in a folder or basename.
    engine = create_engine(
        url if explicit_url else URL.create("sqlite", database=path_text),
        future=True,
        module=module,
        connect_args={
            "factory": sqlite_library.connection_factory(module),
            "check_same_thread": False,
            # Match the per-connection PRAGMA below. Full Auto intentionally overlaps the
            # next provider-preparation wave with ordered Apply work, so a preparation commit
            # can briefly own SQLite's single writer slot. Queue that independent writer for
            # the bounded production window instead of turning normal serialization into a
            # per-track OperationalError.
            "timeout": _SQLITE_BUSY_TIMEOUT_MILLISECONDS / 1_000,
        },
    )

    if engine.dialect.name == "sqlite":
        from beatneat.db.rehearsal import refuse_writes_outside_rehearsal
        from beatneat.db.writer_lease import without_lease

        event.listen(engine, "reset", sqlite_library.reset_reads)
        # 0.7.82: a write that bypasses a running rehearsal's session factory is refused.
        event.listen(engine, "before_cursor_execute", refuse_writes_outside_rehearsal)
        # 0.9.11: a file step after a write without a lease belongs to no writer's role.
        without_lease(engine)
        # 0.7.94 (part A, F9): statement time of a timed batch (application/phase_timing).
        event.listen(engine, "before_cursor_execute", _sqlite_timing_started)
        event.listen(engine, "after_cursor_execute", _sqlite_timing_finished)

        @event.listens_for(engine, "first_connect")
        def _check_library_version(dbapi_connection: Any, _connection_record: object) -> None:
            # Even switching a database to WAL changes its header. Refuse a newer
            # library before the connect hook does that, without scanning its contents.
            from beatneat.application.diagnostics import newer_library

            if dbapi_connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone():
                rows = dbapi_connection.execute(
                    "SELECT version_num FROM alembic_version LIMIT 2"
                ).fetchall()
                if refused := newer_library(rows):
                    raise refused
                # Two unreleased builds used the same stamp. Never accept the earlier
                # layout as current or change its journal mode on the way out.
                if (
                    rows == [("0213_duplicate_entries",)]
                    and dbapi_connection.execute(
                        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
                        "('music_folder_moves','music_folder_move_songs','inbox_folders',"
                        "'standing_permissions','inbox_arrivals','playlist_additions',"
                        "'playlist_addition_targets','playlist_addition_songs',"
                        "'playlist_addition_results')"
                    ).fetchone()[0]
                    != 9
                ):
                    raise RuntimeError(
                        "This library is incomplete or from an unreleased version. "
                        "Open a copy from the last release."
                    )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: object) -> None:
            register_sqlite_validation_functions(dbapi_connection)
            cursor = dbapi_connection.cursor()
            if _is_file_sqlite(url):
                cursor.execute("PRAGMA journal_mode=WAL")
                # SQLite remains the sole commit serializer while read/provider preparation
                # overlaps ordered media work. Production evidence showed that five seconds was
                # too short for a few otherwise valid commits in a 5,000-track run; retain a
                # bounded wait long enough for the active transaction to finish safely.
                cursor.execute(f"PRAGMA busy_timeout={_SQLITE_BUSY_TIMEOUT_MILLISECONDS}")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    try:
        if foreign_key_check:
            upgrade_database_to_head(engine, url, foreign_key_check=True)
        else:
            upgrade_database_to_head(engine, url)
        if engine.dialect.name == "sqlite":
            from beatneat.db.trigger_health import inspect_startup_triggers

            inspect_startup_triggers(engine)
    except BaseException:
        with suppress(Exception):
            engine.dispose()
        raise
    return engine


class LibrarySession(Session):
    """Finish ORM results too, including any rows buffered above the driver cursor."""

    _reads: weakref.WeakSet[Any] | None = None


@event.listens_for(LibrarySession, "do_orm_execute")
def _remember_orm_read(state: ORMExecuteState) -> Any:
    if not state.is_orm_statement or not (state.is_select or state.is_from_statement):
        return None
    rows = state.invoke_statement()
    session = state.session
    # A UNION of ORM selects gives the driver's own rows. They end with their cursor, and that
    # kind of result has no weak references.
    if isinstance(session, LibrarySession) and isinstance(rows, IteratorResult):
        if session._reads is None:
            session._reads = weakref.WeakSet()
        session._reads.add(rows)
    return rows


@event.listens_for(LibrarySession, "after_transaction_end")
def _finish_orm_reads(session: LibrarySession, transaction: SessionTransaction) -> None:
    if transaction.parent is None and session._reads is not None:
        reads, session._reads = session._reads, None
        for rows in reads:
            # A returned connection already finished its cursors, and a pool without spare
            # connections closed it: closing the cursor once more only logs an error.
            if rows.raw is not None and rows.raw.connection.closed:
                rows.raw = None
            rows.close()


def create_session_factory(engine: Engine) -> SessionFactory:
    """Return a typed SQLAlchemy session factory for short application transactions.

    0.7.82: its sessions join a database rehearsal of ``engine`` running in the caller's context
    (``db/rehearsal.py``: Full Auto's dry-run plan), and are ordinary sessions otherwise.
    """
    from beatneat.db.rehearsal import RehearsalAwareSessionFactory

    factory = RehearsalAwareSessionFactory(
        bind=engine, class_=LibrarySession, expire_on_commit=False, future=True
    )
    with _FACTORIES_LOCK:
        _FACTORIES.add(factory)
    return factory


def session_factories() -> tuple[SessionFactory, ...]:
    """0.9.10: the session factories this process has in use, one for each engine."""

    with _FACTORIES_LOCK:
        return tuple({id(factory.kw.get("bind")): factory for factory in _FACTORIES}.values())


def database_path_of(session_factory: SessionFactory) -> Path | None:
    """The SQLite file ``session_factory`` opens, resolved; ``None`` for an in-memory database."""

    bind = session_factory.kw.get("bind")
    url = getattr(bind, "url", None)
    database = getattr(url, "database", None)
    if not isinstance(database, str) or database in {"", ":memory:"}:
        return None
    return resolved_database_path(Path(database))


def resolved_database_path(path: Path) -> Path:
    """``path`` resolved. Nearly every request asks for it, and Python keeps the interpreter while
    Windows closes the file it looked at: right after a change of 300,000 songs that took 0.1 s
    each time, and the window stood still (0.9.13). So a full path is looked up once."""

    return _resolved(path) if path.is_absolute() else path.resolve()


@lru_cache(maxsize=64)
def _resolved(path: Path) -> Path:
    return path.resolve()


def sqlite_journal_mode(engine: Engine) -> str:
    """Return the active SQLite journal mode for verification and diagnostics."""
    with engine.connect() as connection:
        return str(connection.execute(text("PRAGMA journal_mode")).scalar_one()).lower()


def upgrade_database_to_head(engine: Engine, url: str, *, foreign_key_check: bool = False) -> bool:
    """Run packaged Alembic migrations to the latest schema revision; ``True`` when one ran.

    0.7.69: every start ran a whole-database ``PRAGMA foreign_key_check`` twice, in the Alembic
    environment and here, even with no migration pending (production 0.7.68: 29 s each warm on a
    12 GB database, most of a 190 s open). Now an up-to-date SQLite database is opened without
    running the migration chain or suspending its foreign keys, and after a migration the check
    runs once, here (the Alembic environment leaves it to this caller). ``foreign_key_check``
    runs it on an up-to-date database too (read-only); a violation raises as before.

    0.8.35 (part QB): a revision that leaves foreign keys intact or checks its own changes says so
    (``FOREIGN_KEY_CHECK_AFTER = False``, 0092); when every revision a start applies says so,
    the check after them is skipped (46 s warm, up to 2.4 min, on production's 11.45 GB).

    0.8.36 (part JX): a revision that changes a table's indexes or the keys they hold names the
    table (``ANALYZE_AFTER``, 0096); after the upgrade those tables' query-planner statistics are
    refreshed, bounded (:func:`refresh_statistics`), so the planner never plans with statistics
    that describe the indexes as they were before.
    """
    migrations_path = resources.files("beatneat.db.migrations")
    config = Config()
    config.set_main_option("script_location", str(migrations_path))
    # ConfigParser treats percent signs in paths and rendered URLs as interpolation.
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

    with ExitStack() as stack:
        with startup_step(StartupStep.DATABASE):
            connection = stack.enter_context(engine.connect())
        config.attributes["connection"] = connection
        if connection.dialect.name != "sqlite":
            with startup_step(StartupStep.MIGRATIONS):
                command.upgrade(config, "head")
            return True

        with startup_step(StartupStep.MIGRATIONS) as progress:
            pending = _migration_pending(connection, config)
            if pending:
                _apply_database_updates(connection, config, url, foreign_key_check, progress)
            else:
                progress.skip("Database already up to date.")
        if not pending:
            _check_database_foreign_keys(connection, required=foreign_key_check)
        return pending


def _apply_database_updates(
    connection: Any, config: Config, url: str, foreign_key_check: bool, progress: StartupSpan
) -> None:
    # The stored revision was only read. Never upgrade under another live writer.
    _refuse_upgrade_under_live_writer(connection, config, url)
    config.attributes["foreign_key_check"] = "caller"
    check_after = foreign_key_check or _pending_revisions_need_foreign_key_check(connection, config)
    analyze_after = _pending_revisions_analyze_tables(connection, config)
    if progress.observed:
        _observe_migration_versions(connection, config, progress)
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    connection.commit()
    if connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 0:
        raise RuntimeError("SQLite foreign-key enforcement could not be suspended for migration.")
    connection.commit()
    try:
        _upgrade_past_leftovers(connection, config, sqlite_library.file_of_database(url))
        connection.commit()
        _check_database_foreign_keys(connection, required=check_after, after_migration=True)
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        if connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() != 1:
            raise RuntimeError("SQLite foreign-key enforcement could not be restored.")
        connection.commit()
    if analyze_after:
        refresh_statistics(connection, analyze_after)


def _upgrade_past_leftovers(connection: Any, config: Config, database: Path | None) -> None:
    """Upgrade to the newest revision, also a library that an earlier version left in the middle
    of one (0.9.10, ``db/interrupted_upgrade``). Costs nothing until a revision meets its own parts.

    Two programs may upgrade the same library at once. Each revision is applied by one of them. The
    other fails on it, changes nothing and goes on after it.
    """

    from alembic.runtime.migration import MigrationContext
    from alembic.util import CommandError

    met: set[str] = set()
    while True:
        try:
            command.upgrade(config, "head")
            return
        except (OperationalError, CommandError) as error:
            connection.rollback()
            if isinstance(error, OperationalError) and not already_there(error):
                raise
            stamp = MigrationContext.configure(connection).get_current_revision()
            connection.commit()
            if stamp is None or (stamp in met and isinstance(error, CommandError)):
                raise
            if stamp in met:  # It is not something that this revision makes.
                raise InterruptedUpgradeError(None) from error
            met.add(stamp)
            if isinstance(error, CommandError):
                continue
            scripts = config.get_main_option("script_location") or ""
            leftovers = Leftovers(scripts, stamp, database, error)
            config.attributes["take_away_leftovers"] = leftovers.take_away


def _check_database_foreign_keys(
    connection: Any, *, required: bool, after_migration: bool = False
) -> None:
    with startup_step(StartupStep.INTEGRITY) as check:
        if not required:
            check.skip("No foreign-key check was needed.")
            return
        violations = connection.exec_driver_sql("PRAGMA foreign_key_check").all()
        connection.commit()
        if violations:
            if after_migration:
                raise RuntimeError("SQLite foreign-key validation failed after migration.")
            raise RuntimeError("SQLite foreign-key validation failed.")


def _observe_migration_versions(connection: Any, config: Config, progress: StartupSpan) -> None:
    """Count the packaged revisions without changing the migration's authority."""
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from alembic.script.revision import RevisionError
    from alembic.util import CommandError

    try:
        current = MigrationContext.configure(connection).get_current_heads()
    finally:
        connection.commit()
    try:
        script = ScriptDirectory.from_config(config)
        total = sum(1 for _ in script.iterate_revisions("heads", current or "base"))
    except (RevisionError, CommandError):
        return  # Let the actual migration report an unknown or unsuitable revision.
    completed = 0
    progress.count(completed, total)

    def applied(**_details: Any) -> None:
        nonlocal completed
        completed += 1
        progress.progress(completed, total, "")

    config.attributes["startup_version_applied"] = applied
    config.attributes["startup_migration_detail"] = progress.describe


def _migration_pending(connection: Any, config: Config) -> bool:
    """Whether the stored revision differs from the packaged head(s) (read-only)."""

    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    heads = set(ScriptDirectory.from_config(config).get_heads())
    try:
        current = set(MigrationContext.configure(connection).get_current_heads())
    finally:
        connection.commit()
    return current != heads


def _refuse_upgrade_under_live_writer(connection: Connection, config: Config, url: str) -> None:
    """Refuse a due schema upgrade while another live process holds the writer lease (0.8.37).

    Read the lease on the migration connection before leaving the read transaction. A new
    database, one without a lease table, a stale lease, a holder whose process on this computer
    is gone, and this process's own lease never refuse. Raises ``MigrationRefusedError`` naming
    the holder and both revisions.
    """

    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    from beatneat.db.writer_lease import MigrationRefusedError, live_other_holder

    if sqlite_library.file_of_database(url) is None:
        return
    try:
        holder = live_other_holder(connection)
        if holder is None:
            return
        stored = MigrationContext.configure(connection).get_current_heads()
    finally:
        connection.commit()
    heads = ScriptDirectory.from_config(config).get_heads()
    raise MigrationRefusedError(
        holder,
        stored=", ".join(sorted(stored)) or "no revision",
        head=", ".join(sorted(heads)),
    )


def _pending_revisions_need_foreign_key_check(connection: Any, config: Config) -> bool:
    """Whether a revision about to be applied needs the global foreign-key check (0.8.35).

    True unless the database is at one revision and every revision after it declares
    ``FOREIGN_KEY_CHECK_AFTER = False`` (a new database, or any doubt, is checked)."""

    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    try:
        current = MigrationContext.configure(connection).get_current_heads()
    finally:
        connection.commit()
    if len(current) != 1:
        return True
    try:
        pending = list(ScriptDirectory.from_config(config).iterate_revisions("heads", current[0]))
    except Exception:  # an unknown stored revision: the upgrade itself reports it
        return True
    return not pending or any(
        getattr(revision.module, "FOREIGN_KEY_CHECK_AFTER", True) is not False
        for revision in pending
    )


def _pending_revisions_analyze_tables(connection: Any, config: Config) -> tuple[str, ...]:
    """The tables the revisions about to be applied name in ``ANALYZE_AFTER`` (0.8.36).

    None for a new database (no revision stored: it has no statistics to correct, and the API
    server's first start gathers them) or when the pending revisions cannot be listed."""

    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory

    try:
        current = MigrationContext.configure(connection).get_current_heads()
    finally:
        connection.commit()
    if len(current) != 1:
        return ()
    try:
        pending = list(ScriptDirectory.from_config(config).iterate_revisions("heads", current[0]))
    except Exception:  # an unknown stored revision: the upgrade itself reports it
        return ()
    tables: dict[str, None] = {}
    for revision in reversed(pending):
        for table in getattr(revision.module, "ANALYZE_AFTER", ()):
            tables[str(table)] = None
    return tuple(tables)


def refresh_statistics(connection: Any, tables: tuple[str, ...]) -> dict[str, Any]:
    """Refresh ``tables``' query-planner statistics with a bounded ``ANALYZE`` (0.8.36, part JX).

    Only a database that keeps statistics (``sqlite_stat1``) is analysed: one without them is
    planned with SQLite's defaults until the API server's first start gathers them all
    (``AutomationService.optimize_database``), and statistics for a few tables only would keep
    that first ANALYZE from running. Each index is sampled (``PRAGMA analysis_limit``), not read
    whole: production's two journals (1.69 million events) took well under a second. A failure
    (a busy or read-only database) is logged and reported, never raised: statistics are an
    optimisation."""

    started = time.monotonic()
    document: dict[str, Any] = {"tables": list(tables)}
    try:
        if any(not _TABLE_NAME.fullmatch(table) for table in tables):
            raise ValueError("A table to analyse has an unexpected name.")
        has_statistics = (
            connection.exec_driver_sql(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
            ).first()
            is not None
        )
        connection.commit()
        if not has_statistics:
            document["status"] = "skipped"
        else:
            previous = int(connection.exec_driver_sql("PRAGMA analysis_limit").scalar_one())
            connection.exec_driver_sql(f"PRAGMA analysis_limit={ANALYSIS_LIMIT}")
            try:
                for table in tables:
                    connection.exec_driver_sql(f'ANALYZE "{table}"')
                connection.commit()
            finally:
                connection.exec_driver_sql(f"PRAGMA analysis_limit={previous}")
                connection.commit()
            document["status"] = "completed"
    except Exception as error:  # statistics are an optimisation, never a failure
        with suppress(Exception):
            connection.rollback()
        document.update(status="failed", error=f"{type(error).__name__}: {error}"[:300])
    document["seconds"] = round(time.monotonic() - started, 3)
    _LOG.info("Query-planner statistics after the migration: %s", document)
    return document


@contextmanager
def managed_session(session_factory: SessionFactory) -> Iterator[Session]:
    """Yield a session and commit or roll back exactly once."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _is_file_sqlite(url: str | URL) -> bool:
    return str(url).startswith("sqlite:///") and str(url) != "sqlite:///:memory:"
