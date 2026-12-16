"""Keep confirmed Full Auto album move receipts and their one-use Undo claims."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0108_full_auto_album_undo"
down_revision = "0107_companion_creation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "full_auto_album_moves",
        sa.Column("group_id", sa.String(32), primary_key=True, nullable=False),
        sa.Column("run_id", sa.String(32), nullable=False),
        sa.Column("confirmation_id", sa.String(64), nullable=False),
        sa.Column("moves", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(group_id) = 32 AND group_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(run_id) = 32 AND run_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(confirmation_id) = 64 AND confirmation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(moves) BETWEEN 2 AND 8000000 AND json_valid(moves) "
            "AND json_type(moves) = 'array' AND json_array_length(moves) >= 2",
            name="ck_full_auto_album_move_shape",
        ),
    )
    op.create_table(
        "full_auto_album_undo_claims",
        sa.Column("group_id", sa.String(32), primary_key=True, nullable=False),
        sa.Column("operation_run_id", sa.String(32)),
        sa.CheckConstraint(
            "operation_run_id IS NULL OR (length(operation_run_id) = 32 "
            "AND operation_run_id NOT GLOB '*[^0-9a-f]*')",
            name="ck_full_auto_album_undo_run_id",
        ),
    )
    op.execute(
        """
        CREATE TRIGGER full_auto_album_move_members_guard
        BEFORE INSERT ON full_auto_album_moves
        FOR EACH ROW BEGIN
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM full_auto_album_moves WHERE group_id = NEW.group_id
            ) THEN RAISE(ABORT, 'album move records are append-only') END;
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM workflow_activity_events
                WHERE operation_id = NEW.run_id AND operation_kind = 'full_auto'
                  AND event_type IN ('COMPLETED','CANCELLED')
            ) THEN RAISE(ABORT, 'album group requires a finished Full Auto batch') END;
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM json_each(NEW.moves) AS member
                WHERE NOT COALESCE(
                    json_type(member.value, '$.source') = 'text'
                    AND json_type(member.value, '$.target') = 'text'
                    AND json_extract(member.value, '$.source') !=
                        json_extract(member.value, '$.target')
                    AND (
                        (json_extract(member.value, '$.kind') = 'metadata' AND EXISTS (
                            SELECT 1 FROM file_transaction_events
                            WHERE operation_id = json_extract(member.value, '$.operation_id')
                              AND transaction_kind = 'file_apply'
                              AND event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                        ))
                        OR (json_extract(member.value, '$.kind') = 'filename' AND EXISTS (
                            SELECT 1 FROM filename_rename_events
                            WHERE operation_id = json_extract(member.value, '$.operation_id')
                              AND transaction_kind = 'filename_apply' AND event_type = 'COMMITTED'
                        ))
                    ), 0)
            ) OR (
                SELECT count(DISTINCT json_extract(value, '$.operation_id'))
                FROM json_each(NEW.moves)
            ) != json_array_length(NEW.moves) THEN
                RAISE(ABORT, 'album group requires distinct committed moves') END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER full_auto_album_undo_claim_parent_guard
        BEFORE INSERT ON full_auto_album_undo_claims
        FOR EACH ROW BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM full_auto_album_moves WHERE group_id = NEW.group_id
            ) THEN RAISE(ABORT, 'album Undo requires a recorded group') END;
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM full_auto_album_undo_claims WHERE group_id = NEW.group_id
            ) THEN RAISE(ABORT, 'album Undo was already claimed') END;
            SELECT CASE WHEN NEW.operation_run_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM operation_runs
                WHERE run_id = NEW.operation_run_id
                  AND operation = 'library.full_auto.album_undo.execute'
                  AND json_extract(arguments_document, '$.group_id') = NEW.group_id
            ) THEN RAISE(ABORT, 'album Undo requires its original operation run') END;
        END
        """
    )
    for table in ("full_auto_album_moves", "full_auto_album_undo_claims"):
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_{action.lower()}_guard BEFORE {action} ON {table} "  # nosec B608 fixed table and action
                "FOR EACH ROW BEGIN SELECT RAISE(ABORT, 'album move records are append-only'); END"
            )


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT 1 FROM full_auto_album_moves LIMIT 1")):
        raise RuntimeError("The database has Full Auto album move receipts.")
    op.drop_table("full_auto_album_undo_claims")
    op.drop_table("full_auto_album_moves")
