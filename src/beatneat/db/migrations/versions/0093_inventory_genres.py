"""Every genre of a track in the inventory (0.8.36, part LM).

Revision ID: 0093_inventory_genres
Revises: 0092_schema_converge

Rulings (dp)-(dr) let a track carry several genres. The inventory kept a file's first genre
only (``inventory_records.genre``), so a file with "Soft Rock" and "Folk Rock" (ID3v2.4's
separate values, several Vorbis GENRE fields, several MP4 ``©gen`` values) counted as Soft Rock
alone in Analytics, the Albums view and the genre repair.

``inventory_records.genres`` holds every genre a read of the file found, in order, as a JSON
array (``domain/genre_values``: the container's values, each split at ";" and NUL); ``[]`` when
the file has none. ``genre`` keeps the first stored value exactly as before, so every reader of
the first genre works unchanged. NULL means the row was read before 0.8.36: a scan fills it when
the file changes, and ``library.genres.read`` reads the genres of every such row (a read of the
tags only, in the background).

The column is added with SQLite's ``ALTER TABLE ... ADD COLUMN`` (no row is rewritten) and a
plain-SQL CHECK (``json_valid``), so plain SQLite still checks the file. Downgrade drops it
(SQLite rewrites the table once).

The revision's number is :data:`NUMBER`; its tests find it by its name (``_inventory_genres``).
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

from alembic import op

_LOG = logging.getLogger("mp3_cleaner.db.migrations")

NUMBER = "0093"
NAME = "inventory_genres"
revision = f"{NUMBER}_{NAME}"
down_revision = "0092_schema_converge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# One added column, no row or foreign key changed: the start skips its whole-database
# foreign-key check after this revision (db/engine.py).
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "inventory_records"
COLUMN = "genres"
DEFINITION = (
    f"{COLUMN} TEXT CONSTRAINT ck_inventory_records_genres_json "
    f"CHECK ({COLUMN} IS NULL OR json_valid({COLUMN}))"
)


def _columns() -> set[str]:
    bind = op.get_bind()
    return {str(row[1]) for row in bind.exec_driver_sql(f"PRAGMA table_xinfo({TABLE})")}


def upgrade() -> None:
    started = time.perf_counter()
    if COLUMN not in _columns():
        op.get_bind().exec_driver_sql(f"ALTER TABLE {TABLE} ADD COLUMN {DEFINITION}")
    _LOG.info(
        "Migration %s: inventory_records.genres added (%.3f s)",
        revision,
        time.perf_counter() - started,
    )


def downgrade() -> None:
    started = time.perf_counter()
    if COLUMN in _columns():
        op.get_bind().exec_driver_sql(f"ALTER TABLE {TABLE} DROP COLUMN {COLUMN}")
    _LOG.info(
        "Migration %s downgrade: inventory_records.genres dropped (%.3f s)",
        revision,
        time.perf_counter() - started,
    )
