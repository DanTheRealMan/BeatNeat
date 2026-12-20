"""A sanctioned, logged way to remove or thin superseded research (0.7.78).

Revision ID: 0069_research_retention_log
Revises: 0068_compact_bulk_file_events

Since 0009-0013 the research history (identification runs, their candidates and evidence,
provider results and lookup attempts) cannot be deleted at all. 0.7.78's database retention
(``application/database_retention``, ``maintenance.database.prune``) removes research runs that
newer research replaced, or thins them to the rows later research still reads; this revision
lets it, and only it, do so:

* ``research_retention_log`` records every handled run (``action`` ``removed`` or ``thinned``,
  its file, its creation time, the plan, when). It is append-only, and its insert guard refuses
  a run that is unfinished, is a file's current run, is a file's newest run, holds a selected or
  applied candidate, or holds a candidate a Review decision, execution snapshot, artwork
  authorization or artwork snapshot names; ``removed`` also refuses a run holding AcoustID
  fingerprint matches;
* the five history guards keep refusing every deletion except: a removed run's rows; a thinned
  run's lookup attempts and provider results other than AcoustID fingerprint matches (its run
  row, candidates and evidence stay).

The other rules of the retention (journal references, reviewer decisions, reusable evidence,
version markers, newest recording payloads, alias evidence) are checked by the service in the
same transaction.
Two indexes serve the guard: ``review_decisions(candidate_id)`` and
``inventory_records(current_identification_run_id)``. The downgrade restores the guards as they
were and drops the log (runs it records stay removed).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0069_research_retention_log"
down_revision = "0068_compact_bulk_file_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOGGED = "SELECT 1 FROM research_retention_log AS logged WHERE logged.run_id = {run}"
_REMOVED = _LOGGED + " AND logged.action = 'removed'"

# The history guards as 0009-0013 left them (whitespace aside).
ORIGINAL_GUARDS = {
    "protect_identification_run_history": (
        "identification_runs",
        """
        create trigger protect_identification_run_history
        before delete on identification_runs
        begin
            select raise(abort, 'normalized identification run history prevents deletion');
        end
        """,
    ),
    "protect_identification_candidate_history": (
        "identification_candidates",
        """
        create trigger protect_identification_candidate_history
        before delete on identification_candidates
        when old.identification_run_id is not null
        begin
            select raise(abort, 'normalized candidate history prevents deletion');
        end
        """,
    ),
    "protect_candidate_evidence_history": (
        "candidate_evidence",
        """
        create trigger protect_candidate_evidence_history
        before delete on candidate_evidence
        when exists (
            select 1 from identification_candidates
            where id = old.candidate_id and identification_run_id is not null
        )
        begin
            select raise(abort, 'normalized candidate evidence history prevents deletion');
        end
        """,
    ),
    "protect_provider_result_history": (
        "provider_results",
        """
        create trigger protect_provider_result_history
        before delete on provider_results
        begin
            select raise(abort, 'normalized provider result history prevents deletion');
        end
        """,
    ),
    "protect_provider_lookup_attempt_history": (
        "provider_lookup_attempts",
        """
        create trigger protect_provider_lookup_attempt_history
        before delete on provider_lookup_attempts
        begin
            select raise(abort, 'normalized provider attempt history prevents deletion');
        end
        """,
    ),
}
RETENTION_GUARDS = {
    "protect_identification_run_history": f"""
        CREATE TRIGGER protect_identification_run_history
        BEFORE DELETE ON identification_runs
        WHEN NOT EXISTS ({_REMOVED.format(run="old.id")})
        BEGIN
            SELECT RAISE(ABORT, 'normalized identification run history prevents deletion');
        END
        """,  # nosec B608 # fixed SQL; the f-string only joins the log-lookup fragment
    "protect_identification_candidate_history": f"""
        CREATE TRIGGER protect_identification_candidate_history
        BEFORE DELETE ON identification_candidates
        WHEN old.identification_run_id IS NOT NULL
            AND NOT EXISTS ({_REMOVED.format(run="old.identification_run_id")})
        BEGIN
            SELECT RAISE(ABORT, 'normalized candidate history prevents deletion');
        END
        """,  # nosec B608 # fixed SQL; the f-string only joins the log-lookup fragment
    "protect_candidate_evidence_history": f"""
        CREATE TRIGGER protect_candidate_evidence_history
        BEFORE DELETE ON candidate_evidence
        WHEN EXISTS (
            SELECT 1 FROM identification_candidates AS candidate
            WHERE candidate.id = old.candidate_id
              AND candidate.identification_run_id IS NOT NULL
              AND NOT EXISTS ({_REMOVED.format(run="candidate.identification_run_id")})
        )
        BEGIN
            SELECT RAISE(ABORT, 'normalized candidate evidence history prevents deletion');
        END
        """,  # nosec B608 # fixed SQL; the f-string only joins the log-lookup fragment
    "protect_provider_result_history": f"""
        CREATE TRIGGER protect_provider_result_history
        BEFORE DELETE ON provider_results
        WHEN NOT EXISTS ({_REMOVED.format(run="old.identification_run_id")})
            AND (NOT EXISTS ({_LOGGED.format(run="old.identification_run_id")})
                 OR (old.provider = 'acoustid' AND old.result_kind = 'fingerprint_match'))
        BEGIN
            SELECT RAISE(ABORT, 'normalized provider result history prevents deletion');
        END
        """,  # nosec B608 # fixed SQL; the f-string only joins the log-lookup fragment
    "protect_provider_lookup_attempt_history": f"""
        CREATE TRIGGER protect_provider_lookup_attempt_history
        BEFORE DELETE ON provider_lookup_attempts
        WHEN NOT EXISTS ({_LOGGED.format(run="old.identification_run_id")})
        BEGIN
            SELECT RAISE(ABORT, 'normalized provider attempt history prevents deletion');
        END
        """,  # nosec B608 # fixed SQL; the f-string only joins the log-lookup fragment
}
LOG_INSERT_GUARD = """
    CREATE TRIGGER research_retention_log_insert_guard
    BEFORE INSERT ON research_retention_log
    FOR EACH ROW
    BEGIN
        SELECT CASE WHEN NOT EXISTS (
            SELECT 1 FROM identification_runs AS run
            WHERE run.id = NEW.run_id AND run.inventory_record_id = NEW.inventory_record_id
              AND run.created_at = NEW.run_created_at)
            THEN RAISE(ABORT, 'research retention names an unknown run') END;
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM identification_runs AS run
            WHERE run.id = NEW.run_id
              AND (run.status IN ('queued', 'running') OR run.completed_at IS NULL))
            THEN RAISE(ABORT, 'research retention cannot remove an unfinished run') END;
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM inventory_records AS inventory
            WHERE inventory.current_identification_run_id = NEW.run_id)
            THEN RAISE(ABORT, 'research retention cannot remove a current run') END;
        SELECT CASE WHEN NOT EXISTS (
            SELECT 1 FROM identification_runs AS newer
            WHERE newer.inventory_record_id = NEW.inventory_record_id
              AND newer.created_at > NEW.run_created_at)
            THEN RAISE(ABORT, 'research retention cannot remove a file''s newest run') END;
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM identification_candidates AS candidate
            WHERE candidate.identification_run_id = NEW.run_id
              AND candidate.status IN ('selected', 'applied'))
            THEN RAISE(ABORT, 'research retention cannot remove a selected or applied candidate')
            END;
        SELECT CASE WHEN EXISTS (
            SELECT 1 FROM identification_candidates AS candidate
            WHERE candidate.identification_run_id = NEW.run_id AND (
                EXISTS (SELECT 1 FROM review_decisions AS decision
                        WHERE decision.candidate_id = candidate.id)
                OR EXISTS (SELECT 1 FROM review_execution_snapshots AS snapshot
                           WHERE snapshot.candidate_id = candidate.id)
                OR EXISTS (SELECT 1 FROM artwork_authorizations AS authorized
                           WHERE authorized.candidate_id = candidate.id)
                OR EXISTS (SELECT 1 FROM artwork_execution_snapshots AS artwork_snapshot
                           WHERE artwork_snapshot.candidate_id = candidate.id)))
            THEN RAISE(ABORT, 'research retention cannot remove a candidate a decision names')
            END;
        SELECT CASE WHEN NEW.action = 'removed' AND EXISTS (
            SELECT 1 FROM provider_results AS result
            WHERE result.identification_run_id = NEW.run_id
              AND result.provider = 'acoustid' AND result.result_kind = 'fingerprint_match')
            THEN RAISE(ABORT, 'research retention cannot remove AcoustID fingerprint matches')
            END;
    END
    """


def upgrade() -> None:
    """Create the log and its guards, then let the history guards honour it."""

    connection = op.get_bind()
    for name, (_table, original) in ORIGINAL_GUARDS.items():
        current = connection.execute(
            sa.text("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = :name"),
            {"name": name},
        ).scalar_one_or_none()
        if current is None or _normalized(current) != _normalized(original):
            raise RuntimeError(f"The research history guard {name} has an unexpected shape.")
    op.create_table(
        "research_retention_log",
        sa.Column("sequence", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("inventory_record_id", sa.Integer(), nullable=False),
        sa.Column("run_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("plan_id", sa.String(length=64), nullable=False),
        sa.Column("pruned_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(run_id) BETWEEN 1 AND 36 AND action IN ('removed', 'thinned') AND "
            "inventory_record_id > 0 AND length(plan_id) = 64 AND "
            "plan_id NOT GLOB '*[^0-9a-f]*'",
            name="ck_research_retention_log_shape",
        ),
        sa.UniqueConstraint("run_id", "action", name="uq_research_retention_log_run_action"),
    )
    op.create_index(
        "ix_research_retention_log_inventory",
        "research_retention_log",
        ["inventory_record_id", "sequence"],
    )
    op.create_index("ix_review_decisions_candidate", "review_decisions", ["candidate_id"])
    op.create_index(
        "ix_inventory_records_current_run",
        "inventory_records",
        ["current_identification_run_id"],
    )
    op.execute(LOG_INSERT_GUARD)
    for event in ("UPDATE", "DELETE"):
        op.execute(
            f"""
            CREATE TRIGGER research_retention_log_{event.lower()}_guard
            BEFORE {event} ON research_retention_log
            FOR EACH ROW BEGIN
                SELECT RAISE(ABORT, 'the research retention log is append-only');
            END
            """
        )
    for name, sql in RETENTION_GUARDS.items():
        op.execute(f"DROP TRIGGER {name}")
        op.execute(sql)


def downgrade() -> None:
    """Restore the history guards that refuse every deletion, and drop the log."""

    for name, (_table, original) in ORIGINAL_GUARDS.items():
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
        op.execute(original)
    for name in (
        "research_retention_log_insert_guard",
        "research_retention_log_update_guard",
        "research_retention_log_delete_guard",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    op.drop_index("ix_inventory_records_current_run", table_name="inventory_records")
    op.drop_index("ix_review_decisions_candidate", table_name="review_decisions")
    op.drop_index("ix_research_retention_log_inventory", table_name="research_retention_log")
    op.drop_table("research_retention_log")


def _normalized(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip().casefold()
