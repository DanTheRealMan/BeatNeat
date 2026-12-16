"""Settle one local sidecar conflict without rewriting the three existing journals."""

from __future__ import annotations

from importlib import import_module
from typing import cast

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0184_reviewed_sidecar_settlement"
down_revision = "0183_measurement_decoder_evidence"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "reviewed_sidecar_settlement_events"
_VERSIONS = "mp3_cleaner.db.migrations.versions."
# Kind, table, revision, recovery subfolder. The remote artist protocol stays separate.
_PARENTS = (
    ("plex_nfo", "plex_nfo_events", "0114_plex_music_nfo", "plex-nfo"),
    ("artist_image", "artist_image_events", "0119_artist_image_transactions", "artist-images"),
    ("album_cover", "album_cover_file_events", "0180_album_cover_file_events", "album-covers"),
)
_SHAPE = """
    sequence > 0 AND typeof(operation_id) = 'text' AND length(operation_id) = 32
    AND operation_id NOT GLOB '*[^0-9a-f]*' AND operation_id != parent_operation_id
    AND typeof(event_index) = 'integer' AND event_index > 0
    AND typeof(occurred_at) = 'integer' AND occurred_at > 0
    AND typeof(parent_sequence) = 'integer' AND parent_sequence > 0
    AND family IN ('plex_nfo', 'artist_image', 'album_cover')
    AND phase IN ('PREVIEWED','KEPT','INTENT_RECORDED','PREPARED','SETTLED','RECOVERY_REQUIRED',
                  'UNDO_INTENT','UNDO_PREPARED','UNDO_ABORTED','UNDONE')
    AND typeof(plan_document) = 'text' AND length(plan_document) BETWEEN 2 AND 131072
    AND json_valid(plan_document) AND json_type(plan_document) = 'object'
    AND typeof(details_document) = 'text' AND length(details_document) BETWEEN 2 AND 131072
    AND json_valid(details_document) AND json_type(details_document) = 'object'
"""
_PLAN = "NEW.plan_document"
_DETAILS = "NEW.details_document"
_TARGET = "json_extract(parent.plan_document, '$.target')"


def _snapshot(doc: str, key: str) -> str:
    """A file proof or an explicit JSON null. Missing fields cannot mean absence."""
    path = f"json_extract({doc}, '$.{key}.identity.path')"
    sha = f"json_extract({doc}, '$.{key}.identity.sha256_hex')"
    return f"""(
        json_type({doc}, '$.{key}') = 'null' OR (
            json_type({doc}, '$.{key}') = 'object'
            AND (SELECT count(*) FROM json_each({doc}, '$.{key}')) = 3
            AND (SELECT count(*) FROM json_each({doc}, '$.{key}.identity')) = 4
            AND json_type({doc}, '$.{key}.device') = 'integer'
            AND json_extract({doc}, '$.{key}.device') >= 0
            AND json_type({doc}, '$.{key}.inode') = 'integer'
            AND json_extract({doc}, '$.{key}.inode') > 0
            AND json_type({doc}, '$.{key}.identity.path') = 'text'
            AND length({path}) BETWEEN 1 AND 32768 AND instr({path}, char(0)) = 0
            AND json_type({doc}, '$.{key}.identity.modified_time_ns') = 'integer'
            AND json_type({doc}, '$.{key}.identity.size_bytes') = 'integer'
            AND json_extract({doc}, '$.{key}.identity.size_bytes') BETWEEN 0 AND 25000000
            AND json_type({doc}, '$.{key}.identity.sha256_hex') = 'text'
            AND length({sha}) = 64 AND {sha} NOT GLOB '*[^0-9a-f]*'
        )
    )"""  # nosec B608 - migration constants only


def _matches(doc: str, key: str, other: str, source: str, *, exact: bool = False) -> str:
    fields: tuple[str, ...] = ("identity.size_bytes", "identity.sha256_hex")
    if exact:
        fields += ("device", "inode", "identity.modified_time_ns")
    equal = " AND ".join(
        f"json_extract({doc}, '$.{key}.{field}') = json_extract({other}, '$.{source}.{field}')"
        for field in fields
    )
    return f"""(
        json_type({doc}, '$.{key}') = json_type({other}, '$.{source}')
        AND (json_type({doc}, '$.{key}') = 'null' OR ({equal}))
    )"""


