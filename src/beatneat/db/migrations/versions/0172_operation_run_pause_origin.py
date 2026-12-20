"""Keep who asked a run's Pause (0.8.64 review, T1013c/T1013d).

Revision ID: 0172_operation_run_pause_origin
Revises: 0171_media_server_playlist_snapshots

``operation_runs.pause_origin`` keeps who asked the Pause stored in ``control`` for the run's
current segment and not reached yet: ``user`` (Activity, a client), ``schedule_window`` (the
overnight window ended) or ``schedule_disabled`` (its kind was turned off). The run's process
ends the segment with that stop reason (``paused`` for the user's), so the overnight schedule
continues only its own pauses, never the user's. A Cancel, or the end of the segment, clears it;
NULL with a stored Pause is the user's (a Pause stored before). A run whose program ended before
it reached the user's Pause keeps ``user`` when it is marked interrupted, so the schedule does
not continue it.

**Idempotent.** An unreleased build put this column in 0170, so a database stamped 0170 may
have it already: the upgrade adds it only when it is missing, and the downgrade drops it only
when it is there. Both forms of 0170 converge here.

The downgrade drops the column: a Pause still waiting becomes an ordinary (the user's) Pause.
Plain SQL only (SQLite 3.37.2).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0172"
NAME = "operation_run_pause_origin"
revision = f"{NUMBER}_{NAME}"
down_revision = "0171_media_server_playlist_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# A new nullable column: no reference changes.
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "operation_runs"
COLUMN = "pause_origin"
PAUSE_ORIGINS = ("user", "schedule_window", "schedule_disabled")
_ADD_SQL = (
    "ALTER TABLE operation_runs ADD COLUMN pause_origin VARCHAR(32) "
    "CONSTRAINT ck_operation_run_pause_origin CHECK (pause_origin IS NULL OR pause_origin IN "
    "('user', 'schedule_window', 'schedule_disabled'))"
)
_DROP_SQL = "ALTER TABLE operation_runs DROP COLUMN pause_origin"


def _has_column() -> bool:
    rows = op.get_bind().exec_driver_sql("PRAGMA table_info(operation_runs)").fetchall()
    return any(str(row[1]) == COLUMN for row in rows)


def upgrade() -> None:
    if not _has_column():
        op.execute(_ADD_SQL)


def downgrade() -> None:
    if _has_column():
        op.execute(_DROP_SQL)
