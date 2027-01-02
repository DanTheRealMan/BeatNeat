"""0.9.13: what was recorded before a music folder moved is read for the new place.

A removed song comes back there. An older change says why its Undo can't. Playlists and decisions
follow. Synthetic files, a temporary database and an in-process fake Plex."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.moved_folder_world import remember, take_over_folder
from tests.unit.automation.test_v0910w_chosen_removal import SONGS, Shelf
from tests.unit.automation.test_v0910w_chosen_removal import shelf as shelf  # the fixture
from tests.unit.automation.test_v0910w_partial_undo import Undo, _left, both_tools

from beatneat.application.backup_copies import BackupCopy
from beatneat.application.kodi_playlist_repair import _previous_song
from beatneat.application.moved_restores import moved_note
from beatneat.application.playlist_check import run_whole_check
from beatneat.application.playlist_index import forget_playlist_indexes
from beatneat.db.moved_places import MovedPlaces, earlier_places
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot


def _moved(shelf: Shelf) -> Path:
    """The music folder gets another name, and BeatNeat takes it over."""

    old, new = shelf.music, shelf.base / "New drive" / "Songs"
    remember(shelf.service, *(path for paths in shelf.of.values() for path in paths if _is(path)))
    new.parent.mkdir()
    old.rename(new)
    result = take_over_folder(shelf.service, old, new)
    assert result["state"] == "taken" and result["left_out"] == 0, result
    shelf.music = new
    return new


def _is(path: Path) -> bool:
    return path.is_file()


@both_tools
def test_a_removed_song_comes_back_at_the_new_place(shelf: Shelf, undo: Undo) -> None:
    old = shelf.music
    playlist = old / "Evening.m3u8"
    playlist.write_bytes(b"#EXTM3U\r\nPhone/Low Tide.mp3\r\nMain/Harbor.mp3\r\n")
    _main, phone, loose = shelf.of["Low Tide"]
    data = {path.name + path.parent.name: path.read_bytes() for path in (phone, loose)}
    result = shelf.remove(shelf.chosen("Low Tide"))
    assert result["files_removed"] == 2
    new = _moved(shelf)
    lines = (new / "Evening.m3u8").read_bytes()
    assert b"Main" in lines and b"Phone" not in lines

    undone = undo(shelf, result)
    assert undone["failed"] == [], undone
    back = [new / path.relative_to(old) for path in (phone, loose)]
    assert sorted(Path(row["path"]) for row in undone["restored"]) == sorted(back)
    assert {path.name + path.parent.name: path.read_bytes() for path in back} == data
    assert not old.exists(), "nothing appears at the old place"
    # Its line in the playlist named the old folder, so the person is told instead.
    assert (new / "Evening.m3u8").read_bytes() == lines
    assert _left(undone) == {("Evening.m3u8", "playlist_folder_moved")}
    with shelf.service.session_factory() as session:
        for path in back:
            record = InventoryRepository(session).get_by_path(path)
            assert record is not None and record.status == "ok"
        assert [root.path for root in RootRepository(session).list_roots()] == [new]


@both_tools
def test_a_restore_at_the_new_place_never_replaces_a_file(shelf: Shelf, undo: Undo) -> None:
    old = shelf.music
    _main, phone, _loose = shelf.of["Harbor"]
    result = shelf.remove(shelf.chosen("Harbor"))
    new = _moved(shelf)
    other = new / phone.relative_to(old)
    other.write_bytes(b"another file")
    undone = undo(shelf, result)
    assert [Path(row["path"]).name for row in undone["failed"]] == [phone.name]
    assert other.read_bytes() == b"another file"


def test_an_older_change_says_why_its_undo_cannot(shelf: Shelf) -> None:
    service = shelf.service
    service.update_settings({"path_update_mode": "standardized"})
    source = shelf.of["Harbor"][0]
    plan = service.preview_filename_rename([source])
    (change,) = plan["changes"]
    renamed = service.execute_filename_rename([source], confirmation_id=plan["confirmation_id"])
    target = Path(change["target"])
    shelf.of["Harbor"] = (target, *shelf.of["Harbor"][1:])
    old = shelf.music
    new = _moved(shelf)
    here = new / target.relative_to(old)
    before = here.read_bytes()
    with pytest.raises(Exception, match="undo changes from before it moved") as refused:
        service.undo_filename_rename(renamed["operation_id"])
    assert str(new) in str(refused.value)
    assert here.read_bytes() == before and not old.exists()


def test_a_song_from_a_backup_copy_comes_back_at_the_new_place(shelf: Shelf) -> None:
    old = shelf.music
    phone = shelf.of["Harbor"][1]
    data, facts = phone.read_bytes(), phone.stat()
    result = shelf.remove(shelf.chosen("Harbor"))
    (operation,) = (
        str(entry["operation_id"])
        for group in result["groups"]
        for entry in group["removed"]
        if Path(entry["path"]) == phone
    )
    mirror = shelf.base / "Backup" / "Harbor.mp3"
    mirror.parent.mkdir()
    mirror.write_bytes(data)
    new = _moved(shelf)
    copy = BackupCopy(
        str(mirror),
        str(mirror.parent),
        facts.st_size,
        mirror.stat().st_mtime_ns,
        hashlib.sha256(data).hexdigest(),
        "size_and_sha256",
    )
    answer = shelf.service.restore_duplicate_from_backup(operation, copy)
    here = new / phone.relative_to(old)
    assert Path(answer["path"]) == here and here.read_bytes() == data
    assert mirror.read_bytes() == data and not old.exists()
    with shelf.service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(here)
        assert record is not None and record.status == "ok"


def test_the_reason_names_the_folder_of_today(shelf: Shelf) -> None:
    first, sessions = shelf.music, shelf.service.session_factory
    message = f"The file {first / 'Main' / 'Harbor.mp3'} is not there."
    assert moved_note(sessions, message) is None
    second = _moved(shelf)
    note = moved_note(sessions, message)
    assert note is not None and str(second) in note
    assert moved_note(sessions, f"{message} {note}") is None, "it is said once"
    assert moved_note(sessions, "The disk is full.") is None
    # Moved again, and back to the first place.
    third = shelf.base / "Third"
    second.rename(third)
    take_over_folder(shelf.service, second, third)
    note = moved_note(sessions, message)
    assert note is not None and str(third) in note and str(second) not in note
    third.rename(first)
    take_over_folder(shelf.service, third, first)
    assert moved_note(sessions, message) is None


def test_the_place_of_today(shelf: Shelf) -> None:
    old = shelf.music
    kept, phone, _loose = shelf.of["Harbor"]
    shelf.remove(shelf.chosen("Harbor"))
    before = datetime.now(UTC)
    new = _moved(shelf)
    after = datetime.now(UTC) + timedelta(seconds=1)
    with shelf.service.session_factory() as session:
        places = MovedPlaces(session)
        assert bool(places)
        for path in (kept, phone, old / "Main" / "cover.jpg", old / "Main"):
            assert places.now(path, before) == new / path.relative_to(old)
            assert places.now(path, after) == path, "it was recorded after the takeover"
        assert places.now(old, before) == new
        assert places.now(shelf.base / "Musical" / "a.mp3", before) == (
            shelf.base / "Musical" / "a.mp3"
        )
        record = InventoryRepository(session).get_by_path(new / "Main" / "Harbor.mp3")
        assert record is not None
        found = earlier_places(session, {record.id: str(record.path)})
        assert found == {record.id: {str(kept), str(new / "Main" / "Harbor.mp3")}}
        # Renamed since: a decision about the old name is no longer about this one.
        assert earlier_places(session, {record.id: str(new / "Other.mp3")}) == {
            record.id: {str(new / "Other.mp3")}
        }


def test_playlists_elsewhere_catch_up(shelf: Shelf) -> None:
    """A playlist with full paths names the old folder. Playlists to catch up finds the songs."""

    lists, old = shelf.base / "Lists", shelf.music
    lists.mkdir()
    playlist = lists / "Road.m3u8"
    songs = [shelf.of[song][0] for song in SONGS]
    playlist.write_bytes("".join(f"{path}\r\n" for path in songs).encode())
    service = shelf.service
    service.add_root(lists)
    service.update_settings({"playlist_index_enabled": True, "playlist_files_follow_changes": True})
    new = _moved(shelf)
    forget_playlist_indexes()
    try:
        assert run_whole_check(service.session_factory, service._settings()).state == "done"
        plan = service.invoke("library.playlists.catch_up.preview", {})
        service.invoke(
            "library.playlists.catch_up.apply", {"confirmation_id": plan["confirmation_id"]}
        )
    finally:
        forget_playlist_indexes()
    now = [str(new / path.relative_to(old)) for path in songs]
    assert playlist.read_text(encoding="utf-8").splitlines() == now


def test_a_saved_version_of_a_kodi_playlist_finds_the_songs(shelf: Shelf) -> None:
    source = shelf.of["Harbor"][0]
    new = _moved(shelf)
    roots = (ScanRoot(new),)
    with shelf.service.session_factory() as session:
        move, problem = _previous_song(session, source, roots, renamed_only=True)
    assert problem == "" and move is not None
    assert move.path == new / "Main" / "Harbor.mp3"
