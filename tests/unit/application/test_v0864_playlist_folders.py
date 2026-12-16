"""0.8.64: a library folder the playlist search could not look in never holds an Apply.

Every move or rename Apply waited for "Leave these playlists unchanged": a saved
library folder that no longer existed lay inside the saved music share, whose own search already
covered the place. These tests check both searches (the full walk and the playlist index):

* a missing saved folder inside another saved folder that includes subfolders is no problem;
* one that nothing covers is a folder notice that names the next step (or says the folder is no
  longer available when its drive does not answer);
* folder problems ask for no choice: no confirmation id, any id accepted, the line past the
  limit stays a folder notice;
* the index writes no row for a search that found nothing new, and a paused full listing still
  continues where it stopped in another process.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from itertools import count
from pathlib import Path

import pytest

from beatneat.application import playlist_file_updates as updates
from beatneat.application.playlist_file_updates import (
    LEAVE_PLAYLISTS_UNCHANGED,
    MISSING_LIBRARY_FOLDER_REASON,
    MORE_FOLDERS_REASON,
    UNAVAILABLE_LIBRARY_FOLDER_REASON,
    PlaylistProblem,
    _playlist_exception_id,
    _record_folder_problem,
    _record_problem,
    is_folder_problem_document,
    plan_playlist_review,
    playlist_documents_need_choice,
    playlist_exception_preview_fields,
    problems_needing_choice,
    require_playlist_exception_choice,
    require_playlist_exception_confirmation,
)
from beatneat.application.playlist_index import (
    PlaylistIndex,
    PlaylistSearch,
    PlaylistSearchPaused,
    _Store,
)
from beatneat.domain.scope import ScanRoot


def _settled_clock() -> int:
    return time.time_ns() + 86_400 * 1_000_000_000


def _moving_clock() -> Callable[[], int]:
    """A settled clock on which every look is a millisecond later. The computer's own moves in
    steps (1 to 16 ms on Windows): two quick checks can begin at one time, and a begin that
    didn't change isn't written."""

    return count(_settled_clock(), 1_000_000).__next__


def _library(tmp_path: Path) -> tuple[Path, Path, Path]:
    music = tmp_path / "Music"
    album = music / "Artist" / "Album"
    album.mkdir(parents=True)
    source = album / "Old Song.mp3"
    playlist = album / "Album.m3u8"
    playlist.write_text("Old Song.mp3\n", encoding="utf-8")
    return music, source, playlist


def _index(tmp_path: Path) -> PlaylistIndex:
    return PlaylistIndex(
        _Store(tmp_path / "inventory.playlist-index.sqlite3"), clock_ns=_settled_clock
    )


def _searches(tmp_path: Path, roots: tuple[ScanRoot, ...], changes: dict[Path, Path | None]):  # type: ignore[no-untyped-def]
    """The full walk, then the index's first and second search (the second settles it)."""

    index = _index(tmp_path)
    return (
        plan_playlist_review(roots, changes),
        plan_playlist_review(roots, changes, search=PlaylistSearch(index)),
        plan_playlist_review(roots, changes, search=PlaylistSearch(index)),
    )


# -- the searches ---------------------------------------------------------------------------------


def test_a_missing_saved_folder_inside_a_covering_saved_folder_is_no_problem(
    tmp_path: Path,
) -> None:
    music, source, playlist = _library(tmp_path)
    gone = music / "Artist" / "Old Rips"
    roots = (ScanRoot(music, recursive=True), ScanRoot(gone, recursive=True))
    changes: dict[Path, Path | None] = {source: source.with_name("New Song.mp3")}

    for review in _searches(tmp_path, roots, changes):
        assert review.problems == ()
        assert [edit.path for edit in review.edits] == [playlist]


def test_a_missing_saved_folder_nothing_covers_is_a_notice_with_the_next_step(
    tmp_path: Path,
) -> None:
    music, source, playlist = _library(tmp_path)
    gone = tmp_path / "Elsewhere" / "Old Rips"
    # A saved folder that does not include subfolders does not cover the place either.
    shallow = ScanRoot(tmp_path, recursive=False)
    roots = (ScanRoot(music, recursive=True), ScanRoot(gone, recursive=True), shallow)
    changes: dict[Path, Path | None] = {source: source.with_name("New Song.mp3")}

    walk, first, second = _searches(tmp_path, roots, changes)
    assert first == walk and second == walk
    (problem,) = walk.problems
    assert problem == PlaylistProblem(gone, MISSING_LIBRARY_FOLDER_REASON, "folder")
    assert not problem.needs_choice
    assert [edit.path for edit in walk.edits] == [playlist]
    # The Library page's own words: the Folders list and its Remove button.
    assert "Remove it from the folders list on the Library page" in problem.reason
    assert "no files are touched" in problem.reason


