"""0.8.64: Playlists to catch up: the record of moves, the finding, Preview, Apply and Leave.

A playlist added or changed outside the moving songs' folders after the last whole check can
still name a song's old place after the Apply. The record of moves is History's moved files
(``inventory_path_history``, no new table in the library database); the next whole check finds
the playlist, and the catch-up is offered with a preview and a click.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from beatneat.application.playlist_catch_up import (
    CATCH_UP_TITLE,
    RECEIPT_NAME,
    apply_catch_up,
    leave_catch_up,
    list_catch_up,
    moved_files_since,
    preview_catch_up,
    undo_catch_up,
)
from beatneat.application.playlist_check import run_whole_check
from beatneat.application.playlist_index import forget_playlist_indexes, playlist_index_for
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inventory_path_history import record_path_left
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import RootRepository, normalize_path
from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore
from beatneat.domain.scope import ScanRoot


class _World:
    def __init__(self, tmp_path: Path) -> None:
        self.library = tmp_path / "Library"
        self.album = self.library / "Artist" / "Album"
        self.album.mkdir(parents=True)
        self.lists = self.library / "Lists"
        self.lists.mkdir()
        self.old = self.album / "Old Song.mp3"
        self.new = self.album / "New Song.mp3"
        self.new.write_bytes(b"audio")
        self.recovery = tmp_path / "Recovery"
        self.settings = UserSettings(
            playlist_files_follow_changes=True,
            playlist_index_enabled=True,
            backup_directory=str(self.recovery),
        )
        self.factory: SessionFactory = create_session_factory(
            create_database(tmp_path / "inventory.sqlite3")
        )
        with self.factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(self.library), available=True)
            session.add(
                InventoryRecordModel(
                    id=1,
                    path=str(self.new),
                    normalized_path=normalize_path(self.new),
                    filename=self.new.name,
                    size_bytes=5,
                    modified_time_ns=1,
                    status="ok",
                    discovered_at=datetime.now(UTC),
                )
            )

    def move(self) -> None:
        """History's row of the song's move (as an Apply records it)."""

        with self.factory.begin() as session:
            record_path_left(session, inventory_record_id=1, path=str(self.old), reason="apply")

    def check(self) -> None:
        assert run_whole_check(self.factory, self.settings).state == "done"


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    forget_playlist_indexes()
    try:
        yield _World(tmp_path)
    finally:
        forget_playlist_indexes()


def _found(world: _World) -> Path:
    world.check()
    world.move()
    late = world.lists / "Late.m3u8"
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    world.check()
    return late


def test_the_record_of_moves_is_historys_moved_files(world: _World) -> None:
    # A new index starts the record now; with no move yet, the first move is looked for.
    assert moved_files_since(world.factory, None) == (0, {})
    world.move()
    latest, moved = moved_files_since(world.factory, 0)
    assert latest == 1 and moved == {str(world.old): str(world.new)}
    assert moved_files_since(world.factory, latest) == (1, {})
    # A place another library file holds now is not an old place.
    with world.factory.begin() as session:
        session.add(
            InventoryRecordModel(
                id=2,
                path=str(world.old),
                normalized_path=normalize_path(world.old),
                filename=world.old.name,
                size_bytes=5,
                modified_time_ns=1,
                status="ok",
                discovered_at=datetime.now(UTC),
            )
        )
    assert moved_files_since(world.factory, 0) == (1, {})


def test_a_late_playlist_is_found_previewed_and_caught_up_with_a_copy(world: _World) -> None:
    late = _found(world)
    listed = list_catch_up(world.factory)
    assert [Path(item["path"]).name for item in listed] == ["Late.m3u8"]
    assert listed[0]["old_places"] == [str(world.old)]

    plan = preview_catch_up(world.factory)
    document = plan.document()
    assert document["executable"] and document["confirmation_id"]
    [playlist] = document["playlists"]
    assert playlist["path"] == str(late)
    assert playlist["entries"] == [
        {
            "line": 2,
            "before": "../Artist/Album/Old Song.mp3",
            "after": "../Artist/Album/New Song.mp3",
        }
    ]
    with pytest.raises(ValueError, match="preview them again"):
        apply_catch_up(world.factory, world.settings, "not-the-preview")
    assert "Old Song.mp3" in late.read_text(encoding="utf-8")

    result = apply_catch_up(world.factory, world.settings, document["confirmation_id"])

    assert result.changed == (late,)
    assert late.read_text(encoding="utf-8") == "#EXTM3U\n../Artist/Album/New Song.mp3\n"
    [backup] = result.backups
    assert backup.is_file() and world.recovery in backup.parents
    assert "Old Song.mp3" in backup.read_text(encoding="utf-8")
    assert list_catch_up(world.factory) == []
    events = [
        event
        for event in WorkflowActivityEventStore(world.factory).list_recent(limit=10)
        if event.source_path == CATCH_UP_TITLE
    ]
    assert {event.event_type for event in events} == {"STARTED", "COMPLETED"}
    assert any("Caught up 1 playlist" in event.message for event in events)


def test_a_playlist_changed_after_the_preview_is_refused(world: _World) -> None:
    late = _found(world)
    plan = preview_catch_up(world.factory)
    late.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\nOther.mp3\n", encoding="utf-8")
    with pytest.raises(ValueError):
        apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    assert "Old Song.mp3" in late.read_text(encoding="utf-8")


def test_leave_unchanged_takes_playlists_off_the_list(world: _World) -> None:
    late = _found(world)
    before = late.read_bytes()
    assert leave_catch_up(world.factory, [str(late)]) == 1
    assert list_catch_up(world.factory) == []
    assert late.read_bytes() == before


def test_a_playlist_a_later_apply_carried_has_nothing_left_to_change(world: _World) -> None:
    late = _found(world)
    late.write_text("#EXTM3U\n../Artist/Album/New Song.mp3\n", encoding="utf-8")
    plan = preview_catch_up(world.factory)
    assert not plan.edits and plan.settled
    assert plan.document()["executable"] is False
    playlist_index_for(world.factory).forget_catch_up(plan.settled)
    assert list_catch_up(world.factory) == []


def test_an_unchanged_older_playlist_is_never_listed(world: _World) -> None:
    older = world.lists / "Older.m3u8"
    older.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    world.check()
    world.move()
    world.check()
    assert list_catch_up(world.factory) == []


# -- Undo ---------------------------------------------------------------------------------------


def _caught_up(world: _World) -> tuple[Path, str, bytes]:
    late = _found(world)
    before = late.read_bytes()
    plan = preview_catch_up(world.factory)
    result = apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    return late, result.operation_id, before


def test_undo_puts_each_playlist_back_from_its_copy_and_history_shows_it(world: _World) -> None:
    from beatneat.application.activity_feed import TOOL_UNDO_OPERATIONS, _workflow_entries

    late, operation_id, before = _caught_up(world)
    receipt = world.recovery / "playlist-catch-up" / operation_id / RECEIPT_NAME
    assert receipt.is_file()
    # Activity: the catch-up's row offers the tool Undo.
    entries, _runs, _older = _workflow_entries(world.factory)
    (row,) = [entry for entry in entries if entry.operation_ids == (operation_id,)]
    assert row.title == "Caught up 1 playlist with the moved songs' new places"
    assert row.undo_operation == TOOL_UNDO_OPERATIONS["playlist_catch_up"]
    assert row.undo_operation_id == operation_id and row.writes_files

    undone = undo_catch_up(world.factory, world.settings, operation_id)

    assert late.read_bytes() == before
    assert undone.restored == (late,)
    assert undone.message.startswith("Put back 1 playlist as it was before the catch-up")
    entries, _runs, _older = _workflow_entries(world.factory)
    (row,) = [entry for entry in entries if entry.operation_ids == (operation_id,)]
    assert row.outcome == "undone" and row.undo_operation is None
    (undo_row,) = [entry for entry in entries if entry.operation_ids == (undone.operation_id,)]
    assert undo_row.title == "Undid a playlist catch-up"
    # Once only.
    with pytest.raises(ValueError, match="undone already"):
        undo_catch_up(world.factory, world.settings, operation_id)
    assert late.read_bytes() == before


def test_undo_refuses_a_playlist_changed_since_the_catch_up_and_names_it(world: _World) -> None:
    late, operation_id, _before = _caught_up(world)
    late.write_text("#EXTM3U\n../Artist/Album/New Song.mp3\nMine.mp3\n", encoding="utf-8")
    changed = late.read_bytes()
    with pytest.raises(ValueError) as refused:
        undo_catch_up(world.factory, world.settings, operation_id)
    assert str(refused.value) == (
        "Not undone: Late.m3u8 changed since the catch-up. Nothing was changed."
    )
    assert late.read_bytes() == changed


def test_undo_refuses_a_missing_copy_and_an_unknown_catch_up(world: _World) -> None:
    late, operation_id, _before = _caught_up(world)
    after = late.read_bytes()
    for copy in (world.recovery / "playlist-catch-up" / operation_id / "playlists").iterdir():
        copy.unlink()
    with pytest.raises(ValueError, match=r"the earlier copy of Late.m3u8 is missing or changed"):
        undo_catch_up(world.factory, world.settings, operation_id)
    assert late.read_bytes() == after
    with pytest.raises(ValueError, match="no longer in the recovery folder"):
        undo_catch_up(world.factory, world.settings, "0" * 32)
    with pytest.raises(ValueError, match="operation ID"):
        undo_catch_up(world.factory, world.settings, "not-an-id")


def test_an_undo_that_fails_part_way_catches_up_the_restored_playlists_again(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.application import playlist_file_transactions

    world.check()
    world.move()
    first = world.lists / "A.m3u8"
    second = world.lists / "B.m3u8"
    for playlist in (first, second):
        playlist.write_text("#EXTM3U\n../Artist/Album/Old Song.mp3\n", encoding="utf-8")
    world.check()
    plan = preview_catch_up(world.factory)
    result = apply_catch_up(world.factory, world.settings, plan.confirmation_id or "")
    caught_up = {path: path.read_bytes() for path in (first, second)}
    real = playlist_file_transactions.publish_playlist_swap
    calls = 0

    def second_fails(swap, operation_id):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("Synthetic share error")
        return real(swap, operation_id)

    monkeypatch.setattr(playlist_file_transactions, "publish_playlist_swap", second_fails)
    with pytest.raises(ValueError, match="Every playlist is caught up again"):
        undo_catch_up(world.factory, world.settings, result.operation_id)
    assert {path: path.read_bytes() for path in (first, second)} == caught_up
    # The catch-up can still be undone.
    monkeypatch.setattr(playlist_file_transactions, "publish_playlist_swap", real)
    undone = undo_catch_up(world.factory, world.settings, result.operation_id)
    assert set(undone.restored) == {first, second}
    assert "Old Song.mp3" in first.read_text(encoding="utf-8")
