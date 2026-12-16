"""The media server follow-up journal and the history copy (0.8.63, 0150 above 0140)."""

from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.application.diagnostics import read_schema_revision
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import (
    TRANSITIONS,
    HistoryCopyStore,
    HistoryRow,
    MediaServerFollowUpJournal,
    server_scope,
)

REVISION = "0150_media_server_follow_up"
_NAVIDROME_REVISION = "0178_navidrome_follow_up"
_NAVIDROME_BASE = "0177_measurement_vote"
SCOPE = server_scope("jriver", "http://127.0.0.1:52199")


def test_the_repository_and_the_migration_agree_on_every_transition() -> None:
    migration = importlib.import_module(
        "beatneat.db.migrations.versions.0150_media_server_follow_up"
    )
    assert migration.TRANSITIONS == TRANSITIONS


def test_round_trip_keeps_the_undo_evidence(tmp_path: Path) -> None:
    database = tmp_path / "follow-up.sqlite3"
    engine = create_database(database)
    script = migration_scripts().get_revision(REVISION)
    assert script is not None
    previous = script.down_revision
    assert previous == "0140_plugins"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    try:
        engine.dispose()
        command.downgrade(config, previous)
        assert not sa.inspect(engine).has_table("media_server_follow_up_events")
        assert not sa.inspect(engine).has_table("media_server_history_entries")
        engine.dispose()
        command.upgrade(config, REVISION)
        assert read_schema_revision(database)[1] is not None
        journal = MediaServerFollowUpJournal(create_session_factory(engine))
        journal.start(SCOPE, "JRiver: 1 change waiting.", {"server": "jriver", "receipts": []})
        engine.dispose()
        with pytest.raises(RuntimeError, match="Undo needs"):
            command.downgrade(config, previous)
    finally:
        engine.dispose()


def test_the_journal_is_append_only_and_refuses_illegal_steps(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "follow-up.sqlite3")
    try:
        journal = MediaServerFollowUpJournal(create_session_factory(engine))
        started = journal.start(SCOPE, "waiting", {"server": "jriver", "receipts": ["a" * 32]})
        follow_up = started.entry_id
        for statement in (
            "UPDATE media_server_follow_up_events SET payload_document = '{}'",
            "DELETE FROM media_server_follow_up_events",
        ):
            with pytest.raises(IntegrityError, match="append-only"), engine.begin() as connection:
                connection.execute(sa.text(statement))
        # The database refuses a step the repository would refuse.
        with pytest.raises(IntegrityError, match="Illegal"), engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO media_server_follow_up_events (follow_up_id, event_index, "
                    "event_type, run_id, server_scope, payload_document, occurred_at) VALUES "
                    "(:id, 2, 'ENTRY_APPLIED', :id, :scope, :payload, CURRENT_TIMESTAMP)"
                ),
                {"id": follow_up, "scope": SCOPE, "payload": json.dumps({"message": "Forged"})},
            )
        with pytest.raises(IntegrityError, match="valid STARTED"), engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO media_server_follow_up_events (follow_up_id, event_index, "
                    "event_type, run_id, server_scope, payload_document, occurred_at) VALUES "
                    "(:id, 1, 'STARTED', :id, :scope, :payload, CURRENT_TIMESTAMP)"
                ),
                {
                    "id": "b" * 32,
                    "scope": SCOPE,
                    "payload": json.dumps({"message": "x", "details": {"server": "other"}}),
                },
            )
        with pytest.raises(ValueError, match="Illegal"):
            journal.append(follow_up, SCOPE, "ENTRY_APPLIED", "skip the preview")
        backup = journal.append(follow_up, SCOPE, "PREVIEWED", "preview", {"lines": []})
        assert backup.event_type == "PREVIEWED"
        stopped = journal.append(follow_up, SCOPE, "STOPPED", "drop", {"at": 0})
        assert [entry.entry_id for entry in journal.open_entries(SCOPE)] == [follow_up]
        assert stopped.details == {"at": 0}
    finally:
        engine.dispose()


def test_the_history_copy_keeps_the_newest_two(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "follow-up.sqlite3")
    try:
        factory = create_session_factory(engine)
        store = HistoryCopyStore(factory)
        local = str(tmp_path / "Music" / "a.mp3")
        first = datetime.now(UTC) - timedelta(hours=1)
        for plays in (1, 2, 3):
            copy = store.begin("jriver", SCOPE)
            # A second apart: copies begun in a row can read the same clock time on Windows.
            with factory.begin() as session:
                session.execute(
                    sa.text(
                        "UPDATE media_server_history_copies SET started_at = :at "
                        "WHERE copy_id = :copy"
                    ),
                    {"at": first + timedelta(seconds=plays), "copy": copy},
                )
            store.add(copy, [HistoryRow(local, r"M:\Music\a.mp3", "7", 8.0, plays, 1_700_000_000)])
            assert store.finish(copy, "completed") == 1
        found = store.lookup(SCOPE, local)
        assert found is not None and found.plays == 3 and found.rating == 8.0
        assert found.copied_at is not None
        with factory() as session:
            count = session.execute(sa.text("SELECT COUNT(*) FROM media_server_history_copies"))
            assert count.scalar_one() == 2
        assert store.lookup(server_scope("jriver", "http://192.0.2.2:52199"), local) is None
        with pytest.raises(ValueError):
            store.finish(copy, "running")
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO media_server_history_entries (copy_id, path_key, local_path, "
                    "server_path, entry_key, rating, plays) VALUES (:c, 'k', 'l', 's', '1', 11, 0)"
                ),
                {"c": copy},
            )
    finally:
        engine.dispose()


