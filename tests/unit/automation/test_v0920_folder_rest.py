"""What is left in an album's folder goes along when the whole album moves (0.9.2).

Every title, artist and folder here is invented. "As before" compares every file's bytes and
modification time."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from tests.naming_fixtures import YEAR_PATTERN, NamedLibrary, named_library

from beatneat.application import (
    exact_files,
    folder_rest,
    folder_rest_plan,
    plex_nfo_transactions,
)
from beatneat.application.folder_rest import FolderRestService
from beatneat.application.pending_file_recovery import (
    files_of_waiting_changes,
    remember_unsettled_changes,
)
from beatneat.application.transaction_recovery import recover_media_transactions

OLD = "The Alders/Coastlines"
NEW = "The Alders/Coastlines (1969)"
FILES = ("rip.log", "Scans/front page.png", "Scans/Booklet/1.png", "notes.txt")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[NamedLibrary]:
    with named_library(tmp_path, naming_template=YEAR_PATTERN) as ready:
        yield ready


class Crash(BaseException):
    """The program stops here: nothing after this line runs."""


def put(library: NamedLibrary, place: str, content: bytes | str = b"") -> Path:
    path = library.root / place
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode() if isinstance(content, str) else content
    path.write_bytes(data or place.encode())
    return path


def tree(library: NamedLibrary) -> dict[str, tuple[bytes, int]]:
    """Every file. The Undo of a song writes a playlist again, so its time is left out."""

    return {
        library.below(path): (
            path.read_bytes(),
            0 if path.suffix.startswith(".m3u") else path.stat().st_mtime_ns,
        )
        for path in library.root.rglob("*")
        if path.is_file()
    }


def others(library: NamedLibrary) -> set[str]:
    return {name for name in tree(library) if not name.endswith(".mp3")}


def album_with_files(library: NamedLibrary, songs: int = 3) -> list[Path]:
    album = library.album(OLD, songs, year="1969")
    for name in (
        "rip.log",
        "Scans/front page.png",
        "Scans/Booklet/1.png",
        "notes.txt",
        "cover.jpg",
    ):
        put(library, f"{OLD}/{name}")
    return album


def test_everything_in_the_folder_goes_along_and_comes_back(library: NamedLibrary) -> None:
    album = album_with_files(library)
    before = tree(library)
    preview = library.service.preview_filename_rename(album)
    assert [
        (entry["count"], entry["names"], entry["message"]) for entry in preview["moving_along"]
    ] == [
        (
            4,
            ["notes.txt", "rip.log", "Scans/Booklet/1.png", "Scans/front page.png"],
            '4 other files move along to "Coastlines (1969)" (143 bytes): notes.txt, rip.log, '
            "Scans/Booklet/1.png and 1 more. The old folder is removed once it is empty.",
        )
    ]
    assert preview["staying_files"] == []

    renamed = library.rename(album)

    assert renamed["moved_along"] == {
        "moved": 4,
        "stayed": [],
        "message": "4 other files moved along.",
    }
    assert others(library) == {
        f"{NEW}/{name}"
        for name in ("rip.log", "Scans/front page.png", "Scans/Booklet/1.png", "notes.txt")
    } | {f"{NEW}/cover.jpg"}
    assert not (library.root / OLD).exists()
    assert tree(library)[f"{NEW}/rip.log"] == before[f"{OLD}/rip.log"]

    undone = library.service.undo_filename_rename(renamed["operation_id"])

    assert undone["moved_along"]["message"] == "4 other files moved back."
    assert tree(library) == before
    assert not (library.root / NEW / "Scans").exists()


def test_switched_off_the_files_stay_and_are_named(library: NamedLibrary) -> None:
    album = album_with_files(library)
    library.service.update_settings({"move_folder_rest": False})
    preview = library.service.preview_filename_rename(album)
    assert preview["moving_along"] == []
    assert [entry["message"] for entry in preview["staying_files"]] == [
        '4 other files stay in the old folder "Coastlines": notes.txt, rip.log, '
        "Scans/Booklet/1.png and 1 more."
    ]
    renamed = library.rename(album)
    assert "moved_along" not in renamed
    assert f"{OLD}/Scans/front page.png" in others(library)


def test_one_rename_can_choose_otherwise_with_its_own_confirmation(library: NamedLibrary) -> None:
    album = album_with_files(library)
    saved = library.service.preview_filename_rename(album)
    chosen = library.service.preview_filename_rename(album, move_folder_rest=False)
    assert saved["confirmation_id"] != chosen["confirmation_id"]
    with pytest.raises(Exception, match="preview changed"):
        library.service.execute_filename_rename(album, confirmation_id=chosen["confirmation_id"])
    library.service.execute_filename_rename(
        album, confirmation_id=chosen["confirmation_id"], move_folder_rest=False
    )
    assert f"{OLD}/rip.log" in others(library)


def test_a_new_file_needs_a_new_confirmation(library: NamedLibrary) -> None:
    album = album_with_files(library)
    preview = library.service.preview_filename_rename(album)
    put(library, f"{OLD}/late.txt")
    with pytest.raises(Exception, match="preview changed"):
        library.service.execute_filename_rename(album, confirmation_id=preview["confirmation_id"])
    assert library.folders() == {OLD: 3}


def test_a_name_that_is_taken_stays_and_is_named(library: NamedLibrary) -> None:
    album = album_with_files(library)
    put(library, f"{NEW}/rip.log", "another log")
    before = tree(library)
    preview = library.service.preview_filename_rename(album)
    assert preview["moving_along"][0]["count"] == 3
    assert [entry["message"] for entry in preview["staying_files"]] == [
        '1 other file stays in the old folder "Coastlines": rip.log. The new folder already has '
        "a file with that name."
    ]
    renamed = library.rename(album)
    assert renamed["moved_along"]["moved"] == 3
    after = tree(library)
    assert after[f"{NEW}/rip.log"][0] == b"another log"
    assert after[f"{OLD}/rip.log"] == before[f"{OLD}/rip.log"]
    undone = library.service.undo_filename_rename(renamed["operation_id"])
    # The one that never left is no file that could not come back.
    assert undone["moved_along"] == {
        "moved": 3,
        "stayed": [],
        "message": "3 other files moved back.",
    }
    assert tree(library) == before


def test_undo_takes_no_playlist_that_did_not_move_along(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new folder gets a playlist of that name while the album moves. Undo leaves it there,
    also when the old one is gone by then."""

    album = album_with_files(library)
    stayed = put(library, f"{OLD}/list.m3u", "http://radio.example/stream\n")
    move_all = FolderRestService._move_all

    def arrive(self: FolderRestService, *args: Any, back: bool, **more: Any) -> dict[str, object]:
        if not back:
            put(library, f"{NEW}/list.m3u", "the new folder's own")
        return move_all(self, *args, back=back, **more)

    monkeypatch.setattr(FolderRestService, "_move_all", arrive)
    renamed = library.rename(album)
    assert [entry["name"] for entry in renamed["moved_along"]["stayed"]] == ["list.m3u"]
    stayed.unlink()
    library.service.undo_filename_rename(renamed["operation_id"])
    assert (library.root / NEW / "list.m3u").read_text() == "the new folder's own"
    assert not stayed.exists()


