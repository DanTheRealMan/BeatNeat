"""Data-migration behavior for explicit metadata inspection state."""

from importlib import resources
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from tests.migration_head import HEAD_REVISION

from beatneat.db.engine import create_database


@pytest.mark.migration_round_trip
def test_metadata_state_backfill_uses_historical_inspection_facts(tmp_path: Path) -> None:
    """Rows inspected before explicit stage columns must not remain misleadingly pending."""
    database_path = tmp_path / "inventory.sqlite3"
    engine = create_database(database_path)
    config = Config()
    config.set_main_option("script_location", str(resources.files("beatneat.db.migrations")))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0004_review_dossiers")
    with engine.begin() as connection:
        connection.execute(
            text(
                """
                insert into inventory_records (
                    path, normalized_path, filename, size_bytes, modified_time_ns, status,
                    discovered_at, inspected_at, artwork_count, metadata_state
                ) values
                    ('ok.mp3', 'ok.mp3', 'ok.mp3', 1, 1, 'ok', CURRENT_TIMESTAMP,
                     CURRENT_TIMESTAMP, 0, 'pending'),
                    ('no-id3.mp3', 'no-id3.mp3', 'no-id3.mp3', 1, 1, 'no_id3',
                     CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 0, 'pending'),
                    ('bad.mp3', 'bad.mp3', 'bad.mp3', 1, 1, 'error', CURRENT_TIMESTAMP,
                     CURRENT_TIMESTAMP, 0, 'pending'),
                    ('new.mp3', 'new.mp3', 'new.mp3', 1, 1, 'pending', CURRENT_TIMESTAMP,
                     NULL, 0, 'pending')
                """
            )
        )

    engine.dispose()

    upgraded = create_database(database_path)
    with upgraded.connect() as connection:
        states = dict(
            connection.execute(
                text("select filename, metadata_state from inventory_records order by filename")
            ).all()
        )
        revision = connection.execute(text("select version_num from alembic_version")).scalar_one()

    assert states == {
        "bad.mp3": "failed",
        "new.mp3": "pending",
        "no-id3.mp3": "read",
        "ok.mp3": "read",
    }
    assert revision == HEAD_REVISION
