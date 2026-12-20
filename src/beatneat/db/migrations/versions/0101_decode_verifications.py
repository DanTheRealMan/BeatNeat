"""The full-decode verification audit's results (0.8.37 part RP).

Revision ID: 0101_decode_verifications
Revises: 0100_frame_repair_trimmed_bytes

``library.decode_verify.audit`` decodes every Library file from its first frame to its last with
ffmpeg (``audio/decode_verify``) and judges what it found (``domain/decode_verify``): decoder
errors, a FLAC MD5 mismatch, dropouts, zero runs and a decode shorter than the header. A decode
is costly (a read of the whole file over the network share and a decode), so each file's result
is kept: one row per file, keyed by its normalized path (as the inventory's), current while the
file's size and modification time (and the verification version) are those recorded, so a re-run
decodes only new and changed files and "not verified since" can be answered from ``verified_at``.

* ``status``: the verdict, ``verified``, ``attention``, ``damaged``, ``undecodable`` or
  ``decoder_missing``; ``rules``: the sensitivity it was judged under
  (``decode_verify_sensitivity``: a changed setting re-judges the stored measurements without a
  new decode);
* ``measurement_document``: what the decode measured, as JSON (an object of at most 16 KiB);
  ``findings_document``: the findings in plain words, as a JSON array;
* ``header_wrong``: the integrity audit had found the header's length wrong (a decode shorter
  than it is then not missing audio);
* ``verified_at``: when the file was decoded (UTC, ISO 8601); ``verify_seconds``: how long it
  took.

Rows are derived data: deleting them only means files are verified again. Nothing here is media
and no row is ever written by a media write.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0101_decode_verifications"
down_revision = "0100_frame_repair_trimmed_bytes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# A new table without foreign keys: no existing row or foreign key changes, so the start skips
# its whole-database foreign-key check after this revision (db/engine.py), as after 0097-0100.
FOREIGN_KEY_CHECK_AFTER = False

_STATUSES = "'verified','attention','damaged','undecodable','decoder_missing'"
_RULES = "'strict','standard','lenient'"


def upgrade() -> None:
    op.create_table(
        "decode_verifications",
        sa.Column("normalized_path", sa.Text(), primary_key=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("verify_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("rules", sa.String(length=16), nullable=False),
        sa.Column("header_wrong", sa.Boolean(), nullable=False),
        sa.Column("measurement_document", sa.Text(), nullable=False),
        sa.Column("findings_document", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.String(length=40), nullable=False),
        sa.Column("verify_seconds", sa.Float()),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 4096 AND length(path) BETWEEN 1 AND 4096 AND "
            "size_bytes >= 0 AND length(verify_version) BETWEEN 1 AND 32 AND "
            f"status IN ({_STATUSES}) AND rules IN ({_RULES}) AND header_wrong IN (0, 1) AND "
            "length(measurement_document) BETWEEN 2 AND 16384 AND "
            "json_valid(measurement_document) AND json_type(measurement_document) = 'object' AND "
            "length(findings_document) BETWEEN 2 AND 16384 AND json_valid(findings_document) AND "
            "json_type(findings_document) = 'array' AND "
            "length(verified_at) BETWEEN 1 AND 40 AND "
            "(verify_seconds IS NULL OR verify_seconds >= 0)",
            name="ck_decode_verifications_shape",
        ),
    )
    op.create_index("ix_decode_verifications_status", "decode_verifications", ["status"])
    op.create_index("ix_decode_verifications_verified_at", "decode_verifications", ["verified_at"])


def downgrade() -> None:
    op.drop_index("ix_decode_verifications_verified_at", table_name="decode_verifications")
    op.drop_index("ix_decode_verifications_status", table_name="decode_verifications")
    op.drop_table("decode_verifications")
