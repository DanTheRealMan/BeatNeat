"""0.9.10: a recovery copy that is gone keeps no other song back, also when one playlist file links
them all. The playlist gets the lines of the songs that came back; what can't be put right is left
as it is and named. The same for Undo in Fingerprint look-alikes and Activity, and for the restore
of Duplicates. Synthetic files, a temporary database and an in-process fake Plex."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from tests.unit.automation.test_v0910w_chosen_removal import SONGS, Shelf
from tests.unit.automation.test_v0910w_chosen_removal import shelf as shelf  # the fixture

from beatneat.application import removal_playlists
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

LINES = b"#EXTM3U\r\nPhone/Harbor.mp3\r\nPhone\\Low Tide.mp3\r\nPhone/Paper Moons.mp3\r\n"
type Undo = Callable[[Shelf, dict[str, Any]], dict[str, Any]]


def _operations(result: dict[str, Any]) -> dict[Path, str]:
    return {
        Path(entry["path"]): str(entry["operation_id"])
        for group in result["groups"]
        for entry in group["removed"]
    }


def _shared(shelf: Shelf, result: dict[str, Any]) -> dict[str, Any]:
    """Undo of the page and of Activity. What its preview can't bring back counts as failed."""

    ids = list(_operations(result).values())
    plan = shelf.service.preview_recovery_restore(operation_ids=ids)
    if plan["confirmation_id"] is None:
        return {"restored": [], "failed": plan["refused"], "plan": plan}
    done = shelf.service.execute_recovery_restore(
        operation_ids=ids, confirmation_id=str(plan["confirmation_id"])
    )
    return {**done, "failed": [*plan["refused"], *done["failed"]], "plan": plan}


def _duplicates(shelf: Shelf, result: dict[str, Any]) -> dict[str, Any]:
    return shelf.service.restore_duplicate_copies(str(result["run_id"]))


both_tools = pytest.mark.parametrize(
    "undo", [_shared, _duplicates], ids=["look-alikes and activity", "duplicates"]
)


def _recovery_copy(shelf: Shelf, operation_id: str) -> Path:
    store = DuplicateRecoveryEventStore(shelf.service.session_factory)
    details = cast(dict[str, Any], store.load_operation(operation_id)[-1].payload["details"])
    return Path(details["recovery_path"])


def _lose(shelf: Shelf, result: dict[str, Any], path: Path) -> Callable[[], None]:
    """Take a recovery copy away. The answer puts it back."""

    copy = _recovery_copy(shelf, _operations(result)[path])
    away = copy.with_name("elsewhere")
    copy.rename(away)
    return lambda: cast(None, away.rename(copy))


def _with_lines(removed: bytes, stay: Sequence[int]) -> bytes:
    """The playlist as it was, but for the lines of these songs."""

    now, before = removed.splitlines(keepends=True), LINES.splitlines(keepends=True)
    return b"".join(now[n] if n - 1 in stay else line for n, line in enumerate(before))


def _left(undone: dict[str, Any]) -> set[tuple[str, str]]:
    return {
        (Path(each["path"]).name, each["code"])
        for item in undone["restored"]
        for each in item.get("playlists_left", ())
    }


def _playlist(shelf: Shelf, data: bytes = LINES) -> Path:
    playlist = shelf.music / "Evening.m3u8"
    playlist.write_bytes(data)
    return playlist


def _no_leftovers(shelf: Shelf) -> None:
    recovery = shelf.base / "Recovery"
    assert not [path for path in recovery.rglob("undo-*")]
    # The copies that BeatNeat prepares beside a playlist, also in a folder of playlists.
    assert not list(shelf.base.rglob("*.part"))


@both_tools
@pytest.mark.parametrize("lost", [0, 1, 2])
def test_a_lost_copy_keeps_no_other_song_back(shelf: Shelf, undo: Undo, lost: int) -> None:
    playlist = _playlist(shelf)
    before = {path: path.read_bytes() for paths in shelf.of.values() for path in paths[1:]}
    result = shelf.remove(*map(shelf.chosen, SONGS))
    assert result["files_removed"] == 6
    removed = playlist.read_bytes()
    assert removed.count(b"Main") == 3
    gone = shelf.of[SONGS[lost]][1]
    put_back = _lose(shelf, result, gone)

    first = undo(shelf, result)
    assert len(first["restored"]) == 5
    assert [Path(each["path"]) for each in first["failed"]] == [gone]
    assert {path for path in before if path.exists()} == set(before) - {gone}
    assert playlist.read_bytes() == _with_lines(removed, [lost])
    assert _left(first) == set()
    _no_leftovers(shelf)

    # Nothing more can come back now, and nothing changes.
    again = undo(shelf, result)
    assert (again["restored"], len(again["failed"])) == ([], 1)
    assert playlist.read_bytes() == _with_lines(removed, [lost])

    put_back()
    last = undo(shelf, result)
    assert ([Path(each["path"]) for each in last["restored"]], last["failed"]) == ([gone], [])
    assert playlist.read_bytes() == LINES
    assert {path: path.read_bytes() for path in before} == before
    _no_leftovers(shelf)


