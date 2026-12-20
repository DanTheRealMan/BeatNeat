"""0.8.64 review fixes: Playlists to catch up never loses a move, and its Undo always works.

The review's red cases, kept as regression tests:

* A move stays in the index's record of moves until two whole checks that saw every folder
  (a full listing, or a check that asked each folder for its stamp, without a folder it could
  not look in) have finished since. A playlist the index finds later (a parent's listing that
  lagged, a folder made or renamed after its parent was listed, a folder that could not be
  read, a check that was paused) is compared with the moves it could not have seen yet.
* Every save of the index compares the entries it adds with that record, and History is asked
  at the save, so a move recorded while the playlists were being read is not missed.
* A playlist on the list keeps the old places it still names when a later check adds another.
  A playlist left unchanged on purpose (Leave unchanged, or Undo) does not come back.
* An index save that fails leaves the next save to write everything that changed since the last
  save that worked.
* Catch-up writes its Undo record before it replaces a playlist; Undo writes "undone" before it
  lets go of the caught-up bytes, and puts them back when it can't.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_playlist_catch_up import _World

from beatneat.application import playlist_catch_up as catch_up
from beatneat.application import playlist_file_transactions as swaps
from beatneat.application import playlist_index as index_module
from beatneat.application.playlist_index import PlaylistIndex, _Store, folder_key
from beatneat.db import sqlite_library
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import ScanRoot
from beatneat.filesystem.folder_listing import list_folder, stat_entry

NS = 1_000_000_000
DAY = 86_400 * NS
OLD_LINE = "../Artist/Album/Old Song.mp3\n"
NEW_LINE = "../Artist/Album/New Song.mp3\n"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    index_module.forget_playlist_indexes()
    item = _World(tmp_path)
    try:
        yield item
    finally:
        index_module.forget_playlist_indexes()
        item.factory.kw["bind"].dispose()


def _db_index(world: _World, **options: Any) -> PlaylistIndex:
    return PlaylistIndex(
        _Store(world.recovery.parent / "synthetic-index.sqlite3"),
        moves_since=lambda sequence: catch_up.moved_files_since(world.factory, sequence),
        **options,
    )


def _late(world: _World, name: str = "Late.m3u8", text: str = OLD_LINE) -> Path:
    playlist = world.lists / name
    playlist.write_text(text, encoding="utf-8")
    return playlist


def _listed(index: PlaylistIndex) -> list[str]:
    return [record.path for _key, record in index.catch_up()]


def _candidates(index: PlaylistIndex, roots: list[ScanRoot], world: _World) -> list[Any]:
    return list(index.search(roots, {world.old: world.new}, problems=[], lanes=1, targeted=True))


# -- the record of moves waits for discovery -----------------------------------------------------


def test_a_parent_listing_that_lagged_still_gets_the_catch_up(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    now = [time.time_ns() + DAY]
    original = stat_entry(str(world.lists))
    lag = [False]

    def listings(path: str) -> list[Any]:
        entries = list_folder(path)
        if Path(path) != world.library:
            return entries
        # The parent's listing gives Lists' stamp: the one from before the new playlist while
        # it lags, then Lists' own (a local NTFS parent listing can lag for real, too).
        lists = original if lag[0] else replace(stat_entry(str(world.lists)), name="Lists")
        return [lists if entry.name == world.lists.name else entry for entry in entries]

    with closing(_db_index(world, lister=listings, clock_ns=lambda: now[0])) as index:
        index.refresh(roots, lanes=1, background=True)
        index.refresh(roots, lanes=1, background=True)
        world.move()
        late = _late(world)
        assert stat_entry(str(world.lists)).stamp != original.stamp
        lag[0] = True
        now[0] += 6 * 3600 * NS
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 0
        lag[0] = False
        now[0] += 6 * 3600 * NS
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 1
        assert _candidates(index, roots, world) == [(world.library, late)]
        assert _listed(index) == [str(late)]
        now[0] += 8 * DAY
        assert index.refresh(roots, lanes=1, background=True).full_listing
        assert _listed(index) == [str(late)]


def test_a_playlist_first_seen_by_the_weekly_full_listing_still_gets_the_catch_up(
    world: _World,
) -> None:
    # The parent's listing lags until the full listing lists Lists itself.
    roots = [ScanRoot(world.library)]
    now = [time.time_ns() + DAY]
    original = stat_entry(str(world.lists))

    def listings(path: str) -> list[Any]:
        entries = list_folder(path)
        if Path(path) == world.library:
            return [original if entry.name == world.lists.name else entry for entry in entries]
        return entries

    with closing(_db_index(world, lister=listings, clock_ns=lambda: now[0])) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        late = _late(world)
        for _ in range(3):
            now[0] += 6 * 3600 * NS
            index.refresh(roots, lanes=1, background=True)
            assert index.playlist_count == 0
        now[0] += 8 * DAY
        assert index.refresh(roots, lanes=1, background=True).full_listing
        assert _listed(index) == [str(late)]


@pytest.mark.parametrize("rename", [False, True], ids=["created", "renamed"])
def test_a_folder_changed_after_its_parent_was_listed_still_gets_the_catch_up(
    world: _World, rename: bool
) -> None:
    roots = [ScanRoot(world.library)]
    now = [time.time_ns() + DAY]
    after_listing = [False]
    late = world.library / "New lists" / "Late.m3u8"
    previous = world.library / "Old lists"
    if rename:
        previous.mkdir()

    def listings(path: str) -> list[Any]:
        entries = list_folder(path)
        if after_listing[0] and Path(path) == world.library:
            after_listing[0] = False
            if rename:
                previous.rename(late.parent)
            else:
                late.parent.mkdir()
            late.write_text(OLD_LINE, encoding="utf-8")
        return entries

    with closing(_db_index(world, lister=listings, clock_ns=lambda: now[0])) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        now[0] += 6 * 3600 * NS
        after_listing[0] = True
        index.refresh(roots, lanes=1, background=True)
        assert late.is_file() and index.playlist_count == 0
        now[0] += 6 * 3600 * NS
        index.refresh(roots, lanes=1, background=True)
        assert _candidates(index, roots, world) == [(world.library, late)]
        assert _listed(index) == [str(late)]


def test_a_folder_that_could_not_be_read_still_gets_the_catch_up(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    deny = [False]

    def listings(path: str) -> list[Any]:
        if deny[0] and Path(path) == world.lists:
            raise PermissionError("Synthetic folder temporarily unavailable")
        return list_folder(path)

    with closing(_db_index(world, lister=listings)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        late = _late(world)
        deny[0] = True
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 0
        deny[0] = False
        index.refresh(roots, lanes=1, background=True)
        assert _candidates(index, roots, world) == [(world.library, late)]
        assert _listed(index) == [str(late)]


def test_playlists_a_paused_check_read_still_get_the_catch_up(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    roots = [ScanRoot(world.library)]
    handled_late = [False]
    original = index_module._Check._handle_playlist
    late = world.lists / "A Late.m3u8"

    def handle(check: Any, task: Any, outcome: object) -> None:
        original(check, task, outcome)
        if Path(task.path) == late:
            handled_late[0] = True

    monkeypatch.setattr(index_module._Check, "_handle_playlist", handle)
    with closing(_db_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        _late(world, late.name)
        _late(world, "Z Other.m3u8", "Unrelated.mp3\n")
        with pytest.raises(index_module.PlaylistSearchPaused):
            index.refresh(roots, lanes=1, background=True, paused=lambda: handled_late[0])
        assert index.playlist_count == 1
        # The paused check's save already compared the playlist it read.
        assert _listed(index) == [str(late)]
        index.refresh(roots, lanes=1, background=True)
        assert _listed(index) == [str(late)]


def test_a_move_recorded_while_the_playlists_are_read_is_caught_up(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    move_while_reading = [False]
    late = world.lists / "Late.m3u8"

    def reader(path: str) -> Any:
        if move_while_reading[0] and Path(path) == late:
            move_while_reading[0] = False
            world.move()
        return index_module.read_playlist_keys(path)

    with closing(_db_index(world, reader=reader)) as index:
        index.refresh(roots, lanes=1, background=True)
        _late(world)
        move_while_reading[0] = True
        index.refresh(roots, lanes=1, background=True)
        assert not move_while_reading[0]
        assert catch_up.moved_files_since(world.factory, 0)[0] == 1
        assert _candidates(index, roots, world) == [(world.library, late)]
        index.refresh(roots, lanes=1, background=True)
        assert _listed(index) == [str(late)]


def test_a_history_that_cannot_be_read_keeps_the_playlists_for_the_next_save(
    world: _World,
) -> None:
    roots = [ScanRoot(world.library)]
    failing = [False]

    def moves(sequence: int | None) -> tuple[int | None, dict[str, str]]:
        if failing[0]:
            raise OSError("Synthetic database busy")
        return catch_up.moved_files_since(world.factory, sequence)

    store = _Store(world.recovery.parent / "synthetic-index.sqlite3")
    with closing(PlaylistIndex(store, moves_since=moves)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        late = _late(world)
        failing[0] = True
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 1 and _listed(index) == []
        failing[0] = False
        index.refresh(roots, lanes=1, background=True)
        assert _listed(index) == [str(late)]


def test_the_record_of_moves_ends_after_two_checks_that_saw_every_folder(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    with closing(_db_index(world)) as index:
        index.refresh(roots, lanes=1)
        world.move()
        index.refresh(roots, lanes=1)
        assert index.status()["moves_waiting"] == 1
        index.refresh(roots, lanes=1)
        assert index.status()["moves_waiting"] == 1
        index.refresh(roots, lanes=1)
        assert index.status()["moves_waiting"] == 0
        # A playlist found after that is not compared with the old move any more.
        _late(world)
        index.refresh(roots, lanes=1)
        assert _listed(index) == []


def test_background_checks_by_listings_keep_the_record_of_moves(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    with closing(_db_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        for _ in range(4):
            index.refresh(roots, lanes=1, background=True)
        assert index.status()["moves_waiting"] == 1


def test_the_record_of_moves_is_kept_in_the_cache_file(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    with closing(_db_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        index.refresh(roots, lanes=1, background=True)
        assert index.status()["moves_waiting"] == 1
    late = _late(world)
    with closing(_db_index(world)) as reopened:
        assert reopened.status()["moves_waiting"] == 1
        reopened.refresh(roots, lanes=1, background=True)
        assert _listed(reopened) == [str(late)]


# -- the list --------------------------------------------------------------------------------------


def _second_move(world: _World) -> Path:
    second_old = world.album / "Another old song.mp3"
    second_current = world.album / "Another current song.mp3"
    second_current.write_bytes(b"audio")
    with world.factory.begin() as session:
        session.add(
            InventoryRecordModel(
                id=2,
                path=str(second_current),
                normalized_path=normalize_path(second_current),
                filename=second_current.name,
                size_bytes=5,
                modified_time_ns=1,
                status="ok",
                discovered_at=datetime.now(UTC),
            )
        )
        session.flush()
        record_path_left(session, inventory_record_id=2, path=str(second_old), reason="apply")
    return second_old


def test_a_second_finding_keeps_the_first_old_place_still_named(world: _World) -> None:
    world.check()
    world.move()
    late = _late(world)
    world.check()
    assert catch_up.list_catch_up(world.factory)[0]["old_places"] == [str(world.old)]
    second_old = _second_move(world)
    late.write_text(f"{OLD_LINE}../Artist/Album/{second_old.name}\n", encoding="utf-8")
    world.check()
    [listed] = catch_up.list_catch_up(world.factory)
    assert sorted(listed["old_places"]) == sorted([str(world.old), str(second_old)])
    plan = catch_up.preview_catch_up(world.factory)
    assert len(plan.edits) == 1
    assert {entry.before for entry in plan.edits[0].entries} == {
        OLD_LINE.strip(),
        f"../Artist/Album/{second_old.name}",
    }


def test_an_old_place_the_playlist_no_longer_names_leaves_its_line(world: _World) -> None:
    world.check()
    world.move()
    late = _late(world)
    world.check()
    second_old = _second_move(world)
    # The person fixed the first line themselves and added a line with another old place.
    late.write_text(f"{NEW_LINE}../Artist/Album/{second_old.name}\n", encoding="utf-8")
    world.check()
    [listed] = catch_up.list_catch_up(world.factory)
    assert listed["old_places"] == [str(second_old)]
    # And fixed that one too: the playlist leaves the list.
    late.write_text(NEW_LINE, encoding="utf-8")
    world.check()
    assert catch_up.list_catch_up(world.factory) == []


def test_a_playlist_left_unchanged_does_not_come_back_when_it_is_edited(world: _World) -> None:
    world.check()
    world.move()
    late = _late(world)
    world.check()
    assert catch_up.leave_catch_up(world.factory) == 1
    late.write_text(f"{OLD_LINE}Unrelated.mp3\n", encoding="utf-8")
    world.check()
    assert catch_up.list_catch_up(world.factory) == []
    # Even when the line naming the old place is taken out and put back.
    late.write_text("Unrelated.mp3\n", encoding="utf-8")
    world.check()
    late.write_text(OLD_LINE, encoding="utf-8")
    world.check()
    assert catch_up.list_catch_up(world.factory) == []


def test_an_undone_catch_up_does_not_put_the_playlists_back_on_the_list(world: _World) -> None:
    result, playlists = _caught_up(world, "Late.m3u8")
    world.check()  # the index learns the caught-up playlist
    catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert playlists[0].read_text(encoding="utf-8") == OLD_LINE
    world.check()
    assert catch_up.list_catch_up(world.factory) == []


def test_a_completed_check_removes_a_deleted_folder_and_playlist(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    late = _late(world)
    with closing(_db_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 1
        late.unlink()
        world.lists.rmdir()
        index.refresh(roots, lanes=1, background=True)
        assert index.playlist_count == 0
    with closing(_db_index(world)) as reopened:
        assert reopened.status()["playlists"] == 0
        assert folder_key(str(world.lists)) not in reopened._state.folders


def test_a_recent_folder_is_listed_again_with_the_same_parent_stamp(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    prior = next(e for e in list_folder(str(world.library)) if e.name == world.lists.name)
    calls: list[str] = []

    def listings(path: str) -> list[Any]:
        calls.append(path)
        entries = list_folder(path)
        if Path(path) == world.library:
            return [prior if entry.name == world.lists.name else entry for entry in entries]
        return entries

    with closing(_db_index(world, lister=listings)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        late = _late(world)
        calls.clear()
        index.refresh(roots, lanes=1, background=True)
        assert str(world.lists) in calls
        assert _listed(index) == [str(late)]


# -- a failed save of the index ------------------------------------------------------------------


def test_a_save_after_a_failed_one_writes_everything_since_the_last_good_save(
    world: _World,
) -> None:
    roots = [ScanRoot(world.library)]
    now = [time.time_ns() + DAY]
    with closing(_db_index(world, clock_ns=lambda: now[0])) as index:
        index.refresh(roots, lanes=1)
        late = _late(world)
        path = index._store.path
        with closing(sqlite_library.connect(str(path))) as db:
            db.execute(
                "CREATE TRIGGER synthetic_store_failure BEFORE INSERT ON playlists "
                "BEGIN SELECT RAISE(ABORT, 'synthetic store failure'); END"
            )
            db.commit()
            generation = index._store.generation()
            index.refresh(roots, lanes=1)
            assert index.playlist_count == 1
            assert index._store.generation() == generation
            assert db.execute("SELECT count(*) FROM playlists").fetchone() == (0,)
            db.execute("DROP TRIGGER synthetic_store_failure")
            db.commit()
            index.refresh(roots, lanes=1)
            assert index._store.generation() > generation
    with closing(_db_index(world)) as reopened:
        assert reopened.status()["playlists"] == 1
        assert folder_key(str(late)) in reopened._state.playlists


# -- the Undo record -------------------------------------------------------------------------------


def _caught_up(world: _World, *names: str) -> tuple[catch_up.CatchUpResult, list[Path]]:
    world.check()
    world.move()
    playlists = [_late(world, name) for name in names]
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    assert result.changed == tuple(playlists)
    assert all(path.read_text(encoding="utf-8") == NEW_LINE for path in playlists)
    return result, playlists


def test_catch_up_never_changes_a_playlist_without_its_undo_record(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.check()
    world.move()
    late = _late(world)
    world.check()
    plan = catch_up.preview_catch_up(world.factory)

    def fail_receipt(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("Synthetic recovery directory write failure")

    monkeypatch.setattr(catch_up, "_write_receipt", fail_receipt)
    with pytest.raises(catch_up.CatchUpStopped) as failure:
        catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    assert not failure.value.result.changed
    assert late.read_text(encoding="utf-8") == OLD_LINE
    assert catch_up.list_catch_up(world.factory)
    assert "Undo record could not be saved" in failure.value.result.message
    # Nothing is left beside the playlist.
    assert sorted(path.name for path in world.lists.iterdir()) == ["Late.m3u8"]


def test_a_failed_update_of_the_undo_record_puts_that_playlist_back(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.check()
    world.move()
    first, second = _late(world, "A.m3u8"), _late(world, "B.m3u8")
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    real = catch_up._write_receipt
    calls = [0]

    def fourth_fails(*args: Any, **kwargs: Any) -> None:
        # The record is written before each playlist is replaced and after: A, A, B, then B's
        # "replaced" fails.
        calls[0] += 1
        if calls[0] == 4:
            raise OSError("Synthetic recovery directory write failure")
        real(*args, **kwargs)

    monkeypatch.setattr(catch_up, "_write_receipt", fourth_fails)
    with pytest.raises(catch_up.CatchUpStopped) as failure:
        catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    assert failure.value.result.changed == (first,)
    assert first.read_text(encoding="utf-8") == NEW_LINE
    assert second.read_text(encoding="utf-8") == OLD_LINE
    assert [Path(item["path"]).name for item in catch_up.list_catch_up(world.factory)] == ["B.m3u8"]
    monkeypatch.setattr(catch_up, "_write_receipt", real)
    undone = catch_up.undo_catch_up(
        world.factory, world.settings, failure.value.result.operation_id
    )
    assert undone.restored == (first,)
    assert first.read_text(encoding="utf-8") == OLD_LINE


def test_an_interrupted_catch_up_can_be_undone_from_its_record(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.check()
    world.move()
    first, second = _late(world, "A.m3u8"), _late(world, "B.m3u8")
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    real = catch_up._write_receipt

    class Interrupted(BaseException):
        pass

    def stop_after_first(recovery: Path, key: str, members: Any, **kwargs: Any) -> None:
        real(recovery, key, members, **kwargs)
        if len(members) == 1 and "state" not in members[0]:
            # The process ends right after the first playlist's change is recorded (T1014d:
            # only a recorded change can be undone).
            raise Interrupted

    monkeypatch.setattr(catch_up, "_write_receipt", stop_after_first)
    with pytest.raises(Interrupted):
        catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    monkeypatch.setattr(catch_up, "_write_receipt", real)
    assert first.read_text(encoding="utf-8") == NEW_LINE
    assert second.read_text(encoding="utf-8") == OLD_LINE
    # History has the catch-up's start, and its record names the playlist it replaced.
    [started] = [
        event
        for event in WorkflowActivityEventStore(world.factory).list_recent(limit=10)
        if event.source_path == catch_up.CATCH_UP_TITLE
    ]
    assert started.event_type == "STARTED"
    undone = catch_up.undo_catch_up(world.factory, world.settings, started.operation_id)
    assert undone.restored == (first,)
    assert first.read_text(encoding="utf-8") == OLD_LINE
    assert second.read_text(encoding="utf-8") == OLD_LINE


def test_a_stopped_catch_up_that_changed_playlists_offers_undo_in_activity(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application.activity_feed import _workflow_entries

    world.check()
    world.move()
    first, second = _late(world, "A.m3u8"), _late(world, "B.m3u8")
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    real = swaps.publish_playlist_swap

    def second_fails(swap: Any, operation_id: str) -> None:
        if swap.edit.path == second:
            raise OSError("Synthetic share error")
        real(swap, operation_id)

    monkeypatch.setattr(swaps, "publish_playlist_swap", second_fails)
    with pytest.raises(catch_up.CatchUpStopped) as failure:
        catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    operation_id = failure.value.result.operation_id
    assert failure.value.result.changed == (first,)
    entries, _runs, _older = _workflow_entries(world.factory)
    (row,) = [entry for entry in entries if entry.operation_ids == (operation_id,)]
    assert row.undo_operation_id == operation_id
    monkeypatch.setattr(swaps, "publish_playlist_swap", real)
    assert catch_up.undo_catch_up(world.factory, world.settings, operation_id).restored == (first,)


def test_a_failed_undone_mark_keeps_the_catch_up_and_its_undo(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, playlists = _caught_up(world, "A.m3u8", "B.m3u8")

    def fail_marker(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("Synthetic recovery directory write failure")

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", fail_marker)
        with pytest.raises(ValueError, match="Every playlist is caught up again"):
            catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert all(path.read_text(encoding="utf-8") == NEW_LINE for path in playlists)
    # Nothing of the Undo is left beside the playlists.
    assert sorted(path.name for path in world.lists.iterdir()) == ["A.m3u8", "B.m3u8"]
    undone = catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert len(undone.restored) == 2
    assert all(path.read_text(encoding="utf-8") == OLD_LINE for path in playlists)


def test_undo_refuses_a_changed_copy_without_restoring_any_playlist(world: _World) -> None:
    result, playlists = _caught_up(world, "A.m3u8", "B.m3u8")
    result.backups[-1].write_text(OLD_LINE.replace("Old", "Bad"), encoding="utf-8")
    with pytest.raises(ValueError, match=r"B.m3u8 is missing or changed"):
        catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert all(path.read_text(encoding="utf-8") == NEW_LINE for path in playlists)


def test_undo_after_the_recovery_folder_changed_uses_the_receipt_where_it_was_kept(
    world: _World,
) -> None:
    # 0.8.64 (T1014c): Undo and Activity find the receipt the same way: where it was kept, then
    # the recovery folder setting. Before, Undo looked only in the folder set now.
    result, [playlist] = _caught_up(world, "Late.m3u8")
    elsewhere = world.settings.model_copy(
        update={"backup_directory": str(world.recovery / "Other")}
    )
    catch_up.undo_catch_up(world.factory, elsewhere, result.operation_id)
    assert playlist.read_text(encoding="utf-8") == OLD_LINE


def test_undo_keeps_a_playlist_saved_while_it_runs(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, playlists = _caught_up(world, "A.m3u8", "B.m3u8")
    replacing = playlists[1]
    original = swaps.publish_playlist_swap
    latest = "Newly saved by the user.mp3\n"

    def write_before_publish(swap: Any, operation_id: str) -> None:
        if swap.edit.path == replacing:
            replacing.write_text(latest, encoding="utf-8")
        return original(swap, operation_id)

    monkeypatch.setattr(swaps, "publish_playlist_swap", write_before_publish)
    with pytest.raises(ValueError, match="could not be put back"):
        catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert playlists[0].read_text(encoding="utf-8") == NEW_LINE
    assert replacing.read_text(encoding="utf-8") == latest
