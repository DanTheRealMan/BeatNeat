"""Bind scoped tag edits to explicitly confirmed, transaction-only Review authority."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0116_tag_editor_authority"
down_revision = "0115_checkup_ranges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.execute(
        """
        CREATE TRIGGER review_execution_snapshots_tag_editor_guard
        BEFORE INSERT ON review_execution_snapshots
        FOR EACH ROW
        WHEN EXISTS (
            SELECT 1 FROM review_decisions AS decision
            WHERE decision.id = NEW.decision_id
              AND NOT (
                (
                  decision.provider <> 'tag-editor'
                  AND json_type(
                    mp3_cleaner_document(NEW.manifest_document),
                    '$.managed_values.tag_patch'
                  ) IS NULL
                ) OR (
                  decision.provider = 'tag-editor'
                  AND decision.decision = 'approved'
                  AND decision.origin = 'manual'
                  AND decision.keep_current_filename = 1
                  AND decision.candidate_id = 'tag-editor:' || NEW.decision_id
                  AND decision.provider_recording_id IS NEW.manifest_id
                  AND NEW.apply_authorized = 1
                  AND NEW.source_removal_authorized = 0
                  AND COALESCE(json_type(
                    mp3_cleaner_document(NEW.manifest_document),
                    '$.managed_values.tag_patch'
                  ) = 'object', 0)
                )
              )
        )
        BEGIN
            SELECT RAISE(ABORT, 'tag edits require their exact manual Review manifest');
        END
        """
    )


def downgrade() -> None:
    remaining = op.get_bind().execute(
        sa.text("SELECT 1 FROM review_decisions WHERE provider = 'tag-editor' LIMIT 1")
    )
    if remaining.first() is not None:
        raise RuntimeError("Downgrade would discard the authority of a confirmed tag edit.")
    op.execute("DROP TRIGGER review_execution_snapshots_tag_editor_guard")
