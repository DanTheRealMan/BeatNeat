"""The triggers a fully migrated database must have (``db/required_triggers.py``, part AF).

A migration that rebuilds a table drops its triggers silently; this fails when the packaged head
lacks a required trigger, has one the list does not name, or a trigger sits on another table than
the list says. In particular ``trg_cover_facts_stale_identity`` on ``inventory_records`` (migration
0083; 0084 marks the row stale instead of deleting it) keeps every cover facts row's
``stale_at`` true to its record: set when the record's size or modification time moves away from
the facts' identity, cleared when it comes back, and only then."""

from __future__ import annotations

from pathlib import Path

from beatneat.db.engine import create_database
from beatneat.db.required_triggers import REQUIRED_TRIGGERS, required_trigger_names


def _head_triggers(tmp_path: Path) -> dict[str, str]:
    engine = create_database(tmp_path / "head.sqlite3")
    try:
        with engine.connect() as connection:
            rows = connection.exec_driver_sql(
                "SELECT name, tbl_name FROM sqlite_master WHERE type = 'trigger'"
            ).all()
    finally:
        engine.dispose()
    return {str(name): str(table) for name, table in rows}


def test_the_head_has_exactly_the_required_triggers_on_their_tables(tmp_path: Path) -> None:
    found = _head_triggers(tmp_path)
    required = required_trigger_names()
    missing = sorted(required - set(found))
    assert missing == [], (
        f"The migrated head lacks required triggers {missing}: a migration that rebuilds a table "
        "must create its triggers again (db/required_triggers.py)."
    )
    unnamed = sorted(set(found) - required)
    assert unnamed == [], (
        f"New triggers {unnamed}: name them in db/required_triggers.REQUIRED_TRIGGERS with the "
        "table each one guards."
    )
    misplaced = {
        name: (table, found[name])
        for table, names in REQUIRED_TRIGGERS.items()
        for name in names
        if found[name] != table
    }
    assert misplaced == {}


def test_the_cover_facts_trigger_is_required_on_the_inventory() -> None:
    assert "trg_cover_facts_stale_identity" in REQUIRED_TRIGGERS["inventory_records"]
    assert sum(len(names) for names in REQUIRED_TRIGGERS.values()) == len(required_trigger_names())


def test_the_trigger_fires_on_a_size_or_time_change_only(tmp_path: Path) -> None:
    """On a fully migrated database: a size or a modification-time change marks the record's
    facts stale (0084; deleted before); any other update, or the same values written again,
    keeps them current; the old identity coming back makes them current again; and a stale
    upsert (an identity the record no longer has) stores nothing."""

    from sqlalchemy.orm import sessionmaker

    from beatneat.db.cover_facts_repository import CoverFactsStore, FactEntry
    from beatneat.domain.cover_facts import CoverFacts

    engine = create_database(tmp_path / "head.sqlite3")
    try:
        with engine.begin() as connection:
            for record_id in (1, 2, 3):
                connection.exec_driver_sql(
                    "INSERT INTO inventory_records (id, path, normalized_path, filename, "
                    "size_bytes, modified_time_ns, status, discovered_at, artwork_count) VALUES "
                    "(?, ?, ?, ?, 100, 5, 'ok', '2026-11-10 12:00:00', 0)",
                    (record_id, f"C:\\m\\{record_id}.mp3", f"c:\\m\\{record_id}.mp3", "x.mp3"),
                )
        store = CoverFactsStore(sessionmaker(engine))
        facts = CoverFacts("no_picture")
        assert store.put_many([FactEntry(record, 100, 5, facts) for record in (1, 2, 3)]) == 3

        def stored() -> list[int]:
            # The current rows (0084: a changed record's row stays, marked stale).
            with engine.connect() as connection:
                return [
                    int(row[0])
                    for row in connection.exec_driver_sql(
                        "SELECT inventory_record_id FROM cover_facts WHERE stale_at IS NULL "
                        "ORDER BY 1"
                    )
                ]

        def stale() -> list[int]:
            with engine.connect() as connection:
                return [
                    int(row[0])
                    for row in connection.exec_driver_sql(
                        "SELECT inventory_record_id FROM cover_facts WHERE stale_at IS NOT NULL "
                        "ORDER BY 1"
                    )
                ]

        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE inventory_records SET title = 'x', status = 'ok', artwork_count = 1"
            )
            connection.exec_driver_sql(
                "UPDATE inventory_records SET size_bytes = 100, modified_time_ns = 5"
            )
        assert stored() == [1, 2, 3]
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 101 WHERE id = 1")
            connection.exec_driver_sql(
                "UPDATE inventory_records SET modified_time_ns = 6 WHERE id = 2"
            )
        assert stored() == [3]
        assert stale() == [1, 2]
        assert store.counts()["stale"] == 2
        # The identity the facts were read from comes back (an Undo): current again.
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 100 WHERE id = 1")
        assert stored() == [1, 3]
        with engine.begin() as connection:
            connection.exec_driver_sql("UPDATE inventory_records SET size_bytes = 101 WHERE id = 1")
        assert stale() == [1, 2]
        # Facts read from the old identity are refused; the current one is stored (not stale).
        assert store.put_many([FactEntry(1, 100, 5, facts), FactEntry(2, 100, 5, facts)]) == 0
        assert store.put_many([FactEntry(1, 101, 5, facts), FactEntry(2, 100, 6, facts)]) == 2
        assert stored() == [1, 2, 3]
        assert stale() == []
    finally:
        engine.dispose()
