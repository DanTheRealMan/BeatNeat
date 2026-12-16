"""Limit sibling album image copies to separately authorized companion bytes."""

from __future__ import annotations

from collections.abc import Sequence
from importlib import import_module
from typing import cast

import sqlalchemy as sa
from alembic import op

revision = "0112_cover_companion_copies"
down_revision = "0111_audio_leveling"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The authorization table has no foreign keys. The journal trigger guards future inserts.
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "cover_companion_copy_authorizations"
_EVENT_GUARD = "companion_creation_events_insert_guard"
_ERROR = "        THEN RAISE(ABORT, 'companion images require exact artwork authority') END;"

# The same-track guard from 0107 still applies unchanged. An additional alternative lets
# precisely one destination file use its own image-only authority.
_COPY_MATCH = """
        AND NOT EXISTS (
            SELECT 1 FROM cover_companion_copy_authorizations AS copy
            WHERE copy.id = json_extract(NEW.plan_document, '$.authority')
              AND copy.parent_operation_id = NEW.parent_operation_id
              AND copy.plan_document = NEW.plan_document
              AND NOT EXISTS (
                  SELECT 1 FROM artwork_transaction_events AS artwork
                  WHERE artwork.review_decision_id = copy.parent_decision_id
                      OR artwork.operation_id = copy.parent_operation_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM companion_creation_events AS used
                  WHERE used.parent_operation_id = copy.parent_operation_id
                    AND json_extract(used.plan_document, '$.authority') = copy.id
              )
        )
"""


def _old_guard() -> str:
    migration = import_module("mp3_cleaner.db.migrations.versions.0107_companion_creation")
    return cast(str, migration._GUARD)


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("parent_decision_id", sa.String(200), nullable=False),
        sa.Column("parent_operation_id", sa.String(32), nullable=False),
        sa.Column("parent_source", sa.Text(), nullable=False),
        sa.Column("plan_document", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "length(id) = 36 AND id NOT GLOB '*[^0-9a-f-]*' "
            "AND length(parent_operation_id) = 32 "
            "AND parent_operation_id NOT GLOB '*[^0-9a-f]*' "
            "AND json_valid(plan_document) AND json_type(plan_document) = 'object' "
            "AND length(plan_document) BETWEEN 2 AND 131072",
            name="ck_cover_companion_copy_authorization_shape",
        ),
    )
    op.execute(
        """
        CREATE TRIGGER cover_companion_copy_authorizations_insert_guard
        BEFORE INSERT ON cover_companion_copy_authorizations
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN NOT COALESCE((
                json_extract(NEW.plan_document, '$.authority') = NEW.id
                AND json_extract(NEW.plan_document, '$.kind')
                    IN ('cover_front', 'cover_back', 'cover_disc')
                AND length(json_extract(NEW.plan_document, '$.plan_id')) = 64
                AND length(json_extract(NEW.plan_document, '$.owner')) > 0
                AND length(json_extract(NEW.plan_document, '$.target')) > 0
                AND json_extract(NEW.plan_document, '$.owner') != NEW.parent_source
                AND length(json_extract(NEW.plan_document, '$.sha256')) = 64
                AND json_extract(NEW.plan_document, '$.sha256') NOT GLOB '*[^0-9a-f]*'
                AND json_type(NEW.plan_document, '$.size_bytes') = 'integer'
                AND json_extract(NEW.plan_document, '$.size_bytes') > 0
                AND EXISTS (
                    SELECT 1 FROM artwork_execution_snapshots AS snapshot
                    WHERE snapshot.decision_id = NEW.parent_decision_id
                      AND snapshot.source_path = NEW.parent_source
                      AND snapshot.apply_authorized = 1
                )
                AND NOT EXISTS (
                    SELECT 1 FROM artwork_transaction_events AS artwork
                    WHERE artwork.review_decision_id = NEW.parent_decision_id
                        OR artwork.operation_id = NEW.parent_operation_id
                )
            ), 0) THEN RAISE(ABORT, 'cover copies require exact current image-only authority') END;
        END
        """
    )
    for action in ("UPDATE", "DELETE"):
        op.execute(
            f"CREATE TRIGGER {_TABLE}_{action.lower()}_guard BEFORE {action} ON {_TABLE} "
            "BEGIN SELECT RAISE(ABORT, 'cover copy authority is append-only'); END"
        )
    old = _old_guard()
    if old.count(_ERROR) != 1:
        raise RuntimeError("The existing companion creation authority guard is unavailable.")
    op.execute(f"DROP TRIGGER {_EVENT_GUARD}")
    op.execute(old.replace(_ERROR, _COPY_MATCH.rstrip() + "\n" + _ERROR))


def downgrade() -> None:
    live_copies = (
        op.get_bind()
        .execute(
            sa.text(
                """
            SELECT 1
            FROM companion_creation_events AS event
            JOIN cover_companion_copy_authorizations AS copy
              ON copy.id = json_extract(event.plan_document, '$.authority')
            WHERE event.event_type NOT IN ('ABORTED', 'UNDONE')
              AND NOT EXISTS (
                  SELECT 1 FROM companion_creation_events AS later
                  WHERE later.operation_id = event.operation_id
                    AND later.event_index > event.event_index
              )
            LIMIT 1
            """
            )
        )
        .scalar()
    )
    if live_copies:
        raise RuntimeError(
            "Recover pending sibling album image copies and undo committed copies "
            "before downgrading this database."
        )
    op.execute(f"DROP TRIGGER {_EVENT_GUARD}")
    op.execute(_old_guard())
    op.drop_table(_TABLE)
