"""The comparison is evidence, never authority to change a file."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library
from beatneat.db.engine import register_sqlite_validation_functions

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0191_file_comparisons"
_BEFORE = "0190_m3u_previews"


def test_one_baseline_per_file_and_no_loss_on_downgrade(tmp_path: Path) -> None:
    path = tmp_path / "synthetic.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        assert not db.execute("PRAGMA table_info(file_comparisons)").fetchall()
        assert not db.execute("PRAGMA table_info(file_comparison_retries)").fetchall()
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        run = "a" * 32
        retry = (
            "INSERT INTO file_comparison_retries(run_id,page,inventory_record_id,cause)"
            " VALUES (?,?,?,?)"
        )
        assert db.execute("PRAGMA table_info(file_comparison_retries)").fetchall()
        with pytest.raises(_errors()):
            db.execute(retry, (run, 0, 1, "missing"))
        date = "2026-12-15 14:00:00"
        db.execute(
            "INSERT INTO operation_runs(run_id,operation,status,transport,arguments_document,"
            "progress_document,segments_document,segment,item_count,submitted_at,updated_at)"
            " VALUES (?, 'library.changed_files.run','running','test','{}','{}','[]',1,0,?,?)",
            (run, date, date),
        )
        for row in ((-1, 1, "missing"), (0, 0, "missing"), (0, 1, "accepted")):
            with pytest.raises(_errors()):
                db.execute(retry, (run, *row))
        db.execute(retry, (run, 0, 1, "missing"))
        with pytest.raises(_errors()):
            db.execute(retry, (run, 0, 1, "unstable"))
        db.execute("UPDATE operation_runs SET status='completed',finished_at=?", (date,))
    with pytest.raises(RuntimeError, match="retry"):
        command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM operation_runs WHERE run_id=?", (run,))
        assert not db.execute("SELECT 1 FROM file_comparison_retries").fetchall()
        db.execute(
            "INSERT INTO inventory_records (id,path,normalized_path,filename,size_bytes,"
            "modified_time_ns,status,discovered_at,artwork_count) VALUES "
            "(1,'song.mp3','song.mp3','song.mp3',7,12,'ok','2026-12-02 00:00:00.000000',0)"
        )
        sql = (
            "INSERT INTO file_comparisons(inventory_record_id,path_key,size_bytes,"
            "modified_time_ns,sha256,source,recorded_at_ns,outcome,checked_at_ns)"
            " VALUES (:id,:path,:size,:mtime,:digest,:source,:stamp,:outcome,23)"
        )
        good = dict(
            id=1,
            path=bytes(32),
            size=7,
            mtime=12,
            digest=b"x" * 32,
            source="remembered",
            stamp=22,
            outcome="remembered",
        )
        for change in (
            dict(id=2),
            dict(path=bytes(31)),
            dict(size=-1),
            dict(mtime=None),
            dict(digest=bytes(31)),
            dict(digest="x" * 32),
            dict(source="other"),
            dict(stamp=None),
            dict(stamp=0),
            dict(outcome="saved"),
            dict(outcome="audio_same"),
            dict(outcome="sound"),
            dict(outcome="uncovered"),
            dict(outcome="conflict"),
            dict(outcome="same", size=None, mtime=None, digest=None, source=None, stamp=None),
            dict(outcome="written"),
            dict(outcome="accepted"),
            dict(outcome="broken"),
        ):
            with pytest.raises(_errors()):
                db.execute(sql, {**good, **change})
        db.execute(sql, good)
        with pytest.raises(_errors()):
            db.execute(sql, good)
        with pytest.raises(_errors()):
            db.execute("UPDATE file_comparisons SET audio_sha256=zeroblob(32)")
        with pytest.raises(_errors()):
            db.execute("UPDATE file_comparisons SET observed_sha256=zeroblob(32)")
        db.execute(
            "UPDATE file_comparisons SET audio_sha256=zeroblob(32),audio_version=1,audio_at_ns=23"
        )
        with pytest.raises(_errors()):
            db.execute("UPDATE file_comparisons SET last_problem='unstable'")
        for invalid in (
            "tags",
            "sound_saved",
            "sound_lost",
            "sound_uncertain",
            "different",
            "conflict",
        ):
            with pytest.raises(_errors()):
                db.execute("UPDATE file_comparisons SET outcome=?", (invalid,))
        with pytest.raises(_errors()):
            db.execute(
                "UPDATE file_comparisons SET outcome='saved',observed_size=size_bytes,"
                "observed_mtime_ns=modified_time_ns,observed_sha256=zeroblob(32)"
            )
        with pytest.raises(_errors()):
            db.execute(
                "UPDATE file_comparisons SET outcome='sound_uncertain',observed_size=size_bytes,"
                "observed_mtime_ns=modified_time_ns+1,observed_sha256=zeroblob(32)"
            )
        db.execute(
            "UPDATE file_comparisons SET outcome='sound_lost',observed_size=size_bytes,"
            "observed_mtime_ns=modified_time_ns+1,observed_sha256=zeroblob(32)"
        )
        with pytest.raises(_errors()):
            db.execute(
                "UPDATE file_comparisons SET audio_sha256=NULL,audio_version=NULL,audio_at_ns=NULL"
            )
    with pytest.raises(RuntimeError, match="remembered"):
        command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        register_sqlite_validation_functions(db)
        db.execute("DELETE FROM inventory_records WHERE id=1")
        assert not db.execute("SELECT 1 FROM file_comparisons").fetchall()
    command.downgrade(config, _BEFORE)
    command.upgrade(config, _REVISION)
