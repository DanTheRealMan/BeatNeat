"""The file and artwork journals' lookups read their plain columns (0.8.36, part JX).

Revision ID: 0096_journal_lookup_columns
Revises: 0095_duplicate_swap_proposals

Since 0.8.31 (migration 0091, the compression run) every journal payload is stored compressed:
``payload_document`` is NULL and the text is in ``payload_compressed``. The JSON expression
indexes over ``payload_document`` (``ix_file_event_apply_decision`` of 0064,
``ix_file_event_committed_apply_source`` and ``ix_artwork_event_committed_apply_source`` of 0056)
therefore index NULL on every row, and every trigger or query that compared one of those
expressions read nothing through it. With statistics gathered after the compression (a full
``ANALYZE``) SQLite sees that and scans the journal instead: on production's copy (1,290,865 file
events) ``trg_file_apply_single_live_decision`` took 1.4 s, and an accepted file Apply intent
8.5 s, of which nearly all is the two decision triggers. The plain columns 0091 added
(``manifest_decision_id`` or ``review_decision_id``, ``before_size_bytes``, ``before_sha256``,
with their partial indexes) hold the same values for every row that has them; this revision makes
them the only way the journals are searched by those keys.

**What changes.**

* The lookup columns are filled for every row that lacks them (a row written before 0091 and
  never converted), each from its own payload: the text is decompressed in Python with the
  application's ``db/compressed_text.decode`` and each field is SQLite's own ``json_extract`` of
  that text, the expression the triggers compare. A value already stored must equal its payload's
  (any other aborts the migration). The append-only UPDATE guards forbid that change, so they are
  dropped for the fill and created again, byte-identical, in the same transaction.
* ``trg_file_event_lookup_columns`` and ``trg_artwork_event_lookup_columns`` (new): every event
  inserted must carry the lookup columns its payload holds. 0091's stored-payload triggers checked
  them only for a compressed payload or when one was supplied; a text payload inserted without
  them would be invisible to the column lookups, so it is now refused with the same message.
* ``trg_file_apply_single_live_decision`` compares ``prior.manifest_decision_id`` with the
  inserted payload's decision through ``ix_file_event_apply_decision_id``, named (``INDEXED BY``:
  no statistics can plan a walk of the journal, and a schema without the index refuses the insert
  instead of running slowly), and ``trg_file_apply_single_live_decision_stored`` (0091: the column
  half and the same expression half again) is dropped: it is the same rule.
  ``trg_artwork_apply_unique_decision_stored`` keeps only its column half, through
  ``uq_artwork_apply_review_decision_id`` by name. The rules are unchanged: one live or committed
  file Apply per Review decision (an aborted, rolled-back or never-promoted attempt does not
  count), one artwork Apply per artwork decision, with the same messages. Every row's column
  equals its payload's field (the fill, the stored-payload triggers since 0091 and the new
  triggers), so comparing the column is comparing the payload.
* The three lookup expression indexes are dropped (their statistics rows go with them);
  ``uq_artwork_apply_review_decision`` stays, a unique constraint that costs nothing.

The triggers of each journal are recreated from the first one that changes on, in their order (as
0092 did), so they fire in the same order as before, the new one last.

``ANALYZE_AFTER``: the start-up refreshes the two journals' statistics after this revision,
bounded (``db/engine.py``), when the database keeps statistics: production's describe the column
indexes as they were when 0091 created them (every value NULL, estimated at 1,001 rows a key).
``FOREIGN_KEY_CHECK_AFTER``: only the lookup columns of existing rows change (no foreign key, no
row added or removed), so the whole-database foreign-key check after it is skipped.

The downgrade recreates the three expression indexes and the texts the triggers had before, in
their places, and drops the two new triggers. The filled columns stay: the revision before reads
them first and checks them on every UPDATE as before.

Production's copy (11.45 GB, 1,290,865 file and 398,288 artwork events, every one already with its
columns): the upgrade 1.8 s, the refresh after it 0.4 s, 13.9 MB of index pages freed inside the
file, the downgrade 3.8 s. With every column missing (a database never compressed, simulated on
that copy) the fill took 145 s and the write-ahead log reached 2.8 GB.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

from alembic import op
from sqlalchemy.engine import Connection

from mp3_cleaner.db.compressed_text import decode as decode_document

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0096"
NAME = "journal_lookup_columns"
revision = f"{NUMBER}_{NAME}"
down_revision = "0095_duplicate_swap_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# db/engine.py: no foreign key column changes, no row is added or removed.
FOREIGN_KEY_CHECK_AFTER = False
# db/engine.py: the tables whose index statistics a start refreshes (bounded) after this revision.
ANALYZE_AFTER = ("file_transaction_events", "artwork_transaction_events")

_LOG = logging.getLogger("mp3_cleaner.db.migrations")

_FILE = "file_transaction_events"
_ARTWORK = "artwork_transaction_events"
_BATCH = 500
_FAILED_APPLY = "'ABORTED', 'ROLLED_BACK', 'RECOVERED_NOT_PROMOTED'"

# Each journal's lookup columns with the field of the payload each holds (0091's).
_LOOKUPS: dict[str, tuple[tuple[str, str], ...]] = {
    _FILE: (
        (
            "manifest_decision_id",
            "json_extract(json_extract({d}, '$.manifest_document'), '$.decision_id')",
        ),
        ("before_size_bytes", "json_extract({d}, '$.before.size_bytes')"),
        ("before_sha256", "json_extract({d}, '$.before.sha256_hex')"),
    ),
    _ARTWORK: (
        ("review_decision_id", "json_extract({d}, '$.review_decision_id')"),
        ("before_size_bytes", "json_extract({d}, '$.before.size_bytes')"),
        ("before_sha256", "json_extract({d}, '$.before.sha256')"),
    ),
}
_UPDATE_GUARDS = {
    _FILE: "file_transaction_events_update_guard",
    _ARTWORK: "artwork_transaction_event_update_guard",
}
_LOOKUP_MESSAGES = {
    _FILE: "file transaction lookup columns do not match the payload",
    _ARTWORK: "artwork transaction lookup columns do not match the payload",
}


def _document(alias: str) -> str:
    return f"COALESCE({alias}.payload_document, mp3_cleaner_document({alias}.payload_compressed))"


_NEW = _document("NEW")

# ---- the 0092 texts this revision replaces (recognized whole) --------------------------------

_FILE_SINGLE_LIVE_0092 = (
    "CREATE TRIGGER trg_file_apply_single_live_decision\n"
    "        BEFORE INSERT ON file_transaction_events\n"
    "        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN EXISTS (\n"
    "                SELECT 1\n"
    "                FROM file_transaction_events AS prior\n"
    "                WHERE prior.transaction_kind = 'file_apply'\n"
    "                  AND prior.operation_id != NEW.operation_id\n"
    "                  AND json_extract(\n"
    "                      json_extract(prior.payload_document, '$.manifest_document'),\n"
    "                      '$.decision_id'\n"
    "                  ) = json_extract(\n"
    "                      json_extract(NEW.payload_document, '$.manifest_document'),\n"
    "                      '$.decision_id'\n"
    "                  )\n"
    "                  AND prior.event_index = (\n"
    "                      SELECT MAX(latest.event_index)\n"
    "                      FROM file_transaction_events AS latest\n"
    "                      WHERE latest.operation_id = prior.operation_id\n"
    "                  )\n"
    "                  AND prior.event_type NOT IN (\n"
    "                      'ABORTED', 'ROLLED_BACK', 'RECOVERED_NOT_PROMOTED'\n"
    "                  )\n"
    "            ) THEN RAISE(ABORT, 'Review decision already has a live or committed file "
    "Apply') END;\n"
    "        END"
)
_FILE_DECISION_0091 = (
    "json_extract(json_extract(COALESCE(NEW.payload_document, "
    "mp3_cleaner_document(NEW.payload_compressed)), '$.manifest_document'), '$.decision_id')"
)
_FILE_SINGLE_LIVE_STORED_0092 = (
    "CREATE TRIGGER trg_file_apply_single_live_decision_stored\n"  # nosec B608 # fixed SQL text
    "        BEFORE INSERT ON file_transaction_events\n"
    "        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1\n"
    "         AND json_valid(COALESCE(NEW.payload_document,\n"
    "                                 mp3_cleaner_document(NEW.payload_compressed)))\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN EXISTS (\n"
    "                SELECT 1 FROM file_transaction_events AS prior\n"
    "                WHERE prior.transaction_kind = 'file_apply'\n"
    "                  AND prior.operation_id != NEW.operation_id\n"
    f"                  AND prior.manifest_decision_id = {_FILE_DECISION_0091}\n"
    "                  AND prior.event_index = (\n"
    "                      SELECT MAX(latest.event_index) FROM file_transaction_events AS latest\n"
    "                      WHERE latest.operation_id = prior.operation_id\n"
    "                  )\n"
    "                  AND prior.event_type NOT IN ('ABORTED', 'ROLLED_BACK', "
    "'RECOVERED_NOT_PROMOTED')\n"
    "            ) OR EXISTS (\n"
    "                SELECT 1 FROM file_transaction_events AS prior\n"
    "                WHERE prior.transaction_kind = 'file_apply'\n"
    "                  AND prior.operation_id != NEW.operation_id\n"
    "                  AND json_extract(\n"
    "                      json_extract(prior.payload_document, '$.manifest_document'),\n"
    "                      '$.decision_id'\n"
    f"                  ) = {_FILE_DECISION_0091}\n"
    "                  AND prior.event_index = (\n"
    "                      SELECT MAX(latest.event_index) FROM file_transaction_events AS latest\n"
    "                      WHERE latest.operation_id = prior.operation_id\n"
    "                  )\n"
    "                  AND prior.event_type NOT IN ('ABORTED', 'ROLLED_BACK', "
    "'RECOVERED_NOT_PROMOTED')\n"
    "            ) THEN RAISE(ABORT, 'Review decision already has a live or committed file "
    "Apply') END;\n"
    "        END"
)
_ARTWORK_DECISION_0091 = (
    "json_extract(COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)), "
    "'$.review_decision_id')"
)
_ARTWORK_UNIQUE_0092 = (
    "CREATE TRIGGER trg_artwork_apply_unique_decision_stored\n"  # nosec B608 # fixed SQL text
    "        BEFORE INSERT ON artwork_transaction_events\n"
    "        WHEN NEW.transaction_kind = 'artwork_apply' AND NEW.event_index = 1\n"
    "         AND json_valid(COALESCE(NEW.payload_document,\n"
    "                                 mp3_cleaner_document(NEW.payload_compressed)))\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN EXISTS (\n"
    "                SELECT 1 FROM artwork_transaction_events AS prior\n"
    "                WHERE prior.transaction_kind = 'artwork_apply' AND prior.event_index = 1\n"
    f"                  AND prior.review_decision_id = {_ARTWORK_DECISION_0091}\n"
    "            ) OR EXISTS (\n"
    "                SELECT 1 FROM artwork_transaction_events AS prior\n"
    "                WHERE prior.transaction_kind = 'artwork_apply' AND prior.event_index = 1\n"
    "                  AND json_extract(prior.payload_document, '$.review_decision_id')\n"
    f"                      = {_ARTWORK_DECISION_0091}\n"
    "            ) THEN RAISE(ABORT, 'artwork Review decision already has an Apply') END;\n"
    "        END"
)

# ---- the texts this revision creates ---------------------------------------------------------

# The column indexes (0091) the decision triggers read, named (INDEXED BY): whatever the
# statistics say, each check is one search of its index, never a walk of the journal, and a
# schema without the index refuses the insert rather than run it slowly.
FILE_DECISION_INDEX = "ix_file_event_apply_decision_id"
ARTWORK_DECISION_INDEX = "uq_artwork_apply_review_decision_id"

FILE_SINGLE_LIVE = (
    "CREATE TRIGGER trg_file_apply_single_live_decision\n"  # nosec B608 # fixed SQL text
    "        BEFORE INSERT ON file_transaction_events\n"
    "        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1\n"
    f"         AND json_valid({_NEW})\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN EXISTS (\n"
    "                SELECT 1 FROM file_transaction_events AS prior\n"
    f"                INDEXED BY {FILE_DECISION_INDEX}\n"
    "                WHERE prior.transaction_kind = 'file_apply'\n"
    "                  AND prior.operation_id != NEW.operation_id\n"
    "                  AND prior.manifest_decision_id = json_extract(\n"
    f"                      json_extract({_NEW}, '$.manifest_document'), '$.decision_id')\n"
    "                  AND prior.event_index = (\n"
    "                      SELECT MAX(latest.event_index) FROM file_transaction_events AS latest\n"
    "                      WHERE latest.operation_id = prior.operation_id\n"
    "                  )\n"
    f"                  AND prior.event_type NOT IN ({_FAILED_APPLY})\n"
    "            ) THEN RAISE(ABORT, 'Review decision already has a live or committed file "
    "Apply') END;\n"
    "        END"
)
ARTWORK_UNIQUE = (
    "CREATE TRIGGER trg_artwork_apply_unique_decision_stored\n"  # nosec B608 # fixed SQL text
    "        BEFORE INSERT ON artwork_transaction_events\n"
    "        WHEN NEW.transaction_kind = 'artwork_apply' AND NEW.event_index = 1\n"
    f"         AND json_valid({_NEW})\n"
    "        BEGIN\n"
    "            SELECT CASE WHEN EXISTS (\n"
    "                SELECT 1 FROM artwork_transaction_events AS prior\n"
    f"                INDEXED BY {ARTWORK_DECISION_INDEX}\n"
    "                WHERE prior.transaction_kind = 'artwork_apply' AND prior.event_index = 1\n"
    "                  AND prior.review_decision_id = json_extract(\n"
    f"                      {_NEW}, '$.review_decision_id')\n"
    "            ) THEN RAISE(ABORT, 'artwork Review decision already has an Apply') END;\n"
    "        END"
)


def _lookup_trigger(table: str, name: str, when: str) -> str:
    mismatched = "\n                OR ".join(
        f"NEW.{column} IS NOT {expression.format(d=_NEW)}" for column, expression in _LOOKUPS[table]
    )
    return (
        f"CREATE TRIGGER {name}\n"
        f"        BEFORE INSERT ON {table}\n"
        "        FOR EACH ROW\n"
        f"        WHEN {when}\n"
        "        BEGIN\n"
        f"            SELECT CASE WHEN {mismatched}\n"
        f"                THEN RAISE(ABORT, '{_LOOKUP_MESSAGES[table]}') END;\n"
        "        END"
    )


# A payload the journal's CHECK (and 0091's compressed-shape trigger) refuses anyway is left to
# them: the trigger reads only a valid payload (and, for a file event, a valid manifest), so its
# json_extract never meets malformed JSON.
FILE_LOOKUP_COLUMNS = _lookup_trigger(
    _FILE,
    "trg_file_event_lookup_columns",
    f"json_valid({_NEW})\n         AND json_valid(json_extract({_NEW}, '$.manifest_document'))",
)
ARTWORK_LOOKUP_COLUMNS = _lookup_trigger(
    _ARTWORK, "trg_artwork_event_lookup_columns", f"json_valid({_NEW})"
)

# (table, trigger, its 0092 text, its text after this revision, or None: dropped).
REPLACED: tuple[tuple[str, str, str, str | None], ...] = (
    (_FILE, "trg_file_apply_single_live_decision", _FILE_SINGLE_LIVE_0092, FILE_SINGLE_LIVE),
    (_FILE, "trg_file_apply_single_live_decision_stored", _FILE_SINGLE_LIVE_STORED_0092, None),
    (_ARTWORK, "trg_artwork_apply_unique_decision_stored", _ARTWORK_UNIQUE_0092, ARTWORK_UNIQUE),
)
# (table, trigger, text): created last on the table (it fires after every other).
ADDED: tuple[tuple[str, str, str], ...] = (
    (_FILE, "trg_file_event_lookup_columns", FILE_LOOKUP_COLUMNS),
    (_ARTWORK, "trg_artwork_event_lookup_columns", ARTWORK_LOOKUP_COLUMNS),
)
# A dropped trigger's place on downgrade: right after this one (as in 0092).
_DROPPED_AFTER = {"trg_file_apply_single_live_decision_stored": "trg_file_event_stored_payload"}
# (index, table, its 0092 text): the expression indexes no lookup reads any more.
DROPPED_INDEXES: tuple[tuple[str, str, str], ...] = (
    (
        "ix_file_event_apply_decision",
        _FILE,
        "CREATE INDEX ix_file_event_apply_decision ON file_transaction_events "
        "(json_extract(json_extract(payload_document, '$.manifest_document'), '$.decision_id')) "
        "WHERE transaction_kind = 'file_apply'",
    ),
    (
        "ix_file_event_committed_apply_source",
        _FILE,
        "CREATE INDEX ix_file_event_committed_apply_source ON file_transaction_events "
        "(json_extract(payload_document, '$.before.size_bytes'), "
        "json_extract(payload_document, '$.before.sha256_hex')) "
        "WHERE transaction_kind = 'file_apply' AND event_type = 'COMMITTED'",
    ),
    (
        "ix_artwork_event_committed_apply_source",
        _ARTWORK,
        "CREATE INDEX ix_artwork_event_committed_apply_source ON artwork_transaction_events "
        "(json_extract(payload_document, '$.before.size_bytes'), "
        "json_extract(payload_document, '$.before.sha256')) "
        "WHERE transaction_kind = 'artwork_apply' AND event_type = 'COMMITTED'",
    ),
)


class JournalLookupColumnsError(RuntimeError):
    """A definition is unknown or a row did not verify; the migration is rolled back."""


# ---- helpers --------------------------------------------------------------------------------


def _object_sql(bind: Connection, kind: str, name: str) -> str | None:
    value = bind.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = ? AND name = ?", (kind, name)
    ).scalar()
    return value if isinstance(value, str) else None


def _triggers(bind: Connection, table: str) -> list[tuple[str, str]]:
    """``table``'s triggers in the order they were created (and fire)."""

    return [
        (str(name), str(sql))
        for name, sql in bind.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ? "
            "ORDER BY rowid",
            (table,),
        ).all()
    ]


