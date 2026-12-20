"""Persist the tempo/key measurement rule and its window agreement.

Revision ID: 0177_measurement_vote
Revises: 0176_review_release_projection
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

from mp3_cleaner.db.migrations.atomic import atomic_step

revision = "0177_measurement_vote"
down_revision = "0176_review_release_projection"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE track_measurements ADD COLUMN algorithm_version INTEGER NOT NULL DEFAULT 1
        CHECK (
            typeof(algorithm_version) = 'integer' AND algorithm_version > 0
            AND (kind = 'tempo_key' OR algorithm_version = 1)
        )
        """
    )
    op.execute(
        """
        ALTER TABLE track_measurements ADD COLUMN windows_measured INTEGER
        CHECK (
            (algorithm_version = 1 AND windows_measured IS NULL)
            OR (kind = 'tempo_key' AND algorithm_version > 1
                AND typeof(windows_measured) = 'integer' AND windows_measured BETWEEN 1 AND 3
                AND outcome IN ('measured', 'insufficient_signal'))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE track_measurements ADD COLUMN bpm_windows_agreeing INTEGER
        CHECK (
            (windows_measured IS NULL AND bpm_windows_agreeing IS NULL)
            OR (windows_measured IS NOT NULL AND typeof(bpm_windows_agreeing) = 'integer'
                AND bpm_windows_agreeing BETWEEN 0 AND windows_measured
                AND ((bpm IS NULL AND bpm_windows_agreeing = 0)
                    OR (bpm IS NOT NULL AND bpm_windows_agreeing > 0)))
        )
        """
    )
    op.execute(
        """
        ALTER TABLE track_measurements ADD COLUMN key_windows_agreeing INTEGER
        CHECK (
            (windows_measured IS NULL AND key_windows_agreeing IS NULL)
            OR (windows_measured IS NOT NULL AND typeof(key_windows_agreeing) = 'integer'
                AND key_windows_agreeing BETWEEN 0 AND windows_measured
                AND ((initial_key IS NULL AND key_windows_agreeing = 0)
                    OR (initial_key IS NOT NULL AND key_windows_agreeing > 0)))
        )
        """
    )


@atomic_step
def downgrade() -> None:
    op.execute("ALTER TABLE track_measurements DROP COLUMN key_windows_agreeing")
    op.execute("ALTER TABLE track_measurements DROP COLUMN bpm_windows_agreeing")
    op.execute("ALTER TABLE track_measurements DROP COLUMN windows_measured")
    op.execute("ALTER TABLE track_measurements DROP COLUMN algorithm_version")
