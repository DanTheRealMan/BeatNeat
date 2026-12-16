"""Durable asynchronous operation runs (0.7.78).

Revision ID: 0067_operation_runs
Revises: 0066_reviewer_decisions

Until 0.7.78 the result of a long automation call (a Full Auto batch, a Plex artist merge) lived
only in the HTTP client that waited for it: a killed client or a closed pipe lost the receipt
(a lost ``plex.artists.merge.execute`` receipt had to be rebuilt from its journal).

``operation_runs`` keeps one row per run submitted with ``operations.runs.submit``: the
operation and its arguments, its status (``queued``, ``running``, ``paused``, then
``completed``, ``failed``, ``cancelled`` or ``interrupted``), its progress, the operation's own
result (the receipt) or its error, and the results of earlier segments when a paused run was
resumed. ``operation_run_items`` holds the run's items (its paths) and each item's state, stage
and outcome, so per-item progress and the per-track receipts survive the client and the server.

Guards (they agree with ``db/operation_run_repository.TRANSITIONS``):

* a finished run (``completed``, ``failed``, ``cancelled``, ``interrupted``) never changes, and
  its items neither: an interrupted run can never be reported as a success later;
* the status changes only along the legal transitions;
* a finished run has ``finished_at``, a run in progress has none; ``failed`` has an error,
  ``completed`` none;
* only a finished run may be deleted (the retention setting ``operation_run_retention_days``);
  its items go with it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0067_operation_runs"
down_revision = "0066_reviewer_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATUSES = "'queued','running','paused','completed','failed','cancelled','interrupted'"
_TERMINAL = "'completed','failed','cancelled','interrupted'"
_ITEM_STATES = "'pending','running','completed','failed','skipped'"
# NEW.status -> the statuses it may follow (db/operation_run_repository.TRANSITIONS).
_FOLLOWS = {
    "queued": "'queued','paused'",
    "running": "'queued','running'",
    "paused": "'queued','running','paused'",
    "completed": "'running'",
    "failed": "'queued','running'",
    "cancelled": "'queued','running','paused'",
    "interrupted": "'queued','running'",
}
_MAX_DOCUMENT = 33_554_432  # 32 MiB


def _json_object(column: str, maximum: int) -> str:
    return (
        f"length({column}) BETWEEN 2 AND {maximum} AND json_valid({column}) AND "
        f"json_type({column}) = 'object'"
    )


def update_guard_sql() -> str:
    """The update guard of ``operation_runs`` in SQL every supported SQLite accepts.

    0.7.94 (part A): until then the transition branch named the old status with
    ``RAISE(ABORT, '... from ' || OLD.status)``. An expression as RAISE's message needs SQLite
    3.47 or newer, so every database set-up failed on the Linux CI runners (their Python links
    Ubuntu 22.04's SQLite 3.37.2: ``near "||": syntax error``) while Windows' bundled SQLite
    accepted it. Each illegal (new, old) pair now has its own branch with a literal message (the
    same texts as before), then a literal fallback per new status. Migration
    ``0075_portable_guards_indexes`` recreates the trigger with this SQL in databases the old
    form created; the guard's decisions are unchanged.
    """

    branches: list[str] = []
    terminal = {status.strip("'") for status in _TERMINAL.split(",")}
    # A finished run is refused by the first statement, so only the run states in progress
    # can be the old status of a transition.
    statuses = [
        status.strip("'") for status in _STATUSES.split(",") if status.strip("'") not in terminal
    ]
    for status, follows in _FOLLOWS.items():
        allowed = {item.strip("'") for item in follows.split(",")}
        branches.extend(
            f"WHEN NEW.status = '{status}' AND OLD.status = '{old}' THEN "
            f"RAISE(ABORT, 'an operation run cannot become {status} from {old}')"
            for old in statuses
            if old not in allowed
        )
        branches.append(
            f"WHEN NEW.status = '{status}' AND OLD.status NOT IN ({follows}) THEN "
            f"RAISE(ABORT, 'an operation run cannot become {status} from its status')"
        )
    transitions = "\n                ".join(branches)
    return f"""
        CREATE TRIGGER operation_runs_update_guard BEFORE UPDATE ON operation_runs
        FOR EACH ROW
        BEGIN
            SELECT CASE WHEN OLD.status IN ({_TERMINAL})
                THEN RAISE(ABORT, 'a finished operation run never changes') END;
            SELECT CASE WHEN NEW.run_id != OLD.run_id OR NEW.operation != OLD.operation
                OR NEW.submitted_at != OLD.submitted_at
                THEN RAISE(ABORT, 'an operation run keeps its identity') END;
            SELECT CASE
                {transitions}
            END;
        END
        """


def upgrade() -> None:
    """Create the run and run-item tables with their guards."""

    op.create_table(
        "operation_runs",
        sa.Column("run_id", sa.String(length=32), primary_key=True),
        sa.Column("operation", sa.String(length=128), nullable=False),
        sa.Column("lane", sa.String(length=16)),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("transport", sa.String(length=32), nullable=False),
        sa.Column("arguments_document", sa.Text(), nullable=False),
        sa.Column("control", sa.String(length=16)),
        sa.Column("progress_document", sa.Text(), nullable=False),
        sa.Column("result_document", sa.Text()),
        sa.Column("error_document", sa.Text()),
        sa.Column("segments_document", sa.Text(), nullable=False),
        sa.Column("segment", sa.Integer(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("owner", sa.String(length=128)),
        sa.Column("owner_process_id", sa.Integer()),
        sa.Column("stop_reason", sa.String(length=64)),
        sa.Column("submitted_at", sa.String(length=40), nullable=False),
        sa.Column("started_at", sa.String(length=40)),
        sa.Column("finished_at", sa.String(length=40)),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.CheckConstraint(
            "length(run_id) = 32 AND run_id NOT GLOB '*[^0-9a-f]*' AND "
            "length(operation) BETWEEN 3 AND 128 AND operation NOT GLOB '*[^a-z0-9_.]*' AND "
            "(lane IS NULL OR lane IN ('write','research')) AND "
            f"status IN ({_STATUSES}) AND "
            "length(transport) BETWEEN 1 AND 32 AND transport NOT GLOB '*[^a-z0-9_-]*' AND "
            "(control IS NULL OR control IN ('pause','cancel','drain')) AND "
            f"{_json_object('arguments_document', 16_777_216)} AND "
            f"{_json_object('progress_document', 1_048_576)} AND "
            "(result_document IS NULL OR (length(result_document) BETWEEN 2 AND "
            f"{_MAX_DOCUMENT} AND json_valid(result_document))) AND "
            f"(error_document IS NULL OR ({_json_object('error_document', 1_048_576)})) AND "
            f"length(segments_document) BETWEEN 2 AND {_MAX_DOCUMENT} AND "
            "json_valid(segments_document) AND json_type(segments_document) = 'array' AND "
            "segment >= 1 AND item_count >= 0 AND "
            "(stop_reason IS NULL OR (length(stop_reason) BETWEEN 1 AND 64 AND "
            "stop_reason NOT GLOB '*[^a-z0-9_]*')) AND "
            "length(submitted_at) BETWEEN 19 AND 40 AND length(updated_at) BETWEEN 19 AND 40 AND "
            f"((status IN ({_TERMINAL})) = (finished_at IS NOT NULL)) AND "
            "(status != 'failed' OR error_document IS NOT NULL) AND "
            "(status != 'completed' OR error_document IS NULL) AND "
            "(status != 'queued' OR started_at IS NULL OR segment > 1)",
            name="ck_operation_run_shape",
        ),
    )
    op.create_index("ix_operation_run_status", "operation_runs", ["status", "submitted_at"])
    op.create_index("ix_operation_run_operation", "operation_runs", ["operation", "submitted_at"])
    op.create_index("ix_operation_run_finished", "operation_runs", ["finished_at"])
    op.create_table(
        "operation_run_items",
        sa.Column(
            "run_id",
            sa.String(length=32),
            sa.ForeignKey("operation_runs.run_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("item_index", sa.Integer(), nullable=False),
        sa.Column("item", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("stage", sa.String(length=64)),
        sa.Column("outcome", sa.String(length=128)),
        sa.Column("detail_document", sa.Text()),
        sa.Column("segment", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.String(length=40), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "item_index"),
        sa.CheckConstraint(
            "item_index >= 0 AND length(item) BETWEEN 1 AND 32767 AND "
            f"state IN ({_ITEM_STATES}) AND "
            "(stage IS NULL OR length(stage) BETWEEN 1 AND 64) AND "
            "(outcome IS NULL OR length(outcome) BETWEEN 1 AND 128) AND "
            f"(detail_document IS NULL OR ({_json_object('detail_document', 65_536)})) AND "
            "segment >= 1 AND length(updated_at) BETWEEN 19 AND 40",
            name="ck_operation_run_item_shape",
        ),
    )
    op.create_index("ix_operation_run_item_state", "operation_run_items", ["run_id", "state"])
    op.execute(update_guard_sql())
    op.execute(
        f"""
        CREATE TRIGGER operation_runs_delete_guard BEFORE DELETE ON operation_runs
        FOR EACH ROW WHEN OLD.status NOT IN ({_TERMINAL})
        BEGIN SELECT RAISE(ABORT, 'only a finished operation run may be deleted'); END
        """
    )
    op.execute(
        """
        CREATE TRIGGER operation_runs_insert_guard BEFORE INSERT ON operation_runs
        FOR EACH ROW WHEN NEW.status NOT IN ('queued','running')
        BEGIN SELECT RAISE(ABORT, 'an operation run starts queued or running'); END
        """
    )
    for event in ("INSERT", "UPDATE"):
        row = "NEW"
        op.execute(
            f"""
            CREATE TRIGGER operation_run_items_{event.lower()}_guard
            BEFORE {event} ON operation_run_items FOR EACH ROW
            WHEN EXISTS (SELECT 1 FROM operation_runs run WHERE run.run_id = {row}.run_id
                         AND run.status IN ({_TERMINAL}))
            BEGIN SELECT RAISE(ABORT, 'the items of a finished operation run never change'); END
            """  # nosec B608 # fixed SQL; only the constant status list is joined
        )
    op.execute(
        f"""
        CREATE TRIGGER operation_run_items_delete_guard
        BEFORE DELETE ON operation_run_items FOR EACH ROW
        WHEN EXISTS (SELECT 1 FROM operation_runs run WHERE run.run_id = OLD.run_id
                     AND run.status NOT IN ({_TERMINAL}))
        BEGIN SELECT RAISE(ABORT, 'the items of an operation run in progress are kept'); END
        """  # nosec B608 # fixed SQL; only the constant status list is joined
    )


def downgrade() -> None:
    """Refuse to discard kept runs; empty run tables are dropped."""

    existing = op.get_bind().execute(sa.text("SELECT run_id FROM operation_runs LIMIT 1")).first()
    if existing is not None:
        raise RuntimeError(
            "Operation runs are present; downgrade would discard the kept operation results "
            "and receipts (wait until operation_run_retention_days removes them, or keep the "
            "database at this revision)."
        )
    for name in (
        "operation_run_items_delete_guard",
        "operation_run_items_update_guard",
        "operation_run_items_insert_guard",
        "operation_runs_insert_guard",
        "operation_runs_delete_guard",
        "operation_runs_update_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_operation_run_item_state", table_name="operation_run_items")
    op.drop_table("operation_run_items")
    op.drop_index("ix_operation_run_finished", table_name="operation_runs")
    op.drop_index("ix_operation_run_operation", table_name="operation_runs")
    op.drop_index("ix_operation_run_status", table_name="operation_runs")
    op.drop_table("operation_runs")
