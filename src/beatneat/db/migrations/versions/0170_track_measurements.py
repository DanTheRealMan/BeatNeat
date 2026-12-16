"""Keep each track's current mood, tempo and key measurement outcome (0.8.64).

Revision ID: 0170_track_measurements
Revises: 0165_repair_receipt_pending

The batch measurements (``library.tempo_key.batch.measure``, ``library.mood.batch.measure``) keep
their per-track results in ``tempo_key_batch_tracks``, which belongs to the run: a finished run is
deleted after ``operation_run_retention_days`` (30 by default) and its tracks with it. The
overnight measurement (``overnight_measure``) measures only the tracks without a current
measurement, the Genre explorer and the mood playlist rules read measured tempo and key, and Home
counts how much of the Library is measured: all of that needs a record that outlives the run.

``track_measurements`` holds one row per track and kind (``tempo_key`` or ``mood``): the file's
size and modification time when it was measured, the outcome (``measured`` or why not, such as
``held_by_policy`` or ``read_failed``), for tempo and key the measured BPM and opening key, whether
the measurement suggested a tag change, and the run whose checkpoint holds the full result (no
foreign key: the row outlives the run). The mood readings themselves stay in
``track_mood_observations``.

**Bound to the bytes it measured.** As for the mood observations (0121), a row can be written only
while the inventory record has the same size and modification time, and a change of the record's
path, size or modification time deletes its rows, so a row that exists is current. A deleted
track's rows go with it (``ON DELETE CASCADE``). The modification time keeps the inventory's
signed range (a file dated before 1970 has a negative one). Nothing here is a write authority:
tags change only through the separately previewed and confirmed writes.

**Carried from the earlier runs.** The upgrade fills the table from the batch measurements already
in ``tempo_key_batch_tracks`` (the whole-Library runs made before 0.8.64 among them), so the
overnight measurement goes on where they stopped instead of measuring again. A track is carried
only while its inventory record still has the path, size and modification time the run measured
(a file moved or replaced since is measured again), only with an outcome that is kept (not
``source_changed``, ``read_failed``, ``decode_failed``, ``unavailable`` or ``cancelled``, which
are measured again), and from its latest run of each kind; tempo and key carry the measured BPM
and the key written as a tag would hold it ("F# minor" -> "F#m"). Mood observations already
count as measured by themselves (``db/track_measurements.has_current``).

**A change counter.** Every insert, update and delete of a row bumps the ``measurements``
counter of ``data_generations`` (migration 0084) in the same transaction, so a reader that keeps
what it read (the Genre explorer's facts) knows when to read again. Its triggers are created after
the upgrade's fill.

The downgrade drops the table, its triggers and its counter: every row is measured again from the
files, nothing else refers to it, and no choice of the user's is kept in it. Plain SQL only
(SQLite 3.37.2).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# The revision's number, in this one place (a renumber at a merge changes this line, the file's
# name and ``down_revision``); the tests find the revision by its name.
NUMBER = "0170"
NAME = "track_measurements"
revision = f"{NUMBER}_{NAME}"
down_revision = "0165_repair_receipt_pending"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
# A new table, filled only with rows whose track exists: no existing reference changes.
FOREIGN_KEY_CHECK_AFTER = False

TABLE = "track_measurements"
KINDS = ("tempo_key", "mood")
INVALIDATE_TRIGGER = "trg_inventory_measurement_invalidate"
SOURCE_TRIGGERS = ("trg_track_measurement_source_insert", "trg_track_measurement_source_update")
# The change counter (``data_generations``, migration 0084) and its triggers.
GENERATION = "measurements"
GENERATION_TRIGGERS = (
    "trg_generation_track_measurements_insert",
    "trg_generation_track_measurements_update",
    "trg_generation_track_measurements_delete",
)
# The triggers' SQL, written out (literal statements, no string building).
_INVALIDATE_SQL = """
    CREATE TRIGGER trg_inventory_measurement_invalidate
    AFTER UPDATE OF path, size_bytes, modified_time_ns ON inventory_records
    FOR EACH ROW WHEN NEW.path <> OLD.path OR NEW.size_bytes <> OLD.size_bytes
         OR NEW.modified_time_ns <> OLD.modified_time_ns
    BEGIN
        DELETE FROM track_measurements WHERE track_id = NEW.id;
    END