@pytest.mark.parametrize("seen", (True, False))
def test_a_file_that_arrives_while_the_album_moves_is_never_replaced(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, seen: bool
) -> None:
    """There and back. ``seen``: not, when it comes between the last look and the move."""

    album = album_with_files(library)
    before = tree(library)
    move, look, arrives = folder_rest.move_file, folder_rest.path_present, [NEW]

    def arrive(source: Path, target: Path, expected: Any, *, changed: str) -> None:
        if source.name == "rip.log" and arrives:
            put(library, f"{arrives.pop()}/rip.log", "another log")
            if not seen:
                monkeypatch.setattr(
                    folder_rest, "path_present", lambda path: path != target and look(path)
                )
        try:
            move(source, target, expected, changed=changed)
        finally:
            monkeypatch.setattr(folder_rest, "path_present", look)

    monkeypatch.setattr(folder_rest, "move_file", arrive)
    renamed = library.rename(album)
    taken = [{"name": "rip.log", "reason": "The new folder already has a file with that name."}]
    assert (renamed["moved_along"]["moved"], renamed["moved_along"]["stayed"]) == (3, taken)
    assert tree(library)[f"{NEW}/rip.log"][0] == b"another log"
    assert tree(library)[f"{OLD}/rip.log"] == before[f"{OLD}/rip.log"]

    undone = library.service.undo_filename_rename(renamed["operation_id"])
    # It never left, so it is no file that could not come back.
    assert (undone["moved_along"]["moved"], undone["moved_along"]["stayed"]) == (3, [])
    assert tree(library).pop(f"{OLD}/rip.log") == before[f"{OLD}/rip.log"]
    (library.root / NEW / "rip.log").unlink(missing_ok=True)
    renamed = library.rename([library.root / path.relative_to(library.root) for path in album])
    arrives.append(OLD)
    undone = library.service.undo_filename_rename(renamed["operation_id"])
    assert (undone["moved_along"]["moved"], len(undone["moved_along"]["stayed"])) == (3, 1)
    assert tree(library)[f"{OLD}/rip.log"][0] == b"another log"
    assert tree(library)[f"{NEW}/rip.log"] == before[f"{OLD}/rip.log"]


