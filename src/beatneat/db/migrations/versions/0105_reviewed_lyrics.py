"""Bind lyrics tag writes to an exact manual Review decision."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0105_reviewed_lyrics"
down_revision = "0104_lossy_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.add_column("review_decisions", sa.Column("proposed_lyrics", sa.Text()))
    op.execute(
        """
        CREATE TRIGGER review_decisions_lyrics_guard
        BEFORE INSERT ON review_decisions
        FOR EACH ROW
        WHEN (NEW.provider = 'lrclib-lyrics' OR NEW.proposed_lyrics IS NOT NULL)
            AND NOT COALESCE((
                NEW.provider = 'lrclib-lyrics'
                AND NEW.decision = 'approved'
                AND NEW.origin = 'manual'
                AND NEW.keep_current_filename = 1
                AND NEW.candidate_id GLOB 'lrclib-lyrics:*'
                AND length(NEW.provider_recording_id) BETWEEN 1 AND 19
                AND NEW.provider_recording_id NOT GLOB '*[^0-9]*'
                AND length(NEW.proposed_lyrics) BETWEEN 1 AND 20000
                AND length(trim(NEW.proposed_lyrics, char(9) || char(10) || ' ')) > 0
                AND instr(NEW.proposed_lyrics, char(0)) = 0
                AND instr(NEW.proposed_lyrics, char(13)) = 0
            ), 0)
        BEGIN
            SELECT RAISE(ABORT, 'lyrics require an exact manual Review decision');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER file_transaction_events_review_lyrics_guard
        BEFORE INSERT ON file_transaction_events
        FOR EACH ROW
        WHEN NEW.transaction_kind = 'file_apply' AND NEW.event_index = 1 AND EXISTS (
            SELECT 1 FROM review_decisions AS decision
            WHERE decision.id = NEW.manifest_decision_id
            AND decision.proposed_lyrics IS NOT json_extract(
                json_extract(
                    COALESCE(NEW.payload_document, mp3_cleaner_document(NEW.payload_compressed)),
                    '$.manifest_document'
                ),
                '$.managed_values.lyrics'
            )
        )
        BEGIN
            SELECT RAISE(ABORT, 'file Apply lyrics lack exact durable Review authority');
        END
        """
    )


def downgrade() -> None:
    remaining = op.get_bind().execute(
        sa.text("SELECT 1 FROM review_decisions WHERE proposed_lyrics IS NOT NULL LIMIT 1")
    )
    if remaining.first() is not None:
        raise RuntimeError("Downgrade would discard reviewed lyrics and their Undo authority.")
    op.execute("DROP TRIGGER file_transaction_events_review_lyrics_guard")
    op.execute("DROP TRIGGER review_decisions_lyrics_guard")
    op.drop_column("review_decisions", "proposed_lyrics")
