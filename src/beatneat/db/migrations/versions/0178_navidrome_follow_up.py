"""Keep Navidrome scan progress separately for each server.

Revision ID: 0178_navidrome_follow_up
Revises: 0177_measurement_vote
"""

from __future__ import annotations

from alembic import op

revision = "0178_navidrome_follow_up"
down_revision = "0177_measurement_vote"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False


def _has_generation() -> bool:
    return any(
        row[1] == "scan_generation"
        for row in op.get_bind().exec_driver_sql("PRAGMA table_info(audio_repair_receipts)")
    )


def _trim_generation() -> None:
    # Trim and Undo finish in place. Receipts are retained, so the largest
    # indexed generation is the counter even when a later Undo replaces it.
    if not _has_generation():
        op.execute(
            "ALTER TABLE audio_repair_receipts ADD COLUMN scan_generation INTEGER "
            "NOT NULL DEFAULT 0 CHECK (typeof(scan_generation) = 'integer' "
            "AND scan_generation >= 0)"
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_audio_repair_receipts_scan "
        "ON audio_repair_receipts(scan_generation)"
    )
    for action, transition in (
        ("insert", "INSERT"),
        ("update", "UPDATE OF state, undone_at"),
    ):
        completed = (
            ""
            if action == "insert"
            else "AND (OLD.state = 'pending' "
            "OR (OLD.undone_at IS NULL AND NEW.undone_at IS NOT NULL))"
        )
        op.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS trg_trim_scan_{action}
            AFTER {transition} ON audio_repair_receipts
            WHEN NEW.state = 'done' {completed}
            BEGIN
                UPDATE audio_repair_receipts
                SET scan_generation = (SELECT max(scan_generation) FROM audio_repair_receipts) + 1
                WHERE operation_id = NEW.operation_id;
            END
            """  # nosec B608 # migration-owned literals only
        )


def upgrade() -> None:
    # A restart after either DDL step preserves the previous proof.
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS navidrome_scan_state (
            server_scope TEXT PRIMARY KEY NOT NULL
                CHECK (length(server_scope) = 64 AND server_scope NOT GLOB '*[^0-9a-f]*'),
            revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
            starting_positions TEXT NOT NULL
                CHECK (length(CAST(starting_positions AS BLOB)) BETWEEN 2 AND 4096
                    AND json_valid(starting_positions)
                    AND json_type(starting_positions) = 'object'),
            covered_positions TEXT,
            proven_at INTEGER,
            proof_kind TEXT,
            reread_started_at INTEGER CHECK (reread_started_at >= 0),
            problem TEXT CHECK (problem IN
                ('busy','unreachable','connection','unconfirmed','scan_error','evidence')),
            next_attempt_at INTEGER CHECK (next_attempt_at >= 0),
            CHECK ((problem IS NULL) = (next_attempt_at IS NULL)),
            CHECK (
                (covered_positions IS NULL AND proven_at IS NULL AND proof_kind IS NULL)
                OR (covered_positions IS NOT NULL AND proven_at IS NOT NULL
                    AND proof_kind IS NOT NULL AND proven_at >= 0
                    AND proof_kind IN ('quick','full')
                    AND length(CAST(covered_positions AS BLOB)) BETWEEN 2 AND 4096
                    AND json_valid(covered_positions) AND json_type(covered_positions) = 'object')
            )
        ) STRICT
        """
    )
    _trim_generation()


def downgrade() -> None:
    # Losing this derived state requires a new baseline scan. No file evidence is lost.
    op.execute("DROP TABLE IF EXISTS navidrome_scan_state")
    op.execute("DROP TRIGGER IF EXISTS trg_trim_scan_insert")
    op.execute("DROP TRIGGER IF EXISTS trg_trim_scan_update")
    op.execute("DROP INDEX IF EXISTS ix_audio_repair_receipts_scan")
    if _has_generation():
        op.execute("ALTER TABLE audio_repair_receipts DROP COLUMN scan_generation")