def _parent_guard(family: str, table: str, folder: str) -> str:
    local = "AND parent.target_key GLOB 'folder:*'" if family == "artist_image" else ""
    # Parent plans constrain the target extension. Preserve a mixed-case suffix verbatim.
    extension = (
        f"CASE WHEN substr({_TARGET},-5,1)='.' THEN substr({_TARGET},-5) "
        f"ELSE substr({_TARGET},-4) END"
    )
    root = f"""rtrim(replace(json_extract(parent.plan_document,'$.backup_root'),char(92),'/'),'/')
        || '/{folder}/'"""
    backup = f"{root} || parent.operation_id || '/original' || {extension}"
    safety = f"""{root} || NEW.operation_id || '/saved-' || (NEW.event_index-1) || {extension}"""
    target = f"replace({_TARGET}, char(92), '/')"
    # Trim only the final name. Every character other than the last slash can be trimmed.
    stage = f"""rtrim({target}, replace({target}, '/', ''))
        || '.' || NEW.operation_id || '.sidecar-' || (NEW.event_index-1)"""
    retained_stage = f"""rtrim({target}, replace({target}, '/', ''))
        || '.' || NEW.operation_id || '.sidecar-' || (
            SELECT event_index - (phase IN ('PREPARED','UNDO_PREPARED')) FROM {_TABLE}
            WHERE operation_id = NEW.operation_id AND event_index = NEW.event_index - 1
        )"""  # nosec B608
    # A new normal write or Undo after a settlement rules out Undo of that settlement,
    # even if the folder looks empty again.
    return f"""
    SELECT CASE WHEN NEW.family = '{family}' AND NOT EXISTS (
        SELECT 1 FROM {table} AS parent
        WHERE parent.sequence = NEW.parent_sequence
          AND parent.operation_id = NEW.parent_operation_id
          AND parent.target_key = NEW.target_key {local}
          AND parent.phase = 'RECOVERY_REQUIRED'
          AND NOT EXISTS (SELECT 1 FROM {table} AS later
              WHERE later.operation_id = parent.operation_id
                AND later.event_index > parent.event_index)
          AND (NEW.phase != 'UNDO_INTENT' OR NOT EXISTS (
              SELECT 1 FROM {table} AS newer
              WHERE newer.target_key = NEW.target_key AND newer.sequence > parent.sequence
                AND newer.phase IN ('INTENT_RECORDED','UNDO_INTENT')))
          AND (json_type(NEW.plan_document,'$.current') = 'null' OR
               json_extract(NEW.plan_document,'$.current.identity.path') = {_TARGET})
          AND (json_type(NEW.plan_document,'$.earlier') = 'null' OR (
               {_matches(_PLAN, "earlier", "parent.plan_document", "existing")}
               AND replace(json_extract(NEW.plan_document,'$.earlier.identity.path'),char(92),'/')
                    = ({backup})
          ))
          AND (NEW.phase != 'INTENT_RECORDED' OR (
              json_type(parent.plan_document,'$.existing') = json_type({_PLAN},'$.earlier')
              AND (json_type(NEW.plan_document,'$.current') = 'object'
                   OR json_type(NEW.plan_document,'$.earlier') = 'object')
          ))
          AND (NEW.phase NOT IN ('KEPT','SETTLED','UNDONE') OR
               json_type(NEW.details_document,'$.result') = 'null' OR
               json_extract(NEW.details_document,'$.result.identity.path') = {_TARGET})
          AND (json_type(NEW.details_document,'$.kept_stage') IS NULL OR (
               json_type(NEW.details_document,'$.kept_stage') = 'text'
               AND replace(json_extract(NEW.details_document,'$.kept_stage'),char(92),'/')
                   = ({retained_stage})
          ))
          AND (NEW.phase NOT IN ('PREPARED','UNDO_PREPARED') OR (
              (json_type(NEW.details_document,'$.stage') = 'null' OR
               replace(json_extract(NEW.details_document,'$.stage.identity.path'),char(92),'/')
                 = ({stage}))
              AND (json_type(NEW.details_document,'$.safety') = 'null' OR
               replace(json_extract(NEW.details_document,'$.safety.identity.path'),char(92),'/')
                 = ({safety}))
          ))
    ) THEN RAISE(ABORT, 'The exact local sidecar and its evidence are required') END;
    """  # nosec B608 - fixed migration names


