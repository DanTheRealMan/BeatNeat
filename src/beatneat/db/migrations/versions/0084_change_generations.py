"""Change generations, stale cover facts and remembered file checks (0.8.15).

Revision ID: 0084_change_generations
Revises: 0083_cover_facts

Three derived-data additions for speed and freshness; none holds authority a write or an Undo
relies on, and the downgrade removes them.

**A. ``data_generations``** keeps one counter per kind of change. Triggers on the tables the
Albums view and the Duplicates comparison read bump a counter in the writer's own transaction
(one single-row update by primary key per changed row), so a process can tell with one tiny read
whether anything it remembered may have changed, and read again only then:

* ``inventory``: ``inventory_records``, ``scan_roots``, ``inventory_path_history``;
* ``identification``: ``identification_candidates``, ``review_decisions``, ``provider_results``;
* ``cover_journal``: ``artwork_transaction_events``, ``reviewer_decisions``,
  ``reviewer_decision_events`` and the pending reviewed-cover retries (the ``app_settings`` row
  ``reviewed-cover-retries-v1``);
* ``cover_facts``: ``cover_facts``;
* ``audio_quality``: ``audio_quality_profiles``.

A cache reads the counters *before* its data, so a commit in between costs one extra read later
and never leaves a stale result. Every trigger is listed in ``db/required_triggers``.

**B. Stale cover facts.** 0083's ``trg_cover_facts_stale_identity`` deleted a facts row when its
record's size or modification time changed, so a changed track and a never-read track looked
the same. ``cover_facts.stale_at`` (NULL while current; the same fixed-width UTC format as
``read_at``) is set instead when the record's identity moves away from the identity the facts
were read from, and cleared when it moves back (an Undo restoring the file). The row is current
exactly while ``stale_at`` is NULL (what "the row exists" meant before), so every reader of
``cover_facts`` adds ``stale_at IS NULL``; the status counts the stale rows apart, and *Read
cover facts* selects them (its identity join no longer matches). A partial index finds the stale
rows. Rows are current when this migration runs (0083 deleted the others).

**C. ``file_check_memory``** remembers what the Duplicates comparison measured from a file: its
whole-file and audio-payload SHA-256 (``file_sha256``, ``audio_payload``), an ``fpcalc``
fingerprint (``fingerprint``) and the bounded structural integrity verdict (``integrity``), one
row per file and kind, with the file identity they were measured from (``normalized_path``,
``size_bytes``, ``modified_time_ns``) and the reader's ``check_version``. A later comparison
reuses a row only while the file and its inventory record still have that identity; a removal's
preview and execute never reuse one. No names beyond the path the inventory already stores.

The downgrade keeps 0083's invariant: stale facts rows are deleted before the column goes, and
the delete trigger comes back. Plain SQL only (SQLite 3.37.2, the portability floor).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision = "0084_change_generations"
down_revision = "0083_cover_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GENERATION_NAMES = ("inventory", "identification", "cover_journal", "cover_facts", "audio_quality")
# (table, generation, WHEN clause or "") bumped on insert, update and delete.
WATCHED_TABLES: tuple[tuple[str, str, str], ...] = (
    ("inventory_records", "inventory", ""),
    ("scan_roots", "inventory", ""),
    ("inventory_path_history", "inventory", ""),
    ("identification_candidates", "identification", ""),
    ("review_decisions", "identification", ""),
    ("provider_results", "identification", ""),
    ("artwork_transaction_events", "cover_journal", ""),
    ("reviewer_decisions", "cover_journal", ""),
    ("reviewer_decision_events", "cover_journal", ""),
    ("app_settings", "cover_journal", "key = 'reviewed-cover-retries-v1'"),
    ("cover_facts", "cover_facts", ""),
    ("audio_quality_profiles", "audio_quality", ""),
)
STALE_TRIGGER = "trg_cover_facts_stale_identity"
STALE_INDEX = "ix_cover_facts_stale"
CHECK_KINDS = ("file_sha256", "audio_payload", "fingerprint", "integrity")
# The UTC time SQLite writes, in read_at's fixed-width form (32 characters).
_NOW = "strftime('%Y-%m-%dT%H:%M:%f', 'now') || '000+00:00'"
_DIGITS_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"


def generation_trigger_names() -> dict[str, frozenset[str]]:
    """Every bump trigger by table (``db/required_triggers`` lists them)."""

    names: dict[str, set[str]] = {}
    for table, _generation, _when in WATCHED_TABLES:
        names.setdefault(table, set()).update(
            f"trg_generation_{table}_{event}" for event in ("insert", "update", "delete")
        )
    return {table: frozenset(found) for table, found in names.items()}


def _bump_triggers() -> list[str]:
    statements: list[str] = []
    for table, generation, when in WATCHED_TABLES:
        for event, row in (("insert", "NEW"), ("update", "NEW"), ("delete", "OLD")):
            condition = f" WHEN {row}.{when}" if when else ""
            statements.append(
                f"CREATE TRIGGER trg_generation_{table}_{event} "
                f"AFTER {event.upper()} ON {table}{condition} "  # nosec B608 # fixed literals
                "BEGIN UPDATE data_generations SET generation = generation + 1 "
                f"WHERE name = '{generation}'; END"
            )
    return statements


def upgrade() -> None:
    # A. The generations and their triggers.
    op.execute(
        """
        CREATE TABLE data_generations (
            name TEXT NOT NULL PRIMARY KEY,
            generation INTEGER NOT NULL DEFAULT 0,
            CONSTRAINT ck_data_generations_shape CHECK (
                length(name) BETWEEN 1 AND 64 AND generation >= 0
            )
        ) WITHOUT ROWID
        """
    )
    for name in GENERATION_NAMES:
        op.execute(f"INSERT INTO data_generations (name, generation) VALUES ('{name}', 0)")  # nosec B608
    for statement in _bump_triggers():
        op.execute(statement)  # nosec B608 # only fixed module literals are interpolated

    # B. Stale cover facts: kept and marked, not deleted.
    op.execute("ALTER TABLE cover_facts ADD COLUMN stale_at TEXT")
    op.execute(f"CREATE INDEX {STALE_INDEX} ON cover_facts (stale_at) WHERE stale_at IS NOT NULL")
    op.execute(f"DROP TRIGGER IF EXISTS {STALE_TRIGGER}")
    op.execute(
        f"""
        CREATE TRIGGER {STALE_TRIGGER}
        AFTER UPDATE OF size_bytes, modified_time_ns ON inventory_records
        WHEN OLD.size_bytes IS NOT NEW.size_bytes
            OR OLD.modified_time_ns IS NOT NEW.modified_time_ns
        BEGIN
            UPDATE cover_facts SET stale_at = CASE
                WHEN size_bytes = NEW.size_bytes AND modified_time_ns = NEW.modified_time_ns
                    THEN NULL
                ELSE coalesce(stale_at, {_NOW})
            END
            WHERE inventory_record_id = NEW.id;
        END
        """  # nosec B608 # only fixed module literals are interpolated
    )

    # C. Remembered file checks.
    kinds = ", ".join(f"'{kind}'" for kind in CHECK_KINDS)
    op.execute(
        f"""
        CREATE TABLE file_check_memory (
            normalized_path TEXT NOT NULL,
            check_kind TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            modified_time_ns INTEGER NOT NULL,
            check_version INTEGER NOT NULL,
            result TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            PRIMARY KEY (normalized_path, check_kind),
            CONSTRAINT ck_file_check_memory_shape CHECK (
                length(normalized_path) BETWEEN 1 AND 4096
                AND check_kind IN ({kinds})
                AND size_bytes >= 0
                AND check_version BETWEEN 1 AND 1000
                AND length(result) BETWEEN 1 AND 262144
                AND json_valid(result)
                AND length(checked_at) = 32
                AND checked_at GLOB '{_DIGITS_DATE}T[0-9][0-9]:[0-9][0-9]:[0-9][0-9].*'
                AND substr(checked_at, 27) = '+00:00'
            )
        ) WITHOUT ROWID
        """  # nosec B608 # only fixed module literals are interpolated
    )


def downgrade() -> None:
    """Derived data: the remembered checks and the generations go; stale facts rows are deleted
    (0083 kept only current rows) before the column goes, and 0083's delete trigger returns."""

    op.execute("DROP TABLE IF EXISTS file_check_memory")
    op.execute(f"DROP TRIGGER IF EXISTS {STALE_TRIGGER}")
    op.execute(f"DROP INDEX IF EXISTS {STALE_INDEX}")
    op.execute("DELETE FROM cover_facts WHERE stale_at IS NOT NULL")
    op.execute("ALTER TABLE cover_facts DROP COLUMN stale_at")
    op.execute(
        f"""
        CREATE TRIGGER {STALE_TRIGGER}
        AFTER UPDATE OF size_bytes, modified_time_ns ON inventory_records
        WHEN OLD.size_bytes IS NOT NEW.size_bytes
            OR OLD.modified_time_ns IS NOT NEW.modified_time_ns
        BEGIN
            DELETE FROM cover_facts WHERE inventory_record_id = NEW.id;
        END
        """  # nosec B608 # only the fixed trigger name is interpolated
    )
    for table, _generation, _when in WATCHED_TABLES:
        for event in ("insert", "update", "delete"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_generation_{table}_{event}")
    op.execute("DROP TABLE IF EXISTS data_generations")
