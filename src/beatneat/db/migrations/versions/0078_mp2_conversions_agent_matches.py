"""The MP2-under-.mp3 conversion journal and the Plex agent-match fix journal (0.7.97, part B).

Revision ID: 0078_mp2_conversions_agent_matches
Revises: 0077_cleared_fields_regroup

0.7.97 part B. Built as ``0079`` for a part A ``0078`` that never came (part A has no
migration); the 0.7.97 merge renamed it ``0078`` on ``0077`` so the head's number stays the count
of revisions (78). It was never applied outside test databases.

``mp2_container_events`` (``db/media_repair_journal.MP2_CONTAINER_SPEC``): one entry per file
whose MPEG Layer II audio sat under an ``.mp3`` name (ruling dj, ``library.mp2_in_mp3.execute``).
``STARTED`` (before anything changes, with the source's size, time and SHA-256) -> ``STAGED`` (the
Layer III copy encoded and verified beside it) -> ``ORIGINAL_RECOVERED`` (the original moved to
managed recovery, byte-verified) -> ``CONVERTED`` (the copy promoted to the name, re-verified), or
``STARTED`` -> ``RENAMED`` (renamed to ``.mp2``: the fallback when it cannot be converted, or the
setting's choice), or ``FAILED`` (nothing changed; after ``ORIGINAL_RECOVERED`` the original was
restored). ``CONVERTED`` / ``RENAMED`` / an interrupted ``ORIGINAL_RECOVERED`` -> ``UNDONE`` or
``UNDO_FAILED`` (which may be retried).

``plex_agent_match_events`` (``db/plex_repair_journal.PLEX_AGENT_MATCH_SPEC``): one entry per Plex
artist whose agent match named another act of the same name
(``plex.artists.agent_mismatch.execute``): ``STARTED`` (with the guid, title and MusicBrainz id it
had) -> ``FIXED`` (unmatched or matched to the right agent entry, read back), ``UNVERIFIED`` or
``FAILED``; ``FIXED`` / ``UNVERIFIED`` -> ``UNDONE`` or ``UNDO_FAILED`` (``.undo`` matches the
artist to the guid it had again).

Both tables are append-only (update and delete refused) and their insert guards agree with the
specs. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0078_mp2_conversions_agent_matches"
down_revision = "0077_cleared_fields_regroup"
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
        "mp2_container_events",
        "conversion_id",
        "source_path",
        4096,
        (
            "STARTED",
            "STAGED",
            "ORIGINAL_RECOVERED",
            "CONVERTED",
            "RENAMED",
            "FAILED",
            "UNDONE",
            "UNDO_FAILED",
        ),
        (
            "STARTED>STAGED",
            "STARTED>RENAMED",
            "STARTED>FAILED",
            "STAGED>ORIGINAL_RECOVERED",
            "STAGED>FAILED",
            "ORIGINAL_RECOVERED>CONVERTED",
            "ORIGINAL_RECOVERED>FAILED",
            "ORIGINAL_RECOVERED>UNDONE",
            "CONVERTED>UNDONE",
            "CONVERTED>UNDO_FAILED",
            "RENAMED>UNDONE",
            "RENAMED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
        "mp2 container",
        "ix_mp2_container_event",
    ),
    (
        "plex_agent_match_events",
        "fix_id",
        "artist_rating_key",
        64,
        ("STARTED", "FIXED", "UNVERIFIED", "FAILED", "UNDONE", "UNDO_FAILED"),
        (
            "STARTED>FIXED",
            "STARTED>UNVERIFIED",
            "STARTED>FAILED",
            "FIXED>UNDONE",
            "FIXED>UNDO_FAILED",
            "UNVERIFIED>UNDONE",
            "UNVERIFIED>UNDO_FAILED",
            "UNDO_FAILED>UNDONE",
            "UNDO_FAILED>UNDO_FAILED",
        ),
        "plex agent match",
        "ix_plex_agent_match_event",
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
