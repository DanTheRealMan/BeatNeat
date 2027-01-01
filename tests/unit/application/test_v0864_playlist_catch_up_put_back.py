"""0.8.64 review fixes (T1014e): an empty playlist is put back only from a replacement in flight.

The review's red cases, kept as regression tests:

* An empty playlist counts as a replacement in flight only while both staged copies of its swap
  are intact: a finished put-back used one of them, so a playlist removed after it is never
  made again, even when its "rolled_back" record never reached disk.
* A playlist a stopped catch-up left missing (a crash, or a takeover whose History line was
  refused) is named in Activity, which offers Undo for it, and in the next catch-up's message.
* A takeover seen during a finished Undo's last cleanup leaves the index alone, and the
  finished Undo never reports a lease error.
* The run's writer check refuses outside a run (no check set).
* The list of receipts drops those whose receipt is gone while its folder can be listed, and
  holds at most a hard limit, dropping first those the recovery folder setting still finds.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_playlist_catch_up import _World

from beatneat.application import playlist_catch_up as catch_up
from beatneat.application import playlist_file_transactions as swaps
from beatneat.application import playlist_index as index_module
from beatneat.application.activity_feed import read_activity
from beatneat.db.engine import create_database
from beatneat.db.models import AppSettingModel
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.db.writer_lease import LEASE_TTL, WriterLease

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


def _operation_ids(world: _World) -> list[str]:
    seen: list[str] = []
    for event in WorkflowActivityEventStore(world.factory).list_recent(limit=40):
        if event.source_path == catch_up.CATCH_UP_TITLE and event.operation_id not in seen:
            seen.append(event.operation_id)
    return seen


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


def _kept(world: _World) -> list[str]:
    with world.factory() as session:
        model = session.get(AppSettingModel, catch_up.RECEIPTS_SETTING)
        assert model is not None
        return [key for key, _path in json.loads(model.value)["receipts"]]


def _seed(world: _World, places: list[tuple[str, Path]]) -> None:
    with world.factory.begin() as session:
        session.add(
            AppSettingModel(
                key=catch_up.RECEIPTS_SETTING,
                value=json.dumps(
                    {"schema_version": 1, "receipts": [[key, str(path)] for key, path in places]}
                ),
                updated_at=datetime.now(UTC),
            )
        )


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

    def take(self, *, noticed: bool = False) -> None:
        if not self.taken:
            self.clock[0] += LEASE_TTL * 2
            assert self.successor.acquire()
            self.taken = True
            if noticed:
                # The window's heartbeat sees the loss: its database writes are refused.
                assert not self.lease.renew()

    def close(self) -> None:
        # The test goes on through this engine, as another program (0.9.11).
        self.lease.stop(for_good=False)
        self.successor.release()
        self.successor_engine.dispose()


# -- an empty playlist is in flight only while both staged copies are intact --------------------


@pytest.mark.parametrize("case", ["takeover-apply", "takeover-undo", "write-and-discard-fail"])
def test_a_finished_put_back_never_becomes_a_replacement_in_flight(
    world: _World, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    takeover = _Takeover(world)
    error: type[Exception]
    if case == "takeover-undo":
        key, (path,) = _applied(world, "A.m3u8")
        run, error, expected = catch_up.undo_catch_up, ValueError, NEW
    else:
        key, (path,) = _pending(world, "A.m3u8")
        run, error, expected = catch_up.apply_catch_up, catch_up.CatchUpStopped, OLD
    publish = swaps._publish_and_verify
    calls: list[Path] = []

    def fail_then_put_back(stage: Any, target: Path) -> None:
        calls.append(target)
        if len(calls) == 1:
            raise OSError("synthetic publication failure after retirement")
        publish(stage, target)
        if case.startswith("takeover"):
            takeover.take()  # right after the put-back, before its record

    if case.startswith("takeover"):
        assert takeover.lease.start()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(swaps, "_publish_and_verify", fail_then_put_back)
            if case == "write-and-discard-fail":
                write_receipt = catch_up._write_receipt
                discard = swaps._discard_exact_stage

                def refuse_rolled_back(recovery: Path, op: str, items: Any, **kw: Any) -> None:
                    if any(item.get("state") == "rolled_back" for item in items):
                        raise OSError("synthetic receipt write failure")
                    write_receipt(recovery, op, items, **kw)

                def keep_next_stage(stage: Any, operation_id: str) -> None:
                    if "playlist-next" in stage.identity.path.name:
                        raise PermissionError("synthetic: the stage is open in another program")
                    discard(stage, operation_id)

                patch.setattr(catch_up, "_write_receipt", refuse_rolled_back)
                patch.setattr(swaps, "_discard_exact_stage", keep_next_stage)
            with pytest.raises(error):
                run(world.factory, world.settings, key)
    finally:
        takeover.close()
    assert len(calls) == 2 and path.read_bytes() == expected
    operation_id = key if case == "takeover-undo" else _operation_ids(world)[0]
    saved = path.with_suffix(".removed")
    path.rename(saved)
    assert _row(world, operation_id).undo_operation is None or case == "takeover-undo"
    with suppress(ValueError):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert not path.exists()
    assert saved.read_bytes() == expected


# -- a playlist left missing is named and offered back ------------------------------------------


@pytest.mark.parametrize("case", ["crash", "takeover-history-refused"])
def test_a_playlist_left_missing_is_named_and_offered_back(
    world: _World, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    confirmation, (path,) = _pending(world, "A.m3u8")
    takeover = _Takeover(world)
    retire = swaps._retire

    def stop_after_retiring(snapshot: Any, operation_id: str) -> None:
        retire(snapshot, operation_id)
        if snapshot.identity.path == path:
            if case == "crash":
                raise Interrupted
            takeover.take(noticed=True)

    if case != "crash":
        assert takeover.lease.start()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(swaps, "_retire", stop_after_retiring)
            with pytest.raises((Interrupted, catch_up.CatchUpStopped)):
                catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    finally:
        takeover.close()
    assert not path.exists()
    (operation_id,) = _operation_ids(world)
    state = catch_up.catch_up_states(world.factory, [operation_id])[operation_id]
    assert state.left_missing == ("A.m3u8",) and state.undoable
    row = _row(world, operation_id)
    assert (
        "A.m3u8 is missing: the catch-up stopped while replacing it. Undo of this catch-up puts "
        "it, and the other playlists it changed, back." in f"{row.title} {row.detail}"
    )
    assert row.undo_operation == UNDO
    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (path,)
    assert path.read_bytes() == OLD
    assert _beside(world) == ["A.m3u8"]


def test_the_next_catch_up_names_a_playlist_an_earlier_one_left_missing(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (first, second) = _pending(world, "A.m3u8", "B.m3u8")
    retire = swaps._retire

    def crash_after_retiring_first(snapshot: Any, operation_id: str) -> None:
        retire(snapshot, operation_id)
        if snapshot.identity.path == first:
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "_retire", crash_after_retiring_first)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert not first.exists() and second.read_bytes() == OLD
    plan = catch_up.preview_catch_up(world.factory, [str(second)])
    assert plan.confirmation_id

    again = catch_up.apply_catch_up(
        world.factory, world.settings, plan.confirmation_id, [str(second)]
    )

    assert again.changed == (second,)
    assert "A.m3u8 is missing: an earlier catch-up stopped while replacing it" in again.message
    # Its stages are kept for its Undo, which puts it back.
    earlier = next(key for key in _operation_ids(world) if key != again.operation_id)
    assert catch_up.undo_catch_up(world.factory, world.settings, earlier).restored == (first,)
    assert first.read_bytes() == OLD


# -- a finished Undo after a takeover ------------------------------------------------------------


def test_a_takeover_during_undo_cleanup_reports_the_finished_undo(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation_id, (path,) = _applied(world, "A.m3u8")
    takeover = _Takeover(world)
    write_receipt = catch_up._write_receipt
    noted: list[object] = []
    leave = index_module.PlaylistIndex.leave_old_places

    def take_after_undone(recovery: Path, op: str, items: Any, **kw: Any) -> None:
        write_receipt(recovery, op, items, **kw)
        if kw.get("undone_at"):
            takeover.take(noticed=True)

    def noting_leave(self: Any, playlists: Any) -> None:
        noted.append(playlists)
        leave(self, playlists)

    assert takeover.lease.start()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(catch_up, "_write_receipt", take_after_undone)
            patch.setattr(index_module.PlaylistIndex, "leave_old_places", noting_leave)
            undo = catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    finally:
        takeover.close()
    assert undo.restored == (path,)
    assert path.read_bytes() == OLD and _receipt(world, operation_id).get("undone_at")
    assert noted == []


def test_the_writer_check_refuses_outside_a_run() -> None:
    with pytest.raises(catch_up._WriterLost):
        catch_up._check_writer()


# -- the list of receipts ------------------------------------------------------------------------


def test_the_receipt_list_drops_entries_whose_receipt_is_gone(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = world.recovery / "playlist-catch-up"
    folder.mkdir(parents=True)
    gone = [f"{value:032x}" for value in range(5)]
    offline = "e" * 32  # its share is unavailable: not known, kept
    _seed(
        world,
        [(key, folder / key / catch_up.RECEIPT_NAME) for key in gone]
        + [(offline, world.recovery / "Offline" / "playlist-catch-up" / offline / "receipt.json")],
    )
    monkeypatch.setattr(catch_up, "_MAX_RECEIPTS", 2)
    newest = "f" * 32
    catch_up._remember_receipt(world.factory, newest, folder / newest / catch_up.RECEIPT_NAME)
    assert _kept(world) == [offline, newest]


def test_the_receipt_list_holds_a_hard_limit(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    offline = world.recovery / "Offline" / "playlist-catch-up"  # not known: never "finished"
    found = world.recovery / "playlist-catch-up"  # where the recovery folder setting looks
    found.mkdir(parents=True)
    places: list[tuple[str, Path]] = []
    for value in range(6):
        key = f"{value:032x}"
        if value in {1, 3}:
            # Readable and still undoable where the recovery folder setting finds them.
            places.append((key, found / key / catch_up.RECEIPT_NAME))
            catch_up._write_receipt(found / key, key, [_undoable_member()])
        else:
            places.append((key, offline / key / catch_up.RECEIPT_NAME))
    _seed(world, places)
    monkeypatch.setattr(catch_up, "_MAX_RECEIPTS", 2)
    monkeypatch.setattr(catch_up, "_HARD_MAX_RECEIPTS", 4)
    newest = "f" * 32
    catch_up._remember_receipt(world.factory, newest, found / newest / catch_up.RECEIPT_NAME)
    # First those the setting still finds (1 and 3), then the oldest (0).
    assert _kept(world) == [f"{value:032x}" for value in (2, 4, 5)] + [newest]


def _undoable_member() -> dict[str, Any]:
    """A confirmed replacement (no state), for Activity's count only."""

    return {"edit": {}, "backup": "", "old_places": []}