def test_a_file_in_use_stays_and_the_album_still_moves(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = album_with_files(library)
    before = tree(library)
    move = exact_files.move_by_number

    def busy(source: Path, target: Path, *args: Any) -> bool:
        if source.name == "rip.log":
            raise PermissionError(13, "in use", str(source), 32)
        return move(source, target, *args)

    monkeypatch.setattr(exact_files, "move_by_number", busy)
    renamed = library.rename(album)
    assert library.folders() == {NEW: 3}
    # Only Windows says with a number of its own that a program has the file open.
    reason = (
        "Another program is using it."
        if sys.platform == "win32"
        else "The drive didn't let BeatNeat move it."
    )
    assert renamed["moved_along"] == {
        "moved": 3,
        "stayed": [{"name": "rip.log", "reason": reason}],
        "message": f'3 other files moved along. "rip.log" stays where it is. {reason}',
    }
    monkeypatch.undo()
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_files_are_not_read_where_the_drive_gives_lasting_numbers(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A video of 5 GB on a network drive would hold up the Rename for minutes."""

    album = album_with_files(library)
    before = tree(library)
    move = exact_files.move

    def reads(source: Path, *args: Any, **more: Any) -> None:
        assert source.name not in {Path(name).name for name in FILES}, "It was read."
        move(source, *args, **more)

    monkeypatch.setattr(exact_files, "move", reads)
    renamed = library.rename(album)
    assert renamed["moved_along"]["moved"] == 4
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_large_files_stay_where_the_drive_gives_no_lasting_numbers(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There each file has to be read, and nothing shows how far that is."""

    album = album_with_files(library)
    put(library, f"{OLD}/Scans/poster.tif", b"x" * 900)
    before = tree(library)
    monkeypatch.setattr(exact_files, "same_id", lambda *_: False)
    monkeypatch.setattr(folder_rest_plan, "MAX_READ", 1_000)
    preview = library.service.preview_filename_rename(album)
    assert preview["moving_along"][0]["count"] == 4
    assert [(entry["names"], entry["reason"]) for entry in preview["staying_files"]] == [
        (["Scans/poster.tif"], folder_rest_plan.TOO_LARGE)
    ]
    renamed = library.rename(album)
    assert renamed["moved_along"]["moved"] == 4
    assert tree(library)[f"{OLD}/Scans/poster.tif"] == before[f"{OLD}/Scans/poster.tif"]
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_a_move_by_number_changes_nothing_it_cannot_prove(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, target, other = (tmp_path / name for name in ("rip.log", "new.log", "other.log"))
    source.write_bytes(b"mine")
    facts = source.stat().st_size, source.stat().st_mtime_ns
    with pytest.raises(exact_files.Changed):
        exact_files.move_by_number(source, target, (facts[0], facts[1] + 1))
    other.write_bytes(b"another one")
    with pytest.raises(FileExistsError):
        exact_files.move_by_number(source, other, facts)
    with monkeypatch.context() as patched:
        patched.setattr(exact_files, "same_id", lambda *_: False)
        assert not exact_files.move_by_number(source, target, facts)
    assert (source.read_bytes(), other.read_bytes(), target.exists()) == (
        b"mine", b"another one", False,
    )  # fmt: skip
    assert exact_files.move_by_number(source, target, facts)
    assert (target.read_bytes(), source.exists()) == (b"mine", False)
    # Another file at the new name right after the move is noticed.
    seen = iter((True, False))
    monkeypatch.setattr(exact_files, "same_id", lambda *_: next(seen))
    with pytest.raises(exact_files.Changed):
        exact_files.move_by_number(target, source, facts)


def test_undo_leaves_a_file_that_changed_since(library: NamedLibrary) -> None:
    album = album_with_files(library)
    renamed = library.rename(album)
    put(library, f"{NEW}/notes.txt", "my new notes")
    undone = library.service.undo_filename_rename(renamed["operation_id"])
    assert undone["moved_along"]["stayed"] == [
        {"name": "notes.txt", "reason": "It changed after it moved."}
    ]
    assert tree(library)[f"{NEW}/notes.txt"][0] == b"my new notes"
    assert library.folders() == {OLD: 3}


PLACES: dict[str, dict[str, Any]] = {
    "a folder with other songs": {"folder": "Incoming", "other": "Incoming/other.mp3"},
    "a folder with a song below": {"folder": "Incoming", "other": "Incoming/more/other.mp3"},
    "an intake folder": {"folder": "Fresh", "intake": "Fresh"},
    "a folder in an intake folder": {"folder": "Fresh/Coastlines", "intake": "Fresh"},
    "the folder of the artist": {"folder": "Alders"},
    "a folder for anything": {"folder": "Downloads"},
}


@pytest.mark.parametrize("place", PLACES)
def test_a_shared_folder_never_sends_its_files_along(library: NamedLibrary, place: str) -> None:
    case = PLACES[place]
    folder = case["folder"]
    album = library.album(folder, 2, year="1969")
    if "other" in case:
        library.song(case["other"], title="Other", album="Other", year="1980")
    if "intake" in case:
        library.service.update_settings({"intake_folders": [str(library.root / case["intake"])]})
    put(library, f"{folder}/notes.txt")
    preview = library.service.preview_filename_rename(album)
    assert len(preview["changes"]) == 2
    assert preview["moving_along"] == []
    library.rename(album)
    assert others(library) == {f"{folder}/notes.txt"}


def test_the_library_folder_itself_keeps_its_files(library: NamedLibrary) -> None:
    album = library.album(".", 2, year="1969")
    put(library, "notes.txt")
    library.rename(album)
    assert others(library) == {"notes.txt"}


def test_a_folder_that_holds_another_library_folder_keeps_its_files(library: NamedLibrary) -> None:
    album = library.album(OLD, 2, year="1969")
    put(library, f"{OLD}/notes.txt")
    (library.root / OLD / "Mine").mkdir()
    library.service.add_root(library.root / OLD / "Mine")
    library.rename(album)
    assert others(library) == {f"{OLD}/notes.txt"}


def test_one_song_takes_the_files_along_only_from_a_folder_with_the_albums_name(
    library: NamedLibrary,
) -> None:
    last = library.song("Old music/last.mp3", title="Last", track=1, year="1969")
    put(library, "Old music/notes.txt")
    own = library.song(
        "Rips/The Alders - Don\u2019t Ask [FLAC]/one.mp3",
        title="One",
        track=1,
        album="Don't Ask",
        year="1970",
    )
    put(library, "Rips/The Alders - Don\u2019t Ask [FLAC]/rip.log")
    library.rename([last, own])
    assert others(library) == {"Old music/notes.txt", "The Alders/Don't Ask (1970)/rip.log"}


def test_two_folders_that_become_one_keep_both_files_with_one_name(library: NamedLibrary) -> None:
    """The first folder's log moves along. The second one's stays, with its folder."""

    songs = library.album("The Alders/Coastlines", 2, year="1969")
    for number in (3, 4):
        songs.append(
            library.song(
                f"The Alders/Coastlines [FLAC]/{number}.mp3",
                title=f"Song {number}", track=number, year="1969",
            )
        )  # fmt: skip
    put(library, f"{OLD}/rip.log", "the first log")
    put(library, f"{OLD}/front.txt")
    put(library, "The Alders/Coastlines [FLAC]/rip.log", "the second log")
    put(library, "The Alders/Coastlines [FLAC]/back.txt")
    before = tree(library)
    preview = library.service.preview_filename_rename(songs)
    assert sum(entry["count"] for entry in preview["moving_along"]) == 3
    assert [entry["names"] for entry in preview["staying_files"]] == [["rip.log"]]

    renamed = library.rename(songs)

    assert library.folders() == {NEW: 4}
    logs = {name: content for name, (content, _time) in tree(library).items() if "log" in name}
    assert sorted(logs.values()) == [b"the first log", b"the second log"]
    assert {Path(name).parent.name for name in logs} >= {"Coastlines (1969)"}
    assert {"front.txt", "back.txt"} <= {Path(name).name for name in others(library) if NEW in name}

    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_an_album_of_two_discs_takes_the_files_of_its_folder_along(library: NamedLibrary) -> None:
    songs = []
    for disc in (1, 2):
        songs.append(
            library.song(
                f"{OLD}/CD{disc}/01.mp3", title=f"Disc {disc}", track=1, disc=str(disc), year="1969"
            )
        )
        put(library, f"{OLD}/CD{disc}/rip.log", f"log of disc {disc}")
    put(library, f"{OLD}/cover.jpg")
    put(library, f"{OLD}/Scans/back.png")
    before = tree(library)
    renamed = library.rename(songs)
    assert others(library) == {
        f"{NEW}/{name}" for name in ("CD1/rip.log", "CD2/rip.log", "cover.jpg", "Scans/back.png")
    }
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def album_with_a_list_of_another(library: NamedLibrary, name: str) -> list[Path]:
    """Its new folder is one level higher, so the way to the other album's song changes."""

    library.service.update_settings({"naming_template": "{album}< ({year})>/{title}.mp3"})
    library.song("The Alders/Elsewhere/far.mp3", title="Far", album="Elsewhere")
    put(library, f"{OLD}/{name}", "#EXTM3U\r\n../Elsewhere/far.mp3\r\n")
    return library.album(OLD, 2, year="1969")


def no_second_one(path: Path, *_args: Any) -> None:
    pytest.fail(f"BeatNeat wrote {path} although the old playlist can't go.")


@pytest.mark.parametrize("opened", ("before", "just now", "the new one too"))
def test_a_playlist_open_in_a_player_is_in_one_folder_only(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, opened: str
) -> None:
    """Its entries have to change, so a new file is written and the old one goes."""

    if sys.platform != "win32":
        pytest.skip("Only Windows keeps a file that a program has open.")
    album = album_with_a_list_of_another(library, "open.m3u8")
    new = "Coastlines (1969)/open.m3u8"
    before = tree(library)
    preview = library.service.preview_filename_rename(album)
    held: list[Any] = []
    write = folder_rest._write_playlist

    def write_then_open(path: Path, *args: Any) -> None:
        write(path, *args)
        held.append((library.root / OLD / "open.m3u8").open("rb"))
        if opened == "the new one too":
            held.append(path.open("rb"))

    if opened == "before":
        held.append((library.root / OLD / "open.m3u8").open("rb"))
        monkeypatch.setattr(folder_rest, "_write_playlist", no_second_one)
    else:
        monkeypatch.setattr(folder_rest, "_write_playlist", write_then_open)
    try:
        renamed = library.service.execute_filename_rename(
            album, confirmation_id=preview["confirmation_id"]
        )
    finally:
        for stream in held:
            stream.close()
    reason = "Another program is using it."
    both = opened == "the new one too"
    if both:
        reason += " A copy of it is in the new folder too."
    assert renamed["moved_along"]["stayed"] == [{"name": "open.m3u8", "reason": reason}]
    assert others(library) == {f"{OLD}/open.m3u8"} | ({new} if both else set())
    assert tree(library)[f"{OLD}/open.m3u8"] == before[f"{OLD}/open.m3u8"]
    monkeypatch.undo()
    library.service.undo_filename_rename(renamed["operation_id"])
    if both:
        (library.root / new).unlink()
    assert tree(library) == before


def test_the_undo_of_a_playlist_open_in_a_player_leaves_it_in_one_folder(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    if sys.platform != "win32":
        pytest.skip("Only Windows keeps a file that a program has open.")
    renamed = library.rename(album_with_a_list_of_another(library, "open.m3u8"))
    new = "Coastlines (1969)/open.m3u8"
    assert others(library) == {new}
    monkeypatch.setattr(folder_rest, "_write_playlist", no_second_one)
    with (library.root / new).open("rb"):
        undone = library.service.undo_filename_rename(renamed["operation_id"])
    assert undone["moved_along"]["stayed"] == [
        {"name": "open.m3u8", "reason": "Another program is using it."}
    ]
    assert others(library) == {new}


def test_a_read_only_playlist_stays_only_when_its_entries_would_change(
    library: NamedLibrary,
) -> None:
    if sys.platform != "win32":
        pytest.skip("Elsewhere a read-only file can be removed from its folder.")
    album = album_with_a_list_of_another(library, "songs.m3u8")
    put(library, f"{OLD}/radio.m3u8", "http://radio.example/stream\r\n")
    for name in ("songs.m3u8", "radio.m3u8"):
        (library.root / OLD / name).chmod(0o444)
    preview = library.rename(album)
    assert [(entry["names"], entry["reason"]) for entry in preview["staying_files"]] == [
        (["songs.m3u8"], "BeatNeat can't change the entries of this playlist.")
    ]
    assert others(library) == {f"{OLD}/songs.m3u8", "Coastlines (1969)/radio.m3u8"}


def test_what_the_system_puts_into_a_folder_changes_no_confirmation(
    library: NamedLibrary,
) -> None:
    album = album_with_files(library)
    put(library, f"{OLD}/Thumbs.db", "1")
    preview = library.service.preview_filename_rename(album)
    put(library, f"{OLD}/Thumbs.db", "another size")
    put(library, f"{OLD}/Scans/desktop.ini")
    renamed = library.service.execute_filename_rename(
        album, confirmation_id=preview["confirmation_id"]
    )
    assert renamed["moved_along"]["moved"] == 4
    assert not (library.root / OLD).exists()


def test_files_that_did_not_move_yet_stay_when_the_songs_have_gone_on(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drive fails while the files move, and the person renames the album once more."""

    album = album_with_files(library)
    before = tree(library)
    move, moved = folder_rest.move_file, []

    def fail(source: Path, *args: Any, **more: Any) -> None:
        if len(moved) == 2:
            raise OSError(5, "the drive went away", str(source))
        moved.append(source.name)
        move(source, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(folder_rest, "move_file", fail)
        first = library.rename(album)
    assert "isn't done" in first["moved_along"]["message"]
    waiting = {name for name in others(library) if name.startswith(f"{OLD}/")}
    assert len(waiting) == 2
    library.service.update_settings(
        {"naming_template": "{album_artist}/<{year} - >{album}/{title}.mp3"}
    )
    songs = sorted(library.root.rglob("*.mp3"))
    second = library.rename(songs)
    assert library.folders() == {"The Alders/1969 - Coastlines": 3}
    recover_media_transactions(library.service.session_factory)
    assert {name for name in others(library) if name.startswith(f"{OLD}/")} == waiting
    (outcome,) = (
        FolderRestService(library.service.session_factory)
        .outcomes([first["operation_id"]])
        .values()
    )
    assert outcome.moved == 2 and {why for _name, why in outcome.stayed} == {
        "The songs went on to another folder before it could move."
    }
    for renamed in (second, first):
        library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


ELSEWHERE = "It names a file outside this folder."


@pytest.mark.parametrize("follow", (True, False))
def test_a_list_that_leads_outside_its_folder_stays_there(
    library: NamedLibrary, follow: bool
) -> None:
    """Only playlists that BeatNeat writes again get the way from the new folder."""

    library.service.update_settings({"playlist_files_follow_changes": follow})
    album = album_with_a_list_of_another(library, "best.m3u8")
    put(library, f"{OLD}/far.cue", 'FILE "../Elsewhere/far.mp3" MP3\r\n')
    put(library, f"{OLD}/CD3/far.md5", f"{'0' * 32} *../../Elsewhere/far.mp3\n")
    put(library, f"{OLD}/far.pls", "[playlist]\nFile1=..\\Elsewhere\\far.mp3\n")
    put(library, f"{OLD}/near.sfv", "01 old.mp3 12345678\n")
    put(library, f"{OLD}/Scans/up.md5", f"{'0' * 32} *../01 old.mp3\n")
    put(library, f"{OLD}/rip.log")
    before = tree(library)
    renamed = library.rename(album)
    stay = {"CD3/far.md5", "far.cue", "far.pls"} | (set() if follow else {"best.m3u8"})
    assert [(set(entry["names"]), entry["reason"]) for entry in renamed["staying_files"]] == [
        (stay, ELSEWHERE)
    ]
    go = {"near.sfv", "rip.log", "Scans/up.md5"} | ({"best.m3u8"} if follow else set())
    assert others(library) == {f"{OLD}/{name}" for name in stay} | {
        f"Coastlines (1969)/{name}" for name in go
    }
    for name in stay:
        assert tree(library)[f"{OLD}/{name}"] == before[f"{OLD}/{name}"]
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def _interrupt_album_nfo(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, song: Path, *, published: bool
) -> None:
    """BeatNeat stops while it writes the album's information file, and the next start can't finish
    that yet."""

    library.service.update_settings({"plex_music_nfo_enabled": True})
    nfo = library.service.invoke("plex.nfo.preview", {"path": str(song), "kind": "album"})
    publish = plex_nfo_transactions._publish

    def stop(*args: Any, **more: Any) -> None:
        if published:
            publish(*args, **more)
        raise Crash

    with monkeypatch.context() as patched:
        patched.setattr(plex_nfo_transactions, "_publish", stop)
        with pytest.raises(Crash):
            library.service.invoke("plex.nfo.execute", {"confirmation_id": nfo["confirmation_id"]})
    remember_unsettled_changes(library.service.session_factory, ())


UNFINISHED = "An interrupted change of it isn't finished yet."


def test_a_file_stays_while_its_own_interrupted_change_is_open(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The change looks for its file in the old folder."""

    album = library.album(OLD, 2, year="1969")
    put(library, f"{OLD}/rip.log")
    _interrupt_album_nfo(library, monkeypatch, album[0], published=True)
    renamed = library.rename(album)
    assert [(entry["names"], entry["reason"]) for entry in renamed["staying_files"]] == [
        (["album.nfo"], UNFINISHED)
    ]
    assert others(library) == {f"{OLD}/album.nfo", f"{NEW}/rip.log"}
    recover_media_transactions(library.service.session_factory)
    assert files_of_waiting_changes(library.service.session_factory) == frozenset()
    assert others(library) == {f"{OLD}/album.nfo", f"{NEW}/rip.log"}


def test_no_file_takes_a_place_that_an_interrupted_change_needs(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files had not moved yet when BeatNeat began to write a new information file there."""

    album = library.album(OLD, 2, year="1969")
    for name in ("album.nfo", "rip.log"):
        put(library, f"{OLD}/{name}")

    def stop(*_args: Any, **_more: Any) -> None:
        raise Crash

    with monkeypatch.context() as patched:
        patched.setattr(FolderRestService, "_move_all", stop)
        with pytest.raises(Crash):
            library.rename(album)
    song = min((library.root / NEW).glob("*.mp3"))
    _interrupt_album_nfo(library, monkeypatch, song, published=False)
    (outcome,) = FolderRestService(library.service.session_factory).recover()
    assert (outcome.moved, outcome.stayed) == (1, (("album.nfo", UNFINISHED),))
    assert others(library) >= {f"{OLD}/album.nfo", f"{NEW}/rip.log"}
    assert f"{NEW}/album.nfo" not in others(library)


@pytest.mark.parametrize("way", ("rename", "undo"))
@pytest.mark.parametrize("length", (0, 5, None))
def test_no_copy_of_a_playlist_is_left_after_a_stop(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, way: str, length: int | None
) -> None:
    """The next start can take the other way than the one that was stopped."""

    album = album_with_a_list_of_another(library, "best.m3u8")
    before = tree(library)
    if way == "undo":
        renamed = library.rename(album)
        after = tree(library)
    move = folder_rest.exact_files.move

    def stop(source: Path, *args: Any, **more: Any) -> Any:
        if source.name.endswith(".moves-along.part"):
            source.write_bytes(source.read_bytes()[:length])
            raise Crash
        return move(source, *args, **more)

    with monkeypatch.context() as patched:
        patched.setattr(folder_rest.exact_files, "move", stop)
        with pytest.raises(Crash):
            if way == "undo":
                library.service.undo_filename_rename(renamed["operation_id"])
            else:
                library.rename(album)
    assert any(name.endswith(".part") for name in others(library))
    recover_media_transactions(library.service.session_factory)
    assert not any(name.endswith(".part") for name in others(library))
    if way == "undo":
        assert tree(library) == after
        library.service.undo_filename_rename(renamed["operation_id"])
    else:
        assert others(library) == {"Coastlines (1969)/best.m3u8"}
        with library.service.session_factory() as session:
            (last,) = session.scalars(
                sa.text(
                    "SELECT operation_id FROM filename_rename_events"
                    " WHERE event_type = 'COMMITTED' ORDER BY sequence DESC LIMIT 1"
                )
            )
        library.service.undo_filename_rename(last)
    assert tree(library) == before


def test_no_copy_of_a_playlist_is_left_after_a_failure(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = album_with_a_list_of_another(library, "best.m3u8")
    move = folder_rest.exact_files.move

    def fail(source: Path, *args: Any, **more: Any) -> Any:
        if source.name.endswith(".moves-along.part"):
            raise PermissionError(13, "denied", str(source))
        return move(source, *args, **more)

    monkeypatch.setattr(folder_rest.exact_files, "move", fail)
    renamed = library.rename(album)
    assert [entry["name"] for entry in renamed["moved_along"]["stayed"]] == ["best.m3u8"]
    assert others(library) == {f"{OLD}/best.m3u8"}


def test_links_are_never_followed_or_moved(library: NamedLibrary, tmp_path: Path) -> None:
    album = album_with_files(library)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "mine.txt").write_text("mine")
    link = library.root / OLD / "link"
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(elsewhere), str(link))  # needs no special rights
    else:
        os.symlink(elsewhere, link, target_is_directory=True)
    preview = library.service.preview_filename_rename(album)
    assert [entry["message"] for entry in preview["staying_files"]] == [
        '1 other file stays in the old folder "Coastlines": link. Links stay where they are.'
    ]
    library.rename(album)
    assert link.is_symlink() or link.is_junction()
    assert (elsewhere / "mine.txt").read_text() == "mine"


def test_a_file_whose_new_path_would_be_too_long_stays(library: NamedLibrary) -> None:
    """The year makes the folder's name seven characters longer."""

    library.service.update_settings({"path_length_limit": "windows_max_path"})
    album = album_with_files(library)
    room = 259 - len(str(library.root / OLD)) - 1
    fits, long = ("x" * (count - 4) + ".txt" for count in (room - 7, room - 6))
    for name in (fits, long):
        put(library, f"{OLD}/{name}")
    preview = library.service.preview_filename_rename(album)
    assert [entry["message"] for entry in preview["staying_files"]] == [
        f'1 other file stays in the old folder "Coastlines": {long}. The new path would be too '
        "long."
    ]
    library.rename(album)
    assert (library.root / NEW / fits).exists()
    assert (library.root / OLD / long).exists()


def test_too_many_files_stay_and_the_preview_says_so(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(folder_rest_plan, "MAX_FILES", 3)
    album = album_with_files(library)
    preview = library.service.preview_filename_rename(album)
    assert preview["moving_along"] == []
    assert "There are more than" in preview["staying_files"][0]["message"]
    library.rename(album)
    assert f"{OLD}/rip.log" in others(library)


def test_playlists_in_the_folder_still_find_every_song(library: NamedLibrary) -> None:
    album = library.album(OLD, 2, year="1969")
    library.song("The Alders/Elsewhere/far.mp3", title="Far", album="Elsewhere")
    put(
        library,
        f"{OLD}/Playlists/mine.m3u8",
        "#EXTM3U\r\n../01 old.mp3\r\n../02 old.mp3\r\n../../Elsewhere/far.mp3\r\n"
        "http://radio.example/stream\r\n",
    )
    put(library, f"{OLD}/plain.m3u", "http://radio.example/stream\n")
    before = tree(library)
    renamed = library.rename(album)
    after = tree(library)
    assert after[f"{NEW}/Playlists/mine.m3u8"][0].decode() == (
        "#EXTM3U\r\n../01 - Song 1.mp3\r\n../02 - Song 2.mp3\r\n../../Elsewhere/far.mp3\r\n"
        "http://radio.example/stream\r\n"
    )
    assert f"{NEW}/plain.m3u" in after and f"{OLD}/plain.m3u" not in after
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before


def test_a_playlist_saved_by_another_program_keeps_the_old_one_too(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between BeatNeat's new playlist and the removal of the old one, another program saves."""

    album = library.album(OLD, 2, year="1969")
    old = put(library, f"{OLD}/mine.m3u", "01 old.mp3\n02 old.mp3\n")
    new = library.root / NEW / "mine.m3u"
    write = folder_rest._write_playlist

    def then_saved(path: Path, *args: Any) -> None:
        write(path, *args)
        path.write_bytes(b"saved by another program")

    monkeypatch.setattr(folder_rest, "_write_playlist", then_saved)
    renamed = library.rename(album)
    assert renamed["moved_along"]["stayed"] == [
        {
            "name": "mine.m3u",
            "reason": "BeatNeat couldn't confirm it after the move. A copy of it is in the new "
            "folder too.",
        }
    ]
    assert old.read_text().count("Coastlines (1969)") == 2  # it still finds both songs
    assert new.read_bytes() == b"saved by another program"
    library.service.undo_filename_rename(renamed["operation_id"])
    assert old.read_text() == "01 old.mp3\n02 old.mp3\n"
    assert new.read_bytes() == b"saved by another program"


def test_the_old_playlist_stays_when_the_last_look_finds_another_new_one(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A share can exchange a file that is held open. So the new playlist is checked once more
    before the old one goes."""

    album = library.album(OLD, 2, year="1969")
    old = put(library, f"{OLD}/mine.m3u", "01 old.mp3\n02 old.mp3\n")
    check = exact_files.Held.check

    def exchanged(held: exact_files.Held, **more: Any) -> None:
        if held.path == library.root / NEW / "mine.m3u":
            raise exact_files.Changed("Another file is there.")
        check(held, **more)

    monkeypatch.setattr(exact_files.Held, "check", exchanged)
    renamed = library.rename(album)
    assert [entry["name"] for entry in renamed["moved_along"]["stayed"]] == ["mine.m3u"]
    assert old.read_text().count("Coastlines (1969)") == 2


def test_the_preview_says_which_cue_sheet_loses_its_songs(library: NamedLibrary) -> None:
    album = library.album(OLD, 1, year="1969")
    put(library, f"{OLD}/album.cue", 'FILE "01 old.wav" WAVE\n  TRACK 01 AUDIO\n')
    text = (library.root / OLD / "album.cue").read_bytes()
    preview = library.service.preview_filename_rename(album)
    assert preview["cue_sheet_notes"] == [
        'The cue sheet "album.cue" names songs that get new file names. BeatNeat doesn\'t change '
        "cue sheets, so programs that read it won't find these songs."
    ]
    library.rename(album)
    assert tree(library)[f"{NEW}/album.cue"][0] == text


@pytest.mark.parametrize("files_first", (0, 2))
def test_the_next_start_finishes_a_crash_between_the_files(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch, files_first: int
) -> None:
    album = album_with_files(library)
    put(library, f"{OLD}/mine.m3u", "01 old.mp3\r\n")
    before = tree(library)
    crash_after(monkeypatch, files_first)
    with pytest.raises(Crash):
        library.rename(album)
    monkeypatch.undo()
    assert library.folders() == {NEW: 3}
    (parent,) = FolderRestService(library.service.session_factory)._store.unfinished()

    recover_media_transactions(library.service.session_factory)

    assert {name for name in others(library) if name.startswith(OLD + "/")} == set()
    assert tree(library)[f"{NEW}/mine.m3u"][0] == b"01 - Song 1.mp3\r\n"
    operation = FolderRestService(library.service.session_factory)._store.events(parent)[0]
    library.service.undo_filename_rename(operation.parent_operation_id)
    assert tree(library) == before


def test_the_next_start_finishes_an_undo_that_crashed(
    library: NamedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    album = album_with_files(library)
    renamed = library.rename(album)
    after = tree(library)
    crash_after(monkeypatch, 2)
    with pytest.raises(Crash):
        library.service.undo_filename_rename(renamed["operation_id"])
    monkeypatch.undo()
    recover_media_transactions(library.service.session_factory)
    # The songs' Undo hadn't begun, so the files are with the songs again.
    assert tree(library) == after


def test_an_undo_that_comes_too_early_loses_nothing(library: NamedLibrary) -> None:
    """The second Rename must be undone first. Trying the first one changes nothing."""

    album = album_with_files(library)
    before = tree(library)
    first = library.rename(album)
    library.service.update_settings(
        {"naming_template": "{album_artist}/< {year} - >{album}/{disc_track} - {title}.mp3"}
    )
    songs = [Path(change["target"]) for change in first["changes"]]
    second = library.rename(songs)
    after = tree(library)
    assert "The Alders/1969 - Coastlines/rip.log" in after
    with pytest.raises(Exception, match=r"."):
        library.service.undo_filename_rename(first["operation_id"])
    assert tree(library) == after
    assert not (library.root / OLD).exists()
    library.service.undo_filename_rename(second["operation_id"])
    library.service.undo_filename_rename(first["operation_id"])
    assert tree(library) == before


def test_an_undo_the_songs_refuse_leaves_everything_in_the_new_folder(
    library: NamedLibrary,
) -> None:
    album = album_with_files(library)
    put(library, f"{OLD}/mine.m3u", "01 old.mp3\r\n")
    renamed = library.rename(album)
    put(library, f"{OLD}/01 old.mp3", "another file took the place")
    after = tree(library)
    with pytest.raises(Exception, match=r"."):
        library.service.undo_filename_rename(renamed["operation_id"])
    assert {name: content for name, (content, _time) in tree(library).items()} == {
        name: content for name, (content, _time) in after.items()
    }


def crash_after(monkeypatch: pytest.MonkeyPatch, files: int) -> None:
    move = folder_rest.move_file
    done: list[Path] = []

    def stop(source: Path, *args: Any, **values: Any) -> None:
        if len(done) == files:
            raise Crash
        done.append(source)
        move(source, *args, **values)

    monkeypatch.setattr(folder_rest, "move_file", stop)


def test_files_go_along_when_other_songs_take_the_old_folder(library: NamedLibrary) -> None:
    """The songs of "Pier" leave it, and those without a year come into it."""

    songs = [
        library.song(
            f"The Alders/{folder}/{number}.mp3",
            title=f"Song {number}", track=number, album="Pier", year=year,
        )
        for number, (folder, year) in enumerate(
            (
                ("Pier", "1969"), ("Pier", "1969"), ("Pier (2003)", "2003"),
                ("Pier (1990)", None), ("Pier (1990)", None),
            ),
            1,
        )
    ]  # fmt: skip
    for place in ("Pier/rip.log", "Pier/front.txt", "Pier (1990)/rip.log", "Pier (1990)/back.txt"):
        put(library, f"The Alders/{place}")
    before = tree(library)
    # "Pier (1990)" is a doubtful folder, because its songs have no year. The person ticks it.
    preview = library.service.preview_filename_rename(songs, move_folder_rest=True)
    renamed = library.service.execute_filename_rename(
        songs, confirmation_id=preview["confirmation_id"], move_folder_rest=True
    )
    after = {
        Path(name).relative_to("The Alders").as_posix(): tree(library)[name]
        for name in others(library)
    }
    assert {name: content.decode() for name, (content, _time) in after.items()} == {
        "Pier (1969)/rip.log": "The Alders/Pier/rip.log",
        "Pier (1969)/front.txt": "The Alders/Pier/front.txt",
        "Pier/back.txt": "The Alders/Pier (1990)/back.txt",
        # Its name was taken when the preview was made.
        "Pier (1990)/rip.log": "The Alders/Pier (1990)/rip.log",
    }
    assert library.rename(sorted(library.root.rglob("*.mp3")))["changes"] == []
    library.service.undo_filename_rename(renamed["operation_id"])
    assert tree(library) == before
