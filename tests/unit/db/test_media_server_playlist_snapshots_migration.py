"""JRiver playlists' journaled orders (0.8.64, migration 0171)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import DatabaseError, IntegrityError
from tests.migration_head import HEAD_REVISION, migration_scripts

from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.media_server_follow_up import PlaylistSnapshotStore, server_scope

REVISION = "0171_media_server_playlist_snapshots"
SCOPE = server_scope("jriver", "http://127.0.0.1:52199")
FOLLOW_UP = "a" * 32


def _config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    return config


def test_the_revision_is_chained_above_the_track_measurements() -> None:
    script = migration_scripts().get_revision(REVISION)
    assert script is not None
    # Above 0.8.64's 0170 (built as 0162 on 0.8.63's head, renumbered at the integration).
    assert script.down_revision == "0170_track_measurements"
    # 0.8.64's 0172 (who asked a run's Pause) was chained above it at the integration; it stays
    # on the head's chain.
    chain = migration_scripts().iterate_revisions(HEAD_REVISION, "base")
    assert REVISION in {revision.revision for revision in chain}


def test_round_trip_keeps_the_orders_undo_needs(tmp_path: Path) -> None:
    database = tmp_path / "snapshots.sqlite3"
    engine = create_database(database)
    config = _config(database)
    try:
        engine.dispose()
        command.downgrade(config, "0170_track_measurements")
        assert not sa.inspect(engine).has_table("media_server_playlist_snapshots")
        assert sa.inspect(engine).has_table("media_server_follow_up_events")
        engine.dispose()
        command.upgrade(config, REVISION)
        assert sa.inspect(engine).has_table("media_server_playlist_snapshots")
        store = PlaylistSnapshotStore(create_session_factory(engine))
        store.save(FOLLOW_UP, SCOPE, 1001, "Road trip", [3, 1, 2])
        engine.dispose()
        with pytest.raises(RuntimeError, match="Undo needs"):
            command.downgrade(config, "0170_track_measurements")
        assert sa.inspect(engine).has_table("media_server_playlist_snapshots")
    finally:
        engine.dispose()


def test_a_snapshot_reads_back_in_order_and_is_append_only(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        store = PlaylistSnapshotStore(create_session_factory(engine))
        keys = [5, 3, 5, *range(100, 300_100)]
        snapshot = store.save(FOLLOW_UP, SCOPE, 1001, "Road trip", keys)
        assert snapshot.count == len(keys)
        assert store.load(snapshot.snapshot_id, snapshot.sha256) == keys
        with pytest.raises(ValueError, match="does not match"):
            store.load(snapshot.snapshot_id, "0" * 64)
        with engine.begin() as connection, pytest.raises(DatabaseError, match="append-only"):
            connection.execute(
                sa.text("UPDATE media_server_playlist_snapshots SET playlist_name = 'x'")
            )
        with engine.begin() as connection, pytest.raises(DatabaseError, match="append-only"):
            connection.execute(sa.text("DELETE FROM media_server_playlist_snapshots"))
        assert store.load(snapshot.snapshot_id, snapshot.sha256) == keys
    finally:
        engine.dispose()


def test_long_playlist_preview_refuses_missing_part(tmp_path: Path, monkeypatch) -> None:
    from beatneat.db.media_server_follow_up import MediaServerFollowUpJournal

    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        journal = MediaServerFollowUpJournal(create_session_factory(engine))
        key = journal.start(SCOPE, "Start", {"server": "jriver"}).entry_id
        preview = {
            "confirmation_id": "b" * 32,
            "lines": [{"action": "playlist", "changes": [[i, 7, None] for i in range(10_000)]}],
        }
        saved = journal.append(key, SCOPE, "PREVIEWED", "Preview", preview)
        assert saved.details == preview
        pages = journal.journal.events(key)
        assert len(pages) > 3
        monkeypatch.setattr(journal.journal, "events", lambda _: pages[:1] + pages[2:])
        with pytest.raises(ValueError, match="digest"):
            journal.events(key)
    finally:
        engine.dispose()


def test_the_table_refuses_a_list_that_does_not_match_its_count(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "inventory.sqlite3")
    try:
        with engine.begin() as connection, pytest.raises(IntegrityError):
            connection.execute(
                sa.text(
                    "INSERT INTO media_server_playlist_snapshots (snapshot_id, follow_up_id, "
                    "server_scope, playlist_id, playlist_name, key_count, keys_sha256, "
                    "keys_document, taken_at) VALUES (:id, :f, :s, 1, 'x', 3, :d, :k, :t)"
                ),
                {
                    "id": "b" * 32,
                    "f": FOLLOW_UP,
                    "s": SCOPE,
                    "d": "c" * 64,
                    "k": json.dumps([1, 2]),
                    "t": datetime.now(UTC),
                },
            )
    finally:
        engine.dispose()


def test_round_trip_keeps_the_inventory_and_adds_the_copy_s_library(tmp_path: Path) -> None:
    """T1018: the round trip with data keeps the inventory, and the daily copy's
    ``library_identity`` column comes with the revision and goes with its downgrade."""

    from beatneat.db.inventory_scope import normalize_path

    database = tmp_path / "migration.sqlite3"
    engine = create_database(database)
    config = _config(database)
    local = tmp_path / "Music" / "Synthetic.mp3"

    def copy_columns() -> set[str]:
        with engine.connect() as connection:
            rows = connection.execute(sa.text("PRAGMA table_info(media_server_history_copies)"))
            return {str(row[1]) for row in rows}

    try:
        assert "library_identity" in copy_columns()
        engine.dispose()
        command.downgrade(config, "0170_track_measurements")
        assert "library_identity" not in copy_columns()
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO inventory_records (path, normalized_path, filename, "
                    "size_bytes, modified_time_ns, status, discovered_at, artwork_count) "
                    "VALUES (:path, :normalized, :name, 10, 1, 'ok', :at, 0)"
                ),
                {
                    "path": str(local),
                    "normalized": normalize_path(local),
                    "name": local.name,
                    "at": datetime.now(UTC),
                },
            )
        engine.dispose()
        command.upgrade(config, REVISION)
        assert "library_identity" in copy_columns()
        engine.dispose()
        command.downgrade(config, "0170_track_measurements")
        with engine.connect() as connection:
            assert (
                connection.execute(sa.text("SELECT filename FROM inventory_records")).scalar_one()
                == local.name
            )
    finally:
        engine.dispose()
