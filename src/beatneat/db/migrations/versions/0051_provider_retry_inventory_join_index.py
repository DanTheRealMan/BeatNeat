"""Index current inventory fingerprints for bounded provider-retry joins.

Revision ID: 0051_provider_retry_inventory_join_index
Revises: 0050_identification_fingerprint_reuse_index
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0051_provider_retry_inventory_join_index"
down_revision = "0050_identification_fingerprint_reuse_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Prevent retry prioritization from repeatedly scanning all inventory rows."""

    op.create_index(
        "ix_inventory_records_current_fingerprint",
        "inventory_records",
        ["current_fingerprint_id", "id"],
    )


def downgrade() -> None:
    """Remove the derived retry-join index without changing retained evidence."""

    op.drop_index(
        "ix_inventory_records_current_fingerprint",
        table_name="inventory_records",
    )
