"""SQL and repository guards for a confirmed choice after a sidecar conflict."""

from __future__ import annotations

import json
from time import time

import pytest
from alembic import command
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts
from tests.unit.db.test_album_cover_file_migration import (
    _INSERT,
    _KEY,
    _TARGET,
    _config,
    _plan,
    _preview,
    _proof,
)

from beatneat.db.engine import create_database, create_session_factory

_TABLE = "reviewed_sidecar_settlement_events"
_OP = "d" * 32
_PARENT = "a" * 32
_CURRENT = _proof(_TARGET, "e")
_EARLIER = _proof("/recovery/album-covers/" + _PARENT + "/original.jpg", "c")
_PLAN = {"current": _CURRENT, "earlier": _EARLIER, "attributes": 0}
_SAVED = _proof("/recovery/album-covers/" + _OP + "/saved-2.jpg", "e")
_STAGE = _proof("/library/Album/." + _OP + ".sidecar-2", "c")
_PREPARED = {"safety": _SAVED, "stage": _STAGE}
_PUBLISHED = _proof(_TARGET, "c")
_ADD = text(
    "INSERT INTO reviewed_sidecar_settlement_events "
    "(operation_id, family, parent_operation_id, parent_sequence, target_key, "
    "event_index, phase, plan_document, details_document, occurred_at) VALUES "
    "(:op, :family, :parent, :seq, :target, :idx, :phase, :plan, :details, :now)"
)


def _conflict(db):
    original = {**_preview(), "plan": json.dumps(_plan(replacing=True))}
    db.execute(_INSERT, original)
    db.execute(_INSERT, {**original, "phase": "INTENT_RECORDED", "index": 2})
    result = db.execute(_INSERT, {**original, "phase": "RECOVERY_REQUIRED", "index": 3})
    return {
        "op": _OP,
        "family": "album_cover",
        "parent": _PARENT,
        "seq": result.lastrowid,
        "target": _KEY,
        "idx": 1,
        "phase": "PREVIEWED",
        "plan": json.dumps(_PLAN),
        "details": "{}",
        "now": int(time()),
    }


def _next(preview, index, phase, **details):
    return {**preview, "idx": index, "phase": phase, "details": json.dumps(details)}


def _triggers(db):
    return dict(
        db.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger' ORDER BY name"
        ).all()
    )


def _revision():
    return next(
        item
        for item in migration_scripts().walk_revisions()
        if item.revision.endswith("_reviewed_sidecar_settlement")
    )


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_stopped_guard_replacement_resumes_without_changing_prior_receipts(tmp_path, direction):
    path = tmp_path / "test.sqlite"
    engine = create_database(path)
    config = _config(path)
    assert inspect(engine).has_table(_TABLE)
    revision = _revision()
    # Compare the interrupted revision to a clean copy of that same revision.
    # A later revision may add or replace triggers on the picture journal.
    engine.dispose()
    command.downgrade(config, revision.revision)
    with engine.connect() as db:
        updated = _triggers(db)
    engine.dispose()
    command.downgrade(config, revision.down_revision)
    with engine.begin() as db:
        old = _triggers(db)
        _conflict(db)
        rows = db.exec_driver_sql("SELECT * FROM album_cover_file_events").all()
    assert not inspect(engine).has_table(_TABLE)
    engine.dispose()
    if direction == "downgrade":
        command.upgrade(config, revision.revision)

    class PowerCut(RuntimeError):
        pass

    def stop(conn, cursor, statement, parameters, context, executemany):
        if "DROP TRIGGER" in statement.upper() and "plex_nfo_events_insert_guard" in statement:
            raise PowerCut

    with engine.connect() as connection:
        config.attributes["connection"] = connection
        event.listen(connection, "after_cursor_execute", stop)
        with pytest.raises(PowerCut):
            if direction == "upgrade":
                command.upgrade(config, revision.revision)
            else:
                command.downgrade(config, revision.down_revision)
        del config.attributes["connection"]
    engine.dispose()
    if direction == "downgrade":
        command.downgrade(config, revision.down_revision)
        with engine.connect() as db:
            assert _triggers(db) == old
        engine.dispose()
    command.upgrade(config, revision.revision)
    with engine.connect() as db:
        assert _triggers(db) == updated
        assert db.exec_driver_sql("SELECT * FROM album_cover_file_events").all() == rows
    engine.dispose()


