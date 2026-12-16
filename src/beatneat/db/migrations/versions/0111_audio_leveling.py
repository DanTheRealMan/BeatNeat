"""Retain leveling measurements, one-use write previews and pending album batches."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0111_audio_leveling"
down_revision = "0110_format_conversion"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "audio_leveling_measurements",
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("operation_runs.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("source_path", sa.String(4096), primary_key=True),
        sa.Column("measurement_document", sa.Text(), nullable=False),
        sa.CheckConstraint("length(source_path) BETWEEN 1 AND 4096"),
    )
    if (
        op.get_bind()
        .exec_driver_sql("PRAGMA foreign_key_check('audio_leveling_measurements')")
        .first()
    ):
        raise RuntimeError("SQLite foreign-key validation failed for audio_leveling_measurements.")
    op.create_table(
        "audio_leveling_plans",
        sa.Column("confirmation_id", sa.String(64), primary_key=True),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Integer(), nullable=False),
        sa.Column("claimed_run", sa.String(32)),
        sa.CheckConstraint(
            "length(confirmation_id) = 64 AND confirmation_id NOT GLOB '*[^0-9a-f]*'"
        ),
        sa.CheckConstraint(
            "claimed_run IS NULL OR "
            "(length(claimed_run) = 32 AND claimed_run NOT GLOB '*[^0-9a-f]*')"
        ),
    )
    op.create_index("ix_audio_leveling_plans_age", "audio_leveling_plans", ["created_at"])
    op.execute(
        "CREATE TRIGGER audio_leveling_plan_write_guard BEFORE UPDATE ON audio_leveling_plans "
        "FOR EACH ROW WHEN OLD.confirmation_id IS NOT NEW.confirmation_id "
        "OR OLD.plan_document IS NOT NEW.plan_document OR OLD.created_at IS NOT NEW.created_at "
        "OR (OLD.claimed_run IS NOT NULL AND OLD.claimed_run IS NOT NEW.claimed_run) "
        "BEGIN SELECT RAISE(ABORT, 'Audio leveling confirmation cannot be rebound'); END"
    )
    op.create_table(
        "audio_leveling_album_batches",
        sa.Column("album_id", sa.String(32), primary_key=True),
        sa.Column("run_id", sa.String(32), nullable=False),
        sa.Column("operation_ids", sa.Text(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.CheckConstraint("length(album_id) = 32 AND album_id NOT GLOB '*[^0-9a-f]*'"),
        sa.CheckConstraint("length(run_id) = 32 AND run_id NOT GLOB '*[^0-9a-f]*'"),
        sa.CheckConstraint(
            "json_valid(operation_ids) AND json_type(operation_ids) = 'array' "
            "AND json_array_length(operation_ids) BETWEEN 2 AND 256"
        ),
        sa.CheckConstraint("state IN ('pending', 'aborting', 'complete', 'aborted')"),
    )
    op.create_index(
        "ix_audio_leveling_album_batches_state", "audio_leveling_album_batches", ["state"]
    )
    op.execute(
        """
        CREATE TRIGGER audio_leveling_album_batch_insert_guard
        BEFORE INSERT ON audio_leveling_album_batches
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.state != 'pending'
                OR json_array_length(NEW.operation_ids) !=
                    (SELECT COUNT(DISTINCT value) FROM json_each(NEW.operation_ids))
                OR EXISTS (
                    SELECT 1 FROM json_each(NEW.operation_ids) AS member
                    WHERE member.type != 'text' OR NOT EXISTS (
                        SELECT 1
                        FROM format_conversion_events AS initial
                        WHERE initial.conversion_id = member.value AND initial.event_index = 1
                          AND initial.run_id = NEW.run_id
                          AND json_extract(initial.payload_document, '$.details.write_kind')
                              IS 'audio_leveling'
                          AND (
                              SELECT latest.event_type FROM format_conversion_events AS latest
                              WHERE latest.conversion_id = member.value
                              ORDER BY latest.event_index DESC LIMIT 1
                          ) IN ('STARTED', 'STAGED')
                    ) OR EXISTS (
                        SELECT 1 FROM audio_leveling_album_batches AS other
                        CROSS JOIN json_each(other.operation_ids) AS receipt
                        WHERE other.state IN ('pending', 'aborting')
                          AND receipt.value = member.value
                    )
                )
                THEN RAISE(ABORT, 'Audio leveling album requires distinct pending receipts')
            END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER audio_leveling_album_batch_update_guard
        BEFORE UPDATE ON audio_leveling_album_batches
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NEW.album_id IS NOT OLD.album_id
                OR NEW.run_id IS NOT OLD.run_id OR NEW.operation_ids IS NOT OLD.operation_ids
                OR NOT (
                    (OLD.state = 'pending' AND NEW.state IN ('aborting', 'complete'))
                    OR (OLD.state = 'aborting' AND NEW.state = 'aborted')
                )
                OR (NEW.state = 'complete' AND EXISTS (
                    SELECT 1 FROM json_each(OLD.operation_ids) AS member
                    WHERE (
                        SELECT latest.event_type FROM format_conversion_events AS latest
                        WHERE latest.conversion_id = member.value
                        ORDER BY latest.event_index DESC LIMIT 1
                    ) IS NOT 'COMMITTED'
                ))
                OR (NEW.state = 'aborted' AND EXISTS (
                    SELECT 1 FROM json_each(OLD.operation_ids) AS member
                    WHERE (
                        SELECT latest.event_type FROM format_conversion_events AS latest
                        WHERE latest.conversion_id = member.value
                        ORDER BY latest.event_index DESC LIMIT 1
                    ) NOT IN ('FAILED', 'RECOVERY_REQUIRED', 'UNDONE')
                ))
                THEN RAISE(ABORT, 'Audio leveling album receipts and decisions are immutable')
            END;
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER audio_leveling_album_batch_delete_guard
        BEFORE DELETE ON audio_leveling_album_batches
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'Audio leveling album receipts cannot be deleted');
        END
        """
    )


def downgrade() -> None:
    pending = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM audio_leveling_album_batches "
            "WHERE state IN ('pending', 'aborting') LIMIT 1"
        )
    )
    if pending.first() is not None:
        raise RuntimeError("Finish the pending audio leveling albums before downgrading.")
    op.drop_table("audio_leveling_album_batches")
    op.execute("DROP TRIGGER audio_leveling_plan_write_guard")
    op.drop_index("ix_audio_leveling_plans_age", table_name="audio_leveling_plans")
    op.drop_table("audio_leveling_plans")
    op.drop_table("audio_leveling_measurements")
