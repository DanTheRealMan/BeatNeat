"""The audio files a library scan finds but MP3 Cleaner does not read (0.7.98, part B).

Revision ID: 0080_unsupported_media_files
Revises: 0079_duplicate_user_data_carries

0.7.98 part B. Built as ``0080`` on ``0078`` beside part A's ``0079`` (also on
``0078``); the 0.7.98 merge re-chained it onto part A's ``0079_duplicate_user_data_carries`` (it was
never applied outside test databases).

Empty Shorten (``.shn``) and ``.wav`` files can sit in the Library with nothing listing them: the
scan inventories only the formats MP3 Cleaner reads and skipped every other file silently.
``unsupported_media_files`` (``db/unsupported_media_repository``) holds one row per such audio file
a scan saw (``.shn``, ``.wav``, DSD ``.dff`` / ``.dsf``, disc images ``.iso``, WavPack ...): its
path, extension, size, modification time, what its first bytes hold (``content``: ``empty`` for a
0-byte file) and whether the last scan of its folder still found it (``present`` / ``gone``). It is
a derived index the next scan refreshes (rows are updated in place, never journal history), read by
``library.unsupported_audio.list``. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0080_unsupported_media_files"
down_revision = "0079_duplicate_user_data_carries"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE unsupported_media_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            path TEXT NOT NULL,
            normalized_path TEXT NOT NULL,
            suffix TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            modified_time_ns INTEGER NOT NULL,
            content TEXT,
            status TEXT NOT NULL,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            scan_job_id TEXT,
            CONSTRAINT uq_unsupported_media_path UNIQUE (normalized_path),
            CONSTRAINT ck_unsupported_media_shape CHECK (
                length(path) BETWEEN 1 AND 32767
                AND length(normalized_path) BETWEEN 1 AND 32767
                AND length(suffix) BETWEEN 1 AND 16
                AND size_bytes >= 0
                AND modified_time_ns >= 0
                AND (content IS NULL OR length(content) BETWEEN 1 AND 32)
                AND status IN ('present', 'gone')
                AND length(first_seen_at) BETWEEN 10 AND 40
                AND length(last_seen_at) BETWEEN 10 AND 40
                AND (scan_job_id IS NULL OR length(scan_job_id) BETWEEN 1 AND 64)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_unsupported_media_status_suffix "
        "ON unsupported_media_files (status, suffix)"
    )
    op.execute(
        "CREATE INDEX ix_unsupported_media_status_size "
        "ON unsupported_media_files (status, size_bytes)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_unsupported_media_status_size")
    op.execute("DROP INDEX IF EXISTS ix_unsupported_media_status_suffix")
    # A derived index the next scan rebuilds: nothing a user or a write recorded is lost.
    op.execute("DROP TABLE IF EXISTS unsupported_media_files")
