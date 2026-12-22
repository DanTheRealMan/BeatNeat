"""Order full decode saves and comparison results independently of wall clocks."""

from alembic import op

from beatneat.db.migrations.atomic import atomic_step

revision = "0197_decode_generation"
down_revision = "0196_navidrome_album_moves"
branch_labels = None
depends_on = None
# Only scalar columns and counter rows change. No references are added or rebuilt.
FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    op.execute("""
        ALTER TABLE decode_verifications ADD COLUMN generation INTEGER NOT NULL DEFAULT 0
        CHECK (typeof(generation) = 'integer' AND generation >= 0)
    """)
    op.execute("""
        ALTER TABLE file_comparisons ADD COLUMN generation INTEGER NOT NULL DEFAULT 0
        CHECK (typeof(generation) = 'integer' AND generation >= 0)
    """)
    op.execute("""
        INSERT INTO data_generations (name, generation)
        VALUES ('decode_full_saves', 0), ('comparison_saves', 0)
    """)


@atomic_step
def downgrade() -> None:
    op.execute("ALTER TABLE file_comparisons DROP COLUMN generation")
    op.execute("ALTER TABLE decode_verifications DROP COLUMN generation")
    op.execute("""
        DELETE FROM data_generations WHERE name IN ('decode_full_saves', 'comparison_saves')
    """)
