"""Check the separate playlist file journal and retained transaction evidence."""

from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.migration_head import migration_scripts

from beatneat.application.playlist_recipe_files import PlaylistFilePlan
from beatneat.db.engine import create_database

_REVISION = "0179_playlist_file_events"
_PARENT = "0178_navidrome_follow_up"
_INSERT = text(
    "INSERT INTO playlist_file_events "
    "(operation_id, target_key, event_index, phase, plan_document, details_document, occurred_at) "
    "VALUES (:operation_id, :target_key, :event_index, :phase, :plan, :details, :occurred_at)"
)
_EXISTING_GUARDS = text(
    "SELECT name, sql FROM sqlite_master WHERE name IN "
    "('artist_image_events_insert_guard', 'plex_playlist_recipe_events_insert_guard', "
    "'media_server_follow_up_events_insert_guard') ORDER BY name"
)


def test_playlist_file_migration_is_additive_and_retains_executed_evidence(tmp_path: Path) -> None:
    path = tmp_path / "journal.sqlite"
    engine = create_database(path)
    scripts = migration_scripts()
    revision = scripts.get_revision(_REVISION)
    assert revision is not None and revision.down_revision == _PARENT
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    plan = PlaylistFilePlan(
        recipe_id="a" * 32,
        recipe_sha256="a" * 64,
        target=tmp_path / "Music" / "List.m3u",
        library_root=tmp_path / "Music",
        backup_root=tmp_path / "Recovery",
        size_bytes=8,
        sha256="c" * 64,
        existing=None,
    )
    preview = {
        "operation_id": "b" * 32,
        "target_key": plan.target_key,
        "event_index": 1,
        "phase": "PREVIEWED",
        "plan": plan.serialize(),
        "details": "{}",
        "occurred_at": int(time()),
    }
    try:
        with engine.connect() as connection:
            head_guards = connection.execute(_EXISTING_GUARDS).all()
            assert len(head_guards) == 3
        # 0184 extends the artist-image guard. Compare 0179 with its parent,
        # and independently prove that moving back to head restores all three.
        engine.dispose()
        command.downgrade(config, _REVISION)
        with engine.begin() as connection:
            guards = connection.execute(_EXISTING_GUARDS).all()
            assert len(guards) == 3
            connection.execute(_INSERT, preview)
        engine.dispose()
        command.downgrade(config, _PARENT)
        with engine.connect() as connection:
            assert connection.execute(_EXISTING_GUARDS).all() == guards
            with pytest.raises(DBAPIError, match="no such table"):
                connection.execute(text("SELECT * FROM playlist_file_events"))
        engine.dispose()

        command.upgrade(config, _REVISION)
        with engine.connect() as connection:
            assert connection.execute(_EXISTING_GUARDS).all() == guards
        engine.dispose()
        command.upgrade(config, "head")
        with engine.connect() as connection:
            assert connection.execute(_EXISTING_GUARDS).all() == head_guards
        engine.dispose()
        command.downgrade(config, _REVISION)
        with engine.begin() as connection:
            assert connection.execute(_EXISTING_GUARDS).all() == guards
            assert connection.execute(text("SELECT * FROM playlist_file_events")).all() == []
            with pytest.raises(DBAPIError, match="requires a preview"):
                connection.execute(_INSERT, {**preview, "phase": "INTENT_RECORDED"})
            connection.execute(_INSERT, preview)
            latest = {**preview, "operation_id": "c" * 32}
            connection.execute(_INSERT, latest)
            intent = {"event_index": 2, "phase": "INTENT_RECORDED"}
            with pytest.raises(DBAPIError, match="most recent preview"):
                connection.execute(_INSERT, {**preview, **intent})
            connection.execute(_INSERT, {**latest, **intent})
            with pytest.raises(DBAPIError, match="requires exact staged evidence"):
                connection.execute(_INSERT, {**latest, "event_index": 3, "phase": "PREPARED"})
            with pytest.raises(DBAPIError, match="append-only"):
                connection.execute(text("DELETE FROM playlist_file_events"))
            with pytest.raises(DBAPIError, match="append-only"):
                connection.execute(text("UPDATE playlist_file_events SET occurred_at = 0"))
        engine.dispose()

        with pytest.raises(RuntimeError, match="would discard"):
            command.downgrade(config, _PARENT)
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one() == (_REVISION)
            assert (
                connection.execute(text("SELECT COUNT(*) FROM playlist_file_events")).scalar_one()
                == 3
            )
    finally:
        engine.dispose()
