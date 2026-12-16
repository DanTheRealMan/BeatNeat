"""Store bounded custom tag values tied to the indexed file identity."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0127_custom_tag_values"
down_revision = "0122_accuracy_reports"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.create_table(
        "inventory_custom_tag_values",
        sa.Column(
            "inventory_record_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("normalized_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.CheckConstraint("size_bytes >= 0", name="ck_custom_tag_size"),
        sa.CheckConstraint(
            "length(CAST(document AS BLOB)) <= 65536 AND "
            "CASE WHEN json_valid(document) THEN json_type(document) = 'object' ELSE 0 END",
            name="ck_custom_tag_document",
        ),
    )


def downgrade() -> None:
    op.drop_table("inventory_custom_tag_values")
