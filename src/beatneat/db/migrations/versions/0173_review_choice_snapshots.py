"""Retain the owner's approval choices and the tags that settled research."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0173_review_choice_snapshots"
down_revision = "0172_operation_run_pause_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.add_column("review_decisions", sa.Column("review_choices_json", sa.Text()))
    op.add_column("identification_runs", sa.Column("settled_values_json", sa.Text()))
    op.execute(
        """
        CREATE TRIGGER review_decisions_choices_guard
        BEFORE INSERT ON review_decisions
        FOR EACH ROW
        WHEN NEW.review_choices_json IS NOT NULL AND CASE
            WHEN NEW.decision <> 'approved' OR NOT json_valid(NEW.review_choices_json) THEN 1
            WHEN json_type(NEW.review_choices_json) <> 'object' THEN 1
            WHEN json_type(NEW.review_choices_json, '$.keep') IS NOT 'array' THEN 1
            ELSE EXISTS (
                SELECT 1 FROM json_each(NEW.review_choices_json, '$.keep')
                WHERE type <> 'text' OR value NOT IN (
                    'title', 'artist', 'album', 'date', 'genre', 'composer', 'producer', 'publisher'
                )
            )
            OR (
                json_type(NEW.review_choices_json, '$.date') IS NOT 'null'
                AND (
                    json_type(NEW.review_choices_json, '$.date') IS NOT 'text'
                    OR json_extract(NEW.review_choices_json, '$.date') IS NOT NEW.proposed_date
                )
            )
        END
        BEGIN
            SELECT RAISE(ABORT, 'Review choices must match the approved values');
        END
        """
    )
    # The old schema cannot reconstruct past tag values. Use the most recent inspected tags for
    # tracks already settled under a current completed run so a subsequent scan can compare them.
    # Start with current inventory, then look up the matching active run by primary key.
    op.execute(
        """
        UPDATE identification_runs AS run INDEXED BY sqlite_autoindex_identification_runs_1
        SET settled_values_json = (
            SELECT json_array(i.title, i.artist, i.album, i.date, i.genre, i.composer,
                              i.producer, i.publisher)
            FROM inventory_records AS i WHERE i.id = run.inventory_record_id
        )
        WHERE run.id IN (
            SELECT active.id
            FROM inventory_records AS i INDEXED BY ix_inventory_records_current_run
            CROSS JOIN identification_runs AS active
              INDEXED BY sqlite_autoindex_identification_runs_1
              ON active.id = i.current_identification_run_id AND active.inventory_record_id = i.id
            WHERE i.current_identification_run_id IS NOT NULL AND active.status = 'completed'
              AND i.review_state = 'not_ready'
              AND i.identification_state = 'identified'
        )
        """
    )


def downgrade() -> None:
    chosen = op.get_bind().execute(
        sa.text(
            "SELECT 1 FROM review_decisions WHERE review_choices_json IS NOT NULL "
            "AND (json_array_length(review_choices_json, '$.keep') > 0 "
            "OR json_type(review_choices_json, '$.date') = 'text') LIMIT 1"
        )
    )
    if chosen.first() is not None:
        raise RuntimeError("Downgrade would discard saved Review choices.")
    op.execute("DROP TRIGGER review_decisions_choices_guard")
    op.drop_column("review_decisions", "review_choices_json")
    op.drop_column("identification_runs", "settled_values_json")
