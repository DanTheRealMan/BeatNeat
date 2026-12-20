"""Bind a reviewed selection to immutable album picture receipts."""

from __future__ import annotations

from importlib import import_module

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

from beatneat.db import migrations
from beatneat.db.migrations.atomic import atomic_step

revision = "0186_album_cover_groups"
down_revision = "0185_provider_read_indexes"
branch_labels = None
depends_on = None
# The rebuilt journal has no foreign keys and keeps every sequence unchanged.
# The only new reference belongs to the empty group-members table. No existing
# child rows need validation. Explicit integrity checks still cover all tables.
FOREIGN_KEY_CHECK_AFTER = False

_FILES = "album_cover_file_events"
_EVENTS = "album_cover_group_events"
_MEMBERS = "album_cover_group_members"
_VERSIONS = migrations.__name__ + ".versions."


def _file_table(*, extended: bool) -> None:
    """Keep row numbers, pending volumes, settlements and external triggers intact.

    SQLite cannot widen a CHECK in place. Copy in one atomic step, without a table
    rename (which would also rewrite references in the other journals' triggers).
    Use only the shipped definitions. Do not replay events into the projections.
    """
    original = import_module(_VERSIONS + "0180_album_cover_file_events")
    recovery = import_module(_VERSIONS + "0181_pending_file_recovery")
    settlement = import_module(_VERSIONS + "0184_reviewed_sidecar_settlement")
    shape: str = original._SHAPE
    if extended:
        version = "json_extract(plan_document, '$.version')"
        target = original._TARGET
        new_name = f"{target} GLOB '*/folder.jpg'"
        old_name = f"lower({target}) GLOB '*/folder.jpg'"
        # Version 2 is exclusive to the two new cases. Version 1 is unchanged.
        shape = (
            shape.replace(
                f"{version} = 1",
                f"""({version} = 1 OR ({version} = 2 AND (
              (json_type(plan_document, '$.existing')='null' AND {target} GLOB '*/cover.jpg')
              OR (json_type(plan_document, '$.existing')='object' AND {target} GLOB '*/thumb.jpg')
            )))""",
            )
            .replace(new_name, f"({new_name} OR {version} = 2)")
            .replace(old_name, f"{version} = 2 OR {old_name}")
        )
    op.execute("CREATE TABLE album_cover_copy AS SELECT * FROM album_cover_file_events")
    op.drop_table(_FILES)
    op.create_table(
        _FILES,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(24), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.Column("details_document", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
        sa.UniqueConstraint("operation_id", "event_index", name="uq_album_cover_file_event"),
        sa.CheckConstraint(shape, name="ck_album_cover_file_event_shape"),
    )
    op.execute("INSERT INTO album_cover_file_events SELECT * FROM album_cover_copy")
    op.drop_table("album_cover_copy")
    op.create_index("ix_album_cover_file_target_phase", _FILES, ["target_key", "phase", "sequence"])
    _immutable(_FILES)
    settlement._guards(settle=True)
    if extended:
        # Amend only the trigger just recreated by 0184. Retain its latest-preview
        # and recovery checks. The group guard below owns the clock for sealed rows.
        guard = (
            op.get_bind()
            .exec_driver_sql(
                "SELECT sql FROM sqlite_schema WHERE type='trigger' "
                "AND name='album_cover_file_events_insert_guard'"
            )
            .scalar_one()
        )
        age = "preview.occurred_at > CAST(strftime('%s', 'now') AS INTEGER) - 1200"
        if guard.count(age) != 1:
            raise RuntimeError("Missing album picture preview clock.")
        op.execute("DROP TRIGGER album_cover_file_events_insert_guard")
        op.execute(
            guard.replace(
                age, f"({age} OR json_type(preview.details_document,'$.group_id')='text')"
            )
        )
    # The insert/delete checks on pending_file_recovery still exist. Reinstall
    # only the 0181 track trigger lost with its table, without backfilling again.
    last = recovery._LAST_PHASE.format(family="'album_cover'", row="NEW")
    op.execute(f"""
        CREATE TRIGGER pending_album_cover_track AFTER INSERT ON album_cover_file_events
        WHEN NOT EXISTS (SELECT 1 FROM album_cover_file_events AS later
            WHERE later.operation_id = NEW.operation_id AND later.event_index > NEW.event_index)
        BEGIN
            SELECT CASE WHEN ({last}) IS 'MARKED'
              THEN RAISE(ABORT, 'this waiting change was marked as resolved') END;
            DELETE FROM pending_file_recovery
            WHERE family = 'album_cover' AND operation_id = NEW.operation_id;
            INSERT INTO pending_file_recovery(family, operation_id, event_sequence, volume)
            SELECT 'album_cover', NEW.operation_id, NEW.sequence, ''
            WHERE NEW.{recovery._SIDECAR};
        END
    """)  # nosec B608 - constants from the packaged revision


def _immutable(table: str) -> None:
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER {table}_{action.lower()}_guard BEFORE {action} ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'Album cover records are append-only'); END"
        )


