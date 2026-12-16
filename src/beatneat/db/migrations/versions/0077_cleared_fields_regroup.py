"""Cleared fields, the Plex regroup journal and clips too short to fingerprint (0.7.96, part B).

Revision ID: 0077_cleared_fields_regroup
Revises: 0076_tranche_item_verification

0.7.96 part B. Built as ``0078`` on the part B branch, expecting a part A ``0077``
that never came; the merge renamed it ``0077`` (parts A and C have no migration), so the head's
number is again the count of revisions (77).

``review_decision_clears``: the fields a values decision clears (``domain/cleared_fields``: date,
genre, track, disc), one row per decision, written in the decision's transaction. Append-only;
the insert guard accepts only a sorted JSON array of distinct clearable names. The guard on
``file_transaction_events`` binds a file Apply whose manifest clears fields
(``managed_values.cleared``) to exactly the cleared fields its decision recorded, as the 0020,
0032 and 0033 guards bind the other managed values.

``plex_regroup_events``: one regroup per album the tags name whose tracks Plex kept in other
containers (``plex.regroup.execute``, the resync and a tranche's Plex step). ``STARTED`` is
written before the merge with every container's rating key, title, artist, year, guid and tracks;
``MERGED`` when ``plex.check`` afterwards finds the tracks in the album, ``UNVERIFIED`` when it
does not, ``FAILED`` when Plex refused; ``UNDONE`` / ``UNDO_FAILED`` the undo
(``plex.regroup.undo``). The transition guards agree with ``db/plex_repair_journal.REGROUP_SPEC``.

``inventory_records.fingerprint_state``: a clip under 3 seconds that an earlier fingerprint run
recorded ``failed`` with the source-bound ``unavailable`` anchor becomes ``too_short`` (Chromaprint
cannot fingerprint it; it is no failure). The downgrade turns ``too_short`` back into ``failed``.
Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0077_cleared_fields_regroup"
down_revision = "0076_tranche_item_verification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CLEARS = "review_decision_clears"
_REGROUP = "plex_regroup_events"
_REGROUP_EVENT_TYPES = "'STARTED','MERGED','UNVERIFIED','FAILED','UNDONE','UNDO_FAILED'"
_REGROUP_TRANSITIONS = (
    "'STARTED>MERGED','STARTED>UNVERIFIED','STARTED>FAILED','MERGED>UNDONE','MERGED>UNDO_FAILED',"
    "'UNVERIFIED>UNDONE','UNVERIFIED>UNDO_FAILED','UNDO_FAILED>UNDONE','UNDO_FAILED>UNDO_FAILED'"
)
_PAYLOAD_SHAPE = (
    "length(payload_document) BETWEEN 2 AND 65536 AND "
    "json_valid(payload_document) AND json_type(payload_document) = 'object' AND "
    "COALESCE(json_type(payload_document, '$.message'), '') = 'text' AND "
    "length(json_extract(payload_document, '$.message')) BETWEEN 1 AND 4096"
)
_HEX32 = "length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"
# The clearable fields' canonical documents (sorted, distinct): every non-empty subset.
_CLEARABLE = ("date", "disc", "genre", "track")
TOO_SHORT_SECONDS = 3.0


def _clear_documents() -> list[str]:
    documents: list[str] = []
    for mask in range(1, 1 << len(_CLEARABLE)):
        names = [name for index, name in enumerate(_CLEARABLE) if mask & (1 << index)]
        documents.append("[" + ",".join(f'"{name}"' for name in names) + "]")
    return documents


def _regroup_guards() -> None:
    table = _REGROUP
    label = "plex regroup"
    op.execute(
        f"""
        CREATE TRIGGER {table}_insert_guard
        BEFORE INSERT ON {table}
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.event_index != COALESCE(
                (SELECT MAX(event_index) + 1 FROM {table} WHERE regroup_id = NEW.regroup_id), 1)
                THEN RAISE(ABORT, '{label} event index is not contiguous') END;
            SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'STARTED'
                THEN RAISE(ABORT, '{label} has an invalid initial state') END;
            SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS(
                SELECT 1 FROM {table} previous
                WHERE previous.regroup_id = NEW.regroup_id
                  AND previous.event_index = NEW.event_index - 1
                  AND previous.run_id = NEW.run_id
                  AND previous.album_key = NEW.album_key
                  AND previous.event_type || '>' || NEW.event_type IN ({_REGROUP_TRANSITIONS}))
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
    """Create the clears table and its guards, the regroup journal, and mark short clips."""

    op.create_table(
        _CLEARS,
        sa.Column("decision_id", sa.String(length=36), primary_key=True),
        sa.Column("fields_document", sa.Text(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["review_decisions.id"], name="fk_review_decision_clears_decision"
        ),
    )
    allowed = ", ".join(f"'{document}'" for document in _clear_documents())
    op.execute(
        f"""
        CREATE TRIGGER {_CLEARS}_insert_guard
        BEFORE INSERT ON {_CLEARS}
        FOR EACH ROW
        WHEN NEW.fields_document NOT IN ({allowed})
        BEGIN
            SELECT RAISE(ABORT, 'review decision clears name unknown or unsorted fields');
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for suffix, statement in (
        ("update_guard", "BEFORE UPDATE"),
        ("delete_guard", "BEFORE DELETE"),
    ):
        op.execute(
            f"""
            CREATE TRIGGER {_CLEARS}_{suffix}
            {statement} ON {_CLEARS}
            BEGIN SELECT RAISE(ABORT, 'review decision clears are append-only'); END
            """  # nosec B608 # only fixed module literals are interpolated
        )
    op.execute(
        f"""
        CREATE TRIGGER file_transaction_events_review_cleared_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1
         AND json_valid(NEW.payload_document)
         AND json_extract(
            json_extract(NEW.payload_document, '$.manifest_document'),
            '$.managed_values.cleared') IS NOT NULL
         AND NOT EXISTS (
            SELECT 1 FROM {_CLEARS} AS clears
            WHERE clears.decision_id = json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'), '$.decision_id')
              AND clears.fields_document = json_extract(
                json_extract(NEW.payload_document, '$.manifest_document'),
                '$.managed_values.cleared')
         )
        BEGIN
            SELECT RAISE(ABORT, 'file Apply cleared fields lack durable Review authority');
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )

    op.create_table(
        _REGROUP,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("regroup_id", sa.String(length=32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=32), nullable=False),
        sa.Column("album_key", sa.Text(), nullable=False),
        sa.Column("payload_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            _HEX32.format(column="regroup_id")
            + " AND "
            + _HEX32.format(column="run_id")
            + f" AND event_type IN ({_REGROUP_EVENT_TYPES}) AND event_index >= 1 AND "
            "length(album_key) BETWEEN 1 AND 4096 AND " + _PAYLOAD_SHAPE,
            name="ck_plex_regroup_event_shape",
        ),
        sa.UniqueConstraint("regroup_id", "event_index", name="uq_plex_regroup_event_index"),
    )
    op.create_index("ix_plex_regroup_event_regroup", _REGROUP, ["regroup_id", "sequence"])
    op.create_index("ix_plex_regroup_event_run", _REGROUP, ["run_id", "sequence"])
    op.create_index("ix_plex_regroup_event_type", _REGROUP, ["event_type", "sequence"])
    _regroup_guards()

    op.execute(
        f"""
        UPDATE inventory_records SET fingerprint_state = 'too_short'
        WHERE fingerprint_state = 'failed'
          AND duration_seconds > 0 AND duration_seconds < {TOO_SHORT_SECONDS}
          AND current_fingerprint_id IN (
            SELECT id FROM fingerprints WHERE algorithm = 'unavailable')
        """  # nosec B608 # only fixed module literals are interpolated
    )


def downgrade() -> None:
    """Refuse to discard cleared fields or a regroup journal; mark short clips failed again."""

    bind = op.get_bind()
    for table, what in (
        (_CLEARS, "Review decisions clear fields"),
        (_REGROUP, "Plex regroups are journaled (the undo of each merge)"),
    ):
        existing = bind.execute(
            sa.text(f"SELECT 1 FROM {table} LIMIT 1")  # nosec B608 # fixed table names
        ).first()
        if existing is not None:
            raise RuntimeError(f"{what}; downgrade would discard that history.")
    op.execute(
        "UPDATE inventory_records SET fingerprint_state = 'failed' "
        "WHERE fingerprint_state = 'too_short'"
    )
    for suffix in ("delete_guard", "update_guard", "insert_guard"):
        op.execute(f"DROP TRIGGER IF EXISTS {_REGROUP}_{suffix}")
    for index in (
        "ix_plex_regroup_event_type",
        "ix_plex_regroup_event_run",
        "ix_plex_regroup_event_regroup",
    ):
        op.drop_index(index, table_name=_REGROUP)
    op.drop_table(_REGROUP)
    op.execute("DROP TRIGGER IF EXISTS file_transaction_events_review_cleared_guard")
    for suffix in ("delete_guard", "update_guard", "insert_guard"):
        op.execute(f"DROP TRIGGER IF EXISTS {_CLEARS}_{suffix}")
    op.drop_table(_CLEARS)
