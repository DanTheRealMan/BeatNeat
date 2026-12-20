"""Sorted Saved Views and their optional custom projection generation."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import insert
from sqlalchemy.engine import Connection
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import InventoryRecordModel

_INDEXES = {
    "ix_inventory_saved_view_title",
    "ix_inventory_saved_view_artist",
    "ix_inventory_saved_view_album",
}
_TARGET = "0129_saved_view_indexes"


def _indexes(connection: Connection) -> set[str]:
    return set(
        connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND name LIKE 'ix_inventory_saved_view_%'"
        ).scalars()
    )


def _generation(connection: Connection) -> int:
    return int(
        connection.exec_driver_sql(
            "SELECT generation FROM saved_view_custom_generation"
        ).scalar_one()
    )


def test_saved_view_indexes_and_projection_generation_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "saved-view-indexes.sqlite3"
    engine = create_database(path)
    scripts = migration_scripts()
    config = Config()
    config.set_main_option("script_location", str(scripts.dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    try:
        # 0.8.60: later revisions follow 0129; this one is checked wherever it sits in the chain.
        revision = scripts.get_revision(_TARGET)
        assert revision is not None and isinstance(revision.down_revision, str)
        with engine.begin() as connection:
            assert _indexes(connection) == _INDEXES
            assert _generation(connection) == 0
            track = tmp_path / "Track.mp3"
            normalized = normalize_path(track)
            record_id = connection.execute(
                insert(InventoryRecordModel)
                .values(
                    path=str(track),
                    normalized_path=normalized,
                    filename="Track.mp3",
                    size_bytes=1,
                    modified_time_ns=2,
                    status="ok",
                    discovered_at=datetime(2026, 11, 1, tzinfo=UTC),
                )
                .returning(InventoryRecordModel.id)
            ).scalar_one()
            connection.exec_driver_sql(
                "INSERT INTO inventory_custom_tag_values VALUES (?, ?, 1, 2, '{}')",
                (record_id, normalized),
            )
            assert _generation(connection) == 1
            connection.exec_driver_sql(
                "UPDATE inventory_custom_tag_values SET document = document "
                "WHERE inventory_record_id = ?",
                (record_id,),
            )
            assert _generation(connection) == 1
            value = '{"Studio":["Main"]}'
            connection.exec_driver_sql(
                "UPDATE inventory_custom_tag_values SET document = ? WHERE inventory_record_id = ?",
                (value, record_id),
            )
            assert _generation(connection) == 2
        engine.dispose()
        command.downgrade(config, revision.down_revision)
        with engine.connect() as connection:
            assert not _indexes(connection)
            assert (
                connection.exec_driver_sql(
                    "SELECT document FROM inventory_custom_tag_values"
                ).scalar_one()
                == value
            )
        engine.dispose()
        command.upgrade(config, _TARGET)
        with engine.begin() as connection:
            assert _indexes(connection) == _INDEXES
            assert _generation(connection) == 0
            assert (
                connection.exec_driver_sql(
                    "SELECT document FROM inventory_custom_tag_values"
                ).scalar_one()
                == value
            )
            connection.exec_driver_sql(
                "DELETE FROM inventory_custom_tag_values WHERE inventory_record_id = ?",
                (record_id,),
            )
            assert _generation(connection) == 1
    finally:
        engine.dispose()