def test_a_missing_saved_folder_whose_drive_does_not_answer_is_no_longer_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    music, source, _playlist = _library(tmp_path)
    gone = tmp_path / "Offline share" / "Music"
    monkeypatch.setattr(updates, "_parent_answers", lambda _path: False)
    roots = (ScanRoot(music, recursive=True), ScanRoot(gone, recursive=True))
    changes: dict[Path, Path | None] = {source: None}

    walk, first, second = _searches(tmp_path, roots, changes)
    assert first == walk and second == walk
    assert walk.problems == (PlaylistProblem(gone, UNAVAILABLE_LIBRARY_FOLDER_REASON, "folder"),)


def test_a_folder_that_vanishes_below_a_root_is_still_reported(tmp_path: Path) -> None:
    # Only a saved folder itself is judged by what covers it; a folder its search listed and
    # could not enter is reported as before.
    problems: list[PlaylistProblem] = []
    _record_folder_problem(problems, tmp_path / "Gone", UNAVAILABLE_LIBRARY_FOLDER_REASON)
    assert problems == [
        PlaylistProblem(tmp_path / "Gone", UNAVAILABLE_LIBRARY_FOLDER_REASON, "folder")
    ]


# -- the choice -----------------------------------------------------------------------------------


def _folder(name: str = "Gone") -> PlaylistProblem:
    return PlaylistProblem(Path("C:/Music") / name, MISSING_LIBRARY_FOLDER_REASON, "folder")


def _playlist(name: str = "Broken.m3u8") -> PlaylistProblem:
    return PlaylistProblem(Path("C:/Music") / name, "The playlist is not valid UTF-8.")


def test_folder_problems_alone_need_no_choice_and_any_supplied_id_is_accepted() -> None:
    problems = (_folder(), _folder("Also gone"))
    fields = playlist_exception_preview_fields("plan-1", problems)
    assert fields["playlist_exception_confirmation_id"] is None
    assert [entry["kind"] for entry in fields["playlist_problems"]] == ["folder", "folder"]  # type: ignore[attr-defined]
    require_playlist_exception_confirmation("plan-1", problems, None)
    # An older client sends the id it was given for the folders: accepted.
    require_playlist_exception_confirmation("plan-1", problems, "a" * 64)
    require_playlist_exception_choice(None, "a" * 64)
    assert problems_needing_choice(problems) == ()


def test_a_playlist_problem_still_asks_and_the_id_binds_only_what_asks() -> None:
    playlist = _playlist()
    mixed = (_folder(), playlist)
    expected = _playlist_exception_id("plan-1", (playlist,))
    assert expected is not None
    assert (
        playlist_exception_preview_fields("plan-1", mixed)["playlist_exception_confirmation_id"]
        == expected
    )
    for supplied in (None, "a" * 64):
        with pytest.raises(ValueError, match=LEAVE_PLAYLISTS_UNCHANGED):
            require_playlist_exception_confirmation("plan-1", mixed, supplied)
    require_playlist_exception_confirmation("plan-1", mixed, expected)
    # Another folder notice does not change what the choice covers.
    require_playlist_exception_confirmation("plan-1", (*mixed, _folder("Third")), expected)
    assert problems_needing_choice(mixed) == (playlist,)


def test_the_line_past_the_limit_asks_only_when_a_playlist_is_behind_it() -> None:
    folders: list[PlaylistProblem] = []
    for index in range(300):
        _record_problem(folders, Path(f"C:/Music/{index}"), "gone", kind="folder")
    assert folders[-1] == PlaylistProblem(None, MORE_FOLDERS_REASON, "folder")
    assert problems_needing_choice(folders) == ()

    # A playlist problem past the limit turns the line into one that asks.
    _record_problem(folders, Path("C:/Music/Broken.m3u8"), "unreadable")
    assert folders[-1].kind == "other" and folders[-1].needs_choice
    assert len(folders) == 256

    mixed: list[PlaylistProblem] = []
    for index in range(255):
        _record_problem(mixed, Path(f"C:/Music/{index}"), "gone", kind="folder")
    _record_problem(mixed, Path("C:/Music/Broken.m3u8"), "unreadable")
    _record_problem(mixed, Path("C:/Music/Another"), "gone", kind="folder")
    # The playlist the line replaced still asks.
    assert mixed[-1].kind == "other"


