"""Keep the Deep Research deferral reason independent of the displayed summary."""

from alembic import op

from beatneat.db.migrations.atomic import atomic_step

revision = "0198_research_summary_kind"
down_revision = "0197_decode_generation"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    # Leave old rows NULL. Their summaries are the only historical evidence of the reason.
    op.execute("""
        ALTER TABLE identification_runs ADD COLUMN summary_kind TEXT
        CHECK (summary_kind IN ('answer', 'provider_unavailable', 'provider_unavailable_refresh',
               'fingerprint_refresh', 'network_failure', 'budget_timeout', 'stale_fingerprint'))
    """)


@atomic_step
def downgrade() -> None:
    op.execute("ALTER TABLE identification_runs DROP COLUMN summary_kind")
