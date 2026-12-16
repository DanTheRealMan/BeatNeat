"""Freeze independent release-field Keep choices on a Review approval."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0109_review_release_keeps"
down_revision = "0108_full_auto_album_undo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    op.add_column(
        "review_decisions",
        sa.Column("kept_release_values_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.execute(
        """
        CREATE TRIGGER review_decisions_release_keeps_guard
        BEFORE INSERT ON review_decisions
        FOR EACH ROW
        WHEN NEW.kept_release_values_json <> '{}'
          AND CASE
            WHEN NEW.decision <> 'approved' OR NEW.origin <> 'manual'
                 OR NOT json_valid(NEW.kept_release_values_json) THEN 1
            WHEN json_type(NEW.kept_release_values_json) <> 'object' THEN 1
            ELSE
                (json_type(NEW.kept_release_values_json, '$.track_number') IS NULL)
                    <> (json_type(NEW.kept_release_values_json, '$.track_total') IS NULL)
                OR (json_type(NEW.kept_release_values_json, '$.disc_number') IS NULL)
                    <> (json_type(NEW.kept_release_values_json, '$.disc_total') IS NULL)
                OR EXISTS (
                    SELECT 1 FROM json_each(NEW.kept_release_values_json)
                    GROUP BY key HAVING count(*) > 1
                )
                OR NOT EXISTS (
                    SELECT 1 FROM inventory_records AS i
                    WHERE i.id = NEW.inventory_record_id AND NOT EXISTS (
                        SELECT 1 FROM json_each(NEW.kept_release_values_json) AS kept
                        WHERE CASE kept.key
                            WHEN 'album_artist' THEN kept.type NOT IN ('text', 'null')
                                OR kept.value IS NOT i.album_artist
                            WHEN 'track_number' THEN kept.type NOT IN ('integer', 'null')
                                OR kept.value IS NOT
                                    CASE WHEN typeof(i.track_number) = 'integer'
                                        AND i.track_number BETWEEN 1 AND 9999
                                        THEN i.track_number END
                            WHEN 'track_total' THEN kept.type NOT IN ('integer', 'null')
                                OR kept.value IS NOT
                                    CASE WHEN typeof(i.track_number) = 'integer'
                                        AND i.track_number BETWEEN 1 AND 9999
                                        AND typeof(i.track_total) = 'integer'
                                        AND i.track_total BETWEEN i.track_number AND 9999
                                        THEN i.track_total END
                            WHEN 'disc_number' THEN kept.type NOT IN ('integer', 'null')
                                OR kept.value IS NOT
                                    CASE WHEN typeof(i.disc_number) = 'integer'
                                        AND i.disc_number BETWEEN 1 AND 9999
                                        THEN i.disc_number END
                            WHEN 'disc_total' THEN kept.type NOT IN ('integer', 'null')
                                OR kept.value IS NOT
                                    CASE WHEN typeof(i.disc_number) = 'integer'
                                        AND i.disc_number BETWEEN 1 AND 9999
                                        AND typeof(i.disc_total) = 'integer'
                                        AND i.disc_total BETWEEN i.disc_number AND 9999
                                        THEN i.disc_total END
                            ELSE 1
                        END
                    )
                )
          END
        BEGIN
            SELECT RAISE(ABORT, 'release Keep choices must match the reviewed current values');
        END
        """
    )
    op.execute(
        """
        CREATE TRIGGER review_execution_snapshots_release_keeps_guard
        BEFORE INSERT ON review_execution_snapshots
        FOR EACH ROW
        WHEN EXISTS (
            SELECT 1 FROM review_decisions AS decision
            JOIN json_each(decision.kept_release_values_json) AS kept
            WHERE decision.id = NEW.decision_id
              AND (
                kept.type IS NOT json_type(
                    mp3_cleaner_document(NEW.manifest_document), '$.managed_values.' || kept.key
                )
                OR kept.value IS NOT
                    json_extract(
                        mp3_cleaner_document(NEW.manifest_document), '$.managed_values.' || kept.key
                    )
              )
        )
        BEGIN
            SELECT RAISE(ABORT, 'execution snapshot must retain the exact approved release values');
        END
        """
    )


def downgrade() -> None:
    decided = op.get_bind().execute(
        sa.text("SELECT 1 FROM review_decisions WHERE kept_release_values_json <> '{}' LIMIT 1")
    )
    if decided.first() is not None:
        raise RuntimeError("Downgrade would discard exact release-field Review choices.")
    op.execute("DROP TRIGGER review_execution_snapshots_release_keeps_guard")
    op.execute("DROP TRIGGER review_decisions_release_keeps_guard")
    op.drop_column("review_decisions", "kept_release_values_json")
