"""Migration 0140: installed plugins, their append-only journal, proposal origins and each
plugin's key-value store.

Plugins that propose (phases 1 and 2; phase 5 part 2 adds a source's evidence). Applied on a
fresh database and on one at 0135 that holds a track; the journal and the origins refuse updates
and deletes from any SQL; the store and the evidence check their values; a downgrade is refused
once plugin history exists.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config

pytestmark = pytest.mark.migration_round_trip

_PREVIOUS = "0137_review_queue_indexes"
_REVISION = "0140_plugins"
_TABLES = (
    "plugins",
    "plugin_journal",
    "plugin_candidate_origins",
    "plugin_store",
    "plugin_confirmations",
    "plugin_evidence",
    "plugin_run_batches",
)
_PLUGIN = """
    INSERT INTO plugins (
        id, name, version, origin, state, approval, package_sha256, manifest_json, grants_json,
        limits_json, installed_at, updated_at
    ) VALUES (?, 'Example Tag Tidy', ?, 'reviewed', ?, 'one_at_a_time', ?, '{"schema":1}',
        '{}', '{}', '2026-11-27 12:00:00.000000', '2026-11-27 12:00:00.000000')
"""
_JOURNAL = """
    INSERT INTO plugin_journal (recorded_at, plugin_id, plugin_version, event, origin,
        confirmation_id, details_json)
    VALUES ('2026-11-27 12:00:00.000000', ?, '1.2.0', ?, ?, ?, ?)
"""
_STORE = """
    INSERT INTO plugin_store (plugin_id, key, value_json, updated_at)
    VALUES ('example-tag-tidy', ?, ?, '2026-11-27 12:00:00.000000')
"""
_ORIGIN = """
    INSERT INTO plugin_candidate_origins (candidate_id, inventory_record_id, plugin_id,
        plugin_version, package_sha256, run_id, contribution, fields_json, recorded_at)
    VALUES (?, 1, 'example-tag-tidy', '1.2.0', ?, 'run-1', 'title-spacing', ?,
        '2026-11-27 12:00:00.000000')
"""


def _tables(connection: sqlite3.Connection) -> set[str]:
    rows = connection.execute("SELECT name FROM sqlite_schema WHERE type = 'table'").fetchall()
    return {name for (name,) in rows} & set(_TABLES)


def test_the_migration_applies_on_a_fresh_database_and_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        assert _tables(connection) == set(_TABLES)
    command.downgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        assert _tables(connection) == set()
    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        assert _tables(connection) == set(_TABLES)


def test_the_migration_applies_on_a_database_at_0135_with_data(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO inventory_records (id, discovered_at, path, normalized_path, size_bytes, "
            "modified_time_ns, filename, artwork_count, status) VALUES (1, "
            "'2026-11-26 12:00:00.000000', 'C:/Music/a.mp3', 'c:/music/a.mp3', 10, 1, 'a.mp3', "
            "0, 'ok')"
        )
        connection.commit()
    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM inventory_records").fetchone() == (1,)
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            _REVISION,
        )


def test_the_tables_check_their_values_and_the_journal_is_append_only(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _REVISION)
    sha = "a" * 64
    with closing(sqlite3.connect(path)) as connection:
        for values, constraint in (
            (("Example_Tag", "1.2.0", "enabled", sha), "ck_plugins_identity"),
            (("example-", "1.2.0", "enabled", sha), "ck_plugins_identity"),
            (("example-tag-tidy", "1.2", "enabled", sha), "ck_plugins_identity"),
            (("example-tag-tidy", "1.2.0", "running", sha), "ck_plugins_state"),
            (("example-tag-tidy", "1.2.0", "enabled", "G" * 64), "ck_plugins_package"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match=constraint):
                connection.execute(_PLUGIN, values)
        connection.execute(_PLUGIN, ("example-tag-tidy", "1.2.0", "enabled", sha))
        for values, constraint in (
            (("example-tag-tidy", "exploded", "desktop", None, "{}"), "ck_plugin_journal_event"),
            (("example-tag-tidy", "installed", "plugin", None, "{}"), "ck_plugin_journal_event"),
            (("example-tag-tidy", "installed", "desktop", "x", "{}"), "ck_plugin_journal_event"),
            (("example-tag-tidy", "installed", "desktop", None, "[]"), "ck_plugin_journal_event"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match=constraint):
                connection.execute(_JOURNAL, values)
        connection.execute(_JOURNAL, ("example-tag-tidy", "installed", "automation", sha, "{}"))
        connection.execute(_ORIGIN, ("candidate-1", sha, '["title"]'))
        with pytest.raises(sqlite3.IntegrityError, match="ck_plugin_origin_run"):
            connection.execute(_ORIGIN, ("candidate-2", sha, '{"title": 1}'))
        connection.commit()
        for statement, message in (
            ("UPDATE plugin_journal SET event = 'removed'", "journal is append-only"),
            ("DELETE FROM plugin_journal", "journal is append-only"),
            ("UPDATE plugin_candidate_origins SET run_id = 'x'", "origins are append-only"),
            ("DELETE FROM plugin_candidate_origins", "origins are append-only"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match=message):
                connection.execute(statement)
        # The current-state table changes with each install, grant and removal.
        connection.execute("UPDATE plugins SET state = 'removed'")
        connection.commit()
    with pytest.raises(RuntimeError, match="discard the plugins"):
        command.downgrade(config, _PREVIOUS)
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            _REVISION,
        )


def test_the_store_checks_its_keys_and_values_and_batch_failures_are_journaled(
    tmp_path: Path,
) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        for values in (
            ("", "1"),
            ("has space", "1"),
            ("../escape", "1"),
            ("k" * 129, "1"),
            ("runs", "not json"),
            ("runs", ""),
            ("runs", '"' + "x" * 262_144 + '"'),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="ck_plugin_store_entry"):
                connection.execute(_STORE, values)
        connection.execute(_STORE, ("cache:v1.a-b_c", '{"runs":1}'))
        connection.execute(
            _JOURNAL,
            (
                "example-tag-tidy",
                "batch_failed",
                "host",
                None,
                '{"kind":"timeout","reason":"The plugin ran longer than its 60 s."}',
            ),
        )
        connection.commit()
        assert connection.execute("SELECT COUNT(*) FROM plugin_store").fetchone() == (1,)
    # A downgrade would discard the plugin's stored values: it is refused.
    with pytest.raises(RuntimeError, match="discard the plugins"):
        command.downgrade(config, _PREVIOUS)


_EVIDENCE = """
    INSERT INTO plugin_evidence (inventory_record_id, plugin_id, plugin_version, package_sha256,
        run_id, contribution, field, supports, weight, summary, source_url, recorded_at)
    VALUES (1, 'example-tag-tidy', '1.2.0', ?, 'run-1', 'years', ?, ?, ?, ?, ?,
        '2026-11-28 12:00:00.000000')
