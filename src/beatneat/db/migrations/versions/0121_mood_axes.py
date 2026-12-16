"""Store source-bound Energy and Valence measurements and Review selections."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0121_mood_axes"
down_revision = "0120_checkup_file_changes"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "track_mood_observations"
_POLARITIES = {"energy": "'Low', 'High'", "valence": "'Negative', 'Positive'"}


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column(
            "track_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("review_id", sa.Text(), nullable=False),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("energy_raw", sa.Float()),
        sa.Column("energy_band", sa.Text()),
        sa.Column("energy_confidence", sa.Float()),
        sa.Column("valence_raw", sa.Float()),
        sa.Column("valence_band", sa.Text()),
        sa.Column("valence_confidence", sa.Float()),
        sa.Column("mood", sa.Text()),
        sa.Column("mood_confidence", sa.Float()),
        sa.Column("confirmed_energy", sa.Text()),
        sa.Column("confirmed_valence", sa.Text()),
        sa.CheckConstraint(
            "size_bytes > 0 AND modified_time_ns >= 0 AND length(sha256) = 64 "
            "AND sha256 NOT GLOB '*[^0-9a-f]*' AND length(review_id) = 32 "
            "AND review_id NOT GLOB '*[^0-9a-f]*' AND length(profile) BETWEEN 1 AND 128",
            name="ck_track_mood_identity",
        ),
        *(
            sa.CheckConstraint(
                f"({axis}_raw IS NULL) = ({axis}_confidence IS NULL) "
                f"AND ({axis}_raw IS NULL OR {axis}_raw BETWEEN -1e100 AND 1e100) "
                f"AND ({axis}_confidence IS NULL OR {axis}_confidence BETWEEN 0 AND 1) "
                f"AND ({axis}_band IS NULL OR ({axis}_band IN ({bands}) "
                f"AND COALESCE({axis}_confidence >= 0.8, 0))) "
                f"AND (confirmed_{axis} IS NULL OR confirmed_{axis} IN ({bands}))",
                name=f"ck_track_mood_{axis}",
            )
            for axis, bands in _POLARITIES.items()
        ),
        sa.CheckConstraint(
            "(mood_confidence IS NULL OR mood_confidence BETWEEN 0 AND 1) "
            "AND (mood IS NULL OR (mood IN ('Upbeat','Tense','Calm','Melancholy') "
            "AND COALESCE(mood_confidence >= 0.8, 0)))",
            name="ck_track_mood_label",
        ),
    )
    for axis in _POLARITIES:
        op.create_index(
            f"ix_track_mood_{axis}",
            _TABLE,
            [f"confirmed_{axis}", "track_id"],
            sqlite_where=sa.text(f"confirmed_{axis} IS NOT NULL"),
        )
    op.create_index(
        "ix_track_mood_review",
        _TABLE,
        ["track_id"],
        sqlite_where=sa.text(
            "(energy_confidence < 0.8 AND confirmed_energy IS NULL) "
            "OR (valence_confidence < 0.8 AND confirmed_valence IS NULL)"
        ),
    )
    op.execute("""
        CREATE TRIGGER trg_inventory_mood_invalidate
        AFTER UPDATE OF path, size_bytes, modified_time_ns ON inventory_records
        FOR EACH ROW WHEN NEW.path <> OLD.path OR NEW.size_bytes <> OLD.size_bytes
             OR NEW.modified_time_ns <> OLD.modified_time_ns
        BEGIN
            DELETE FROM track_mood_observations WHERE track_id = NEW.id;
        END
    """)
    for event in ("INSERT", "UPDATE"):
        op.execute(
            sa.DDL(  # type: ignore[no-untyped-call]
                """
                CREATE TRIGGER trg_track_mood_source_%(action)s
                BEFORE %(event)s ON track_mood_observations
                FOR EACH ROW WHEN NOT EXISTS (
                    SELECT 1 FROM inventory_records WHERE id = NEW.track_id
                         AND size_bytes = NEW.size_bytes AND modified_time_ns = NEW.modified_time_ns
                )
                BEGIN
                    SELECT RAISE(ABORT, 'the inventory source snapshot changed');
                END
                """,
                context={"action": event.lower(), "event": event},
            )
        )


def downgrade() -> None:
    observation = sa.select(sa.literal(1)).select_from(sa.table(_TABLE))
    if op.get_bind().scalar(sa.select(observation.exists())):
        raise RuntimeError("A downgrade would discard local mood measurements and Review choices.")
    op.execute("DROP TRIGGER trg_inventory_mood_invalidate")
    op.drop_table(_TABLE)
