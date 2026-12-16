"""Persist display-only release evidence and record the Review spelling rules version.

Revision ID: 0176_review_release_projection
Revises: 0175_unreadable_outcome_index
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence

from alembic import op
from sqlalchemy.engine import Connection

from mp3_cleaner.db.review_spelling_index import SPELLING_RULES_STAMP

revision = "0176_review_release_projection"
down_revision = "0175_unreadable_outcome_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
FOREIGN_KEY_CHECK_AFTER = False

_BATCH_SIZE = 64
_TRIGGERS = (
    "trg_review_release_projection_update",
    "trg_review_release_projection_candidate_insert",
    "trg_review_release_projection_candidate_update",
    "trg_review_release_projection_candidate_delete",
    "trg_review_release_projection_current_run",
)


_CANDIDATE_KEYS = """
    SELECT DISTINCT p.id AS provider_result_id, lower(trim(c.provider_release_id)) AS release_id
    FROM identification_candidates AS c INDEXED BY ix_identification_candidates_run_rank
    CROSS JOIN provider_results AS p INDEXED BY ix_provider_results_run_provider
      ON p.identification_run_id = c.identification_run_id
      AND p.external_id = lower(trim(c.provider_recording_id))
      AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
    WHERE c.identification_run_id = NEW.current_identification_run_id
      AND c.inventory_record_id = NEW.id AND length(trim(c.provider_release_id)) = 36
"""

_CHANGED_CANDIDATE_KEYS = """
    SELECT p.id AS provider_result_id, lower(trim(NEW.provider_release_id)) AS release_id
    FROM inventory_records AS i
    CROSS JOIN provider_results AS p INDEXED BY ix_provider_results_run_provider
      ON p.identification_run_id = NEW.identification_run_id
      AND p.external_id = lower(trim(NEW.provider_recording_id))
      AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
    WHERE i.id = NEW.inventory_record_id
      AND i.current_identification_run_id = NEW.identification_run_id
      AND length(trim(NEW.provider_release_id)) = 36
"""


def _store_active(keys: str) -> str:
    # Each fixed key query starts at its changed row. Keep the payload read inside that scope.
    # Migration 0007 creates sqlite_autoindex_provider_results_1 for the TEXT primary key.
    return f"""
        INSERT OR REPLACE INTO review_release_projections
            (provider_result_id, release_id, rules_version, payload_digest, document)
        SELECT p.id, active.release_id, mp3_cleaner_review_projection_rules(),
               mp3_cleaner_review_payload_digest(p.payload),
               mp3_cleaner_review_release_projection(p.payload, active.release_id)
        FROM ({keys}) AS active
        CROSS JOIN provider_results AS p INDEXED BY sqlite_autoindex_provider_results_1
          ON p.id = active.provider_result_id
    """  # nosec B608 - each key query is fixed SQL defined in this migration


_PRUNE_CANDIDATE = """
    DELETE FROM review_release_projections
    WHERE provider_result_id IN (
        SELECT id FROM provider_results INDEXED BY ix_provider_results_run_provider
        WHERE identification_run_id = OLD.identification_run_id
          AND provider = 'musicbrainz' AND result_kind = 'recording'
          AND external_id = lower(trim(OLD.provider_recording_id))
    )
    AND release_id = lower(trim(OLD.provider_release_id))
    AND NOT EXISTS (
        SELECT 1 FROM review_current_release_evidence AS active
        WHERE active.provider_result_id = review_release_projections.provider_result_id
          AND active.release_id = review_release_projections.release_id
    )
