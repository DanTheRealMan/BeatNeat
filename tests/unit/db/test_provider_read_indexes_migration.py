"""The Providers indexes leave existing answers and their uniqueness intact."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event
from sqlalchemy.exc import IntegrityError
from tests.migration_head import migration_scripts
from tests.unit.application.library_statistics_support import add_fingerprint

from beatneat.db.engine import create_database

_REVISION = "0185_provider_read_indexes"
_JOBS = "ix_provider_lookup_jobs_outcome"
_CACHE = "ix_provider_cache_entries_provider"


def _present(engine: Engine) -> set[str]:
    with engine.connect() as connection:
        return set(
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='index' AND name IN (?,?)",
                (_JOBS, _CACHE),
            ).scalars()
        )


@pytest.mark.migration_round_trip
def test_provider_indexes_survive_an_interrupted_upgrade_and_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "library.sqlite3"
    engine = create_database(path)
    scripts = migration_scripts()
    revision = scripts.get_revision(_REVISION)
    assert revision is not None and isinstance(revision.down_revision, str)
    config = Config()
    config.set_main_option("script_location", scripts.dir)
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path.as_posix()}")
    assert _present(engine) == {_JOBS, _CACHE}
    engine.dispose()
    command.downgrade(config, revision.down_revision)
    assert _present(engine) == set()

    fp = add_fingerprint(engine, "a" * 64)
    insert = (
        "INSERT INTO provider_cache_entries(provider,cache_key,payload,retrieved_at) "
        "VALUES ('lookup','same-key','{}','2026-11-01')"
    )
    with engine.begin() as connection:
        connection.exec_driver_sql(insert)
        connection.exec_driver_sql(
            "INSERT INTO provider_lookup_jobs (id, fingerprint_id, provider, lookup_kind, "
            "lookup_key, request_summary, status, attempt_count, created_at, updated_at) "
            "VALUES ('1', ?, 'lookup', 'recording', 'abc', '{}', 'queued', 1, "
            "'2026-11-01', '2026-11-01')",
            (fp,),
        )

    def interrupt(_conn, _cursor, statement, *_args):
        if "CREATE INDEX" in statement and _CACHE in statement:
            raise RuntimeError("interrupted")

    with engine.connect() as connection:
        config.attributes["connection"] = connection
        event.listen(connection, "before_cursor_execute", interrupt)
        with pytest.raises(RuntimeError, match="interrupted"):
            command.upgrade(config, _REVISION)
    del config.attributes["connection"]
    engine.dispose()
    command.upgrade(config, _REVISION)
    assert _present(engine) == {_JOBS, _CACHE}
    with engine.begin() as connection:
        assert (
            connection.exec_driver_sql("SELECT status FROM provider_lookup_jobs").scalar_one()
            == "queued"
        )
        assert (
            connection.exec_driver_sql("SELECT payload FROM provider_cache_entries").scalar_one()
            == "{}"
        )
        with pytest.raises(IntegrityError):
            connection.exec_driver_sql(insert)
    engine.dispose()
    command.downgrade(config, revision.down_revision)
    assert _present(engine) == set()
    engine.dispose()
    command.upgrade(config, _REVISION)
    assert _present(engine) == {_JOBS, _CACHE}
    engine.dispose()
