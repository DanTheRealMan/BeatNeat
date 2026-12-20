"""Create Phase 1 foundation tables.

Revision ID: 0001_phase_1_foundation
Revises:
Create Date: 2026-07-25
"""

from __future__ import annotations

from alembic import op
from sqlalchemy.engine import Connection

revision = "0001_phase_1_foundation"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None

CREATE_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS scan_roots (
        id INTEGER NOT NULL,
        path TEXT NOT NULL,
        normalized_path TEXT NOT NULL,
        recursive BOOLEAN NOT NULL,
        available BOOLEAN NOT NULL,
        last_scan_started_at DATETIME,
        last_scan_finished_at DATETIME,
        last_error TEXT,
        PRIMARY KEY (id),
        CONSTRAINT uq_scan_roots_normalized_path UNIQUE (normalized_path)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inventory_records (
        id INTEGER NOT NULL,
        path TEXT NOT NULL,
        normalized_path TEXT NOT NULL,
        filename TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        modified_time_ns INTEGER NOT NULL,
        status VARCHAR(32) NOT NULL,
        error_message TEXT,
        discovered_at DATETIME NOT NULL,
        inspected_at DATETIME,
        title TEXT,
        artist TEXT,
        album_artist TEXT,
        album TEXT,
        track_number INTEGER,
        track_total INTEGER,
        disc_number INTEGER,
        disc_total INTEGER,
        year INTEGER,
        date VARCHAR(32),
        genre TEXT,
        artwork_count INTEGER NOT NULL,
        duration_seconds FLOAT,
        bitrate INTEGER,
        sample_rate INTEGER,
        channels INTEGER,
        PRIMARY KEY (id),
        CONSTRAINT uq_inventory_records_normalized_path UNIQUE (normalized_path)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS scan_jobs (
        id VARCHAR(36) NOT NULL,
        scope_snapshot TEXT NOT NULL,
        status VARCHAR(32) NOT NULL,
        files_seen INTEGER NOT NULL,
        files_completed INTEGER NOT NULL,
        error_count INTEGER NOT NULL,
        created_at DATETIME NOT NULL,
        updated_at DATETIME NOT NULL,
        started_at DATETIME,
        finished_at DATETIME,
        last_error TEXT,
        PRIMARY KEY (id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS provider_cache_entries (
        id INTEGER NOT NULL,
        provider VARCHAR(64) NOT NULL,
        cache_key VARCHAR(512) NOT NULL,
        payload TEXT NOT NULL,
        retrieved_at DATETIME NOT NULL,
        expires_at DATETIME,
        PRIMARY KEY (id),
        CONSTRAINT uq_provider_cache_provider_key UNIQUE (provider, cache_key)
    )
    """,
)

CREATE_INDEXES: tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_scan_roots_normalized_path "
    "ON scan_roots (normalized_path)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_inventory_records_normalized_path "
    "ON inventory_records (normalized_path)",
    "CREATE INDEX IF NOT EXISTS ix_inventory_records_filename ON inventory_records (filename)",
    "CREATE INDEX IF NOT EXISTS ix_inventory_records_status ON inventory_records (status)",
    "CREATE INDEX IF NOT EXISTS ix_scan_jobs_status ON scan_jobs (status)",
    "CREATE INDEX IF NOT EXISTS ix_scan_jobs_updated_at ON scan_jobs (updated_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_provider_cache_provider_key "
    "ON provider_cache_entries (provider, cache_key)",
    "CREATE INDEX IF NOT EXISTS ix_provider_cache_entries_expires_at "
    "ON provider_cache_entries (expires_at)",
)

DROP_INDEXES: tuple[str, ...] = (
    "DROP INDEX IF EXISTS ix_provider_cache_entries_expires_at",
    "DROP INDEX IF EXISTS uq_provider_cache_provider_key",
    "DROP INDEX IF EXISTS ix_scan_jobs_updated_at",
    "DROP INDEX IF EXISTS ix_scan_jobs_status",
    "DROP INDEX IF EXISTS ix_inventory_records_status",
    "DROP INDEX IF EXISTS ix_inventory_records_filename",
    "DROP INDEX IF EXISTS uq_inventory_records_normalized_path",
    "DROP INDEX IF EXISTS uq_scan_roots_normalized_path",
)

DROP_TABLES: tuple[str, ...] = (
    "DROP TABLE IF EXISTS provider_cache_entries",
    "DROP TABLE IF EXISTS scan_jobs",
    "DROP TABLE IF EXISTS inventory_records",
    "DROP TABLE IF EXISTS scan_roots",
)


def upgrade() -> None:
    """Create missing tables and indexes without replacing existing development data."""
    bind = _connection()
    for statement in (*CREATE_TABLES, *CREATE_INDEXES):
        bind.exec_driver_sql(statement)


def downgrade() -> None:
    """Drop only the Phase 1 tables and indexes owned by this revision."""
    bind = _connection()
    for statement in (*DROP_INDEXES, *DROP_TABLES):
        bind.exec_driver_sql(statement)


def _connection() -> Connection:
    return op.get_bind()
