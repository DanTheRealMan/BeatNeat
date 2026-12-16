"""Track distinct inventory changes since a completed Library check-up.

Revision ID: 0120_checkup_file_changes
Revises: 0119_artist_image_transactions

The derived change clock and counts carry no media, preview, or Undo authority.
A deleted inventory row still counts once until a later check-up covers it.
"""

from __future__ import annotations

from alembic import op

revision = "0120_checkup_file_changes"
down_revision = "0119_artist_image_transactions"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_CREATE_CLOCK = """
CREATE TABLE library_checkup_file_clock (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    generation INTEGER NOT NULL DEFAULT 0 CHECK (generation >= 0),
    changed_at TEXT,
    checked_generation INTEGER CHECK (checked_generation BETWEEN 0 AND generation),
    checked_at TEXT,
    checked_scope_generation INTEGER CHECK (checked_scope_generation >= 0),
    checks INTEGER NOT NULL DEFAULT 0 CHECK (checks >= 0),
    scope_tracks INTEGER NOT NULL DEFAULT 0 CHECK (scope_tracks >= 0),
    elapsed_seconds INTEGER NOT NULL DEFAULT 0 CHECK (elapsed_seconds >= 0)
)
"""

_CREATE_CHANGES = """
CREATE TABLE library_checkup_changed_files (
    inventory_id INTEGER PRIMARY KEY,
    generation INTEGER NOT NULL CHECK (generation > 0)
)
"""

_EVENT_BODY = """
UPDATE library_checkup_file_clock
   SET generation = generation + 1,
       changed_at = strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now')
 WHERE singleton = 1;
INSERT INTO library_checkup_changed_files (inventory_id, generation)
SELECT {row}.id, generation FROM library_checkup_file_clock WHERE singleton = 1
ON CONFLICT(inventory_id) DO UPDATE SET generation = excluded.generation;
"""


def upgrade() -> None:
    op.execute(_CREATE_CLOCK)
    op.execute("INSERT INTO library_checkup_file_clock (singleton) VALUES (1)")
    op.execute(_CREATE_CHANGES)
    op.execute(
        "CREATE INDEX ix_checkup_changed_file_generation "
        "ON library_checkup_changed_files (generation)"
    )
    for event, row in (("INSERT", "NEW"), ("DELETE", "OLD")):
        op.execute(
            f"CREATE TRIGGER trg_checkup_files_{event.lower()} AFTER {event} "
            f"ON inventory_records BEGIN {_EVENT_BODY.format(row=row)} END"
        )
    op.execute(
        "CREATE TRIGGER trg_checkup_files_update "
        "AFTER UPDATE OF path, normalized_path, filename, size_bytes, modified_time_ns, status "
        "ON inventory_records WHEN OLD.path IS NOT NEW.path "
        "OR OLD.normalized_path IS NOT NEW.normalized_path OR OLD.filename IS NOT NEW.filename "
        "OR OLD.size_bytes IS NOT NEW.size_bytes "
        "OR OLD.modified_time_ns IS NOT NEW.modified_time_ns "
        "OR (OLD.status = 'unavailable') IS NOT (NEW.status = 'unavailable') "
        "OR (OLD.status = 'error') IS NOT (NEW.status = 'error') "
        f"BEGIN {_EVENT_BODY.format(row='NEW')} END"
    )


def downgrade() -> None:
    for event in ("insert", "update", "delete"):
        op.execute(f"DROP TRIGGER trg_checkup_files_{event}")
    op.execute("DROP TABLE library_checkup_changed_files")
    op.execute("DROP TABLE library_checkup_file_clock")
