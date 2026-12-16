"""Record each proposal's disc/track position on its release.

Revision ID: 0052_candidate_release_positions
Revises: 0051_provider_retry_inventory_join_index
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0052_candidate_release_positions"
down_revision = "0051_provider_retry_inventory_join_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = (
    "release_track_number",
    "release_track_total",
    "release_disc_number",
    "release_disc_total",
)


def upgrade() -> None:
    """Let an album change write the release's own track and disc numbers, and let a soundtrack
    or compilation original carry its own album artist (0.7.8)."""

    for column in _COLUMNS:
        op.add_column("identification_candidates", sa.Column(column, sa.Integer(), nullable=True))
    op.add_column("identification_candidates", sa.Column("album_artist", sa.Text(), nullable=True))


def downgrade() -> None:
    """Drop the researched positions; files keep whatever numbers were written."""

    # Plain column drops: a batch table rebuild would trip the history-guard triggers.
    op.drop_column("identification_candidates", "album_artist")
    for column in reversed(_COLUMNS):
        op.drop_column("identification_candidates", column)
