"""The rename user-data carry journal (0.8.x, unreleased; Plex ratings and plays follow renamed
files).

Revision ID: 0088_rename_user_data_carries
Revises: 0087_candidate_why

Built on part T's 0086 while part W's 0087 was in flight; re-chained onto 0087 at the merge.

Plex indexes a renamed or moved file as a new item: a listener's rating, play count, last-played
time and skips stay only when Plex matches the new item to the same ``plex://`` guid, and its
collections and labels never follow. ``rename_user_data_events``
(``db/plex_repair_journal.RENAME_USER_DATA_SPEC``): one entry per renamed file (``source_path``,
its path before the move). ``STARTED`` (before the move, with what the old item held) ->
``MOVED`` (the successor path) or ``ABANDONED`` (the file did not move); ``MOVED`` ->
``CARRIED`` (every change read back), ``PARTIAL``, ``FAILED`` (nothing changed; a later Plex
synchronization tries it again: ``FAILED`` -> ``CARRIED``, ``PARTIAL``, ``FAILED`` or
``NOT_NEEDED``) or ``NOT_NEEDED`` (the new item already holds what the old one held: the same
guid, nothing to add); ``CARRIED`` / ``PARTIAL`` -> ``UNDONE`` or ``UNDO_FAILED`` (which may be
retried).

The table is append-only (update and delete refused) and its insert guard agrees with the spec.
The downgrade drops it while it is empty and refuses while it holds entries (their Undo needs
them), as 0079 does. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0088_rename_user_data_carries"
down_revision = "0087_candidate_why"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "rename_user_data_events"
_ENTRY = "carry_id"
_SCOPE = "source_path"
_LABEL = "rename user data carry"
_INDEX = "ix_rename_user_data_event"
_TYPES = (
    "STARTED",
    "MOVED",
    "ABANDONED",
    "CARRIED",
    "PARTIAL",
    "FAILED",
    "NOT_NEEDED",
    "UNDONE",
    "UNDO_FAILED",
)
_TRANSITIONS = (
    "STARTED>MOVED",
    "STARTED>ABANDONED",
    "MOVED>CARRIED",
    "MOVED>PARTIAL",
    "MOVED>FAILED",
    "MOVED>NOT_NEEDED",
    "FAILED>CARRIED",
    "FAILED>PARTIAL",
    "FAILED>FAILED",
    "FAILED>NOT_NEEDED",
    "CARRIED>UNDONE",
    "CARRIED>UNDO_FAILED",
    "PARTIAL>UNDONE",
    "PARTIAL>UNDO_FAILED",
    "UNDO_FAILED>UNDONE",
    "UNDO_FAILED>UNDO_FAILED",
)
_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def upgrade() -> None:
    """Create the append-only journal with its transition guards."""

    op.create_table(
        _TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(_ENTRY, sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column(_SCOPE, sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column=_ENTRY)
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_quoted(_TYPES)}) AND event_index >= 1 AND "
            f"length({_SCOPE}) BETWEEN 1 AND 4096 AND " + _PAYLOAD_SHAPE,
            name=f"ck_{_TABLE}_shape",
        ),
        sa.UniqueConstraint(_ENTRY, "event_index", name=f"uq_{_TABLE}_index"),
    )
    op.create_index(f"{_INDEX}_entry", _TABLE, [_ENTRY, "sequence"])
    op.create_index(f"{_INDEX}_run", _TABLE, ["run_id", "sequence"])
    op.create_index(f"{_INDEX}_type", _TABLE, ["event_type", "sequence"])
    op.execute(
        f"""
        CREATE TRIGGER {_TABLE}_insert_guard
        BEFORE INSERT ON {_TABLE}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {_TABLE} WHERE {_ENTRY} = NEW.{_ENTRY}), 1)
                THEN RAISE(ABORT, '{_LABEL} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{_LABEL} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {_TABLE} previous
                WHERE previous.{_ENTRY} = NEW.{_ENTRY}
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.{_SCOPE} = NEW.{_SCOPE}
                  AND previous.event_type || '>' || NEW.event_type IN ({_quoted(_TRANSITIONS)}))
                THEN RAISE(ABORT, 'illegal {_LABEL} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for suffix, statement in (
        ("update_guard", "BEFORE UPDATE"),
        ("delete_guard", "BEFORE DELETE"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {_TABLE}_{suffix}
            {statement} ON {_TABLE}
            BEGIN SELECT RAISE(ABORT, '{_LABEL} events are append-only'); END
            """  # nosec B608 # only fixed module literals are interpolated
        )


def downgrade() -> None:
    """Refuse to discard a journal Undo relies on; an empty journal is dropped."""

    bind = op.get_bind()
    existing = bind.execute(
        sa.text(f"SELECT 1 FROM {_TABLE} LIMIT 1")  # nosec B608 # a fixed table name
    ).first()
    if existing is not None:
        raise RuntimeError(
            f"The {_LABEL} journal holds entries (their Undo needs it); downgrade would discard "
            "that history."
        )
    for suffix in ("delete_guard", "update_guard", "insert_guard"):
        op.execute(f"DROP TRIGGER IF EXISTS {_TABLE}_{suffix}")
    for name in (f"{_INDEX}_type", f"{_INDEX}_run", f"{_INDEX}_entry"):
        op.drop_index(name, table_name=_TABLE)
    op.drop_table(_TABLE)
