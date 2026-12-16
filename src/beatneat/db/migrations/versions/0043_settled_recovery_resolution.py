"""Permit an auditable settled-partial resolution for historical bulk recovery.

Revision ID: 0043_settled_recovery_resolution
Revises: 0042_library_delete_history
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0043_settled_recovery_resolution"
down_revision = "0042_library_delete_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow a recovery-required batch to record its proven settled partial outcome."""

    _rewrite_guard(add_transition=True)


def downgrade() -> None:
    """Remove the settled-partial recovery transition."""

    _rewrite_guard(add_transition=False)


def _rewrite_guard(*, add_transition: bool) -> None:
    connection = op.get_bind()
    sql = connection.execute(
        sa.text(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'trigger' AND name = 'bulk_file_transaction_events_insert_guard'"
        )
    ).scalar_one()
    marker = (
        "OR (NEW.transaction_kind = 'bulk_file_apply'\n"
        "                        AND previous.event_type = 'RECOVERY_REQUIRED'\n"
        "                        AND NEW.event_type = 'RECOVERY_REQUIRED')\n                    "
    )
    anchor = "OR (NEW.transaction_kind = 'bulk_file_undo' AND ("
    if add_transition:
        if marker.strip() in sql:
            return
        if anchor not in sql:
            raise RuntimeError("Bulk file transaction guard has an unexpected shape.")
        rewritten = sql.replace(anchor, marker + anchor, 1)
    else:
        if marker not in sql:
            raise RuntimeError("Settled-partial bulk recovery transition is missing.")
        rewritten = sql.replace(marker, "", 1)
    op.execute("DROP TRIGGER bulk_file_transaction_events_insert_guard")
    op.execute(rewritten)
