"""The reviewed album cover file journal is independent of the other sidecar histories."""

from __future__ import annotations

import json
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

_TABLE = "album_cover_file_events"
_INSERT = text(
    "INSERT INTO album_cover_file_events (operation_id,target_key,event_index,phase,"
    "plan_document,details_document,occurred_at) VALUES "
    "(:operation,:key,:index,:phase,:plan,:details,:now)"
)
_TARGET = "/library/Album/folder.jpg"
_KEY = "folder:/library/Album"


def _identity(path: str, digest: str) -> dict[str, object]:
    return {"path": path, "size_bytes": 250, "modified_time_ns": 123, "sha256_hex": digest * 64}


def _proof(path: str, digest: str) -> dict[str, object]:
    return {"identity": _identity(path, digest), "device": 5, "inode": 6}


def _plan(*, replacing: bool = False) -> dict[str, object]:
    return {
        "version": 1,
        "kind": "album_cover",
        "owner": _identity("/library/Album/Track.mp3", "a"),
        "library_root": "/library",
        "backup_root": "/recovery",
        "album": "Album",
        "device": "Player",
        "mapping_sha256": "b" * 64,
        "decision_id": "00000000-0000-4000-8000-000000000001",
        "target": _TARGET,
        "target_key": _KEY,
        "existing": _proof(_TARGET, "c") if replacing else None,
        "sha256": "d" * 64,
        "size_bytes": 250,
        "mime_type": "image/jpeg",
    }


def _preview() -> dict[str, object]:
    return {
        "operation": "a" * 32,
        "key": _KEY,
        "index": 1,
        "phase": "PREVIEWED",
        "plan": json.dumps(_plan()),
        "details": "{}",
        "now": int(time()),
    }


