"""Keep what the start and end of each file sound like, and the cuts proposed from it (0.9.1).

``audio_trim_scans`` holds one file's measured edges, bound to its size and modification time, so
a second run reads only files that changed; a read that failed for a passing reason is listed and
never used. ``audio_trim_findings`` holds at most one proposal per file, what became of it and the
identity of the audio it is about, so a dismissal stays with the sound when a file gets another
name or other tags. Both are derived: a downgrade drops them, and the next run of **Trim
song starts and ends** measures again. Neither changes or authorizes a change to a file.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0188_audio_trim_findings"
down_revision = "0187_usual_tempo"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_SCANS = "audio_trim_scans"
_FINDINGS = "audio_trim_findings"


def _document(column: str, *, limit: int = 16384, optional: bool = False) -> str:
    shape = (
        f"length({column}) BETWEEN 2 AND {limit} AND json_valid({column}) AND "
        f"json_type({column}) = 'object'"
    )
    return f"({column} IS NULL OR ({shape}))" if optional else shape


def upgrade() -> None:
    op.create_table(
        _SCANS,
        sa.Column("normalized_path", sa.Text(), primary_key=True, nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("scan_version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("edges_document", sa.Text(), nullable=False),
        sa.Column("exact_document", sa.Text()),
        sa.Column("scanned_at", sa.String(40), nullable=False),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 32767 AND size_bytes >= 0 AND "
            "typeof(scan_version) = 'integer' AND scan_version > 0 AND "
            "state IN ('read','unreadable','failed') AND "
            f"{_document('edges_document')} AND "
            f"{_document('exact_document', optional=True)} AND "
            "length(scanned_at) BETWEEN 1 AND 40",
            name="ck_audio_trim_scans_shape",
        ),
    )
    op.create_table(
        _FINDINGS,
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("normalized_path", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("modified_time_ns", sa.BigInteger(), nullable=False),
        sa.Column("sample_rate", sa.Integer(), nullable=False),
        sa.Column("total_samples", sa.BigInteger(), nullable=False),
        sa.Column("keep_from", sa.BigInteger(), nullable=False),
        sa.Column("keep_to", sa.BigInteger(), nullable=False),
        sa.Column("start_reason", sa.String(16)),
        sa.Column("end_reason", sa.String(16)),
        sa.Column("confidence", sa.String(8), nullable=False),
        sa.Column("offer", sa.String(12), nullable=False),
        sa.Column("copy_path", sa.Text()),
        sa.Column("copy_normalized_path", sa.Text()),
        sa.Column("audio_identity", sa.String(80), nullable=False),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="new"),
        sa.Column("found_at", sa.String(40), nullable=False),
        sa.Column("state_changed_at", sa.String(40), nullable=False),
        sa.UniqueConstraint("normalized_path", name="uq_audio_trim_findings_path"),
        sa.CheckConstraint(
            "length(normalized_path) BETWEEN 1 AND 32767 AND length(path) BETWEEN 1 AND 32767 "
            "AND size_bytes > 0 AND sample_rate > 0 AND total_samples > 0 AND "
            "0 <= keep_from AND keep_from < keep_to AND keep_to <= total_samples AND "
            "(keep_from > 0) = (start_reason IS NOT NULL) AND "
            "(keep_to < total_samples) = (end_reason IS NOT NULL) AND "
            "(start_reason IS NULL OR start_reason IN ('silence','previous_song')) AND "
            "(end_reason IS NULL OR end_reason IN ('silence','next_song'))",
            name="ck_audio_trim_findings_cut",
        ),
        sa.CheckConstraint(
            "confidence IN ('sure','likely','check') AND "
            "offer IN ('trim','compare') AND "
            "(offer = 'trim') = (copy_path IS NULL) AND "
            "(copy_path IS NULL) = (copy_normalized_path IS NULL) AND "
            "(copy_normalized_path IS NULL OR "
            "length(copy_normalized_path) BETWEEN 1 AND 32767) AND "
            "length(audio_identity) BETWEEN 1 AND 80 AND "
            "(offer = 'compare' OR start_reason IS NOT NULL OR end_reason IS NOT NULL) AND "
            "(copy_path IS NULL OR length(copy_path) BETWEEN 1 AND 32767) AND "
            "state IN ('new','dismissed','trimmed') AND "
            f"{_document('evidence_document')} AND "
            "length(found_at) BETWEEN 1 AND 40 AND length(state_changed_at) BETWEEN 1 AND 40",
            name="ck_audio_trim_findings_shape",
        ),
        # Only silence is ever proposed as sure or likely. Another song is a question for a person.
        sa.CheckConstraint(
            "confidence = 'check' OR (offer = 'trim' AND "
            "(start_reason IS NULL OR start_reason = 'silence') AND "
            "(end_reason IS NULL OR end_reason = 'silence'))",
            name="ck_audio_trim_findings_certain",
        ),
    )
    op.create_index("ix_audio_trim_findings_state", _FINDINGS, ["state", "normalized_path"])
    op.create_index("ix_audio_trim_findings_identity", _FINDINGS, ["audio_identity"])
    # The few files that could not be read are listed and counted; most rows are read.
    op.create_index(
        "ix_audio_trim_scans_not_read",
        _SCANS,
        ["normalized_path"],
        sqlite_where=sa.text("state <> 'read'"),
    )


def downgrade() -> None:
    op.drop_index("ix_audio_trim_scans_not_read", table_name=_SCANS)
    op.drop_index("ix_audio_trim_findings_identity", table_name=_FINDINGS)
    op.drop_index("ix_audio_trim_findings_state", table_name=_FINDINGS)
    op.drop_table(_FINDINGS)
    op.drop_table(_SCANS)
