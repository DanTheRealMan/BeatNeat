"""A restored playlist may be the result of an earlier export."""

import os
from pathlib import Path

import pytest

from beatneat.application import plex_nfo_transactions as sidecars
from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_recipe_files import PlaylistFilePlan, PlaylistFileTransactions
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.plex_nfo_repository import PlexNfoEvent

OLD = b"#EXTM3U\nFirst.mp3\n"
ONE = b"#EXTM3U\nOther.mp3\n"
TWO = b"#EXTM3U\nThird.mp3\n"


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "inventory.sqlite3"))


def export(
    files: PlaylistFileTransactions, path: Path, data: bytes
) -> tuple[PlaylistFilePlan, PlexNfoEvent]:
    plan = files.plan(
        "a" * 32,
        "b" * 64,
        path,
        path.parent,
        path.parent / "Recovery",
        data,
        purpose="export",
        playlist="file",
        copy_name=path.name,
    )
    preview = files.preview(plan, replace_existing=True)
    return plan, files.execute(plan, preview.operation_id, data=data)


class Stop(BaseException):
    pass


@pytest.mark.parametrize("stop", ["none", "UNDO_INTENT", "UNDO_PREPARED"])
def test_undo_two_exports(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    plan, first = export(files, target, ONE)
    _, second = export(files, target, TWO)
    assert files.undo(second.operation_id).phase == "UNDONE"
    assert target.read_bytes() == ONE
    assert files.committed_plan(first.operation_id) == plan
    assert plan.current_target() != sidecars._published(
        files.store.transaction(first.operation_id), plan
    )
    if stop != "none":
        advance = files.store.advance

        def interrupt(*args: object, **kwargs: object) -> PlexNfoEvent:
            event = advance(*args, **kwargs)
            if event.phase == stop:
                raise Stop
            return event

        with monkeypatch.context() as patch, pytest.raises(Stop):
            patch.setattr(files.store, "advance", interrupt)
            files.undo(first.operation_id)
        files = PlaylistFileTransactions(factory)
        assert files.recover_pending() == 1
        assert files.store.transaction(first.operation_id)[-1].phase == "UNDO_ABORTED"
        assert target.read_bytes() == ONE
    assert files.undo(first.operation_id).phase == "UNDONE"
    assert target.read_bytes() == OLD


def test_undo_two_exports_when_the_file_number_comes_back(
    factory: SessionFactory, tmp_path: Path
) -> None:
    """Linux gives the number of a removed file to a new one. Then the restored playlist has the
    number of the first export and another time."""
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    plan, first = export(files, target, ONE)
    written = sidecars._published(files.store.transaction(first.operation_id), plan)
    os.utime(target, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    now = plan.current_target()
    assert now is not None and now != written and now.inode == written.inode
    assert files.undo(first.operation_id).phase == "UNDONE"
    assert target.read_bytes() == OLD


def test_undo_refuses_other_bytes_and_rechecks_the_restored_file(
    factory: SessionFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    _, first = export(files, target, ONE)
    _, second = export(files, target, TWO)
    with pytest.raises(CompanionFileError, match="changed after the write"):
        files.undo(first.operation_id)
    assert target.read_bytes() == TWO
    files.undo(second.operation_id)
    replacement = tmp_path / "other.m3u"
    replacement.write_bytes(TWO)
    monkeypatch.setattr(files, "_before_target_change", lambda: replacement.replace(target))
    with pytest.raises(CompanionFileError):
        files.undo(first.operation_id)
    assert target.read_bytes() == TWO
