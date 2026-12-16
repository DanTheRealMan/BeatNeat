"""Store when a scan observed a change to an already indexed file."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0130_library_outside_changes"
down_revision = "0129_saved_view_indexes"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.add_column("inventory_records", sa.Column("outside_change_observed_at_ns", sa.Integer()))


def downgrade() -> None:
    op.drop_column("inventory_records", "outside_change_observed_at_ns")
