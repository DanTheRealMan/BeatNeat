"""Permit a provable recovery-required artwork Apply to be rechecked and rolled forward.

Revision ID: 0057_artwork_recovery_roll_forward
Revises: 0056_written_twin_lookup_indexes
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0057_artwork_recovery_roll_forward"
down_revision = "0056_written_twin_lookup_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The one new transition (0.7.39): a recovery-required artwork Apply, not closed by the
# append-only "superseded" resolution, may record one durable recovery intent again. Recovery then
# appends FILESYSTEM_COMMITTED (its exact bytes prove the write) or RECOVERY_REQUIRED, both already
# legal after RECOVERY_CLEANUP_INTENT. ``db/artwork_transaction_repository.py`` enforces the same.
_MARKER = (
    "OR (previous.event_type = 'RECOVERY_REQUIRED'\n"
    "                        AND NEW.event_type = 'RECOVERY_CLEANUP_INTENT'\n"
    "                        AND NEW.transaction_kind = 'artwork_apply'\n"
    "                        AND COALESCE(json_extract(previous.payload_document,"
    " '$.recovery_resolution'), '') != 'superseded')\n                    "
)
_ANCHOR = "OR (previous.event_type = 'RECOVERY_CLEANUP_INTENT' AND NEW.event_type IN ("
_TRIGGER = "artwork_transaction_event_insert_guard"


def upgrade() -> None:
    """Allow RECOVERY_REQUIRED -> RECOVERY_CLEANUP_INTENT for an unresolved artwork Apply.

    Example: four artwork Applies (Ambrosia "Biggest Part of Me", STYX "Show Me The
    Way", Eric Clapton "River of Tears", Al Stewart "Year of the Cat") closed RECOVERY_REQUIRED
    within half a second of PROMOTION_INTENT although their files hold exactly the staged bytes and
    their backups exactly the original: the SMB promotion gave the file another file ID and time,
    and the executor compared the whole identity. RECOVERY_REQUIRED was terminal, so nothing could
    ever record the write. No event or payload changes; only the insert guard's transition list.
    """

    _rewrite_guard(add_transition=True)


def downgrade() -> None:
    """Remove the recheck transition. Events already recorded through it stay valid rows."""

    _rewrite_guard(add_transition=False)


def _rewrite_guard(*, add_transition: bool) -> None:
    connection = op.get_bind()
    sql = connection.execute(
        sa.text("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = :name"),
        {"name": _TRIGGER},
    ).scalar_one()
    if add_transition:
        if _MARKER.strip() in sql:
            return
        if sql.count(_ANCHOR) != 1:
            raise RuntimeError("Artwork transaction guard has an unexpected shape.")
        rewritten = sql.replace(_ANCHOR, _MARKER + _ANCHOR, 1)
    else:
        if _MARKER not in sql:
            raise RuntimeError("Artwork recovery recheck transition is missing.")
        rewritten = sql.replace(_MARKER, "", 1)
    op.execute(f"DROP TRIGGER {_TRIGGER}")
    op.execute(rewritten)