"""
_SOURCE_INSERT_SQL = """
    CREATE TRIGGER trg_track_measurement_source_insert
    BEFORE INSERT ON track_measurements
    FOR EACH ROW WHEN NOT EXISTS (
        SELECT 1 FROM inventory_records WHERE id = NEW.track_id
             AND size_bytes = NEW.size_bytes AND modified_time_ns = NEW.modified_time_ns
    )
    BEGIN
        SELECT RAISE(ABORT, 'the inventory source snapshot changed');
    END
"""
_SOURCE_UPDATE_SQL = """
    CREATE TRIGGER trg_track_measurement_source_update
    BEFORE UPDATE ON track_measurements
    FOR EACH ROW WHEN NOT EXISTS (
        SELECT 1 FROM inventory_records WHERE id = NEW.track_id
             AND size_bytes = NEW.size_bytes AND modified_time_ns = NEW.modified_time_ns
    )
    BEGIN
        SELECT RAISE(ABORT, 'the inventory source snapshot changed');
    END
"""
_GENERATION_SQL = (
    "INSERT OR IGNORE INTO data_generations (name, generation) VALUES ('measurements', 0)",
    "CREATE TRIGGER trg_generation_track_measurements_insert AFTER INSERT ON track_measurements "
    "BEGIN UPDATE data_generations SET generation = generation + 1 "
    "WHERE name = 'measurements'; END",
    "CREATE TRIGGER trg_generation_track_measurements_update AFTER UPDATE ON track_measurements "
    "BEGIN UPDATE data_generations SET generation = generation + 1 "
    "WHERE name = 'measurements'; END",
    "CREATE TRIGGER trg_generation_track_measurements_delete AFTER DELETE ON track_measurements "
    "BEGIN UPDATE data_generations SET generation = generation + 1 "
    "WHERE name = 'measurements'; END",
)
_GENERATION_DROP_SQL = (
    "DROP TRIGGER IF EXISTS trg_generation_track_measurements_insert",
    "DROP TRIGGER IF EXISTS trg_generation_track_measurements_update",
    "DROP TRIGGER IF EXISTS trg_generation_track_measurements_delete",
    "DELETE FROM data_generations WHERE name = 'measurements'",
)
# The earlier runs' results, as above: the latest kept outcome of each track and kind whose file is
# unchanged since, at the same path. ``outcome`` passes the table's own check (lower-case letters
# and underscores).
_BACKFILL_SQL = """
    INSERT INTO track_measurements (
        track_id, kind, size_bytes, modified_time_ns, outcome, bpm, initial_key, has_suggestion,
        run_id, measured_at
    )
    SELECT track_id, kind, size_bytes, modified_time_ns, outcome,
           CASE WHEN kind = 'tempo_key' AND outcome = 'measured' AND bpm > 0 AND bpm <= 999
                THEN bpm END,
           CASE WHEN kind = 'tempo_key' AND outcome = 'measured' THEN
                CASE WHEN shown GLOB '[A-G] minor' OR shown GLOB '[A-G][#b] minor'
                     THEN substr(shown, 1, length(shown) - 6) || 'm'
                     WHEN shown GLOB '[A-G] major' OR shown GLOB '[A-G][#b] major'
                     THEN substr(shown, 1, length(shown) - 6) END
           END,
           CASE WHEN outcome = 'measured' AND has_suggestion = 1 THEN 1 ELSE 0 END,
           run_id, measured_at
    FROM (
        SELECT track.inventory_id AS track_id,
               CASE run.operation WHEN 'library.tempo_key.batch.measure' THEN 'tempo_key'
                    ELSE 'mood' END AS kind,
               track.size_bytes AS size_bytes,
               track.modified_time_ns AS modified_time_ns,
               track.outcome AS outcome,
               CASE WHEN json_valid(track.measurement_document)
                    THEN CAST(json_extract(track.measurement_document, '$.bpm') AS REAL) END
                    AS bpm,
               CASE WHEN json_valid(track.measurement_document)
                    THEN json_extract(track.measurement_document, '$.initial_key') END AS shown,
               track.has_suggestion AS has_suggestion,
               track.run_id AS run_id,
               coalesce(run.finished_at, run.updated_at, run.submitted_at) AS measured_at,
               row_number() OVER (
                   PARTITION BY track.inventory_id, run.operation
                   ORDER BY coalesce(run.finished_at, run.updated_at, run.submitted_at) DESC,
                            track.run_id DESC
               ) AS latest
        FROM tempo_key_batch_tracks AS track
        JOIN operation_runs AS run ON run.run_id = track.run_id
        JOIN inventory_records AS inventory ON inventory.id = track.inventory_id
             AND inventory.normalized_path = track.normalized_path
             AND inventory.size_bytes = track.size_bytes
             AND inventory.modified_time_ns = track.modified_time_ns
        WHERE run.operation IN ('library.tempo_key.batch.measure', 'library.mood.batch.measure')
          AND track.outcome IS NOT NULL
          AND track.outcome NOT IN (
              'source_changed', 'read_failed', 'decode_failed', 'unavailable', 'cancelled'
          )
          AND track.size_bytes >= 0
          AND length(track.outcome) BETWEEN 1 AND 32
          AND track.outcome NOT GLOB '*[^a-z_]*'
          AND length(track.run_id) = 32 AND track.run_id NOT GLOB '*[^0-9a-f]*'
    )
    WHERE latest = 1