def test_copies_begun_at_the_same_time_keep_and_read_the_ones_begun_last(
    tmp_path: Path,
) -> None:
    """0.8.64 (bus 0136): copies with the same start time (begun in a row can read one clock
    time) are told apart by the order they were begun: the newest is the one begun last, and the
    two begun last are the ones kept. Their ids sort the other way on purpose."""

    engine = create_database(tmp_path / "follow-up.sqlite3")
    try:
        factory = create_session_factory(engine)
        store = HistoryCopyStore(factory)
        local = str(tmp_path / "Music" / "a.mp3")
        at = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
        begun = ["f" * 32, "e" * 32, "d" * 32]
        for plays, copy in enumerate(begun, start=1):
            with factory.begin() as session:
                session.execute(
                    sa.text(
                        "INSERT INTO media_server_history_copies (copy_id, server, server_scope, "
                        "status, started_at, entry_count) VALUES (:copy, 'jriver', :scope, "
                        "'running', :at, 0)"
                    ),
                    {"copy": copy, "scope": SCOPE, "at": at},
                )
            store.add(copy, [HistoryRow(local, r"M:\Music\a.mp3", "7", 8.0, plays, 1_700_000_000)])
            assert store.finish(copy, "completed") == 1
        with factory() as session:
            kept = session.execute(sa.text("SELECT copy_id FROM media_server_history_copies"))
            assert sorted(str(row[0]) for row in kept) == sorted(begun[1:])
        latest = store.latest(SCOPE)
        assert latest is not None and latest["copy_id"] == begun[-1]
        found = store.lookup(SCOPE, local)
        assert found is not None and found.plays == 3
    finally:
        engine.dispose()


def test_a_kept_follow_up_refuses_a_downgrade_before_its_first_step(tmp_path: Path) -> None:
    """0.8.63 on 0.8.62's T0998 rule: 0150's refusal is checked before any step runs, so a
    downgrade from the head below 0150 leaves 0160's indexes and the head in place."""

    database = tmp_path / "refuse.sqlite3"
    engine = create_database(database)
    head = migration_scripts().get_current_head()
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    try:
        journal = MediaServerFollowUpJournal(create_session_factory(engine))
        journal.start(SCOPE, "JRiver: 1 change waiting.", {"server": "jriver", "receipts": []})
        engine.dispose()
        with pytest.raises(RuntimeError, match="Undo needs"):
            command.downgrade(config, "0140_plugins")
        with engine.connect() as connection:
            version = connection.execute(sa.text("SELECT version_num FROM alembic_version"))
            assert version.scalar_one() == head
            indexes = {
                str(row[0])
                for row in connection.execute(
                    sa.text("SELECT name FROM sqlite_master WHERE type = 'index'")
                )
            }
        assert {"ix_inventory_genre_history", "ix_candidates_applied_original"} <= indexes
        assert sa.inspect(engine).has_table("media_server_follow_up_events")
    finally:
        engine.dispose()


def test_navidrome_keeps_its_own_row_and_no_follow_ups(tmp_path: Path) -> None:
    """0178 adds one row per server and the trims' generation, and leaves the journal to the
    programs that have one."""

    database = tmp_path / "navidrome.sqlite3"
    engine = create_database(database)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    journal = MediaServerFollowUpJournal(create_session_factory(engine))
    scope = server_scope("navidrome", "https://navidrome.example.test")

    def trim_columns() -> set[str]:
        return {c["name"] for c in sa.inspect(engine).get_columns("audio_repair_receipts")}

    def check(present: bool) -> None:
        assert sa.inspect(engine).has_table("navidrome_scan_state") is present
        assert ("scan_generation" in trim_columns()) is present
        with pytest.raises(IntegrityError, match="valid STARTED"):
            journal.start(scope, "folder", {"server": "navidrome"})

    try:
        waiting = journal.start(
            server_scope("jriver", "https://server.example.test"), "waiting", {"server": "jriver"}
        )
        check(True)
        for direction, revision, present in (
            (command.downgrade, _NAVIDROME_BASE, False),
            (command.upgrade, _NAVIDROME_REVISION, True),
        ):
            engine.dispose()
            direction(config, revision)
            check(present)
            assert len(journal.events(waiting.entry_id)) == 1
    finally:
        engine.dispose()
