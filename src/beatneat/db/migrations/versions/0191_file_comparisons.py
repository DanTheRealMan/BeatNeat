"""A file's remembered bytes and latest comparison. No media write authority."""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect
from sqlalchemy.engine import Connection

revision = "0191_file_comparisons"
down_revision = "0190_m3u_previews"
branch_labels = None
depends_on = None
# Add empty child tables and an index only. No existing rows or foreign keys
# change, so this revision needs no extra whole-Library validation pass.
FOREIGN_KEY_CHECK_AFTER = False


def upgrade() -> None:
    # The inventory primary key saves a second copy of every path. The digest of
    # its normalized form binds the evidence even if the row is later renamed.
    op.execute("""
CREATE TABLE file_comparisons (
    inventory_record_id INTEGER PRIMARY KEY REFERENCES inventory_records(id) ON DELETE CASCADE,
    path_key BLOB NOT NULL CHECK(typeof(path_key)='blob' AND length(path_key)=32),
    size_bytes INTEGER CHECK(size_bytes>=0),
    modified_time_ns INTEGER,
    sha256 BLOB CHECK(sha256 IS NULL OR (typeof(sha256)='blob' AND length(sha256)=32)),
    source TEXT CHECK(source IN ('remembered','manifest','duplicates','beatneat','accepted')),
    recorded_at_ns INTEGER CHECK(recorded_at_ns>0),
    audio_sha256 BLOB CHECK(audio_sha256 IS NULL OR
        (typeof(audio_sha256)='blob' AND length(audio_sha256)=32)),
    audio_version INTEGER CHECK(audio_version>0),
    audio_at_ns INTEGER CHECK(audio_at_ns>0),
    outcome TEXT NOT NULL CHECK(outcome IN (
        'different','conflict','sound','saved','tags','sound_saved','missing','unreadable','unstable',
        'uncovered','remembered','same','accepted','written','audio_same','audio_unknown',
        'sound_lost','sound_uncertain')),
    last_problem TEXT CHECK(last_problem IN ('missing','unreadable','unstable','audio_unknown')),
    checked_at_ns INTEGER NOT NULL CHECK(checked_at_ns>0),
    observed_size INTEGER CHECK(observed_size>=0),
    observed_mtime_ns INTEGER,
    observed_sha256 BLOB CHECK(observed_sha256 IS NULL OR
        (typeof(observed_sha256)='blob' AND length(observed_sha256)=32)),
    CHECK((sha256 IS NULL)=(source IS NULL) AND (sha256 IS NULL)=(recorded_at_ns IS NULL)),
    CHECK((audio_sha256 IS NULL)=(audio_version IS NULL) AND
        (audio_sha256 IS NULL)=(audio_at_ns IS NULL)),
    CHECK((size_bytes IS NULL)=(modified_time_ns IS NULL) AND
        (size_bytes IS NULL)=(sha256 IS NULL AND audio_sha256 IS NULL)),
    CHECK((observed_sha256 IS NULL)=(observed_size IS NULL) AND
        (observed_sha256 IS NULL)=(observed_mtime_ns IS NULL)),
    CHECK((outcome IN ('saved','tags','sound_saved','sound','different','conflict',
        'sound_lost','sound_uncertain'))
        =(observed_sha256 IS NOT NULL)),
    CHECK(last_problem IS NULL OR observed_sha256 IS NOT NULL),
    CHECK(sha256 IS NULL OR observed_sha256 IS NULL OR sha256!=observed_sha256),
    CHECK(outcome NOT IN ('tags','sound_saved','sound_lost') OR audio_sha256 IS NOT NULL),
    CHECK(outcome!='sound_uncertain' OR (size_bytes IS NOT NULL AND observed_size<size_bytes)),
    CHECK(outcome NOT IN ('sound','audio_same','audio_unknown') OR sha256 IS NULL),
    CHECK(outcome NOT IN ('same','different','remembered','accepted','written')
        OR sha256 IS NOT NULL),
    CHECK(outcome NOT IN ('audio_same','audio_unknown','sound') OR audio_sha256 IS NOT NULL),
    CHECK(outcome NOT IN ('uncovered','conflict') OR size_bytes IS NULL),
    CHECK(outcome NOT IN ('saved','sound_saved','tags') OR (size_bytes IS NOT NULL AND
        (size_bytes!=observed_size OR modified_time_ns!=observed_mtime_ns))),
    CHECK(outcome!='written' OR source='beatneat'),
    CHECK(outcome!='accepted' OR source='accepted'),
    CHECK(outcome!='remembered' OR source='remembered')
) STRICT
    """)
    op.create_index(
        "ix_file_comparisons_outcome", "file_comparisons", ["outcome", "inventory_record_id"]
    )
    # An id can outlive the track until the retry reports its removal. No path,
    # file version or permission to accept a save survives in the retry list.
    op.execute("""
CREATE TABLE file_comparison_retries (
    run_id TEXT NOT NULL REFERENCES operation_runs(run_id) ON DELETE CASCADE,
    page INTEGER NOT NULL CHECK(page>=0),
    inventory_record_id INTEGER NOT NULL CHECK(inventory_record_id>0),
    cause TEXT NOT NULL CHECK(cause IN ('unstable','missing')),
    PRIMARY KEY(run_id,page,inventory_record_id)
) STRICT, WITHOUT ROWID
    """)


def refuse_downgrade(bind: Connection) -> None:
    if (
        inspect(bind).has_table("file_comparison_retries")
        and bind.exec_driver_sql("SELECT 1 FROM file_comparison_retries LIMIT 1").first()
        is not None
    ):
        raise RuntimeError("Downgrade would lose the retry list of a file comparison.")
    if (
        inspect(bind).has_table("file_comparisons")
        and bind.exec_driver_sql("SELECT 1 FROM file_comparisons LIMIT 1").first() is not None
    ):
        raise RuntimeError("Downgrade would lose the remembered files and their comparisons.")


def downgrade() -> None:
    refuse_downgrade(op.get_bind())
    op.drop_table("file_comparison_retries")
    op.drop_table("file_comparisons")
