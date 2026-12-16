"""Keep browser Apply authority separate from the operation-run and media journals.

Revision ID: 0136_browser_apply_consent
Revises: 0135_video_track_checks

0.8.62 composed it after 0.8.61's 0135_video_track_checks (it was built on
0133_recognition_attempts; its number stayed 0136, only ``down_revision`` changed).
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0136_browser_apply_consent"
down_revision = "0135_video_track_checks"
branch_labels = None
depends_on = None
# The new table is empty and no existing rows or references change.
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "browser_apply_consents",
        sa.Column(
            "run_id",
            sa.String(32),
            sa.ForeignKey("operation_runs.run_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("origin", sa.Text(), nullable=False),
        sa.Column("identity", sa.String(24), nullable=False),
        sa.Column("authorization_revision", sa.Integer(), nullable=False),
        sa.Column("settings_sha256", sa.String(64), nullable=False),
        sa.Column("plan_sha256", sa.String(64), nullable=False),
        sa.Column("records_json", sa.Text(), nullable=False),
        sa.Column("dispatched_at", sa.String(40)),
        sa.Column("continued_by", sa.String(32), unique=True),
        sa.CheckConstraint(
            "length(run_id) = 32 AND run_id NOT GLOB '*[^a-f0-9]*' "
            "AND length(origin) BETWEEN 16 AND 32 "
            "AND (origin GLOB 'http://127.0.0.1:*' OR substr(origin, 1, 13) = 'http://[::1]:') "
            "AND length(identity) = 24 AND identity NOT GLOB '*[^a-f0-9]*' "
            "AND typeof(authorization_revision) = 'integer' AND authorization_revision >= 0 "
            "AND length(settings_sha256) = 64 AND settings_sha256 NOT GLOB '*[^a-f0-9]*' "
            "AND length(plan_sha256) = 64 AND plan_sha256 NOT GLOB '*[^a-f0-9]*' "
            "AND json_valid(records_json) AND json_type(records_json) = 'array' "
            "AND json_array_length(records_json) BETWEEN 1 AND 256",
            name="ck_browser_apply_scope",
        ),
        sa.CheckConstraint(
            "(dispatched_at IS NULL OR continued_by IS NULL) "
            "AND (dispatched_at IS NULL OR length(dispatched_at) BETWEEN 20 AND 40) "
            "AND (continued_by IS NULL OR (length(continued_by) = 32 AND continued_by != run_id))",
            name="ck_browser_apply_one_use",
        ),
        sqlite_with_rowid=False,
    )
    op.execute("""
        CREATE TRIGGER trg_browser_apply_consent_insert
        BEFORE INSERT ON browser_apply_consents
        BEGIN
            SELECT RAISE(ABORT, 'authorization needs an admitted browser Apply run')
            WHERE NOT EXISTS (
                SELECT 1 FROM operation_runs AS run WHERE run.run_id = NEW.run_id
                AND run.transport = 'browser_review' AND run.status = 'running'
                AND run.operation IN ('review.apply.execute', 'review.apply.bulk_execute')
                AND run.item_count = json_array_length(NEW.records_json)
            );
            SELECT RAISE(ABORT, 'browser Apply authorization must start unspent')
            WHERE NEW.dispatched_at IS NOT NULL OR NEW.continued_by IS NOT NULL;
            SELECT RAISE(ABORT, 'browser Apply authorization needs distinct track records')
            WHERE EXISTS (
                SELECT 1 FROM json_each(NEW.records_json) WHERE type != 'integer' OR value <= 0
            ) OR (
                SELECT COUNT(DISTINCT value) FROM json_each(NEW.records_json)
            ) != json_array_length(NEW.records_json);
        END
    """)
    op.execute("""
        CREATE TRIGGER trg_browser_apply_consent_update
        BEFORE UPDATE ON browser_apply_consents
        BEGIN
            SELECT RAISE(ABORT, 'browser Apply authorization scope is immutable')
            WHERE NEW.run_id IS NOT OLD.run_id OR NEW.origin IS NOT OLD.origin
                OR NEW.identity IS NOT OLD.identity
                OR NEW.authorization_revision IS NOT OLD.authorization_revision
                OR NEW.settings_sha256 IS NOT OLD.settings_sha256
                OR NEW.plan_sha256 IS NOT OLD.plan_sha256
                OR NEW.records_json IS NOT OLD.records_json;
            SELECT RAISE(ABORT, 'browser Apply authorization can be spent only once')
            WHERE OLD.dispatched_at IS NOT NULL OR OLD.continued_by IS NOT NULL
                OR (NEW.dispatched_at IS NULL AND NEW.continued_by IS NULL);
            SELECT RAISE(ABORT, 'browser Apply dispatch needs the admitted run')
            WHERE NEW.dispatched_at IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM operation_runs AS run WHERE run.run_id = OLD.run_id
                AND run.transport = 'browser_review' AND run.status = 'running'
            );
            SELECT RAISE(ABORT, 'browser Apply continuation needs the original exact authority')
            WHERE NEW.continued_by IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM browser_apply_consents AS successor
                JOIN operation_runs AS next ON next.run_id = successor.run_id
                JOIN operation_runs AS prior ON prior.run_id = OLD.run_id
                WHERE successor.run_id = NEW.continued_by
                AND prior.status = 'interrupted' AND prior.transport = 'browser_review'
                AND next.status = 'running' AND next.transport = 'browser_review'
                AND next.operation = prior.operation
                AND next.arguments_document = prior.arguments_document
                AND successor.dispatched_at IS NULL AND successor.continued_by IS NULL
                AND successor.origin = OLD.origin AND successor.identity = OLD.identity
                AND successor.authorization_revision = OLD.authorization_revision
                AND successor.settings_sha256 = OLD.settings_sha256
                AND successor.plan_sha256 = OLD.plan_sha256
                AND successor.records_json = OLD.records_json
            );
        END
    """)
    op.execute("""
        CREATE TRIGGER trg_browser_apply_consent_delete
        BEFORE DELETE ON browser_apply_consents
        WHEN EXISTS (SELECT 1 FROM operation_runs WHERE run_id = OLD.run_id)
        BEGIN
            SELECT RAISE(ABORT, 'browser Apply authorization ages out with its operation run');
        END
    """)


def refuse_downgrade(bind: Connection) -> None:
    """A kept consent refuses the downgrade (checked before a downgrade's first step too)."""

    if bind.execute(sa.text("SELECT 1 FROM browser_apply_consents LIMIT 1")).first():
        raise ValueError("Keep browser Apply authorization until its operation runs age out.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_table("browser_apply_consents")
