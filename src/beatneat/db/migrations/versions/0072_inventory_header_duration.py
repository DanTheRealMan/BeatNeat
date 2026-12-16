"""The header length of a file whose length was counted from its frames (0.7.85).

Revision ID: 0072_inventory_header_duration
Revises: 0071_tranche_jobs

Without a Xing/Info/LAME or VBRI header, an MP3's length is a reader's estimate from the first
frame's bitrate; for a variable-bitrate stream it can be several times wrong (19:51 for a file
that plays 4:03), and fpcalc's reported duration is the same estimate. 0.7.85 counts such a
stream's frames when it is inspected (``audio/mpeg_duration``): ``duration_seconds`` is then the
counted length and the new nullable ``header_duration_seconds`` keeps the header's estimate, so
research, Review and Full Auto compare the counted length and the evidence names both. Existing
rows keep NULL until their next inspection (MP3 rows inspected before 0.7.85 are read again by
the next scan, ``metadata_inspection_version`` 4).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0072_inventory_header_duration"
down_revision = "0071_tranche_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inventory_records", sa.Column("header_duration_seconds", sa.Float(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("inventory_records", "header_duration_seconds")
