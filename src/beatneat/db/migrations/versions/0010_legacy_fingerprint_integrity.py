"""Normalize legacy fingerprints and enforce current projection references.

Revision ID: 0010_legacy_fingerprint_integrity
Revises: 0009_history_delete_guards
Create Date: 2026-07-25
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from alembic import op

revision: str = "0010_legacy_fingerprint_integrity"
down_revision: str | None = "0009_history_delete_guards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Normalize trustworthy legacy fingerprints and reject dangling current links."""
    bind = op.get_bind()
    dbapi_connection = bind.connection.driver_connection
    if dbapi_connection is None:
        raise RuntimeError("SQLite migration requires an active DBAPI connection.")
    dbapi_connection.create_function(
        "mp3_cleaner_sha256",
        1,
        lambda value: hashlib.sha256(str(value).encode("utf-8")).hexdigest(),
        deterministic=True,
    )

    op.execute(
        """
        insert or ignore into fingerprints (
            algorithm, algorithm_version, duration_ms, fingerprint_payload,
            fingerprint_digest, generated_at
        )
        select
            'chromaprint',
            '1',
            cast(round(fingerprint_duration_seconds * 1000.0) as integer),
            trim(fingerprint),
            mp3_cleaner_sha256(trim(fingerprint)),
            fingerprinted_at
        from inventory_records
        where fingerprint_state = 'ready'
          and fingerprint is not null
          and trim(fingerprint) <> ''
          and fingerprint_duration_seconds is not null
          and fingerprint_duration_seconds >= 0.001
          and fingerprint_duration_seconds <= 86400.0
          and fingerprinted_at is not null
        """
    )
    op.execute(
        """
        update inventory_records
        set fingerprint = trim(fingerprint),
            fingerprint_duration_seconds =
                cast(round(fingerprint_duration_seconds * 1000.0) as integer) / 1000.0,
            current_fingerprint_id = (
                select id from fingerprints
                where algorithm = 'chromaprint'
                  and algorithm_version = '1'
                  and duration_ms = cast(
                      round(inventory_records.fingerprint_duration_seconds * 1000.0) as integer
                  )
                  and fingerprint_digest = mp3_cleaner_sha256(trim(inventory_records.fingerprint))
            ),
            provider_lookup_state = 'not_started',
            current_identification_run_id = null,
            identification_state = 'not_started',
            confidence_score = null,
            recording_confidence_band = 'unmatched',
            release_confidence_score = null,
            release_confidence_band = 'unmatched',
            review_state = 'not_ready',
            unresolved_reason = null,
            candidate_count = 0,
            identified_at = null,
            pipeline_updated_at = fingerprinted_at
        where fingerprint_state = 'ready'
          and fingerprint is not null
          and trim(fingerprint) <> ''
          and fingerprint_duration_seconds is not null
          and fingerprint_duration_seconds >= 0.001
          and fingerprint_duration_seconds <= 86400.0
          and fingerprinted_at is not null
        """
    )
    op.execute(
        """
        update inventory_records
        set fingerprint_state = 'not_started',
            fingerprint = null,
            fingerprint_duration_seconds = null,
            fingerprinted_at = null,
            current_fingerprint_id = null,
            provider_lookup_state = 'not_started',
            current_identification_run_id = null,
            identification_state = 'not_started',
            confidence_score = null,
            recording_confidence_band = 'unmatched',
            release_confidence_score = null,
            release_confidence_band = 'unmatched',
            review_state = 'not_ready',
            unresolved_reason = null,
            candidate_count = 0,
            identified_at = null,
            pipeline_updated_at = null
        where fingerprint_state = 'ready'
          and not (
              fingerprint is not null
              and trim(fingerprint) <> ''
              and fingerprint_duration_seconds is not null
              and fingerprint_duration_seconds >= 0.001
              and fingerprint_duration_seconds <= 86400.0
              and fingerprinted_at is not null
          )
        """
    )

    op.execute(
        """
        update inventory_records
        set current_fingerprint_id = null
        where current_fingerprint_id is not null
          and not exists (
              select 1 from fingerprints where id = inventory_records.current_fingerprint_id
          )
        """
    )
    op.execute(
        """
        update inventory_records
        set current_identification_run_id = null
        where current_identification_run_id is not null
          and not exists (
              select 1 from identification_runs
              where id = inventory_records.current_identification_run_id
                and inventory_record_id = inventory_records.id
          )
        """
    )
    op.execute(
        """
        update identification_candidates
        set identification_run_id = null
        where identification_run_id is not null
          and not exists (
              select 1 from identification_runs
              where id = identification_candidates.identification_run_id
          )
        """
    )

    op.execute("drop trigger if exists protect_inventory_identification_history")
    with op.batch_alter_table("inventory_records") as batch:
        batch.create_foreign_key(
            "fk_inventory_current_fingerprint",
            "fingerprints",
            ["current_fingerprint_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_inventory_current_identification_run",
            "identification_runs",
            ["current_identification_run_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.execute("drop trigger if exists protect_identification_run_history")
    with op.batch_alter_table("identification_candidates") as batch:
        batch.create_foreign_key(
            "fk_identification_candidates_run",
            "identification_runs",
            ["identification_run_id"],
            ["id"],
            ondelete="RESTRICT",
        )
    _create_inventory_history_trigger()
    _create_identification_run_history_trigger()


def downgrade() -> None:
    """Remove reference constraints while retaining normalized fingerprint history."""
    op.execute("drop trigger if exists protect_inventory_identification_history")
    op.execute("drop trigger if exists protect_identification_run_history")
    with op.batch_alter_table("identification_candidates") as batch:
        batch.drop_constraint("fk_identification_candidates_run", type_="foreignkey")
    with op.batch_alter_table("inventory_records") as batch:
        batch.drop_constraint("fk_inventory_current_identification_run", type_="foreignkey")
        batch.drop_constraint("fk_inventory_current_fingerprint", type_="foreignkey")
    _create_inventory_history_trigger()
    _create_identification_run_history_trigger()


def _create_inventory_history_trigger() -> None:
    op.execute(
        """
        create trigger protect_inventory_identification_history
        before delete on inventory_records
        when exists (
            select 1 from identification_runs where inventory_record_id = old.id
        ) or exists (
            select 1 from identification_candidates where inventory_record_id = old.id
        )
        begin
            select raise(abort, 'normalized identification history prevents inventory deletion');
        end
        """
    )


def _create_identification_run_history_trigger() -> None:
    op.execute(
        """
        create trigger protect_identification_run_history
        before delete on identification_runs
        when exists (
            select 1 from provider_lookup_attempts where identification_run_id = old.id
        ) or exists (
            select 1 from provider_results where identification_run_id = old.id
        ) or exists (
            select 1 from identification_candidates where identification_run_id = old.id
        )
        begin
            select raise(abort, 'normalized provider history prevents run deletion');
        end
        """
    )