def test_conflict_stays_locked_until_the_exact_terminal_proof(tmp_path):
    path = tmp_path / "test.sqlite"
    engine = create_database(path)
    try:
        with engine.begin() as db:
            preview = _conflict(db)
            other = {**_preview(), "operation": "b" * 32}
            db.execute(_INSERT, other)
            ordinary = {**other, "phase": "INTENT_RECORDED", "index": 2}
            for patch in (
                {"family": "artist_image"},
                {"family": "plex_nfo"},
                {"family": "remote"},
                {"parent": "b" * 32},
                {"target": "folder:other"},
                {"seq": preview["seq"] - 1},
                {"idx": 2},
                {"phase": "SETTLED"},
                {"op": _PARENT},
                {"op": _OP + "\x00ignored"},
                {"plan": "{}"},
                {"plan": json.dumps({**_PLAN, "attributes": 1})},
                {"plan": json.dumps({**_PLAN, "current": _proof("/elsewhere", "e")})},
                {"plan": json.dumps({**_PLAN, "earlier": _proof("/other", "a")})},
                {"plan": json.dumps({**_PLAN, "current": {**_CURRENT, "inode": True}})},
                {"plan": json.dumps(_PLAN)[:-1] + ',"current":null}'},
            ):
                with pytest.raises(IntegrityError):
                    db.execute(_ADD, {**preview, **patch})
            db.execute(_ADD, preview)
            for statement in (
                "DELETE FROM reviewed_sidecar_settlement_events",
                "UPDATE reviewed_sidecar_settlement_events SET phase='KEPT'",
            ):
                with pytest.raises(IntegrityError):
                    db.execute(text(statement))
            with pytest.raises(IntegrityError):
                db.execute(
                    text(_ADD.text.replace("INSERT INTO", "INSERT OR REPLACE INTO")), preview
                )
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(preview, 2, "KEPT", result=None))
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(preview, 2, "SETTLED", result=_PUBLISHED))
            intent = _next(preview, 2, "INTENT_RECORDED")
            with pytest.raises(IntegrityError):
                db.execute(_ADD, {**intent, "plan": json.dumps({**_PLAN, "current": None})})
            db.execute(_ADD, intent)
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(preview, 3, "RECOVERY_REQUIRED", kept_stage="/elsewhere"))
            with pytest.raises(IntegrityError):
                db.execute(_ADD, {**preview, "op": "f" * 32})
            for proof in (
                {},
                {"stage": _STAGE},
                {"stage": _STAGE, "safety": None},
                {"stage": None, "safety": _SAVED},
                {**_PREPARED, "safety": _proof("/recovery/safety", "a")},
                {**_PREPARED, "stage": _proof("/library/stage", "a")},
                {**_PREPARED, "stage": _PUBLISHED},
                {**_PREPARED, "stage": _proof("/elsewhere", "c")},
                {**_PREPARED, "safety": _proof("/elsewhere", "e")},
            ):
                with pytest.raises(IntegrityError):
                    db.execute(_ADD, _next(preview, 3, "PREPARED", **proof))
            seq = db.execute(_ADD, _next(preview, 3, "PREPARED", **_PREPARED)).lastrowid
            assert db.exec_driver_sql(
                "SELECT family, operation_id, event_sequence, volume FROM pending_file_recovery"
            ).all() == [("sidecar_settlement", _OP, seq, "")]
            with pytest.raises(IntegrityError):
                db.exec_driver_sql("DELETE FROM pending_file_recovery")
            with pytest.raises(IntegrityError):
                db.execute(_INSERT, ordinary)
            for wrong in (None, _CURRENT, _STAGE, {**_PUBLISHED, "inode": 10}):
                with pytest.raises(IntegrityError):
                    db.execute(_ADD, _next(preview, 4, "SETTLED", result=wrong))
            db.execute(_ADD, _next(preview, 4, "SETTLED", result=_PUBLISHED))
            assert db.exec_driver_sql("SELECT * FROM pending_file_recovery").all() == []
            with pytest.raises(IntegrityError):
                db.execute(_ADD, {**preview, "op": "f" * 32})
            db.execute(_INSERT, ordinary)
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(preview, 5, "UNDO_INTENT"))
        engine.dispose()
        with pytest.raises(RuntimeError, match="settlement"):
            command.downgrade(_config(path), _revision().down_revision)
        with engine.connect() as db:
            assert (
                db.exec_driver_sql(
                    "SELECT count(*) FROM reviewed_sidecar_settlement_events"
                ).scalar()
                == 4
            )
    finally:
        engine.dispose()


def test_a_preview_is_current_single_use_and_required_even_for_keep(tmp_path):
    engine = create_database(tmp_path / "test.sqlite")
    try:
        with engine.begin() as db:
            preview = _conflict(db)
            # An unavailable original is not proof that no original existed.
            preview["plan"] = json.dumps({**_PLAN, "earlier": None})
            db.execute(_ADD, {**preview, "now": int(time()) - 1200})
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(preview, 2, "KEPT", result=_CURRENT))
            first = {**preview, "op": "e" * 32}
            second = {**preview, "op": "f" * 32}
            db.execute(_ADD, first)
            db.execute(_ADD, second)
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(first, 2, "KEPT", result=_CURRENT))
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(second, 2, "INTENT_RECORDED"))
            db.execute(_ADD, _next(second, 2, "KEPT", result=_CURRENT))
            with pytest.raises(IntegrityError):
                db.execute(_ADD, _next(second, 3, "UNDO_INTENT"))
    finally:
        engine.dispose()


