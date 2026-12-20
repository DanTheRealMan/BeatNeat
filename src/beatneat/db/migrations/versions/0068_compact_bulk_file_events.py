"""Compact bulk journal events: later events name their intent's identity lists (0.7.78).

Revision ID: 0068_compact_bulk_file_events
Revises: 0067_operation_runs

Every event of a bounded batch Apply or Undo repeated the batch's whole identity: up to 256
manifest digests and 256 member operation ids, about 25 KB, in each of its up to 258 events.
On production that was 0.85 GB of 0.9 GB (33,601 events, 26.7 KB each), and the insert guard
re-read every earlier event of the batch for each new one.

From this revision an event after the intent may leave out the lists that equal its intent's
and name them instead: ``"same_as_intent": ["manifest_ids", "member_operation_ids", ...]``. The
JSON stays readable (plain text, no binary encoding), the intent always carries the lists, and
``db/bulk_file_transaction_repository`` puts them back when it reads an event, so every reader
gets the same document as before. The table's shape check accepts either form; the insert guard
compares a later event's identity with its intent's and checks every named list.

The upgrade rebuilds the table and re-encodes each earlier event whose lists equal its intent's,
but only when putting the lists back reproduces the stored text byte for byte; any other event
is copied unchanged. Row ids (``sequence``) and every other column stay as they were. The
downgrade puts the lists back into every compact event (its exact earlier text for re-encoded
events) and restores the earlier check and guard.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0068_compact_bulk_file_events"
down_revision = "0067_operation_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "bulk_file_transaction_events"
_SCRATCH = "bulk_file_transaction_events_rebuild"
_COMPACT_KEY = "same_as_intent"
_IDENTITY_KEYS = ("manifest_ids", "member_operation_ids")
_READ_BATCH = 500

_COMMON_CHECK = (
    "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' AND "
    "(parent_operation_id IS NULL OR (length(parent_operation_id) = 32 AND "
    "parent_operation_id NOT GLOB '*[^0-9a-f]*')) AND "
    "transaction_kind IN ('bulk_file_apply','bulk_file_undo') AND "
    "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','COMPENSATION_INTENT',"
    "'MEMBER_ROLLED_BACK','MEMBER_UNDONE','COMMITTED','ROLLED_BACK',"
    "'RECOVERED_ROLLED_BACK','RECOVERED_COMMITTED','RECOVERY_REQUIRED') AND "
    "event_index >= 1 AND length(payload_document) BETWEEN 2 AND 131072 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "json_type(payload_document, '$.plan_id') = 'text' AND "
    "length(json_extract(payload_document, '$.plan_id')) = 64 AND "
    "json_extract(payload_document, '$.plan_id') NOT GLOB '*[^0-9a-f]*' AND "
)
_FULL_IDENTITY = (
    "json_type(payload_document, '$.manifest_ids') = 'array' AND "
    "json_array_length(payload_document, '$.manifest_ids') BETWEEN 2 AND 256 AND "
    "json_type(payload_document, '$.member_operation_ids') = 'array' AND "
    "json_array_length(payload_document, '$.member_operation_ids') = "
    "json_array_length(payload_document, '$.manifest_ids') AND "
    "json_extract(payload_document, '$.member_count') = "
    "json_array_length(payload_document, '$.manifest_ids')"
)
OLD_CHECK = _COMMON_CHECK + _FULL_IDENTITY
NEW_CHECK = (
    _COMMON_CHECK
    + "(("
    + _FULL_IDENTITY
    + " AND json_type(payload_document, '$.same_as_intent') IS NULL) OR ("
    "event_index > 1 AND json_type(payload_document, '$.same_as_intent') = 'array' AND "
    "json_type(payload_document, '$.manifest_ids') IS NULL AND "
    "json_type(payload_document, '$.member_operation_ids') IS NULL AND "
    "json_type(payload_document, '$.member_count') = 'integer' AND "
    "json_extract(payload_document, '$.member_count') BETWEEN 2 AND 256))"
)

# The identity block of the insert guard as 0026 created it (0043 changed only transitions).
OLD_IDENTITY_GUARD = """            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM bulk_file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND (previous.transaction_kind != NEW.transaction_kind
                       OR previous.parent_operation_id IS NOT NEW.parent_operation_id
                       OR json_extract(previous.payload_document, '$.plan_id')
                          IS NOT json_extract(NEW.payload_document, '$.plan_id')
                       OR json(json_extract(previous.payload_document, '$.manifest_ids'))
                          IS NOT json(json_extract(NEW.payload_document, '$.manifest_ids'))))
                THEN RAISE(ABORT, 'bulk file transaction identity changed') END;"""
NEW_IDENTITY_GUARD = """            SELECT CASE WHEN NEW.event_index > 1 AND EXISTS(
                SELECT 1 FROM bulk_file_transaction_events previous
                WHERE previous.operation_id = NEW.operation_id
                  AND (previous.transaction_kind != NEW.transaction_kind
                       OR previous.parent_operation_id IS NOT NEW.parent_operation_id
                       OR json_extract(previous.payload_document, '$.plan_id')
                          IS NOT json_extract(NEW.payload_document, '$.plan_id')
                       OR json_extract(previous.payload_document, '$.member_count')
                          IS NOT json_extract(NEW.payload_document, '$.member_count')))
                THEN RAISE(ABORT, 'bulk file transaction identity changed') END;
            SELECT CASE WHEN NEW.event_index > 1
                AND json_type(NEW.payload_document, '$.manifest_ids') IS NOT NULL
                AND NOT EXISTS(
                SELECT 1 FROM bulk_file_transaction_events intent
                WHERE intent.operation_id = NEW.operation_id AND intent.event_index = 1
                  AND json(json_extract(intent.payload_document, '$.manifest_ids'))
                      IS json(json_extract(NEW.payload_document, '$.manifest_ids')))
                THEN RAISE(ABORT, 'bulk file transaction identity changed') END;
            SELECT CASE WHEN json_type(NEW.payload_document, '$.same_as_intent') IS NOT NULL AND (
                NOT EXISTS(SELECT 1 FROM json_each(NEW.payload_document, '$.same_as_intent') named
                           WHERE named.value = 'manifest_ids')
                OR NOT EXISTS(SELECT 1 FROM json_each(NEW.payload_document, '$.same_as_intent')
                              named WHERE named.value = 'member_operation_ids')
                OR EXISTS(SELECT 1 FROM json_each(NEW.payload_document, '$.same_as_intent') named
                          WHERE named.type != 'text' OR named.value = ''
                             OR named.value GLOB '*[^a-z_]*'
                             OR named.value IN ('plan_id', 'member_count', 'same_as_intent')
                             OR json_type(NEW.payload_document, '$.' || named.value) IS NOT NULL
                             OR NOT EXISTS(
                                 SELECT 1 FROM bulk_file_transaction_events intent
                                 WHERE intent.operation_id = NEW.operation_id
                                   AND intent.event_index = 1
                                   AND json_type(intent.payload_document, '$.' || named.value)
                                       = 'array')))
                THEN RAISE(ABORT, 'bulk file compact event identity is invalid') END;"""

_COLUMNS = (
    "sequence, operation_id, event_index, parent_operation_id, transaction_kind, event_type, "
    "payload_document, occurred_at"
)


def upgrade() -> None:
    """Rebuild the table with the two-form check and re-encode the redundant lists."""

    _rebuild(check=NEW_CHECK, guard=(OLD_IDENTITY_GUARD, NEW_IDENTITY_GUARD), compact=True)


def downgrade() -> None:
    """Put every list back and restore the 0043 check and guard."""

    _rebuild(check=OLD_CHECK, guard=(NEW_IDENTITY_GUARD, OLD_IDENTITY_GUARD), compact=False)


def encode(document: dict[str, Any]) -> str:
    """The repository's canonical encoding (``bulk_file_transaction_repository``)."""

    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compact_document(document: dict[str, Any], intent: dict[str, Any]) -> dict[str, Any] | None:
    """The compact form of a later event, or None when its identity lists differ."""

    named = sorted(
        key
        for key, value in document.items()
        if isinstance(value, list)
        and key not in {"plan_id", "member_count", _COMPACT_KEY}
        and intent.get(key) == value
    )
    if not all(key in named for key in _IDENTITY_KEYS):
        return None
    compact = {key: value for key, value in document.items() if key not in named}
    compact[_COMPACT_KEY] = named
    return compact


