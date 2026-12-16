"""The exclusion ledger survives upgrades and refuses to discard saved decisions."""

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.duplicate_exclusion_repository import DuplicateExclusionStore, ExcludedCopy
from beatneat.db.engine import create_database, create_session_factory


def test_duplicate_exclusions_round_trip_and_refuse_discard(tmp_path: Path) -> None:
    database = tmp_path / "inventory.sqlite3"
    engine = create_database(database)
    factory = create_session_factory(engine)
    store = DuplicateExclusionStore(factory)
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database.as_posix()}")
    previous = "0116_tag_editor_authority"
    revision = "0117_duplicate_exclusions"
    try:
        engine.dispose()
        command.downgrade(config, previous)
        assert not sa.inspect(engine).has_table("duplicate_exclusions")
        engine.dispose()
        command.upgrade(config, revision)
        pair, created = store.remember(
            ExcludedCopy(str(tmp_path / "First.mp3"), 20, "a" * 64, record_id=12),
            ExcludedCopy(str(tmp_path / "Second.mp3"), 25, "b" * 64),
        )
        assert created
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.execute(sa.text("UPDATE duplicate_exclusions SET first_sha256 = 'bad'"))
        with pytest.raises(IntegrityError), factory.begin() as session:
            session.execute(sa.text("UPDATE duplicate_exclusions SET second_record_id = 12"))
        engine.dispose()
        with pytest.raises(RuntimeError, match="discard saved duplicate exclusions"):
            command.downgrade(config, previous)
        assert store.listing(limit=10, offset=0) == ((pair,), 1)
        assert store.forget(pair.id)
        engine.dispose()
        command.downgrade(config, previous)
        command.upgrade(config, revision)
        assert store.listing(limit=10, offset=0) == ((), 0)
        with factory() as session:
            assert session.execute(sa.text("PRAGMA foreign_key_check")).all() == []
    finally:
        engine.dispose()
