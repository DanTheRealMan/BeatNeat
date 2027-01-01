"""Only a temporary file identified by a finished playlist change can be retired."""

import os
from pathlib import Path

import pytest
from tests.unit.application.test_v0912_sidecar_undo import OLD, ONE, TWO, Stop, export

from beatneat.application import plex_nfo_transactions as sidecars
from beatneat.application import recovery_availability as availability
from beatneat.application import volume_reachability
from beatneat.application.playlist_recipe_files import PlaylistFilePlan, PlaylistFileTransactions
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.plex_nfo_repository import PlexNfoEvent


def test_even_identical_bytes_without_a_record_of_the_file_are_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)

    def stop(*args: object, **kwargs: object) -> None:
        raise Stop

    with monkeypatch.context() as patch, pytest.raises(Stop):
        patch.setattr(sidecars, "_copy_exact", stop)
        export(files, target, ONE)
    [intent] = files.store.pending()
    assert intent.phase == "INTENT_RECORDED"
    plan = PlaylistFilePlan.deserialize(intent.plan_document)
    other = sidecars._stage_path(plan, intent.operation_id, "stage")
    other.write_bytes(ONE)
    files.recover_pending()
    files.recover_pending()
    end = files.store.transaction(intent.operation_id)[-1]
    assert end.phase == "ABORTED" and not end.details
    assert other.read_bytes() == ONE and target.read_bytes() == OLD


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize(
    "state", ["ours", "busy", "other bytes", "other file", "other name", "no copy"]
)
def test_recover_only_the_exact_leftover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, undo: bool, state: str
) -> None:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    files = PlaylistFileTransactions(factory)
    target = tmp_path / "Songs.m3u"
    target.write_bytes(OLD)
    if undo:
        _, first = export(files, target, ONE)
    advance = files.store.advance
    prepared: list[PlexNfoEvent] = []

    def interrupt(*args: object, **kwargs: object) -> PlexNfoEvent:
        event = advance(*args, **kwargs)
        if event.phase in {"PREPARED", "UNDO_PREPARED"}:
            prepared.append(event)
            raise Stop
        return event

    with monkeypatch.context() as patch, pytest.raises(Stop):
        patch.setattr(files.store, "advance", interrupt)
        if undo:
            files.undo(first.operation_id)
        else:
            export(files, target, ONE)

    [event] = prepared
    plan = PlaylistFilePlan.deserialize(event.plan_document)
    path = (
        sidecars._undo_stage_path(plan, event)
        if undo
        else sidecars._stage_path(plan, event.operation_id, "stage")
    )
    data = path.read_bytes()
    assert data == (OLD if undo else ONE)
    # The change ended before it replaced the target. Only its working file remains.
    phase = "UNDO_ABORTED" if undo else "ABORTED"
    if state == "busy":
        # A sharing violation on the work file must not make a proven playlist need repair.
        def locked(*args: object, **kwargs: object) -> None:
            raise PermissionError("busy")

        with monkeypatch.context() as patch:
            patch.setattr(sidecars, "_remove_verified_source", locked)
            files.recover_pending()
        end = files.store.transaction(event.operation_id)[-1]
        assert end.phase == phase and path.read_bytes() == data
    else:
        end = advance(event, phase)
    when = path.stat().st_mtime_ns
    if state == "other bytes":
        path.write_bytes(TWO)
        os.utime(path, ns=(when, when))
    if state == "other file":
        other = tmp_path / "other"
        other.write_bytes(data)
        os.utime(other, ns=(when, when))
        other.replace(path)
    if state == "other name":
        path = path.rename(path.with_name(path.name.replace(event.operation_id, "e" * 32)))
    if state == "no copy":
        plan.backup_path(event.operation_id, "original").unlink()
    for _ in range(2):
        assert PlaylistFileTransactions(factory).recover_pending() == 0
        assert files.store.transaction(event.operation_id)[-1] == end
        assert target.read_bytes() == (ONE if undo else OLD)
        if state in {"ours", "busy"}:
            assert not path.exists()
        else:
            assert path.read_bytes() == (TWO if state == "other bytes" else data)


def test_a_start_asks_a_drive_once_before_it_looks_for_leftovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every finished entry is looked at on every start. A share that is away must not keep the
    start waiting for each of them."""
    files = PlaylistFileTransactions(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    lists = tmp_path / "Lists"
    lists.mkdir()
    advance = files.store.advance

    def stop(*args: object, **kwargs: object) -> PlexNfoEvent:
        event = advance(*args, **kwargs)
        if event.phase == "PREPARED":
            raise Stop
        return event

    def locked(*args: object, **kwargs: object) -> None:
        raise PermissionError("busy")

    for name in ("One.m3u", "Two.m3u"):
        (lists / name).write_bytes(OLD)
        with monkeypatch.context() as patch, pytest.raises(Stop):
            patch.setattr(files.store, "advance", stop)
            export(files, lists / name, ONE)
    with monkeypatch.context() as patch:
        patch.setattr(sidecars, "_remove_verified_source", locked)
        files.recover_pending()
    left = [path for path in lists.iterdir() if path.name.startswith(".")]
    assert len(left) == 2

    asked: list[Path] = []

    def away(root: Path, **_kwargs: object) -> bool:
        asked.append(root)
        return False

    lstat, looked = Path.lstat, list[Path]()

    def look(path: Path) -> os.stat_result:
        looked.append(path)
        return lstat(path)

    with monkeypatch.context() as patch, availability.recovery_run():
        patch.setattr(volume_reachability, "volume_answers", away)
        patch.setattr(Path, "lstat", look)
        files.recover_pending()
    assert len(asked) == 1 and not [path for path in looked if path in left]
    assert all(path.exists() for path in left)
    files.recover_pending()
    assert not any(path.exists() for path in left)


@pytest.mark.parametrize("state", ["ours", "busy", "other bytes"])
def test_a_stopped_new_playlist_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    """There was no file before, so there is none beside the leftover either."""
    files = PlaylistFileTransactions(
        create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    )
    lists = tmp_path / "Lists"
    lists.mkdir()
    target = lists / "Songs.m3u"

    def stop(*args: object, **kwargs: object) -> None:
        raise Stop

    def locked(*args: object, **kwargs: object) -> None:
        raise PermissionError("busy")

    plan = files.plan(
        "a" * 32,
        "b" * 64,
        target,
        lists,
        tmp_path / "Recovery",
        ONE,
        purpose="new",
        playlist="file",
        copy_name=target.name,
    )
    preview = files.preview(plan, replace_existing=False)
    with monkeypatch.context() as patch, pytest.raises(Stop):
        patch.setattr(sidecars, "_publish_without_replace", stop)
        files.execute(plan, preview.operation_id, data=ONE)
    [left] = lists.iterdir()
    if state == "busy":
        with monkeypatch.context() as patch:
            patch.setattr(sidecars, "_remove_verified_source", locked)
            files.recover_pending()
        assert left.read_bytes() == ONE
    if state == "other bytes":
        left.write_bytes(TWO)
    files.recover_pending()
    assert not target.exists()
    assert left.exists() == (state == "other bytes")
    assert not files.store.pending()
