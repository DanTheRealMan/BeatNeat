"""Every CHECK constraint in plain SQL, so plain SQLite checks the file (0.8.36, part LM).

Revision ID: 0094_plain_sql_checks
Revises: 0093_inventory_genres

Since migration 0020 (and in production since 0092) one CHECK constraint called an application
function: the file journal's ``ck_file_transaction_events_v2_identity_shape`` included
``mp3_cleaner_file_payload_valid(payload_document, transaction_kind) = 1`` (the repository's
complete payload validation: its fields, its failure and recovery records, its canonical
manifest and, for an Apply, the paths that manifest names). SQLite evaluates CHECK constraints in
``PRAGMA quick_check`` and ``integrity_check`` on a read-write connection and when ``VACUUM
INTO`` copies a table, so the sqlite3 tool, DB Browser or Python's own ``sqlite3`` without MP3
Cleaner's functions stopped with "no such function" on the file (a read-only connection skipped
every CHECK instead). No other CHECK, index or view calls an application function.

That one test cannot be written in plain SQL: a CHECK may not run a subquery (``json_each``),
and the manifest's canonical form and its paths are the repository's Python rules. So this
revision moves it, unchanged, into a trigger, and the CHECK keeps every other condition:

* the journal's text loses exactly the characters
  ``mp3_cleaner_file_payload_valid(payload_document, transaction_kind) = 1 AND `` (SQLite's
  documented procedure for a change that leaves the file format alone, as 0091 and 0092:
  https://www.sqlite.org/lang_altertable.html, section 7; ``PRAGMA table_xinfo``, ``index_list``
  and ``foreign_key_list`` must be unchanged afterwards);
* ``trg_file_event_payload_valid``, ``AFTER INSERT``, refuses a text payload the function does
  not accept (``RAISE(ABORT)`` undoes the insert, as the CHECK's failure did). It runs after the
  row passed every plain-SQL condition, the order the CHECK gave the function; a compressed
  payload was and is checked by ``trg_file_event_stored_payload`` (0091), which calls the same
  function on the decoded text.

The journal is append-only: its update guard allows only moving a payload's text into compressed
storage and back, byte-identical, so an UPDATE never brings a payload the insert did not check.
A weaker CHECK cannot refuse a row the stronger one accepted, so no row is read: the edit takes
milliseconds and no free space (production's 11.45 GB copy: see the CHANGELOG). Every row there
already passes the function (0092's quick_check proved it on all 1,290,865 events).

Afterwards ``sqlite3 inventory.sqlite3 "PRAGMA quick_check"`` (and ``integrity_check``, ``VACUUM
INTO``) works without MP3 Cleaner, read-write, and checks every CHECK constraint. Writing to the
journal still needs the application's functions (its triggers call them), as before.

Downgrade: the trigger is dropped and the CHECK gets the function back (the same procedure);
``PRAGMA quick_check`` of the journal then proves every row against it in the same transaction
(the trigger refused every row it would refuse, so none fails; one that did would roll back).

The revision's number is :data:`NUMBER` (a renumber at a merge changes that line and
``down_revision``); the tests find this revision by its name (``_plain_sql_checks``).
"""

from __future__ import annotations

import logging
import sqlite3 as _python_sqlite3
import time
from collections.abc import Sequence
from typing import Any

from alembic import op
from sqlalchemy.engine import Connection

_LOG = logging.getLogger("mp3_cleaner.db.migrations")

NUMBER = "0094"
NAME = "plain_sql_checks"
revision = f"{NUMBER}_{NAME}"
down_revision = "0093_inventory_genres"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# No row and no foreign key changes (each table's foreign_key_list is checked unchanged), so the
# start-up skips its whole-database foreign-key check after this revision (db/engine.py).
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "file_transaction_events"
FUNCTION_TEST = "mp3_cleaner_file_payload_valid(payload_document, transaction_kind) = 1 AND "
TRIGGER = "trg_file_event_payload_valid"
TRIGGER_SQL = (
    f"CREATE TRIGGER {TRIGGER}\n"
    f"        AFTER INSERT ON {TABLE}\n"
    "        FOR EACH ROW\n"
    "        WHEN NEW.payload_document IS NOT NULL\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN mp3_cleaner_file_payload_valid(NEW.payload_document,\n"
    "                                                            NEW.transaction_kind) IS NOT 1\n"
    "                THEN RAISE(ABORT, 'file transaction payload does not match its manifest')\n"
    "            END;\n"
    "        END"
)
# Before this revision every database has exactly one text: the one 0092 converges to.
_CONSTRAINT = "CONSTRAINT ck_file_transaction_events_v2_identity_shape CHECK ("


class PlainSqlChecksError(RuntimeError):
    """A definition is unknown or did not verify; the migration's transaction is rolled back."""


def plain_sql_text(sql: str) -> str:
    """The journal's CREATE text without the application function's test (exactly once)."""

    start = sql.find(_CONSTRAINT)
    if start < 0 or sql.count(FUNCTION_TEST) != 1 or sql.find(FUNCTION_TEST) < start:
        raise PlainSqlChecksError(
            f"The table {TABLE} has a definition this version does not know, so its CHECK "
            "cannot be given plain SQL. Nothing was changed. Restore the database from a backup "
            "made by MP3 Cleaner, or report the problem."
        )
    return sql.replace(FUNCTION_TEST, "", 1)