def test_a_playlist_the_running_catch_up_is_replacing_is_not_named_missing(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (path,) = _pending(world, "Late.m3u8")
    seen: list[object] = []
    publish = swaps._publish_and_verify

    def look_first(stage: Any, target: Path) -> None:
        if target == path:
            (operation_id,) = _operation_ids(world)
            state = catch_up.catch_up_states(world.factory, [operation_id])[operation_id]
            seen.append((state.left_missing, _row(world, operation_id).undo_operation))
        publish(stage, target)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "_publish_and_verify", look_first)
        catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert seen == [((), None)]
    assert path.read_bytes() == NEW


# -- T1014f ---------------------------------------------------------------------------------------


def test_a_takeover_after_the_last_check_leaves_the_index_alone(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import plex_nfo_transactions as nfo

    confirmation, (path,) = _pending(world, "A.m3u8")
    takeover = _Takeover(world)
    discard = nfo._discard_exact_stage
    forgot: list[object] = []
    forget = index_module.PlaylistIndex.forget_catch_up

    def take_after_last(stage: Any, operation_id: str) -> None:
        discard(stage, operation_id)
        if "playlist-prior" in stage.identity.path.name:
            takeover.take(noticed=True)

    def spy(self: Any, keys: Any, **kwargs: Any) -> None:
        forgot.append(list(keys))
        forget(self, forgot[-1], **kwargs)

    assert takeover.lease.start()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(nfo, "_discard_exact_stage", take_after_last)
            patch.setattr(index_module.PlaylistIndex, "forget_catch_up", spy)
            result = catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    finally:
        takeover.close()
    assert takeover.taken and result.changed == (path,) and path.read_bytes() == NEW
    assert forgot == []


@pytest.mark.parametrize("locked", [False, True], ids=["readable", "locked"])
def test_an_entry_whose_stage_record_cant_be_read_is_not_gone(
    world: _World, monkeypatch: pytest.MonkeyPatch, locked: bool
) -> None:
    here = world.recovery / "playlist-catch-up"
    key = "9" * 32
    folder = here / key
    folder.mkdir(parents=True)
    stages = folder / "stages.json"
    entry = {"path": str(world.lists / "x.part"), "size_bytes": 1, "sha256_hex": "0", "owner": key}
    stages.write_text(
        json.dumps({"format": 1, "operation_id": key, "stages": [entry]}), encoding="utf-8"
    )
    _seed(world, [(key, folder / catch_up.RECEIPT_NAME)])
    read_text = Path.read_text

    def maybe_locked(file: Path, *args: Any, **kwargs: Any) -> str:
        if locked and file == stages:
            raise PermissionError("synthetic: the stage record is open in another program")
        return read_text(file, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", maybe_locked)
    monkeypatch.setattr(catch_up, "_MAX_RECEIPTS", 1)
    newest = "f" * 32
    catch_up._remember_receipt(world.factory, newest, here / newest / catch_up.RECEIPT_NAME)
    assert _kept(world) == [key, newest]


def test_a_live_catch_up_keeps_its_running_title(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    confirmation, (_first, second) = _pending(world, "A.m3u8", "B.m3u8")
    titles: list[str] = []
    publish = swaps._publish_and_verify

    def look(stage: Any, target: Path) -> None:
        if target == second:
            (operation_id,) = _operation_ids(world)
            titles.append(_row(world, operation_id).title)
        publish(stage, target)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "_publish_and_verify", look)
        catch_up.apply_catch_up(world.factory, world.settings, confirmation)
    assert titles == ["Catching up playlists"]
