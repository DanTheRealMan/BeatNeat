"""Hold exact AcoustID previews and journal each confirmed submission."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0106_acoustid_contribution"
down_revision = "0105_reviewed_lyrics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "acoustid_contribution_previews",
        sa.Column("confirmation_id", sa.String(32), primary_key=True),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("payload_digest", sa.String(64), nullable=False),
        sa.Column("decision_id", sa.String(36), nullable=False),
        sa.Column("duration_seconds", sa.Integer(), nullable=False),
        sa.Column("recording_id", sa.String(36), nullable=False),
        sa.Column("created_at_ms", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "length(confirmation_id) = 32 AND confirmation_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(plan_digest) = 64 AND plan_digest NOT GLOB '*[^0-9a-f]*' AND "
            "length(payload_digest) = 64 AND payload_digest NOT GLOB '*[^0-9a-f]*' AND "
            "length(decision_id) = 36 AND "
            "length(recording_id) = 36 AND recording_id NOT GLOB '*[^0-9a-f-]*' AND "
            "substr(recording_id, 9, 1) = '-' AND substr(recording_id, 14, 1) = '-' AND "
            "substr(recording_id, 19, 1) = '-' AND substr(recording_id, 24, 1) = '-' AND "
            "length(replace(recording_id, '-', '')) = 32 AND "
            "typeof(duration_seconds) = 'integer' AND duration_seconds BETWEEN 1 AND 2147483647 "
            "AND typeof(created_at_ms) = 'integer' AND created_at_ms >= 0",
            name="ck_acoustid_contribution_preview_shape",
        ),
    )
    op.create_index(
        "ix_acoustid_contribution_payload", "acoustid_contribution_previews", ["payload_digest"]
    )
    op.create_index(
        "ix_acoustid_contribution_preview_time",
        "acoustid_contribution_previews",
        ["created_at_ms"],
    )
    op.create_table(
        "acoustid_submission_events",
        sa.Column(
            "confirmation_id",
            sa.String(32),
            sa.ForeignKey("acoustid_contribution_previews.confirmation_id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("event", sa.String(12), primary_key=True),
        sa.Column("happened_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("submission_id", sa.BigInteger()),
        sa.CheckConstraint(
            "event IN ('intent', 'queued', 'rejected', 'unknown') AND "
            "typeof(happened_at_ms) = 'integer' AND happened_at_ms >= 0 AND "
            "((event = 'queued' AND typeof(submission_id) = 'integer' AND submission_id > 0) "
            "OR (event != 'queued' AND submission_id IS NULL))",
            name="ck_acoustid_submission_event_shape",
        ),
    )
    op.create_index(
        "ix_acoustid_submission_event_time",
        "acoustid_submission_events",
        ["event", "happened_at_ms"],
    )
    op.execute("""
        CREATE TRIGGER acoustid_contribution_preview_insert_guard
        BEFORE INSERT ON acoustid_contribution_previews
        WHEN EXISTS (
            SELECT 1 FROM acoustid_contribution_previews
            WHERE confirmation_id = NEW.confirmation_id
        )
        BEGIN SELECT RAISE(ABORT, 'AcoustID contribution previews are immutable'); END
        """)
    op.execute("""
        CREATE TRIGGER acoustid_contribution_preview_update_guard
        BEFORE UPDATE ON acoustid_contribution_previews
        BEGIN SELECT RAISE(ABORT, 'AcoustID contribution previews are immutable'); END
        """)
    op.execute("""
        CREATE TRIGGER acoustid_contribution_preview_delete_guard
        BEFORE DELETE ON acoustid_contribution_previews
        WHEN EXISTS (
            SELECT 1 FROM acoustid_submission_events
            WHERE confirmation_id = OLD.confirmation_id
        )
        BEGIN SELECT RAISE(ABORT, 'AcoustID submission history is append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER acoustid_submission_insert_guard
        BEFORE INSERT ON acoustid_submission_events
        BEGIN
            SELECT RAISE(ABORT, 'AcoustID submission history is append-only')
            WHERE EXISTS (
                SELECT 1 FROM acoustid_submission_events
                WHERE confirmation_id = NEW.confirmation_id AND event = NEW.event
            );
            SELECT RAISE(ABORT, 'AcoustID submission requires a current preview')
            WHERE NOT EXISTS (
                SELECT 1 FROM acoustid_contribution_previews
                WHERE confirmation_id = NEW.confirmation_id
                  AND created_at_ms <= NEW.happened_at_ms
                  AND (NEW.event != 'intent' OR NEW.happened_at_ms - created_at_ms <= 600000)
            );
            SELECT RAISE(ABORT, 'AcoustID submission was already attempted')
            WHERE NEW.event = 'intent'
              AND EXISTS (
                SELECT 1
                FROM acoustid_contribution_previews AS selected
                JOIN acoustid_contribution_previews AS prior
                  ON prior.payload_digest = selected.payload_digest
                JOIN acoustid_submission_events AS intent
                  ON intent.confirmation_id = prior.confirmation_id AND intent.event = 'intent'
                WHERE selected.confirmation_id = NEW.confirmation_id
                  AND NOT EXISTS (
                      SELECT 1 FROM acoustid_submission_events AS refused
                      WHERE refused.confirmation_id = prior.confirmation_id
                        AND refused.event = 'rejected'
                  )
            );
            SELECT RAISE(ABORT, 'AcoustID contributions are rate limited')
            WHERE NEW.event = 'intent'
              AND EXISTS (
                SELECT 1 FROM acoustid_submission_events
                WHERE event = 'intent' AND happened_at_ms > NEW.happened_at_ms - 350
              );
            SELECT RAISE(ABORT, 'AcoustID submission requires an unfinished intent')
            WHERE NEW.event != 'intent'
              AND (
                NOT EXISTS (
                    SELECT 1 FROM acoustid_submission_events WHERE event = 'intent'
                      AND confirmation_id = NEW.confirmation_id
                      AND happened_at_ms <= NEW.happened_at_ms
                )
                OR EXISTS (
                    SELECT 1 FROM acoustid_submission_events WHERE event != 'intent'
                      AND confirmation_id = NEW.confirmation_id
                )
              );
        END
        """)
    op.execute("""
        CREATE TRIGGER acoustid_submission_update_guard
        BEFORE UPDATE ON acoustid_submission_events
        BEGIN SELECT RAISE(ABORT, 'AcoustID submission history is append-only'); END
        """)
    op.execute("""
        CREATE TRIGGER acoustid_submission_delete_guard
        BEFORE DELETE ON acoustid_submission_events
        BEGIN SELECT RAISE(ABORT, 'AcoustID submission history is append-only'); END
        """)


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM acoustid_submission_events LIMIT 1")).first():
        raise RuntimeError("The AcoustID submission history must be preserved.")
    op.drop_table("acoustid_submission_events")
    op.drop_table("acoustid_contribution_previews")
