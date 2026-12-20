"""Which fingerprint engine failed a file, and why its audio is unreadable (0.8.x, part Y).

Revision ID: 0090_fingerprint_failures
Revises: 0089_audio_repair_journal

Example: 272 never-identified files had ``fingerprint_state = failed``; 210 of the 241 retried
fingerprinted at once with the current fallback chain. Their failures predated the 0.7.97
error-tolerant decode and nothing ever retried them. Three nullable columns of
``inventory_records``:

* ``fingerprint_engine_version``: the fingerprint chain's generation
  (``application/fingerprint_service.FINGERPRINT_ENGINE_VERSION``) recorded with every failed or
  too-short attempt (and with a success). NULL (every existing row) reads as older than any
  recorded version, so a failure made before this revision is retried once on the current engine
  (``fingerprint_retry_outdated_failures``).
* ``fingerprint_failure_kind``: why the audio could not be read, a code
  (``domain/unreadable_audio``): ``drm_protected``, ``audio_all_zero``, ``not_audio``,
  ``mostly_undecodable`` or ``damaged_frames``; NULL when the fingerprint did not fail or the
  failure was not classified (made before this revision).
* ``fingerprint_decoded_share``: the share of the expected length (0-1) the error-tolerant decode
  covered when the failure was classified; NULL when it was not measured.

The facts describe the source snapshot the attempt read: a scan that sees new bytes resets the
fingerprint state, and the next attempt records them again. No index (the columns are read with
the fingerprint state, which the Library filters already narrow). Plain SQL types only (SQLite
3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0090_fingerprint_failures"
down_revision = "0089_audio_repair_journal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inventory_records", sa.Column("fingerprint_engine_version", sa.Integer(), nullable=True)
    )
    op.add_column(
        "inventory_records", sa.Column("fingerprint_failure_kind", sa.String(32), nullable=True)
    )
    op.add_column(
        "inventory_records", sa.Column("fingerprint_decoded_share", sa.Float(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("inventory_records", "fingerprint_decoded_share")
    op.drop_column("inventory_records", "fingerprint_failure_kind")
    op.drop_column("inventory_records", "fingerprint_engine_version")
