"""Read the cover facts of Matroska and WebM files with an unreadable tag once more.

Before 0.9.7 an oversized Matroska picture could be stored as ``tag_unreadable``; 0.9.7 reads
it as a refused picture. Only those rows can be wrong, so only they are marked stale (the
format the stale trigger writes). The normal *Read cover facts* reads exactly the stale rows,
and every other fact stays current: no library-wide re-read. ``facts_version`` is unchanged.

Downgrade changes nothing: a stale row is simply read again, which any version allows.
"""

from alembic import op

from beatneat.db.migrations.atomic import atomic_step

revision = "0199_cover_facts_matroska_reread"
down_revision = "0198_research_summary_kind"
branch_labels = None
depends_on = None
# Only one scalar column of existing rows changes. No references are added or rebuilt.
FOREIGN_KEY_CHECK_AFTER = False

_NOW = "strftime('%Y-%m-%dT%H:%M:%f', 'now') || '000+00:00'"


@atomic_step
def upgrade() -> None:
    op.execute(f"""
        UPDATE cover_facts SET stale_at = {_NOW}
        WHERE stale_at IS NULL
            AND status = 'tag_unreadable'
            AND inventory_record_id IN (
                SELECT id FROM inventory_records
                WHERE normalized_path LIKE '%.mka'
                    OR normalized_path LIKE '%.mkv'
                    OR normalized_path LIKE '%.webm'
            )
    """)  # nosec B608 # only a fixed module literal is interpolated


@atomic_step
def downgrade() -> None:
    # Marking a row stale only asks for one more read. Nothing to undo.
    pass
