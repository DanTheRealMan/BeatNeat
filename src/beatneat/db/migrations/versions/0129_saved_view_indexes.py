"""Index the common Saved Views sorts and track custom projection changes."""

from __future__ import annotations

from alembic import op

revision = "0129_saved_view_indexes"
down_revision = "0127_custom_tag_values"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_inventory_saved_view_title ON inventory_records (coalesce(title, ''), id)"
    )
    op.execute(
        "CREATE INDEX ix_inventory_saved_view_artist "
        "ON inventory_records (coalesce(artist, ''), id)"
    )
    op.execute(
        "CREATE INDEX ix_inventory_saved_view_album ON inventory_records (coalesce(album, ''), id)"
    )
    op.execute(
        "CREATE TABLE saved_view_custom_generation ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), "
        "generation INTEGER NOT NULL CHECK (typeof(generation) = 'integer' AND generation >= 0))"
    )
    op.execute("INSERT INTO saved_view_custom_generation (id, generation) VALUES (1, 0)")
    op.execute(
        "CREATE TRIGGER trg_saved_view_custom_insert "
        "AFTER INSERT ON inventory_custom_tag_values BEGIN "
        "UPDATE saved_view_custom_generation SET generation = generation + 1 WHERE id = 1; END"
    )
    op.execute(
        "CREATE TRIGGER trg_saved_view_custom_update "
        "AFTER UPDATE ON inventory_custom_tag_values "
        "WHEN OLD.inventory_record_id IS NOT NEW.inventory_record_id "
        "OR OLD.normalized_path IS NOT NEW.normalized_path "
        "OR OLD.size_bytes IS NOT NEW.size_bytes "
        "OR OLD.modified_time_ns IS NOT NEW.modified_time_ns "
        "OR OLD.document IS NOT NEW.document BEGIN "
        "UPDATE saved_view_custom_generation SET generation = generation + 1 WHERE id = 1; END"
    )
    op.execute(
        "CREATE TRIGGER trg_saved_view_custom_delete "
        "AFTER DELETE ON inventory_custom_tag_values BEGIN "
        "UPDATE saved_view_custom_generation SET generation = generation + 1 WHERE id = 1; END"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER trg_saved_view_custom_delete")
    op.execute("DROP TRIGGER trg_saved_view_custom_update")
    op.execute("DROP TRIGGER trg_saved_view_custom_insert")
    op.drop_table("saved_view_custom_generation")
    op.drop_index("ix_inventory_saved_view_album", table_name="inventory_records")
    op.drop_index("ix_inventory_saved_view_artist", table_name="inventory_records")
    op.drop_index("ix_inventory_saved_view_title", table_name="inventory_records")
