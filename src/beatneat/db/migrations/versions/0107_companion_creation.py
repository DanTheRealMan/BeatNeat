"""Keep exact creation and Undo evidence for files that accompany media."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0107_companion_creation"
down_revision = "0106_acoustid_contribution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# This append-only journal creates no declared foreign keys.
FOREIGN_KEY_CHECK_AFTER = False

_PHASES = (
    "'INTENT_RECORDED','PREPARED','PUBLISHED','COMMITTED','ABORTED',"
    "'UNDO_INTENT','UNDO_ABORTED','UNDONE','RECOVERY_REQUIRED'"
)
_GUARD = """
CREATE TRIGGER companion_creation_events_insert_guard
BEFORE INSERT ON companion_creation_events
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NEW.event_index = 1 AND NEW.event_type != 'INTENT_RECORDED'
        THEN RAISE(ABORT, 'companion creation requires durable intent') END;
    SELECT CASE WHEN NEW.event_type IN ('PREPARED','PUBLISHED')
        AND NOT COALESCE((
            json_type(NEW.details_document, '$.device') = 'integer'
            AND json_type(NEW.details_document, '$.inode') = 'integer'
        ), 0)
        THEN RAISE(ABORT, 'companion publication requires exact file object proof') END;
    SELECT CASE WHEN NEW.event_type = 'UNDO_INTENT'
        AND NOT COALESCE((
            length(json_extract(NEW.details_document, '$.parent_undo')) = 32
            AND json_extract(NEW.details_document, '$.parent_undo') NOT GLOB '*[^0-9a-f]*'
        ), 0)
        THEN RAISE(ABORT, 'companion Undo requires its exact parent operation') END;
    SELECT CASE WHEN NEW.event_index = 1
        AND json_extract(NEW.plan_document, '$.kind') = 'lyrics'
        AND NOT EXISTS (
            SELECT 1 FROM review_execution_snapshots AS snapshot
            JOIN review_decisions AS decision ON decision.id = snapshot.decision_id
            WHERE snapshot.manifest_id = json_extract(NEW.plan_document, '$.authority')
              AND snapshot.source_path = json_extract(NEW.plan_document, '$.owner')
              AND snapshot.apply_authorized = 1
              AND decision.provider = 'lrclib-lyrics'
              AND decision.origin = 'manual'
              AND decision.decision = 'approved'
        )
        THEN RAISE(ABORT, 'companion lyrics require exact manual Review authority') END;
    SELECT CASE WHEN NEW.event_index = 1
        AND json_extract(NEW.plan_document, '$.kind') != 'lyrics'
        AND NOT EXISTS (
            SELECT 1 FROM artwork_execution_snapshots AS snapshot
            WHERE snapshot.decision_id = json_extract(NEW.plan_document, '$.authority')
              AND snapshot.source_path = json_extract(NEW.plan_document, '$.owner')
              AND snapshot.apply_authorized = 1
        )
        THEN RAISE(ABORT, 'companion images require exact artwork authority') END;
    SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
        SELECT 1 FROM companion_creation_events AS previous
        WHERE previous.operation_id = NEW.operation_id
          AND previous.parent_operation_id = NEW.parent_operation_id
          AND previous.event_index = NEW.event_index - 1
          AND previous.plan_document = NEW.plan_document
          AND (
            (previous.event_type = 'INTENT_RECORDED'
             AND NEW.event_type IN ('PREPARED','ABORTED','RECOVERY_REQUIRED'))
            OR (previous.event_type = 'PREPARED'
                AND NEW.event_type IN ('PUBLISHED','ABORTED','RECOVERY_REQUIRED'))
            OR (previous.event_type = 'PUBLISHED'
                AND NEW.event_type IN ('COMMITTED','ABORTED','RECOVERY_REQUIRED'))
            OR (previous.event_type IN ('COMMITTED','UNDO_ABORTED')
                AND NEW.event_type = 'UNDO_INTENT')
            OR (previous.event_type = 'UNDO_INTENT'
                AND NEW.event_type IN ('UNDONE','UNDO_ABORTED','RECOVERY_REQUIRED'))
          )
    ) THEN RAISE(ABORT, 'companion event does not follow its immutable plan and phase') END;
END
"""


def upgrade() -> None:
    op.create_table(
        "companion_creation_events",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("parent_operation_id", sa.String(32), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(24), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("details_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_companion_creation_event"),
        sa.CheckConstraint(
            "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND length(parent_operation_id) = 32 "
            "AND parent_operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND event_index BETWEEN 1 AND 64 "
            f"AND event_type IN ({_PHASES}) "
            "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
            "AND length(plan_document) BETWEEN 2 AND 131072 "
            "AND json_valid(details_document) AND json_type(details_document) = 'object' "
            "AND length(details_document) BETWEEN 2 AND 131072 "
            "AND COALESCE(json_extract(plan_document, '$.kind') "
            "IN ('lyrics','cover_front','cover_back','cover_disc'), 0) "
            "AND coalesce(length(json_extract(plan_document, '$.plan_id')), 0) = 64",
            name="ck_companion_creation_event_shape",
        ),
    )
    op.create_index(
        "ix_companion_creation_parent", "companion_creation_events", ["parent_operation_id"]
    )
    op.create_index(
        "ix_companion_creation_type", "companion_creation_events", ["event_type", "sequence"]
    )
    op.execute(_GUARD)
    op.execute(
        "CREATE TRIGGER companion_creation_events_update_guard "
        "BEFORE UPDATE ON companion_creation_events "
        "BEGIN SELECT RAISE(ABORT, 'companion creation events are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER companion_creation_events_delete_guard "
        "BEFORE DELETE ON companion_creation_events "
        "BEGIN SELECT RAISE(ABORT, 'companion creation events are append-only'); END"
    )


def downgrade() -> None:
    remaining = op.get_bind().execute(sa.text("SELECT 1 FROM companion_creation_events LIMIT 1"))
    if remaining.first() is not None:
        raise RuntimeError("Downgrade would discard companion creation and Undo evidence.")
    op.drop_table("companion_creation_events")