def _identifier(name: str) -> str:
    return (
        f"typeof({name})='text' AND length({name})=32 AND instr({name},char(0))=0 "
        f"AND {name} NOT GLOB '*[^0-9a-f]*'"
    )


_MEMBER_GUARD = """
CREATE TRIGGER album_cover_group_members_insert_guard BEFORE INSERT ON album_cover_group_members
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM album_cover_group_events WHERE confirmation_id=NEW.confirmation_id
    ) OR NEW.position != COALESCE((
        SELECT max(position)+1 FROM album_cover_group_members
        WHERE confirmation_id=NEW.confirmation_id
    ),1) OR EXISTS (
        SELECT 1 FROM album_cover_group_members WHERE confirmation_id=NEW.confirmation_id
          AND (operation_id=NEW.operation_id OR target_key=NEW.target_key)
    ) THEN RAISE(ABORT,'Album cover membership is append-only') END;
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM album_cover_file_events f
        WHERE f.sequence=NEW.head_sequence AND f.target_key=NEW.target_key
          AND f.operation_id=NEW.operation_id AND json_type(f.plan_document,'$.existing')='null'
          AND NOT EXISTS (SELECT 1 FROM album_cover_file_events n
              WHERE n.operation_id=f.operation_id AND n.event_index>f.event_index)
          AND (
              (f.phase='PREVIEWED'
               AND json_extract(f.details_document,'$.group_id')=NEW.confirmation_id
               AND json_extract(f.details_document,'$.position')=NEW.position)
              OR (f.phase IN ('COMMITTED','UNDO_ABORTED') AND EXISTS (
                 SELECT 1 FROM album_cover_group_members s JOIN album_cover_group_events e
                   ON e.confirmation_id=s.confirmation_id
                 WHERE s.operation_id=f.operation_id AND e.confirmation_id=e.group_id
                   AND e.phase='CLAIMED' AND e.group_id!=NEW.confirmation_id
              ))
          )
    ) THEN RAISE(ABORT,'A group requires the exact new cover preview or receipt') END;
END
"""