def test_repository_mirrors_sql_authority(tmp_path):
    from beatneat.application.album_cover_transactions import album_cover_store
    from beatneat.db.sidecar_settlements import SettlementStore

    engine = create_database(tmp_path / "test.sqlite")
    try:
        with engine.begin() as db:
            _conflict(db)
        factory = create_session_factory(engine)
        parent = album_cover_store(factory).transaction(_PARENT)[-1]
        store = SettlementStore(factory)
        preview = store.preview("album_cover", parent, _PLAN)
        with pytest.raises(ValueError):
            store.advance(preview, "SETTLED", {"result": _PUBLISHED})
        intent = store.advance(preview, "INTENT_RECORDED")
        with pytest.raises(ValueError):
            store.advance(preview, "KEPT", {"result": _CURRENT})
        assert store.pending() == (intent,)
        with pytest.raises(ValueError):
            store.advance(intent, "PREPARED", {"stage": _STAGE})
        staged = store.advance(
            intent,
            "PREPARED",
            {
                "safety": _proof(f"/recovery/album-covers/{intent.operation_id}/saved-2.jpg", "e"),
                "stage": _proof(f"/library/Album/.{intent.operation_id}.sidecar-2", "c"),
            },
        )
        done = store.advance(staged, "SETTLED", {"result": _PUBLISHED})
        assert not store.pending()
        undo = store.advance(done, "UNDO_INTENT")
        with pytest.raises(ValueError):
            store.advance(undo, "UNDO_PREPARED", _PREPARED)
        restored = store.advance(
            undo,
            "UNDO_PREPARED",
            {
                "safety": _proof(f"/recovery/album-covers/{intent.operation_id}/saved-5.jpg", "c"),
                "stage": _proof(f"/library/Album/.{intent.operation_id}.sidecar-5", "e"),
            },
        )
        with pytest.raises(ValueError):
            store.advance(restored, "UNDONE", {"result": _PUBLISHED})
        store.advance(restored, "UNDONE", {"result": _CURRENT})
        assert not store.pending()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "table",
    ["album_cover_file_events", "artist_image_events", "plex_nfo_events", _TABLE],
)
def test_no_rowid_or_compound_unique_key_can_replace_a_receipt(tmp_path, table):
    from tests.unit.db.test_artist_image_migration import _ARTIST
    from tests.unit.db.test_plex_music_nfo_migration import _plan as nfo_plan

    engine = create_database(tmp_path / "test.sqlite")
    try:
        with engine.begin() as db:
            preview = _conflict(db)
            if table == _TABLE:
                db.execute(_ADD, preview)
            elif table == "plex_nfo_events":
                plan = nfo_plan(tmp_path)
                db.execute(
                    text(_INSERT.text.replace("album_cover_file_events", table)),
                    {**_preview(), "key": plan.target_key, "plan": plan.serialize()},
                )
            elif table == "artist_image_events":
                document = {
                    **_plan(),
                    "kind": "folder",
                    "personal_use_confirmed": True,
                    "image": {
                        "artist_id": _ARTIST,
                        "provider": "fanarttv",
                        "license_restricted": False,
                    },
                }
                db.execute(
                    text(_INSERT.text.replace("album_cover_file_events", table)),
                    {**_preview(), "plan": json.dumps(document)},
                )
            before = db.exec_driver_sql(f"SELECT * FROM {table} ORDER BY sequence").all()
            extra = "family, parent_operation_id, parent_sequence," if table == _TABLE else ""
            for seq, op in (
                ("NULL", "operation_id"),
                ("NULL", "operation_id || char(0) || 'suffix'"),
                ("1", "'" + "f" * 32 + "'"),
                ("-1", "'" + "f" * 32 + "'"),
            ):
                with pytest.raises(IntegrityError):
                    db.exec_driver_sql(
                        f"INSERT OR REPLACE INTO {table} "
                        f"SELECT {seq}, {op}, {extra} target_key, event_index, phase, "
                        f"plan_document, details_document, occurred_at FROM {table} "
                        "WHERE event_index=1"
                    )
            assert db.exec_driver_sql(f"SELECT * FROM {table} ORDER BY sequence").all() == before
    finally:
        engine.dispose()


def test_parent_conflict_cannot_be_removed_with_replace(tmp_path):
    from tests.unit.db.test_plex_music_nfo_migration import _insert as add_nfo
    from tests.unit.db.test_plex_music_nfo_migration import _plan as nfo_plan

    engine = create_database(tmp_path / "test.sqlite")
    try:
        with engine.begin() as db:
            plan = nfo_plan(tmp_path)
            add_nfo(db, plan, "PREVIEWED", 1)
            add_nfo(db, plan, "INTENT_RECORDED", 2)
            add_nfo(db, plan, "RECOVERY_REQUIRED", 3)
            with pytest.raises(IntegrityError):
                db.exec_driver_sql(
                    "INSERT OR REPLACE INTO plex_nfo_events "
                    "SELECT 3, ?, target_key, 1, 'PREVIEWED', plan_document, '{}', occurred_at "
                    "FROM plex_nfo_events WHERE event_index=3",
                    ("f" * 32,),
                )
    finally:
        engine.dispose()
