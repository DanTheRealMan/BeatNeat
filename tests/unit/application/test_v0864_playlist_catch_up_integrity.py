"""0.8.64 review fixes (T1014c): catch-up and its Undo act only on exact, proven objects.

The review's red cases, kept as regression tests:

* Undo carries the exact object it approved into the replacement: a playlist saved again after
  the check, even with the same bytes, is kept and the Undo stops.
* Each try stages under its own names, recorded before the files are made; a try that stopped
  after staging is retried without "File exists", and its stages are removed.
* A playlist an Undo already put back and that someone then removed is not made again.
* One catch-up or Undo at a time, across processes: the whole Apply or Undo holds the writer
  lease, and the receipt is read again from disk before each change of it.
* A playlist whose new file can't be confirmed after the change (a share that changes file IDs
  when a file is renamed) is caught up, and says that its Undo isn't available.
* Activity finds each receipt the way Undo does: an Undo that only needs its final mark, a
  catch-up past the receipt list's limit, and one whose recovery folder setting changed.
* Leave unchanged ends with a later move even when the playlist stays the same; Preview All
  shares one edit and read limit; entries kept for a later save are checked again first.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.application.test_v0864_playlist_catch_up import _World

from beatneat.application import playlist_catch_up as catch_up
from beatneat.application import playlist_file_transactions as swaps
from beatneat.application import playlist_file_updates as updates
from beatneat.application import playlist_index as index_module
from beatneat.application.activity_feed import read_activity
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import AppSettingModel, InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import ScanRoot

OLD = b"../Artist/Album/Old Song.mp3\n"
NEW = b"../Artist/Album/New Song.mp3\n"
UNDO = "library.playlists.catch_up.undo"


class Interrupted(BaseException):
    """The process stops at a completed call (nothing after it runs)."""


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    index_module.forget_playlist_indexes()
    item = _World(tmp_path)
    try:
        yield item
    finally:
        index_module.forget_playlist_indexes()
        item.factory.kw["bind"].dispose()


def _pending(world: _World, *names: str) -> tuple[catch_up.CatchUpPlan, list[Path]]:
    world.check()
    world.move()
    paths = [world.lists / name for name in names]
    for path in paths:
        path.write_bytes(OLD)
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    assert plan.confirmation_id and len(plan.edits) == len(paths)
    return plan, paths


def _apply(world: _World, *names: str) -> tuple[str, list[Path]]:
    plan, files = _pending(world, *names)
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    assert result.changed == tuple(files)
    return result.operation_id, files


def _operation_id(world: _World) -> str:
    (operation_id,) = {
        event.operation_id
        for event in WorkflowActivityEventStore(world.factory).list_recent(limit=10)
        if event.source_path == catch_up.CATCH_UP_TITLE
    }
    return operation_id


def _receipt(world: _World, operation_id: str) -> dict[str, Any]:
    path = world.recovery / "playlist-catch-up" / operation_id / catch_up.RECEIPT_NAME
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


def _row(world: _World, operation_id: str) -> Any:
    (row,) = [
        entry
        for entry in read_activity(world.factory).entries
        if operation_id in entry.operation_ids
    ]
    return row


def _beside(world: _World) -> list[str]:
    return sorted(path.name for path in world.lists.iterdir())


# -- exact objects -------------------------------------------------------------------------------


def test_undo_keeps_a_same_bytes_save_made_after_its_check(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, [first, second] = _apply(world, "A.m3u8", "B.m3u8")
    prepare = swaps.prepare_playlist_swap
    saved: list[int] = []

    def prepare_after_save(edit: Any, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("undo") and edit.path == second:
            replacement = second.with_suffix(".new")
            replacement.write_bytes(NEW)
            saved.append(replacement.stat().st_ino)
            replacement.replace(second)
        return prepare(edit, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", prepare_after_save)
        with pytest.raises(ValueError, match=r"B\.m3u8 could not be put back"):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert saved
    assert (second.read_bytes(), second.stat().st_ino) == (NEW, saved[0])
    # All or nothing for the try: A is caught up again.
    assert first.read_bytes() == NEW


def test_an_undo_stopped_after_staging_is_retried_and_its_stages_removed(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, [path] = _apply(world, "A.m3u8")
    prepare = swaps.prepare_playlist_swap
    staged: list[Path] = []

    def stop_after_staging(*args: Any, **kwargs: Any) -> Any:
        swap = prepare(*args, **kwargs)
        staged.extend((swap.staged.identity.path, swap.rollback.identity.path))
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop_after_staging)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert len(staged) == 2 and all(stage.is_file() for stage in staged)
    assert _receipt(world, operation_id)["playlists"][0].get("undo") is None
    assert path.read_bytes() == NEW
    # An unrelated file beside the playlist is never touched.
    unrelated = world.lists / "Notes.txt"
    unrelated.write_bytes(NEW)

    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (path,)

    assert path.read_bytes() == OLD
    assert _beside(world) == ["A.m3u8", "Notes.txt"]
    assert unrelated.read_bytes() == NEW


def test_a_stage_someone_changed_is_left_alone(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, [path] = _apply(world, "A.m3u8")
    prepare = swaps.prepare_playlist_swap
    staged: list[Path] = []

    def stop_after_staging(*args: Any, **kwargs: Any) -> Any:
        swap = prepare(*args, **kwargs)
        staged.append(swap.staged.identity.path)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop_after_staging)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    [stage] = staged
    stage.write_bytes(b"Someone else's bytes\n")
    catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert path.read_bytes() == OLD
    assert stage.read_bytes() == b"Someone else's bytes\n"


def test_undo_does_not_make_again_a_playlist_removed_after_it_was_put_back(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, [first, second] = _apply(world, "A.m3u8", "B.m3u8")
    write_receipt = catch_up._write_receipt

    def stop_when_first_is_restored(recovery: Path, key: str, members: Any, **kwargs: Any) -> None:
        write_receipt(recovery, key, members, **kwargs)
        if members[0].get("undo", {}).get("state") == "restored":
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", stop_when_first_is_restored)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert (first.read_bytes(), second.read_bytes()) == (OLD, NEW)
    kept = first.with_suffix(".saved")
    first.rename(kept)
    with pytest.raises(ValueError, match=r"A\.m3u8 changed since the catch-up"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert not first.exists()
    assert (kept.read_bytes(), second.read_bytes()) == (OLD, NEW)


@pytest.mark.parametrize("names", [("A.m3u8",), ("A.m3u8", "B.m3u8")], ids=["one", "two"])
def test_a_new_file_that_cant_be_confirmed_is_caught_up_without_its_undo(
    world: _World, monkeypatch: pytest.MonkeyPatch, names: tuple[str, ...]
) -> None:
    plan, paths = _pending(world, *names)
    first = paths[0]
    read = swaps.read_sidecar_file

    def read_with_changed_id(target: Path, **kwargs: Any) -> Any:
        snapshot, data = read(target, **kwargs)
        if target == first and data == NEW:
            snapshot = replace(snapshot, inode=snapshot.inode + 1)
        return snapshot, data

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "read_sidecar_file", read_with_changed_id)
        result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
        assert result.changed == tuple(paths)
        assert "Caught up 0" not in result.message
        assert (
            "Undo isn't available for A.m3u8 because its file couldn't be confirmed"
            in result.message
        )
        receipt = _receipt(world, result.operation_id)
        assert receipt["playlists"][0]["state"] == "unconfirmed"
        assert all(path.read_bytes() == NEW for path in paths)
        assert Path(receipt["playlists"][0]["backup"]).read_bytes() == OLD
        row = _row(world, result.operation_id)
        assert row.title.startswith(f"Caught up {len(paths)} playlist")
        if len(paths) == 1:
            assert row.undo_operation is None
            with pytest.raises(ValueError, match=r"Undo isn't available for A.m3u8"):
                catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
            assert first.read_bytes() == NEW
        else:
            assert row.undo_operation == UNDO
            undo = catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
            assert undo.restored == (paths[1],)
            assert "Undo isn't available for A.m3u8" in undo.message
            assert (first.read_bytes(), paths[1].read_bytes()) == (NEW, OLD)


# -- one at a time ------------------------------------------------------------------------------

_WORKER = """\
import sys
from pathlib import Path
from types import SimpleNamespace

