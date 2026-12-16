"""Cover facts (0.8.14).

Revision ID: 0083_cover_facts
Revises: 0082_library_statistics_snapshots

The Albums view flags an album whose cover is small, or whose tracks embed different pictures.
The inventory counts each file's pictures (``inventory_records.artwork_count``) and knows nothing
about them, so ``cover_facts`` keeps, per inventory record, what its embedded picture is: the
width and height (from the image header), the bytes and type, the SHA-256 of the picture's bytes
and its 64-bit difference hash (``plex_poster_state.fingerprint_image``). No picture bytes and no
names are stored.

A row is keyed by its inventory record (``inventory_record_id``, the primary key, deleted with
the record) and holds the file's ``size_bytes`` and ``modified_time_ns`` it was read from. **A row
exists only while it is current:** it is stored only when the record's own size and modification
time are those it was read from (the insert checks them in the same statement), and
``trg_cover_facts_stale_identity`` deletes it when an update changes the record's size or
modification time (a scan that saw the file change, a write's projection). A changed file is so
read again, and the facts a reader sees never need a join to the inventory (whose rows carry
production's 3.5 KB of fingerprint text each). ``facts_version`` (the reader's) is checked on
read: rows of an older version are read again.
``status`` is ``picture`` (the facts), ``no_picture``, ``picture_unreadable`` (a picture whose
header does not read, or that the reader refused; its bytes and SHA-256 when known) or
``tag_unreadable``. ``source`` says who recorded it: ``read`` (the *Read cover facts* job,
``library.cover_facts.read``) or ``scan`` (a scan's inspection, which had the picture in memory
anyway). ``read_at`` is UTC, fixed-width ISO 8601.

The trigger adds no index to the inventory: it fires only when an update names
``size_bytes`` or ``modified_time_ns`` and changes one of them, and then deletes at most one row by
its primary key.

Rows are derived data, rebuilt by reading the files again: nothing a write or an Undo relies on
reads them, and the downgrade drops the trigger and the table. Plain SQL only (SQLite 3.37.2, the
portability floor). A later migration that rebuilds ``inventory_records`` must create the trigger
again: it is in ``db/required_triggers.REQUIRED_TRIGGERS``, which a fully migrated database is
tested against.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0083_cover_facts"
down_revision = "0082_library_statistics_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "'picture', 'no_picture', 'picture_unreadable', 'tag_unreadable'"
_SOURCES = "'read', 'scan'"
_DIGITS_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
STALE_TRIGGER = "trg_cover_facts_stale_identity"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE cover_facts (
            inventory_record_id INTEGER NOT NULL PRIMARY KEY
                REFERENCES inventory_records (id) ON DELETE CASCADE,
            size_bytes INTEGER NOT NULL,
            modified_time_ns INTEGER NOT NULL,
            facts_version INTEGER NOT NULL,
            status TEXT NOT NULL,
            width INTEGER,
            height INTEGER,
            byte_count INTEGER,
            mime_type TEXT,
            sha256 TEXT,
            fingerprint TEXT,
            source TEXT NOT NULL,
            read_at TEXT NOT NULL,
            CONSTRAINT ck_cover_facts_shape CHECK (
                size_bytes >= 0
                AND facts_version BETWEEN 1 AND 1000
                AND status IN ({_STATUSES})
                AND source IN ({_SOURCES})
                AND length(read_at) = 32
                AND read_at GLOB '{_DIGITS_DATE}T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].*'
                AND substr(read_at, 27) = '+00:00'
                AND (width IS NULL OR width BETWEEN 1 AND 1000000)
                AND (height IS NULL OR height BETWEEN 1 AND 1000000)
                AND (width IS NULL) = (height IS NULL)
                AND (byte_count IS NULL OR byte_count >= 0)
                AND (mime_type IS NULL OR length(mime_type) BETWEEN 1 AND 64)
                AND (sha256 IS NULL OR (
                    length(sha256) = 64 AND NOT sha256 GLOB '*[^0-9a-f]*'
                ))
                AND (fingerprint IS NULL OR (
                    length(fingerprint) = 16 AND NOT fingerprint GLOB '*[^0-9a-f]*'
                ))
                AND (status <> 'picture' OR (
                    width IS NOT NULL AND byte_count IS NOT NULL AND sha256 IS NOT NULL
                ))
                AND (status = 'picture' OR (width IS NULL AND fingerprint IS NULL))
                AND (status NOT IN ('no_picture', 'tag_unreadable') OR (
                    byte_count IS NULL AND sha256 IS NULL AND mime_type IS NULL
                ))
            )
        )
        """  # nosec B608 # only fixed module literals are interpolated
    )
    op.execute(
        f"""
        CREATE TRIGGER {STALE_TRIGGER}
        AFTER UPDATE OF size_bytes, modified_time_ns ON inventory_records
        WHEN OLD.size_bytes IS NOT NEW.size_bytes
            OR OLD.modified_time_ns IS NOT NEW.modified_time_ns
        BEGIN
            DELETE FROM cover_facts WHERE inventory_record_id = NEW.id;
        END
        """  # nosec B608 # only the fixed trigger name is interpolated
    )


def downgrade() -> None:
    """Derived facts, read again from the files: the trigger and the table are dropped."""

    op.execute(f"DROP TRIGGER IF EXISTS {STALE_TRIGGER}")
    op.execute("DROP TABLE IF EXISTS cover_facts")
