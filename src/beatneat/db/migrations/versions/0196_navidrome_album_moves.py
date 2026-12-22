"""Include albums moved without copies in Navidrome's journal positions."""

from alembic import op

revision = "0196_navidrome_album_moves"
down_revision = "0195_rename_move_receipts"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    # No earlier proof covered this journal, including moves recovered before the upgrade.
    op.execute("""
        UPDATE navidrome_scan_state
        SET starting_positions = json_set(starting_positions, '$.album_move_events', 0),
            covered_positions = json_set(covered_positions, '$.album_move_events', 0)
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE navidrome_scan_state
        SET starting_positions = json_remove(starting_positions, '$.album_move_events'),
            covered_positions = json_remove(covered_positions, '$.album_move_events')
    """)
