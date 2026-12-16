"""A tranche pilot item may pass as ``already_as_decided`` (0.7.95, production fix).

Revision ID: 0076_tranche_item_verification
Revises: 0075_portable_guards_indexes

0.7.87 made ``tranche_operations._step_pilot_verify`` record a pilot item whose
decision the file already carried out (Full Auto had nothing to write; values and cover read
back) as ``verification = 'already_as_decided'``. ``0071_tranche_jobs`` had created
``tranche_job_items`` with ``CHECK (verification IS NULL OR verification IN ('passed','failed'))``
(``ck_tranche_job_item_shape``) and declared the column ``VARCHAR(16)``, so the first such item
failed with ``CHECK constraint failed: ck_tranche_job_item_shape`` and the
whole tranche job failed at ``pilot_verify``. The unit tests had replaced the item update, so no
test wrote the value through the schema.

SQLite cannot change a CHECK constraint in place. This revision rebuilds the table the way the
repository rebuilds tables for a constraint change (``0068_compact_bulk_file_events``): it reads
the table's indexes and triggers from ``sqlite_master``, creates ``tranche_job_items_rebuild``
with every column, the primary key, both foreign keys and the item check unchanged except that
``verification`` may also be ``'already_as_decided'`` (declared ``VARCHAR(32)``), copies every row
as it is, drops the old table, renames the new one and recreates the indexes and the update and
delete guards from their stored SQL. Plain SQL only (SQLite 3.37.2, the portability floor).

The downgrade rebuilds the 0071 table; an item recorded ``already_as_decided`` is copied as
``passed`` (what 0.7.86 would have needed: the item reads back as decided), so no row is lost.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0076_tranche_item_verification"
down_revision = "0075_portable_guards_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "tranche_job_items"
_SCRATCH = "tranche_job_items_rebuild"
_DECISIONS = "'automatic','candidate','values','keep','hold'"
_ITEM_STATES = "'pending','recorded','written','not_written','failed','skipped'"
_UNWRITTEN_CHECKS = "'unchanged','changed','missing'"
# The verification values the 0071 check allowed, and those this revision allows.
OLD_VERIFICATIONS = ("passed", "failed")
NEW_VERIFICATIONS = ("passed", "failed", "already_as_decided")
_COLUMNS = (
    "tranche_id, item_index, path, current_path, inventory_record_id, decision, pilot, batch, "
    "state, outcome, verification, unwritten_check, frozen_sha256, decision_document, "
    "detail_document, updated_at"
)
_INDEXES = ("ix_tranche_job_item_inventory_record", "ix_tranche_job_item_state")
_TRIGGERS = ("tranche_job_items_delete_guard", "tranche_job_items_update_guard")


def _json_object(column: str, maximum: int) -> str:
    return (
        f"(length({column}) BETWEEN 2 AND {maximum} AND json_valid({column}) AND "
        f"json_type({column}) = 'object')"
    )


def item_check(verifications: Sequence[str]) -> str:
    """``ck_tranche_job_item_shape`` with the given verification values (the rest as in 0071)."""

    allowed = ",".join(f"'{value}'" for value in verifications)
    return (
        "item_index >= 0 AND length(path) BETWEEN 1 AND 32767 AND "
        "length(current_path) BETWEEN 1 AND 32767 AND "
        f"decision IN ({_DECISIONS}) AND pilot IN (0, 1) AND "
        "(batch IS NULL OR batch >= 1) AND "
        f"state IN ({_ITEM_STATES}) AND "
        "(outcome IS NULL OR length(outcome) BETWEEN 1 AND 128) AND "
        f"(verification IS NULL OR verification IN ({allowed})) AND "
        f"(unwritten_check IS NULL OR unwritten_check IN ({_UNWRITTEN_CHECKS})) "
        "AND (frozen_sha256 IS NULL OR (length(frozen_sha256) = 64 AND "
        "frozen_sha256 NOT GLOB '*[^0-9a-f]*')) AND "
        f"{_json_object('decision_document', 1_048_576)} AND "
        f"{_json_object('detail_document', 1_048_576)} AND "
        "length(updated_at) BETWEEN 19 AND 40"
    )


def upgrade() -> None:
    """Rebuild ``tranche_job_items`` allowing ``verification = 'already_as_decided'``."""

    _rebuild(NEW_VERIFICATIONS, verification_width=32, copied_verification="verification")


def downgrade() -> None:
    """Rebuild the 0071 table; ``already_as_decided`` items are copied as ``passed``."""

    _rebuild(
        OLD_VERIFICATIONS,
        verification_width=16,
        copied_verification=(
            "CASE WHEN verification = 'already_as_decided' THEN 'passed' ELSE verification END"
        ),
    )


def _stored_sql(kind: str, names: Sequence[str]) -> list[str]:
    connection = op.get_bind()
    found = {
        str(name): str(sql)
        for name, sql in connection.execute(
            sa.text(
                "SELECT name, sql FROM sqlite_master WHERE type = :kind AND tbl_name = :table "
                "AND sql IS NOT NULL"
            ),
            {"kind": kind, "table": _TABLE},
        ).all()
    }
    if sorted(found) != sorted(names):
        raise RuntimeError(
            f"tranche_job_items has unexpected {kind}s: {', '.join(sorted(found)) or 'none'}."
        )
    return [found[name] for name in sorted(names)]


def _rebuild(
    verifications: Sequence[str], *, verification_width: int, copied_verification: str
) -> None:
    indexes = _stored_sql("index", _INDEXES)
    triggers = _stored_sql("trigger", _TRIGGERS)
    op.execute(f"DROP TABLE IF EXISTS {_SCRATCH}")
    op.execute(
        f"""
        CREATE TABLE {_SCRATCH} (
            tranche_id VARCHAR(32) NOT NULL,
            item_index INTEGER NOT NULL,
            path TEXT NOT NULL,
            current_path TEXT NOT NULL,
            inventory_record_id INTEGER,
            decision VARCHAR(16) NOT NULL,
            pilot INTEGER NOT NULL,
            batch INTEGER,
            state VARCHAR(16) NOT NULL,
            outcome VARCHAR(128),
            verification VARCHAR({int(verification_width)}),
            unwritten_check VARCHAR(16),
            frozen_sha256 VARCHAR(64),
            decision_document TEXT NOT NULL,
            detail_document TEXT NOT NULL,
            updated_at VARCHAR(40) NOT NULL,
            PRIMARY KEY (tranche_id, item_index),
            FOREIGN KEY(tranche_id) REFERENCES tranche_jobs (tranche_id) ON DELETE CASCADE,
            FOREIGN KEY(inventory_record_id) REFERENCES inventory_records (id) ON DELETE SET NULL,
            CONSTRAINT ck_tranche_job_item_shape CHECK ({item_check(verifications)})
        )
        """
    )
    select_columns = _COLUMNS.replace("verification,", f"{copied_verification},", 1)
    op.execute(
        f"INSERT INTO {_SCRATCH} ({_COLUMNS}) SELECT {select_columns} FROM {_TABLE}"  # nosec B608 # fixed names
    )
    copied = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {_SCRATCH}")).scalar_one()  # nosec B608 # fixed names
    kept = op.get_bind().execute(sa.text(f"SELECT count(*) FROM {_TABLE}")).scalar_one()  # nosec B608 # fixed names
    if copied != kept:
        raise RuntimeError("The tranche job items could not all be copied; nothing was changed.")
    op.execute(f"DROP TABLE {_TABLE}")
    op.execute(f"ALTER TABLE {_SCRATCH} RENAME TO {_TABLE}")
    for sql in (*indexes, *triggers):
        op.execute(sql)
