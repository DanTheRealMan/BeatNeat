"""0.8.64 review fixes (T1014d): catch-up and its Undo stop when another program takes over.

The review's red cases, kept as regression tests:

* The admitted writer acquisition (holder and start time) is read again from the lease row just
  before each retirement, publication and receipt or rollback write; after a takeover nothing
  more is touched, and the receipt is left for the next holder to settle.
* A rollback that a handled failure completed is recorded as closed ("rolled_back"), for the
  catch-up and for the Undo's own playlist, so a playlist removed afterwards is never made again.
* An interrupted try's own random stage name and recorded bytes may be retired once the
  playlist holds those bytes. Different content stays, and the result names it.
* Only a confirmed outcome offers Undo: a replacement the receipt doesn't confirm (its record
  stopped at "replacing") offers none, in Activity or in a direct Undo, and its count says it
  couldn't be confirmed.
* The next catch-up settles the stages an interrupted one recorded; a receipt that can't be read
  keeps its place in the list; Preview All charges the bytes it actually reads to one limit.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_playlist_catch_up import _World

from beatneat.application import playlist_catch_up as catch_up
from beatneat.application import playlist_file_transactions as swaps
from beatneat.application import playlist_file_updates as updates
from beatneat.application import playlist_index as index_module
from beatneat.application.activity_feed import read_activity
from beatneat.db.engine import create_database
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.db.writer_lease import LEASE_TTL, WriterLease, WriterLeaseUnavailableError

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


def _pending(world: _World, *names: str) -> tuple[str, tuple[Path, ...]]:
    world.check()
    world.move()
    paths = tuple(world.lists / name for name in names)
    for path in paths:
        path.write_bytes(OLD)
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    assert plan.confirmation_id and len(plan.edits) == len(paths)
    return plan.confirmation_id, paths


def _applied(world: _World, *names: str) -> tuple[str, tuple[Path, ...]]:
    confirmation, paths = _pending(world, *names)
    result = catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert result.changed == paths
    return result.operation_id, paths


def _operation_id(world: _World) -> str:
    (operation_id,) = {
        event.operation_id
        for event in WorkflowActivityEventStore(world.factory).list_recent(limit=10)
        if event.source_path == catch_up.CATCH_UP_TITLE
    }
    return operation_id


def _receipt_dir(world: _World, operation_id: str) -> Path:
    return world.recovery / "playlist-catch-up" / operation_id


def _receipt(world: _World, operation_id: str) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(
        (_receipt_dir(world, operation_id) / catch_up.RECEIPT_NAME).read_text(encoding="utf-8")
    )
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


def _different_id_reader(path: Path) -> Any:
    read = swaps.read_sidecar_file

    def read_after_publication(target: Path, **kwargs: Any) -> Any:
        snapshot, data = read(target, **kwargs)
        if target == path and data == NEW:
            snapshot = replace(snapshot, inode=snapshot.inode + 1)
        return snapshot, data

    return read_after_publication


# -- a takeover stops the run before anything more is touched ----------------------------------


class _Takeover:
    """An older window's lease still expires, allowing a real takeover during publication."""

    def __init__(self, world: _World) -> None:
        self.clock = [datetime.now(UTC)]
        engine = world.factory.kw["bind"]
        self.successor_engine = create_database(Path(engine.url.database))
        self.lease = WriterLease(
            engine, kind="desktop", now=lambda: self.clock[0], heartbeat_seconds=3600
        )
        self.lease.holder = self.lease.holder.rsplit(".p", 1)[0]  # No process start in old rows.
        self.successor = WriterLease(
            self.successor_engine, kind="automation", now=lambda: self.clock[0]
        )
        self.taken = False

    def take(self) -> None:
        if not self.taken:
            self.clock[0] += LEASE_TTL * 2
            assert self.successor.acquire()
            self.taken = True

    def close(self) -> None:
        # The test goes on through this engine, as another program (0.9.11).
        self.lease.stop(for_good=False)
        self.successor.release()
        self.successor_engine.dispose()