_EVENT_GUARD = """
CREATE TRIGGER album_cover_group_events_insert_guard BEFORE INSERT ON album_cover_group_events
BEGIN
    SELECT CASE WHEN NEW.sequence != -1 OR EXISTS (
        SELECT 1 FROM album_cover_group_events WHERE confirmation_id=NEW.confirmation_id
          AND (phase=NEW.phase OR phase IN ('FINISHED','STOPPED'))
    ) OR (NEW.phase='PREVIEWED' AND EXISTS (
        SELECT 1 FROM album_cover_group_events WHERE confirmation_id=NEW.confirmation_id
    )) OR (NEW.phase!='PREVIEWED' AND NOT EXISTS (
        SELECT 1 FROM album_cover_group_events e WHERE e.confirmation_id=NEW.confirmation_id
          AND e.group_id=NEW.group_id AND e.total=NEW.total AND e.occurred_at<=NEW.occurred_at
          AND e.phase=CASE WHEN NEW.phase='CLAIMED' THEN 'PREVIEWED' ELSE 'CLAIMED' END
    )) THEN RAISE(ABORT,'Invalid album cover group transition') END;
    SELECT CASE WHEN NEW.phase IN ('PREVIEWED','CLAIMED') AND (
        NEW.total != (SELECT count(*) FROM album_cover_group_members
                       WHERE confirmation_id=NEW.confirmation_id)
        OR EXISTS (
            SELECT 1 FROM album_cover_group_members m
            JOIN album_cover_file_events f ON f.sequence=m.head_sequence
            JOIN album_cover_group_members first ON first.confirmation_id=m.confirmation_id
                AND first.position=1
            JOIN album_cover_file_events p ON p.sequence=first.head_sequence
            WHERE m.confirmation_id=NEW.confirmation_id AND (
                json_extract(f.plan_document,'$.device')!=json_extract(p.plan_document,'$.device')
                OR json_extract(f.plan_document,'$.backup_root')
                  !=json_extract(p.plan_document,'$.backup_root')
                OR EXISTS (SELECT 1 FROM album_cover_file_events n
                    WHERE n.operation_id=m.operation_id AND n.sequence>f.sequence)
                OR (NEW.confirmation_id=NEW.group_id AND (
                    f.phase!='PREVIEWED' OR
                    json_extract(f.details_document,'$.total') IS NOT NEW.total
                    OR EXISTS (SELECT 1 FROM album_cover_file_events n
                        WHERE n.target_key=m.target_key AND n.phase='PREVIEWED'
                          AND n.sequence>f.sequence)
                ))
                OR (NEW.confirmation_id!=NEW.group_id AND (
                    f.phase NOT IN ('COMMITTED','UNDO_ABORTED') OR NOT EXISTS (
                        SELECT 1 FROM album_cover_group_members s
                        WHERE s.confirmation_id=NEW.group_id AND s.operation_id=m.operation_id
                          AND (m.position=1 OR s.position < (
                            SELECT earlier.position FROM album_cover_group_members earlier
                            JOIN album_cover_group_members prev
                              ON earlier.operation_id=prev.operation_id
                            WHERE earlier.confirmation_id=NEW.group_id
                              AND prev.confirmation_id=NEW.confirmation_id
                              AND prev.position=m.position-1
                          ))
                    )
                ))
            )
        ) OR (NEW.confirmation_id!=NEW.group_id AND NOT EXISTS (
            SELECT 1 FROM album_cover_group_events e WHERE e.confirmation_id=NEW.group_id
              AND e.group_id=NEW.group_id AND e.phase='CLAIMED'
        ))
    ) THEN RAISE(ABORT,'Incomplete or changed album cover selection') END;
    SELECT CASE WHEN NEW.phase='CLAIMED' AND NOT EXISTS (
        SELECT 1 FROM album_cover_group_events p WHERE p.confirmation_id=NEW.confirmation_id
          AND p.phase='PREVIEWED'
          AND NEW.occurred_at<=CAST(strftime('%s','now') AS INTEGER)
          AND CAST(strftime('%s','now') AS INTEGER)-p.occurred_at BETWEEN 0 AND 1199
          AND NOT EXISTS (SELECT 1 FROM album_cover_group_events n
              WHERE n.group_id=p.group_id AND n.phase='PREVIEWED' AND n.sequence>p.sequence)
    ) THEN RAISE(ABORT,'Review the current album cover group again') END;
    SELECT CASE WHEN NEW.phase='FINISHED' AND EXISTS (
        SELECT 1 FROM album_cover_group_members m WHERE m.confirmation_id=NEW.confirmation_id
          AND NOT EXISTS (SELECT 1 FROM album_cover_file_events f
            WHERE f.operation_id=m.operation_id AND f.sequence>m.head_sequence
              AND f.phase=CASE WHEN NEW.confirmation_id=NEW.group_id THEN 'COMMITTED'
                               ELSE 'UNDONE' END)
    ) THEN RAISE(ABORT,'Missing album cover result') END;
END
"""