"""


def test_the_evidence_checks_its_values_and_holds_a_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _REVISION)
    sha = "a" * 64
    good = ("date", 1, 0.5, "A record gives the year.", "https://catalogue.example.test/r/1")
    with closing(sqlite3.connect(path)) as connection:
        for values, constraint in (
            ((sha, "Date", 1, 0.5, "x", None), "ck_plugin_evidence_item"),
            ((sha, "date", 2, 0.5, "x", None), "ck_plugin_evidence_item"),
            ((sha, "date", 1, 1.5, "x", None), "ck_plugin_evidence_item"),
            ((sha, "date", 1, 0.5, "", None), "ck_plugin_evidence_item"),
            ((sha, "date", 1, 0.5, "x" * 301, None), "ck_plugin_evidence_item"),
            ((sha, "date", 1, 0.5, "x", "http://catalogue.example.test/"), "ck_plugin_evidence"),
            (("G" * 64, *good), "ck_plugin_evidence_origin"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match=constraint):
                connection.execute(_EVIDENCE, values)
        connection.execute(_EVIDENCE, (sha, *good))
        connection.commit()
        # Not history: a later batch of the same source replaces a track's rows.
        connection.execute("DELETE FROM plugin_evidence")
        connection.execute(_EVIDENCE, (sha, *good))
        connection.commit()
    # A downgrade would discard the evidence Deep Research shows: it is refused.
    with pytest.raises(RuntimeError, match="discard the plugins"):
        command.downgrade(config, _PREVIOUS)


_RECEIPT = """
    INSERT INTO plugin_run_batches (run_id, batch, plugin_id, outputs_end, receipt_json,
        recorded_at)
    VALUES (?, ?, 'example-tag-tidy', ?, ?, '2026-11-29 12:00:00.000000')
"""


def test_a_batch_receipt_is_written_once_and_holds_a_downgrade(tmp_path: Path) -> None:
    """T0994: one receipt per finished batch of a run, never two, never changed."""

    path = tmp_path / "inventory.sqlite3"
    config = _config(path)
    command.upgrade(config, _REVISION)
    with closing(sqlite3.connect(path)) as connection:
        for values in (
            ("run 1", 0, 0, "{}"),
            ("run-1", -1, 0, "{}"),
            ("run-1", 0, -5, "{}"),
            ("run-1", 0, 0, "[]"),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="ck_plugin_run_batch"):
                connection.execute(_RECEIPT, values)
        connection.execute(_RECEIPT, ("run-1", 0, 120, '{"tracks":50}'))
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError, match=r"UNIQUE|PRIMARY"):
            connection.execute(_RECEIPT, ("run-1", 0, 240, '{"tracks":50}'))
        for statement in (
            "UPDATE plugin_run_batches SET outputs_end = 0",
            "DELETE FROM plugin_run_batches",
        ):
            with pytest.raises(sqlite3.IntegrityError, match="written once"):
                connection.execute(statement)
    with pytest.raises(RuntimeError, match="discard the plugins"):
        command.downgrade(config, _PREVIOUS)
