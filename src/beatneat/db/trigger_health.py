"""Check the packaged trigger contract and safely discard untrusted Review projections."""

from __future__ import annotations

from collections.abc import Iterable
from importlib import import_module
from sqlite3 import SQLITE_BUSY, SQLITE_LOCKED
from weakref import WeakKeyDictionary, WeakSet

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from beatneat.db.required_triggers import REQUIRED_TRIGGERS
from beatneat.db.writer_lease import started_lease, writing_has_ended
from beatneat.logging import diagnostic_event

TRIGGER_QUERY = "SELECT tbl_name, name FROM sqlite_schema WHERE type = 'trigger'"
_RELEASE_TRIGGERS = frozenset(
    name
    for names in REQUIRED_TRIGGERS.values()
    for name in names
    if name.startswith("trg_review_release_projection_")
)
_MISSING: WeakKeyDictionary[Engine, frozenset[str]] = WeakKeyDictionary()
_REPAIR_FAILED: WeakSet[Engine] = WeakSet()


def missing_triggers(rows: Iterable[tuple[str, str]]) -> frozenset[str]:
    present = {(table, name) for table, name in rows}
    return frozenset(
        name
        for table, names in REQUIRED_TRIGGERS.items()
        for name in names
        if (table, name) not in present
    )


def startup_missing_triggers(engine: Engine) -> tuple[str, ...]:
    return tuple(sorted(_MISSING.get(engine, frozenset())))


def release_projections_trusted(engine: Engine) -> bool:
    return not _RELEASE_TRIGGERS.intersection(_MISSING.get(engine, frozenset()))


def inspect_startup_triggers(engine: Engine) -> None:
    with engine.connect() as connection:
        missing = missing_triggers(connection.exec_driver_sql(TRIGGER_QUERY))
    if missing:
        _MISSING[engine] = missing
        repair_release_triggers(engine)
        for name in startup_missing_triggers(engine):
            diagnostic_event("database_trigger_missing", trigger=name)


def _projection_trigger_sql() -> dict[str, str]:
    # The shared trigger bodies are the exact helpers used by the shipped migration.
    # Keep the statements in its dependency order without replaying its tables or backfill.
    original = import_module("beatneat.db.migrations.versions.0176_review_release_projection")
    return {
        "trg_review_release_projection_update": """
        CREATE TRIGGER trg_review_release_projection_update
        AFTER UPDATE OF id, payload, identification_run_id, provider, result_kind, external_id
        ON provider_results BEGIN
            DELETE FROM review_release_projections WHERE provider_result_id = OLD.id;
        END
        """,
        "trg_review_release_projection_candidate_insert": (
            "CREATE TRIGGER trg_review_release_projection_candidate_insert "
            "AFTER INSERT ON identification_candidates BEGIN "
            + original._store_active(original._CHANGED_CANDIDATE_KEYS)
            + "; END"
        ),
        "trg_review_release_projection_candidate_update": (
            "CREATE TRIGGER trg_review_release_projection_candidate_update "
            "AFTER UPDATE OF identification_run_id, provider_recording_id, provider_release_id "
            "ON identification_candidates BEGIN "
            + original._PRUNE_CANDIDATE
            + "; "
            + original._store_active(original._CHANGED_CANDIDATE_KEYS)
            + "; END"
        ),
        "trg_review_release_projection_candidate_delete": (
            "CREATE TRIGGER trg_review_release_projection_candidate_delete "
            "AFTER DELETE ON identification_candidates BEGIN " + original._PRUNE_CANDIDATE + "; END"
        ),
        "trg_review_release_projection_current_run": (
            "CREATE TRIGGER trg_review_release_projection_current_run "  # nosec B608
            "AFTER UPDATE OF current_identification_run_id ON inventory_records "
            "WHEN NEW.current_identification_run_id IS NOT OLD.current_identification_run_id BEGIN "
            "DELETE FROM review_release_projections WHERE provider_result_id IN "
            "(SELECT id FROM provider_results INDEXED BY ix_provider_results_run_provider "
            "WHERE identification_run_id = OLD.current_identification_run_id); "
            + original._store_active(original._CANDIDATE_KEYS)
            + "; END"
        ),
    }


def held_elsewhere(error: Exception) -> bool:
    """Whether SQLite refused only because another connection holds the database."""
    code = getattr(getattr(error, "orig", None), "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF in (SQLITE_BUSY, SQLITE_LOCKED)


def repair_release_triggers(engine: Engine, *, retry_busy: bool = False) -> tuple[str, ...]:
    """Restore the derived triggers and invalidate their cache under one SQLite write lock.

    A read-only opener uses the source documents until a writer repairs the triggers.
    If restoring the schema fails, discard only the derived rows and keep using source documents.
    Background maintenance asks to retry a busy connection on its short timer.
    """
    missing = _MISSING.get(engine, frozenset())
    derived = _RELEASE_TRIGGERS.intersection(missing)
    if not derived or engine in _REPAIR_FAILED or writing_has_ended(engine):
        return ()
    lease = started_lease(engine)
    own_holder = lease.holder if lease is not None and lease.held else None
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            holder = connection.exec_driver_sql(
                "SELECT holder FROM writer_leases WHERE id = 1"
            ).scalar()
            if holder != own_holder:
                return ()
            repaired: tuple[str, ...]
            try:
                with connection.begin_nested():
                    for name, definition in _projection_trigger_sql().items():
                        if name in derived:
                            connection.exec_driver_sql(definition)
            except SQLAlchemyError as error:
                if held_elsewhere(error):
                    # Let the outer transaction roll back. A transient lock does
                    # not justify marking this engine's repair permanently failed.
                    raise
                # The savepoint restored the original schema. A different writer may have
                # repaired it since our inspection, before this process got its lease.
                remaining = derived.intersection(
                    missing_triggers(connection.exec_driver_sql(TRIGGER_QUERY))
                )
                repaired = tuple(sorted(derived.difference(remaining)))
                if remaining:
                    diagnostic_event(
                        "review_release_trigger_repair_failed", error=type(error).__name__
                    )
            else:
                repaired = tuple(sorted(derived))
            connection.exec_driver_sql("DELETE FROM review_release_projections")
    except SQLAlchemyError as error:
        if retry_busy and held_elsewhere(error):
            raise
        diagnostic_event("review_release_trigger_invalidation_failed", error=type(error).__name__)
        return ()
    _MISSING[engine] = missing.difference(repaired)
    if len(repaired) != len(derived):
        _REPAIR_FAILED.add(engine)
    for name in repaired:
        diagnostic_event("review_release_trigger_repaired", trigger=name)
    return repaired
