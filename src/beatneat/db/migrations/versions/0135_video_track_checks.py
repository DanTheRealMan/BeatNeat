"""Remembered video-track checks of the Duplicates comparison (0.8.61).

Revision ID: 0135_video_track_checks
Revises: 0134_filename_rename_history

The owner's decision of 2026-11-27: "Leave files with a video track out of Duplicates." Whether a
file holds a video track (an MP4 or M4A music video) is read from its container's track list
(``application/video_tracks``), once per file version. ``file_check_memory`` (migration 0084)
already remembers what the comparison measured from a file by its identity (normalized path, size,
modification time and the reader's version); this revision lets it hold the new kind
``video_track`` beside ``file_sha256``, ``audio_payload``, ``fingerprint`` and ``integrity``.

SQLite cannot change a CHECK constraint in place, so the table is rebuilt the documented way
(https://www.sqlite.org/lang_altertable.html, section 7): a new table with the wider CHECK, every
row copied, the old table dropped and the new one renamed. No trigger, index (besides its primary
key) or view refers to the table, and no foreign key refers to it or from it. The rows are derived
data (about 74,000 on a production-size library, copied in well under a second).

Downgrade: the ``video_track`` rows are deleted (they are measured again when needed) and the
table is rebuilt with 0084's CHECK.

0.8.61 composed it after 0134_filename_rename_history (its number stayed 0135; only
``down_revision`` changed). The tests find it by :data:`NAME`.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

NUMBER = "0135"
NAME = "video_track_checks"
revision = f"{NUMBER}_{NAME}"
down_revision = "0134_filename_rename_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# No foreign key refers to or from the rebuilt table, so the start-up's whole-database
# foreign-key check is not needed after it (db/engine.py).
FOREIGN_KEY_CHECK_AFTER = False

PREVIOUS_KINDS = ("file_sha256", "audio_payload", "fingerprint", "integrity")
KINDS = (*PREVIOUS_KINDS, "video_track")
_TABLE = "file_check_memory"
_COLUMNS = (
    "normalized_path, check_kind, size_bytes, modified_time_ns, check_version, result, checked_at"
)
_DIGITS_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"


def _create(name: str, kinds: Sequence[str]) -> str:
    listed = ", ".join(f"'{kind}'" for kind in kinds)
    return f"""
        CREATE TABLE {name} (
            normalized_path TEXT NOT NULL,
            check_kind TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            modified_time_ns INTEGER NOT NULL,
            check_version INTEGER NOT NULL,
            result TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            PRIMARY KEY (normalized_path, check_kind),
            CONSTRAINT ck_file_check_memory_shape CHECK (
                length(normalized_path) BETWEEN 1 AND 4096
                AND check_kind IN ({listed})
                AND size_bytes >= 0
                AND check_version BETWEEN 1 AND 1000
                AND length(result) BETWEEN 1 AND 262144
                AND json_valid(result)
                AND length(checked_at) = 32
                AND checked_at GLOB '{_DIGITS_DATE}T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].*'
                AND substr(checked_at, 27) = '+00:00'
            )
        ) WITHOUT ROWID
        """  # nosec B608 # only fixed module literals are interpolated


def _rebuild(kinds: Sequence[str], *, keep: Sequence[str]) -> None:
    """Rebuild the table with ``kinds`` allowed, copying the rows of the ``keep`` kinds."""

    staging = f"{_TABLE}_rebuild"
    kept = ", ".join(f"'{kind}'" for kind in keep)
    op.execute(f"DROP TABLE IF EXISTS {staging}")
    op.execute(_create(staging, kinds))
    op.execute(
        f"INSERT INTO {staging} ({_COLUMNS}) SELECT {_COLUMNS} FROM {_TABLE} "  # nosec B608
        f"WHERE check_kind IN ({kept})"  # only fixed module literals are interpolated
    )
    op.execute(f"DROP TABLE {_TABLE}")
    op.execute(f"ALTER TABLE {staging} RENAME TO {_TABLE}")


def upgrade() -> None:
    _rebuild(KINDS, keep=PREVIOUS_KINDS)


def downgrade() -> None:
    """The remembered video-track checks go (derived rows); 0084's CHECK comes back."""

    _rebuild(PREVIOUS_KINDS, keep=PREVIOUS_KINDS)
