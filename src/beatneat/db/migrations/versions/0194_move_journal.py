"""Journal albums that move to new names without a copy, and their Undo (0.9.6, T1177).

One immutable plan document per album operation, bound to the approving run, and append-only
events that refer to it by member ordinal. The intent is recorded before the first file moves;
each verified member is journaled before the next; the album commits only when every member is
verified. Undo is its own operation that names the move it reverses. Nothing that exists changes.

Every statement is a literal: no SQL is built from strings.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

revision = "0194_move_journal"
down_revision = "0193_rename_batches"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_CREATE_PLANS = """
CREATE TABLE album_move_plans (
    operation_id TEXT PRIMARY KEY NOT NULL
        CHECK((length(operation_id)=32 AND operation_id NOT GLOB '*[^0-9a-f]*')),
    kind TEXT NOT NULL CHECK(kind IN ('move','undo')),
    parent_operation_id TEXT REFERENCES album_move_plans(operation_id)
        CHECK(parent_operation_id IS NULL OR ((length(parent_operation_id)=32
            AND parent_operation_id NOT GLOB '*[^0-9a-f]*')
            AND parent_operation_id != operation_id)),
    run_id TEXT CHECK(run_id IS NULL OR (length(run_id)=32 AND run_id NOT GLOB '*[^0-9a-f]*')),
    album_key TEXT NOT NULL CHECK(length(album_key) BETWEEN 1 AND 512),
    plan_digest TEXT NOT NULL
        CHECK((length(plan_digest)=64 AND plan_digest NOT GLOB '*[^0-9a-f]*')),
    plan_document TEXT NOT NULL CHECK(
        length(plan_document) BETWEEN 2 AND 4194304
        AND json_valid(plan_document) AND json_type(plan_document)='object'),
    member_count INTEGER NOT NULL CHECK(member_count BETWEEN 1 AND 1024),
    created_at INTEGER NOT NULL CHECK(created_at > 0),
    CHECK((kind='undo') = (parent_operation_id IS NOT NULL)),
    CHECK(json_type(plan_document, '$.plan.members')='array'
        AND json_array_length(plan_document, '$.plan.members')=member_count),
    CHECK(json_extract(plan_document, '$.kind')=kind)
) STRICT
"""

# A plan is written once, even by INSERT OR REPLACE without recursive triggers. An Undo needs a
# committed move whose other Undos all ended with the album still moved.
_PLANS_INSERT_GUARD = """
CREATE TRIGGER album_move_plans_insert_guard BEFORE INSERT ON album_move_plans
WHEN EXISTS (SELECT 1 FROM album_move_plans WHERE operation_id=NEW.operation_id)
OR NEW.kind='undo' AND NOT (
    coalesce((SELECT kind FROM album_move_plans WHERE operation_id=NEW.parent_operation_id), '')
        = 'move'
    AND coalesce((SELECT phase FROM album_move_events
        WHERE operation_id=NEW.parent_operation_id
        ORDER BY event_index DESC LIMIT 1), '')='COMMITTED'
    AND NOT EXISTS (
        SELECT 1 FROM album_move_plans AS other
        WHERE other.parent_operation_id=NEW.parent_operation_id
          AND coalesce((SELECT phase FROM album_move_events
              WHERE operation_id=other.operation_id
              ORDER BY event_index DESC LIMIT 1), '')!='ROLLED_BACK'
    )
)
BEGIN SELECT RAISE(ABORT,'An album Undo needs its committed move and no other Undo'); END
"""

_CREATE_EVENTS = """
CREATE TABLE album_move_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT CHECK(sequence > 0),
    operation_id TEXT NOT NULL REFERENCES album_move_plans(operation_id)
        CHECK((length(operation_id)=32 AND operation_id NOT GLOB '*[^0-9a-f]*')),
    event_index INTEGER NOT NULL CHECK(event_index > 0),
    phase TEXT NOT NULL CHECK(phase IN ('INTENT','MEMBER_MOVED','COMMITTED','REVERSING',
        'MEMBER_RETURNED','ROLLED_BACK','RECOVERY_REQUIRED','KEPT')),
    member_ordinal INTEGER CHECK(member_ordinal IS NULL OR member_ordinal BETWEEN 0 AND 1023),
    details TEXT NOT NULL CHECK(length(details) BETWEEN 2 AND 262144
        AND json_valid(details) AND json_type(details)='object'),
    occurred_at INTEGER NOT NULL CHECK(occurred_at > 0),
    UNIQUE(operation_id, event_index),
    CHECK((phase IN ('MEMBER_MOVED','MEMBER_RETURNED')) = (member_ordinal IS NOT NULL)),
    CHECK((phase='INTENT') = (event_index=1))
) STRICT
"""

# What may follow what (ROLLED_BACK straight after INTENT: nothing moved). Each member moves and
# returns once. COMMITTED needs every member proved; ROLLED_BACK every moved member back. One
# Undo of a move commits.
_EVENTS_INSERT_GUARD = """
CREATE TRIGGER album_move_events_insert_guard BEFORE INSERT ON album_move_events
WHEN NEW.sequence != -1
  OR NEW.event_index != coalesce((SELECT max(event_index)+1 FROM album_move_events
      WHERE operation_id=NEW.operation_id), 1)
  OR NOT EXISTS (SELECT 1 FROM album_move_plans WHERE operation_id=NEW.operation_id)
  OR NEW.member_ordinal >= (SELECT member_count FROM album_move_plans
      WHERE operation_id=NEW.operation_id)
  OR NOT (
    (NEW.event_index=1 AND NEW.phase='INTENT')
    OR EXISTS (
        SELECT 1 FROM album_move_events AS prior
        WHERE prior.operation_id=NEW.operation_id AND prior.event_index=NEW.event_index-1
          AND (
            (prior.phase IN ('INTENT','MEMBER_MOVED')
                AND NEW.phase IN ('MEMBER_MOVED','COMMITTED','REVERSING','RECOVERY_REQUIRED'))
            OR (prior.phase='INTENT' AND NEW.phase='ROLLED_BACK')
            OR (prior.phase IN ('REVERSING','MEMBER_RETURNED')
                AND NEW.phase IN ('MEMBER_RETURNED','ROLLED_BACK','RECOVERY_REQUIRED'))
            OR (prior.phase='RECOVERY_REQUIRED' AND NEW.phase='KEPT')
          )
    )
  )
  OR (NEW.phase IN ('MEMBER_MOVED','MEMBER_RETURNED') AND EXISTS (
      SELECT 1 FROM album_move_events WHERE operation_id=NEW.operation_id
        AND phase=NEW.phase AND member_ordinal=NEW.member_ordinal))
  OR (NEW.phase='COMMITTED' AND (SELECT count(*) FROM album_move_events
      WHERE operation_id=NEW.operation_id AND phase='MEMBER_MOVED')
      != (SELECT member_count FROM album_move_plans WHERE operation_id=NEW.operation_id))
  OR (NEW.phase='ROLLED_BACK' AND EXISTS (
      SELECT 1 FROM album_move_events AS moved
      WHERE moved.operation_id=NEW.operation_id AND moved.phase='MEMBER_MOVED'
        AND NOT EXISTS (SELECT 1 FROM album_move_events AS returned
            WHERE returned.operation_id=NEW.operation_id
              AND returned.phase='MEMBER_RETURNED'
              AND returned.member_ordinal=moved.member_ordinal)))
  OR (NEW.phase='COMMITTED' AND EXISTS (
      SELECT 1 FROM album_move_plans AS self
      JOIN album_move_plans AS sibling ON sibling.parent_operation_id=self.parent_operation_id
          AND sibling.operation_id!=self.operation_id
      JOIN album_move_events AS done ON done.operation_id=sibling.operation_id
          AND done.phase='COMMITTED'
      WHERE self.operation_id=NEW.operation_id AND self.kind='undo'))
