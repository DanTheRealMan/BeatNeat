"""The cache of audio-quality profiles (0.7.88 part B).

Revision ID: 0073_audio_quality_profiles
Revises: 0072_inventory_header_duration

The detailed duplicate-quality model compares copies by their audio-quality profile: header facts
(codec, bit rate and its mode, encoder and preset, lowpass, bit depth, channels, DRM, the FLAC MD5)
and, from a decode with ffmpeg, the spectral cutoff, clipping, loudness, dynamic range, dropouts,
decoder errors and the rest (``domain/audio_quality``). Decoding is costly (a NAS read and a
decode per file), so ``library.audio_quality.missing`` analyses each file once and this table keeps
the result: one row per file, keyed by its normalized path, valid while the file's size and
modification time (and the analysis version) are those recorded. A changed file is analysed
again; a removed copy waiting in managed recovery has its own row under its recovery path.

``profile_document`` is the profile as JSON (an object of at most 64 KiB); ``decoded`` says
whether it holds decoded measurements (a header-only profile does not count as analysed when
decoding is on); ``status`` is ``analysed``, ``header_only``, ``decoder_missing`` or ``failed``.
Rows are derived data: deleting them only means files are analysed again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0073_audio_quality_profiles"
down_revision = "0072_inventory_header_duration"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "'analysed','header_only','decoder_missing','failed'"


def upgrade() -> None:
    op.create_table(
        "audio_quality_profiles",
        sa.Column("normalized_path", sa.Text(), primary_key=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("analysis_version", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decoded", sa.Boolean(), nullable=False),
        sa.Column("profile_document", sa.Text(), nullable=False),
        sa.Column("analysed_at", sa.String(length=40), nullable=False),
        sa.Column("analysis_seconds", sa.Float()),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 4096 AND length(path) BETWEEN 1 AND 4096 AND "
            "size_bytes >= 0 AND "
            "length(analysis_version) BETWEEN 1 AND 32 AND "
            f"status IN ({_STATUSES}) AND decoded IN (0, 1) AND "
            "length(profile_document) BETWEEN 2 AND 65536 AND json_valid(profile_document) AND "
            "json_type(profile_document) = 'object' AND "
            "(analysis_seconds IS NULL OR analysis_seconds >= 0)",
            name="ck_audio_quality_profiles_shape",
        ),
    )


def downgrade() -> None:
    op.drop_table("audio_quality_profiles")
