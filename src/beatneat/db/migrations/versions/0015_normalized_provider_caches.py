"""Remove legacy MusicBrainz provider caches that stored raw response envelopes.

Revision ID: 0015_normalized_provider_caches
Revises: 0014_chromaprint_algorithm_2
Create Date: 2026-07-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0015_normalized_provider_caches"
down_revision: str | None = "0014_chromaprint_algorithm_2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Retain only explicitly normalized MusicBrainz cache payloads."""
    op.execute(
        """
        delete from provider_cache_entries
        where provider = 'musicbrainz'
          and cache_key not like 'recording:normalized-v1:%'
        """
    )


def downgrade() -> None:
    """Do not recreate disposable raw provider responses."""
