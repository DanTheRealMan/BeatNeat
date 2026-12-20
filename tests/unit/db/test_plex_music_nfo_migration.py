from __future__ import annotations

import json
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from tests.migration_head import migration_scripts

from beatneat.application.mutation_plan import SourceIdentity
from beatneat.application.plex_nfo_planning import PlexNfoPlan
from beatneat.db.engine import create_database
from beatneat.domain.plex_music_nfo import AlbumNfo, ArtistNfo

_REVISION = "0114_plex_music_nfo"
_PREVIOUS = "0113_tempo_key_batches"
_PLAN_ID = "a" * 32
_OTHER_ID = "b" * 32


def _plan(tmp_path: Path) -> PlexNfoPlan:
    root = tmp_path / "Library"
    track = root / "The Waves" / "Sea and Sky" / "01 Tide.mp3"
    return PlexNfoPlan(
        SourceIdentity(track, 16, 1, "2" * 64),
        1,
        "3" * 64,
        track.parent / "album.nfo",
        root,
        tmp_path / "Recovery",
        AlbumNfo("Sea and Sky", ArtistNfo("The Waves")),
        None,
    )


def _insert(
    connection: Connection,
    plan: PlexNfoPlan,
    phase: str,
    event_index: int,
    *,
    operation_id: str = _PLAN_ID,
    plan_document: str | None = None,
    details_document: str = "{}",
    occurred_at: int | None = None,
) -> None:
    connection.execute(
        text(
            """
            INSERT INTO plex_nfo_events
                (operation_id, target_key, event_index, phase, plan_document,
                 details_document, occurred_at)
            VALUES
                (:operation_id, :target_key, :event_index, :phase, :plan, :details, :occurred_at)
            """
        ),
        {
            "operation_id": operation_id,
            "target_key": str(plan.document()["target_key"]),
            "event_index": event_index,
            "phase": phase,
            "plan": plan.serialize() if plan_document is None else plan_document,
            "details": details_document,
            "occurred_at": int(time()) if occurred_at is None else occurred_at,
        },
    )


def test_migration_round_trip_does_not_alter_existing_companion_guard(tmp_path: Path) -> None:
    database = tmp_path / "plex-nfo.sqlite"
    engine = create_database(database)
    try:
        config = Config()
        config.set_main_option("script_location", str(migration_scripts().dir))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
        guard = text(
            "SELECT sql FROM sqlite_master WHERE name = 'companion_creation_events_insert_guard'"
        )
        with engine.connect() as connection:
            old_guard = connection.execute(guard).scalar_one()
            assert connection.execute(text("SELECT * FROM plex_nfo_events")).all() == []
        engine.dispose()
        command.downgrade(config, _PREVIOUS)
        with engine.connect() as connection:
            assert connection.execute(guard).scalar_one() == old_guard
            with pytest.raises(DBAPIError, match="no such table"):
                connection.execute(text("SELECT * FROM plex_nfo_events"))
        engine.dispose()
        command.upgrade(config, _REVISION)
        with engine.connect() as connection:
            assert connection.execute(guard).scalar_one() == old_guard
            assert connection.execute(text("SELECT * FROM plex_nfo_events")).all() == []
    finally:
        engine.dispose()


def test_sql_guard_requires_recent_unused_preview_and_exact_plan(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "plex-nfo.sqlite")
    plan = _plan(tmp_path)
    try:
        with engine.begin() as connection:
            with pytest.raises(DBAPIError, match="requires a preview"):
                _insert(connection, plan, "INTENT_RECORDED", 1)
            _insert(connection, plan, "PREVIEWED", 1, occurred_at=int(time()) - 1201)
            with pytest.raises(DBAPIError, match="recent preview"):
                _insert(connection, plan, "INTENT_RECORDED", 2)
            _insert(connection, plan, "PREVIEWED", 1, operation_id=_OTHER_ID)
            altered = plan.document()
            altered["size_bytes"] = 77
            with pytest.raises(DBAPIError, match="immutable plan"):
                _insert(
                    connection,
                    plan,
                    "INTENT_RECORDED",
                    2,
                    operation_id=_OTHER_ID,
                    plan_document=json.dumps(altered),
                )
            _insert(connection, plan, "INTENT_RECORDED", 2, operation_id=_OTHER_ID)
            with pytest.raises(DBAPIError, match="immutable plan"):
                _insert(connection, plan, "INTENT_RECORDED", 3, operation_id=_OTHER_ID)
            with pytest.raises(DBAPIError, match="staged"):
                _insert(connection, plan, "PREPARED", 3, operation_id=_OTHER_ID)
            for statement in (
                "UPDATE plex_nfo_events SET phase = 'ABORTED'",
                "DELETE FROM plex_nfo_events",
            ):
                with pytest.raises(DBAPIError, match="append-only"):
                    connection.execute(text(statement))
    finally:
        engine.dispose()


def test_sql_guard_blocks_parallel_apply_to_the_same_sidecar(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "plex-nfo.sqlite")
    plan = _plan(tmp_path)
    try:
        with engine.begin() as connection:
            _insert(connection, plan, "PREVIEWED", 1)
            _insert(connection, plan, "PREVIEWED", 1, operation_id=_OTHER_ID)
            with pytest.raises(DBAPIError, match="recent preview"):
                _insert(connection, plan, "INTENT_RECORDED", 2)
            _insert(connection, plan, "INTENT_RECORDED", 2, operation_id=_OTHER_ID)
            third = "c" * 32
            _insert(connection, plan, "PREVIEWED", 1, operation_id=third)
            with pytest.raises(DBAPIError, match="already in progress"):
                _insert(connection, plan, "INTENT_RECORDED", 2, operation_id=third)
            _insert(connection, plan, "ABORTED", 3, operation_id=_OTHER_ID)
            _insert(connection, plan, "INTENT_RECORDED", 2, operation_id=third)
    finally:
        engine.dispose()