"""


def _backfill(connection: Connection) -> None:
    config = op.get_context().config
    notify = None if config is None else config.attributes.get("startup_migration_detail")
    driver = connection.connection.driver_connection
    last_report = time.monotonic()

    def describe_discovery() -> int:
        nonlocal last_report
        now = time.monotonic()
        if callable(notify) and now - last_report >= 2:
            notify("Finding current Review evidence.")
            last_report = now
        return 0

    # The full run/provider/kind/external identity index contains every column used for
    # discovery, including the rowid. Read payload pages later in physical row order.
    if callable(notify) and driver is not None:
        driver.set_progress_handler(describe_discovery, 10_000)
    try:
        keys = (
            connection.exec_driver_sql("""
            SELECT DISTINCT p.rowid, lower(trim(c.provider_release_id)) AS release_id
            FROM inventory_records AS i INDEXED BY ix_inventory_records_current_run
            CROSS JOIN identification_candidates AS c
              INDEXED BY ix_identification_candidates_run_rank
              ON c.identification_run_id = i.current_identification_run_id
              AND c.inventory_record_id = i.id
            CROSS JOIN provider_results AS p INDEXED BY sqlite_autoindex_provider_results_2
              ON p.identification_run_id = c.identification_run_id
              AND p.external_id = lower(trim(c.provider_recording_id))
              AND p.provider = 'musicbrainz' AND p.result_kind = 'recording'
            WHERE i.current_identification_run_id IS NOT NULL
              AND length(trim(c.provider_release_id)) = 36
            ORDER BY p.rowid, release_id
            """)
            .tuples()
            .all()
        )
    finally:
        if callable(notify) and driver is not None:
            driver.set_progress_handler(None, 0)
    total = len(keys)
    if total and callable(notify):
        notify(f"Preparing Review: 0 of {total:,}")
    last_report = time.monotonic()
    for start in range(0, total, _BATCH_SIZE):
        batch = keys[start : start + _BATCH_SIZE]
        connection.exec_driver_sql(
            """
            INSERT INTO review_release_projections
                (provider_result_id, release_id, rules_version, payload_digest, document)
            SELECT p.id, json_extract(wanted.value, '$[1]'), mp3_cleaner_review_projection_rules(),
                   mp3_cleaner_review_payload_digest(p.payload),
                   mp3_cleaner_review_release_projection(
                       p.payload, json_extract(wanted.value, '$[1]')
                   )
            FROM json_each(?) AS wanted
            CROSS JOIN provider_results AS p NOT INDEXED
              ON p.rowid = json_extract(wanted.value, '$[0]')
            """,
            (json.dumps([tuple(key) for key in batch]),),
        )
        done = start + len(batch)
        now = time.monotonic()
        if callable(notify) and (done == total or now - last_report >= 2):
            notify(f"Preparing Review: {done:,} of {total:,}")
            last_report = now


def upgrade() -> None:
    connection = op.get_bind()
    with connection.begin_nested():
        _create_projection(connection)


def _create_projection(connection: Connection) -> None:
    op.execute(
        "CREATE TABLE review_spelling_rules ("
        "id INTEGER PRIMARY KEY CHECK (id = 1), rules_stamp TEXT NOT NULL)"
    )
    connection.exec_driver_sql(
        "INSERT INTO review_spelling_rules (id, rules_stamp) VALUES (1, ?)",
        (SPELLING_RULES_STAMP,),
    )
    op.execute(
        "CREATE TABLE review_release_projections ("
        "provider_result_id VARCHAR(36) NOT NULL "
        "REFERENCES provider_results(id) ON DELETE CASCADE, "
        "release_id VARCHAR(36) NOT NULL, "
        "rules_version INTEGER NOT NULL CHECK (rules_version >= 1), "
        "payload_digest BLOB NOT NULL CHECK (length(payload_digest) = 32), "
        "document TEXT CHECK (document IS NULL OR json_valid(document)), "
        "PRIMARY KEY (provider_result_id, release_id)) WITHOUT ROWID"
    )
    # Both the run-specific and latest recording lookups can find the projection key
    # from this index without opening the table pages that hold the recording payloads.
    op.execute("""
        CREATE INDEX ix_review_recording_evidence
        ON provider_results (external_id, identification_run_id, id, retrieved_at)
        WHERE provider = 'musicbrainz' AND result_kind = 'recording'
    """)
    # Callers probe this view by provider_result_id. Backfill and candidate- or run-led writes
    # have different starting keys, so their lookups do not use this view.
    op.execute("""
        CREATE VIEW review_current_release_evidence AS
        SELECT p.id AS provider_result_id, lower(trim(c.provider_release_id)) AS release_id,
               c.id AS candidate_id, i.id AS inventory_id
        FROM provider_results AS p INDEXED BY sqlite_autoindex_provider_results_1
        CROSS JOIN identification_candidates AS c INDEXED BY ix_identification_candidates_run_rank
          ON c.identification_run_id = p.identification_run_id
          AND lower(trim(c.provider_recording_id)) = p.external_id
        CROSS JOIN inventory_records AS i
          ON i.id = c.inventory_record_id
          AND i.current_identification_run_id = p.identification_run_id
        WHERE p.provider = 'musicbrainz' AND p.result_kind = 'recording'
          AND length(trim(c.provider_release_id)) = 36
    """)
    _backfill(connection)
    # ON DELETE CASCADE also discards projections for INSERT OR REPLACE, even when
    # SQLite's recursive triggers are off. Fresh inserts have no projections to clear.
    op.execute("""
        CREATE TRIGGER trg_review_release_projection_update
        AFTER UPDATE OF id, payload, identification_run_id, provider, result_kind, external_id
        ON provider_results BEGIN
            DELETE FROM review_release_projections WHERE provider_result_id = OLD.id;
        END
    """)
    op.execute(
        "CREATE TRIGGER trg_review_release_projection_candidate_insert "
        "AFTER INSERT ON identification_candidates BEGIN "
        + _store_active(_CHANGED_CANDIDATE_KEYS)
        + "; END"
    )
    op.execute(
        "CREATE TRIGGER trg_review_release_projection_candidate_update "
        "AFTER UPDATE OF identification_run_id, provider_recording_id, provider_release_id "
        "ON identification_candidates BEGIN "
        + _PRUNE_CANDIDATE
        + "; "
        + _store_active(_CHANGED_CANDIDATE_KEYS)
        + "; END"
    )
    op.execute(
        "CREATE TRIGGER trg_review_release_projection_candidate_delete "
        "AFTER DELETE ON identification_candidates BEGIN " + _PRUNE_CANDIDATE + "; END"
    )
    op.execute(
        "CREATE TRIGGER trg_review_release_projection_current_run "  # nosec B608
        "AFTER UPDATE OF current_identification_run_id ON inventory_records "
        "WHEN NEW.current_identification_run_id IS NOT OLD.current_identification_run_id BEGIN "
        "DELETE FROM review_release_projections WHERE provider_result_id IN "
        "(SELECT id FROM provider_results INDEXED BY ix_provider_results_run_provider "
        "WHERE identification_run_id = OLD.current_identification_run_id); "
        + _store_active(_CANDIDATE_KEYS)
        + "; END"
    )


def downgrade() -> None:
    for trigger in reversed(_TRIGGERS):
        op.execute(f"DROP TRIGGER {trigger}")
    op.drop_index("ix_review_recording_evidence", table_name="provider_results")
    op.execute("DROP VIEW review_current_release_evidence")
    op.drop_table("review_release_projections")
    op.drop_table("review_spelling_rules")
