"""Exercise the packaged tempo/key checkpoint migration and its retention boundary."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts

from beatneat.db.engine import create_database
from beatneat.db.operation_run_repository import OperationRunRepository, utc_now

_PREVIOUS = "0112_cover_companion_copies"
_REVISION = "0113_tempo_key_batches"
_RUN = "a" * 32


@pytest.mark.migration_round_trip
def test_batch_checkpoints_follow_the_packaged_migration_and_run_retention(tmp_path: Path) -> None:
    path = tmp_path / "tempo-key.sqlite"
    config = Config()
    config.set_main_option("script_location", str(migration_scripts().dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    engine = create_database(path)

    def tables() -> set[str]:
        with engine.connect() as connection:
            return set(
                connection.scalars(
                    text("SELECT name FROM sqlite_schema WHERE name LIKE 'tempo_key_batch%'")
                )
            )

    try:
        assert tables() == {"tempo_key_batches", "tempo_key_batch_tracks"}
        with engine.begin() as connection:
            with pytest.raises(IntegrityError, match="FOREIGN KEY"):
                connection.execute(text("INSERT INTO tempo_key_batches VALUES ('missing', 0, 0)"))
            runs = OperationRunRepository(connection)
            runs.insert(
                run_id=_RUN,
                operation="library.tempo_key.batch.measure",
                lane=None,
                status="running",
                transport="test",
                arguments={},
                items=[],
                owner=None,
                owner_process_id=None,
            )
            connection.execute(
                text("INSERT INTO tempo_key_batches VALUES (:run, 2, 1)"), {"run": _RUN}
            )
            connection.execute(
                text(
                    "INSERT INTO tempo_key_batch_tracks VALUES "
                    "(:run, 1, 42, 'track.mp3', 'track.mp3', 44, 123, null, null, 0)"
                ),
                {"run": _RUN},
            )
            with pytest.raises(IntegrityError, match="CHECK constraint"):
                connection.execute(
                    text(
                        "UPDATE tempo_key_batch_tracks SET has_suggestion = 1 WHERE run_id = :run"
                    ),
                    {"run": _RUN},
                )
            stamp = utc_now()
            runs.update(_RUN, now=stamp, status="completed", finished_at=stamp)
            assert runs.prune_finished(finished_before="2999-01-01T00:00:00+00:00") == 1
            assert connection.scalar(text("SELECT count(*) FROM tempo_key_batches")) == 0
            assert connection.scalar(text("SELECT count(*) FROM tempo_key_batch_tracks")) == 0
        command.downgrade(config, _PREVIOUS)
        assert tables() == set()
        command.upgrade(config, _REVISION)
        assert tables() == {"tempo_key_batches", "tempo_key_batch_tracks"}
    finally:
        engine.dispose()