def test_shown_documents_tell_a_folder_from_a_playlist() -> None:
    assert is_folder_problem_document({"path": "C:/Music/Gone", "reason": "x", "kind": "folder"})
    assert is_folder_problem_document({"path": None, "reason": "x", "kind": "folder"})
    # A document without a kind (an older tool's) by its name.
    assert is_folder_problem_document({"path": "C:/Music/Gone", "reason": "x"})
    assert not is_folder_problem_document({"path": "C:/Music/A.m3u", "reason": "x"})
    assert not is_folder_problem_document({"path": None, "reason": "More", "kind": "other"})
    assert not playlist_documents_need_choice([_folder().display_document()])
    assert playlist_documents_need_choice(
        [_folder().display_document(), _playlist().display_document()]
    )


# -- the index's rows -----------------------------------------------------------------------------


def _wide_library(tmp_path: Path, folders: int) -> Path:
    music = tmp_path / "Wide"
    for index in range(folders):
        (music / f"Artist {index // 10}" / f"Album {index % 10}").mkdir(parents=True)
    (music / "Artist 0" / "Album 0" / "Mix.m3u8").write_text("Song.mp3\n", encoding="utf-8")
    return music


def test_a_search_that_finds_nothing_new_writes_no_row(tmp_path: Path) -> None:
    music = _wide_library(tmp_path, 60)
    roots = (ScanRoot(music, recursive=True),)
    store = _Store(tmp_path / "inventory.playlist-index.sqlite3")
    index = PlaylistIndex(store, clock_ns=_moving_clock())
    changes: dict[Path, Path | None] = {music / "Artist 0" / "Album 0" / "Song.mp3": None}
    index.refresh(roots)
    index.refresh(roots)  # asks every folder for its own stamp and settles it
    connection = store._connected()
    before = connection.total_changes
    review = plan_playlist_review(roots, changes, search=PlaylistSearch(index))
    assert [edit.path.name for edit in review.edits] == ["Mix.m3u8"]
    # Only the index's own record: its generation and when this whole check began, and the
    # whole check's claim, taken and given back.
    assert connection.total_changes - before == 4
    # A new playlist is a changed row, and only it and its folder are written.
    (music / "Artist 3" / "Album 3" / "New.m3u").write_text("Song.mp3\n", encoding="utf-8")
    before = connection.total_changes
    index.refresh(roots)
    assert connection.total_changes - before == 4 + 2


def test_a_paused_full_listing_continues_in_another_process_without_listing_again(
    tmp_path: Path,
) -> None:
    """The time a row was checked is written when a paused full listing needs it: the process
    that continues the listing skips what the paused one checked, even though nothing in those
    rows changed."""

    music = _wide_library(tmp_path, 40)
    roots = (ScanRoot(music, recursive=True),)
    path = tmp_path / "inventory.playlist-index.sqlite3"
    day = 86_400 * 1_000_000_000
    offset = [day]
    listed: list[str] = []
    answers = 0

    def clock() -> int:
        return time.time_ns() + offset[0]

    def lister(folder: str):  # type: ignore[no-untyped-def]
        from beatneat.filesystem.folder_listing import list_folder

        listed.append(folder)
        return list_folder(folder)

    def paused() -> bool:
        nonlocal answers
        answers += 1
        return answers > 20

    built = PlaylistIndex(_Store(path), lister=lister, clock_ns=clock)
    built.refresh(roots, lanes=1)
    built.refresh(roots, lanes=1)
    built.close()

    # Eight days later the weekly full listing is due; it is paused part way.
    offset[0] += 8 * day
    pausing = PlaylistIndex(_Store(path), lister=lister, clock_ns=clock)
    with pytest.raises(PlaylistSearchPaused):
        pausing.refresh(roots, lanes=1, paused=paused)
    state = pausing._state
    assert state.full_pass_ns is not None
    checked = {
        record.path for record in state.folders.values() if record.checked_ns >= state.full_pass_ns
    }
    assert 0 < len(checked) < len(state.folders)
    pausing.close()

    listed.clear()
    continuing = PlaylistIndex(_Store(path), lister=lister, clock_ns=clock)
    continuing.refresh(roots, lanes=1)
    assert continuing.last_search.full_listing
    assert not checked.intersection(listed)
    assert continuing.folder_count == 1 + 4 + 40