_INSERT_GUARD = f"""
CREATE TRIGGER IF NOT EXISTS sidecar_settlement_insert_guard BEFORE INSERT ON {_TABLE}
BEGIN
    SELECT CASE WHEN instr(NEW.operation_id, char(0)) != 0
        OR NEW.sequence != -1 OR NEW.event_index != COALESCE((
        SELECT max(event_index)+1 FROM {_TABLE} WHERE operation_id=NEW.operation_id
    ),1) THEN RAISE(ABORT, 'Sidecar settlements are append-only') END;
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM json_tree(NEW.plan_document) GROUP BY parent,key HAVING count(*) > 1
    ) OR EXISTS (
        SELECT 1 FROM json_tree(NEW.details_document) GROUP BY parent,key HAVING count(*) > 1
    ) OR NOT COALESCE((
        (SELECT count(*) FROM json_each(NEW.plan_document)) = 3
        AND json_type(NEW.plan_document,'$.attributes') = 'integer'
        AND json_extract(NEW.plan_document,'$.attributes') IN (0,2,4,6)
        AND (json_type(NEW.plan_document,'$.current') = 'object' OR
             json_extract(NEW.plan_document,'$.attributes') = 0)
        AND {_snapshot(_PLAN, "current")} AND {_snapshot(_PLAN, "earlier")}
    ),0) THEN RAISE(ABORT, 'Invalid sidecar settlement plan') END;
    {"".join(_parent_guard(family, table, folder) for family, table, _, folder in _PARENTS)}
    SELECT CASE WHEN NEW.event_index = 1 AND (
        NEW.phase != 'PREVIEWED' OR COALESCE((
            SELECT phase FROM {_TABLE}
            WHERE family=NEW.family AND parent_sequence=NEW.parent_sequence
            ORDER BY sequence DESC LIMIT 1
        ),'RECOVERY_REQUIRED') NOT IN ('PREVIEWED','RECOVERY_REQUIRED')
    ) THEN RAISE(ABORT, 'Choose an unsettled sidecar receipt') END;
    SELECT CASE WHEN NEW.event_index > 1 AND NOT EXISTS (
        SELECT 1 FROM {_TABLE} AS prior
        WHERE prior.operation_id=NEW.operation_id AND prior.event_index=NEW.event_index-1
          AND prior.family=NEW.family AND prior.parent_operation_id=NEW.parent_operation_id
          AND prior.parent_sequence=NEW.parent_sequence AND prior.target_key=NEW.target_key
          AND prior.plan_document=NEW.plan_document AND NEW.occurred_at >= prior.occurred_at
          AND prior.sequence = (
              SELECT sequence FROM {_TABLE}
              WHERE family=NEW.family AND parent_sequence=NEW.parent_sequence
              ORDER BY sequence DESC LIMIT 1
          )
          AND (
            (prior.phase='PREVIEWED' AND NEW.phase IN ('INTENT_RECORDED','KEPT')
             AND prior.occurred_at > CAST(strftime('%s','now') AS INTEGER)-1200
             AND prior.occurred_at <= CAST(strftime('%s','now') AS INTEGER))
            OR (prior.phase='INTENT_RECORDED' AND NEW.phase IN ('PREPARED','RECOVERY_REQUIRED'))
            OR (prior.phase='PREPARED' AND NEW.phase IN ('SETTLED','RECOVERY_REQUIRED'))
            OR (prior.phase IN ('SETTLED','UNDO_ABORTED') AND NEW.phase='UNDO_INTENT')
            OR (prior.phase='UNDO_INTENT'
                AND NEW.phase IN ('UNDO_PREPARED','UNDO_ABORTED','RECOVERY_REQUIRED'))
            OR (prior.phase='UNDO_PREPARED'
                AND NEW.phase IN ('UNDONE','UNDO_ABORTED','RECOVERY_REQUIRED'))
          )
    ) THEN RAISE(ABORT, 'A current settlement preview and the previous step are required') END;
    SELECT CASE WHEN NEW.phase IN ('PREPARED','UNDO_PREPARED') AND NOT COALESCE((
        (SELECT count(*) FROM json_each(NEW.details_document)) = 2
        AND {_snapshot(_DETAILS, "stage")} AND {_snapshot(_DETAILS, "safety")}
        AND (
            (NEW.phase='PREPARED'
             AND {_matches(_DETAILS, "stage", _PLAN, "earlier")}
             AND {_matches(_DETAILS, "safety", _PLAN, "current")})
            OR (NEW.phase='UNDO_PREPARED'
             AND {_matches(_DETAILS, "stage", _PLAN, "current")}
             AND {_matches(_DETAILS, "safety", _PLAN, "earlier")})
        )
    ),0) THEN RAISE(ABORT, 'The exact sidecar stage and recovery copy are required') END;
    SELECT CASE WHEN NEW.phase IN ('KEPT','SETTLED','UNDONE') AND NOT COALESCE((
        (SELECT count(*) FROM json_each(NEW.details_document)) = 1
        AND {_snapshot(_DETAILS, "result")}
        AND (
            (NEW.phase='KEPT' AND {_matches(_DETAILS, "result", _PLAN, "current", exact=True)})
            OR (NEW.phase != 'KEPT' AND EXISTS (
                SELECT 1 FROM {_TABLE} AS prepared
                WHERE prepared.operation_id = NEW.operation_id
                  AND prepared.event_index = NEW.event_index-1
                AND {_matches(_DETAILS, "result", "prepared.details_document", "stage", exact=True)}
            ))
        )
    ),0) THEN RAISE(ABORT, 'The sidecar read-back did not prove the chosen file') END;
    SELECT CASE WHEN NEW.phase NOT IN ('KEPT','SETTLED','UNDONE','PREPARED','UNDO_PREPARED')
        AND EXISTS (SELECT 1 FROM json_each(NEW.details_document)
                    WHERE key != 'kept_stage'
                       OR NEW.phase NOT IN ('RECOVERY_REQUIRED', 'UNDO_ABORTED'))
        THEN RAISE(ABORT, 'Unexpected sidecar settlement details') END;
END
"""  # nosec B608 - fixed identifiers and JSON paths


