"""The Plex poster repair journal and the RIFF-wrapped MP3 repair journal (0.8.1).

Revision ID: 0081_poster_riff_repairs
Revises: 0080_unsupported_media_files

``plex_poster_repair_events`` (``db/plex_repair_journal.PLEX_POSTER_REPAIR_SPEC``): one entry per
Plex album whose poster ``plex.posters.repair.execute`` uploaded (an album can point at a
poster image Plex no longer has, HTTP 404, or have none). ``STARTED`` (with
the poster reference and the poster Plex had selected) -> ``REPAIRED`` (the new poster read back
and equal to the uploaded cover), ``UNVERIFIED`` or ``FAILED``; ``REPAIRED`` / ``UNVERIFIED`` ->
``UNDONE`` or ``UNDO_FAILED`` (``.undo`` selects the former poster again where Plex still lists
it; retryable).

``riff_mp3_repair_events`` (``db/media_repair_journal.RIFF_MP3_REPAIR_SPEC``): one entry per file
whose MPEG audio sat in a RIFF/WAVE container under an ``.mp3`` name
(``library.riff_wrapped_mp3.execute``; ffmpeg refuses such a file). ``STARTED`` (with the source's
size, time and SHA-256) -> ``STAGED`` (the plain MP3 remuxed beside it and verified) ->
``ORIGINAL_RECOVERED`` (the original moved to managed recovery, byte-verified) -> ``REPAIRED`` (the
copy promoted to the name, re-verified), or ``FAILED`` (nothing changed; after
``ORIGINAL_RECOVERED`` the original was restored). ``REPAIRED`` / an interrupted
``ORIGINAL_RECOVERED`` -> ``UNDONE`` or ``UNDO_FAILED`` (which may be retried).

Both tables are append-only (update and delete refused) and their insert guards agree with the
specs. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0081_poster_riff_repairs"
down_revision = "0080_unsupported_media_files"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"

# (table, entry column, scope column, scope chars, event types, transitions, label, index prefix)
_JOURNALS: tuple[tuple[str, str, str, int, tuple[str, ...], tuple[str, ...], str, str], ...] = (
    (
        "plex_poster_repair_events",
        "repair_id",
        "album_rating_key",
        64,
        ("STARTED", "REPAIRED", "UNVERIFIED", "FAILED", "UNDONE", "UNDO_FAILED"),
        (
            "STARTED>REPAIRED",
            "STARTED>UNVERIFIED",
            "STARTED>FAILED",
            "REPAIRED>UNDONE",
            "REPAIRED>UNDO_FAILED",
            "UNVERIFIED>UNDONE",
            "UNVERIFIED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
        "plex poster repair",
        "ix_plex_poster_repair_event",
    ),
    (
        "riff_mp3_repair_events",
        "repair_id",
        "source_path",
        4096,
        (
            "STARTED",
            "STAGED",
            "ORIGINAL_RECOVERED",
            "REPAIRED",
            "FAILED",
            "UNDONE",
            "UNDO_FAILED",
        ),
        (
            "STARTED>STAGED",
            "STARTED>FAILED",
            "STAGED>ORIGINAL_RECOVERED",
            "STAGED>FAILED",
            "ORIGINAL_RECOVERED>REPAIRED",
            "ORIGINAL_RECOVERED>FAILED",
            "ORIGINAL_RECOVERED>UNDONE",
            "ORIGINAL_RECOVERED>UNDO_FAILED",
            "REPAIRED>UNDONE",
            "REPAIRED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
        "riff mp3 repair",
        "ix_riff_mp3_repair_event",
    ),
)


def _quoted(values: Sequence[str]) -> str:
    return ",".join(f"'{value}'" for value in values)


def _guards(table: str, entry: str, scope: str, transitions: str, label: str) -> None:
    op.execute(
        f"""
        CREATE TRIGGER {table}_insert_guard
        BEFORE INSERT ON {table}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {table} WHERE {entry} = NEW.{entry}), 1)
                THEN RAISE(ABORT, '{label} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{label} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {table} previous
                WHERE previous.{entry} = NEW.{entry}
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.{scope} = NEW.{scope}
                  AND previous.event_type || '>' || NEW.event_type IN ({transitions}))
                THEN RAISE(ABORT, 'illegal {label} transition') END;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for suffix, statement in (
        ("update_guard", "BEFORE UPDATE"),
        ("delete_guard", "BEFORE DELETE"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {table}_{suffix}
            {statement} ON {table}
            BEGIN SELECT RAISE(ABORT, '{label} events are append-only'); END
            """  # nosec B608 # only fixed module literals are interpolated
        )


def upgrade() -> None:
    """Create both append-only journals with their transition guards."""

    for table, entry, scope, chars, types, transitions, label, index in _JOURNALS:
        op.create_table(
            table,
            sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(entry, sa.String(length=32), nullable=False),
            sa.Column("event_index", sa.Integer(), nullable=False),
            sa.Column("event_type", sa.String(length=24), nullable=False),
            sa.Column("run_id", sa.String(length=32), nullable=False),
            sa.Column(scope, sa.Text(), nullable=False),
            sa.Column("payload_document", sa.Text(), nullable=False),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint(
                _HEX32.format(column=entry)
                + " AND "
                + _HEX32.format(column="run_id")
                + f" AND event_type IN ({_quoted(types)}) AND event_index >= 1 AND "
                f"length({scope}) BETWEEN 1 AND {chars} AND " + _PAYLOAD_SHAPE,
                name=f"ck_{table}_shape",
            ),
            sa.UniqueConstraint(entry, "event_index", name=f"uq_{table}_index"),
        )
        op.create_index(f"{index}_entry", table, [entry, "sequence"])
        op.create_index(f"{index}_run", table, ["run_id", "sequence"])
        op.create_index(f"{index}_type", table, ["event_type", "sequence"])
        _guards(table, entry, scope, _quoted(transitions), label)


def downgrade() -> None:
    """Refuse to discard a journal Undo relies on; empty journals are dropped."""

    bind = op.get_bind()
    for table, _entry, _scope, _chars, _types, _transitions, label, _index in _JOURNALS:
        existing = bind.execute(
            sa.text(f"SELECT 1 FROM {table} LIMIT 1")  # nosec B608 # fixed table names
        ).first()
        if existing is not None:
            raise RuntimeError(
                f"The {label} journal holds entries (their Undo needs it); downgrade would "
                "discard that history."
            )
    for table, _entry, _scope, _chars, _types, _transitions, _label, index in reversed(_JOURNALS):
        for suffix in ("delete_guard", "update_guard", "insert_guard"):
            op.execute(f"DROP TRIGGER IF EXISTS {table}_{suffix}")
        for name in (f"{index}_type", f"{index}_run", f"{index}_entry"):
            op.drop_index(name, table_name=table)
        op.drop_table(table)
