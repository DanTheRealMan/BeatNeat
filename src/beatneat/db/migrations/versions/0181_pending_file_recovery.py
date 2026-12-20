"""Track pending file operations and bind immutable restart evidence for Rename."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.engine import Connection

revision = "0181_pending_file_recovery"
down_revision = "0180_album_cover_file_events"
branch_labels = None
depends_on = None
# No existing table or row changes. The only new foreign key is in a table that starts empty.
FOREIGN_KEY_CHECK_AFTER = False

# Preserve the released guard, including compressed-document and parent checks. Only
# an unresolved Undo with an unchanged, pre-projection checkpoint can be rechecked.
_ANCHOR = "OR (previous.event_type = 'RECOVERY_CLEANUP_INTENT' AND NEW.event_type IN ("
_UNDO = """OR (previous.event_type = 'RECOVERY_REQUIRED'
                        AND NEW.event_type = 'RECOVERY_CLEANUP_INTENT'
                        AND NEW.transaction_kind = 'artwork_undo'
                        AND json_extract(COALESCE(previous.payload_document,
                            mp3_cleaner_document(previous.payload_compressed)),
                            '$.recovery_resolution') IS NULL
                        AND COALESCE(NEW.payload_document,
                                     mp3_cleaner_document(NEW.payload_compressed))
                          = COALESCE(previous.payload_document,
                                     mp3_cleaner_document(previous.payload_compressed))
                        AND COALESCE(previous.payload_document,
                                     mp3_cleaner_document(previous.payload_compressed)) = (
                            SELECT CASE WHEN checkpoint.event_type IN
                                ('INTENT_RECORDED','PREPARED','PROMOTION_INTENT')
                                THEN COALESCE(checkpoint.payload_document,
                                    mp3_cleaner_document(checkpoint.payload_compressed)) END
                            FROM artwork_transaction_events checkpoint
                            WHERE checkpoint.operation_id = previous.operation_id
                              AND checkpoint.event_type NOT IN
                                  ('RECOVERY_CLEANUP_INTENT','RECOVERY_REQUIRED')
                            ORDER BY checkpoint.event_index DESC LIMIT 1))
                    """


_BULK_ANCHOR = "OR (NEW.transaction_kind = 'bulk_file_undo' AND ("
# Preserve the last document byte for byte. 0068 already binds each compact list to
# the intent. Check the full alternative too, including Undo ids (not required by 0068).
# A recorded Undo that closed without writing its song may be followed by another one of the
# same song. Then that later Undo is the restore to look for. The same holds for a recorded
# Undo that never began, because the group stopped before that song.
_BULK_UNDO = """OR (NEW.transaction_kind = 'bulk_file_undo'
                        AND previous.event_type = 'RECOVERY_REQUIRED'
                        AND NEW.event_type = 'RECOVERED_COMMITTED'
                        AND previous.payload_document = NEW.payload_document
                        AND json_extract(previous.payload_document,'$.recovery_resolution') IS NULL
                        AND EXISTS (
                            SELECT 1 FROM bulk_file_transaction_events i
                            JOIN bulk_file_transaction_events p
                              ON p.operation_id = i.parent_operation_id AND p.event_index = 1
                            JOIN bulk_file_transaction_events h ON h.operation_id = p.operation_id
                              AND h.event_index = (SELECT max(event_index)
                                FROM bulk_file_transaction_events
                                WHERE operation_id = p.operation_id)
                            WHERE i.operation_id = NEW.operation_id AND i.event_index = 1
                              AND p.transaction_kind = 'bulk_file_apply'
                              AND h.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                              AND json_type(i.payload_document,'$.member_count') = 'integer'
                              AND json_extract(i.payload_document,'$.member_count')
                                  BETWEEN 2 AND 256
                              AND (SELECT count(DISTINCT value)
                                   FROM json_each(i.payload_document,'$.manifest_ids'))
                                  = json_extract(i.payload_document,'$.member_count')
                              AND json_extract(i.payload_document,'$.plan_id')
                                  = json_extract(p.payload_document,'$.plan_id')
                              AND json_extract(i.payload_document,'$.manifest_ids')
                                  = json_extract(p.payload_document,'$.manifest_ids')
                              AND json_extract(i.payload_document,'$.member_operation_ids')
                                  = json_extract(p.payload_document,'$.member_operation_ids')
                              AND (json_type(h.payload_document,'$.same_as_intent') = 'array'
                                OR json_extract(h.payload_document,'$.member_operation_ids')
                                   = json_extract(p.payload_document,'$.member_operation_ids'))
                              AND (json_type(NEW.payload_document,'$.same_as_intent') = 'array'
                                OR json_extract(NEW.payload_document,'$.member_operation_ids')
                                   = json_extract(i.payload_document,'$.member_operation_ids'))
                              AND (EXISTS (SELECT 1 FROM json_each(NEW.payload_document,
                                    '$.same_as_intent') WHERE value = 'undo_operation_ids')
                                OR json_extract(NEW.payload_document,'$.undo_operation_ids')
                                   = json_extract(i.payload_document,'$.undo_operation_ids'))
                              AND json_type(i.payload_document,'$.undo_operation_ids') = 'array'
                              AND json_array_length(i.payload_document,'$.undo_operation_ids')
                                  = json_extract(i.payload_document,'$.member_count')
                              AND json_array_length(i.payload_document,'$.member_operation_ids')
                                  = json_extract(i.payload_document,'$.member_count')
                              AND (SELECT count(DISTINCT value) FROM json_each(
                                  i.payload_document,'$.member_operation_ids'))
                                  = json_extract(i.payload_document,'$.member_count')
                              AND (SELECT count(DISTINCT u.value)
                                  FROM json_each(i.payload_document,'$.undo_operation_ids') u
                                  JOIN file_transaction_events parent
                                    ON parent.operation_id = json_extract(i.payload_document,
                                        '$.member_operation_ids[' || u.key || ']')
                                  JOIN file_transaction_events child
                                    ON child.parent_operation_id = parent.operation_id
                                  WHERE u.type = 'text'
                                    AND (child.operation_id = u.value
                                      OR EXISTS (SELECT 1 FROM file_transaction_events stopped
                                        WHERE stopped.operation_id = u.value
                                          AND stopped.parent_operation_id = parent.operation_id
                                          AND stopped.event_type IN
                                              ('ABORTED','ROLLED_BACK','RECOVERED_NOT_PROMOTED'))
                                      OR NOT EXISTS (SELECT 1 FROM file_transaction_events unused
                                        WHERE unused.operation_id = u.value))
                                    AND parent.transaction_kind = 'file_apply'
                                    AND child.transaction_kind = 'file_undo'
                                    AND parent.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                                    AND child.event_type IN ('COMMITTED','RECOVERED_COMMITTED')
                                    AND NOT EXISTS (SELECT 1 FROM file_transaction_events later
                                        WHERE later.operation_id = child.operation_id
                                          AND later.event_index > child.event_index)
                                    AND NOT EXISTS (SELECT 1 FROM file_transaction_events later
                                        WHERE later.operation_id = parent.operation_id
                                          AND later.event_index > parent.event_index))
                                  = json_extract(i.payload_document,'$.member_count')))
                    """


def _undo_guard(name: str, anchor: str, transition: str, *, enable: bool) -> None:
    connection = op.get_bind()
    sql = connection.exec_driver_sql(
        "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?", (name,)
    ).scalar_one()
    if sql.count(anchor) != 1 or sql.count(transition) > 1:
        raise RuntimeError(f"Unexpected transaction guard {name}.")
    if (transition in sql) == enable:
        return
    changed = sql.replace(anchor, transition + anchor) if enable else sql.replace(transition, "")
    connection.exec_driver_sql(f"DROP TRIGGER {name}")
    connection.exec_driver_sql(changed)


def _undo_guards(*, enable: bool) -> None:
    _undo_guard("artwork_transaction_event_insert_guard", _ANCHOR, _UNDO, enable=enable)
    _undo_guard(
        "bulk_file_transaction_events_insert_guard", _BULK_ANCHOR, _BULK_UNDO, enable=enable
    )


# Fixed identifiers and predicates, local to this revision. The projection is derived
# from the journal. Neither a volume key nor this projection authorizes recovery.
# Only the last decision for this family and operation counts. Use the primary key
# in reverse, even when the mark has been undone many times.
_LAST_PHASE = """SELECT phase FROM waiting_change_marks
            WHERE family = {family} AND operation_id = {row}.operation_id
            ORDER BY position DESC LIMIT 1"""
_NONTERMINAL = """event_type NOT IN ('COMMITTED','ABORTED','ROLLED_BACK',
    'RECOVERED_COMMITTED','RECOVERED_NOT_PROMOTED','RECOVERY_REQUIRED')"""
_SIDECAR = "phase IN ('INTENT_RECORDED','PREPARED','UNDO_INTENT','UNDO_PREPARED')"
_JOURNALS = (
    (
        "rename",
        "filename_rename_events",
        "event_type IN ('INTENT_RECORDED','MEMBER_COMMITTED','MEMBER_RESTORED')",
    ),
    ("file", "file_transaction_events", _NONTERMINAL),
    ("artwork", "artwork_transaction_events", _NONTERMINAL),
    ("album_cover", "album_cover_file_events", _SIDECAR),
    ("plex_nfo", "plex_nfo_events", _SIDECAR),
    ("artist_image", "artist_image_events", _SIDECAR),
    (
        "bulk",
        "bulk_file_transaction_events",
        "event_type NOT IN ('COMMITTED','ROLLED_BACK','RECOVERED_ROLLED_BACK',"
        "'RECOVERED_COMMITTED','RECOVERY_REQUIRED')",
    ),
)


def _project(family: str, table: str, pending: str) -> None:
    # Remote artist uploads have a separate protocol. Only local images can wait for a drive.
    local = " AND e.target_key GLOB 'folder:*'" if family == "artist_image" else ""
    inserted = local.replace("e.target_key", "NEW.target_key")
    # A blank volume marks the open head. Extra rows identify only the volumes
    # waiting for another attempt. A new head invalidates every old marker.
    op.execute(f"""
        INSERT INTO pending_file_recovery(family, operation_id, event_sequence, volume)
        SELECT '{family}', e.operation_id, e.sequence, ''
        FROM (SELECT operation_id, max(event_index) AS last_event
              FROM {table} GROUP BY operation_id) AS h
        CROSS JOIN {table} AS e
        WHERE e.operation_id = h.operation_id AND e.event_index = h.last_event
          AND e.{pending}{local}
    """)  # nosec B608
    op.execute(f"""
        CREATE TRIGGER pending_{family}_insert BEFORE INSERT ON pending_file_recovery
        WHEN NEW.family = '{family}' AND NOT EXISTS (
            SELECT 1 FROM {table} AS e
            WHERE e.sequence = NEW.event_sequence AND e.operation_id = NEW.operation_id
              AND e.{pending}{local}
              AND NOT EXISTS (SELECT 1 FROM {table} AS later
                  WHERE later.operation_id = NEW.operation_id AND later.event_index > e.event_index)
        )
        BEGIN SELECT RAISE(ABORT, 'recovery requires the current open event'); END
    """)  # nosec B608
    op.execute(f"""
        CREATE TRIGGER pending_{family}_delete BEFORE DELETE ON pending_file_recovery
        WHEN OLD.family = '{family}' AND NOT EXISTS (
            SELECT 1 FROM {table} AS prior JOIN {table} AS later
              ON later.operation_id = prior.operation_id AND later.event_index > prior.event_index
            WHERE prior.sequence = OLD.event_sequence AND prior.operation_id = OLD.operation_id
        ) AND ({_LAST_PHASE.format(family="OLD.family", row="OLD")}) IS NOT 'MARKED'
        BEGIN SELECT RAISE(ABORT, 'only the journal can retire an open operation'); END
    """)  # nosec B608
    # Terminal events insert no pending row, so pending_not_marked alone cannot stop
    # them from advancing past the event that Undo of the mark needs to restore.
    op.execute(f"""
        CREATE TRIGGER pending_{family}_track AFTER INSERT ON {table}
        WHEN NOT EXISTS (SELECT 1 FROM {table} AS later
            WHERE later.operation_id = NEW.operation_id AND later.event_index > NEW.event_index)
        BEGIN
            SELECT CASE WHEN ({_LAST_PHASE.format(family=f"'{family}'", row="NEW")}) IS 'MARKED'
              THEN RAISE(ABORT, 'this waiting change was marked as resolved') END;
            DELETE FROM pending_file_recovery
            WHERE family = '{family}' AND operation_id = NEW.operation_id;
            INSERT INTO pending_file_recovery(family, operation_id, event_sequence, volume)
            SELECT '{family}', NEW.operation_id, NEW.sequence, ''
            WHERE NEW.{pending}{inserted};
        END
    """)  # nosec B608


def _known_family(*extra: str) -> None:
    # Only migration constants. A later journal can join this projection while
    # retaining the exact list and guard that its downgrade must restore.
    families = ",".join(f"'{name}'" for name in (*[row[0] for row in _JOURNALS], *extra))
    op.execute(f"""
        CREATE TRIGGER pending_known_family BEFORE INSERT ON pending_file_recovery
        WHEN NEW.family NOT IN ({families})
        BEGIN SELECT RAISE(ABORT, 'unknown file journal'); END
    """)


def _create_marks() -> None:
    """A person can give a waiting change up, and take that back.

    Its journal stays at the step where it stopped. A mark only takes the change out of the open
    ones, and its Undo puts exactly the same row and volumes back. So a change that waits again
    goes on from the same evidence as before the mark.
    """
    op.create_table(
        "waiting_change_marks",
        sa.Column("family", sa.String(32), primary_key=True),
        sa.Column("operation_id", sa.String(32), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("event_sequence", sa.Integer(), nullable=False),
        sa.Column("phase", sa.String(8), nullable=False),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "position BETWEEN 1 AND 1000 "
            "AND ((position % 2 = 1 AND phase = 'MARKED') "
            "OR (position % 2 = 0 AND phase = 'REOPENED')) "
            "AND length(evidence_document) BETWEEN 2 AND 1048576 AND json_valid(evidence_document) "
            "AND json_type(evidence_document) = 'object' "
            "AND (phase = 'REOPENED' OR json_type(evidence_document, '$.volumes') IS 'array')",
            name="ck_waiting_change_mark_shape",
        ),
    )
    # Check the count and every waiting volume before the mark removes the only
    # copy of the list. This also excludes duplicates, non-text values and blanks.
    op.execute("""
        CREATE TRIGGER waiting_change_mark_insert_guard BEFORE INSERT ON waiting_change_marks
        BEGIN
            SELECT CASE WHEN NEW.family NOT IN ('rename', 'file', 'artwork', 'bulk')
                THEN RAISE(ABORT, 'a sidecar requires its own recovery journal') END;
            SELECT CASE WHEN NEW.position != 1 + COALESCE((
                SELECT MAX(prior.position) FROM waiting_change_marks AS prior
                WHERE prior.family = NEW.family AND prior.operation_id = NEW.operation_id
            ), 0) THEN RAISE(ABORT, 'marks of a waiting change are recorded in order') END;
            SELECT CASE WHEN NEW.phase = 'MARKED' AND NOT EXISTS (
                SELECT 1 FROM pending_file_recovery AS waiting
                WHERE waiting.family = NEW.family AND waiting.operation_id = NEW.operation_id
                  AND waiting.event_sequence = NEW.event_sequence AND waiting.volume <> ''
            ) THEN RAISE(ABORT, 'only a waiting change can be marked') END;
            SELECT CASE WHEN NOT json_valid(NEW.evidence_document)
              THEN RAISE(ABORT, 'invalid waiting change evidence') END;
            SELECT CASE WHEN NEW.phase = 'MARKED' AND (
                json_array_length(NEW.evidence_document, '$.volumes') IS NOT (
                    SELECT count(*) FROM pending_file_recovery AS waiting
                    WHERE waiting.family = NEW.family AND waiting.operation_id = NEW.operation_id
                      AND waiting.volume <> ''
                ) OR EXISTS (
                    SELECT waiting.volume FROM pending_file_recovery AS waiting
                    WHERE waiting.family = NEW.family AND waiting.operation_id = NEW.operation_id
                      AND waiting.volume <> ''
                    EXCEPT
                    SELECT value FROM json_each(NEW.evidence_document, '$.volumes')
                    WHERE type = 'text'
                )
            ) THEN RAISE(ABORT, 'a mark must keep every waiting volume exactly once') END;
            SELECT CASE WHEN NEW.phase = 'REOPENED' AND NOT EXISTS (
                SELECT 1 FROM waiting_change_marks AS mark
                WHERE mark.family = NEW.family AND mark.operation_id = NEW.operation_id
                  AND mark.position = NEW.position - 1
                  AND mark.event_sequence = NEW.event_sequence
            ) THEN RAISE(ABORT, 'only the mark of the same event can be undone') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER waiting_change_mark_close AFTER INSERT ON waiting_change_marks
        WHEN NEW.phase = 'MARKED'
        BEGIN
            DELETE FROM pending_file_recovery
            WHERE family = NEW.family AND operation_id = NEW.operation_id;
        END
    """)
    op.execute("""
        CREATE TRIGGER waiting_change_mark_reopen AFTER INSERT ON waiting_change_marks
        WHEN NEW.phase = 'REOPENED'
        BEGIN
            INSERT INTO pending_file_recovery(family, operation_id, event_sequence, volume)
            VALUES (NEW.family, NEW.operation_id, NEW.event_sequence, '');
            INSERT INTO pending_file_recovery(family, operation_id, event_sequence, volume)
            SELECT NEW.family, NEW.operation_id, NEW.event_sequence, volume.value
            FROM waiting_change_marks AS mark, json_each(mark.evidence_document, '$.volumes') volume
            WHERE mark.family = NEW.family AND mark.operation_id = NEW.operation_id
              AND mark.position = NEW.position - 1;
        END
    """)
    for change in ("UPDATE", "DELETE"):
        op.execute(f"""
            CREATE TRIGGER waiting_change_mark_{change.lower()}_guard
            BEFORE {change} ON waiting_change_marks
            BEGIN SELECT RAISE(ABORT, 'marks of a waiting change are append-only'); END
        """)  # nosec B608
    op.execute(f"""
        CREATE TRIGGER pending_not_marked BEFORE INSERT ON pending_file_recovery
        WHEN ({_LAST_PHASE.format(family="NEW.family", row="NEW")}) IS 'MARKED'
        BEGIN SELECT RAISE(ABORT, 'this waiting change was marked as resolved'); END
    """)  # nosec B608


def _in_one_transaction() -> Connection:
    """Open the transaction that also records the revision, unless an earlier step opened one.

    SQLite commits each CREATE on its own otherwise. A stop in the middle then left a database
    that no later start could upgrade, because the first table was already there. The caller's
    savepoint takes everything back when a step fails.
    """
    connection = op.get_bind()
    driver = connection.connection.driver_connection
    if driver is not None and not driver.in_transaction:
        connection.exec_driver_sql("BEGIN")
    return connection


def upgrade() -> None:
    with _in_one_transaction().begin_nested():
        _create_recovery_records()


def refuse_downgrade(bind: Connection) -> None:
    """Refuse only what would lose something that no older version can store or find again.

    An open change without such a record goes down. The older version reads its journal, as it
    always did. A superseded Rename is found again by the next upgrade's first start.
    """
    waiting = bind.exec_driver_sql("""
        SELECT operation_id FROM pending_file_recovery WHERE volume <> ''
        UNION ALL
        SELECT e.operation_id FROM pending_file_recovery e
        WHERE e.family = 'rename' AND EXISTS (
            SELECT 1 FROM filename_recovery_events r WHERE r.operation_id = e.operation_id)
        LIMIT 1
    """).scalar()
    if waiting is not None:
        raise RuntimeError(f"Finish file operation {waiting} before downgrading.")
    marked = bind.exec_driver_sql("""
        SELECT mark.operation_id FROM waiting_change_marks AS mark
        WHERE mark.phase = 'MARKED' AND NOT EXISTS (
            SELECT 1 FROM waiting_change_marks AS newer
            WHERE newer.family = mark.family AND newer.operation_id = mark.operation_id
              AND newer.position > mark.position)
        UNION ALL
        SELECT d.operation_id FROM filename_recovery_events d
        WHERE d.phase = 'RESOLVED' AND d.position = (
            SELECT MIN(position) FROM filename_recovery_events WHERE operation_id = d.operation_id)
          AND json_extract(d.evidence_document, '$.items[0].resolution') = 'marked_resolved'
        LIMIT 1
    """).scalar()
    if marked is not None:
        raise RuntimeError(
            f"The interrupted change {marked} was marked as resolved. Undo that mark before "
            "downgrading."
        )
    copies = bind.exec_driver_sql("""
        SELECT count(*) FROM filename_recovery_events r
        JOIN filename_rename_events e ON e.operation_id = r.operation_id
        WHERE r.position = -2 AND e.event_type = 'ROLLED_BACK'
    """).scalar()
    if copies:
        raise RuntimeError(
            f"Activity lists where the extra copies of {copies} interrupted "
            f"Rename{'' if copies == 1 else 's'} are. An older version can't keep that list. To go "
            "back, restore the library backup from before the update instead of downgrading."
        )


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    with _in_one_transaction().begin_nested():
        _drop_recovery_records()


def _create_recovery_records() -> None:
    op.create_table(
        "pending_file_recovery",
        sa.Column("family", sa.String(32), primary_key=True),
        sa.Column("operation_id", sa.String(32), primary_key=True),
        sa.Column("event_sequence", sa.Integer(), nullable=False),
        sa.Column("volume", sa.Text(), primary_key=True),
        sa.CheckConstraint(
            "length(volume) <= 32768 AND instr(volume, char(0)) = 0",
            name="ck_pending_file_volume",
        ),
    )
    op.create_index(
        "ix_pending_file_volume",
        "pending_file_recovery",
        ["volume", "family", "operation_id"],
        sqlite_where=sa.text("volume <> ''"),
    )
    _known_family()
    _create_marks()
    op.execute("""
        CREATE TRIGGER pending_no_update BEFORE UPDATE ON pending_file_recovery
        BEGIN SELECT RAISE(ABORT, 'the journal maintains open operations'); END
    """)
    for family, table, pending in _JOURNALS:
        _project(family, table, pending)
    op.create_table(
        "filename_recovery_events",
        sa.Column("operation_id", sa.String(32), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column(
            "filename_event_sequence",
            sa.Integer(),
            sa.ForeignKey("filename_rename_events.sequence"),
            nullable=False,
        ),
        sa.Column("phase", sa.String(12), nullable=False),
        sa.Column("evidence_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "((position = -3 AND phase = 'DEFERRED') OR "
            "(position = -2 AND phase = 'REPORT') OR (position = -1 AND phase = 'PREFLIGHT') "
            "OR (position = 0 AND phase = 'ROLLBACK') OR "
            "(position BETWEEN 1 AND 4096 AND phase = 'STEP') OR "
            "(position BETWEEN -1000 AND -4 AND "
            "phase = CASE position % 2 WHEN 0 THEN 'RESOLVED' ELSE 'REOPENED' END)) "
            "AND length(evidence_document) BETWEEN 2 AND 1048576 AND json_valid(evidence_document) "
            "AND json_type(evidence_document) = 'object' "
            "AND json_type(evidence_document, '$.items') IS 'array'",
            name="ck_filename_recovery_shape",
        ),
    )
    op.create_index(
        "ix_filename_recovery_event", "filename_recovery_events", ["filename_event_sequence"]
    )
    op.execute("""
        CREATE TRIGGER filename_recovery_insert_guard BEFORE INSERT ON filename_recovery_events
        WHEN NEW.position > -4
        BEGIN
            SELECT CASE WHEN EXISTS (
                SELECT 1 FROM filename_recovery_events AS prior
                WHERE prior.operation_id = NEW.operation_id
                  AND prior.position IN (NEW.position, -2)
            ) OR NOT EXISTS (
                SELECT 1 FROM pending_file_recovery AS p JOIN filename_rename_events AS e
                ON e.sequence = p.event_sequence
                WHERE p.family = 'rename' AND p.volume = '' AND p.operation_id = NEW.operation_id
                  AND e.sequence = NEW.filename_event_sequence
                  AND json_extract(NEW.evidence_document, '$.plan_id') =
                      json_extract(e.payload_document, '$.plan_id')
                  AND (NEW.phase != 'PREFLIGHT' OR e.event_type = 'INTENT_RECORDED')
            ) THEN RAISE(ABORT, 'recovery requires the current open rename') END;
            SELECT CASE WHEN NEW.phase = 'PREFLIGHT' AND EXISTS (
                SELECT 1 FROM filename_recovery_events WHERE operation_id = NEW.operation_id
            ) THEN RAISE(ABORT, 'preflight must be first') END;
            SELECT CASE WHEN NEW.phase = 'STEP' AND NOT EXISTS (
                SELECT 1 FROM filename_recovery_events AS plan
                JOIN filename_recovery_events AS prior ON prior.operation_id = plan.operation_id
                WHERE plan.operation_id = NEW.operation_id AND plan.position = 0
                  AND plan.filename_event_sequence = NEW.filename_event_sequence
                  AND prior.position = NEW.position - 1
                  AND json_array_length(NEW.evidence_document, '$.items') = 1
                  AND json_extract(plan.evidence_document, '$.items[' || (NEW.position - 1) || ']')
                      = json_extract(NEW.evidence_document, '$.items[0]')
            ) THEN RAISE(ABORT, 'recovery steps must follow the recorded plan') END;
        END
    """)
    # The Rename journal itself ends at RECOVERY_REQUIRED. What a person or a later finished
    # change decides about such a Rename follows here, one row per decision.
    op.execute("""
        CREATE TRIGGER filename_recovery_resolution_guard BEFORE INSERT ON filename_recovery_events
        WHEN NEW.position <= -4
        BEGIN
            SELECT CASE WHEN NOT EXISTS (
                SELECT 1 FROM filename_rename_events AS e
                WHERE e.sequence = NEW.filename_event_sequence
                  AND e.operation_id = NEW.operation_id
                  AND e.event_type = 'RECOVERY_REQUIRED'
                  AND json_extract(NEW.evidence_document, '$.plan_id') IS
                      json_extract(e.payload_document, '$.plan_id')
            ) THEN RAISE(ABORT, 'only a stopped rename can be resolved') END;
            SELECT CASE WHEN NEW.position != COALESCE((
                SELECT MIN(prior.position) FROM filename_recovery_events AS prior
                WHERE prior.operation_id = NEW.operation_id AND prior.position <= -4
            ), -3) - 1 THEN RAISE(ABORT, 'rename resolutions are recorded in order') END;
        END
    """)
    op.execute("""
        CREATE TRIGGER filename_recovery_update_guard BEFORE UPDATE ON filename_recovery_events
        BEGIN SELECT RAISE(ABORT, 'filename recovery evidence is append-only'); END
    """)
    op.execute("""
        CREATE TRIGGER filename_recovery_delete_guard BEFORE DELETE ON filename_recovery_events
        BEGIN SELECT RAISE(ABORT, 'filename recovery evidence is append-only'); END
    """)
    _undo_guards(enable=True)


def _drop_recovery_records() -> None:
    _undo_guards(enable=False)
    for family, _, _ in _JOURNALS:
        op.execute(f"DROP TRIGGER pending_{family}_track")
    op.drop_table("filename_recovery_events")
    op.drop_table("waiting_change_marks")
    op.drop_table("pending_file_recovery")