def _guards(*, settle: bool) -> None:
    # As in 0112, start from the exact packaged guard, never SQL from the local database.
    # A conflict excludes a competing write until the newest settlement proves its result.
    marker = "AND active.operation_id != NEW.operation_id"
    for family, table, source, _ in _PARENTS:
        guard = cast(str, import_module(_VERSIONS + source)._INSERT_GUARD)
        if family != "album_cover":
            op.execute(f"DROP TRIGGER IF EXISTS {table}_sequence_guard")
        if settle:
            if guard.count(marker) != 1:
                raise RuntimeError("The reviewed sidecar guard is unavailable.")
            if guard.count("FOR EACH ROW\nBEGIN") != 1:
                raise RuntimeError("The reviewed sidecar insert guard is unavailable.")
            # SQLite length and GLOB stop at NUL. A suffix must not produce a
            # journal ID the repository cannot load again at restart.
            guard = guard.replace(
                "FOR EACH ROW\nBEGIN",
                """FOR EACH ROW
BEGIN
    SELECT CASE WHEN instr(NEW.operation_id, char(0)) != 0
        THEN RAISE(ABORT, 'Invalid sidecar receipt ID') END;""",
                1,
            )
            if family != "album_cover":
                # 0114 and 0119 predate the explicit rowid check in 0180. SQLite's
                # OR REPLACE can bypass a DELETE guard. Protect both unique keys.
                guard = guard.replace(
                    "FOR EACH ROW\nBEGIN",
                    f"""FOR EACH ROW
BEGIN
    SELECT CASE WHEN NEW.sequence != -1 OR EXISTS (
        SELECT 1 FROM {table}
        WHERE operation_id=NEW.operation_id AND event_index=NEW.event_index
    ) THEN RAISE(ABORT, 'Sidecar receipts are append-only') END;""",  # nosec B608
                    1,
                )
                # An explicit -1 looks like an unassigned rowid until AFTER INSERT.
                op.execute(f"""
                    CREATE TRIGGER {table}_sequence_guard AFTER INSERT ON {table}
                    WHEN NEW.sequence < 1
                    BEGIN SELECT RAISE(ABORT, 'Sidecar receipts require a positive number'); END
                """)
            guard = guard.replace(
                marker,
                marker
                + f"""
          AND (active.phase != 'RECOVERY_REQUIRED' OR COALESCE((
              SELECT phase FROM {_TABLE} AS settled
              WHERE settled.family = '{family}' AND settled.parent_sequence = active.sequence
              ORDER BY settled.sequence DESC LIMIT 1
          ),'') NOT IN ('KEPT','SETTLED','UNDO_ABORTED','UNDONE'))""",  # nosec B608
            )
        op.execute(f"DROP TRIGGER IF EXISTS {table}_insert_guard")
        op.execute(guard)