def _scalar(bind: Connection, sql: str, *parameters: Any) -> Any:
    return bind.exec_driver_sql(sql, tuple(parameters)).scalar()


def _table_sql(bind: Connection) -> str:
    sql = _scalar(bind, "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", TABLE)
    if not isinstance(sql, str):
        raise PlainSqlChecksError(f"The table {TABLE} was not found. Nothing was changed.")
    return sql


def _shape(bind: Connection) -> tuple[list[tuple[Any, ...]], ...]:
    """What a text-only edit must leave unchanged: columns, indexes and foreign keys."""

    def rows(pragma: str) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in bind.exec_driver_sql(f'PRAGMA {pragma}("{TABLE}")').all()]

    return rows("table_xinfo"), sorted(rows("index_list")), rows("foreign_key_list")


def _replace_table_text(bind: Connection, old: str, new: str) -> None:
    """Change the journal's CREATE text with SQLite's documented writable_schema procedure."""

    before = _shape(bind)
    version = int(_scalar(bind, "PRAGMA schema_version"))
    # SQLite's defensive mode refuses writable_schema. Python's sqlite3 can read and set it
    # (getconfig/setconfig); pysqlite3 has neither and, like Python's, never enables it.
    dbapi = bind.connection.driver_connection
    get_config = getattr(dbapi, "getconfig", None)
    set_config = getattr(dbapi, "setconfig", None)
    defensive_flag = getattr(_python_sqlite3, "SQLITE_DBCONFIG_DEFENSIVE", None)
    defensive = (
        bool(get_config(defensive_flag))
        if callable(get_config) and defensive_flag is not None
        else False
    )
    try:
        if defensive and callable(set_config):
            set_config(defensive_flag, False)
        bind.exec_driver_sql("PRAGMA writable_schema=ON")
        try:
            changed = bind.exec_driver_sql(
                "UPDATE sqlite_master SET sql = ? WHERE type = 'table' AND name = ? AND sql = ?",
                (new, TABLE, old),
            ).rowcount
            if changed != 1:
                raise PlainSqlChecksError(
                    f"The table text of {TABLE} did not match exactly once ({changed})."
                )
            bind.exec_driver_sql(f"PRAGMA schema_version = {version + 1}")
        finally:
            bind.exec_driver_sql("PRAGMA writable_schema=OFF")
    finally:
        if defensive and callable(set_config):
            set_config(defensive_flag, True)
    if _table_sql(bind) != new or _shape(bind) != before:
        raise PlainSqlChecksError(
            f"The table {TABLE} did not reload as expected after the schema edit; "
            "the migration was rolled back."
        )


def _trigger_sql(bind: Connection) -> str | None:
    sql = _scalar(
        bind, "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", TRIGGER
    )
    return sql if isinstance(sql, str) else None


def upgrade() -> None:
    bind = op.get_bind()
    started = time.monotonic()
    old = _table_sql(bind)
    new = plain_sql_text(old)
    if _trigger_sql(bind) is not None:
        raise PlainSqlChecksError(f"The trigger {TRIGGER} already exists. Nothing was changed.")
    # The schema edit is the first write, so the migration's transaction holds every step.
    _replace_table_text(bind, old, new)
    bind.exec_driver_sql(TRIGGER_SQL)
    if _trigger_sql(bind) != TRIGGER_SQL:
        raise PlainSqlChecksError(f"The trigger {TRIGGER} did not get its text.")
    _LOG.info(
        "Migration %s: the file journal's CHECK is plain SQL (%.3f s)",
        revision,
        time.monotonic() - started,
    )


def downgrade() -> None:
    bind = op.get_bind()
    current = _table_sql(bind)
    if FUNCTION_TEST in current or _trigger_sql(bind) != TRIGGER_SQL:
        raise PlainSqlChecksError(
            f"The table {TABLE} or the trigger {TRIGGER} was changed after {revision}; "
            "nothing was changed."
        )
    # The text 0092 gave the journal: the only one plain_sql_text() maps to ``current``.
    position = current.find("json_type(payload_document, '$.review_candidate_id') = 'text'")
    original = current[:position] + FUNCTION_TEST + current[position:]
    if position < 0 or plain_sql_text(original) != current:
        raise PlainSqlChecksError(
            f"The table {TABLE} has an unexpected CHECK; nothing was changed."
        )
    # The schema edit (an UPDATE) opens the transaction first: a DROP TRIGGER outside one would
    # be committed at once.
    _replace_table_text(bind, current, original)
    bind.exec_driver_sql(f'DROP TRIGGER "{TRIGGER}"')
    started = time.monotonic()
    rows = [str(row[0]) for row in bind.exec_driver_sql(f"PRAGMA quick_check('{TABLE}')").all()]
    _LOG.info(
        "Migration %s downgrade: quick_check of %s took %.1f s",
        revision,
        TABLE,
        time.monotonic() - started,
    )
    if rows != ["ok"]:
        raise PlainSqlChecksError(
            f"PRAGMA quick_check of {TABLE} with the function back in its CHECK did not say "
            f"ok: {'; '.join(rows[:5])}. The downgrade was rolled back."
        )
