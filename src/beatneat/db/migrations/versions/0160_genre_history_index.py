"""Cover the Genres over time reads of the Library's tracks and original years with indexes.

Revision ID: 0160_genre_history_index
Revises: 0150_media_server_follow_up

Genres over time reads every Library track once per data version (``application/genre_history/
cube``): its genre tags, years, album and artist names, under the Library's scope. Without an index
that read walks the whole ``inventory_records`` table, whose rows carry the fingerprints and audit
documents too: about 650 MB of pages spread through a 12 GB database, 95 to 126 s on the
production copy when the file is not in the operating system's cache. This index holds just the
columns the read and its scope compare, so SQLite answers it from the index alone (a covering
index scan: about 45 MB, written in one sorted pass).

The original release years (the section's default year) come from the applied matches: their
status index finds them, then each match's own row is read, about 49,000 rows scattered through
the largest table (80 s cold on the production copy). ``ix_candidates_applied_original`` holds
each match's status, track and original date (about 15 MB), so the applied matches come in track
order from it alone too. (A partial index on the applied matches would be smaller, but SQLite
does not use one for a query that names the status through a bound parameter.)

0.8.63 composed it above its own 0150_media_server_follow_up, itself above 0.8.62's last
revision 0140_plugins (0160 was built on 0136_browser_apply_consent; its number stayed 0160,
only ``down_revision`` changed). Writes pay for it only when one of these columns changes. It
has nothing to refuse a downgrade for: its indexes are made again from the tables, and the
database's identifier only keys what Genres over time remembers.

**A retry always completes.** SQLite's migrations here run each ``CREATE INDEX`` on its own (the
DDL is not one transaction), so when the second index fails (the sorter out of disk), the first
stays while the database is still at 0150, and the next start would stop on "already exists".
Each index is therefore made only when missing: one of the same name and definition (columns,
table, not unique, not partial) is kept, one of the same name and another definition is dropped
and made again.

**The database's identity** (``database-identity-v1`` in ``app_settings``: ``{"version": 1,
"id": <random>}``, made once). Genres over time keys what it remembers (in memory and in the
cache folder) by it as well as the path and the change generations, so another database put at
the same path, even copied over the file in place, is never answered from the first one's read.
Copies of a database (backups, restores) keep its identity, which is right: their change
generations tell them apart.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from alembic import op
from sqlalchemy.engine import Connection

revision = "0160_genre_history_index"
down_revision = "0150_media_server_follow_up"
branch_labels = None
depends_on = None
# Indexes and one settings row are added: no references change.
FOREIGN_KEY_CHECK_AFTER = False

INDEX = "ix_inventory_genre_history"
COLUMNS = (
    "status",
    "normalized_path",
    "filename",
    "year",
    "date",
    "discovered_at",
    "artist",
    "album_artist",
    "album",
    "genre",
    "genres",
)

ORIGINAL_INDEX = "ix_candidates_applied_original"
ORIGINAL_COLUMNS = ("status", "inventory_record_id", "original_release_date")
IDENTITY_KEY = "database-identity-v1"


def _existing(bind: Connection, name: str) -> tuple[str, tuple[str, ...], str] | None:
    """The table, columns and text of the index ``name``; None when there is none."""

    row = bind.exec_driver_sql(
        "SELECT tbl_name, sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
    ).first()
    if row is None:
        return None
    columns = tuple(str(item[2]) for item in bind.exec_driver_sql(f'PRAGMA index_info("{name}")'))
    return str(row[0]), columns, str(row[1] or "")


def _ensure_index(name: str, table: str, columns: Sequence[str]) -> None:
    """Make the index, keeping one an earlier, failed attempt left that is already right."""

    bind = op.get_bind()
    found = _existing(bind, name)
    if found is not None:
        found_table, found_columns, sql = found
        words = " ".join(sql.upper().split())
        plain = words.startswith("CREATE INDEX ") and " WHERE " not in words
        if found_table == table and found_columns == tuple(columns) and plain:
            return
        op.drop_index(name, table_name=found_table)
    op.create_index(name, table, list(columns))


def _ensure_identity() -> None:
    bind = op.get_bind()
    present = bind.exec_driver_sql(
        "SELECT 1 FROM app_settings WHERE key = ?", (IDENTITY_KEY,)
    ).first()
    if present is not None:
        return
    bind.exec_driver_sql(
        "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
        (
            IDENTITY_KEY,
            json.dumps({"version": 1, "id": uuid.uuid4().hex}),
            datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f"),
        ),
    )


def upgrade() -> None:
    _ensure_index(INDEX, "inventory_records", COLUMNS)
    _ensure_index(ORIGINAL_INDEX, "identification_candidates", ORIGINAL_COLUMNS)
    _ensure_identity()


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DELETE FROM app_settings WHERE key = ?", (IDENTITY_KEY,))
    # 0.8.63 (T1002): each DROP commits on its own; a retried downgrade finds one gone.
    op.execute(f"DROP INDEX IF EXISTS {ORIGINAL_INDEX}")
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