def _projection(*, settle: bool) -> None:
    projection = import_module(_VERSIONS + "0181_pending_file_recovery")
    op.execute("DROP TRIGGER IF EXISTS pending_known_family")
    for suffix in ("track", "insert", "delete"):
        op.execute(f"DROP TRIGGER IF EXISTS pending_sidecar_settlement_{suffix}")
    if settle:
        projection._known_family("sidecar_settlement")
        projection._project("sidecar_settlement", _TABLE, projection._SIDECAR)
    else:
        projection._known_family()


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
        sa.Column("parent_operation_id", sa.String(32), nullable=False),
        sa.Column("parent_sequence", sa.Integer(), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(24), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("details_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_sidecar_settlement_event"),
        sa.CheckConstraint(_SHAPE, name="ck_sidecar_settlement_shape"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_sidecar_settlement_parent",
        _TABLE,
        ["family", "parent_sequence", "sequence"],
        if_not_exists=True,
    )
    op.execute(_INSERT_GUARD)
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER IF NOT EXISTS sidecar_settlement_{action.lower()}_guard "
            f"BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'Sidecar settlements are append-only'); END"
        )
    _projection(settle=True)
    _guards(settle=True)
    # No entries predate this journal. Extend even disabled connections without
    # replacing an existing position or turning a missing proof into a scan.
    op.execute(
        """
        UPDATE navidrome_scan_state
        SET starting_positions = json_insert(
                starting_positions, '$.reviewed_sidecar_settlement_events', 0
            ),
            covered_positions = json_insert(
                covered_positions, '$.reviewed_sidecar_settlement_events', 0
            )
        """
    )


def refuse_downgrade(bind: Connection) -> None:
    if (
        sa.inspect(bind).has_table(_TABLE)
        and bind.exec_driver_sql("SELECT 1 FROM reviewed_sidecar_settlement_events LIMIT 1").first()
        is not None
    ):
        raise RuntimeError("Downgrade would discard a sidecar settlement receipt.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.execute(
        """
        UPDATE navidrome_scan_state
        SET starting_positions = json_remove(
                starting_positions, '$.reviewed_sidecar_settlement_events'
            ),
            covered_positions = json_remove(
                covered_positions, '$.reviewed_sidecar_settlement_events'
            )
        """
    )
    _guards(settle=False)
    _projection(settle=False)
    op.drop_table(_TABLE, if_exists=True)