def _open_transaction(bind: Connection) -> None:
    """Make sure every later step joins one transaction (a DROP TRIGGER outside one would be
    committed at once): Python's sqlite3 and pysqlite3 begin it before a data change."""

    dbapi = bind.connection.driver_connection
    if not getattr(dbapi, "in_transaction", False):
        bind.exec_driver_sql("UPDATE alembic_version SET version_num = version_num")
    if getattr(dbapi, "in_transaction", True) is not True:
        raise JournalLookupColumnsError("The migration's transaction could not be opened.")


def _recognize(bind: Connection, *, upgraded: bool) -> None:
    """Every object this revision changes has the text it expects, or nothing is written."""

    for table, name, older, newer in REPLACED:
        expected = newer if upgraded else older
        if _object_sql(bind, "trigger", name) != expected:
            state = f"after {NUMBER}" if upgraded else f"before {NUMBER}"
            raise JournalLookupColumnsError(
                f"The trigger {name} on {table} does not have the definition {state}, so the "
                "journal lookups cannot be changed. Nothing was changed. Restore the database "
                "from a backup made by MP3 Cleaner, or report the problem."
            )
    for _table, name, sql in ADDED:
        if _object_sql(bind, "trigger", name) != (sql if upgraded else None):
            raise JournalLookupColumnsError(
                f"The trigger {name} is not as this revision expects. Nothing was changed."
            )
    for name, _table, sql in DROPPED_INDEXES:
        if _object_sql(bind, "index", name) != (None if upgraded else sql):
            raise JournalLookupColumnsError(
                f"The index {name} is not as this revision expects. Nothing was changed."
            )


