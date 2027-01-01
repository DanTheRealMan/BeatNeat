"""A list is a hint. Only a fresh check of the bytes can allow Undo."""

import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0912_sidecar_undo import OLD, ONE, TWO, export

from beatneat.application import plex_nfo_transactions as sidecars
from beatneat.application import volume_reachability
from beatneat.application.activity_feed import read_activity
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_file_writer import playlist_file_change
from beatneat.application.playlist_recipe_files import PlaylistFileTransactions
from beatneat.application.program_activity import ProgramChange
from beatneat.db.engine import create_database, create_session_factory
from beatneat.ui.program_words import program_words


def test_history_reuses_only_the_same_checked_copy_and_undo_always_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = PlaylistFileTransactions(
        create_session_factory(create_database(tmp_path / "db.sqlite3"))
    )
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    plan, change = export(files, target, ONE)
    copy = plan.backup_path(change.operation_id, "original")
    stream = sidecars.stream_sidecar
    checked = []

    def count(path: Path, **kwargs: object):
        if path == copy:
            checked.append(path)
        return stream(path, **kwargs)

    monkeypatch.setattr(sidecars, "stream_sidecar", count)

    def offered() -> bool:
        row = playlist_file_change(change)
        assert row is not None
        return "undo" in row.choices

    assert offered() and checked == [copy]
    assert offered() and checked == [copy]
    when = copy.stat().st_mtime_ns
    copy.write_bytes(TWO)
    os.utime(copy, ns=(when, when))
    with pytest.raises(CompanionFileError, match="recovery copy"):
        files.undo(change.operation_id)
    assert checked == [copy, copy] and target.read_bytes() == ONE

    # Even a replacement that kept the size and time has a different file ID.
    other = tmp_path / "other.m3u"
    other.write_bytes(TWO)
    os.utime(other, ns=(when, when))
    other.replace(copy)
    assert not offered()
    copy.write_bytes(OLD)
    assert offered()
    copy.write_bytes(TWO)
    os.utime(copy, ns=(when, when + 10_000_000_000))
    assert not offered()
    copy.unlink()
    assert not offered()


def test_activity_rechecks_a_missing_copy_even_without_a_new_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    plan, change = export(files, target, ONE)
    copy = plan.backup_path(change.operation_id, "original")

    def no_hash(*args: object, **kwargs: object) -> None:
        pytest.fail("Activity must not hash a recovery copy")

    monkeypatch.setattr(sidecars, "stream_sidecar", no_hash)
    [ready] = read_activity(factory).entries
    assert ready.undo_operation_id == change.operation_id
    away = copy.rename(tmp_path / "away.m3u")
    [missing] = read_activity(factory).entries
    assert missing.undo_operation_id is None
    assert "recovery copy" in missing.detail
    assert isinstance(missing.description, ProgramChange)
    assert program_words(missing.description)[1] == missing.detail
    copy.write_bytes(b"x")
    [short] = read_activity(factory).entries
    assert short.undo_operation_id is None
    away.replace(copy)
    [back] = read_activity(factory).entries
    assert back.undo_operation_id == change.operation_id


def test_activity_asks_a_drive_that_is_away_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A share that is away can keep each look waiting for many seconds."""
    factory = create_session_factory(create_database(tmp_path / "db.sqlite3"))
    files = PlaylistFileTransactions(factory)
    for name in ("One.m3u", "Two.m3u", "Three.m3u"):
        (tmp_path / name).write_bytes(OLD)
        export(files, tmp_path / name, ONE)
    asked: list[Path] = []
    answers = False

    def drive(root: Path, **_kwargs: object) -> bool:
        asked.append(root)
        return answers

    lstat, looked = Path.lstat, list[Path]()

    def look(path: Path) -> os.stat_result:
        looked.append(path)
        return lstat(path)

    monkeypatch.setattr(volume_reachability, "volume_answers", drive)
    monkeypatch.setattr(Path, "lstat", look)
    away = read_activity(factory).entries
    assert len(away) == 3 and len(asked) == 1
    assert not [path for path in looked if "Recovery" in path.parts]
    assert all(row.undo_operation_id is None and "recovery copy" in row.detail for row in away)
    answers = True
    assert all(row.undo_operation_id for row in read_activity(factory).entries)
    assert len(asked) == 2
