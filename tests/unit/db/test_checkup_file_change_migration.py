"""The check-up's derived source-change journal migrates independently."""

from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from tests.migration_head import migration_scripts

from beatneat.application.library_checkup import read_checkup_run_overview, run_checkup
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel

_REVISION = "0120_checkup_file_changes"


def test_file_change_migration_round_trip_preserves_inventory_and_journals(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    scripts = migration_scripts()
    revision = scripts.get_revision(_REVISION)
    assert revision is not None and revision.down_revision == "0119_artist_image_transactions"
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    artist_guard = text(
        "SELECT sql FROM sqlite_master WHERE name='artist_image_events_insert_guard'"
    )
    try:
        with factory.begin() as session:
            settlement_guard = session.execute(artist_guard).scalar_one()
            path = tmp_path / "Synthetic.mp3"
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(path),
                    normalized_path=str(path).casefold(),
                    filename=path.name,
                    size_bytes=100,
                    modified_time_ns=100,
                    discovered_at=datetime.now(UTC),
                    status="ok",
                )
            )
        run_checkup(factory)
        assert read_checkup_run_overview(factory).files_changed == 0
        engine.dispose()
        # 0184 extends the artist-image guard. Compare the original guard across 0120 alone.
        command.downgrade(config, _REVISION)
        with factory() as session:
            guard = session.execute(artist_guard).scalar_one()
            assert guard != settlement_guard
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        assert not inspect(engine).has_table("library_checkup_file_clock")
        assert not inspect(engine).has_table("library_checkup_changed_files")
        with factory() as session:
            assert (
                session.execute(
                    text("SELECT size_bytes FROM inventory_records WHERE id = 1")
                ).scalar_one()
                == 100
            )
            assert session.execute(artist_guard).scalar_one() == guard
        engine.dispose()
        command.upgrade(config, _REVISION)
        assert read_checkup_run_overview(factory).finished_at is None
        run_checkup(factory)
        with factory.begin() as session:
            session.execute(text("UPDATE inventory_records SET size_bytes = 101 WHERE id = 1"))
            assert session.execute(artist_guard).scalar_one() == guard
            assert session.execute(text("PRAGMA foreign_key_check")).all() == []
        assert read_checkup_run_overview(factory).files_changed == 1
        engine.dispose()
        command.upgrade(config, "head")
        with factory() as session:
            assert session.execute(artist_guard).scalar_one() == settlement_guard
            assert session.execute(text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()
