"""Journal reviewed album cover publication, recovery and Undo for one album folder."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

from mp3_cleaner.db.migrations.atomic import atomic_step

revision = "0180_album_cover_file_events"
down_revision = "0179_playlist_file_events"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "album_cover_file_events"


def _digest(document: str, key: str) -> str:
    value = f"json_extract({document}, '$.{key}')"
    return (
        f"json_type({document}, '$.{key}') = 'text' "
        f"AND length({value}) = 64 AND {value} NOT GLOB '*[^0-9a-f]*'"
    )


def _identity(document: str, key: str) -> str:
    return f"""
        json_type({document}, '$.{key}.path') = 'text'
        AND length(json_extract({document}, '$.{key}.path')) > 0
        AND json_type({document}, '$.{key}.modified_time_ns') = 'integer'
        AND json_type({document}, '$.{key}.size_bytes') = 'integer'
        AND json_extract({document}, '$.{key}.size_bytes') >= 1
        AND {_digest(document, f"{key}.sha256_hex")}
    """


def _snapshot(document: str, key: str) -> str:
    return f"""
        json_type({document}, '$.{key}.device') = 'integer'
        AND json_extract({document}, '$.{key}.device') >= 0
        AND json_type({document}, '$.{key}.inode') = 'integer'
        AND json_extract({document}, '$.{key}.inode') > 0
        AND {_identity(document, f"{key}.identity")}
    """


def _proof(key: str, *, previous: bool = False) -> str:
    size = "existing.identity.size_bytes" if previous else "size_bytes"
    digest = "existing.identity.sha256_hex" if previous else "sha256"
    return f"""
        {_snapshot("NEW.details_document", key)}
        AND json_extract(NEW.details_document, '$.{key}.identity.size_bytes')
            = json_extract(NEW.plan_document, '$.{size}')
        AND json_extract(NEW.details_document, '$.{key}.identity.sha256_hex')
            = json_extract(NEW.plan_document, '$.{digest}')
    """


_TARGET = "replace(json_extract(plan_document, '$.target'), char(92), '/')"
_DECISION = "json_extract(plan_document, '$.decision_id')"
_SHAPE = f"""
    sequence > 0 AND typeof(operation_id) = 'text'
    AND length(operation_id) = 32 AND operation_id NOT GLOB '*[^0-9a-f]*'
    AND typeof(event_index) = 'integer' AND event_index BETWEEN 1 AND 64
    AND typeof(occurred_at) = 'integer' AND occurred_at > 0
    AND phase IN ('PREVIEWED','INTENT_RECORDED','PREPARED','COMMITTED','ABORTED',
                  'UNDO_INTENT','UNDO_PREPARED','UNDO_ABORTED','UNDONE','RECOVERY_REQUIRED')
    AND target_key GLOB 'folder:?*' AND length(target_key) <= 8192
    AND typeof(plan_document) = 'text' AND length(plan_document) BETWEEN 2 AND 65536
    AND json_valid(plan_document) AND json_type(plan_document) = 'object'
    AND typeof(details_document) = 'text' AND length(details_document) BETWEEN 2 AND 65536
    AND json_valid(details_document) AND json_type(details_document) = 'object'
    AND COALESCE((
        json_type(plan_document, '$.version') = 'integer'
        AND json_extract(plan_document, '$.version') = 1
        AND json_extract(plan_document, '$.kind') = 'album_cover'
        AND json_extract(plan_document, '$.mime_type') = 'image/jpeg'
        AND json_type(plan_document, '$.album') = 'text'
        AND length(trim(json_extract(plan_document, '$.album'))) BETWEEN 1 AND 1024
        AND instr(json_extract(plan_document, '$.album'), '://') = 0
        AND json_type(plan_document, '$.device') = 'text'
        AND length(trim(json_extract(plan_document, '$.device'))) BETWEEN 1 AND 64
        AND instr(json_extract(plan_document, '$.device'), '://') = 0
        AND {_digest("plan_document", "mapping_sha256")}
        AND {_DECISION} GLOB '????????-????-????-????-????????????'
        AND replace({_DECISION}, '-', '') NOT GLOB '*[^0-9a-f]*'
        AND length(replace({_DECISION}, '-', '')) = 32
        AND {_identity("plan_document", "owner")}
        AND json_type(plan_document, '$.library_root') = 'text'
        AND length(json_extract(plan_document, '$.library_root')) > 0
        AND json_type(plan_document, '$.backup_root') = 'text'
        AND length(json_extract(plan_document, '$.backup_root')) > 0
        AND json_type(plan_document, '$.target') = 'text'
        AND json_extract(plan_document, '$.target_key') = target_key
        AND json_type(plan_document, '$.size_bytes') = 'integer'
        AND json_extract(plan_document, '$.size_bytes') BETWEEN 1 AND 25000000
        AND {_digest("plan_document", "sha256")}
        AND (
            (json_type(plan_document, '$.existing') = 'null' AND {_TARGET} GLOB '*/folder.jpg')
            OR (
                json_type(plan_document, '$.existing') = 'object'
                AND {_snapshot("plan_document", "existing")}
                AND json_extract(plan_document, '$.existing.identity.size_bytes') <= 25000000
                AND json_extract(plan_document, '$.existing.identity.path')
                    = json_extract(plan_document, '$.target')
                AND (
                    lower({_TARGET}) GLOB '*/folder.jpg' OR lower({_TARGET}) GLOB '*/folder.jpeg'
                    OR lower({_TARGET}) GLOB '*/cover.jpg' OR lower({_TARGET}) GLOB '*/cover.jpeg'
                )
            )
        )
    ), 0)
