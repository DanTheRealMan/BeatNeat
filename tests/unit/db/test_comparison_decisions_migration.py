"""The earlier record of an accepted file can't be replaced, skipped, undone twice or dropped."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from tests.migration_head import HEAD_REVISION, migration_scripts
from tests.unit.db.test_v0797b_mp2_agent_match_migration import _config, _errors

from beatneat.db import sqlite_library

pytestmark = pytest.mark.migration_round_trip
_REVISION = "0202_file_comparison_decisions"
_BEFORE = "0201_conversion_settled_later"
_OLD, _NEW, _OTHER = b"o" * 32, b"n" * 32, b"x" * 32

_RECORD = (
    "INSERT OR REPLACE INTO file_comparisons(inventory_record_id,path_key,size_bytes,"
    "modified_time_ns,sha256,source,recorded_at_ns,outcome,checked_at_ns,observed_size,"
    "observed_mtime_ns,observed_sha256) VALUES (:id,:key,:size,:time,:sha,:source,:at,:outcome,"
    ":checked,:seen_size,:seen_time,:seen_sha)"
)
_DECIDE = (
    "INSERT INTO file_comparison_decisions(run_id,inventory_record_id,path,size_bytes,"
    "modified_time_ns,sha256,decided_at_ns,earlier_size_bytes,earlier_modified_time_ns,"
    "earlier_sha256,earlier_source,earlier_recorded_at_ns,earlier_audio_sha256,"
    "earlier_audio_version,earlier_audio_at_ns,earlier_outcome,earlier_checked_at_ns) VALUES "
    "(:run,:id,'song.mp3',:size,:time,:sha,:at,5,10,:old,'remembered',20,NULL,NULL,NULL,"
    ":earlier,30)"
)


def _accepted(track: int, at: int) -> dict[str, object]:
    return dict(
        id=track,
        key=bytes(32),
        size=9,
        time=40,
        sha=_NEW,
        source="accepted",
        at=at,
        outcome="accepted",
        checked=at,
        seen_size=None,
        seen_time=None,
        seen_sha=None,
    )


def _earlier(track: int) -> dict[str, object]:
    return _accepted(track, 20) | dict(
        size=5,
        time=10,
        sha=_OLD,
        source="remembered",
        outcome="saved",
        checked=30,
        seen_size=9,
        seen_time=40,
        seen_sha=_NEW,
    )


def _decision(track: int, at: int) -> dict[str, object]:
    return dict(run="a" * 32, id=track, size=9, time=40, sha=_NEW, at=at, old=_OLD, earlier="saved")


def test_a_decision_and_its_undo_are_kept_once_beside_their_records(tmp_path: Path) -> None:
    path = tmp_path / "example.sqlite"
    config = _config(path)
    assert migration_scripts().get_revision(_REVISION).down_revision == _BEFORE
    command.upgrade(config, _REVISION)
    command.downgrade(config, _BEFORE)
    with closing(sqlite_library.connect(path)) as db:
        for name in ("file_comparison_decisions", "file_comparison_undos"):
            assert not db.execute(f"PRAGMA table_info({name})").fetchall()
    command.upgrade(config, _REVISION)
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=OFF")
        # No record beside it: refused.
        with pytest.raises(_errors(), match="record it made"):
            db.execute(_DECIDE, _decision(1, 50))
        db.execute(_RECORD, _accepted(1, 50))
        for bad in (
            dict(sha=_OTHER),
            dict(size=8),
            dict(time=41),
            dict(at=51),
            dict(id=2),
            dict(run="g" * 32),
            dict(old=b"short"),
            dict(old=None),
            dict(earlier="same"),
        ):
            with pytest.raises(_errors()):
                db.execute(_DECIDE, _decision(1, 50) | bad)
        # An id of the caller's choice could replace an earlier row.
        chosen = _DECIDE.replace("(run_id", "(decision_id,run_id").replace("(:run", "(1,:run")
        with pytest.raises(_errors()):
            db.execute(chosen, _decision(1, 50))
        db.execute(_DECIDE, _decision(1, 50))
        with pytest.raises(_errors()):
            db.execute(chosen.replace("INSERT", "INSERT OR REPLACE"), _decision(1, 50))
        for change in (
            "UPDATE file_comparison_decisions SET earlier_sha256=sha256",
            "DELETE FROM file_comparison_decisions",
        ):
            with pytest.raises(_errors(), match="append-only"):
                db.execute(change)
        undo = "INSERT INTO file_comparison_undos VALUES (:decision,:undo,60)"
        values = dict(decision=1, undo="b" * 32)
        # The earlier record is not back yet, or only in part.
        with pytest.raises(_errors(), match="earlier record"):
            db.execute(undo, values)
        for part in (
            dict(at=21),
            dict(sha=_OTHER),
            dict(checked=31),
            dict(source="manifest"),
            dict(seen_sha=_OTHER),
            dict(outcome="different"),
        ):
            db.execute(_RECORD, _earlier(1) | part)
            with pytest.raises(_errors(), match="earlier record"):
                db.execute(undo, values)
        db.execute(_RECORD, _earlier(1))
        for bad in (dict(undo="short"), dict(decision=2)):
            with pytest.raises(_errors()):
                db.execute(undo, values | bad)
        db.execute(undo, values)
        for again in (undo, undo.replace("INSERT", "INSERT OR REPLACE")):
            with pytest.raises(_errors()):
                db.execute(again, values)
        for change in (
            "UPDATE file_comparison_undos SET undone_at_ns=61",
            "DELETE FROM file_comparison_undos",
        ):
            with pytest.raises(_errors(), match="append-only"):
                db.execute(change)
        # The track's record can go; the decision about it stays.
        db.execute("DELETE FROM file_comparisons")
        assert db.execute("SELECT count(*) FROM file_comparison_decisions").fetchone()[0] == 1
        # The same track can be accepted again later.
        db.execute(_RECORD, _accepted(1, 70))
        db.execute(_DECIDE, _decision(1, 70))
        assert db.execute("SELECT max(decision_id) FROM file_comparison_decisions").fetchone()[
            0
        ] == (2)
    with pytest.raises(RuntimeError, match="earlier records of accepted files"):
        command.downgrade(config, _BEFORE)


@pytest.mark.real_migrations
@pytest.mark.parametrize("start", ["0199_cover_facts_matroska_reread", _BEFORE])
def test_an_upgrade_keeps_the_rows_of_a_library_on_either_revision(
    tmp_path: Path, start: str
) -> None:
    """A library from 0.9.8, or from an early 0.9.10 that had only the first of the two steps."""

    path = tmp_path / "example.sqlite"
    config = _config(path)
    command.upgrade(config, start)
    event = (
        "INSERT INTO format_conversion_events (conversion_id, event_index, event_type, run_id, "
        "source_path, payload_document, occurred_at) VALUES "
        "(:id, :index, :state, :run, 'C:/Tape.wav', '{\"message\":\"Synthetic.\"}', '2026-12-01')"
    )
    steps = ("STARTED", "STAGED", "RECOVERY_REQUIRED")
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=OFF")
        for index, state in enumerate(steps, start=1):
            db.execute(event, dict(id="a" * 32, index=index, state=state, run="b" * 32))
        db.execute(
            "INSERT INTO inventory_records (id, path, normalized_path, filename, size_bytes, "
            "modified_time_ns, status, discovered_at, fingerprint_state, artwork_count) VALUES "
            "(1, 'C:/m/Song.flac', 'c:/m/song.flac', 'Song.flac', 9, 40, 'ok', '2026-12-01', "
            "'not_started', 0)"
        )
        db.execute(_RECORD, _accepted(1, 50))
    command.upgrade(config, "head")
    with closing(sqlite_library.connect(path)) as db, db:
        db.execute("PRAGMA foreign_keys=OFF")
        assert db.execute("SELECT version_num FROM alembic_version").fetchall() == [
            (HEAD_REVISION,)
        ]
        rows = db.execute("SELECT event_type FROM format_conversion_events ORDER BY event_index")
        assert tuple(state for (state,) in rows) == steps
        kept = db.execute(
            "SELECT inventory_record_id, sha256, recorded_at_ns FROM file_comparisons"
        )
        assert kept.fetchall() == [(1, _NEW, 50)]
        # Both steps are there: the conversion can be settled, and the decision has its Undo.
        db.execute(event, dict(id="a" * 32, index=4, state="FAILED", run="b" * 32))
        db.execute(_DECIDE, _decision(1, 50))


def test_the_migrations_have_one_head_and_no_number_twice() -> None:
    scripts = migration_scripts()
    assert scripts.get_heads() == [HEAD_REVISION]
    numbers = [script.revision[:4] for script in scripts.walk_revisions()]
    assert len(numbers) == len(set(numbers))
