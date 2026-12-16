"""Keep the decoder evidence for the current inventory revision, separately from votes.

Revision ID: 0183_measurement_decoder_evidence
Revises: 0182_ai_app_access

Start empty. Older failures did not record enough to tell interruption from rejection.
Only this evidence can postpone unattended work. It cannot authorize a tag change.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from mp3_cleaner.db.migrations.atomic import atomic_step

revision = "0183_measurement_decoder_evidence"
down_revision = "0182_ai_app_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False
TABLE = "measurement_decoder_evidence"

_SOURCE_GUARD = """
    FOR EACH ROW BEGIN
        SELECT RAISE(ABORT, 'the inventory source snapshot changed') WHERE NOT EXISTS (
            SELECT 1 FROM inventory_records WHERE id = NEW.track_id
                AND size_bytes = NEW.size_bytes AND modified_time_ns = NEW.modified_time_ns
        );
        SELECT RAISE(ABORT, 'invalid measurement decoder evidence')
        WHERE CASE
            WHEN NOT json_valid(NEW.windows_json) THEN 1
            WHEN json_type(NEW.windows_json) <> 'array' THEN 1
            WHEN NEW.failure_kind = 'interrupted' AND NEW.windows_json = '[]' THEN 0
            WHEN json_array_length(NEW.windows_json) NOT BETWEEN 1
                AND CASE WHEN NEW.kind = 'mood' THEN 1 ELSE 3 END THEN 1
            ELSE EXISTS (
                SELECT 1 FROM json_each(NEW.windows_json) AS w
                WHERE CASE WHEN w.type <> 'object' THEN 1 ELSE
                    json_type(w.value, '$.error_lines') IS NOT 'integer'
                    OR json_extract(w.value, '$.error_lines') < 0
                    OR json_type(w.value, '$.requested_samples') IS NOT 'integer'
                    OR json_extract(w.value, '$.requested_samples') <= 0
                    OR json_type(w.value, '$.received_samples') IS NOT 'integer'
                    OR json_extract(w.value, '$.received_samples') < 0
                    OR coalesce(json_type(w.value, '$.sample_share'), '') NOT IN ('real','integer')
                    OR json_extract(w.value, '$.sample_share') NOT BETWEEN 0 AND 1
                    OR (NEW.stable_failure AND (
                        json_type(w.value, '$.interrupted') IS NOT 'false'
                        OR json_type(w.value, '$.timed_out') IS NOT 'false'
                    ))
                END
            )
        END;
    END
"""


@atomic_step
def upgrade() -> None:
    # A field from an earlier vote is useful for filtering, but it earned no agreement
    # in the new one. Keep it separate from 0177's strictly checked votes and counts.
    op.execute(
        "ALTER TABLE track_measurements ADD COLUMN retained_bpm REAL "
        "CHECK(retained_bpm IS NULL OR (kind = 'tempo_key' AND bpm IS NULL "
        "AND typeof(retained_bpm) = 'real' AND retained_bpm > 0 AND retained_bpm <= 999))"
    )
    op.execute(
        "ALTER TABLE track_measurements ADD COLUMN retained_initial_key TEXT "
        "CHECK(retained_initial_key IS NULL OR (kind = 'tempo_key' AND initial_key IS NULL "
        "AND typeof(retained_initial_key) = 'text' AND length(retained_initial_key) "
        "BETWEEN 1 AND 16))"
    )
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
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("windows_json", sa.Text(), nullable=False),
        sa.Column(
            "stable_failure",
            sa.Boolean(create_constraint=True, name="ck_decoder_stable"),
            nullable=False,
        ),
        sa.Column("failure_kind", sa.String(24)),
        sa.CheckConstraint(
            "kind IN ('tempo_key', 'mood') AND size_bytes >= 0 "
            "AND typeof(rule_version) = 'integer' AND rule_version > 0 "
            "AND typeof(windows_json) = 'text' AND length(windows_json) BETWEEN 2 AND 4096",
            name="ck_decoder_evidence",
        ),
        sa.CheckConstraint(
            "(stable_failure = 0 AND (failure_kind IS NULL OR failure_kind = 'interrupted')) OR "
            "(stable_failure = 1 AND failure_kind IS NOT NULL AND ("
            "failure_kind IN ('no_audio', 'decode_failed') OR "
            "(kind = 'tempo_key' AND failure_kind IN ('no_bpm', 'no_key', "
            "'insufficient_signal')) OR "
            "(kind = 'mood' AND failure_kind = 'abstained')))",
            name="ck_decoder_failure",
        ),
    )
    op.create_index(
        "ix_decoder_unresolved",
        TABLE,
        [
            "track_id",
            "kind",
            "size_bytes",
            "modified_time_ns",
            "rule_version",
            "stable_failure",
            "failure_kind",
        ],
        sqlite_where=sa.text("failure_kind IS NOT NULL"),
    )
    op.execute(
        "CREATE TRIGGER trg_decoder_source_insert BEFORE INSERT ON measurement_decoder_evidence "
        + _SOURCE_GUARD
    )
    op.execute(
        "CREATE TRIGGER trg_decoder_source_update BEFORE UPDATE ON measurement_decoder_evidence "
        + _SOURCE_GUARD
    )
    op.execute(
        """
        CREATE TRIGGER trg_inventory_decoder_invalidate
        AFTER UPDATE OF path, size_bytes, modified_time_ns ON inventory_records
        FOR EACH ROW WHEN NEW.path <> OLD.path OR NEW.size_bytes <> OLD.size_bytes
             OR NEW.modified_time_ns <> OLD.modified_time_ns
        BEGIN
            DELETE FROM measurement_decoder_evidence WHERE track_id = NEW.id;
        END
        """
    )


@atomic_step
def downgrade() -> None:
    op.execute("DROP TRIGGER trg_inventory_decoder_invalidate")
    op.drop_table(TABLE)
    op.execute("ALTER TABLE track_measurements DROP COLUMN retained_initial_key")
    op.execute("ALTER TABLE track_measurements DROP COLUMN retained_bpm")