def expanded_document(document: dict[str, Any], intent: dict[str, Any]) -> dict[str, Any]:
    """A compact event with its intent's lists back (other events unchanged)."""

    named = document.get(_COMPACT_KEY)
    if named is None:
        return document
    if not isinstance(named, list):
        raise RuntimeError("A compact bulk event names its lists invalidly.")
    expanded = {key: value for key, value in document.items() if key != _COMPACT_KEY}
    for key in named:
        if not isinstance(key, str) or key not in intent:
            raise RuntimeError("A compact bulk event names a list its intent lacks.")
        expanded[key] = intent[key]
    return expanded


def _rebuild(*, check: str, guard: tuple[str, str], compact: bool) -> None:
    connection = op.get_bind()
    triggers: dict[str, str] = {
        str(name): str(sql)
        for name, sql in connection.execute(
            sa.text(
                "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = :table"
            ),
            {"table": _TABLE},
        ).all()
    }
    insert_guard = triggers.get(f"{_TABLE}_insert_guard")
    if not insert_guard or guard[0] not in insert_guard:
        raise RuntimeError("Bulk file transaction guard has an unexpected shape.")
    rewritten_guard = insert_guard.replace(guard[0], guard[1], 1)
    other_triggers = [
        sql for name, sql in sorted(triggers.items()) if name != f"{_TABLE}_insert_guard"
    ]
    if len(other_triggers) != 2:
        raise RuntimeError("Bulk file transaction guards have an unexpected shape.")
    indexes = [
        sql
        for (sql,) in connection.execute(
            sa.text(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = :table "
                "AND sql IS NOT NULL ORDER BY name"
            ),
            {"table": _TABLE},
        ).all()
    ]
    op.execute(
        f"""
        CREATE TABLE {_SCRATCH} (
            sequence INTEGER NOT NULL,
            operation_id VARCHAR(32) NOT NULL,
            event_index INTEGER NOT NULL,
            parent_operation_id VARCHAR(32),
            transaction_kind VARCHAR(24) NOT NULL,
            event_type VARCHAR(32) NOT NULL,
            payload_document TEXT NOT NULL,
            occurred_at DATETIME NOT NULL,
            PRIMARY KEY (sequence),
            CONSTRAINT ck_bulk_file_event_identity_shape CHECK ({check}),
            CONSTRAINT uq_bulk_file_event_operation_index UNIQUE (operation_id, event_index)
        )
        """
    )
    intents: dict[str, dict[str, Any]] = {}
    last = 0
    insert = sa.text(
        f"INSERT INTO {_SCRATCH} ({_COLUMNS}) VALUES (:sequence, :operation_id, :event_index, "  # nosec B608 # fixed names
        ":parent_operation_id, :transaction_kind, :event_type, :payload_document, :occurred_at)"
    )
    while True:
        rows = connection.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM {_TABLE} WHERE sequence > :last "  # nosec B608 # fixed names
                "ORDER BY sequence LIMIT :limit"
            ),
            {"last": last, "limit": _READ_BATCH},
        ).all()
        if not rows:
            break
        copied = []
        for row in rows:
            values = dict(row._mapping)
            last = int(values["sequence"])
            text = str(values["payload_document"])
            if int(values["event_index"]) == 1:
                intents[str(values["operation_id"])] = json.loads(text)
            else:
                intent = intents.get(str(values["operation_id"]))
                values["payload_document"] = (
                    _compacted(text, intent) if compact else _expanded(text, intent)
                )
            copied.append(values)
        connection.execute(insert, copied)
    op.execute(f"DROP TABLE {_TABLE}")
    op.execute(f"ALTER TABLE {_SCRATCH} RENAME TO {_TABLE}")
    for sql in indexes:
        op.execute(sql)
    for sql in other_triggers:
        op.execute(sql)
    op.execute(rewritten_guard)


def _compacted(text: str, intent: dict[str, Any] | None) -> str:
    if intent is None:
        return text
    document = json.loads(text)
    if not isinstance(document, dict) or _COMPACT_KEY in document:
        return text
    compact = compact_document(document, intent)
    if compact is None or encode(expanded_document(compact, intent)) != text:
        return text
    return encode(compact)


def _expanded(text: str, intent: dict[str, Any] | None) -> str:
    document = json.loads(text)
    if not isinstance(document, dict) or _COMPACT_KEY not in document:
        return text
    if intent is None:
        raise RuntimeError("A compact bulk event has no intent to restore its lists from.")
    return encode(expanded_document(document, intent))