@both_tools
def test_two_lost_copies(shelf: Shelf, undo: Undo) -> None:
    playlist = _playlist(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed = playlist.read_bytes()
    back = [_lose(shelf, result, shelf.of[SONGS[lost]][1]) for lost in (0, 2)]
    assert len(undo(shelf, result)["restored"]) == 4
    assert playlist.read_bytes() == _with_lines(removed, [0, 2])
    back[0]()
    assert len(undo(shelf, result)["restored"]) == 1
    assert playlist.read_bytes() == _with_lines(removed, [2])
    back[1]()
    assert len(undo(shelf, result)["restored"]) == 1
    assert playlist.read_bytes() == LINES


@both_tools
def test_the_only_song_of_a_playlist_is_the_lost_one(shelf: Shelf, undo: Undo) -> None:
    playlist = _playlist(shelf, b"Phone/Low Tide.mp3\n")
    _main, phone, loose = shelf.of["Low Tide"]
    result = shelf.remove(shelf.chosen("Low Tide"))
    removed = playlist.read_bytes()
    put_back = _lose(shelf, result, phone)
    first = undo(shelf, result)
    assert [Path(each["path"]) for each in first["restored"]] == [loose]
    assert loose.exists() and not phone.exists() and playlist.read_bytes() == removed
    put_back()
    assert len(undo(shelf, result)["restored"]) == 1
    assert phone.exists() and playlist.read_bytes() == b"Phone/Low Tide.mp3\n"


@pytest.mark.parametrize("song", SONGS)
def test_one_song_of_three_can_be_undone_alone(shelf: Shelf, song: str) -> None:
    playlist = _playlist(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed = playlist.read_bytes()
    phone = shelf.of[song][1]
    shelf.service.restore_duplicate(_operations(result)[phone])
    assert phone.exists()
    assert playlist.read_bytes() == _with_lines(
        removed, [number for number, each in enumerate(SONGS) if each != song]
    )
    assert _shared(shelf, result)["failed"] == []
    assert playlist.read_bytes() == LINES


@both_tools
def test_a_new_removal_after_a_partial_undo_can_be_undone(shelf: Shelf, undo: Undo) -> None:
    playlist = _playlist(shelf)
    first = shelf.remove(*map(shelf.chosen, SONGS))
    removed = playlist.read_bytes()
    put_back = _lose(shelf, first, shelf.of["Low Tide"][1])
    undo(shelf, first)
    partial = playlist.read_bytes()

    second = shelf.remove(shelf.chosen("Harbor"), shelf.chosen("Paper Moons"))
    assert playlist.read_bytes() == removed
    assert len(undo(shelf, second)["restored"]) == 4
    assert playlist.read_bytes() == partial == _with_lines(removed, [1])
    put_back()
    assert len(undo(shelf, first)["restored"]) == 1
    assert playlist.read_bytes() == LINES


@pytest.mark.parametrize("first", [1, 2])
def test_two_copies_in_one_playlist_undo_in_either_order(shelf: Shelf, first: int) -> None:
    main, phone, loose = shelf.of["Harbor"]
    names = [f"{path.parent.name}/{path.name}\n".encode() for path in (main, phone, loose)]
    playlist = _playlist(shelf, names[1] + names[0] + names[2] + names[1])
    result = shelf.remove(shelf.chosen("Harbor"))
    assert playlist.read_bytes() == names[0] * 4
    for index in (first, 3 - first):
        path = (main, phone, loose)[index]
        answer = shelf.service.restore_duplicate(_operations(result)[path])
        assert not answer.get("playlists_left") and path.is_file()
        assert playlist.read_bytes() == b"".join(
            names[i] if (main, phone, loose)[i].exists() else names[0] for i in (1, 0, 2, 1)
        )
    _no_leftovers(shelf)


@both_tools
@pytest.mark.parametrize("lost", [None, 1])
def test_one_extra_substitute_keeps_the_entire_edited_playlist_unchanged(
    shelf: Shelf, undo: Undo, lost: int | None
) -> None:
    """Even the unambiguous songs stay, in preview, shared Undo and duplicate restore."""

    playlist = _playlist(shelf)
    other = shelf.music / "Morning.m3u8"
    other.write_bytes(LINES)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed = other.read_bytes()
    if lost is not None:
        _lose(shelf, result, shelf.of[SONGS[lost]][1])
    theirs = b"Main/Marla Voss - Harbor Lights.mp3\r\n"
    playlist.write_bytes(playlist.read_bytes() + theirs)

    undone = undo(shelf, result)
    assert len(undone["restored"]) == (6 if lost is None else 5)
    assert other.read_bytes() == (LINES if lost is None else _with_lines(removed, [lost]))
    assert playlist.read_bytes() == removed + theirs
    assert _left(undone) == {("Evening.m3u8", "playlist_changed")}
    if undo is _shared:  # the question says it, too
        assert _left({"restored": undone["plan"]["restorable"]}) == _left(undone)
    _no_leftovers(shelf)


@both_tools
def test_a_playlist_with_none_of_its_songs_is_left_alone_and_named(
    shelf: Shelf, undo: Undo
) -> None:
    playlist = _playlist(shelf)
    other = shelf.music / "Morning.m3u8"
    other.write_bytes(LINES)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    playlist.write_bytes(changed := b"#EXTM3U\r\nAnother.mp3\r\n")
    undone = undo(shelf, result)
    assert len(undone["restored"]) == 6
    assert playlist.read_bytes() == changed and other.read_bytes() == LINES
    assert _left(undone) == {("Evening.m3u8", "playlist_changed")}
    if undo is _shared:  # named before anything moves
        assert _left({"restored": undone["plan"]["restorable"]}) == _left(undone)
    _no_leftovers(shelf)


@both_tools
def test_a_playlist_that_is_gone_keeps_no_song_back(shelf: Shelf, undo: Undo) -> None:
    playlist = _playlist(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    playlist.unlink()
    undone = undo(shelf, result)
    assert (len(undone["restored"]), undone["failed"]) == (6, [])
    assert _left(undone) == {("Evening.m3u8", "playlist_missing")}
    assert not playlist.exists()


@both_tools
def test_a_lost_saved_playlist_keeps_no_song_back(shelf: Shelf, undo: Undo) -> None:
    playlist = _playlist(shelf)
    result = shelf.remove(shelf.chosen("Low Tide"))
    removed = playlist.read_bytes()
    copy = _recovery_copy(shelf, _operations(result)[shelf.of["Low Tide"][1]])
    for saved in (copy.parent / "playlists").iterdir():
        saved.unlink()
    undone = undo(shelf, result)
    assert (len(undone["restored"]), undone["failed"]) == (2, [])
    assert _left(undone) == {("Evening.m3u8", "playlist_copy_missing")}
    assert playlist.read_bytes() == removed


@pytest.mark.parametrize("lost", [0, 1, 2])
def test_lines_that_a_library_removal_took_out_come_back_in_their_place(
    shelf: Shelf, lost: int
) -> None:
    playlist = _playlist(shelf)
    phones = [shelf.of[song][1] for song in SONGS]
    plan = shelf.service.preview_library_delete(phones)
    done = shelf.service.execute_library_delete(phones, confirmation_id=plan["confirmation_id"])
    assert playlist.read_bytes() == b"#EXTM3U\r\n"
    entries = [
        {**each["receipt"], "operation_id": each["operation_id"]} for each in done["completed"]
    ]
    result = {"groups": [{"removed": entries}]}
    put_back = _lose(shelf, result, phones[lost])
    assert len(_shared(shelf, result)["restored"]) == 2
    lines = LINES.splitlines(keepends=True)
    assert playlist.read_bytes() == b"".join(lines[: lost + 1] + lines[lost + 2 :])
    put_back()
    assert len(_shared(shelf, result)["restored"]) == 1
    assert playlist.read_bytes() == LINES


def test_the_copy_that_stayed_was_removed_later(shelf: Shelf) -> None:
    playlist = _playlist(shelf)
    main, phone, loose = shelf.of["Low Tide"]
    first = shelf.remove(shelf.chosen("Low Tide", stays=(0, 2)))
    second = shelf.remove(shelf.chosen("Low Tide", stays=(2,)))
    assert list(_operations(second)) == [main]
    assert b"Loose\\Low Tide.mp3" in playlist.read_bytes().replace(b"/", b"\\")
    assert _shared(shelf, first)["failed"] == []
    assert phone.exists() and loose.exists() and not main.exists()
    assert playlist.read_bytes() == LINES
    # That removal has no line of its own here any more, so its Undo has nothing to say of it.
    undone = _shared(shelf, second)
    assert (len(undone["restored"]), undone["failed"], _left(undone)) == (1, [], set())
    assert main.exists() and playlist.read_bytes() == LINES


@pytest.mark.parametrize("stage", ["before", "after"])
def test_a_restart_settles_an_interrupted_partial_undo(
    shelf: Shelf, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    class PowerLoss(BaseException):
        pass

    playlist = _playlist(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    removed = playlist.read_bytes()
    _lose(shelf, result, shelf.of["Paper Moons"][1])
    real = removal_playlists.publish_removal_playlists

    def stop(*arguments: Any) -> None:
        if stage == "after":
            real(*arguments)
        raise PowerLoss

    with monkeypatch.context() as scoped:
        scoped.setattr(removal_playlists, "publish_removal_playlists", stop)
        with pytest.raises(PowerLoss):
            _shared(shelf, result)
    store = DuplicateRecoveryEventStore(shelf.service.session_factory)
    assert len(store.pending_playlist_changes()) == 1
    recover_media_transactions(shelf.service.session_factory)
    assert store.pending_playlist_changes() == ()
    # Low Tide's Undo ran first: the last removal is undone first.
    assert shelf.of["Low Tide"][1].exists()
    assert playlist.read_bytes() == _with_lines(removed, [0, 2])
    _no_leftovers(shelf)
    assert len(_shared(shelf, result)["restored"]) >= 1
    assert playlist.read_bytes() == _with_lines(removed, [2])


def test_the_journal_refuses_a_partial_undo_that_is_not_its_removals(shelf: Shelf) -> None:
    """The evidence of a partial Undo is checked against the removal by the database."""

    from beatneat.application.mutation_plan import _playlists_from_document
    from beatneat.application.removal_playlist_undo import RemovalPlaylistUndo, undo_swaps

    _playlist(shelf)
    result = shelf.remove(*map(shelf.chosen, SONGS))
    factory = shelf.service.session_factory
    phone = shelf.of["Harbor"][1]
    operation = _operations(result)[phone]
    store = DuplicateRecoveryEventStore(factory)
    details = cast(dict[str, Any], store.load_operation(operation)[-1].payload["details"])
    undo = RemovalPlaylistUndo(factory).plan(operation, phone, details)
    assert undo.rebuilt is not None
    removal = _playlists_from_document(details["playlist_edits"])
    good = undo.document()
    for wrong in (
        {**good, "rebuilt": False},
        {**good, "edits": []},
        {**good, "successor": {**cast(dict[str, Any], good["successor"]), "path": str(phone)}},
        {**good, "left": [{"path": str(phone), "code": "playlist_changed"}]},
        {**good, "edits": [], "left": [{"path": "Evening.m3u8", "code": "playlist_changed"}]},
    ):
        with pytest.raises(ValueError):
            undo_swaps(
                removal,
                phone,
                {"operation_id": operation, "files": [], "undo": wrong},
                operation_id=operation,
            )


@pytest.mark.parametrize("setting", ["the same folder", "another folder"])
def test_a_recovery_folder_that_is_away_is_no_lost_copy(shelf: Shelf, setting: str) -> None:
    result = shelf.remove(shelf.chosen("Low Tide"))
    recovery = shelf.base / "Recovery"
    recovery.rename(shelf.base / "Unplugged")
    if setting == "another folder":
        other = shelf.base / "Recovery 2"
        other.mkdir()
        shelf.service.update_settings({"backup_directory": str(other)})
    refused = _shared(shelf, result)["failed"]
    assert [(each["code"], each["recovery_away"]) for each in refused] == [
        ("recovery_missing", True)
    ] * 2
    assert {each["message"] for each in refused} == {"The recovery folder can't be reached now."}
    (shelf.base / "Unplugged").rename(recovery)
    _lose(shelf, result, shelf.of["Low Tide"][1])
    (refusal,) = _shared(shelf, result)["failed"]
    assert "recovery_away" not in refusal