def _drop_tail(bind: Connection, table: str, first: str) -> list[tuple[str, str]]:
    """Drop ``table``'s triggers from ``first`` on (in order); return what was dropped."""

    triggers = _triggers(bind, table)
    names = [name for name, _sql in triggers]
    tail = triggers[names.index(first) :]
    for name, _sql in tail:
        bind.exec_driver_sql(f'DROP TRIGGER "{name}"')
    return tail


def _create_tail(
    bind: Connection, table: str, kept: list[tuple[str, str]], tail: list[tuple[str, str]]
) -> None:
    for _name, sql in tail:
        bind.exec_driver_sql(sql)
    if _triggers(bind, table) != kept + tail:
        raise JournalLookupColumnsError(
            f"The triggers of {table} did not come back in their order with the expected "
            "texts; the migration was rolled back."
        )


# ---- the fill --------------------------------------------------------------------------------


def _fill_lookup_columns(bind: Connection, table: str) -> tuple[int, int]:
    """Give every row that lacks a lookup column its payload's field; (examined, filled).

    One walk of the table in key order (a batch starts after the last key of the one before).
    The append-only UPDATE guard must be absent (the caller drops it in this transaction)."""

    lookups = _LOOKUPS[table]
    columns = ", ".join(column for column, _expression in lookups)
    missing = " OR ".join(f"{column} IS NULL" for column, _expression in lookups)
    fields = ", ".join(expression.format(d="?") for _column, expression in lookups)
    examined = filled = 0
    last = -1
    while True:
        rows = bind.exec_driver_sql(
            f"SELECT sequence, payload_document, payload_compressed, {columns} FROM {table} "  # nosec B608 # fixed table and column names
            f"WHERE sequence > ? AND ({missing}) ORDER BY sequence LIMIT ?",
            (last, _BATCH),
        ).all()
        if not rows:
            break
        for sequence, text_payload, packed, *stored in rows:
            examined += 1
            if text_payload is None and packed is None:
                raise JournalLookupColumnsError(f"The event {sequence} of {table} has no payload.")
            document = text_payload if text_payload is not None else decode_document(packed)
            try:
                wanted = list(
                    bind.exec_driver_sql(
                        f"SELECT {fields}",  # nosec B608 # fixed JSON paths
                        tuple(document for _lookup in lookups),
                    ).one()
                )
            except Exception as error:
                raise JournalLookupColumnsError(
                    f"The payload of event {sequence} of {table} cannot be read ({error}); "
                    "the migration was rolled back."
                ) from error
            if wanted == stored:
                continue
            if any(
                have is not None and have != want for have, want in zip(stored, wanted, strict=True)
            ):
                raise JournalLookupColumnsError(
                    f"A lookup column of event {sequence} of {table} disagrees with its payload; "
                    "the migration was rolled back."
                )
            assignments = ", ".join(f"{column} = ?" for column, _expression in lookups)
            changed = bind.exec_driver_sql(
                f"UPDATE {table} SET {assignments} WHERE sequence = ?",  # nosec B608 # fixed table and column names
                (*wanted, sequence),
            ).rowcount
            if changed != 1:
                raise JournalLookupColumnsError(
                    f"The lookup columns of event {sequence} of {table} could not be written."
                )
            filled += 1
        last = int(rows[-1][0])
    return examined, filled


