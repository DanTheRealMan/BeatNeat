"""0.9.10: a playlist that can't be read or replaced at the moment of an Undo keeps the whole Undo
waiting. Nothing changes, the playlist is named, and the same Undo works later. Only a playlist
that is really gone, or whose folder was taken out of the Library, is left as it is. Synthetic
files, a temporary database and an in-process fake Plex."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_v0910w_chosen_removal import SONGS, Shelf
from tests.unit.automation.test_v0910w_chosen_removal import shelf as shelf  # the fixture
from tests.unit.automation.test_v0910w_partial_undo import (
    LINES,
    Undo,
    _duplicates,
    _left,
    _no_leftovers,
    _operations,
    _shared,
    both_tools,
)

from beatneat.application import (
    playlist_file_transactions,
    removal_playlist_undo,
    removal_playlists,
)
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

type Hold = Callable[[Path], Any]


@contextmanager
def _open_file(path: Path, sharing: int) -> Iterator[None]:
    """Another program has the file open (Windows)."""

    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 0x80000000, sharing, None, 3, 0, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()  # type: ignore[attr-defined]
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def _refused(path: Path) -> Iterator[None]:
    """The system refuses to open this file for a while."""

    real_read = removal_playlist_undo.read_sidecar_file

    def read(asked: Path, **options: Any) -> Any:
        if asked == path:
            raise PermissionError(13, "in use", str(path))
        return real_read(asked, **options)

    with pytest.MonkeyPatch.context() as scoped:
        scoped.setattr(removal_playlist_undo, "read_sidecar_file", read)
        yield


@contextmanager
def _away(path: Path) -> Iterator[None]:
    """The library folder of the playlist is away: a drive that is not connected."""

    folder = path.parent
    folder.rename(folder.with_name("Unplugged"))
    try:
        yield
    finally:
        folder.with_name("Unplugged").rename(folder)


_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing")
HOLDS = [
    pytest.param(lambda path: _open_file(path, 0), id="locked", marks=_windows),
    pytest.param(lambda path: _open_file(path, 3), id="can't be replaced", marks=_windows),
    pytest.param(_refused, id="refused"),
    pytest.param(_away, id="folder away"),
]


def _lists(shelf: Shelf, data: bytes = LINES) -> Path:
    """A playlist in a library folder of its own."""

    folder = shelf.base / "Lists"
    folder.mkdir()
    playlist = folder / "Evening.m3u8"
    playlist.write_bytes(
        b"".join(
            line if line.startswith(b"#") else b"../Music/" + line
            for line in data.splitlines(keepends=True)
        )
    )
    shelf.service.add_root(folder)
    return playlist


def _files(shelf: Shelf) -> dict[Path, bytes]:
    return {
        path: path.read_bytes()
        for folder in (shelf.music, shelf.base / "Recovery")
        for path in folder.rglob("*")
        if path.is_file()
    }


def _refusal(undo: Undo, shelf: Shelf, result: dict[str, Any]) -> str:
    """What an Undo says that has to wait. It answers nothing but that."""

    if undo is _duplicates:
        with pytest.raises(ValueError) as error:
            undo(shelf, result)
        return str(error.value)
    ids = list(_operations(result).values())
    plan = shelf.service.preview_recovery_restore(operation_ids=ids)
    assert (plan["confirmation_id"], plan["restorable"], plan["standing_refusals"]) == (
        None,
        [],
        [],
    )
    (waiting,) = plan["playlists_waiting"]
    assert waiting["path"] in waiting["message"] and waiting["message"] in plan["next_step"]
    with pytest.raises(ValueError) as error:
        shelf.service.execute_recovery_restore(operation_ids=ids, confirmation_id="0" * 64)
    assert waiting["message"] in str(error.value)
    return str(waiting["message"])


@both_tools
@pytest.mark.parametrize("hold", HOLDS)
def test_an_undo_waits_for_a_playlist_that_cant_be_opened_now(
    shelf: Shelf, undo: Undo, hold: Hold
) -> None:
    playlist = _lists(shelf)
    before = playlist.read_bytes()
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed, files = playlist.read_bytes(), _files(shelf)
    assert removed.count(b"Main") == 3 and result["files_removed"] == 6

    with hold(playlist):
        for _again in range(2):
            assert str(playlist) in _refusal(undo, shelf, result)
    assert _files(shelf) == files and playlist.read_bytes() == removed

    undone = undo(shelf, result)
    assert (len(undone["restored"]), undone["failed"], _left(undone)) == (6, [], set())
    assert playlist.read_bytes() == before
    _no_leftovers(shelf)


@pytest.mark.parametrize("hold", HOLDS)
def test_one_song_waits_for_its_playlist_too(shelf: Shelf, hold: Hold) -> None:
    playlist = _lists(shelf)
    before = playlist.read_bytes()
    phones = [shelf.of[song][1] for song in SONGS]
    plan = shelf.service.preview_library_delete(phones)
    done = shelf.service.execute_library_delete(phones, confirmation_id=plan["confirmation_id"])
    removed = playlist.read_bytes()
    operations = [str(each["operation_id"]) for each in done["completed"]]
    with hold(playlist), pytest.raises(ValueError, match=r"Evening\.m3u8"):
        shelf.service.restore_duplicate(operations[-1])
    assert not any(path.exists() for path in phones) and playlist.read_bytes() == removed
    for operation in reversed(operations):
        shelf.service.restore_duplicate(operation)
    assert playlist.read_bytes() == before


@pytest.mark.parametrize("hold", HOLDS)
def test_a_playlist_that_is_taken_after_the_question(shelf: Shelf, hold: Hold) -> None:
    playlist = _lists(shelf)
    before = playlist.read_bytes()
    result = shelf.remove(*map(shelf.chosen, SONGS))
    files = _files(shelf)
    ids = list(_operations(result).values())
    plan = shelf.service.preview_recovery_restore(operation_ids=ids)
    with hold(playlist), pytest.raises(ValueError, match=r"Evening\.m3u8"):
        shelf.service.execute_recovery_restore(
            operation_ids=ids, confirmation_id=str(plan["confirmation_id"])
        )
    assert _files(shelf) == files
    assert len(_shared(shelf, result)["restored"]) == 6
    assert playlist.read_bytes() == before


@both_tools
@pytest.mark.parametrize("moment", ["stage", "publish", "publish and stay"])
def test_a_playlist_that_is_taken_during_the_undo_is_no_standing_refusal(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, undo: Undo, moment: str
) -> None:
    """One held for an instant is finished at once. Otherwise the songs that failed come back at
    the next Undo, with their lines; one whose playlist was not replaced yet, at the next start."""

    playlist = _lists(shelf)
    before = playlist.read_bytes()
    result = shelf.remove(*map(shelf.chosen, SONGS))
    calls: list[object] = []

    def taken(real: Callable[..., Any]) -> Callable[..., Any]:
        def step(*arguments: Any, **options: Any) -> Any:
            calls.append(None)
            if len(calls) > 1:
                raise PermissionError(13, "in use", str(playlist))
            return real(*arguments, **options)

        return step

    with monkeypatch.context() as scoped:
        step = "prepare_playlist_swaps" if moment == "stage" else "publish_playlist_swap"
        scoped.setattr(removal_playlists, step, taken(getattr(removal_playlists, step)))
        if moment == "publish and stay":
            scoped.setattr(removal_playlists, "settle_review_playlist_swaps", lambda *_a, **_k: 0)
            scoped.setattr(removal_playlists, "_FINISH_PAUSES", (0.0,))
        first = undo(shelf, result)
    if moment == "publish":
        assert (len(first["restored"]), first["failed"]) == (6, [])
    elif moment == "publish and stay" and undo is _shared:
        # The batch must stop as soon as a restored song needs startup recovery.
        assert (len(first["restored"]), len(first["failed"])) == (1, 1)
        assert first["failed"][0]["recovery_required"] is True
        assert first["stop_reason"] == "unsafe_backup"
        assert first["file_counts"] == {"failed": 1, "skipped": 0, "not_started": 4}
    else:
        assert (len(first["restored"]), len(first["failed"])) == (4, 2)
    if moment == "publish and stay":
        assert all("at its next start" in each["message"] for each in first["failed"])
        with pytest.raises(ValueError, match="at its next start"):
            _duplicates(shelf, result)
        recover_media_transactions(shelf.service.session_factory)

    last = undo(shelf, result)
    assert last["failed"] == []
    if undo is _shared:
        assert last["plan"]["standing_refusals"] == []
    assert all(path.exists() for paths in shelf.of.values() for path in paths)
    assert playlist.read_bytes() == before
    store = DuplicateRecoveryEventStore(shelf.service.session_factory)
    assert store.pending_playlist_changes() == ()


@both_tools
@pytest.mark.skipif(sys.platform != "win32", reason="Windows keeps the name of an open file")
def test_a_scanner_that_holds_the_playlist_for_a_moment_costs_no_song(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, undo: Undo
) -> None:
    """It allows deletion, but the name stays taken until it lets go."""

    playlist = _lists(shelf)
    before = playlist.read_bytes()
    result = shelf.remove(*map(shelf.chosen, SONGS))
    held: list[threading.Thread] = []
    publish = removal_playlists.publish_playlist_swap

    def scanned(*arguments: Any) -> None:
        if not held:
            opened = threading.Event()

            def scan() -> None:
                with _open_file(playlist, 7):
                    opened.set()
                    time.sleep(0.5)

            held.append(threading.Thread(target=scan))
            held[0].start()
            assert opened.wait(10)
        publish(*arguments)

    monkeypatch.setattr(removal_playlists, "publish_playlist_swap", scanned)
    undone = undo(shelf, result)
    held[0].join()
    assert (len(undone["restored"]), undone["failed"]) == (6, [])
    assert playlist.read_bytes() == before
    _no_leftovers(shelf)


def test_what_a_person_saves_right_after_the_change_stays_and_the_next_start_settles_it(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch
) -> None:
    playlist = _lists(shelf)
    result = shelf.remove(shelf.chosen("Harbor"))
    note = playlist_file_transactions.playlist_written
    saved = b"#EXTM3U\n../Music/Main/Low Tide.mp3\n"

    def person(path: Path) -> None:
        path.write_bytes(saved)
        note(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(playlist_file_transactions, "playlist_written", person)
        _shared(shelf, result)
    assert playlist.read_bytes() == saved
    store = DuplicateRecoveryEventStore(shelf.service.session_factory)
    recover_media_transactions(shelf.service.session_factory)
    assert playlist.read_bytes() == saved
    assert store.pending_playlist_changes() == ()
    assert _shared(shelf, result)["failed"] == []
    assert all(path.exists() for path in shelf.of["Harbor"])
    assert playlist.read_bytes() == saved
    _no_leftovers(shelf)


@both_tools
def test_a_folder_taken_out_of_the_library_keeps_no_song_back(shelf: Shelf, undo: Undo) -> None:
    playlist = _lists(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed = playlist.read_bytes()
    shelf.service.remove_root(playlist.parent)
    undone = undo(shelf, result)
    assert (len(undone["restored"]), undone["failed"]) == (6, [])
    assert _left(undone) == {("Evening.m3u8", "playlist_out_of_reach")}
    assert playlist.read_bytes() == removed


@both_tools
def test_a_deleted_folder_of_playlists_keeps_no_song_back(shelf: Shelf, undo: Undo) -> None:
    folder = shelf.music / "Lists"
    folder.mkdir()
    (folder / "Deep.m3u8").write_bytes(b"../Phone/Harbor.mp3\n")
    shelf.service.scan(roots=[shelf.music])
    result = shelf.remove(*map(shelf.chosen, SONGS))
    (folder / "Deep.m3u8").unlink()
    os.rmdir(folder)
    undone = undo(shelf, result)
    assert (len(undone["restored"]), undone["failed"]) == (6, [])
    assert _left(undone) == {("Deep.m3u8", "playlist_missing")}
