"""A truncated-frame repair keeps the bytes it trimmed, so it is always undoable (0.8.37, part LA).

Revision ID: 0100_frame_repair_trimmed_bytes
Revises: 0099_ai_evidence

Until 0.8.37 the Undo of a truncated-final-frame repair (``audio.repair.undo``) restored the file
from its kept full-file backup, which only ``backup_strategy`` ``full_file`` keeps: under
"Database history only" the repair was final. The repair removes at most one partial MPEG frame
(at most 8,192 bytes; a Layer III frame is at most 2,881) from the end of the audio, before any
ID3v1 or APEv2 trailer, and changes nothing else, so the original is the repaired file with those
bytes put back at their place.

``audio_repair_receipts`` gets two nullable columns:

* ``removed_offset``: where the trimmed bytes started in the original file;
* ``removed_data``: the trimmed bytes themselves (a BLOB of at most 8,192 bytes).

A repair stores both (``application/truncated_frame_repair``), and Undo rebuilds the original
from the repaired file and these bytes, verified against the receipt's ``after_sha256`` before and
``before_sha256`` after, whatever the backup strategy. Receipts written before this revision have
neither and keep needing their backup. Plain SQL (``ALTER TABLE ... ADD COLUMN``, SQLite 3.37.2).

``FOREIGN_KEY_CHECK_AFTER``: no foreign key, no row added or removed.

The downgrade drops the two columns (``ALTER TABLE ... DROP COLUMN``, SQLite 3.35 and later) but
refuses while a repair that was not undone holds trimmed bytes and no backup: its Undo needs them.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0100"
NAME = "frame_repair_trimmed_bytes"
revision = f"{NUMBER}_{NAME}"
down_revision = "0099_ai_evidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# db/engine.py: no foreign key column changes, no row is added or removed.
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.execute("ALTER TABLE audio_repair_receipts ADD COLUMN removed_offset INTEGER")
    op.execute("ALTER TABLE audio_repair_receipts ADD COLUMN removed_data BLOB")


def downgrade() -> None:
    needed = (
        op.get_bind()
        .execute(
            text(
                "SELECT count(*) FROM audio_repair_receipts WHERE removed_data IS NOT NULL "
                "AND backup_path IS NULL AND undone_at IS NULL"
            )
        )
        .scalar_one()
    )
    if needed:
        raise RuntimeError(
            f"{needed} truncated-frame repair(s) can be undone only from the trimmed bytes this "
            "revision stores; downgrading would discard that history. Undo them first, or keep "
            "this version."
        )
    op.execute("ALTER TABLE audio_repair_receipts DROP COLUMN removed_data")
    op.execute("ALTER TABLE audio_repair_receipts DROP COLUMN removed_offset")