def _config(path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    return config


def test_only_original_picture_flags_can_be_restored(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "attributes.sqlite")
    try:
        with engine.begin() as connection:
            for flags in (None, True, 0, 1, 7, 4.0, -1, "2", 32):
                invalid = {**_plan(replacing=True), "original_attributes": flags}
                with pytest.raises(IntegrityError):
                    connection.execute(_INSERT, {**_preview(), "plan": json.dumps(invalid)})
            with pytest.raises(IntegrityError):
                connection.execute(
                    _INSERT,
                    {**_preview(), "plan": json.dumps({**_plan(), "original_attributes": 6})},
                )
            for flags in (2, 4, 6):
                valid = {**_plan(replacing=True), "original_attributes": flags}
                connection.execute(
                    _INSERT,
                    {**_preview(), "plan": json.dumps(valid), "operation": str(flags) * 32},
                )
    finally:
        engine.dispose()


def test_empty_cover_journal_round_trip_keeps_the_other_file_guards(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    config = _config(path)
    engine = create_database(path)
    other_guards = text(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' "
        "AND tbl_name IN ('artist_image_events', 'plex_nfo_events') ORDER BY name"
    )
    try:
        assert inspect(engine).has_table(_TABLE)
        revision = next(
            item for item in migration_scripts().walk_revisions() if item.revision.endswith(_TABLE)
        )
        assert isinstance(revision.down_revision, str)
        with engine.connect() as connection:
            at_head = connection.execute(other_guards).all()
            assert {"pending_artist_image_track", "pending_plex_nfo_track"} <= {
                name for name, _ in at_head
            }
        engine.dispose()
        command.downgrade(config, revision.revision)
        with engine.connect() as connection:
            original = connection.execute(other_guards).all()
            assert len(original) == 6
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not inspect(engine).has_table(_TABLE)
        with engine.connect() as connection:
            assert connection.execute(other_guards).all() == original
        engine.dispose()
        command.upgrade(config, revision.revision)
        with engine.connect() as connection:
            assert connection.execute(other_guards).all() == original
            assert connection.execute(text("SELECT * FROM album_cover_file_events")).all() == []
        engine.dispose()
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.execute(other_guards).all() == at_head
    finally:
        engine.dispose()


def test_even_a_preview_prevents_downgrade_before_any_table_is_lost(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    engine = create_database(path)
    try:
        revision = next(
            item for item in migration_scripts().walk_revisions() if item.revision.endswith(_TABLE)
        )
        engine.dispose()
        command.downgrade(_config(path), revision.revision)
        with engine.begin() as connection:
            connection.execute(_INSERT, _preview())
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        engine.dispose()
        with pytest.raises(RuntimeError, match="album cover"):
            command.downgrade(_config(path), "-1")
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == version
            assert connection.scalar(text("SELECT count(*) FROM album_cover_file_events")) == 1
    finally:
        engine.dispose()


def test_preview_is_single_use_recent_and_tamper_proof(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "journal.sqlite")
    try:
        with engine.begin() as connection:
            preview = _preview()
            connection.execute(_INSERT, preview)
            for statement in (
                "DELETE FROM album_cover_file_events",
                "UPDATE album_cover_file_events SET phase='ABORTED'",
            ):
                with pytest.raises(IntegrityError, match="append-only"):
                    connection.execute(text(statement))
            with pytest.raises(IntegrityError, match="append-only"):
                connection.execute(
                    text(_INSERT.text.replace("INSERT INTO", "INSERT OR REPLACE INTO")), preview
                )
            newer = {**preview, "operation": "b" * 32}
            connection.execute(_INSERT, newer)
            intent = {**newer, "index": 2, "phase": "INTENT_RECORDED"}
            with pytest.raises(IntegrityError, match="most recent preview"):
                connection.execute(_INSERT, {**intent, "operation": preview["operation"]})
            altered = json.dumps({**_plan(), "sha256": "0" * 64})
            with pytest.raises(IntegrityError, match="immutable plan"):
                connection.execute(_INSERT, {**intent, "plan": altered})
            connection.execute(_INSERT, intent)
            with pytest.raises(IntegrityError, match="immutable plan"):
                connection.execute(_INSERT, {**intent, "index": 3, "phase": "COMMITTED"})
            with pytest.raises(IntegrityError, match="staged evidence"):
                connection.execute(_INSERT, {**intent, "index": 3, "phase": "PREPARED"})
            next_preview = {**preview, "operation": "c" * 32}
            connection.execute(_INSERT, next_preview)
            with pytest.raises(IntegrityError, match="already in progress"):
                connection.execute(_INSERT, {**intent, "operation": next_preview["operation"]})
    finally:
        engine.dispose()


def test_sql_rejects_expired_previews_other_plans_and_invalid_file_identities(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "journal.sqlite")
    try:
        with engine.begin() as connection:
            preview = _preview()
            for patch in (
                {"version": True},
                {"kind": "folder"},
                {"mime_type": "image/png"},
                {"owner": {}},
                {"mapping_sha256": "?" * 64},
                {"decision_id": "1234"},
                {"target_key": "folder:/library/Elsewhere"},
                {"target": "/library/Album/Track.mp3"},
                {"target": "/library/Album/cover.jpg"},
                {"existing": _proof("/library/Other/folder.jpg", "c")},
                {"size_bytes": 25_000_001},
                {"sha256": "e" * 63},
            ):
                with pytest.raises(IntegrityError):
                    connection.execute(
                        _INSERT, {**preview, "plan": json.dumps({**_plan(), **patch})}
                    )
            connection.execute(_INSERT, {**preview, "now": int(time()) - 1200})
            with pytest.raises(IntegrityError, match="most recent preview"):
                connection.execute(_INSERT, {**preview, "index": 2, "phase": "INTENT_RECORDED"})
    finally:
        engine.dispose()


def test_startup_finds_open_sidecars_without_scanning_finished_journals(tmp_path: Path) -> None:
    from sqlalchemy import event

    from beatneat.application.album_cover_transactions import AlbumCoverTransactions
    from beatneat.application.artist_image_transactions import ArtistFolderImageTransactions
    from beatneat.application.plex_nfo_transactions import PlexNfoTransactions
    from beatneat.db.engine import create_session_factory

    engine = create_database(tmp_path / "startup.sqlite")
    try:
        sessions = create_session_factory(engine)
        statements = []

        def capture(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append((statement, parameters))

        event.listen(engine, "before_cursor_execute", capture)
        for transactions, table in (
            (AlbumCoverTransactions, "album_cover_file_events"),
            (ArtistFolderImageTransactions, "artist_image_events"),
            (PlexNfoTransactions, "plex_nfo_events"),
        ):
            statements.clear()
            assert transactions(sessions).recover_pending() == 0
            with engine.connect() as db:
                plans = [
                    row[3]
                    for query, params in statements
                    for row in db.exec_driver_sql("EXPLAIN QUERY PLAN " + query, params)
                ]
            assert not any(f"SCAN {table}" in step for step in plans), plans
            assert any("SEARCH pending_file_recovery" in step for step in plans), plans
            assert any(f"SEARCH {table}" in step for step in plans), plans
    finally:
        engine.dispose()


@pytest.mark.parametrize("replacing", [False, True], ids=["create", "replace"])
def test_write_and_undo_require_matching_proofs_in_sql_and_the_store(
    tmp_path: Path, replacing: bool
) -> None:
    from beatneat.db.engine import create_session_factory
    from beatneat.db.models import AlbumCoverFileEventModel
    from beatneat.db.plex_nfo_repository import PlexNfoEventStore

    engine = create_database(tmp_path / "journal.sqlite")
    try:
        sessions = create_session_factory(engine)
        store = PlexNfoEventStore(sessions, model=AlbumCoverFileEventModel, label="album cover")
        plan = json.dumps(_plan(replacing=replacing))
        preview = store.preview(_KEY, plan)
        intent = store.advance(preview, "INTENT_RECORDED")
        assert store.pending() == (intent,)
        assert not PlexNfoEventStore(sessions).pending()
        with pytest.raises(ValueError, match="exact staged evidence"):
            store.advance(intent, "PREPARED", {"stage": _proof("/library/Album/stage", "c")})
        prepared = store.advance(intent, "PREPARED", {"stage": _proof("/library/Album/stage", "d")})
        committed = store.advance(prepared, "COMMITTED")
        undo = store.advance(committed, "UNDO_INTENT")
        saved = _proof("/recovery/saved.jpg", "d")
        restored = _proof("/library/Album/restore", "c") if replacing else None
        invalid = (
            {"safety": _proof("/recovery/saved.jpg", "a"), "restore": restored},
            {"safety": saved, "restore": _proof("/library/Album/restore", "a")},
            {"safety": saved},
        )
        for details in invalid:
            with pytest.raises(ValueError, match="exact saved and restore evidence"):
                store.advance(undo, "UNDO_PREPARED", details)
            with (
                engine.begin() as connection,
                pytest.raises(IntegrityError, match="restore evidence"),
            ):
                connection.execute(
                    _INSERT,
                    {
                        **_preview(),
                        "plan": plan,
                        "operation": preview.operation_id,
                        "index": 6,
                        "phase": "UNDO_PREPARED",
                        "details": json.dumps(details),
                    },
                )
        staged = store.advance(undo, "UNDO_PREPARED", {"safety": saved, "restore": restored})
        undone = store.advance(staged, "UNDONE")
        assert store.pending() == ()
        assert store.recent_receipts(limit=1) == (undone,)
        assert len(store.transaction(preview.operation_id)) == 7
        with pytest.raises(ValueError, match="immutable plan"):
            store.advance(undone, "UNDO_INTENT")
    finally:
        engine.dispose()
