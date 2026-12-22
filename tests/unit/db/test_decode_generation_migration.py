"""An upgrade keeps existing evidence and starts a separate sequence for each writer."""

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import data_generations, sqlite_library
from beatneat.db.engine import create_database, create_session_factory

_BEFORE = "0196_navidrome_album_moves"
_REVISION = "0197_decode_generation"


@pytest.mark.migration_round_trip
@pytest.mark.real_migrations
def test_existing_measurements_and_comparisons_survive_both_directions(tmp_path: Path) -> None:
    path = tmp_path / "checks.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute(
            "INSERT INTO inventory_records (id,path,normalized_path,filename,size_bytes,"
            "modified_time_ns,status,discovered_at,artwork_count) VALUES "
            "(1,'song.mp3','song.mp3','song.mp3',7,12,'ok','2026-12-02 00:00:00.000000',0)"
        )
        db.execute(
            "INSERT INTO file_comparisons (inventory_record_id,path_key,size_bytes,"
            "modified_time_ns,sha256,source,recorded_at_ns,outcome,checked_at_ns) "
            "VALUES (1,zeroblob(32),7,12,zeroblob(32),'remembered',22,'remembered',23)"
        )
        db.execute(
            "INSERT INTO decode_verifications (normalized_path,path,size_bytes,modified_time_ns,"
            "verify_version,status,rules,header_wrong,measurement_document,findings_document,"
            "verified_at) VALUES ('song.mp3','song.mp3',7,12,'v1','verified','standard',0,"
            "'{}','[]','2026-12-02T00:00:00+00:00')"
        )
        counters = dict(db.execute("SELECT name, generation FROM data_generations"))

    for revision in (_REVISION, _BEFORE, _REVISION):
        if revision == _REVISION:
            command.upgrade(config, revision)
        else:
            command.downgrade(config, revision)
        with closing(sqlite_library.connect(path)) as db, db:
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            assert db.execute("SELECT status, rules FROM decode_verifications").fetchall() == [
                ("verified", "standard")
            ]
            assert db.execute("SELECT sha256, checked_at_ns FROM file_comparisons").fetchall() == [
                (bytes(32), 23)
            ]
            extra = {"decode_full_saves": 0, "comparison_saves": 0} if revision == _REVISION else {}
            assert (
                dict(db.execute("SELECT name, generation FROM data_generations"))
                == counters | extra
            )
            for table in ("decode_verifications", "file_comparisons"):
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                assert ("generation" in columns) == bool(extra)
                if extra:
                    assert db.execute(f"SELECT generation FROM {table}").fetchall() == [(0,)]
                    for invalid in (None, -1, 1.5, "bad"):
                        with pytest.raises(_errors()):
                            db.execute(f"UPDATE {table} SET generation=?", (invalid,))
                    db.execute(f"UPDATE {table} SET generation=5")


def test_writer_generations_are_transactional_and_do_not_wrap(tmp_path: Path) -> None:
    engine = create_database(tmp_path / "counters.sqlite")
    try:
        factory = create_session_factory(engine)
        with factory() as session:
            assert data_generations.next_generation(session, "decode_full_saves") == 1
            session.rollback()
        with factory.begin() as session:
            assert data_generations.next_generation(session, "decode_full_saves") == 1
            assert data_generations.next_generation(session, "comparison_saves") == 1
        with factory.begin() as session:
            assert data_generations.next_generation(session, "decode_full_saves") == 2
            for invalid in (2**63 - 1, 1.5, "bad"):
                session.execute(
                    text("UPDATE data_generations SET generation=:n WHERE name='comparison_saves'"),
                    {"n": invalid},
                )
                with pytest.raises(RuntimeError):
                    data_generations.next_generation(session, "comparison_saves")
            session.execute(text("DELETE FROM data_generations WHERE name='comparison_saves'"))
            with pytest.raises(RuntimeError):
                data_generations.next_generation(session, "comparison_saves")
    finally:
        engine.dispose()
