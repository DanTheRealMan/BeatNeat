"""Keep the earlier record behind each "Use this file from now on", and each Undo of it.

``file_comparisons`` holds one row per track, so a decision used to replace the earlier record.
``file_comparison_decisions`` keeps what the decision replaced, and ``file_comparison_undos`` the
Undo. Both are append-only. Decisions made before this revision have no row, so no Undo.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

from beatneat.db.migrations.atomic import atomic_step

revision = "0202_file_comparison_decisions"
down_revision = "0201_conversion_settled_later"
branch_labels = None
depends_on = None
# Empty tables only. No existing row or reference changes.
FOREIGN_KEY_CHECK_AFTER = False


@atomic_step
def upgrade() -> None:
    # The file the user agreed to is the one the earlier comparison had observed: its size, date
    # and digest are kept once. A track's id can outlive its row, so no reference holds it here.
    op.execute("""
CREATE TABLE file_comparison_decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT CHECK(decision_id>0),
    run_id TEXT NOT NULL CHECK(length(run_id)=32 AND run_id NOT GLOB '*[^0-9a-f]*'),
    inventory_record_id INTEGER NOT NULL CHECK(inventory_record_id>0),
    path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 32767),
    size_bytes INTEGER NOT NULL CHECK(size_bytes>=0),
    modified_time_ns INTEGER NOT NULL,
    sha256 BLOB NOT NULL CHECK(typeof(sha256)='blob' AND length(sha256)=32),
    decided_at_ns INTEGER NOT NULL CHECK(decided_at_ns>0),
    earlier_size_bytes INTEGER CHECK(earlier_size_bytes>=0),
    earlier_modified_time_ns INTEGER,
    earlier_sha256 BLOB CHECK(earlier_sha256 IS NULL OR
        (typeof(earlier_sha256)='blob' AND length(earlier_sha256)=32)),
    earlier_source TEXT CHECK(earlier_source IN
        ('remembered','manifest','duplicates','beatneat','accepted')),
    earlier_recorded_at_ns INTEGER CHECK(earlier_recorded_at_ns>0),
    earlier_audio_sha256 BLOB CHECK(earlier_audio_sha256 IS NULL OR
        (typeof(earlier_audio_sha256)='blob' AND length(earlier_audio_sha256)=32)),
    earlier_audio_version INTEGER CHECK(earlier_audio_version>0),
    earlier_audio_at_ns INTEGER CHECK(earlier_audio_at_ns>0),
    earlier_outcome TEXT NOT NULL CHECK(earlier_outcome IN ('saved','tags','sound_saved','sound',
        'different','conflict','sound_lost','sound_uncertain')),
    earlier_checked_at_ns INTEGER NOT NULL CHECK(earlier_checked_at_ns>0),
    CHECK((earlier_sha256 IS NULL)=(earlier_source IS NULL) AND
        (earlier_sha256 IS NULL)=(earlier_recorded_at_ns IS NULL)),
    CHECK((earlier_audio_sha256 IS NULL)=(earlier_audio_version IS NULL) AND
        (earlier_audio_sha256 IS NULL)=(earlier_audio_at_ns IS NULL)),
    CHECK((earlier_size_bytes IS NULL)=(earlier_modified_time_ns IS NULL) AND
        (earlier_size_bytes IS NULL)=(earlier_sha256 IS NULL AND earlier_audio_sha256 IS NULL))
) STRICT
    """)
    op.execute(
        "CREATE INDEX ix_file_comparison_decisions_run "
        "ON file_comparison_decisions(run_id,decision_id)"
    )
    op.execute(
        "CREATE INDEX ix_file_comparison_decisions_track "
        "ON file_comparison_decisions(inventory_record_id,decided_at_ns)"
    )
    op.execute("""
CREATE TABLE file_comparison_undos (
    decision_id INTEGER PRIMARY KEY REFERENCES file_comparison_decisions(decision_id),
    undo_id TEXT NOT NULL CHECK(length(undo_id)=32 AND undo_id NOT GLOB '*[^0-9a-f]*'),
    undone_at_ns INTEGER NOT NULL CHECK(undone_at_ns>0)
) STRICT
    """)
    # A decision is only recorded beside the record it made, in the same transaction. An id given
    # by the caller is refused, so REPLACE cannot take a row away either.
    op.execute("""
CREATE TRIGGER file_comparison_decisions_insert_guard BEFORE INSERT ON file_comparison_decisions
WHEN NEW.decision_id!=-1 OR NOT EXISTS (
    SELECT 1 FROM file_comparisons c WHERE c.inventory_record_id=NEW.inventory_record_id
        AND c.outcome='accepted' AND c.source='accepted' AND c.sha256=NEW.sha256
        AND c.size_bytes=NEW.size_bytes AND c.modified_time_ns=NEW.modified_time_ns
        AND c.recorded_at_ns=NEW.decided_at_ns
)
BEGIN SELECT RAISE(ABORT,'A decision needs the record it made'); END
    """)
    # An Undo is only recorded once, beside the earlier record it brought back.
    op.execute("""
CREATE TRIGGER file_comparison_undos_insert_guard BEFORE INSERT ON file_comparison_undos
WHEN EXISTS (SELECT 1 FROM file_comparison_undos u WHERE u.decision_id=NEW.decision_id)
    OR NOT EXISTS (
    SELECT 1 FROM file_comparison_decisions d
    JOIN file_comparisons c ON c.inventory_record_id=d.inventory_record_id
    WHERE d.decision_id=NEW.decision_id
        AND c.outcome=d.earlier_outcome AND c.checked_at_ns=d.earlier_checked_at_ns
        AND c.last_problem IS NULL
        AND c.size_bytes IS d.earlier_size_bytes
        AND c.modified_time_ns IS d.earlier_modified_time_ns
        AND c.sha256 IS d.earlier_sha256 AND c.source IS d.earlier_source
        AND c.recorded_at_ns IS d.earlier_recorded_at_ns
        AND c.audio_sha256 IS d.earlier_audio_sha256
        AND c.audio_version IS d.earlier_audio_version
        AND c.audio_at_ns IS d.earlier_audio_at_ns
        AND c.observed_size=d.size_bytes AND c.observed_mtime_ns=d.modified_time_ns
        AND c.observed_sha256=d.sha256
)
BEGIN SELECT RAISE(ABORT,'An Undo needs the earlier record it brought back'); END
    """)
    for name in ("file_comparison_decisions", "file_comparison_undos"):
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {name}_{action.lower()}_guard BEFORE {action} ON {name} "
                "BEGIN SELECT RAISE(ABORT,'These decisions are append-only'); END"
            )


def refuse_downgrade(bind: Connection) -> None:
    if (
        inspect(bind).has_table("file_comparison_decisions")
        and bind.exec_driver_sql("SELECT 1 FROM file_comparison_decisions LIMIT 1").first()
        is not None
    ):
        raise RuntimeError("Downgrade would lose the earlier records of accepted files.")


@atomic_step
def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.execute("DROP TABLE file_comparison_undos")
    op.execute("DROP TABLE file_comparison_decisions")
