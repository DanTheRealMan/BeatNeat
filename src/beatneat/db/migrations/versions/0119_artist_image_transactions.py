"""Preserve exact review, publication and Undo evidence for artist artwork."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0119_artist_image_transactions"
down_revision = "0118_plex_playlist_recipes"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "artist_image_events"
_PHASES = (
    "'PREVIEWED','INTENT_RECORDED','PREPARED','COMMITTED','ABORTED',"
    "'UNDO_INTENT','UNDO_PREPARED','UNDO_ABORTED','UNDONE','RECOVERY_REQUIRED'"
)
_SHAPE = (
    "length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*' "
    "AND event_index BETWEEN 1 AND 64 "
    f"AND phase IN ({_PHASES}) "
    "AND length(target_key) BETWEEN 1 AND 8192 "
    "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
    "AND length(plan_document) BETWEEN 2 AND 65536 "
    "AND json_valid(details_document) AND json_type(details_document) = 'object' "
    "AND length(details_document) BETWEEN 2 AND 65536 "
    "AND COALESCE((json_extract(plan_document, '$.version') = 1 "
    "AND json_extract(plan_document, '$.kind') IN ('folder','plex') "
    "AND json_type(plan_document, '$.owner') = 'object' "
    "AND json_type(plan_document, '$.image') = 'object' "
    "AND json_type(plan_document, '$.image.license_restricted') = 'false' "
    "AND json_type(plan_document, '$.personal_use_confirmed') IN ('true','false') "
    "AND (json_type(plan_document, '$.personal_use_confirmed') = 'true' "
    " OR (json_type(plan_document, '$.image.license_name') = 'text' "
    "  AND json_extract(plan_document, '$.image.license_name') "
    "   NOT IN ('Licence not stated','Creative Commons (terms unspecified)'))) "
    "AND length(json_extract(plan_document, '$.image.artist_id')) = 36 "
    "AND json_extract(plan_document, '$.image.artist_id') NOT GLOB '*[^0-9a-f-]*' "
    "AND json_extract(plan_document, '$.image.provider') IN ('fanarttv','theaudiodb','wikimedia') "
    "AND ("
    " (json_extract(plan_document, '$.kind') = 'folder' AND target_key GLOB 'folder:*'"
    "  AND json_type(plan_document, '$.library_root') = 'text')"
    " OR (json_extract(plan_document, '$.kind') = 'plex' AND target_key GLOB 'plex:*'"
    "  AND json_type(plan_document, '$.existing') = 'object')"
    ") "
    "AND json_type(plan_document, '$.existing') IN ('null','object') "
    "AND json_type(plan_document, '$.backup_root') = 'text' "
    "AND json_type(plan_document, '$.target') = 'text' "
    "AND json_extract(plan_document, '$.target_key') = target_key "
    "AND json_type(plan_document, '$.size_bytes') = 'integer' "
    "AND json_extract(plan_document, '$.size_bytes') BETWEEN 1 AND 10000000 "
    "AND length(json_extract(plan_document, '$.sha256')) = 64 "
    "AND json_extract(plan_document, '$.sha256') NOT GLOB '*[^0-9a-f]*'), 0)"
)
_INSERT_GUARD = """
CREATE TRIGGER artist_image_events_insert_guard BEFORE INSERT ON artist_image_events
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NEW.event_index = 1 AND NEW.phase != 'PREVIEWED'
        THEN RAISE(ABORT, 'An artist image transaction requires a preview') END;
    SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
        SELECT 1 FROM artist_image_events AS previous
        WHERE previous.operation_id = NEW.operation_id
          AND previous.event_index = NEW.event_index - 1
          AND previous.plan_document = NEW.plan_document
          AND previous.target_key = NEW.target_key
          AND NEW.occurred_at >= previous.occurred_at
          AND (
            (previous.phase = 'PREVIEWED' AND NEW.phase = 'INTENT_RECORDED')
            OR (previous.phase = 'INTENT_RECORDED'
                AND NEW.phase IN ('PREPARED','ABORTED','RECOVERY_REQUIRED'))
            OR (previous.phase = 'PREPARED'
                AND NEW.phase IN ('COMMITTED','ABORTED','RECOVERY_REQUIRED'))
            OR (previous.phase IN ('COMMITTED','UNDO_ABORTED') AND NEW.phase = 'UNDO_INTENT')
            OR (previous.phase = 'UNDO_INTENT'
                AND NEW.phase IN ('UNDO_PREPARED','UNDO_ABORTED','RECOVERY_REQUIRED'))
            OR (previous.phase = 'UNDO_PREPARED'
                AND NEW.phase IN ('UNDONE','UNDO_ABORTED','RECOVERY_REQUIRED'))
          )
    ) THEN RAISE(ABORT, 'The artist image event must follow its immutable plan and phase') END;
    SELECT CASE WHEN NEW.phase = 'INTENT_RECORDED' AND NOT EXISTS (
        SELECT 1 FROM artist_image_events AS preview
        WHERE preview.operation_id = NEW.operation_id AND preview.phase = 'PREVIEWED'
          AND preview.occurred_at > CAST(strftime('%s', 'now') AS INTEGER) - 1200
          AND preview.occurred_at <= CAST(strftime('%s', 'now') AS INTEGER)
          AND NOT EXISTS (
              SELECT 1 FROM artist_image_events AS newer
              WHERE newer.phase = 'PREVIEWED' AND newer.target_key = NEW.target_key
                AND newer.sequence > preview.sequence
          )
    ) THEN RAISE(ABORT, 'The artist image write requires its most recent preview') END;
    SELECT CASE WHEN NEW.phase IN ('INTENT_RECORDED','UNDO_INTENT') AND EXISTS (
        SELECT 1 FROM artist_image_events AS active
        WHERE active.target_key = NEW.target_key AND active.operation_id != NEW.operation_id
          AND active.phase IN ('INTENT_RECORDED','PREPARED','UNDO_INTENT','UNDO_PREPARED',
                               'RECOVERY_REQUIRED')
          AND NOT EXISTS (
              SELECT 1 FROM artist_image_events AS later
              WHERE later.operation_id = active.operation_id
                AND later.event_index > active.event_index
          )
    ) THEN RAISE(ABORT, 'An artist image transaction is already in progress') END;
    SELECT CASE WHEN NEW.phase = 'PREPARED' AND NOT COALESCE((
        json_type(NEW.details_document, '$.stage.device') = 'integer'
        AND json_type(NEW.details_document, '$.stage.inode') = 'integer'
        AND json_type(NEW.details_document, '$.stage.identity.modified_time_ns') = 'integer'
        AND json_extract(NEW.details_document, '$.stage.identity.size_bytes')
            = json_extract(NEW.plan_document, '$.size_bytes')
        AND json_extract(NEW.details_document, '$.stage.identity.sha256_hex')
            = json_extract(NEW.plan_document, '$.sha256')
    ), 0) THEN RAISE(ABORT, 'artist image publication requires exact staged evidence') END;
    SELECT CASE WHEN NEW.target_key GLOB 'plex:*' AND NEW.phase = 'PREPARED' AND NOT COALESCE((
        json_type(NEW.details_document, '$.original.device') = 'integer'
        AND json_type(NEW.details_document, '$.original.inode') = 'integer'
        AND json_extract(NEW.details_document, '$.original.identity.size_bytes')
            = json_extract(NEW.plan_document, '$.existing.identity.size_bytes')
        AND json_extract(NEW.details_document, '$.original.identity.sha256_hex')
            = json_extract(NEW.plan_document, '$.existing.identity.sha256_hex')
    ), 0) THEN RAISE(ABORT, 'Plex artist image publication requires the original backup') END;
    SELECT CASE WHEN NEW.target_key GLOB 'plex:*' AND NEW.phase = 'COMMITTED' AND NOT COALESCE((
        json_extract(NEW.details_document, '$.poster.pixel_sha256')
            = json_extract(NEW.plan_document, '$.pixel_sha256')
        AND json_extract(NEW.details_document, '$.poster.selection_sha256')
            != json_extract(NEW.plan_document, '$.existing.selection_sha256')
        AND length(json_extract(NEW.details_document, '$.poster.identity.sha256_hex')) = 64
        AND json_extract(NEW.details_document, '$.poster.identity.sha256_hex')
            NOT GLOB '*[^0-9a-f]*'
    ), 0) THEN RAISE(ABORT, 'Plex artist image publication needs exact read-back evidence') END;
    SELECT CASE WHEN NEW.target_key GLOB 'plex:*' AND NEW.phase = 'UNDONE' AND NOT COALESCE((
        json_extract(NEW.details_document, '$.poster.identity.size_bytes')
            = json_extract(NEW.plan_document, '$.existing.identity.size_bytes')
        AND json_extract(NEW.details_document, '$.poster.identity.sha256_hex')
            = json_extract(NEW.plan_document, '$.existing.identity.sha256_hex')
    ), 0) THEN RAISE(ABORT, 'Plex artist image Undo needs exact read-back evidence') END;
    SELECT CASE WHEN NEW.phase = 'UNDO_PREPARED' AND NOT COALESCE((
        json_type(NEW.details_document, '$.safety.device') = 'integer'
        AND json_type(NEW.details_document, '$.safety.inode') = 'integer'
        AND json_extract(NEW.details_document, '$.safety.identity.size_bytes')
            = json_extract(NEW.plan_document, '$.size_bytes')
        AND json_extract(NEW.details_document, '$.safety.identity.sha256_hex')
            = json_extract(NEW.plan_document, '$.sha256')
        AND (
            (json_type(NEW.plan_document, '$.existing') = 'null'
             AND json_type(NEW.details_document, '$.restore') = 'null')
            OR
            (json_type(NEW.plan_document, '$.existing') = 'object'
             AND json_type(NEW.details_document, '$.restore.device') = 'integer'
             AND json_type(NEW.details_document, '$.restore.inode') = 'integer'
             AND json_extract(NEW.details_document, '$.restore.identity.size_bytes')
                = json_extract(NEW.plan_document, '$.existing.identity.size_bytes')
             AND json_extract(NEW.details_document, '$.restore.identity.sha256_hex')
                = json_extract(NEW.plan_document, '$.existing.identity.sha256_hex'))
        )
    ), 0) THEN RAISE(ABORT, 'artist image Undo requires exact saved and restore evidence') END;
END
"""


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(24), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("details_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_artist_image_event"),
        sa.CheckConstraint(_SHAPE, name="ck_artist_image_event_shape"),
    )
    op.create_index("ix_artist_image_target_phase", _TABLE, ["target_key", "phase", "sequence"])
    op.execute(_INSERT_GUARD)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER artist_image_events_{action.lower()}_guard "
            f"BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'Artist image events are append-only'); END"
        )


def downgrade() -> None:
    executed = op.get_bind().exec_driver_sql(
        "SELECT 1 FROM artist_image_events WHERE phase != 'PREVIEWED' LIMIT 1"
    )
    if executed.first() is not None:
        raise RuntimeError(
            "Downgrade would discard Plex artist image transaction and Undo evidence."
        )
    op.drop_table(_TABLE)
