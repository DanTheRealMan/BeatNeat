"""Permit explicit re-evaluation of a blocked file recovery.

Revision ID: 0037_recheck_file_recovery
Revises: 0036_retryable_file_apply
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0037_recheck_file_recovery"
down_revision = "0036_retryable_file_apply"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Allow one new recovery intent after a terminal ambiguous classification."""

    _rewrite_guard(add_transition=True)


def downgrade() -> None:
    """Remove the explicit recovery recheck transition."""

    _rewrite_guard(add_transition=False)


def _rewrite_guard(*, add_transition: bool) -> None:
    connection = op.get_bind()
    sql = connection.execute(
        sa.text(
            "SELECT sql FROM sqlite_master "
            "WHERE type = 'trigger' AND name = 'file_transaction_events_insert_guard'"
        )
    ).scalar_one()
    marker = (
        "OR (previous.event_type = 'RECOVERY_REQUIRED' "
        "AND NEW.event_type = 'RECOVERY_INTENT')\n                    "
    )
    anchor = "OR (previous.event_type = 'RECOVERY_INTENT' AND NEW.event_type IN"
    if add_transition:
        if marker.strip() in sql:
            return
        if anchor not in sql:
            raise RuntimeError("File transaction guard has an unexpected shape.")
        rewritten = sql.replace(anchor, marker + anchor, 1)
    else:
        if marker not in sql:
            raise RuntimeError("File recovery recheck transition is missing.")
        rewritten = sql.replace(marker, "", 1)
    op.execute("DROP TRIGGER file_transaction_events_insert_guard")
    op.execute(rewritten)
