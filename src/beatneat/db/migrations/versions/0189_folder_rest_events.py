"""Keep what moved along when a whole album got a new folder: scans, logs, playlists (0.9.2).

One operation belongs to one write of the album's last song, or to one Rename. Its first event is
recorded before the songs move and lists every file, so a crash in between can be finished or
closed at the next start, and Undo knows what to bring back. Nothing that exists changes.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0189_folder_rest_events"
down_revision = "0188_audio_trim_findings"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "folder_rest_events"
_LIMIT = 1_048_576


def _operation(column: str) -> str:
    return (
        f"typeof({column}) = 'text' AND length({column}) = 32 AND {column} NOT GLOB '*[^0-9a-f]*'"
    )


def _document(column: str) -> str:
    return (
        f"typeof({column}) = 'text' AND length({column}) BETWEEN 2 AND {_LIMIT} "
        f"AND json_valid({column}) AND json_type({column}) = 'object'"
    )


# What may follow what. No file moves before MOVING is recorded. A song's failed Undo lets the files
# follow the songs once more.
_FOLLOWS = """
    (NEW.phase = 'PLANNED' AND prior.phase IN ('UNDO_PLANNED','UNDONE'))
    OR (NEW.phase = 'MOVING' AND prior.phase IN ('PLANNED','MOVING','PLAYLISTS'))
    OR (NEW.phase = 'PLAYLISTS' AND prior.phase IN ('MOVING','PLAYLISTS'))
    OR (NEW.phase = 'MOVED' AND prior.phase IN ('MOVING','PLAYLISTS'))
    OR (NEW.phase = 'ABANDONED' AND prior.phase = 'PLANNED')
    OR (NEW.phase = 'UNDO_PLANNED' AND prior.phase = 'MOVED')
    OR (NEW.phase = 'UNDONE' AND prior.phase = 'UNDO_PLANNED')
"""


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("parent_operation_id", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("details_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_folder_rest_event"),
        sa.CheckConstraint(
            f"{_operation('operation_id')} AND {_operation('parent_operation_id')} "
            "AND operation_id != parent_operation_id "
            "AND typeof(event_index) = 'integer' AND event_index > 0 "
            "AND typeof(occurred_at) = 'integer' AND occurred_at > 0 "
            "AND phase IN ('PLANNED','MOVING','PLAYLISTS','MOVED','KEPT','ABANDONED',"
            "'UNDO_PLANNED','UNDONE') "
            f"AND {_document('plan_document')} AND {_document('details_document')} "
            "AND (event_index = 1 OR plan_document = '{}')",
            name="ck_folder_rest_events_shape",
        ),
        sqlite_autoincrement=True,
        if_not_exists=True,
    )
    op.create_index(
        "ix_folder_rest_parent", _TABLE, ["parent_operation_id", "sequence"], if_not_exists=True
    )
    op.execute(
        f"""
        CREATE TRIGGER IF NOT EXISTS {_TABLE}_insert_guard BEFORE INSERT ON {_TABLE}
        WHEN NOT (
            (NEW.event_index = 1 AND NEW.phase IN ('PLANNED','KEPT')
                AND NOT EXISTS (
                    SELECT 1 FROM {_TABLE} AS other
                    WHERE other.parent_operation_id = NEW.parent_operation_id
                ))
            OR EXISTS (
                SELECT 1 FROM {_TABLE} AS prior
                WHERE prior.operation_id = NEW.operation_id
                  AND prior.event_index = NEW.event_index - 1
                  AND prior.parent_operation_id = NEW.parent_operation_id
                  AND ({_FOLLOWS})
            )
        )
        BEGIN SELECT RAISE(ABORT, 'The folder files event does not follow its operation'); END
        """  # nosec B608 - constants from this revision
    )
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER IF NOT EXISTS {_TABLE}_{action.lower()}_guard "
            f"BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'folder_rest_events is append-only'); END"
        )


def refuse_downgrade(bind: Connection) -> None:
    if (
        sa.inspect(bind).has_table(_TABLE)
        and bind.exec_driver_sql(f"SELECT 1 FROM {_TABLE} LIMIT 1").first()  # nosec B608
        is not None
    ):
        raise RuntimeError("Downgrade would discard what moved along with an album, and its Undo.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_index("ix_folder_rest_parent", table_name=_TABLE, if_exists=True)
    op.drop_table(_TABLE, if_exists=True)
