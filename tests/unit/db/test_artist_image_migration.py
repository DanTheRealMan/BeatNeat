from __future__ import annotations

import json
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database

_REVISION = "0119_artist_image_transactions"
_ARTIST = "01234567-0123-4123-8123-012345678901"
_SQL = text(
    "INSERT INTO artist_image_events (operation_id,target_key,event_index,phase,plan_document,"
    "details_document,occurred_at) VALUES (:id,:target,:index,:phase,:plan,:details,:time)"
)


def test_artist_image_migration_round_trip_preserves_prior_guards(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    engine = create_database(path)
    scripts = migration_scripts()
    revision = scripts.get_revision(_REVISION)
    assert revision is not None and revision.down_revision == "0118_plex_playlist_recipes"
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    nfo_guard = text("SELECT sql FROM sqlite_master WHERE name = 'plex_nfo_events_insert_guard'")
    playlist_guard = text(
        "SELECT sql FROM sqlite_master WHERE name = 'plex_playlist_recipe_events_insert_guard'"
    )
    try:
        with engine.connect() as connection:
            settlement_guard = connection.execute(nfo_guard).scalar_one()
            playlist = connection.execute(playlist_guard).scalar_one()
        engine.dispose()
        # 0184 deliberately replaces the NFO guard. Isolate what 0119 itself changes.
        command.downgrade(config, _REVISION)
        with engine.connect() as connection:
            guard = connection.execute(nfo_guard).scalar_one()
            assert guard != settlement_guard
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        with engine.connect() as connection:
            assert connection.execute(nfo_guard).scalar_one() == guard
            assert connection.execute(playlist_guard).scalar_one() == playlist
            with pytest.raises(DBAPIError, match="no such table"):
                connection.execute(text("SELECT * FROM artist_image_events"))
        engine.dispose()
        command.upgrade(config, _REVISION)
        with engine.connect() as connection:
            assert connection.execute(nfo_guard).scalar_one() == guard
            assert connection.execute(playlist_guard).scalar_one() == playlist
            assert connection.execute(text("SELECT * FROM artist_image_events")).all() == []
        engine.dispose()
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.execute(nfo_guard).scalar_one() == settlement_guard
    finally:
        engine.dispose()


def test_artist_image_journal_needs_current_preview_rights_and_exact_staging(
    tmp_path: Path,
) -> None:
    engine = create_database(tmp_path / "journal.sqlite")
    target = "folder:synthetic"
    plan = {
        "version": 1,
        "kind": "folder",
        "target": target,
        "target_key": target,
        "owner": {},
        "image": {
            "artist_id": _ARTIST,
            "provider": "fanarttv",
            "license_name": None,
            "license_restricted": False,
        },
        "library_root": "synthetic",
        "backup_root": "synthetic backup",
        "existing": None,
        "size_bytes": 101,
        "sha256": "2" * 64,
        "personal_use_confirmed": False,
    }
    values = {
        "id": "a" * 32,
        "target": target,
        "index": 1,
        "phase": "PREVIEWED",
        "plan": json.dumps(plan),
        "details": "{}",
        "time": int(time()),
    }
    try:
        with engine.begin() as connection:
            with pytest.raises(DBAPIError, match="ck_artist_image_event_shape"):
                connection.execute(_SQL, values)
            confirmed = {**values, "plan": json.dumps({**plan, "personal_use_confirmed": True})}
            restricted = {
                **plan,
                "personal_use_confirmed": True,
                "image": {**plan["image"], "license_name": "Fair use", "license_restricted": True},
            }
            with pytest.raises(DBAPIError, match="ck_artist_image_event_shape"):
                connection.execute(_SQL, {**values, "plan": json.dumps(restricted)})
            with pytest.raises(DBAPIError, match="requires a preview"):
                connection.execute(_SQL, {**confirmed, "phase": "INTENT_RECORDED"})
            connection.execute(_SQL, confirmed)
            newer = {**confirmed, "id": "b" * 32}
            connection.execute(_SQL, newer)
            with pytest.raises(DBAPIError, match="most recent preview"):
                connection.execute(_SQL, {**confirmed, "index": 2, "phase": "INTENT_RECORDED"})
            connection.execute(_SQL, {**newer, "index": 2, "phase": "INTENT_RECORDED"})
            with pytest.raises(DBAPIError, match="requires exact staged evidence"):
                connection.execute(_SQL, {**newer, "index": 3, "phase": "PREPARED"})
            with pytest.raises(DBAPIError, match="append-only"):
                connection.execute(text("DELETE FROM artist_image_events"))
    finally:
        engine.dispose()