_RESERVED = """
CREATE TRIGGER album_cover_group_intent_guard BEFORE INSERT ON album_cover_file_events
WHEN NEW.phase IN ('INTENT_RECORDED','UNDO_INTENT')
  AND (json_type(NEW.details_document,'$.confirmation_id') IS NOT NULL OR (
    NEW.phase='INTENT_RECORDED' AND EXISTS (
        SELECT 1 FROM album_cover_file_events p WHERE p.operation_id=NEW.operation_id
          AND p.phase='PREVIEWED' AND json_type(p.details_document,'$.group_id') IS NOT NULL)))
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1 FROM album_cover_group_members m
        JOIN album_cover_group_events e ON e.confirmation_id=m.confirmation_id
        JOIN album_cover_file_events f ON f.sequence=m.head_sequence
        WHERE m.operation_id=NEW.operation_id AND f.event_index+1=NEW.event_index
          AND m.confirmation_id=json_extract(NEW.details_document,'$.confirmation_id')
          AND (e.group_id=e.confirmation_id)=(NEW.phase='INTENT_RECORDED')
          AND e.phase='CLAIMED'
          AND NOT EXISTS (SELECT 1 FROM album_cover_group_events later
            WHERE later.confirmation_id=e.confirmation_id AND later.sequence>e.sequence)
          AND ((m.position=1 AND
                CAST(strftime('%s','now') AS INTEGER)-e.occurred_at BETWEEN 0 AND 1199)
            OR EXISTS (
            SELECT 1 FROM album_cover_group_members prev JOIN album_cover_file_events done
              ON done.operation_id=prev.operation_id
            WHERE prev.confirmation_id=m.confirmation_id AND prev.position=m.position-1
              AND done.sequence>prev.head_sequence
              AND CAST(strftime('%s','now') AS INTEGER)-done.occurred_at BETWEEN 0 AND 1199
              AND EXISTS (SELECT 1 FROM album_cover_file_events intent
                WHERE intent.operation_id=prev.operation_id AND intent.sequence>prev.head_sequence
                  AND intent.sequence<done.sequence
                  AND intent.phase=NEW.phase
                  AND json_extract(intent.details_document,'$.confirmation_id')=m.confirmation_id)
              AND done.phase=CASE WHEN NEW.phase='INTENT_RECORDED' THEN 'COMMITTED'
                               ELSE 'UNDONE' END
          ))
    ) THEN RAISE(ABORT,'Use the confirmed album cover group in order') END;
END
"""


@atomic_step
def upgrade() -> None:
    _file_table(extended=True)
    op.create_table(
        _MEMBERS,
        sa.Column("confirmation_id", sa.String(32), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("operation_id", sa.String(32), nullable=False),
        sa.Column("target_key", sa.Text(), nullable=False),
        sa.Column(
            "head_sequence",
            sa.Integer(),
            sa.ForeignKey("album_cover_file_events.sequence"),
            nullable=False,
        ),
        sa.UniqueConstraint("confirmation_id", "operation_id", name="uq_album_group_child"),
        sa.UniqueConstraint("confirmation_id", "target_key", name="uq_album_group_folder"),
        sa.CheckConstraint(
            _identifier("confirmation_id")
            + " AND "
            + _identifier("operation_id")
            + " AND typeof(position)='integer' AND position>0 AND head_sequence>0",
            name="ck_album_group_member",
        ),
        sqlite_with_rowid=False,
    )
    op.create_index("ix_album_group_child", _MEMBERS, ["operation_id", "confirmation_id"])
    op.create_index("ix_album_group_head", _MEMBERS, ["head_sequence"])
    op.create_table(
        _EVENTS,
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("confirmation_id", sa.String(32), nullable=False),
        sa.Column("group_id", sa.String(32), nullable=False),
        sa.Column("phase", sa.String(12), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("occurred_at", sa.Integer(), nullable=False),
        sa.UniqueConstraint("confirmation_id", "phase", name="uq_album_group_event"),
        sa.CheckConstraint(
            _identifier("confirmation_id")
            + " AND "
            + _identifier("group_id")
            + " AND sequence>0 AND typeof(total)='integer' AND total>0"
            + " AND typeof(occurred_at)='integer' AND occurred_at>0"
            + " AND phase IN ('PREVIEWED','CLAIMED','STOPPED','FINISHED')",
            name="ck_album_group_event",
        ),
    )
    op.create_index("ix_album_group_history", _EVENTS, ["group_id", "phase", "sequence"])
    for table in (_EVENTS, _MEMBERS):
        _immutable(table)
    for sql in (_MEMBER_GUARD, _EVENT_GUARD, _RESERVED):
        op.execute(sql)


def refuse_downgrade(bind: Connection) -> None:
    if bind.exec_driver_sql("""
        SELECT 1 FROM album_cover_group_members
        UNION ALL SELECT 1 FROM album_cover_group_events
        UNION ALL SELECT 1 FROM album_cover_file_events WHERE
            json_extract(plan_document,'$.version')=2
            OR json_type(details_document,'$.group_id') IS NOT NULL
        LIMIT 1
    """).first():
        raise RuntimeError("Downgrade would discard album cover group or picture evidence.")


@atomic_step
def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.execute("DROP TRIGGER album_cover_group_intent_guard")
    op.drop_table(_MEMBERS)
    op.drop_table(_EVENTS)
    _file_table(extended=False)
