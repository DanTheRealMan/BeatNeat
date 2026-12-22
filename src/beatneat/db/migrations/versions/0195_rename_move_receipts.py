"""Bind a whole-library move receipt to its still-open album intent."""

from alembic import op

revision = "0195_rename_move_receipts"
down_revision = "0194_move_journal"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.execute("""
        CREATE TRIGGER rename_batch_receipts_move_guard
        BEFORE INSERT ON rename_batch_receipts
        WHEN NEW.route='move' AND NOT EXISTS (
            SELECT 1 FROM rename_batch_albums a
            JOIN album_move_plans p ON p.operation_id=NEW.operation_id AND p.kind='move'
            JOIN album_move_events e ON e.operation_id=p.operation_id AND e.event_index=1
            WHERE a.preview_id=NEW.preview_id AND a.ordinal=NEW.ordinal AND e.phase='INTENT'
              AND p.plan_digest=json_extract(a.document,'$.move_digest')
              AND json_extract(p.plan_document,'$.plan')=json_extract(a.document,'$.move')
              AND NOT EXISTS (SELECT 1 FROM album_move_events later
                  WHERE later.operation_id=p.operation_id AND later.event_index>1)
        )
        BEGIN SELECT RAISE(ABORT,'The album receipt needs its approved move intent'); END
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER rename_batch_receipts_move_guard")
