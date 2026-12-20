"""Portable trigger SQL, the per-track scan indexes and the refusal memory table (0.7.94 A).

Revision ID: 0075_portable_guards_indexes
Revises: 0074_plex_repair_journals

**Portable guards.** ``0067_operation_runs`` created ``operation_runs_update_guard`` with
``RAISE(ABORT, 'an operation run cannot become <status> from ' || OLD.status)``. An expression as
RAISE's message is accepted only by SQLite 3.47 and newer: Windows' Python bundles a newer SQLite,
but the Linux CI runners' Python links Ubuntu 22.04's libsqlite3 (3.37.2), where every database
set-up failed with ``near "||": syntax error`` (every CI run since 0.7.78's migration). 0067 now
creates the trigger with one literal message per illegal transition (the same texts); this
revision drops and recreates the trigger with that SQL, so databases the old form created
converge on it. The guard's decisions are unchanged. The minimum SQLite is
``db/engine.MINIMUM_SQLITE_VERSION`` (3.37.2), and ``tests/unit/db/test_v0794_sqlite_portability``
scans every migration for syntax newer than that.

**Indexes for the per-track scans** (F3 of the group-processing analysis; EXPLAIN QUERY PLAN on
the production database found full scans costing about 0.3-1 s of SQLite per written track):

* ``ix_candidates_applied_release_group``: ``identification_candidates(release_group_id)`` for
  applied candidates (the album spelling by release group: 66 ms, 3-5 times per track);
* ``ix_inventory_artist_lower``: ``inventory_records(lower(artist))`` (``count_artist_spellings``:
  2 x 264 ms full scans);
* ``ix_review_decisions_record_sequence``: ``review_decisions(inventory_record_id, sequence)``
  (``get_latest_decision``, several times per track);
* ``ix_artwork_snapshots_source_path``: ``artwork_execution_snapshots(source_path)`` (55k rows
  scanned per album change of a file with a cover);
* ``ix_provider_aliases_alias``: ``provider_artist_aliases(provider, normalized_alias,
  provider_artist_id)`` (the reverse alias lookup scanned every MusicBrainz alias).

**The batch refusal memory as a table.** ``application/batch_planning.RefusalMemory`` kept the
standing refusals of planned runs in one app-settings document (``batch-refusal-memory-v1``, 5.3
MB in production), parsed at every plan and rewritten after every plan and every run.
``batch_refusal_memory`` holds one row per (operation, item); the upgrade copies the document's
entries (each kept exactly: code, identity, message, detail, first and last seen, count) and
removes the document. The downgrade writes the rows back into the document.

The downgrade keeps the portable trigger: it guards exactly what 0067's guard guards, and the
expression form would fail again on an older SQLite.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision = "0075_portable_guards_indexes"
down_revision = "0074_plex_repair_journals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = ("queued", "running", "paused", "completed", "failed", "cancelled", "interrupted")
_TERMINAL = ("completed", "failed", "cancelled", "interrupted")
# NEW.status -> the statuses it may follow (db/operation_run_repository.TRANSITIONS).
_FOLLOWS = {
    "queued": ("queued", "paused"),
    "running": ("queued", "running"),
    "paused": ("queued", "running", "paused"),
    "completed": ("running",),
    "failed": ("queued", "running"),
    "cancelled": ("queued", "running", "paused"),
    "interrupted": ("queued", "running"),
}


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def _operation_runs_update_guard() -> str:
    """The update guard of ``operation_runs`` with literal RAISE messages only."""

    branches: list[str] = []
    in_progress = [status for status in _STATUSES if status not in _TERMINAL]
    for status, follows in _FOLLOWS.items():
        branches.extend(
            f"WHEN NEW.status = '{status}' AND OLD.status = '{old}' THEN "
            f"RAISE(ABORT, 'an operation run cannot become {status} from {old}')"
            for old in in_progress
            if old not in follows
        )
        branches.append(
            f"WHEN NEW.status = '{status}' AND OLD.status NOT IN ({_quoted(follows)}) THEN "
            f"RAISE(ABORT, 'an operation run cannot become {status} from its status')"
        )
    transitions = "\n                ".join(branches)
    return f"""
        CREATE TRIGGER operation_runs_update_guard BEFORE UPDATE ON operation_runs
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN OLD.status IN ({_quoted(_TERMINAL)})
                THEN RAISE(ABORT, 'a finished operation run never changes') END;
            SELECT CASE WHEN NEW.run_id != OLD.run_id OR NEW.operation != OLD.operation
                OR NEW.submitted_at != OLD.submitted_at
                THEN RAISE(ABORT, 'an operation run keeps its identity') END;
            SELECT CASE
                {transitions}
            END;
        END
        """


_MEMORY_KEY = "batch-refusal-memory-v1"
_MEMORY_TABLE = "batch_refusal_memory"
# (name, table, columns, partial-index condition); the expression index is created apart.
_INDEXES: tuple[tuple[str, str, list[str], str | None], ...] = (
    (
        "ix_candidates_applied_release_group",
        "identification_candidates",
        ["release_group_id"],
        "status = 'applied'",
    ),
    (
        "ix_review_decisions_record_sequence",
        "review_decisions",
        ["inventory_record_id", "sequence"],
        None,
    ),
    ("ix_artwork_snapshots_source_path", "artwork_execution_snapshots", ["source_path"], None),
    (
        "ix_provider_aliases_alias",
        "provider_artist_aliases",
        # The identity too, so the reverse lookup reads the index alone (a covering index).
        ["provider", "normalized_alias", "provider_artist_id"],
        None,
    ),
)
_ARTIST_INDEX = "ix_inventory_artist_lower"


def _memory_rows(document: str) -> list[dict[str, Any]]:
    """The refusal memory document's entries as table rows (a malformed entry is left out, as
    ``RefusalMemory`` left it out when it read the document)."""

    try:
        parsed = json.loads(document)
    except (TypeError, ValueError):
        return []
    entries = parsed.get("entries") if isinstance(parsed, dict) else None
    if not isinstance(entries, dict):
        return []
    rows: list[dict[str, Any]] = []
    for key, entry in entries.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        operation, _, item = key.partition("\n")
        operation = str(entry.get("operation") or operation)
        item = str(entry.get("item") or item)
        last_seen = str(entry.get("last_seen") or "")
        if not operation or not item or not last_seen:
            continue
        detail = entry.get("detail")
        message = entry.get("message")
        rows.append(
            {
                "operation": operation[:128],
                "item": item,
                "code": str(entry.get("code") or "refused")[:128],
                "identity": str(entry.get("identity") or ""),
                "message": message if isinstance(message, str) and message else None,
                "detail_document": (
                    json.dumps(detail, ensure_ascii=False, separators=(",", ":"))
                    if isinstance(detail, dict) and detail
                    else None
                ),
                "first_seen": str(entry.get("first_seen") or last_seen),
                "last_seen": last_seen,
                "count": max(1, int(entry.get("count") or 1)),
            }
        )
    return rows


def upgrade() -> None:
    """Recreate the operation-run update guard with portable SQL; add the scan indexes; move the
    batch refusal memory into its table."""

    op.execute("DROP TRIGGER IF EXISTS operation_runs_update_guard")
    op.execute(_operation_runs_update_guard())
    for name, table, columns, where in _INDEXES:
        op.create_index(
            name,
            table,
            columns,
            sqlite_where=None if where is None else sa.text(where),
        )
    op.execute(f"CREATE INDEX {_ARTIST_INDEX} ON inventory_records (lower(artist))")
    op.create_table(
        _MEMORY_TABLE,
        sa.Column("operation", sa.String(length=128), nullable=False),
        sa.Column("item", sa.Text(), nullable=False),
        sa.Column("code", sa.String(length=128), nullable=False),
        sa.Column("identity", sa.Text(), nullable=False),
        sa.Column("message", sa.Text()),
        sa.Column("detail_document", sa.Text()),
        sa.Column("first_seen", sa.String(length=40), nullable=False),
        sa.Column("last_seen", sa.String(length=40), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("operation", "item"),
        sa.CheckConstraint(
            "length(operation) BETWEEN 1 AND 128 AND length(item) BETWEEN 1 AND 32767 AND "
            "length(code) BETWEEN 1 AND 128 AND length(identity) <= 512 AND "
            "(message IS NULL OR length(message) <= 4000) AND "
            "(detail_document IS NULL OR (json_valid(detail_document) AND "
            "json_type(detail_document) = 'object')) AND "
            "length(first_seen) BETWEEN 10 AND 40 AND length(last_seen) BETWEEN 10 AND 40 AND "
            "count >= 1",
            name="ck_batch_refusal_memory_shape",
        ),
    )
    op.create_index("ix_batch_refusal_memory_last_seen", _MEMORY_TABLE, ["last_seen"])
    bind = op.get_bind()
    document = bind.execute(
        sa.text("SELECT value FROM app_settings WHERE key = :key"), {"key": _MEMORY_KEY}
    ).scalar()
    if document is not None:
        rows = _memory_rows(str(document))
        if rows:
            bind.execute(
                sa.text(
                    "INSERT INTO batch_refusal_memory (operation, item, code, identity, message, "
                    "detail_document, first_seen, last_seen, count) VALUES (:operation, :item, "
                    ":code, :identity, :message, :detail_document, :first_seen, :last_seen, "
                    ":count)"
                ),
                rows,
            )
        bind.execute(sa.text("DELETE FROM app_settings WHERE key = :key"), {"key": _MEMORY_KEY})


def downgrade() -> None:
    """Write the refusal memory back into its app-settings document; drop the table and the
    indexes. The portable guard is kept (it guards exactly what 0067's guard guards)."""

    bind = op.get_bind()
    rows = (
        bind.execute(
            sa.text(
                "SELECT operation, item, code, identity, message, detail_document, first_seen, "
                f"last_seen, count FROM {_MEMORY_TABLE}"  # nosec B608 # a fixed table name
            )
        )
        .mappings()
        .all()
    )
    if rows:
        entries: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry: dict[str, Any] = {
                "operation": row["operation"],
                "item": row["item"],
                "code": row["code"],
                "identity": row["identity"],
                "message": row["message"],
                "first_seen": row["first_seen"],
                "last_seen": row["last_seen"],
                "count": int(row["count"]),
            }
            if row["detail_document"]:
                entry["detail"] = json.loads(row["detail_document"])
            entries[f"{row['operation']}\n{row['item']}"] = entry
        value = json.dumps(
            {"version": 1, "entries": entries}, ensure_ascii=False, separators=(",", ":")
        )
        bind.execute(sa.text("DELETE FROM app_settings WHERE key = :key"), {"key": _MEMORY_KEY})
        bind.execute(
            sa.text("INSERT INTO app_settings (key, value, updated_at) VALUES (:key, :value, :at)"),
            {
                "key": _MEMORY_KEY,
                "value": value,
                "at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
            },
        )
    op.drop_index("ix_batch_refusal_memory_last_seen", table_name=_MEMORY_TABLE)
    op.drop_table(_MEMORY_TABLE)
    op.execute(f"DROP INDEX IF EXISTS {_ARTIST_INDEX}")
    for name, table, _columns, _where in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
