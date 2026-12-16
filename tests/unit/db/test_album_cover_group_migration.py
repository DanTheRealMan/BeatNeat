"""Group receipts survive migration and block a lossy downgrade."""

import json
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts
from tests.unit.application.test_album_cover_plan import saved_album
from tests.unit.automation.test_album_cover_groups import _more, _preview
from tests.unit.db.test_album_cover_file_migration import _INSERT, _plan
from tests.unit.db.test_album_cover_file_migration import _preview as single

from beatneat.db.engine import create_database


def _config(path: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", migration_scripts().dir)
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    return config


@pytest.mark.migration_round_trip
def test_album_picture_group_upgrade_and_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite3"
    engine = create_database(path)
    config = _config(path)
    for expected in (2, 0):
        with engine.connect() as conn:
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM sqlite_master WHERE type='table' "
                    "AND name IN ('album_cover_group_events','album_cover_group_members')"
                ).scalar_one()
                == expected
            )
            assert not conn.exec_driver_sql("PRAGMA foreign_key_check").all()
        engine.dispose()
        if expected == 2:
            command.downgrade(config, "0185_provider_read_indexes")
        else:
            command.upgrade(config, "head")
    with engine.connect() as conn:
        assert (
            conn.exec_driver_sql("SELECT count(*) FROM album_cover_group_events").scalar_one() == 0
        )
    engine.dispose()


@pytest.mark.migration_round_trip
def test_old_open_intent_retains_exact_sequence_and_pending_projection(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite3"
    engine = create_database(path)
    engine.dispose()
    config = _config(path)
    command.downgrade(config, "0185_provider_read_indexes")
    preview = single()
    with engine.begin() as conn:
        conn.execute(_INSERT, preview)
        conn.execute(_INSERT, dict(preview, index=2, phase="INTENT_RECORDED"))
        original = conn.exec_driver_sql(
            "SELECT * FROM album_cover_file_events ORDER BY sequence"
        ).all()
        pending = conn.exec_driver_sql("SELECT * FROM pending_file_recovery").all()
        assert len(pending) == 1
    engine.dispose()
    command.upgrade(config, "head")
    with engine.begin() as conn:
        # The copied table owns no foreign keys. The only new child table starts empty.
        assert not conn.exec_driver_sql("PRAGMA foreign_key_list(album_cover_file_events)").all()
        assert not conn.exec_driver_sql("SELECT 1 FROM album_cover_group_members").all()
        links = conn.exec_driver_sql("PRAGMA foreign_key_list(album_cover_group_members)").all()
        assert [tuple(row[2:5]) for row in links] == [
            ("album_cover_file_events", "head_sequence", "sequence")
        ]
        assert (
            conn.exec_driver_sql("SELECT * FROM album_cover_file_events ORDER BY sequence").all()
            == original
        )
        assert conn.exec_driver_sql("SELECT * FROM pending_file_recovery").all() == pending
        conn.execute(_INSERT, dict(preview, index=3, phase="ABORTED"))
        assert not conn.exec_driver_sql("SELECT * FROM pending_file_recovery").all()
        for name in ("folder.jpg", "thumb.jpg", "COVER.JPG", "../other.jpg"):
            plan = dict(_plan(), version=2, target=f"/library/Album/{name}")
            with pytest.raises(IntegrityError):
                conn.execute(_INSERT, dict(single(), operation="b" * 32, plan=json.dumps(plan)))
        plan = dict(_plan(), version=2, target="/library/Album/cover.jpg")
        conn.execute(_INSERT, dict(single(), operation="b" * 32, plan=json.dumps(plan)))
    engine.dispose()
    with pytest.raises(RuntimeError, match="picture evidence"):
        command.downgrade(config, "0185_provider_read_indexes")


@pytest.mark.migration_round_trip
def test_even_a_group_preview_requires_the_new_schema(tmp_path: Path) -> None:
    service, track, device, _ = saved_album(tmp_path)
    try:
        _preview(service, device, _more(service, track))
        config = _config(service.paths.database_path)
    finally:
        service.close()
    with pytest.raises(RuntimeError, match="album cover group"):
        command.downgrade(config, "0185_provider_read_indexes")
