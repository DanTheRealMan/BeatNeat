"""One expiring preview per M3U file. The durable journal remains in 0118."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0190_m3u_previews"
down_revision = "0189_folder_rest_events"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "plex_m3u_previews",
        sa.Column("source_key", sa.String(64), nullable=False, primary_key=True),
        sa.Column("preview_id", sa.String(97), nullable=False, unique=True),
        sa.Column("expires_at", sa.Integer(), nullable=False),
        sa.Column("report_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(source_key) = 64 AND source_key NOT GLOB '*[^0-9a-f]*' "
            "AND length(preview_id) = 97 AND substr(preview_id, 33, 1) = '.' "
            "AND substr(preview_id, 1, 32) NOT GLOB '*[^0-9a-f]*' "
            "AND substr(preview_id, 34) NOT GLOB '*[^0-9a-f]*' "
            "AND typeof(expires_at) = 'integer' AND expires_at > 0 "
            "AND length(CAST(report_document AS BLOB)) BETWEEN 2 AND 33554432 "
            "AND json_valid(report_document) AND json_type(report_document) = 'object'",
            name="ck_plex_m3u_preview_shape",
        ),
    )


def downgrade() -> None:
    # Only disposable previews. Existing change and Undo receipts never live here.
    op.drop_table("plex_m3u_previews")