from beatneat.application.playlist_catch_up import undo_catch_up
from beatneat.db.engine import create_database, create_session_factory

database, recovery, operation_id = sys.argv[1:]
engine = create_database(Path(database))
try:
    settings = SimpleNamespace(backup_directory=recovery)
    undo_catch_up(create_session_factory(engine), settings, operation_id)
except ValueError as problem:
    print(f"refused: {problem}")
    sys.exit(2)
finally:
    engine.dispose()
"""


def test_another_process_cannot_undo_a_catch_up_still_applying(
    world: _World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    plan, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    worker = tmp_path / "undo_worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    write_receipt = catch_up._write_receipt
    other: list[subprocess.CompletedProcess[str]] = []

    def after_first_commit(recovery: Path, operation_id: str, members: Any, **kwargs: Any) -> None:
        write_receipt(recovery, operation_id, members, **kwargs)
        if len(members) == 1 and not members[0].get("state") and not other:
            other.append(
                subprocess.run(
                    [
                        sys.executable,
                        str(worker),
                        str(tmp_path / "inventory.sqlite3"),
                        str(world.recovery),
                        operation_id,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                )
            )

    monkeypatch.setattr(catch_up, "_write_receipt", after_first_commit)
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    [child] = other
    assert child.returncode == 2, (child.stdout, child.stderr)
    assert "is writing to this library" in child.stdout
    assert result.changed == (first, second)
    assert not _receipt(world, result.operation_id).get("undone_at")
    assert (first.read_bytes(), second.read_bytes()) == (NEW, NEW)
    # The lease was given back: Undo now works.
    monkeypatch.setattr(catch_up, "_write_receipt", write_receipt)
    catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert (first.read_bytes(), second.read_bytes()) == (OLD, OLD)


def test_catch_up_and_undo_wait_for_no_one_while_another_program_writes(world: _World) -> None:
    plan, [path] = _pending(world, "A.m3u8")
    now = datetime.now(UTC).isoformat()
    with world.factory.begin() as session:
        session.execute(
            text(
                "INSERT INTO writer_leases (id, holder, kind, process_id, acquired_at, "
                "heartbeat_at) VALUES (1, 'another-computer:1:abcd', 'automation api', 1, "
                ":now, :now)"
            ),
            {"now": now},
        )
    with pytest.raises(catch_up.CatchUpWriterBusy, match="is writing to this library"):
        catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    assert path.read_bytes() == OLD
    assert [p.name for p in world.lists.iterdir()] == ["A.m3u8"]
    with world.factory.begin() as session:
        session.execute(text("DELETE FROM writer_leases"))
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    assert path.read_bytes() == NEW
    with world.factory() as session:
        assert session.execute(text("SELECT count(*) FROM writer_leases")).scalar() == 0
    catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert path.read_bytes() == OLD


# -- Activity finds the receipt as Undo does ----------------------------------------------------


def test_activity_offers_the_final_step_when_every_playlist_was_put_back(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, [path] = _apply(world, "A.m3u8")
    write_receipt = catch_up._write_receipt

    def stop_before_final_marker(*args: Any, **kwargs: Any) -> None:
        if kwargs.get("undone_at"):
            raise Interrupted
        write_receipt(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", stop_before_final_marker)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert path.read_bytes() == OLD
    assert _receipt(world, operation_id)["playlists"][0]["undo"]["state"] == "restored"
    assert _row(world, operation_id).undo_operation == UNDO
    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (path,)
    row = _row(world, operation_id)
    assert (row.outcome, row.undo_operation) == ("undone", None)


def test_a_catch_up_that_can_still_be_undone_keeps_its_place_past_the_list_limit(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [path] = _pending(world, "A.m3u8")
    write_receipt = catch_up._write_receipt

    def stop_once_confirmed(recovery: Path, key: str, members: Any, **kwargs: Any) -> None:
        write_receipt(recovery, key, members, **kwargs)
        if members and "state" not in members[0]:
            raise Interrupted  # the process ends right after its change was recorded

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", stop_once_confirmed)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    operation_id = _operation_id(world)
    # Three finished catch-ups (their records read, nothing left to undo), then one whose record
    # can't be reached (its share is offline): not known, so never taken as finished (T1014d).
    finished = [f"{value:032x}" for value in range(3)]
    for key in finished:
        catch_up._write_receipt(world.recovery / "playlist-catch-up" / key, key, [])
    unknown = "e" * 32
    offline = world.recovery / "Offline" / "playlist-catch-up" / unknown / catch_up.RECEIPT_NAME
    with world.factory.begin() as session:
        model = session.get(AppSettingModel, catch_up.RECEIPTS_SETTING)
        assert model is not None
        document = json.loads(model.value)
        document["receipts"].extend(
            [key, str(world.recovery / "playlist-catch-up" / key / catch_up.RECEIPT_NAME)]
            for key in finished
        )
        document["receipts"].append([unknown, str(offline)])
        model.value = json.dumps(document)
    monkeypatch.setattr(catch_up, "_MAX_RECEIPTS", 3)
    catch_up._remember_receipt(world.factory, "f" * 32, world.recovery / "synthetic-new")
    with world.factory() as session:
        model = session.get(AppSettingModel, catch_up.RECEIPTS_SETTING)
        assert model is not None
        kept = [key for key, _path in json.loads(model.value)["receipts"]]
    assert kept == [operation_id, unknown, "f" * 32]
    assert _row(world, operation_id).undo_operation == UNDO
    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (path,)
    assert path.read_bytes() == OLD


def test_undo_uses_the_receipt_where_it_is_after_the_recovery_folder_setting_changed(
    world: _World,
) -> None:
    operation_id, [path] = _apply(world, "A.m3u8")
    settings = world.settings.model_copy(
        update={"backup_directory": str(world.recovery.with_name("New recovery"))}
    )
    assert _row(world, operation_id).undo_operation == UNDO
    assert catch_up.undo_catch_up(world.factory, settings, operation_id).restored == (path,)
    assert path.read_bytes() == OLD


def test_a_receipt_that_is_gone_offers_no_undo(world: _World) -> None:
    operation_id, [path] = _apply(world, "A.m3u8")
    receipt = world.recovery / "playlist-catch-up" / operation_id / catch_up.RECEIPT_NAME
    receipt.rename(receipt.with_suffix(".moved"))
    assert _row(world, operation_id).undo_operation is None
    with pytest.raises(ValueError, match="no longer in the recovery folder"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert path.read_bytes() == NEW


# -- the index ----------------------------------------------------------------------------------


def _move(world: _World, before: Path, after: Path) -> None:
    before.rename(after)
    with world.factory.begin() as session:
        record_path_left(session, inventory_record_id=1, path=str(before), reason="apply")
        row = session.get(InventoryRecordModel, 1)
        assert row is not None
        row.path = str(after)
        row.normalized_path = normalize_path(after)
        row.filename = after.name


def test_a_playlist_left_unchanged_is_listed_for_a_later_move_while_it_stays_the_same(
    world: _World,
) -> None:
    _plan, [path] = _pending(world, "A.m3u8")
    assert catch_up.leave_catch_up(world.factory) == 1
    _move(world, world.new, world.old)
    world.check()
    assert catch_up.list_catch_up(world.factory) == []
    newest = world.album / "Newest Song.mp3"
    _move(world, world.old, newest)
    world.check()

    assert path.read_bytes() == OLD
    [listed] = catch_up.list_catch_up(world.factory)
    assert Path(listed["path"]) == path and listed["old_places"] == [str(world.old)]
    [edit] = catch_up.preview_catch_up(world.factory).edits
    assert edit.entries[0].after.endswith(newest.name)


def _second_move(world: _World) -> Path:
    before = world.album / "Another old.mp3"
    current = world.album / "Another current.mp3"
    current.write_bytes(b"audio")
    with world.factory.begin() as session:
        session.add(
            InventoryRecordModel(
                id=2,
                path=str(current),
                normalized_path=normalize_path(current),
                filename=current.name,
                size_bytes=5,
                modified_time_ns=1,
                status="ok",
                discovered_at=datetime.now(UTC),
            )
        )
        session.flush()
        record_path_left(session, inventory_record_id=2, path=str(before), reason="apply")
    return before


def test_preview_all_shares_one_edit_limit_and_one_read_limit(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    assert catch_up.leave_catch_up(world.factory, [str(first)]) == 1
    _second_move(world)
    first.write_bytes(OLD + b"../Artist/Album/Another old.mp3\n")
    world.check()
    assert tuple(edit.path for edit in catch_up.preview_catch_up(world.factory).edits) == (
        first,
        second,
    )
    with monkeypatch.context() as patch:
        patch.setattr(updates, "MAX_PLAYLIST_EDITS", 1)
        limited = catch_up.preview_catch_up(world.factory)
    assert len(limited.edits) == 1
    assert any("limit on playlist file changes" in issue.reason for issue in limited.problems)
    with monkeypatch.context() as patch:
        patch.setattr(updates, "_MAX_TOTAL_BYTES", len(first.read_bytes()) + 1)
        limited = catch_up.preview_catch_up(world.factory)
    assert [edit.path for edit in limited.edits] == [first]
    assert any("total playlist read limit" in issue.reason for issue in limited.problems)


@pytest.mark.parametrize("remove_entry", [False, True], ids=["kept-entry", "removed-entry"])
def test_entries_kept_for_a_later_save_are_checked_against_the_playlist_again(
    world: _World, remove_entry: bool
) -> None:
    roots = [ScanRoot(world.library)]
    cache = world.recovery.parent / "synthetic-playlist-index.sqlite3"

    def moves(sequence: int | None) -> tuple[int | None, dict[str, str]]:
        return catch_up.moved_files_since(world.factory, sequence, limit=1)

    def open_index() -> index_module.PlaylistIndex:
        return index_module.PlaylistIndex(index_module._Store(cache), moves_since=moves)

    with closing(open_index()) as index:
        index.refresh(roots, lanes=1, background=True)
        with world.factory.begin() as session:
            for number in range(8):
                record_path_left(
                    session,
                    inventory_record_id=1,
                    path=str(world.album / f"Previous {number}.mp3"),
                    reason="apply",
                )
        world.move()
        path = world.lists / "A.m3u8"
        path.write_bytes(OLD)
        index.refresh(roots, lanes=1, background=True)
        assert index.status()["moves_waiting"] == 8
        assert index.catch_up() == ()

    if remove_entry:
        path.write_bytes(b"Unrelated Song.mp3\n")
    with closing(open_index()) as index:
        index.refresh(roots, lanes=1, background=True)
        assert index.status()["moves_waiting"] == 9
        listed = {Path(record.path): record.old_paths for _, record in index.catch_up()}

    assert listed == ({} if remove_entry else {path: (str(world.old),)})


def test_a_window_or_server_runs_its_catch_up_under_its_own_writer_lease(world: _World) -> None:
    from beatneat.db.writer_lease import WriterLease

    lease = WriterLease(world.factory.kw["bind"], kind="desktop", acquire_in_background=False)
    assert lease.start()
    try:
        plan, [path] = _pending(world, "A.m3u8")
        result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
        with world.factory() as session:
            holder = session.execute(text("SELECT holder FROM writer_leases")).scalar()
        assert holder == lease.holder and lease.held
        catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
        assert path.read_bytes() == OLD
    finally:
        lease.stop()
