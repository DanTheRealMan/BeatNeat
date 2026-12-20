"""The export's proof cannot be replaced, skipped, replayed or dropped."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0192_lyric_exports"
_BEFORE = "0191_file_comparisons"


def test_export_retains_the_review_and_current_object_until_undo(tmp_path: Path) -> None:
    path = tmp_path / "example.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        assert not db.execute("PRAGMA table_info(lyric_export_events)").fetchall()
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(path)) as db, db:
        sql = (
            "INSERT INTO lyric_export_events(operation_id,event_index,phase,occurred_at,"
            "owner_path,owner_size,owner_time,owner_hash,library_root,backup_root,"
            "stage_path,target_path,byte_count,digest,device,inode,modified_ns,rename_id)"
            " VALUES (:op,:idx,:phase,73,:song,1800,530,:source,:root,:backup,"
            ":stage,:target,:size,:digest,:device,:inode,:stamp,:rename)"
        )
        review = dict(
            op="a" * 32,
            idx=1,
            phase="INTENT_RECORDED",
            song=str(tmp_path / "Track.mp3"),
            source="b" * 64,
            root=str(tmp_path),
            backup=str(tmp_path / "Recovery"),
            stage=str(tmp_path / "Private"),
            target=str(tmp_path / "Track.txt"),
            size=61,
            digest="c" * 64,
            device=None,
            inode=None,
            stamp=None,
            rename=None,
        )
        for bad in (
            dict(idx=0),
            dict(op="g" * 32),
            dict(phase="COMMITTED"),
            dict(idx=2),
            dict(device="3"),
            dict(target=review["song"]),
            dict(size=0),
            dict(size=80_001),
            dict(digest="Z" * 64),
            dict(rename="d" * 32),
        ):
            with pytest.raises(_errors()):
                db.execute(sql, review | bad)
        db.execute(sql, review)
        with pytest.raises(_errors()):
            db.execute(sql.replace("INSERT", "INSERT OR REPLACE"), review)
        staging = review | dict(idx=2, phase="STAGING", device="9", inode="54", stamp=46)
        db.execute(sql, staging)
        prepared = staging | dict(idx=3, phase="PREPARED", stamp=48)
        for bad in (
            dict(song="wrong.mp3"),
            dict(phase="COMMITTED"),
            dict(source="d" * 64),
            dict(inode=None),
            dict(inode="0"),
            dict(backup=str(tmp_path)),
            dict(device="-1"),
            dict(stamp=-1),
            dict(digest="d" * 64),
            dict(target=str(tmp_path / "Other.txt")),
        ):
            with pytest.raises(_errors()):
                db.execute(sql, prepared | bad)
        db.execute(sql, prepared)
        committed = prepared | dict(idx=4, phase="COMMITTED")
        with pytest.raises(_errors()):
            db.execute(sql, committed | dict(inode="99"))
        db.execute(sql, committed)
        undo = committed | dict(idx=5, phase="UNDO_INTENT")
        for bad in (
            dict(phase="UNDONE"),
            dict(phase="MOVED", rename="d" * 32, target=str(tmp_path / "Moved.txt")),
            dict(phase="PREPARED"),
            dict(device="10"),
            dict(size=99),
            dict(idx=7),
        ):
            with pytest.raises(_errors()):
                db.execute(sql, undo | bad)
        db.execute(sql, undo)
        db.execute(sql, undo | dict(idx=6, phase="UNDO_PREPARED"))
        db.execute(sql, undo | dict(idx=7, phase="UNDONE"))
        with pytest.raises(_errors()):
            db.execute(sql, undo | dict(idx=8))
        for statement in (
            "DELETE FROM lyric_export_events",
            "UPDATE lyric_export_events SET device='5'",
        ):
            with pytest.raises(_errors()):
                db.execute(statement)
        assert db.execute("SELECT count(*) FROM lyric_export_events").fetchone()[0] == 7
    with pytest.raises(RuntimeError, match="lyrics"):
        command.downgrade(config, _BEFORE)


def test_stage_and_recovery_authority_only_close_the_same_entry(tmp_path: Path):
    path = tmp_path / "lyrics.sqlite"
    command.upgrade(_config(path), _REVISION)
    with closing(sqlite_library.connect(path)) as db, db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(lyric_export_events)")}
        assert "stage_path" in columns
        sql = (
            "INSERT INTO lyric_export_events(operation_id,event_index,phase,occurred_at,"
            "owner_path,owner_size,owner_time,owner_hash,library_root,backup_root,"
            "target_path,byte_count,digest,stage_path,device,inode,modified_ns)"
            " VALUES (:op,:idx,:phase,73,:song,1800,530,:source,:root,:backup,"
            ":target,8,:digest,:stage,:device,:inode,:stamp)"
        )
        first = dict(
            op="a" * 32,
            idx=1,
            phase="INTENT_RECORDED",
            song=str(tmp_path / "Song.mp3"),
            root=str(tmp_path),
            backup=str(tmp_path / "Saved"),
            source="b" * 64,
            target=str(tmp_path / "Song.txt"),
            digest="c" * 64,
            stage=str(tmp_path / "Scratch"),
            device=None,
            inode=None,
            stamp=None,
        )
        db.execute(sql, first)
        staged = first | dict(idx=2, phase="STAGING", device="4", inode="51", stamp=2)
        for bad in (dict(stage="other"), dict(phase="KEPT"), dict(inode=None)):
            with pytest.raises(_errors()):
                db.execute(sql, staged | bad)
        db.execute(sql, staged)
        prepared = staged | dict(idx=3, phase="PREPARED", stamp=4)
        for bad in (dict(inode="52"), dict(device="5"), dict(stage="other")):
            with pytest.raises(_errors()):
                db.execute(sql, prepared | bad)
        db.execute(sql, prepared)
        held = prepared | dict(idx=4, phase="RECOVERY_REQUIRED")
        db.execute(sql, held)
        kept = held | dict(idx=5, phase="KEPT")
        for bad in (dict(inode="9"), dict(phase="COMMITTED"), dict(phase="UNDONE")):
            with pytest.raises(_errors()):
                db.execute(sql, kept | bad)
        db.execute(sql, kept)
        with pytest.raises(_errors()):
            db.execute(sql, kept | dict(idx=6, phase="UNDO_INTENT"))