BEGIN SELECT RAISE(ABORT,'The album move event does not follow its plan'); END
"""

_APPEND_ONLY = (
    "CREATE TRIGGER album_move_plans_update_guard BEFORE UPDATE ON album_move_plans "
    "BEGIN SELECT RAISE(ABORT,'album_move_plans is append-only'); END",
    "CREATE TRIGGER album_move_plans_delete_guard BEFORE DELETE ON album_move_plans "
    "BEGIN SELECT RAISE(ABORT,'album_move_plans is append-only'); END",
    "CREATE TRIGGER album_move_events_update_guard BEFORE UPDATE ON album_move_events "
    "BEGIN SELECT RAISE(ABORT,'album_move_events is append-only'); END",
    "CREATE TRIGGER album_move_events_delete_guard BEFORE DELETE ON album_move_events "
    "BEGIN SELECT RAISE(ABORT,'album_move_events is append-only'); END",
)


def upgrade() -> None:
    op.execute(_CREATE_PLANS)
    op.execute("CREATE INDEX ix_album_move_plans_parent ON album_move_plans(parent_operation_id)")
    op.execute(_PLANS_INSERT_GUARD)
    op.execute(_CREATE_EVENTS)
    op.execute("CREATE INDEX ix_album_move_events_phase ON album_move_events(phase, operation_id)")
    op.execute(_EVENTS_INSERT_GUARD)
    for statement in _APPEND_ONLY:
        op.execute(statement)


def refuse_downgrade(bind: Connection) -> None:
    if (
        inspect(bind).has_table("album_move_plans")
        and bind.exec_driver_sql("SELECT 1 FROM album_move_plans LIMIT 1").first() is not None
    ):
        raise RuntimeError("Downgrade would discard the journal of albums moved without a copy.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.execute("DROP TRIGGER IF EXISTS album_move_events_insert_guard")
    op.execute("DROP TRIGGER IF EXISTS album_move_events_update_guard")
    op.execute("DROP TRIGGER IF EXISTS album_move_events_delete_guard")
    op.execute("DROP TRIGGER IF EXISTS album_move_plans_insert_guard")
    op.execute("DROP TRIGGER IF EXISTS album_move_plans_update_guard")
    op.execute("DROP TRIGGER IF EXISTS album_move_plans_delete_guard")
    op.execute("DROP INDEX IF EXISTS ix_album_move_events_phase")
    op.execute("DROP TABLE IF EXISTS album_move_events")
    op.execute("DROP INDEX IF EXISTS ix_album_move_plans_parent")
    op.execute("DROP TABLE IF EXISTS album_move_plans")
