"""0.8.64 review fixes (T1014b): a stopped catch-up or Undo settles from its receipt.

The review's red cases, kept as regression tests:

* The receipt records each playlist's phase and the exact staged object. Undo puts back a
  playlist whose original was retired before its new bytes were published, and refuses a
  playlist that someone saved meanwhile, even with the very bytes the catch-up planned.
* An Undo stopped between playlists continues on the next try.
* Activity offers Undo from the receipt, not from History's wording: a catch-up stopped after
  it changed a playlist keeps its Undo, and an Undo whose mark was saved shows as undone.
* Every page of History's moves read in one save is compared with the playlists that save
  adds. After the cache file is lost, the moves of the last two weeks are looked up again. A
  cache of another format starts again without its old findings.
* Leave unchanged is for one move: a later move of the same song lists the playlist again, and
  Preview All keeps the choice.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_playlist_catch_up import _World

from beatneat.application import playlist_catch_up as catch_up
from beatneat.application import playlist_file_transactions as swaps
from beatneat.application import playlist_index as index_module
from beatneat.application.activity_feed import read_activity
from beatneat.application.playlist_index import PlaylistIndex, _Store
from beatneat.db import sqlite_library
from beatneat.db.inventory_path_history import inventory_path_history, record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import ScanRoot

OLD = "../Artist/Album/Old Song.mp3\n"
NEW = "../Artist/Album/New Song.mp3\n"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    index_module.forget_playlist_indexes()
    item = _World(tmp_path)
    try:
        yield item
    finally:
        index_module.forget_playlist_indexes()
        item.factory.kw["bind"].dispose()


class Interrupted(BaseException):
    """The process stops at a completed file or receipt step (nothing after it runs)."""


def _playlist(world: _World, name: str = "Late.m3u8", contents: str = OLD) -> Path:
    path = world.lists / name
    path.write_bytes(contents.encode())
    return path


def _cache(world: _World) -> Path:
    return world.recovery.parent / "synthetic-index.sqlite3"


def _index(world: _World, **options: Any) -> PlaylistIndex:
    return PlaylistIndex(
        _Store(_cache(world)),
        moves_since=options.pop(
            "moves_since", lambda sequence: catch_up.moved_files_since(world.factory, sequence)
        ),
        **options,
    )


def _listed(index: PlaylistIndex) -> dict[Path, tuple[str, ...]]:
    return {Path(record.path): tuple(record.old_paths) for _key, record in index.catch_up()}


def _pending(world: _World, *names: str) -> tuple[catch_up.CatchUpPlan, list[Path]]:
    world.check()
    world.move()
    playlists = [_playlist(world, name) for name in names]
    world.check()
    plan = catch_up.preview_catch_up(world.factory)
    assert plan.confirmation_id and len(plan.edits) == len(names)
    return plan, playlists


def _catch_up_id(world: _World) -> str:
    ids = {
        event.operation_id
        for event in WorkflowActivityEventStore(world.factory).list_recent(limit=10)
        if event.source_path == catch_up.CATCH_UP_TITLE
    }
    (operation_id,) = ids
    return operation_id


def _receipt(world: _World, operation_id: str) -> dict[str, Any]:
    path = world.recovery / "playlist-catch-up" / operation_id / catch_up.RECEIPT_NAME
    document: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


def _row(world: _World, operation_id: str) -> Any:
    [row] = [
        row for row in read_activity(world.factory).entries if operation_id in row.operation_ids
    ]
    return row


def _move_again(world: _World, source: Path, target: Path) -> None:
    source.rename(target)
    with world.factory.begin() as session:
        record_path_left(session, inventory_record_id=1, path=str(source), reason="apply")
        record = session.get(InventoryRecordModel, 1)
        assert record is not None
        record.path = str(target)
        record.normalized_path = normalize_path(target)
        record.filename = target.name


def _add_other_move(world: _World) -> Path:
    source = world.album / "Other old.mp3"
    target = world.album / "Other current.mp3"
    target.write_bytes(b"synthetic")
    with world.factory.begin() as session:
        session.add(
            InventoryRecordModel(
                id=2,
                path=str(target),
                normalized_path=normalize_path(target),
                filename=target.name,
                size_bytes=9,
                modified_time_ns=1,
                status="ok",
                discovered_at=datetime.now(UTC),
            )
        )
        session.flush()
        record_path_left(session, inventory_record_id=2, path=str(source), reason="apply")
    return source


# -- the receipt and Undo ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "boundary", ["before-retire", "after-retire", "after-publish", "after-receipt"]
)
def test_undo_settles_a_catch_up_stopped_at_every_step_of_a_replacement(
    world: _World, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    plan, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    original_retire = swaps._retire
    original_publish = swaps.publish_playlist_swap
    original_discard = swaps._discard_exact_stage

    def retire(snapshot: Any, operation_id: str) -> None:
        original_retire(snapshot, operation_id)
        if boundary == "after-retire" and snapshot.identity.path == second:
            raise Interrupted

    def publish(swap: Any, operation_id: str) -> None:
        if boundary == "before-retire" and swap.edit.path == second:
            raise Interrupted
        original_publish(swap, operation_id)
        if boundary == "after-publish" and swap.edit.path == second:
            raise Interrupted

    def discard(snapshot: Any, operation_id: str) -> None:
        if boundary == "after-receipt" and snapshot.identity.path == swaps.playlist_stage(
            plan.edits[1], operation_id, "prior"
        ):
            raise Interrupted
        original_discard(snapshot, operation_id)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "_retire", retire)
        patch.setattr(swaps, "publish_playlist_swap", publish)
        patch.setattr("beatneat.application.plex_nfo_transactions._discard_exact_stage", discard)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    operation_id = _catch_up_id(world)
    receipt = _receipt(world, operation_id)
    assert len(receipt["playlists"]) == 2
    # Each playlist's phase and the exact object staged for it.
    assert receipt["playlists"][1].get("state") == (
        None if boundary == "after-receipt" else "replacing"
    )
    assert set(receipt["playlists"][1]["swap"]) == {"before", "staged", "rollback"}
    assert first.read_bytes() == NEW.encode()
    if boundary == "after-retire":
        assert not second.exists()
        assert Path(receipt["playlists"][1]["backup"]).read_bytes() == OLD.encode()
    # Activity offers the Undo the receipt allows (for A, whose change it confirmed).
    assert _row(world, operation_id).undo_operation == "library.playlists.catch_up.undo"

    undo = catch_up.undo_catch_up(world.factory, world.settings, operation_id)

    assert first.read_bytes() == OLD.encode()
    if boundary == "after-publish":
        # T1014d: the receipt never confirmed B's change, so its Undo isn't available.
        assert second.read_bytes() == NEW.encode()
        assert undo.restored == (first,)
        assert "Undo isn't available for B.m3u8" in undo.message
    else:
        assert second.read_bytes() == OLD.encode()
        assert undo.restored == ((first,) if boundary == "before-retire" else (first, second))
    # No stage is left beside the playlists.
    assert sorted(path.name for path in world.lists.iterdir()) == ["A.m3u8", "B.m3u8"]
    assert _row(world, operation_id).outcome == "undone"


@pytest.mark.parametrize("owner_bytes", ["Unrelated.mp3\n", NEW], ids=["different", "same-as-plan"])
def test_undo_refuses_a_playlist_saved_after_a_stopped_catch_up_even_with_the_planned_bytes(
    world: _World, monkeypatch: pytest.MonkeyPatch, owner_bytes: str
) -> None:
    plan, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    original_publish = swaps.publish_playlist_swap

    def publish(swap: Any, operation_id: str) -> None:
        if swap.edit.path == second:
            raise Interrupted
        original_publish(swap, operation_id)

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", publish)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    assert second.read_bytes() == OLD.encode()
    replacement = second.with_suffix(".part")
    replacement.write_bytes(owner_bytes.encode())
    replacement.replace(second)
    with pytest.raises(ValueError, match=r"B\.m3u8 changed since the catch-up"):
        catch_up.undo_catch_up(world.factory, world.settings, _catch_up_id(world))
    assert first.read_bytes() == NEW.encode()
    assert second.read_bytes() == owner_bytes.encode()


def test_undo_refuses_a_caught_up_playlist_saved_again_with_the_same_bytes(world: _World) -> None:
    plan, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    replacement = second.with_suffix(".part")
    replacement.write_bytes(NEW.encode())
    replacement.replace(second)
    with pytest.raises(ValueError, match=r"B\.m3u8 changed since the catch-up"):
        catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)
    assert first.read_bytes() == second.read_bytes() == NEW.encode()


def test_an_undo_stopped_between_playlists_continues_on_the_next_try(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [first, second] = _pending(world, "A.m3u8", "B.m3u8")
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    original = swaps.publish_playlist_swap

    def publish(swap: Any, operation_id: str) -> None:
        original(swap, operation_id)
        if swap.edit.path == first:
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", publish)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)

    assert first.read_bytes() == OLD.encode()
    assert second.read_bytes() == NEW.encode()
    receipt = _receipt(world, result.operation_id)
    assert not receipt.get("undone_at")
    assert receipt["playlists"][0]["undo"]["state"] == "restoring"
    assert _row(world, result.operation_id).undo_operation == "library.playlists.catch_up.undo"

    undo = catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)

    assert first.read_bytes() == second.read_bytes() == OLD.encode()
    assert undo.restored == (first, second)
    assert [
        item["undo"]["state"] for item in _receipt(world, result.operation_id)["playlists"]
    ] == [
        "restored",
        "restored",
    ]
    assert sorted(path.name for path in world.lists.iterdir()) == ["A.m3u8", "B.m3u8"]


def test_activity_offers_undo_once_the_change_is_recorded_without_terminal_history(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [playlist] = _pending(world, "Late.m3u8")
    original = catch_up._write_receipt

    def write(recovery: Path, key: str, members: Any, **kwargs: Any) -> None:
        original(recovery, key, members, **kwargs)
        if "state" not in members[0]:
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", write)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    operation_id = _catch_up_id(world)
    assert _row(world, operation_id).undo_operation == "library.playlists.catch_up.undo"
    catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert playlist.read_bytes() == OLD.encode()


def test_activity_offers_no_undo_after_publication_the_receipt_never_confirmed(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [playlist] = _pending(world, "Late.m3u8")
    original = swaps.publish_playlist_swap

    def publish(swap: Any, operation_id: str) -> None:
        original(swap, operation_id)
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", publish)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    # T1014d: only a confirmed change offers Undo; this one stays, with its earlier copy kept.
    operation_id = _catch_up_id(world)
    assert _row(world, operation_id).undo_operation is None
    with pytest.raises(ValueError, match=r"Undo isn't available for Late\.m3u8"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)
    assert playlist.read_bytes() == NEW.encode()


def test_activity_offers_no_undo_when_a_stopped_catch_up_changed_nothing(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [playlist] = _pending(world, "Late.m3u8")

    def publish(swap: Any, operation_id: str) -> None:
        raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(swaps, "publish_playlist_swap", publish)
        with pytest.raises(Interrupted):
            catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    operation_id = _catch_up_id(world)
    assert playlist.read_bytes() == OLD.encode()
    assert _row(world, operation_id).undo_operation is None
    with pytest.raises(ValueError, match="changed no playlist"):
        catch_up.undo_catch_up(world.factory, world.settings, operation_id)


def test_activity_shows_an_undo_whose_mark_was_saved_as_undone(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan, [path] = _pending(world, "Late.m3u8")
    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)
    assert _row(world, result.operation_id).title == (
        "Caught up 1 playlist with the moved songs' new places"
    )
    original = catch_up._write_receipt

    def write(*args: Any, **kwargs: Any) -> None:
        original(*args, **kwargs)
        if kwargs.get("undone_at"):
            raise Interrupted

    with monkeypatch.context() as patch:
        patch.setattr(catch_up, "_write_receipt", write)
        with pytest.raises(Interrupted):
            catch_up.undo_catch_up(world.factory, world.settings, result.operation_id)

    assert path.read_bytes() == OLD.encode()
    assert _receipt(world, result.operation_id)["undone_at"]
    row = _row(world, result.operation_id)
    assert (row.outcome, row.undo_operation) == ("undone", None)


# -- the record of moves -----------------------------------------------------------------------


def test_every_page_of_history_read_in_a_save_is_compared_with_its_playlists(
    world: _World,
) -> None:
    roots = [ScanRoot(world.library)]
    asked: list[int | None] = []

    def moves(sequence: int | None) -> tuple[int | None, dict[str, str]]:
        asked.append(sequence)
        return catch_up.moved_files_since(world.factory, sequence, limit=2)

    with closing(_index(world, moves_since=moves)) as index:
        index.refresh(roots, lanes=1, background=True)
        with world.factory.begin() as session:
            for name in ("First history row.mp3", "Second history row.mp3"):
                record_path_left(
                    session, inventory_record_id=1, path=str(world.album / name), reason="apply"
                )
        world.move()
        playlist = _playlist(world)
        asked.clear()
        index.refresh(roots, lanes=1, background=True)
        # Both pages in the one save: the playlist it added is compared with the second.
        assert asked == [0, 2, 3]
        assert index.status()["moves_waiting"] == 3
        assert _listed(index) == {playlist: (str(world.old),)}


@pytest.mark.parametrize("discard", [False, True], ids=["reopen", "discard-cache"])
def test_a_move_survives_when_its_playlist_appears_after_the_cache_is_reopened_or_lost(
    world: _World, discard: bool
) -> None:
    roots = [ScanRoot(world.library)]
    with closing(_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        index.refresh(roots, lanes=1, background=True)
        assert index.status()["moves_waiting"] == 1
    if discard:
        _cache(world).unlink()
    playlist = _playlist(world)
    with closing(_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        assert _listed(index) == {playlist: (str(world.old),)}


def test_a_new_index_looks_up_only_the_moves_of_the_last_two_weeks(world: _World) -> None:
    with world.factory.begin() as session:
        session.execute(
            inventory_path_history.insert().values(
                inventory_record_id=1,
                normalized_path=normalize_path(world.old),
                path=str(world.old),
                reason="apply",
                recorded_at=datetime.now(UTC) - timedelta(days=catch_up.RECOVER_DAYS + 1),
            )
        )
    assert catch_up.moved_files_since(world.factory, None) == (1, {})
    world.move()
    assert catch_up.moved_files_since(world.factory, None) == (2, {str(world.old): str(world.new)})


def test_a_cache_of_another_format_starts_again_without_its_old_findings(world: _World) -> None:
    roots = [ScanRoot(world.library)]
    with closing(_index(world)) as index:
        index.refresh(roots, lanes=1, background=True)
        world.move()
        playlist = _playlist(world)
        index.refresh(roots, lanes=1, background=True)
        assert playlist in _listed(index)
    playlist.unlink()
    with closing(sqlite_library.connect(_cache(world))) as db:
        db.execute("UPDATE meta SET value = '1' WHERE name = 'format'")
        db.commit()
    with closing(_index(world)) as reopened:
        reopened.refresh(roots, lanes=1, background=True)
    with closing(_index(world)) as reopened:
        assert _listed(reopened) == {}
    with closing(sqlite_library.connect(_cache(world))) as db:
        assert db.execute("SELECT count(*) FROM catch_up").fetchone() == (0,)


# -- Leave unchanged ---------------------------------------------------------------------------


def test_leave_unchanged_is_for_the_move_not_a_later_move_from_the_same_place(
    world: _World,
) -> None:
    _plan, [playlist] = _pending(world, "Late.m3u8")
    assert catch_up.leave_catch_up(world.factory) == 1
    _move_again(world, world.new, world.old)
    playlist.write_text("Unrelated.mp3\n", encoding="utf-8")
    world.check()
    newest = world.album / "Newest Song.mp3"
    _move_again(world, world.old, newest)
    playlist.write_bytes(OLD.encode())
    world.check()
    [record] = catch_up.list_catch_up(world.factory)
    assert record["old_places"] == [str(world.old)]
    [edit] = catch_up.preview_catch_up(world.factory).edits
    assert edit.entries[0].after.endswith(newest.name)


def test_leave_unchanged_still_holds_for_the_same_move(world: _World) -> None:
    _plan, [playlist] = _pending(world, "Late.m3u8")
    assert catch_up.leave_catch_up(world.factory) == 1
    playlist.write_bytes((OLD + "Unrelated.mp3\n").encode())
    world.check()
    assert catch_up.list_catch_up(world.factory) == []


def test_preview_all_keeps_a_leave_choice_when_another_playlist_names_that_place(
    world: _World,
) -> None:
    _plan, [left, remaining] = _pending(world, "A.m3u8", "B.m3u8")
    assert catch_up.leave_catch_up(world.factory, [str(left)]) == 1
    other = _add_other_move(world)
    other_line = f"../Artist/Album/{other.name}\n"
    left.write_bytes((OLD + other_line).encode())
    world.check()
    listed = {Path(x["path"]): x["old_places"] for x in catch_up.list_catch_up(world.factory)}
    assert listed == {left: [str(other)], remaining: [str(world.old)]}
    [single] = catch_up.preview_catch_up(world.factory, [str(left)]).edits
    assert [entry.before for entry in single.entries] == [other_line.strip()]
    plan = catch_up.preview_catch_up(world.factory)
    [left_edit] = [edit for edit in plan.edits if edit.path == left]
    assert [entry.before for entry in left_edit.entries] == [other_line.strip()]

    result = catch_up.apply_catch_up(world.factory, world.settings, plan.confirmation_id)

    assert set(result.changed) == {left, remaining}
    assert left.read_bytes() == (OLD + "../Artist/Album/Other current.mp3\n").encode()
    assert remaining.read_bytes() == NEW.encode()