def _verify_filled(bind: Connection, table: str) -> None:
    """No file Apply lacks its decision column (its payload always names one): the index of the
    decision lookups covers every Apply event. Read through that index alone."""

    if table != _FILE:
        return
    missing = bind.exec_driver_sql(
        "SELECT count(*) FROM file_transaction_events WHERE transaction_kind = 'file_apply' "
        "AND manifest_decision_id IS NULL"
    ).scalar()
    if missing:
        raise JournalLookupColumnsError(
            f"{missing} file Apply events have no decision column after the fill; "
            "the migration was rolled back."
        )


# ---- upgrade and downgrade ------------------------------------------------------------------


def upgrade() -> None:
    bind = op.get_bind()
    started = time.monotonic()
    _recognize(bind, upgraded=False)
    _open_transaction(bind)
    replaced = {name: newer for _table, name, _older, newer in REPLACED}
    for table in (_FILE, _ARTWORK):
        triggers = _triggers(bind, table)
        names = [name for name, _sql in triggers]
        changed = [_UPDATE_GUARDS[table]] + [
            name for owner, name, _older, _newer in REPLACED if owner == table
        ]
        first = min(names.index(name) for name in changed)
        kept = triggers[:first]
        tail = _drop_tail(bind, table, names[first])
        examined, filled = _fill_lookup_columns(bind, table)
        _verify_filled(bind, table)
        _LOG.info(
            "Migration %s: %s: %d events lacked a lookup column, %d filled",
            NUMBER,
            table,
            examined,
            filled,
        )
        rebuilt: list[tuple[str, str]] = []
        for name, sql in tail:
            if name not in replaced:
                rebuilt.append((name, sql))
            elif (newer := replaced[name]) is not None:
                rebuilt.append((name, newer))
        rebuilt += [(name, sql) for owner, name, sql in ADDED if owner == table]
        _create_tail(bind, table, kept, rebuilt)
    for name, _table, _sql in DROPPED_INDEXES:
        bind.exec_driver_sql(f'DROP INDEX "{name}"')
    _recognize(bind, upgraded=True)
    _LOG.info("Migration %s: done in %.1f s", NUMBER, time.monotonic() - started)


def downgrade() -> None:
    bind = op.get_bind()
    _recognize(bind, upgraded=True)
    _open_transaction(bind)
    for _name, _table, sql in DROPPED_INDEXES:
        bind.exec_driver_sql(sql)
    older = {name: text for _table, name, text, _newer in REPLACED}
    added = {name for _table, name, _sql in ADDED}
    for table in (_FILE, _ARTWORK):
        triggers = _triggers(bind, table)
        names = [name for name, _sql in triggers]
        first = min(
            names.index(name)
            for owner, name, _older, newer in REPLACED
            if owner == table and newer is not None
        )
        kept = triggers[:first]
        tail = _drop_tail(bind, table, names[first])
        rebuilt: list[tuple[str, str]] = []
        for name, sql in tail:
            if name in added:
                continue
            rebuilt.append((name, older.get(name, sql)))
            for dropped, predecessor in _DROPPED_AFTER.items():
                if predecessor == name and dropped in older:
                    rebuilt.append((dropped, older[dropped]))
        _create_tail(bind, table, kept, rebuilt)
    _recognize(bind, upgraded=False)
