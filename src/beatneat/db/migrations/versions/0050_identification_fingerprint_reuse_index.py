"""Index completed identification evidence by reusable audio fingerprint.

Revision ID: 0050_identification_fingerprint_reuse_index
Revises: 0049_review_decision_origin
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0050_identification_fingerprint_reuse_index"
down_revision = "0049_review_decision_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Make same-audio evidence reuse an indexed lookup."""

    op.create_index(
        "ix_identification_runs_fingerprint_status",
        "identification_runs",
        ["fingerprint_id", "status", "id"],
    )


def downgrade() -> None:
    """Remove the derived lookup index without changing retained evidence."""

    op.drop_index(
        "ix_identification_runs_fingerprint_status",
        table_name="identification_runs",
    )
