"""Reserve one durable paid recognition attempt per inventory track and source digest."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0133_recognition_attempts"
down_revision = "0132_plex_playlist_repeats"
branch_labels = None
depends_on = None
FOREIGN_KEY_CHECK_AFTER = False

_TABLE = "track_recognition_attempts"
_RESULTS = "track_recognition_results"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("track_id", sa.Integer(), primary_key=True),
        sa.Column("track_discovered_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("source_size_bytes", sa.Integer(), nullable=False),
        sa.Column("source_modified_time_ns", sa.Integer(), nullable=False),
        sa.Column("source_sha256", sa.Text(), nullable=False),
        sa.Column("clip_sha256", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("cost_microunits", sa.Integer(), nullable=False),
        sa.Column("cost_cap_microunits", sa.Integer(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("terms_version", sa.Text(), nullable=False),
        sa.Column("quote_source", sa.Text(), nullable=False),
        sa.Column("quote_date", sa.Text()),
        sa.Column(
            "reserved_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.CheckConstraint(
            "track_id > 0 AND typeof(track_discovered_at) = 'text' "
            "AND typeof(source_path) = 'text' AND length(source_path) > 0 "
            "AND instr(source_path, char(0)) = 0 "
            "AND typeof(source_size_bytes) = 'integer' AND source_size_bytes > 0 "
            "AND typeof(source_modified_time_ns) = 'integer' AND source_modified_time_ns >= 0 "
            "AND typeof(source_sha256) = 'text' AND length(CAST(source_sha256 AS BLOB)) = 64 "
            "AND source_sha256 NOT GLOB '*[^0-9a-f]*' AND instr(source_sha256, char(0)) = 0",
            name="ck_recognition_attempt_source",
        ),
        sa.CheckConstraint(
            "typeof(clip_sha256) = 'text' AND length(CAST(clip_sha256 AS BLOB)) = 64 "
            "AND clip_sha256 NOT GLOB '*[^0-9a-f]*' AND instr(clip_sha256, char(0)) = 0",
            name="ck_recognition_attempt_clip",
        ),
        sa.CheckConstraint(
            "typeof(provider) = 'text' AND length(provider) BETWEEN 1 AND 64 "
            "AND provider NOT GLOB '*[^a-z0-9_.-]*' AND instr(provider, char(0)) = 0",
            name="ck_recognition_attempt_provider",
        ),
        sa.CheckConstraint(
            "typeof(cost_microunits) = 'integer' AND cost_microunits >= 0 "
            "AND typeof(cost_cap_microunits) = 'integer' "
            "AND cost_microunits <= cost_cap_microunits "
            "AND typeof(currency) = 'text' AND length(CAST(currency AS BLOB)) = 3 "
            "AND currency GLOB '[A-Z][A-Z][A-Z]' "
            "AND typeof(terms_version) = 'text' AND length(terms_version) BETWEEN 1 AND 64 "
            "AND typeof(quote_source) = 'text' AND length(quote_source) BETWEEN 1 AND 256 "
            "AND (quote_date IS NULL OR "
            "(typeof(quote_date) = 'text' AND quote_date GLOB "
            "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'))",
            name="ck_recognition_attempt_cost",
        ),
        sqlite_with_rowid=False,
    )
    op.create_index("ix_recognition_attempt_source_sha256", _TABLE, ["source_sha256"])
    # Pair the row ID with its discovery time to distinguish SQLite row ID reuse.
    # Keep the receipt independently of the inventory row so removal retains billing evidence.
    op.execute("""
        CREATE TRIGGER trg_recognition_attempt_reserve
        BEFORE INSERT ON track_recognition_attempts
        FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'a recognition attempt is already reserved for this track')
            WHERE EXISTS (
                SELECT 1 FROM track_recognition_attempts
                WHERE (track_id = NEW.track_id AND track_discovered_at = NEW.track_discovered_at)
                    OR source_sha256 = NEW.source_sha256
            );
            SELECT RAISE(ABORT, 'the inventory source snapshot changed')
            WHERE NOT EXISTS (
                SELECT 1 FROM inventory_records
                WHERE id = NEW.track_id AND discovered_at = NEW.track_discovered_at
                    AND path = NEW.source_path AND size_bytes = NEW.source_size_bytes
                    AND modified_time_ns = NEW.source_modified_time_ns
            );
            SELECT RAISE(ABORT, 'recognition spending limit reached')
            WHERE NEW.provider = 'audd_prepaid'
              AND (NEW.currency != 'USD' OR NEW.cost_microunits > NEW.cost_cap_microunits - (
                SELECT COALESCE(SUM(a.cost_microunits), 0)
                FROM track_recognition_attempts a
                LEFT JOIN track_recognition_results r USING (track_id, track_discovered_at)
                WHERE a.provider = 'audd_prepaid' AND a.currency = 'USD' AND r.charged IS NOT 0
              ));
        END
    """)
    op.create_table(
        _RESULTS,
        sa.Column("track_id", sa.Integer(), primary_key=True),
        sa.Column("track_discovered_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("charged", sa.Integer()),
        sa.Column("title", sa.Text()),
        sa.Column("artist", sa.Text()),
        sa.ForeignKeyConstraint(
            ["track_id", "track_discovered_at"],
            [
                "track_recognition_attempts.track_id",
                "track_recognition_attempts.track_discovered_at",
            ],
        ),
        sa.CheckConstraint(
            "(state = 'matched' AND charged IS 1 "
            "AND typeof(title) = 'text' AND length(title) BETWEEN 1 AND 512 "
            "AND instr(title, char(0)) = 0 "
            "AND typeof(artist) = 'text' AND length(artist) BETWEEN 1 AND 512 "
            "AND instr(artist, char(0)) = 0) "
            "OR (title IS NULL AND artist IS NULL AND ("
            "(state = 'no_match' AND charged IS 1) "
            "OR (state = 'insufficient_credit' AND charged IS 0) "
            "OR (state = 'unavailable' AND (charged IS NULL OR charged IS 0 OR charged IS 1))))",
            name="ck_recognition_result_shape",
        ),
        sqlite_with_rowid=False,
    )
    op.execute("""
        CREATE TRIGGER trg_recognition_result_record
        BEFORE INSERT ON track_recognition_results FOR EACH ROW
        BEGIN
            SELECT RAISE(ABORT, 'a recognition result is already recorded for this track')
            WHERE EXISTS (
                SELECT 1 FROM track_recognition_results
                WHERE track_id = NEW.track_id AND track_discovered_at = NEW.track_discovered_at
            );
            SELECT RAISE(ABORT, 'a recognition result requires a reserved attempt')
            WHERE NOT EXISTS (
                SELECT 1 FROM track_recognition_attempts
                WHERE track_id = NEW.track_id AND track_discovered_at = NEW.track_discovered_at
            );
        END
    """)
    for table, label in ((_TABLE, "attempt"), (_RESULTS, "result")):
        for event in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER trg_recognition_{label}_no_{event.lower()} "
                f"BEFORE {event} ON {table} "
                "FOR EACH ROW BEGIN SELECT RAISE(ABORT, 'recognition receipts are immutable'); END"
            )


def downgrade() -> None:
    receipt = sa.select(sa.literal(1)).select_from(sa.table(_TABLE))
    if op.get_bind().scalar(sa.select(receipt.exists())):
        raise RuntimeError("A downgrade would discard recognition attempt receipts.")
    op.drop_table(_RESULTS)
    op.drop_table(_TABLE)