@pytest.mark.parametrize("direction", ["apply", "undo"])
def test_a_takeover_after_the_receipt_stops_before_the_playlist_is_touched(
    world: _World, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    if direction == "apply":
        key, (path,) = _pending(world, "A.m3u8")
        run, expected = catch_up.apply_catch_up, OLD
    else:
        key, (path,) = _applied(world, "A.m3u8")
        run, expected = catch_up.undo_catch_up, NEW
    takeover = _Takeover(world)
    write_receipt = catch_up._write_receipt

    def take_after_receipt(*args: Any, **kwargs: Any) -> None:
        write_receipt(*args, **kwargs)
        takeover.take()

    assert takeover.lease.start()
    try:
        monkeypatch.setattr(catch_up, "_write_receipt", take_after_receipt)
        with pytest.raises((ValueError, catch_up.CatchUpStopped)) as stopped:
            run(world.factory, world.settings, key)
        assert takeover.taken
        assert path.read_bytes() == expected
        assert "another program took over writing" in str(stopped.value)
    finally:
        takeover.close()


def test_a_takeover_between_retirement_and_publication_leaves_it_for_the_next_holder(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    takeover = _Takeover(world)
    retire = swaps._retire

    def take_after_retiring(snapshot: Any, operation_id: str) -> None:
        retire(snapshot, operation_id)
        if snapshot.identity.path == path:
            takeover.take()

    assert takeover.lease.start()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(swaps, "_retire", take_after_retiring)
            with pytest.raises(catch_up.CatchUpStopped, match="another program took over"):
                catch_up.apply_catch_up(world.factory, world.settings, confirmation)
        # Nothing was published after the takeover; the receipt still says "replacing".
        assert takeover.taken and not path.exists()
        operation_id = _operation_id(world)
        assert _receipt(world, operation_id)["playlists"][0]["state"] == "replacing"
    finally:
        takeover.close()
    # The next holder's Undo puts the earlier bytes back from the stage the receipt names.
    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (path,)
    assert path.read_bytes() == OLD
    assert _beside(world) == ["A.m3u8"]


# -- a handled rollback is closed -------------------------------------------------------------


@pytest.mark.parametrize("direction", ["apply", "undo"])
def test_a_handled_rollback_is_recorded_and_a_later_removal_is_not_made_again(
    world: _World, monkeypatch: pytest.MonkeyPatch, direction: str
) -> None:
    error: type[Exception]
    if direction == "apply":
        key, (path,) = _pending(world, "A.m3u8")
        run, error, expected = catch_up.apply_catch_up, catch_up.CatchUpStopped, OLD
    else:
        key, (path,) = _applied(world, "A.m3u8")
        run, error, expected = catch_up.undo_catch_up, ValueError, NEW
    publish = swaps._publish_and_verify
    calls: list[Path] = []

    def fail_first_publication(stage: Any, target: Path) -> None:
        if not calls:
            assert target == path and not path.exists()
            calls.append(target)
            raise OSError("synthetic publication failure after retirement")
        publish(stage, target)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "_publish_and_verify", fail_first_publication)
        with pytest.raises(error):
            run(world.factory, world.settings, key)
    assert calls and path.read_bytes() == expected
    operation_id = _operation_id(world) if direction == "apply" else key
    member = _receipt(world, operation_id)["playlists"][0]
    if direction == "apply":
        assert member["state"] == "rolled_back"
    else:
        assert member["undo"]["state"] == "rolled_back"
    saved = path.with_suffix(".removed")
    path.rename(saved)
    with suppress(ValueError):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert not path.exists()
    assert saved.read_bytes() == expected


# -- only a confirmed outcome offers Undo -----------------------------------------------------


def test_an_unconfirmed_change_whose_record_failed_offers_no_undo(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    write_receipt = catch_up._write_receipt

    def fail_to_settle(recovery: Path, operation_id: str, playlists: Any, **kwargs: Any) -> None:
        if any(item.get("state") == "unconfirmed" for item in playlists):
            raise OSError("synthetic receipt replacement failure")
        write_receipt(recovery, operation_id, playlists, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "read_sidecar_file", _different_id_reader(path))
        patch.setattr(catch_up, "_write_receipt", fail_to_settle)
        with pytest.raises(catch_up.CatchUpStopped) as stopped:
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
        assert "Undo isn't available for A.m3u8" in stopped.value.result.message
    assert path.read_bytes() == NEW
    assert stopped.value.result.backups[0].read_bytes() == OLD
    operation_id = stopped.value.result.operation_id
    state = catch_up.catch_up_states(world.factory, [operation_id])[operation_id]
    assert (state.replaced, state.undoable) == (1, False)
    assert _row(world, operation_id).undo_operation is None
    with pytest.raises(ValueError, match=r"Undo isn't available for A\.m3u8"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert path.read_bytes() == NEW


def test_a_replacement_the_receipt_doesnt_confirm_offers_no_undo(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "Late.m3u8")
    original = swaps.publish_playlist_swap

    def publish(swap: Any, operation_id: str) -> None:
        original(swap, operation_id)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", publish)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)

    operation_id = _operation_id(world)
    assert _receipt(world, operation_id)["playlists"][0]["state"] == "replacing"
    assert _row(world, operation_id).undo_operation is None
    state = catch_up.catch_up_states(world.factory, [operation_id])[operation_id]
    assert (state.replaced, state.to_undo, state.undoable) == (1, 0, False)
    with pytest.raises(ValueError, match=r"Undo isn't available for Late\.m3u8"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert path.read_bytes() == NEW


def test_a_count_the_receipt_cant_confirm_says_so(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "Late.m3u8")
    write_receipt = catch_up._write_receipt

    def fail_to_settle(recovery: Path, operation_id: str, playlists: Any, **kwargs: Any) -> None:
        if any(item.get("state") == "unconfirmed" for item in playlists):
            raise OSError("synthetic receipt replacement failure")
        write_receipt(recovery, operation_id, playlists, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "read_sidecar_file", _different_id_reader(path))
        patch.setattr(catch_up, "_write_receipt", fail_to_settle)
        with pytest.raises(catch_up.CatchUpStopped) as stopped:
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    # The share reports another file now: neither the catch-up's own nor the original.
    path.write_bytes(path.read_bytes())
    operation_id = stopped.value.result.operation_id
    state = catch_up.catch_up_states(world.factory, [operation_id])[operation_id]
    assert (state.replaced, state.unsettled, state.undoable) == (0, 1, False)
    row = _row(world, operation_id)
    assert row.title == (
        "Caught up 0 playlists with the moved songs' new places; 1 more couldn't be confirmed"
    )
    assert row.undo_operation is None


# -- stages: exact random names, recorded bytes and a verified final copy ------------------------


@pytest.mark.parametrize("same_bytes", [False, True])
def test_undo_cleanup_checks_the_bytes_at_its_recorded_stage(
    world: _World, monkeypatch: pytest.MonkeyPatch, same_bytes: bool
) -> None:
    operation_id, (path,) = _applied(world, "A.m3u8")
    prepare = swaps.prepare_playlist_swap
    stages: list[Any] = []

    def stop_after_create(*args: Any, **kwargs: Any) -> Any:
        swap = prepare(*args, **kwargs)
        stages.append(swap.staged)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop_after_create)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    (stage,) = stages
    stage_path = stage.identity.path
    held = stage_path.with_suffix(".held")
    stage_path.rename(held)
    stage_path.write_bytes(held.read_bytes() if same_bytes else NEW)
    different = swaps.current_playlist(stage_path)
    assert different is not None and different.inode != stage.inode

    undo = catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert undo.restored == (path,)
    assert path.read_bytes() == OLD
    assert held.read_bytes() == OLD
    if same_bytes:
        assert not stage_path.exists()
        assert stage_path.name not in undo.message
        return
    assert swaps.current_playlist(stage_path) == different
    assert "Left a file named like a stage" in undo.message
    assert stage_path.name in undo.message


@pytest.mark.parametrize("same_copy", [True, False])
def test_the_next_catch_up_settles_the_stages_an_interrupted_one_left(
    world: _World, monkeypatch: pytest.MonkeyPatch, same_copy: bool
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    prepare = swaps.prepare_playlist_swap
    stage_paths: list[Path] = []

    def stop_after_create(*args: Any, **kwargs: Any) -> Any:
        swap = prepare(*args, **kwargs)
        stage_paths.extend((swap.staged.identity.path, swap.rollback.identity.path))
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop_after_create)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert path.read_bytes() == OLD and all(file.is_file() for file in stage_paths)
    abandoned = _operation_id(world)
    staged, _ = stage_paths
    if not same_copy:
        staged.rename(world.library / "held.part")
        staged.write_bytes(NEW)
    publish = swaps.publish_playlist_swap

    def check_before_publish(*args: Any, **kwargs: Any) -> None:
        # The planned replacement has not reached the playlist yet. Keep the stage until then.
        assert staged.read_bytes() == NEW
        assert path.read_bytes() == OLD
        publish(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", check_before_publish)
        again = catch_up.apply_catch_up(world.factory, world.settings, confirmation)

    assert again.operation_id != abandoned
    assert path.read_bytes() == NEW
    assert not any(file.exists() for file in stage_paths)
    assert catch_up.undo_catch_up(world.factory, world.settings, again.operation_id).restored == (
        path,
    )
    assert _beside(world) == ["A.m3u8"]


@pytest.mark.parametrize("keep_time", [False, True])
def test_the_next_catch_up_leaves_a_file_named_like_a_stage_that_isnt_one(
    world: _World, monkeypatch: pytest.MonkeyPatch, keep_time: bool
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    assert path.read_bytes() == OLD
    prepare = swaps.prepare_playlist_swap
    stage_paths: list[Path] = []

    def stop_after_create(*args: Any, **kwargs: Any) -> Any:
        swap = prepare(*args, **kwargs)
        stage_paths.extend((swap.staged.identity.path, swap.rollback.identity.path))
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop_after_create)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    staged, rollback = stage_paths
    previous = staged.stat()
    staged.unlink()
    # An inode and even its timestamps can be recycled together. The operation's own random
    # name and exact bytes suffice only once a verified playlist holds those same bytes.
    other = NEW.replace(b"New", b"Own")
    staged.write_bytes(other)
    if keep_time:
        os.utime(staged, ns=(previous.st_atime_ns, previous.st_mtime_ns))

    again = catch_up.apply_catch_up(world.factory, world.settings, confirmation)

    assert staged.read_bytes() == other and not rollback.exists()
    assert "Left a file named like a stage" in again.message
    assert staged.name in again.message


def test_a_stage_record_does_not_authorize_a_different_name(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    prepare = swaps.prepare_playlist_swap
    other = world.lists / "my own list.m3u8"

    def stop(*args: Any, **kwargs: Any) -> None:
        prepare(*args, **kwargs).staged.identity.path.rename(other)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "prepare_playlist_swap", stop)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    record = _receipt_dir(world, _operation_id(world)) / "stages.json"
    document = json.loads(record.read_text(encoding="utf-8"))
    item = document["stages"][0]
    item["path"] = item["file"]["identity"]["path"] = str(other)
    record.write_text(json.dumps(document), encoding="utf-8")

    catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert path.read_bytes() == NEW
    assert other.read_bytes() == NEW


def test_a_receipt_that_cant_be_read_keeps_its_place(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _confirmation, (first, second) = _pending(world, "A.m3u8", "B.m3u8")
    plan_first = catch_up.preview_catch_up(world.factory, [str(first)])
    assert plan_first.confirmation_id
    result = catch_up.apply_catch_up(
        world.factory, world.settings, plan_first.confirmation_id, [str(first)]
    )
    receipt = _receipt_dir(world, result.operation_id) / catch_up.RECEIPT_NAME
    moved = world.settings.model_copy(
        update={"backup_directory": str(world.recovery / "New Location")}
    )
    read_text = Path.read_text

    def read_with_unavailable_folder(file: Path, *args: Any, **kwargs: Any) -> str:
        if file == receipt:
            raise PermissionError("temporary synthetic recovery folder interruption")
        return read_text(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_MAX_RECEIPTS", 1)
        patch.setattr(Path, "read_text", read_with_unavailable_folder)
        plan_second = catch_up.preview_catch_up(world.factory, [str(second)])
        assert plan_second.confirmation_id
        catch_up.apply_catch_up(world.factory, moved, plan_second.confirmation_id, [str(second)])
    assert receipt.is_file() and result.backups[0].is_file()
    assert catch_up.undo_catch_up(world.factory, moved, result.operation_id).restored == (first,)


# -- Preview All: one read limit, charged with the bytes read ------------------------------------


def test_preview_all_charges_the_bytes_it_reads_to_one_limit(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, (first, second) = _pending(world, "A.m3u8", "B.m3u8")
    assert catch_up.leave_catch_up(world.factory, [str(first)]) == 1
    old = world.album / "Another old.mp3"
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
        record_path_left(session, inventory_record_id=2, path=str(old), reason="apply")
    first.write_bytes(OLD + b"../Artist/Album/Another old.mp3\n")
    world.check()
    budget = first.stat().st_size + second.stat().st_size
    original_plan = catch_up.plan_listed_playlists
    actual_bytes: list[int] = []
    read_file = updates.read_sidecar_file

    def grow_before_first_group(listed: Any, changes: Any) -> Any:
        if not actual_bytes:
            for file in (first, second):
                file.write_bytes(file.read_bytes() + b"#" + b"x" * 12 + b"\n")
        return original_plan(listed, changes)

    def count_completed_reads(*args: Any, **kwargs: Any) -> Any:
        snapshot, data = read_file(*args, **kwargs)
        actual_bytes.append(len(data))
        return snapshot, data

    monkeypatch.setattr(updates, "_MAX_TOTAL_BYTES", budget)
    monkeypatch.setattr(updates, "read_sidecar_file", count_completed_reads)
    monkeypatch.setattr(catch_up, "plan_listed_playlists", grow_before_first_group)
    plan = catch_up.preview_catch_up(world.factory)
    assert sum(actual_bytes) <= budget
    assert len(plan.edits) == 1
    assert any("read limit" in problem.reason for problem in plan.problems)


def test_a_lost_writer_lease_stops_a_catch_up_with_writer_lease_unavailable_suppressed(
    world: _World,
) -> None:
    """The control: a stale lease is refused at the start, and nothing is changed."""

    confirmation, (path,) = _pending(world, "A.m3u8")
    takeover = _Takeover(world)
    assert takeover.lease.start()
    try:
        takeover.take()
        with pytest.raises((ValueError, WriterLeaseUnavailableError)):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
        assert path.read_bytes() == OLD
    finally:
        takeover.close()
