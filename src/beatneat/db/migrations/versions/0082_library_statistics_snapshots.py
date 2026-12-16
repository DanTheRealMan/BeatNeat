"""Library statistics snapshots (0.8.4, part C).

Revision ID: 0082_library_statistics_snapshots
Revises: 0081_poster_riff_repairs

The Home charts (0.8.8) and the Analytics workspace (0.8.10) show how the Library changes over
time, which needs history: ``library_statistics_snapshots`` (``db/library_statistics_repository``,
``application/library_statistics``) holds one row per snapshot of the Library's aggregate
statistics, taken by the process that holds the writer lease once a day, after a completed scan,
after a burst of applied changes (debounced) or on request (``library.statistics.snapshots.take``).

Each row keeps a few scalar columns beside the timestamp (``taken_at``, UTC, fixed-width ISO 8601;
``local_date`` and ``utc_offset_minutes`` of the taking process, so a day is the user's day) and
a compact JSON ``payload_document`` with its own ``schema_version`` (equal to the column): the
breakdowns (formats, bit-rate bands, lengths, genres, decades, identification, covers, proposals,
duplicates), the changes applied since the previous snapshot, the cumulative change totals and
the journal marks they were counted to. New metrics are new payload keys under a new schema
version, never a migration; a series is one ``json_extract`` over the ``taken_at`` index.

Rows are derived statistics, not journal history: retention thins them
(``library_statistics_retention``) and nothing a write or an Undo relies on reads them. Like
0081's journals, the downgrade refuses while the table holds rows (it would discard the
statistics history that cannot be taken again for past days) and drops it only when it is empty.
Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0082_library_statistics_snapshots"
down_revision = "0081_poster_riff_repairs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRIGGERS = "'daily', 'after_scan', 'after_apply', 'manual'"
_DIGITS_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
_INDEXES: tuple[tuple[str, str], ...] = (
    ("ix_library_statistics_snapshots_taken", "taken_at"),
    ("ix_library_statistics_snapshots_trigger", "trigger_kind, taken_at"),
    ("ix_library_statistics_snapshots_local_date", "local_date, taken_at"),
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE library_statistics_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            taken_at TEXT NOT NULL,
            local_date TEXT NOT NULL,
            utc_offset_minutes INTEGER NOT NULL,
            trigger_kind TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            track_count INTEGER NOT NULL,
            album_count INTEGER NOT NULL,
            artist_count INTEGER NOT NULL,
            total_bytes INTEGER NOT NULL,
            total_duration_seconds REAL NOT NULL,
            compute_milliseconds INTEGER NOT NULL,
            payload_document TEXT NOT NULL,
            CONSTRAINT ck_library_statistics_snapshot_shape CHECK (
                length(taken_at) = 32
                AND taken_at GLOB '{_DIGITS_DATE}T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].*'
                AND substr(taken_at, 27) = '+00:00'
                AND length(local_date) = 10
                AND local_date GLOB '{_DIGITS_DATE}'
                AND utc_offset_minutes BETWEEN -1440 AND 1440
                AND trigger_kind IN ({_TRIGGERS})
                AND schema_version BETWEEN 1 AND 1000
                AND track_count >= 0
                AND album_count >= 0
                AND artist_count >= 0
                AND total_bytes >= 0
                AND total_duration_seconds >= 0
                AND compute_milliseconds >= 0
                AND length(payload_document) BETWEEN 2 AND 262144
                AND json_valid(payload_document)
                AND json_type(payload_document) = 'object'
                AND json_extract(payload_document, '$.schema_version') = schema_version
            )
        )
        """  # nosec B608 # only fixed module literals are interpolated
    )
    for name, columns in _INDEXES:
        op.execute(f"CREATE INDEX {name} ON library_statistics_snapshots ({columns})")


def downgrade() -> None:
    """Refuse to discard the statistics history; an empty table is dropped."""

    existing = (
        op.get_bind().execute(sa.text("SELECT 1 FROM library_statistics_snapshots LIMIT 1")).first()
    )
    if existing is not None:
        raise RuntimeError(
            "The library statistics snapshots hold rows; downgrade would discard the statistics "
            "history (past days cannot be taken again)."
        )
    for name, _columns in reversed(_INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {name}")
    op.execute("DROP TABLE IF EXISTS library_statistics_snapshots")