"""

_INSERT_GUARD = f"""
CREATE TRIGGER album_cover_file_events_insert_guard BEFORE INSERT ON album_cover_file_events
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NEW.sequence != -1 OR NEW.event_index != COALESCE((
        SELECT max(event_index) + 1 FROM album_cover_file_events
        WHERE operation_id = NEW.operation_id
    ), 1) THEN RAISE(ABORT, 'Album cover file events are append-only') END;
    SELECT CASE WHEN NEW.event_index = 1 AND NEW.phase != 'PREVIEWED'
        THEN RAISE(ABORT, 'An album cover transaction requires a preview') END;
    SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
        SELECT 1 FROM album_cover_file_events AS previous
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
    ) THEN RAISE(ABORT, 'The album cover event must follow its immutable plan and phase') END;
    SELECT CASE WHEN NEW.phase = 'INTENT_RECORDED' AND NOT EXISTS (
        SELECT 1 FROM album_cover_file_events AS preview
        WHERE preview.operation_id = NEW.operation_id AND preview.phase = 'PREVIEWED'
          AND preview.occurred_at > CAST(strftime('%s', 'now') AS INTEGER) - 1200
          AND preview.occurred_at <= CAST(strftime('%s', 'now') AS INTEGER)
          AND NOT EXISTS (
              SELECT 1 FROM album_cover_file_events AS newer
              WHERE newer.phase = 'PREVIEWED' AND newer.target_key = NEW.target_key
                AND newer.sequence > preview.sequence
          )
    ) THEN RAISE(ABORT, 'The album cover write requires its most recent preview') END;
    SELECT CASE WHEN NEW.phase IN ('INTENT_RECORDED','UNDO_INTENT') AND EXISTS (
        SELECT 1 FROM album_cover_file_events AS active
        WHERE active.target_key = NEW.target_key AND active.operation_id != NEW.operation_id
          AND active.phase IN ('INTENT_RECORDED','PREPARED','UNDO_INTENT','UNDO_PREPARED',
                               'RECOVERY_REQUIRED')
          AND NOT EXISTS (
              SELECT 1 FROM album_cover_file_events AS later
              WHERE later.operation_id = active.operation_id
                AND later.event_index > active.event_index
          )
    ) THEN RAISE(ABORT, 'An album cover transaction is already in progress') END;
    SELECT CASE WHEN NEW.phase = 'PREVIEWED' AND (
        (SELECT count(*) FROM json_each(NEW.plan_document)) !=
            CASE WHEN json_type(NEW.plan_document, '$.original_attributes') IS NULL
                THEN 15 ELSE 16 END
        OR (json_type(NEW.plan_document, '$.original_attributes') IS NOT NULL AND NOT COALESCE((
            json_type(NEW.plan_document, '$.existing') = 'object'
            AND json_type(NEW.plan_document, '$.original_attributes') = 'integer'
            AND json_extract(NEW.plan_document, '$.original_attributes') IN (2, 4, 6)
        ), 0))
        OR EXISTS (
            SELECT 1 FROM json_tree(NEW.plan_document) GROUP BY parent, key HAVING count(*) > 1
        )
    ) THEN RAISE(ABORT, 'Invalid album cover plan') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_tree(NEW.details_document) GROUP BY parent, key HAVING count(*) > 1
    ) THEN RAISE(ABORT, 'Invalid album cover proof') END;
    SELECT CASE WHEN NEW.phase = 'PREPARED' AND NOT COALESCE((
        {_proof("stage")}
    ), 0) THEN RAISE(ABORT, 'Album cover publication requires exact staged evidence') END;
    SELECT CASE WHEN NEW.phase = 'UNDO_PREPARED' AND NOT COALESCE((
        {_proof("safety")}
        AND (
            (json_type(NEW.plan_document, '$.existing') = 'null'
             AND json_type(NEW.details_document, '$.restore') = 'null')
            OR
            (json_type(NEW.plan_document, '$.existing') = 'object'
             AND {_proof("restore", previous=True)})
        )
    ), 0) THEN RAISE(ABORT, 'Album cover Undo requires exact saved and restore evidence') END;
END
"""  # nosec B608 - only fixed proof field names are interpolated


@atomic_step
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
        sa.UniqueConstraint("operation_id", "event_index", name="uq_album_cover_file_event"),
        sa.CheckConstraint(_SHAPE, name="ck_album_cover_file_event_shape"),
    )
    op.create_index("ix_album_cover_file_target_phase", _TABLE, ["target_key", "phase", "sequence"])
    # No entries predate this journal. Extend even disabled connections without
    # replacing an existing position or turning a missing proof into a scan.
    op.execute(
        """
        UPDATE navidrome_scan_state
        SET starting_positions = json_insert(starting_positions, '$.album_cover_file_events', 0),
            covered_positions = json_insert(covered_positions, '$.album_cover_file_events', 0)
        """
    )
    op.execute(_INSERT_GUARD)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER album_cover_file_events_{action.lower()}_guard "
            f"BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'Album cover file events are append-only'); END"
        )


def refuse_downgrade(bind: Connection) -> None:
    """Protect every journal entry, including previews, before any downgrade runs."""

    if bind.exec_driver_sql("SELECT 1 FROM album_cover_file_events LIMIT 1").first() is not None:
        raise RuntimeError("Downgrade would discard the album cover file journal.")


@atomic_step
def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.execute(
        """
        UPDATE navidrome_scan_state
        SET starting_positions = json_remove(starting_positions, '$.album_cover_file_events'),
            covered_positions = json_remove(covered_positions, '$.album_cover_file_events')
        """
    )
    op.drop_table(_TABLE)
