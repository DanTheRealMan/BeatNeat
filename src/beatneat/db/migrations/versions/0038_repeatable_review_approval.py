"""Allow a current candidate to receive a fresh immutable approval.

Revision ID: 0038_repeatable_review_approval
Revises: 0037_recheck_file_recovery
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0038_repeatable_review_approval"
down_revision = "0037_recheck_file_recovery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove the obsolete one-decision-per-candidate uniqueness rule."""

    dependent_triggers = _drop_dependent_review_triggers()
    with op.batch_alter_table(
        "review_decisions",
        recreate="always",
        naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
    ) as batch_op:
        batch_op.drop_constraint("uq_review_decisions_candidate_id", type_="unique")
    _restore_triggers(dependent_triggers)


def downgrade() -> None:
    """Restore one decision per candidate when no repeated history is present."""

    dependent_triggers = _drop_dependent_review_triggers()
    with op.batch_alter_table(
        "review_decisions",
        recreate="always",
        naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
    ) as batch_op:
        batch_op.create_unique_constraint("uq_review_decisions_candidate_id", ["candidate_id"])
    _restore_triggers(dependent_triggers)


def _drop_dependent_review_triggers() -> tuple[str, ...]:
    rows = op.get_bind().execute(
        sa.text(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type = 'trigger' AND sql LIKE '%review_decisions%' ORDER BY name"
        )
    )
    definitions: list[str] = []
    for name, statement in rows:
        if not isinstance(name, str) or not isinstance(statement, str):
            raise RuntimeError("SQLite returned an invalid dependent trigger definition.")
        definitions.append(statement)
        quoted = name.replace('"', '""')
        op.execute(f'DROP TRIGGER IF EXISTS "{quoted}"')
    return tuple(definitions)


def _restore_triggers(definitions: tuple[str, ...]) -> None:
    for statement in definitions:
        op.execute(statement)