"""


def upgrade() -> None:
    kinds = ",".join(f"'{kind}'" for kind in KINDS)
    op.create_table(
        TABLE,
        sa.Column(
            "track_id",
            sa.Integer(),
            sa.ForeignKey("inventory_records.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("kind", sa.String(16), primary_key=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("bpm", sa.Float()),
        sa.Column("initial_key", sa.Text()),
        sa.Column(
            "has_suggestion",
            sa.Boolean(create_constraint=True, name="ck_track_measurement_suggestion_flag"),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("run_id", sa.String(32)),
        sa.Column("measured_at", sa.Text(), nullable=False),
        sa.CheckConstraint(f"kind IN ({kinds})", name="ck_track_measurement_kind"),
        sa.CheckConstraint(
            "size_bytes >= 0 "
            "AND length(outcome) BETWEEN 1 AND 32 AND outcome NOT GLOB '*[^a-z_]*' "
            "AND length(measured_at) BETWEEN 1 AND 64",
            name="ck_track_measurement_source",
        ),
        sa.CheckConstraint(
            "(bpm IS NULL OR (kind = 'tempo_key' AND outcome = 'measured' "
            "AND bpm > 0 AND bpm <= 999)) "
            "AND (initial_key IS NULL OR (kind = 'tempo_key' AND outcome = 'measured' "
            "AND length(initial_key) BETWEEN 1 AND 16)) "
            "AND (has_suggestion = 0 OR outcome = 'measured')",
            name="ck_track_measurement_values",
        ),
        sa.CheckConstraint(
            "run_id IS NULL OR (length(run_id) = 32 AND run_id NOT GLOB '*[^0-9a-f]*')",
            name="ck_track_measurement_run",
        ),
    )
    for statement in (_INVALIDATE_SQL, _SOURCE_INSERT_SQL, _SOURCE_UPDATE_SQL):
        op.execute(statement)
    op.execute(_BACKFILL_SQL)
    for statement in _GENERATION_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in _GENERATION_DROP_SQL:
        op.execute(statement)
    op.execute("DROP TRIGGER IF EXISTS trg_inventory_measurement_invalidate")
    op.drop_table(TABLE)
